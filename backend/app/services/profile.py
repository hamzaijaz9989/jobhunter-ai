"""Master Professional Profile: extraction, grounding, consolidation, gaps.

Golden rule: nothing the model returns becomes a profile fact unless its
``source_quote`` can be found in the uploaded document text (grounding check),
and nothing is used in generated documents until the user VERIFIES it.
"""
from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import ProfileIssue, ProfileItem

CATEGORIES = ["personal", "experience", "education", "skill", "certification",
              "language", "project", "achievement", "preference"]

KEY_FIELDS = {
    "personal": ["field"],
    "experience": ["employer", "title"],
    "education": ["institution", "degree"],
    "skill": ["name"],
    "certification": ["name"],
    "language": ["name"],
    "project": ["name"],
    "achievement": ["text"],
    "preference": ["key"],
}

# Fields compared to detect conflicting versions of the same fact
CONFLICT_FIELDS = {
    "experience": ["start", "end", "location"],
    "education": ["start", "end", "field", "grade"],
    "certification": ["date", "issuer"],
    "language": ["proficiency"],
    "personal": ["value"],
}

_ORG_SUFFIX = re.compile(r"\b(gmbh|ag|inc|llc|ltd|limited|corp|corporation|co|se|kg|plc|pvt|private)\b\.?", re.I)


def norm(s: Any) -> str:
    s = str(s or "").lower()
    s = _ORG_SUFFIX.sub("", s)
    s = re.sub(r"[^a-z0-9+#]+", " ", s)
    return " ".join(s.split())


def fingerprint(category: str, data: dict[str, Any]) -> str:
    keys = KEY_FIELDS.get(category, ["name"])
    return category + ":" + "|".join(norm(data.get(k))[:80] for k in keys)


def is_grounded(quote: str | None, source_text: str, threshold: int = 85) -> bool:
    """True if the quote (normalized) appears in the source text."""
    if not quote or len(quote.strip()) < 2:
        return False
    q, src = norm(quote), norm(source_text)
    if not q:
        return False
    if q in src:
        return True
    return fuzz.partial_ratio(q, src) >= threshold if len(q) <= 400 else False


# ---------------------------------------------------------------- heuristics
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?){2,4}\d{2,4}")
URL = re.compile(r"(?:https?://)?(?:www\.)?(linkedin\.com/in/[\w-]+|github\.com/[\w-]+)", re.I)
HEADINGS = {
    "experience": r"(work |professional |relevant )?experience|employment( history)?|work history|berufserfahrung",
    "education": r"education|academic|ausbildung|studium",
    "skill": r"(.{0,30}\s)?skills( & .{0,20})?|(core |key )?competencies|technologies|kenntnisse|tools( & .{0,25})?",
    "certification": r"certifications?|certificates?|zertifikate",
    "language": r"languages?|sprachen",
    "project": r"projects?|projekte",
}
HEADINGS_RX = re.compile("|".join(f"(?:{rx})" for rx in HEADINGS.values()))


_MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})"
_RANGE = re.compile(rf"({_DATE})\s*(?:[–—-]+|to|bis)\s*({_DATE}|present|current|now|today|heute|ongoing)\s*$", re.I)
_BULLET = re.compile(r"^[•●▪◦\-*–]\s*")
_SPLIT_TITLE = re.compile(r"\s+(?:—|–|-|\||@|at)\s+|,\s+")


def _ym(s: str) -> str | None:
    s = s.strip().lower()
    if s in ("present", "current", "now", "today", "heute", "ongoing"):
        return None
    if m := re.fullmatch(r"([a-z]{3})[a-z]*\.?\s+(\d{4})", s):
        return f"{m.group(2)}-{_MON.get(m.group(1), 1):02d}"
    if m := re.fullmatch(r"(\d{1,2})/(\d{4})", s):
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    return s if re.fullmatch(r"\d{4}", s) else None


