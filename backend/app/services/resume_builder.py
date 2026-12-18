"""Resume content assembly and tailoring.

Hard rules
* Input is ONLY the verified profile (``verified_profile``). Unverified facts never reach a resume.
* Structural facts (names, employers, titles, dates, degrees, certifications) are copied
  verbatim from profile items -- the LLM is never allowed to write them.
* The LLM may only rephrase/select bullet points and write a summary, citing profile
  item ids for every sentence. The QA fact-checker (resume_qa.py) then rejects
  anything it cannot trace back to those items.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any

from app.services.jd_analysis import find_terms
from app.services.profile import norm

HEADINGS = {
    "en": {"summary": "Professional Summary", "experience": "Professional Experience", "education": "Education",
           "skills": "Skills", "certifications": "Certifications", "languages": "Languages", "projects": "Projects",
           "achievements": "Key Achievements", "present": "Present", "technical": "Technical", "tools": "Tools",
           "soft": "Core Strengths", "domain": "Domain"},
    "de": {"summary": "Profil", "experience": "Berufserfahrung", "education": "Ausbildung",
           "skills": "Kenntnisse", "certifications": "Zertifikate", "languages": "Sprachen", "projects": "Projekte",
           "achievements": "Erfolge", "present": "heute", "technical": "Technisch", "tools": "Tools",
           "soft": "Stärken", "domain": "Fachlich"},
}
MONTHS = {"en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]}


def profile_hash(vp: dict[str, list[dict]]) -> str:
    return hashlib.sha256(json.dumps(vp, sort_keys=True, default=str).encode()).hexdigest()


def fmt_date(v: Any, lang: str) -> str:
    if v in (None, "", "null", "present"):
        return HEADINGS[lang]["present"]
    s = str(v)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return f"{mo:02d}/{y}" if lang == "de" else f"{MONTHS['en'][mo - 1]} {y}"
    return s


def _ym(v: Any, default: date | None = None) -> date | None:
    if v in (None, "", "null"):
        return default
    m = re.match(r"(\d{4})(?:-(\d{1,2}))?", str(v))
    return date(int(m.group(1)), int(m.group(2) or 1), 1) if m else default


def years_of_experience(exps: list[dict]) -> int | None:
    """Union of employment intervals, in whole years (deterministic, never guessed)."""
    spans = []
    for e in exps:
        s = _ym(e.get("start"))
        if not s:
            continue
        spans.append((s, _ym(e.get("end"), date.today()) or date.today()))
    if not spans:
        return None
    spans.sort()
    total, (cs, ce) = 0, spans[0]
    for s, e in spans[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            total += (ce - cs).days
            cs, ce = s, e
    total += (ce - cs).days
    return int(total // 365.25)


def _score(text: str, keywords: list[str], achievement: bool = False) -> int:
    """Keyword relevance, with a bonus for achievements and quantified results."""
    s = len(find_terms(text, keywords)) if keywords else 0
    return s + int(achievement) + int(bool(re.search(r"\d", text)))


def structured_only(vp: dict[str, list[dict]]) -> tuple[dict[str, list[dict]], list[str]]:
    """Drop raw lines still flagged needs_structuring (never print half-parsed facts)."""
    skipped = [f"{c}: {str(next(iter(i.get(k) for k in ('title', 'degree', 'name') if i.get(k)), ''))[:60]}"
               for c, items in vp.items() for i in items if i.get("needs_structuring")]
    return {c: [i for i in items if not i.get("needs_structuring")] for c, items in vp.items()}, skipped


def _personal(vp: dict) -> dict[str, tuple[str, int]]:
    return {p.get("field"): (str(p.get("value")), p["id"]) for p in vp.get("personal", []) if p.get("field")}


def assemble(vp: dict[str, list[dict]], analysis: dict[str, Any] | None, lang: str = "en",
             max_bullets_recent: int = 5, max_bullets_older: int = 3) -> dict[str, Any]:
    """Deterministic, relevance-ranked resume content from verified facts."""
    kw = list(dict.fromkeys((analysis or {}).get("required_skills", []) * 2 + (analysis or {}).get("keywords", [])))
    pers = _personal(vp)
    header = {k: pers[k][0] for k in ("name", "headline", "email", "phone", "location", "linkedin", "github", "website")
              if k in pers}
    content: dict[str, Any] = {"language": lang, "header": header, "headings": HEADINGS[lang],
                               "header_source_ids": [v[1] for v in pers.values()]}
    content["summary"] = ({"text": pers["summary"][0], "source_ids": [pers["summary"][1]], "tailored": False}
                          if "summary" in pers else None)

    exps = sorted(vp.get("experience", []), key=lambda e: (_ym(e.get("start")) or date.min), reverse=True)
    content["experience"] = []
    for idx, e in enumerate(exps):
        raw = [(str(b), True) for b in e.get("achievements") or [] if str(b).strip()]
        raw += [(str(b), False) for b in e.get("responsibilities") or [] if str(b).strip()]
        if e.get("description"):
            raw.append((str(e["description"]), False))
        bullets = [{"text": b, "source_ids": [e["id"]], "tailored": False, "relevance": _score(b, kw, ach)}
                   for b, ach in raw]
        bullets.sort(key=lambda b: -b["relevance"])  # stable: original order among equals
        limit = max_bullets_recent if idx < 2 else max_bullets_older
        content["experience"].append({
            "item_id": e["id"], "title": e.get("title", ""), "employer": e.get("employer", ""),
            "location": e.get("location", ""), "start": e.get("start"), "end": e.get("end"),
            "dates": f"{fmt_date(e.get('start'), lang)} – {fmt_date(e.get('end'), lang)}" if e.get("start") else "",
            "bullets": bullets[:limit], "original_bullets": bullets,
            "technologies": [str(t) for t in e.get("technologies") or []],
        })

    content["education"] = [{
        "item_id": x["id"], "degree": x.get("degree", ""), "field": x.get("field", ""),
        "institution": x.get("institution", ""), "grade": x.get("grade", ""),
        "dates": " – ".join(d for d in (fmt_date(x.get("start"), lang) if x.get("start") else "",
                                        fmt_date(x.get("end"), lang) if x.get("end") else "") if d),
    } for x in sorted(vp.get("education", []), key=lambda x: (_ym(x.get("end")) or date.min), reverse=True)]

    skills = vp.get("skill", [])
    kwn = {norm(k) for k in kw}
    rel = lambda s: norm(s.get("name")) in kwn  # noqa: E731
    ordered = sorted(skills, key=lambda s: (not rel(s), skills.index(s)))[:30]
    groups: dict[str, list[dict]] = {}
    for s in ordered:
        groups.setdefault(s.get("kind") or "technical", []).append({"name": s.get("name"), "item_id": s["id"],
                                                                     "relevant": rel(s)})
    content["skills"] = groups

    content["certifications"] = [{"item_id": c["id"], "name": c.get("name", ""), "issuer": c.get("issuer", ""),
                                  "date": fmt_date(c.get("date"), lang) if c.get("date") else ""}
                                 for c in vp.get("certification", [])]
    content["languages"] = [{"item_id": x["id"], "name": x.get("name", ""), "proficiency": x.get("proficiency", "")}
                            for x in vp.get("language", [])]

    projects = []
    for p in vp.get("project", []):
        text = " ".join(str(v) for v in [p.get("description"), *(p.get("outcomes") or []), *(p.get("technologies") or [])] if v)
        projects.append({"item_id": p["id"], "name": p.get("name", ""), "role": p.get("role", ""),
                         "url": p.get("url", ""), "relevance": _score(text + " " + str(p.get("name")), kw),
                         "bullets": [{"text": str(b), "source_ids": [p["id"]], "tailored": False}
                                     for b in [p.get("description"), *(p.get("outcomes") or [])] if b],
                         "technologies": [str(t) for t in p.get("technologies") or []]})
    projects.sort(key=lambda p: -p["relevance"])
    keep = 3 if content["experience"] else 5
    content["projects"] = [p for p in projects if p["relevance"] > 0][:keep] or projects[:min(2, keep)]

    ach = [{"text": a.get("text", ""), "source_ids": [a["id"]], "tailored": False,
            "relevance": _score(a.get("text", ""), kw, True)}
           for a in vp.get("achievement", []) if a.get("text")]
    ach.sort(key=lambda a: -a["relevance"])
    content["achievements"] = ach[:4]
    content["years_experience"] = years_of_experience(vp.get("experience", []))
    return content


# ---------------------------------------------------------------- LLM tailoring
TAILOR_SYSTEM = """You are an expert resume writer tailoring a resume to one vacancy.
STRICT RULES - violating any of them makes the output unusable:
1. Use ONLY facts present in the provided candidate items. Never add employers, titles, dates, degrees,
   certifications, tools, technologies, metrics, numbers, team sizes or results that are not in the cited items.
