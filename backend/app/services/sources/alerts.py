"""Marketplaces without a permitted automated search (LinkedIn, Indeed, StepStone, XING, Wellfound).

JobHunter never scrapes or logs in to these sites. Vacancies come in by:
* manual import (you paste the listing text and URL), or
* job-alert emails the marketplace sends you (upload the .eml now; Gmail import arrives in Phase 8).

From an alert email only the link, title and (when recognisable) company/location are taken. The
marketplace pages themselves are not fetched, so such listings are marked "description needed".
"""
from __future__ import annotations

import email
import email.policy
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from app.services.sources.base import Listing, SourcePlugin, html_to_text


@dataclass(frozen=True)
class Marketplace:
    key: str
    label: str
    pattern: re.Pattern
    canonical: str  # format with {id} / {m0} (whole match)
    senders: tuple[str, ...]


MARKETPLACES: dict[str, Marketplace] = {m.key: m for m in [
    Marketplace("linkedin", "LinkedIn", re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[a-z0-9-]*-)?(\d{6,})", re.I),
                "https://www.linkedin.com/jobs/view/{id}/", ("linkedin.com",)),
    Marketplace("indeed", "Indeed", re.compile(r"((?:[a-z]{2}\.)?indeed\.[a-z.]+)/(?:rc/clk|viewjob|pagead/clk|m/viewjob)[^\s\"'<>]*?[?&]jk=([0-9a-f]{12,})", re.I),
                "https://{host}/viewjob?jk={id}", ("indeed.com", "indeed.de", "indeedemail.com")),
    Marketplace("stepstone", "StepStone", re.compile(r"stepstone\.de/stellenangebote--([^\s\"'<>?#]+?)-(\d{6,})-inline\.html", re.I),
                "https://www.stepstone.de/stellenangebote--{slug}-{id}-inline.html", ("stepstone.de",)),
    Marketplace("xing", "XING", re.compile(r"xing\.com/jobs/((?:[a-z0-9-]+-)?(\d{5,}))", re.I),
                "https://www.xing.com/jobs/{slug}", ("xing.com",)),
    Marketplace("wellfound", "Wellfound", re.compile(r"wellfound\.com/jobs/(\d{4,})(?:-[a-z0-9-]+)?", re.I),
                "https://wellfound.com/jobs/{id}", ("wellfound.com", "angel.co")),
    # Pakistan
    Marketplace("rozee", "Rozee.pk", re.compile(r"rozee\.pk/[a-z0-9-]+-jobs-(\d{5,})", re.I),
                "https://www.{m0}", ("rozee.pk",)),
    Marketplace("mustakbil", "Mustakbil.com", re.compile(r"(?:[a-z]{2}\.)?mustakbil\.com/jobs/job/(\d{4,})", re.I),
                "https://www.mustakbil.com/jobs/job/{id}", ("mustakbil.com",)),
    Marketplace("bayt", "Bayt.com", re.compile(r"bayt\.com/[a-z]{2}/[a-z-]+/jobs/[a-z0-9-]+-(\d{5,})", re.I),
                "https://www.{m0}/", ("bayt.com",)),
]}


class ImportOnlyPlugin(SourcePlugin):
    """One instance per marketplace; no network access at all."""

    access = "import_only"
    can_search = False

    def __init__(self, m: Marketplace) -> None:
        self.m = m
        self.kind = f"import:{m.key}"  # type: ignore[misc]
        self.label = m.label  # type: ignore[misc]
        self.description = (f"{m.label} has no API JobHunter may use for searching. Add vacancies by pasting them, "  # type: ignore[misc]
                            f"or by uploading {m.label} job-alert emails.")
        self.compliance = (f"No scraping, no automated login, no page fetching of {m.label}. Only data you "  # type: ignore[misc]
                           "provide (pasted text, your own alert emails) is used.")


def canonical(m: Marketplace, match: re.Match) -> tuple[str, str]:
    """-> (external_id, canonical url) without tracking parameters."""
    if m.key == "indeed":
        host, jid = match.group(1).lower(), match.group(2).lower()
        return jid, m.canonical.format(host=host, id=jid)
    if m.key == "stepstone":
        return match.group(2), m.canonical.format(slug=match.group(1), id=match.group(2))
    if m.key == "xing":
        return match.group(2), m.canonical.format(slug=match.group(1))
    if "{m0}" in m.canonical:
        return match.group(1), m.canonical.format(m0=match.group(0))
    return match.group(1), m.canonical.format(id=match.group(1))


def detect_marketplace(url: str) -> tuple[Marketplace, str, str] | None:
    for m in MARKETPLACES.values():
        mt = m.pattern.search(url or "")
        if mt:
            ext, canon = canonical(m, mt)
            return m, ext, canon
    return _detect_custom(url)