def _entries(lines: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Group a section into entries: a header line ending in a date range, then context / bullet lines.
    Wrapped bullet lines are joined to their bullet. Lines before the first header are returned as leftovers."""
    entries: list[dict[str, Any]] = []
    left: list[str] = []
    for ln in lines:
        if m := _RANGE.search(ln):
            head = ln[:m.start()].strip(" ,|•–—-")
            entries.append({"head": head, "line": ln, "start": _ym(m.group(1)), "end": _ym(m.group(2)),
                            "context": [], "bullets": []})
        elif not entries:
            left.append(ln)
        elif _BULLET.match(ln):
            entries[-1]["bullets"].append(_BULLET.sub("", ln))
        elif entries[-1]["bullets"]:
            entries[-1]["bullets"][-1] += " " + ln
        else:
            entries[-1]["context"].append(ln)
    return entries, left


def _experience(e: dict[str, Any]) -> dict[str, Any] | None:
    parts = [x.strip() for x in _SPLIT_TITLE.split(e["head"], maxsplit=1) if x.strip()]
    if len(parts) != 2:
        return None
    data: dict[str, Any] = {"title": parts[0][:150], "employer": parts[1][:150], "start": e["start"], "end": e["end"],
                            "responsibilities": [b[:400] for b in e["bullets"]]}
    if e["context"]:
        ctx = " ".join(e["context"])
        if "•" in ctx:
            desc, loc = ctx.rsplit("•", 1)
            data["location"], data["employer_description"] = loc.strip()[:120], desc.strip()[:200]
        else:
            data["employer_description"] = ctx[:200]
    if data["start"] is None:
        return None
    return {"category": "experience", "data": data, "source_quote": e["line"][:200], "confidence": 0.55}


def _education(e: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {"degree": e["head"][:200], "start": e["start"], "end": e["end"]}
    ctx = " ".join(e["context"] + e["bullets"])
    if ctx:
        inst = re.split(r"\s*[•|]\s*", ctx)[0].strip()
        if inst:
            data["institution"] = inst[:200]
        if g := re.search(r"\b(?:c?gpa|grade|note)\s*:?\s*([\d.,]+\s*(?:/\s*[\d.,]+)?)", ctx, re.I):
            data["grade"] = g.group(1).strip()
    return {"category": "education", "data": data, "source_quote": e["line"][:200], "confidence": 0.55}


def _skills(lines: list[str]) -> list[dict[str, Any]]:
    """'Label: a, b, c' lines; a line without a label continues the previous one (PDF line wrap)."""
    groups: list[list[str]] = []
    for ln in lines:
        if re.match(r"^[^,:]{2,40}:\s", ln) or not groups:
            groups.append([ln])
        else:
            groups[-1].append(ln)
    out = []
    for g in groups:
        joined = " ".join(g)
        label, body = (joined.split(":", 1) + [""])[:2] if re.match(r"^[^,:]{2,40}:", joined) else ("", joined)
        if not body:
            body, label = label, ""
        low = label.lower()
        kind = "tool" if "tool" in low else "technical" if re.search(r"tech|ai|program|software|it\b", low) \
            else "soft" if "soft" in low else "domain" if label else "technical"
        for tok in re.split(r"[,;|•·]", body):
            tok = tok.strip(" -*\t.")
            if 1 < len(tok) <= 60:
                out.append({"category": "skill", "data": {"name": tok, "kind": kind}, "source_quote": tok,
                            "confidence": 0.5})
    return out


def heuristic_extract(text: str) -> list[dict[str, Any]]:
    """Fallback when no LLM is available. Conservative: every item quotes the document and must be verified.

    Recognises the common CV layout - a header 'Title — Employer  Mon YYYY – Mon YYYY' followed by bullet points,
    degree lines with a date range followed by the institution, and 'Label: skill, skill' lines."""
    items: list[dict[str, Any]] = []
    raw_lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in raw_lines if ln]
    first = next((ln for ln in lines[:3] if re.fullmatch(r"[A-Za-zÀ-ÿ'.-]+(?:\s+[A-Za-zÀ-ÿ'.-]+){1,3}", ln)), None)
    if first and not HEADINGS_RX.fullmatch(first.lower()):
        items.append({"category": "personal", "data": {"field": "name", "value": first.title() if first.isupper() else first},
                      "source_quote": first, "confidence": 0.5})
    if m := EMAIL.search(text):
        items.append({"category": "personal", "data": {"field": "email", "value": m.group(0)},
                      "source_quote": m.group(0), "confidence": 0.9})
    for m in URL.finditer(text):
        field = "linkedin" if "linkedin" in m.group(1).lower() else "github"
        items.append({"category": "personal", "data": {"field": field, "value": m.group(0)},
                      "source_quote": m.group(0), "confidence": 0.9})
    for m in PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 9 <= len(digits) <= 15:
            items.append({"category": "personal", "data": {"field": "phone", "value": m.group(0).strip()},
                          "source_quote": m.group(0).strip(), "confidence": 0.6})
            break
    # split into sections
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for ln in lines:
        head = ln.lower().strip(":").strip()
        matched = next((c for c, rx in HEADINGS.items() if len(head) < 40 and re.fullmatch(rx, head)), None)
        if matched:
            sections.append((matched, []))
        else:
            sections[-1][1].append(ln)
    key = {"experience": "title", "education": "degree", "project": "name", "certification": "name"}
    for section, body in sections:
        if section == "skill":
            items += _skills(body)
        elif section == "language":
            for ln in body:
                if m := re.match(r"([A-Za-zÄÖÜäöü]+)\s*[:\-–(]\s*([A-Za-z0-9 ]+)", ln):
                    items.append({"category": "language", "data": {"name": m.group(1), "proficiency": m.group(2).strip(" )")},
                                  "source_quote": ln, "confidence": 0.5})
        elif section in ("experience", "education"):
            entries, left = _entries(body)
            for e in entries:
                it = _experience(e) if section == "experience" else _education(e)
                if it:
                    items.append(it)
                else:  # could not split title/employer: keep the raw line for the user to structure
                    items.append({"category": section, "data": {key[section]: e["line"][:200], "needs_structuring": True},
                                  "source_quote": e["line"][:200], "confidence": 0.2})
            for ln in left:
                if len(ln) > 8:
                    items.append({"category": section, "data": {key[section]: ln[:200], "needs_structuring": True},
                                  "source_quote": ln[:200], "confidence": 0.2})
        elif section in ("project", "certification"):
            for ln in body:
                if len(ln) > 8:
                    items.append({"category": section, "data": {key[section]: _BULLET.sub("", ln)[:200], "needs_structuring": True},
                                  "source_quote": _BULLET.sub("", ln)[:200], "confidence": 0.2})
    return items


# ---------------------------------------------------------------- LLM
EXTRACTION_SYSTEM = """You extract a candidate's professional facts from ONE document.
Rules:
- Extract ONLY what is explicitly written. Never infer, embellish or add facts.
- Every item MUST include "source_quote": a short verbatim excerpt (<= 200 chars) copied exactly from the document that proves the item.
- Dates as "YYYY-MM" (or "YYYY" if only the year is given); use null for current/ongoing end dates; omit unknown fields.
- Output a single JSON object, no commentary."""

EXTRACTION_PROMPT = """Return JSON of the form:
{{"items": [
  {{"category": "personal", "data": {{"field": "name|email|phone|location|linkedin|github|website|headline|summary", "value": "..."}}, "source_quote": "..."}},
  {{"category": "experience", "data": {{"employer": "", "title": "", "location": "", "start": "YYYY-MM", "end": "YYYY-MM|null", "responsibilities": [""], "achievements": [""], "technologies": [""]}}, "source_quote": "..."}},
  {{"category": "education", "data": {{"institution": "", "degree": "", "field": "", "start": "", "end": "", "grade": ""}}, "source_quote": "..."}},
  {{"category": "skill", "data": {{"name": "", "kind": "technical|soft|tool|domain"}}, "source_quote": "..."}},
  {{"category": "certification", "data": {{"name": "", "issuer": "", "date": "", "credential_id": ""}}, "source_quote": "..."}},
  {{"category": "language", "data": {{"name": "", "proficiency": ""}}, "source_quote": "..."}},
  {{"category": "project", "data": {{"name": "", "description": "", "role": "", "technologies": [""], "outcomes": [""], "url": ""}}, "source_quote": "..."}},
  {{"category": "achievement", "data": {{"text": "", "context": ""}}, "source_quote": "..."}}
]}}

DOCUMENT ({filename}):
<<<
{text}
>>>"""


def llm_extract(text: str, filename: str) -> tuple[list[dict[str, Any]], str]:
    from app.llm.router import complete

    res = complete("extraction", EXTRACTION_SYSTEM,
                   EXTRACTION_PROMPT.format(filename=filename, text=text[:60000]), max_tokens=8000,
                   allow_local=False, expect_json=True)  # a 3B local model is not reliable enough for this
    data = res.json()
    items = data.get("items", []) if isinstance(data, dict) else []
    for it in items:
        it.setdefault("confidence", 0.8)
    return items, f"{res.provider}:{res.model}"


# ---------------------------------------------------------------- consolidation
def ingest_items(db: Session, raw_items: list[dict[str, Any]], source_text: str,
                 document_id: int | None) -> dict[str, int]:
    """Ground, dedupe and conflict-check extracted items. Returns stats."""
    stats = {"added": 0, "duplicates": 0, "conflicts": 0, "ungrounded_dropped": 0, "invalid": 0}
    for it in raw_items:
        cat, data = it.get("category"), it.get("data")
        if cat not in CATEGORIES or not isinstance(data, dict):
            stats["invalid"] += 1
            continue
        data = {k: v for k, v in data.items() if v not in (None, "", [], {}) or k == "end"}
        if not any(data.get(k) for k in KEY_FIELDS[cat]):
            stats["invalid"] += 1
            continue
        quote = it.get("source_quote")
        if not is_grounded(quote, source_text):
            stats["ungrounded_dropped"] += 1
            continue
        fp = fingerprint(cat, data)
        existing = list(db.scalars(select(ProfileItem).where(
            ProfileItem.fingerprint == fp, ProfileItem.status.in_(["proposed", "verified"]))))
        if existing:
            diffs = _conflicts(cat, existing[0].data, data)
            if not diffs:
                stats["duplicates"] += 1
                ex = existing[0]
                ex.confidence = min(1.0, ex.confidence + 0.1)  # corroborated by another document
                continue
            new = _add(db, cat, data, it, quote, fp, document_id)
            db.add(ProfileIssue(kind="conflict", item_ids=[existing[0].id, new.id],
                                message=f"{cat.title()} '{_label(cat, data)}' differs between documents: "
                                        + ", ".join(f"{k}: {existing[0].data.get(k)!r} vs {data.get(k)!r}" for k in diffs)))
            stats["conflicts"] += 1
            continue
        _add(db, cat, data, it, quote, fp, document_id)
        stats["added"] += 1
    db.flush()
    return stats


def _add(db, cat, data, it, quote, fp, document_id) -> ProfileItem:
    item = ProfileItem(category=cat, data=data, status="proposed", origin="extracted",
                       confidence=float(it.get("confidence", 0.5)), source_document_id=document_id,
                       source_excerpt=(quote or "")[:500], fingerprint=fp)
    db.add(item)
    db.flush()
    return item


def _conflicts(cat: str, a: dict, b: dict) -> list[str]:
    out = []
    for f in CONFLICT_FIELDS.get(cat, []):
        va, vb = a.get(f), b.get(f)
        if va not in (None, "") and vb not in (None, "") and norm(va) != norm(vb):
            out.append(f)
    return out


def _label(cat: str, data: dict) -> str:
    return " @ ".join(str(data.get(k)) for k in KEY_FIELDS[cat] if data.get(k))


def refresh_missing_info(db: Session) -> int:
    """Recompute open 'missing' issues from the current (non-rejected) profile."""
    for old in db.scalars(select(ProfileIssue).where(ProfileIssue.kind == "missing", ProfileIssue.status == "open")):
        db.delete(old)
    items = list(db.scalars(select(ProfileItem).where(ProfileItem.status.in_(["proposed", "verified"]))))
    by_cat: dict[str, list[ProfileItem]] = {}
    for i in items:
        by_cat.setdefault(i.category, []).append(i)
    msgs: list[tuple[str, list[int]]] = []
    personal_fields = {i.data.get("field") for i in by_cat.get("personal", [])}
    for f in ("name", "email", "phone", "location"):
        if f not in personal_fields:
            msgs.append((f"Personal detail missing: {f}", []))
    if not by_cat.get("experience"):
        msgs.append(("No work experience in profile yet", []))
    if not by_cat.get("education"):
        msgs.append(("No education in profile yet", []))
    if not by_cat.get("language"):
        msgs.append(("No languages listed - add the languages you speak and your level (e.g. English: fluent, Urdu: native)", []))
    for e in by_cat.get("experience", []):
        if e.data.get("needs_structuring"):
            msgs.append((f"Experience line needs structuring (employer, title, dates): '{str(e.data.get('title'))[:60]}'", [e.id]))
        elif not e.data.get("start"):
            msgs.append((f"Start date missing for {_label('experience', e.data)}", [e.id]))
    for e in by_cat.get("education", []):
        if not e.data.get("end") and not e.data.get("needs_structuring"):
            msgs.append((f"Graduation date missing for {_label('education', e.data)}", [e.id]))
    for m, ids in msgs:
        db.add(ProfileIssue(kind="missing", message=m, item_ids=ids))
    db.flush()
    return len(msgs)


def verified_profile(db: Session) -> dict[str, list[dict[str, Any]]]:
    """The ONLY profile view document generators may use."""
    out: dict[str, list[dict[str, Any]]] = {c: [] for c in CATEGORIES}
    for i in db.scalars(select(ProfileItem).where(ProfileItem.status == "verified").order_by(ProfileItem.id)):
        out[i.category].append({"id": i.id, **i.data})
    return out


def set_status(db: Session, item: ProfileItem, status: str) -> None:
    item.status = status
    item.verified_at = utcnow() if status == "verified" else None
