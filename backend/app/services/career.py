"""Career development (Phase 9): what the job market asks for that your verified profile does not show yet.

Evidence first, advice second:
- evidence() is deterministic: it reads the requirement analysis of relevant vacancies (those your search
  profiles found, from the last N days, not dismissed) and counts how often each skill, tool, language,
  certification and experience level is asked for, compared with your VERIFIED profile. Rejections and
  vacancies you scored low on are counted separately as market feedback.
- advice() optionally lets a model turn that evidence into a plan (projects, portfolio, learning,
  certifications). Every recommendation must cite an evidence key; recommendations without evidence are
  dropped. Nothing is added to your profile automatically.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, Job
from app.services.jd_analysis import VOCAB, heuristic_analysis
from app.services.profile import norm

CERT_RX = re.compile(r"\b((?:[A-Z][A-Za-z0-9+.&-]*\s){0,4}(?:certification|certificate|certified)(?:\s(?:in|as)\s"
                     r"(?:[A-Z][A-Za-z0-9+.&-]*\s?){1,4})?)|\b(PMP|CSM|PSM|CCNA|CISSP|CPA|ACCA|CFA|ITIL|"
                     r"Six Sigma|Salesforce Certified [A-Za-z ]{3,40}|HubSpot [A-Za-z ]{0,30}Certification|"
                     r"Google (?:Ads|Analytics) Certification|AWS Certified [A-Za-z ]{3,40})\b")
LANG_RX = re.compile(r"\b(English|Urdu|Arabic|German|French|Spanish|Mandarin|Chinese|Japanese|Turkish|Hindi|Punjabi)\b"
                     r"[^.\n]{0,40}\b(fluent|native|proficien|business|written|spoken|required|must)", re.I)


def _profile_terms(vp: dict[str, list[dict]]) -> set[str]:
    terms = set()
    for cat in ("skill", "certification", "language"):
        for i in vp.get(cat, []):
            terms.add(norm(i.get("name") or i.get("language") or ""))
    for e in vp.get("experience", []):
        for t in (e.get("technologies") or []):
            terms.add(norm(t))
        blob = norm(" ".join([*(e.get("responsibilities") or []), *(e.get("achievements") or []), e.get("title") or ""]))
        for v in VOCAB:
            if norm(v) and re.search(r"(?<![a-z0-9])" + re.escape(norm(v)) + r"(?![a-z0-9])", blob):
                terms.add(norm(v))
    return {t for t in terms if t}


def _years(vp) -> float:
    from app.services.interview_prep import _years as y
    return y(vp)


def relevant_jobs(db: Session, days: int = 60, min_score: int = 40) -> list[Job]:
    since = utcnow() - timedelta(days=days)
    q = select(Job).where(Job.status.in_(["active", "saved", "expired"]), Job.created_at >= since,
                          Job.description != "", Job.match_score.isnot(None), Job.match_score >= min_score)
    return list(db.scalars(q))


_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}


def evidence_cached(db: Session, vp: dict[str, list[dict]], days: int = 60) -> dict[str, Any]:
    """evidence(), recomputed only when the relevant vacancies, your profile or your rejections change."""
    import hashlib
    import time
    from sqlalchemy import func
    since = utcnow() - timedelta(days=days)
    agg = db.execute(select(func.count(Job.id), func.max(Job.id), func.sum(Job.match_score),
                            func.sum(func.length(Job.description)))
                     .where(Job.status.in_(["active", "saved", "expired"]), Job.created_at >= since,
                            Job.match_score >= 40)).one()
    rej = db.execute(select(func.count(Application.id), func.max(Application.id)).where(Application.status == "rejected")).one()
    key = (days, tuple(agg), tuple(rej), utcnow().date().isoformat(),
           hashlib.sha256(json.dumps(vp, sort_keys=True, default=str).encode()).hexdigest())
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < 1800:
        return hit[1]
    ev = evidence(db, vp, days)
    _CACHE.clear()
    _CACHE[key] = (time.monotonic(), ev)
    return ev


def evidence(db: Session, vp: dict[str, list[dict]], days: int = 60) -> dict[str, Any]:
    jobs = relevant_jobs(db, days)
    have = _profile_terms(vp)
    skills_list = [s.get("name", "") for s in vp.get("skill", [])]
    req, pref = Counter(), Counter()
    examples: dict[str, list[dict]] = defaultdict(list)
    certs, langs, seniority, years = Counter(), Counter(), Counter(), []
    for j in jobs:
        a = j.analysis or heuristic_analysis(j.title, j.description, skills_list)
        for t in dict.fromkeys(a.get("required_skills") or []):
            req[t] += 1
            if len(examples[t]) < 3:
                examples[t].append({"job_id": j.id, "title": j.title, "company": j.company})
        for t in dict.fromkeys(a.get("preferred_skills") or []):
            pref[t] += 1
            if len(examples[t]) < 3:
                examples[t].append({"job_id": j.id, "title": j.title, "company": j.company})
        seniority[a.get("seniority") or "unknown"] += 1
        if a.get("years_required"):
            years.append(a["years_required"])
        for m in CERT_RX.finditer(j.description):
            name = (m.group(1) or m.group(2) or "").strip()
            if 6 <= len(name) <= 70 and not re.match(r"^(a|the|any|relevant)\s", name, re.I):
                certs[name] += 1
        for m in LANG_RX.finditer(j.description):
            langs[m.group(1).title()] += 1
    n = len(jobs)

    def row(t: str) -> dict[str, Any]:
        total = req[t] + pref[t]
        return {"key": f"skill:{norm(t)}", "skill": t, "required_in": req[t], "preferred_in": pref[t],
                "share": round(total / n, 3) if n else 0, "in_profile": norm(t) in have, "examples": examples[t]}
    from app.services.interview_prep import LANGUAGES  # languages have their own section
    all_terms = sorted((set(req) | set(pref)) - {x for x in set(req) | set(pref) if x.lower() in LANGUAGES},
                       key=lambda t: -(req[t] * 2 + pref[t]))
    missing = [row(t) for t in all_terms if norm(t) not in have and (req[t] + pref[t]) >= max(2, round(n * 0.05))]
    matched = [row(t) for t in all_terms if norm(t) in have][:15]
    my_years = _years(vp)
    yrs_sorted = sorted(years)
    over = sum(1 for y in years if y > my_years)
    profile_langs = {norm(i.get("name") or i.get("language") or "") for i in vp.get("language", [])}

    # market feedback: where you applied and were turned down, which requirements were missing
    fb = Counter()
    rejected = 0
    for a in db.scalars(select(Application).where(Application.status == "rejected")):
        rejected += 1
        j = db.get(Job, a.job_id)
        for t in ((j.match_report or {}).get("missing_required") or []):
            fb[t] += 1
    return {
        "generated_at": utcnow(), "window_days": days, "jobs_analysed": n,
        "note": None if n >= 20 else f"Only {n} relevant vacancies in the last {days} days - run more searches for "
                                     "stronger evidence.",
        "missing_skills": missing[:25], "matched_skills": matched,
        "experience": {"your_years": my_years, "jobs_stating_years": len(years),
                       "median_years_required": yrs_sorted[len(yrs_sorted) // 2] if yrs_sorted else None,
                       "jobs_above_your_years": over, "seniority": dict(seniority.most_common())},
        "certifications": [{"key": f"cert:{norm(c)}", "name": c, "mentioned_in": k}
                           for c, k in certs.most_common(12) if k >= 2 or n < 20],
        "languages": [{"key": f"lang:{norm(lng)}", "language": lng, "mentioned_in": k, "in_profile": norm(lng) in profile_langs}
                      for lng, k in langs.most_common(8)],
        "rejection_feedback": {"rejections": rejected,
                               "missing_requirements": [{"key": f"skill:{norm(t)}", "skill": t, "count": k}
                                                        for t, k in fb.most_common(10)]},
    }


def baseline_recommendations(ev: dict[str, Any]) -> list[dict[str, Any]]:
    """Plain, evidence-linked recommendations without a model."""
    out = []
    n = ev["jobs_analysed"] or 1
    for m in ev["missing_skills"][:6]:
        total = m["required_in"] + m["preferred_in"]
        out.append({"type": "skill", "title": f"Build {m['skill']}",
                    "why": f"Asked for in {total} of {n} relevant vacancies ({round(total / n * 100)}%), "
                           f"required in {m['required_in']}.", "evidence": [m["key"]],
                    "action": f"Learn the basics and use {m['skill']} in a small real task; add it to your profile "
                              "only once you have actually used it.", "priority": "high" if m["required_in"] >= 3 else "medium"})
    exp = ev["experience"]
    if exp["jobs_stating_years"] and exp["jobs_above_your_years"] > exp["jobs_stating_years"] / 2:
        out.append({"type": "experience", "title": "Target roles that match your experience level",
                    "why": f"{exp['jobs_above_your_years']} of {exp['jobs_stating_years']} vacancies that state years "
                           f"ask for more than your {exp['your_years']} years (median {exp['median_years_required']}).",
                    "evidence": ["experience:years"], "priority": "medium",
                    "action": "Prioritise associate/representative titles, and show measurable results from your "
                              "verified roles to offset the years gap."})
    for c in ev["certifications"][:3]:
        out.append({"type": "certification", "title": f"Consider: {c['name']}",
                    "why": f"Mentioned in {c['mentioned_in']} vacancies.", "evidence": [c["key"]], "priority": "low",
                    "action": "Check cost, duration and whether employers in your target roles really require it."})
    for lang in ev["languages"]:
        if not lang["in_profile"] and lang["mentioned_in"] >= 2:
            out.append({"type": "language", "title": f"{lang['language']} is requested",
                        "why": f"Mentioned as a requirement in {lang['mentioned_in']} vacancies.",
                        "evidence": [lang["key"]], "priority": "low",
                        "action": "Only relevant if you target those roles; add it to your profile if you speak it."})
    return out


ADV_SYSTEM = """You are a career advisor. Base every recommendation ONLY on the JOB-MARKET EVIDENCE given (cite the
evidence keys you use) and on the candidate's VERIFIED profile. Do not invent statistics, employers, or the candidate's
experience. Prefer improvements that make the candidate eligible for more of the relevant roles. Return JSON only."""
ADV_PROMPT = """Return JSON: {{"recommendations": [{{"type": "skill|project|portfolio|learning|certification|experience",
 "title": "...", "why": "short, cites the numbers from the evidence", "action": "concrete next step",
 "evidence": ["evidence keys from below"], "priority": "high|medium|low"}}]}}
