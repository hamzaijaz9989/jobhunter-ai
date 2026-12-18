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
    "experience": r"(work |professional )?experience|employment( history)?|berufserfahrung",
    "education": r"education|academic|ausbildung|studium",
    "skill": r"(technical )?skills|competencies|technologies|kenntnisse",
    "certification": r"certifications?|certificates?|zertifikate",
    "language": r"languages?|sprachen",
    "project": r"projects?|projekte",
}


def heuristic_extract(text: str) -> list[dict[str, Any]]:
    """Low-confidence fallback when no LLM is available. Deliberately conservative."""
    items: list[dict[str, Any]] = []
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
    # section splitting
    lines = [ln.strip() for ln in text.splitlines()]
    section = None
    for ln in lines:
        if not ln:
            continue
        head = ln.lower().strip(":").strip()
        matched = next((c for c, rx in HEADINGS.items() if len(head) < 40 and re.fullmatch(rx, head)), None)
        if matched:
            section = matched
            continue
        if section == "skill":
            for tok in re.split(r"[,;|•·]", ln.split(":", 1)[-1]):
                tok = tok.strip(" -*\t")
                if 1 < len(tok) <= 40:
                    items.append({"category": "skill", "data": {"name": tok, "kind": "technical"},
                                  "source_quote": tok, "confidence": 0.45})
        elif section == "language":
            m = re.match(r"([A-Za-zÄÖÜäöü]+)\s*[:\-–(]\s*([A-Za-z0-9 ]+)", ln)
            if m:
                items.append({"category": "language", "data": {"name": m.group(1), "proficiency": m.group(2).strip(" )")},
                              "source_quote": ln, "confidence": 0.5})
        elif section in ("experience", "education", "project", "certification") and len(ln) > 8:
            # unstructured: keep the raw line for the user to structure/verify
            key = {"experience": "title", "education": "degree", "project": "name", "certification": "name"}[section]
            items.append({"category": section, "data": {key: ln[:200], "needs_structuring": True},
                          "source_quote": ln[:200], "confidence": 0.2})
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
                   allow_local=False)  # a 3B local model is not reliable enough for this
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
        msgs.append(("No languages listed - important for German job market (state German/English level)", []))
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
