"""Job marketplaces: built-in five + marketplaces you add.

A marketplace entry tells JobHunter how to recognise its job links (in pasted listings and alert e-mails),
which senders its alert e-mails come from, and where you sign in (in your own Chrome, yourself).
Marketplaces are never searched or automated: applications there are made by you, with documents prepared.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobSource, Marketplace

# key, label, domains, login/start page, session cookie (only where known), batch
# batch 1 = Pakistan & remote (now), 2 = Germany (later), 3 = marketplaces you add
BUILTIN: list[tuple[str, str, list[str], str, str | None, int]] = [
    ("linkedin", "LinkedIn", ["linkedin.com"], "https://www.linkedin.com/login", "li_at", 1),
    ("indeed", "Indeed Pakistan", ["indeed.com", "indeed.de"], "https://pk.indeed.com/", None, 1),
    ("rozee", "Rozee.pk", ["rozee.pk"], "https://www.rozee.pk/", None, 1),
    ("mustakbil", "Mustakbil.com", ["mustakbil.com"], "https://www.mustakbil.com/", None, 1),
    ("bayt", "Bayt.com", ["bayt.com"], "https://www.bayt.com/en/pakistan/", None, 1),
    ("wellfound", "Wellfound (remote)", ["wellfound.com", "angel.co"], "https://wellfound.com/", None, 1),
    ("stepstone", "StepStone", ["stepstone.de"], "https://www.stepstone.de/", None, 2),
    ("xing", "XING", ["xing.com"], "https://www.xing.com/", None, 2),
]
_custom_cache: list[dict[str, Any]] = []


def seed(s: Session) -> None:
    from app.services.sources.alerts import MARKETPLACES

    have = set(s.scalars(select(Marketplace.key)))
    for key, label, domains, login, cookie, batch in BUILTIN:
        if key not in have:
            s.add(Marketplace(key=key, label=label, domains=domains, login_url=login, session_cookie=cookie,
                              alert_senders=list(MARKETPLACES[key].senders), builtin=True, batch=batch))
        else:  # keep built-in definitions current; your sign-in status is untouched
            m = s.scalar(select(Marketplace).where(Marketplace.key == key))
            m.label, m.domains, m.login_url, m.batch = label, domains, login, batch
            m.alert_senders = list(MARKETPLACES[key].senders)
    s.flush()
    refresh_cache(s)


def refresh_cache(s: Session) -> None:
    _custom_cache.clear()
    for m in s.scalars(select(Marketplace).where(Marketplace.builtin.is_(False))):
        _custom_cache.append({"key": m.key, "label": m.label, "domains": m.domains, "senders": m.alert_senders,
                              "pattern": re.compile(m.job_url_pattern, re.I) if m.job_url_pattern else None})


def custom_entries() -> list[dict[str, Any]]:
    return list(_custom_cache)


def host_of(url: str | None) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""


def _on(host: str, domains: list[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def marketplace_for_url(url: str | None) -> str | None:
    """Key of the marketplace a URL belongs to (built-in or yours), else None."""
    h = host_of(url)
    if not h:
        return None
    for key, _l, domains, *_ in BUILTIN:
        if _on(h, domains):
            return key
    for c in _custom_cache:
        if _on(h, c["domains"]):
            return c["key"]
    return None


def all_alert_senders(s: Session) -> list[str]:
    out: list[str] = []
    for m in s.scalars(select(Marketplace)):
        out += m.alert_senders or []
    return sorted(set(out))


_KEY = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9-]+\.)+[a-z]{2,}$")


def validate_custom(key: str, label: str, domains: list[str], pattern: str | None, example_url: str | None,
                    senders: list[str]) -> dict[str, Any]:
    key = key.strip().lower()
    if not _KEY.match(key):
        raise ValueError("key: 2-41 characters, lowercase letters, digits and '-'")
    if key in {b[0] for b in BUILTIN} or key in ("manual",):
        raise ValueError("this key is reserved for a built-in marketplace")
    doms = sorted({d.strip().lower().removeprefix("www.") for d in domains if d.strip()})
    if not doms or not all(_DOMAIN.match(d) for d in doms):
        raise ValueError("domains: one or more hostnames like 'jobs.example.com'")
    for d in doms:
        if marketplace_for_url(f"https://{d}/"):
            raise ValueError(f"{d} already belongs to a marketplace")
    sndr = sorted({x.strip().lower().lstrip("@") for x in senders if x.strip()})
    if not all(_DOMAIN.match(x) for x in sndr):
        raise ValueError("alert senders: domains like 'mail.example.com'")
    if pattern:
        if len(pattern) > 400:
            raise ValueError("pattern too long")
        try:
            rx = re.compile(pattern, re.I)
        except re.error as e:
            raise ValueError(f"pattern is not a valid regular expression: {e}") from e
        if rx.groups < 1:
            raise ValueError("pattern needs one group ( ) that captures the job id")
        if not example_url:
            raise ValueError("give an example job link so the pattern can be checked")
        m = rx.search(example_url)
        if not m or not m.group(1):
            raise ValueError("the pattern does not match the example job link")
    elif example_url and not _on(host_of(example_url), doms):
        raise ValueError("the example job link is not on the given domains")
    return {"key": key, "label": label.strip(), "domains": doms, "pattern": pattern or None, "senders": sndr}


def add_custom(s: Session, v: dict[str, Any], login_url: str | None) -> Marketplace:
    if s.scalar(select(Marketplace).where(Marketplace.key == v["key"])) or \
            s.scalar(select(JobSource).where(JobSource.key == v["key"])):
        raise ValueError("a marketplace or source with this key already exists")
    m = Marketplace(key=v["key"], label=v["label"], domains=v["domains"], job_url_pattern=v["pattern"],
                    alert_senders=v["senders"], login_url=login_url or f"https://{v['domains'][0]}/", builtin=False, batch=3)
    s.add(m)
    s.add(JobSource(key=v["key"], kind="import:custom", name=v["label"], enabled=True, builtin=False, config={},
                    rate_limit_s=60))
    s.flush()
    refresh_cache(s)
    return m