Give 6-10 recommendations: missing skills to develop, 2-3 portfolio projects that would demonstrate the most-requested
missing skills, learning resources types (no fake URLs), certifications only if the evidence shows them.

EVIDENCE (from {n} relevant vacancies):
{evidence}

VERIFIED PROFILE (summary):
{profile}"""


def advice(ev: dict[str, Any], vp: dict[str, list[dict]]) -> tuple[list[dict[str, Any]], str, list[str]]:
    from app.llm.router import complete
    keys = {m["key"] for m in ev["missing_skills"] + ev["matched_skills"]} | {c["key"] for c in ev["certifications"]} \
        | {lang["key"] for lang in ev["languages"]} | {m["key"] for m in ev["rejection_feedback"]["missing_requirements"]} \
        | {"experience:years"}
    import copy
    compact = {k: copy.deepcopy(ev[k]) for k in ("jobs_analysed", "missing_skills", "matched_skills", "experience", "certifications",
                                  "languages", "rejection_feedback")}
    for m in compact["missing_skills"] + compact["matched_skills"]:
        m.pop("examples", None)
    prof = {"titles": [f"{e.get('title')} at {e.get('employer')}" for e in vp.get("experience", [])],
            "skills": [s.get("name") for s in vp.get("skill", [])],
            "education": [f"{e.get('degree')} {e.get('field') or ''}" for e in vp.get("education", [])]}
    res = complete("reasoning", ADV_SYSTEM, ADV_PROMPT.format(n=ev["jobs_analysed"],
                   evidence=json.dumps(compact, ensure_ascii=False, default=str)[:20000],
                   profile=json.dumps(prof, ensure_ascii=False)[:4000]), max_tokens=4000, allow_local=False, expect_json=True)
    data = res.json()
    kept, dropped = [], []
    for r in (data.get("recommendations") if isinstance(data, dict) else None) or []:
        if not isinstance(r, dict) or not r.get("title"):
            continue
        ev_keys = [k for k in (r.get("evidence") or []) if k in keys]
        if not ev_keys:
            dropped.append(str(r.get("title"))[:120])
            continue
        kept.append({"type": str(r.get("type") or "learning")[:20], "title": str(r["title"])[:160],
                     "why": str(r.get("why") or "")[:400], "action": str(r.get("action") or "")[:500],
                     "evidence": ev_keys, "priority": r.get("priority") if r.get("priority") in ("high", "medium", "low") else "medium"})
    return kept, f"ai:{res.provider}:{res.model}", dropped