2. Every bullet and every summary sentence must list "source_ids": the ids of the items it is based on.
3. You may rephrase, reorder, merge or shorten; you may use the vacancy's terminology ONLY where the cited item
   genuinely supports it. Do not keyword-stuff.
4. Write like a precise human professional: strong varied verbs, concrete, no clichés
   (no "results-driven", "passionate", "synergy", "leverage", "dynamic"), max ~30 words per bullet.
5. Output JSON only."""

TAILOR_PROMPT = """Target language for wording: {lang}
VACANCY: {title} at {company}
Key requirements: {req}
Responsibilities: {resp}

CANDIDATE ITEMS (verified facts; cite by id):
{items}

{years_note}
Return JSON:
{{"summary": {{"text": "2-3 sentences", "source_ids": [ids]}},
 "experience": [{{"item_id": id, "bullets": [{{"text": "...", "source_ids": [id]}}]}}]}}
Include every experience item_id given, 3-5 bullets for the two most recent roles, 2-3 for older ones."""


def llm_tailor(content: dict[str, Any], vp: dict, job: dict, analysis: dict) -> tuple[dict[str, Any], str]:
    """Return (content with tailored summary/bullets, model id). Raises LLMUnavailable/ValueError."""
    from app.llm.router import complete

    items = {"experience": [{k: v for k, v in e.items()} for e in vp.get("experience", [])],
             "projects": vp.get("project", []), "achievements": vp.get("achievement", []),
             "skills": [{"id": s["id"], "name": s.get("name")} for s in vp.get("skill", [])],
             "education": vp.get("education", []), "certifications": vp.get("certification", []),
             "personal_summary": [p for p in vp.get("personal", []) if p.get("field") in ("summary", "headline")]}
    yrs = content.get("years_experience")
    years_note = (f"Computed total professional experience: {yrs} years (you may state this number)."
                  if yrs else "Do not state a number of years of experience.")
    res = complete("reasoning", TAILOR_SYSTEM, TAILOR_PROMPT.format(
        lang="German" if content["language"] == "de" else "English", title=job.get("title"), company=job.get("company"),
        req=", ".join(analysis.get("required_skills", [])[:30]), resp="; ".join(analysis.get("responsibilities", [])[:8]),
        items=json.dumps(items, ensure_ascii=False, default=str)[:40000], years_note=years_note), max_tokens=4000,
        allow_local=False, expect_json=True)
    data = res.json()
    out = json.loads(json.dumps(content))  # deep copy
    s = data.get("summary")
    if isinstance(s, dict) and s.get("text"):
        out["summary"] = {"text": str(s["text"]).strip(), "source_ids": [int(i) for i in s.get("source_ids", []) if str(i).isdigit()],
                          "tailored": True}
    by_id = {e["item_id"]: e for e in out["experience"]}
    for ent in data.get("experience", []) if isinstance(data.get("experience"), list) else []:
        e = by_id.get(ent.get("item_id"))
        if not e or not isinstance(ent.get("bullets"), list):
            continue
        new = [{"text": str(b.get("text", "")).strip(), "tailored": True,
                "source_ids": [int(i) for i in b.get("source_ids", []) if str(i).isdigit()] or [e["item_id"]]}
               for b in ent["bullets"] if isinstance(b, dict) and str(b.get("text", "")).strip()]
        if new:
            e["bullets"] = new
    return out, f"{res.provider}:{res.model}"
