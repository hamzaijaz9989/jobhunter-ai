"""Transparent 0-100 job match score against the VERIFIED profile and the search profile.

Deterministic on purpose: every point is explained in the report, it costs nothing to run on
hundreds of jobs, and it never infers skills you have not verified.
"""
from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

from app.db import utcnow
from app.models import Job, SearchProfile
from app.services.discovery import norm_title
from app.services.jd_analysis import heuristic_analysis
from app.services.profile import norm
from app.services.resume_builder import profile_hash, years_of_experience

WEIGHTS = {"skills": 40, "title": 25, "experience": 15, "location": 10, "language": 10}
SENIORITY_YEARS = {"junior": 0, "mid": 2, "senior": 5, "lead": 8}
_CEFR = [("native", 1.0), ("muttersprach", 1.0), ("fluent", 1.0), ("fließend", 1.0), ("c2", 1.0), ("c1", 1.0),
         ("b2", 0.75), ("b1", 0.45), ("a2", 0.15), ("a1", 0.1), ("basic", 0.15), ("grundkenntnisse", 0.15)]


def profile_terms(vp: dict[str, list[dict]]) -> list[str]:
    terms = [s.get("name", "") for s in vp["skill"]]
    for e in vp["experience"] + vp["project"]:
        terms += [str(t) for t in e.get("technologies") or []]
    terms += [c.get("name", "") for c in vp["certification"]]
    return [t for t in dict.fromkeys(t.strip() for t in terms) if t]


def _lang_level(vp: dict[str, list[dict]], names: tuple[str, ...]) -> float | None:
    for l in vp["language"]:
        if norm(l.get("name", "")) in names:
            p = str(l.get("proficiency") or "").lower()
            return next((v for k, v in _CEFR if k in p), 0.6)
    return None


def score_job(job: Job, vp: dict[str, list[dict]], sp: SearchProfile | None) -> tuple[int | None, dict[str, Any]]:
    terms = profile_terms(vp)
    if not terms and not vp["experience"]:
        return None, {"note": "Verify skills/experience in your Master Profile to get match scores.",
                      "computed_at": utcnow().isoformat()}
    text = job.description or ""
    excl = [k for k in (sp.exclude_keywords if sp else []) if k and re.search(rf"(?<!\w){re.escape(k)}(?!\w)",
                                                                              f"{job.title}\n{text}", re.I)]
    if excl:
        return 0, {"excluded": True, "excluded_by": excl, "computed_at": utcnow().isoformat(),
                   "components": [], "note": f"Excluded by your search profile: {', '.join(excl)}"}

    a = heuristic_analysis(job.title, text, terms)
    have = {norm(t) for t in terms}
    req, pref = a["required_skills"], a["preferred_skills"]
    req_hit = [t for t in req if norm(t) in have]
    pref_hit = [t for t in pref if norm(t) in have]
    comps: list[dict[str, Any]] = []

    # skills
    if req or pref:
        cr = len(req_hit) / len(req) if req else None
        cp = len(pref_hit) / len(pref) if pref else None
        s = cr if cp is None else cp if cr is None else 0.75 * cr + 0.25 * cp
        detail = f"{len(req_hit)}/{len(req)} required, {len(pref_hit)}/{len(pref)} preferred skills verified in your profile"
    else:
        s, detail = 0.35, "no recognisable skill keywords in the vacancy - cannot confirm a skills fit"
    comps.append({"key": "skills", "label": "Skills", "score": s, "detail": detail})

    # title
    targets = [(k, "search keyword") for k in (sp.keywords if sp else [])] + \
              [(e.get("title", ""), "your past role") for e in vp["experience"] if e.get("title")]
    best, why = 0.0, "no search keywords or verified roles to compare"
    nt = norm_title(job.title)
    for t, kind in targets:
        r = fuzz.token_set_ratio(nt, norm_title(t)) / 100
        if r > best:
            best, why = r, f"closest: {kind} '{t}' ({int(r * 100)}%)"
    s = 0.0 if best < 0.5 else best
    comps.append({"key": "title", "label": "Role / title", "score": s if targets else 0.5, "detail": why})

    # experience
    yrs = years_of_experience(vp["experience"])
    need = a["years_required"] if a["years_required"] is not None else SENIORITY_YEARS.get(a["seniority"])
    if yrs is None:
        s, detail = 0.5, "experience dates not verified (neutral)"
    elif need is None or need == 0:
        s = 0.6 if (a["seniority"] == "junior" and yrs >= 6) else 1.0
        detail = f"you: {yrs} yrs; vacancy: {a['seniority']}" + (" (possibly over-qualified)" if s < 1 else "")
    else:
        s = 1.0 if yrs >= need else max(0.0, 1 - (need - yrs) / max(need, 1))
        detail = f"you: {yrs} yrs; asks {need}+ yrs ({a['seniority']})"
    comps.append({"key": "experience", "label": "Experience level", "score": s, "detail": detail})

    # location / remote
    pref_remote = sp.remote if sp else "any"
    locs = sp.locations if sp else []
    jl = (job.location or "").lower()
    if job.remote == "remote" and pref_remote in ("any", "remote"):
        s, detail = 1.0, "remote position"
    elif pref_remote == "remote" and job.remote == "onsite":
        s, detail = 0.2, "on-site, you prefer remote"
    elif locs and jl and any(l.lower() in jl for l in locs):
        s, detail = 1.0, f"in {job.location}"
    elif not jl:
        s, detail = 0.6, "location not stated"
    elif locs:
        s, detail = 0.3, f"{job.location} is outside your locations ({', '.join(locs)})"
    else:
        s, detail = 0.7, "no location preference set"
    comps.append({"key": "location", "label": "Location", "score": s, "detail": detail})

    # language
    lang = a["language"]
    if lang == "de":
        lvl = _lang_level(vp, ("german", "deutsch"))
        s = 0.1 if lvl is None else lvl
        detail = "German-language vacancy; " + ("German not in your verified profile" if lvl is None
                                                else f"your verified German level scores {int(s * 100)}%")
    else:
        lvl = _lang_level(vp, ("english", "englisch"))
        s = 0.8 if lvl is None else max(lvl, 0.5)
        detail = "English-language vacancy" + ("" if lvl is not None else "; English level not verified")
    comps.append({"key": "language", "label": "Language", "score": s, "detail": detail})

    for c in comps:
        c["weight"] = WEIGHTS[c["key"]]
        c["points"] = round(c["score"] * c["weight"], 1)
        c["score"] = round(c["score"], 3)
    total = int(round(sum(c["points"] for c in comps)))
    return total, {
        "components": comps,
        "matched_required": req_hit, "missing_required": [t for t in req if norm(t) not in have],
        "matched_preferred": pref_hit, "missing_preferred": [t for t in pref if norm(t) not in have],
        "seniority": a["seniority"], "years_required": a["years_required"], "language": lang,
        "confidence": ("low (title only - description missing)" if not text.strip() else
                       "low (no skill keywords recognised)" if not (req or pref) else "normal"),
        "search_profile_id": sp.id if sp else None, "profile_hash": profile_hash(vp)[:12],
        "method": "deterministic", "computed_at": utcnow().isoformat(),
    }