def _detect_custom(url: str) -> tuple[Marketplace, str, str] | None:
    """Marketplaces you added (Job Marketplace Management)."""
    import hashlib

    from app.services.marketplaces import custom_entries, host_of

    host = host_of(url)
    if not host:
        return None
    for c in custom_entries():
        if not any(host == d or host.endswith("." + d) for d in c["domains"]):
            continue
        m = Marketplace(c["key"], c["label"], c["pattern"] or re.compile("$^"), "{m0}", tuple(c["senders"]))
        clean = url.split("#")[0]
        if c["pattern"]:
            mt = c["pattern"].search(url)
            if not mt:
                return None
            return m, mt.group(1), clean
        return m, "url:" + hashlib.sha256(clean.encode()).hexdigest()[:24], clean
    return None


class CustomImportPlugin(SourcePlugin):
    kind = "import:custom"
    label = "Your marketplace"
    access = "import_only"
    can_search = False
    description = "A marketplace you added. Vacancies come from pasted listings and its alert e-mails."
    compliance = "No scraping, no automated login. Only data you provide (pasted text, your own alert e-mails)."


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href, self._buf = dict(attrs).get("href") or "", []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._buf).split())))
            self._href = None


_NOISE = re.compile(r"^(view job|apply|jetzt bewerben|bewerben|see (all|more)|mehr|easy apply|job ansehen|"
                    r"unsubscribe|abmelden|save|speichern|new|neu|promoted|\d+\s*(applicants?|bewerb))", re.I)


def _body(msg: email.message.Message) -> tuple[str, str]:
    html_part, text_part = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ct = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        try:
            payload = part.get_content()  # type: ignore[attr-defined]
        except (LookupError, KeyError, AttributeError):
            raw = part.get_payload(decode=True) or b""
            payload = raw.decode(part.get_content_charset() or "utf-8", "replace")
        if ct == "text/html" and not html_part:
            html_part = payload if isinstance(payload, str) else ""
        elif ct == "text/plain" and not text_part:
            text_part = payload if isinstance(payload, str) else ""
    return html_part, text_part


def parse_alert(raw: bytes) -> dict[str, Any]:
    """Parse a job-alert email (.eml, or a saved .html/.txt). Returns {marketplace, sender, subject, listings}."""
    if raw.lstrip()[:5].lower() in (b"<!doc", b"<html") or raw.lstrip()[:1] == b"<":
        html_part, text_part, sender, subject = raw.decode("utf-8", "replace"), "", "", ""
    else:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        html_part, text_part = _body(msg)
        sender, subject = str(msg.get("From", "")), str(msg.get("Subject", ""))
        if not html_part and not text_part:
            text_part = raw.decode("utf-8", "replace")

    anchors: list[tuple[str, str]] = []
    if html_part:
        p = _Anchors()
        p.feed(html_part)
        anchors = p.links
        text_lines = [ln for ln in html_to_text(html_part).splitlines() if ln.strip()]
    else:
        text_lines = [ln.strip() for ln in text_part.splitlines() if ln.strip()]
        for i, ln in enumerate(text_lines):
            for u in re.findall(r"https?://\S+", ln):
                prev = next((text_lines[j] for j in range(i - 1, max(-1, i - 3), -1)
                             if not re.search(r"https?://", text_lines[j])), "")
                anchors.append((u.strip("<>()"), prev))

    found: dict[tuple[str, str], Listing] = {}
    market_counts: dict[str, int] = {}
    for href, text in anchors:
        det = detect_marketplace(href)
        if not det:
            continue
        m, ext, canon = det
        key = (m.key, ext)
        title = text if 3 <= len(text) <= 150 and not _NOISE.match(text) else ""
        if key in found:
            if title and not found[key].title:
                found[key].title = title
            continue
        found[key] = Listing(external_id=ext, title=title, company="", url=canon, description="",
                             description_complete=False, raw={"marketplace": m.key, "alert_link_text": text})
        market_counts[m.key] = market_counts.get(m.key, 0) + 1

    # company / location: the 1-2 short lines right after the title line in the rendered text
    for li in found.values():
        if not li.title:
            continue
        try:
            i = next(k for k, ln in enumerate(text_lines) if ln.strip() == li.title)
        except StopIteration:
            continue
        after = [ln.strip(" -·|") for ln in text_lines[i + 1:i + 4] if ln.strip() and not _NOISE.match(ln.strip())]
        if after and len(after[0]) <= 120 and not re.search(r"https?://", after[0]):
            parts = re.split(r"\s+[·|•–-]\s+", after[0])
            li.company = parts[0]
            if len(parts) > 1:
                li.location = parts[1]
            elif len(after) > 1 and len(after[1]) <= 80 and not re.search(r"https?://", after[1]):
                li.location = after[1]
    listings = [li for li in found.values() if li.title]
    for li in listings:
        li.company = li.company or "(company not shown in alert)"
    marketplace = max(market_counts, key=market_counts.get) if market_counts else None
    return {"marketplace": marketplace, "sender": sender, "subject": subject, "listings": listings,
            "skipped_without_title": len(found) - len(listings)}
