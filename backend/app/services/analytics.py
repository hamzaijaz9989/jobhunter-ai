"""Application analytics & experiments (Phase 9).

Only real outcomes count: an application is measured once it was submitted, and every stage it ever
reached is read from its timestamped history (an interview followed by a rejection still counts as an
interview). Comparisons are only called a result when each variant has enough applications; otherwise
the report says so. Nothing here changes your profile or documents.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, ApplicationEvent, Company, CoverLetter, EmailMessage, Job, Resume, SearchProfile

MIN_SAMPLE = 5  # applications per variant before a comparison is reported as a finding
MIN_GAP = 0.15  # percentage-point difference worth mentioning
RESPONSE = {"response_received", "interview_scheduled", "interview_completed", "offer", "rejected"}
INTERVIEW = {"interview_scheduled", "interview_completed", "offer"}
_STEP = re.compile(r"→ ([a-z_]+):")

INDUSTRIES = [  # detected from the vacancy + company text; "other" when nothing matches
    ("Cybersecurity", r"cyber ?security|threat intelligence|infosec|\bsoc\b|attack surface"),
    ("Fintech / payments", r"fintech|payments?|banking|lending|wallet|insurtech"),
    ("E-commerce / retail", r"e-?commerce|retail|marketplace sellers|shopify|d2c|online store"),
    ("SaaS / software", r"\bsaas\b|software|platform|cloud|b2b tech|api"),
    ("Marketing / agency", r"agency|digital marketing|advertising|seo|media buying"),
    ("Logistics / supply chain", r"logistics|supply chain|shipping|freight|warehouse|delivery"),
    ("Health", r"health ?care|healthtech|medical|clinic|pharma"),
    ("Education", r"edtech|education|e-?learning|students|university"),
    ("Telecom", r"telecom|connectivity|esim|mobile network"),
    ("Outsourcing / BPO", r"\bbpo\b|outsourc|call cent(er|re)|staffing|recruitment agency"),
]


def industry_of(job: Job, company: Company | None) -> str:
    text = f"{job.title} {(company.summary if company else '') or ''} {(job.description or '')[:4000]}".lower()
    for name, rx in INDUSTRIES:
        if re.search(rx, text):
            return name
    return "Other / unclear"


def _status_events(db: Session, app_ids: list[int] | None = None) -> dict[int, list[tuple[datetime, str]]]:
    q = select(ApplicationEvent.application_id, ApplicationEvent.ts, ApplicationEvent.message) \
        .where(ApplicationEvent.kind == "status").order_by(ApplicationEvent.id)
    if app_ids is not None:
        q = q.where(ApplicationEvent.application_id.in_(app_ids))
    out: dict[int, list[tuple[datetime, str]]] = defaultdict(list)
    for aid, ts, msg in db.execute(q):
        out[aid].append((ts, msg or ""))
    return out


def reached(db: Session, app: Application, events: list[tuple[datetime, str]] | None = None) -> set[str]:
    """Every status this application has ever had."""
    out = {app.status}
    for _, msg in (events if events is not None else _status_events(db, [app.id]).get(app.id, [])):
        out.update(_STEP.findall(msg))
    return out


def _days(a: datetime | None, b: datetime | None) -> float | None:
    return round((b - a).total_seconds() / 86400, 1) if a and b and b >= a else None


def _first_mail(db: Session) -> dict[int, datetime]:
    out: dict[int, datetime] = {}
    for aid, ts in db.execute(select(EmailMessage.application_id, func.min(EmailMessage.sent_at)).where(
            EmailMessage.application_id.isnot(None), EmailMessage.direction == "in",
            EmailMessage.classification.in_(["interview", "rejection", "documents_request", "recruiter"]))
            .group_by(EmailMessage.application_id)):
        out[aid] = ts
    return out


def first_response_at(db: Session, app: Application, events: list[tuple[datetime, str]] | None = None,
                      mail: datetime | None = None, mail_known: bool = False) -> datetime | None:
    if not mail_known:
        mail = _first_mail(db).get(app.id)
    ev = None
    for ts, msg in (events if events is not None else _status_events(db, [app.id]).get(app.id, [])):
        if set(_STEP.findall(msg)) & RESPONSE:
            ev = ts
            break
    cands = [x for x in (mail, ev) if x and (not app.submitted_at or x >= app.submitted_at)]
    return min(cands) if cands else None


def _facts(db: Session, app: Application, profiles: dict[int, str], events: list | None = None,
           mails: dict[int, datetime] | None = None) -> dict[str, Any]:
    from app.services.crm import marketplace_of
    job = db.get(Job, app.job_id)
    comp = db.get(Company, app.company_id or job.company_id) if (app.company_id or job.company_id) else None
    rec = app.record or {}
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    c = db.get(CoverLetter, app.cover_letter_id) if app.cover_letter_id else None
    rv = (rec.get("versions") or {}).get("resume") or ({"template": r.template, "generation_method": r.generation_method} if r else None)
    resume = "no resume" if not rv else f"{rv.get('template', '?')} · {'AI-tailored' if str(rv.get('generation_method', '')).startswith('ai') else 'from your wording'}"
    cover = "no cover letter" if not c else ("AI-written" if c.generation_method.startswith("ai") else "fact-based template")
    sp_id = (job.match_report or {}).get("search_profile_id")
    posted_gap = _days(job.posted_at, app.submitted_at)
    timing = ("unknown posting date" if posted_gap is None else "applied within 3 days" if posted_gap <= 3
              else "4-7 days after posting" if posted_gap <= 7 else "8-14 days after posting" if posted_gap <= 14
              else "15+ days after posting")
    ms = job.match_score
    match = "unknown" if ms is None else f"{min(ms // 10 * 10, 90)}+" if ms >= 90 else f"{ms // 10 * 10}-{ms // 10 * 10 + 9}"
    st = reached(db, app, events)
    first = first_response_at(db, app, events, (mails or {}).get(app.id), mails is not None)
    return {
        "id": app.id, "company": job.company, "title": job.title,
        "dims": {"resume_version": resume, "cover_letter": cover, "method": app.method.replace("_", " "),
                 "marketplace": (rec.get("application") or {}).get("marketplace") or marketplace_of(db, app, job) or "unknown",
                 "job_title": profiles.get(sp_id, job.title) if sp_id else job.title,
                 "industry": industry_of(job, comp), "timing": timing, "match_score": match,
                 "experiment": app.experiment_tag or "(no experiment tag)"},
        "responded": bool(st & RESPONSE), "interview": bool(st & INTERVIEW), "offer": "offer" in st,
        "rejected": "rejected" in st, "submitted_at": app.submitted_at,
        "days_to_response": _days(app.submitted_at, first),
    }


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def _rows(facts: list[dict], dim: str) -> list[dict[str, Any]]:
    g: dict[str, list[dict]] = defaultdict(list)
    for f in facts:
        g[f["dims"][dim]].append(f)
    rows = []
    for k, fs in g.items():
        n = len(fs)
        resp, itv = sum(f["responded"] for f in fs), sum(f["interview"] for f in fs)
        rows.append({"key": k, "applied": n, "responses": resp, "interviews": itv,
                     "offers": sum(f["offer"] for f in fs), "rejections": sum(f["rejected"] for f in fs),
                     "response_rate": _rate(resp, n), "interview_rate": _rate(itv, n),
                     "enough_data": n >= MIN_SAMPLE})
    return sorted(rows, key=lambda r: (-r["applied"], r["key"]))


DIMENSIONS = {"resume_version": "Resume version", "cover_letter": "Cover letter", "method": "Application channel",
              "marketplace": "Marketplace", "job_title": "Job title / search profile", "industry": "Industry",
              "timing": "Time since posting", "match_score": "Match score", "experiment": "Your experiments"}


def _compare(dim: str, rows: list[dict]) -> dict[str, Any]:
    ok = [r for r in rows if r["enough_data"]]
    label = DIMENSIONS[dim]
    if len(rows) < 2:
        return {"dimension": dim, "label": label, "verdict": "single_variant",
                "text": f"{label}: only one variant used so far - nothing to compare."}
    if len(ok) < 2:
        need = ", ".join(f"{r['key']} ({r['applied']})" for r in rows[:4])
        return {"dimension": dim, "label": label, "verdict": "not_enough_data",
                "text": f"{label}: not enough data yet - {MIN_SAMPLE} submitted applications per variant are needed "
                        f"(now: {need})."}
    metric = "interview_rate" if any(r["interviews"] for r in ok) else "response_rate"
    ok.sort(key=lambda r: -(r[metric] or 0))
    best, worst = ok[0], ok[-1]
    gap = (best[metric] or 0) - (worst[metric] or 0)
    what = "interview" if metric == "interview_rate" else "response"
    if gap < MIN_GAP:
        return {"dimension": dim, "label": label, "verdict": "no_clear_difference", "metric": metric,
                "text": f"{label}: no clear difference in {what} rate between "
                        f"{', '.join(r['key'] for r in ok)} (within {round(gap * 100)} points)."}
    return {"dimension": dim, "label": label, "verdict": "difference", "metric": metric, "best": best["key"],
            "text": f"{label}: '{best['key']}' gets a {what} in {round((best[metric] or 0) * 100)}% of "
                    f"{best['applied']} applications vs {round((worst[metric] or 0) * 100)}% of {worst['applied']} for "
                    f"'{worst['key']}'. Small samples can mislead - treat it as a hint, not proof."}


def report(db: Session) -> dict[str, Any]:
    from app.services.applications import SENT
    profiles = {p.id: p.name for p in db.scalars(select(SearchProfile))}
    apps = list(db.scalars(select(Application).where(Application.submitted_at.isnot(None))))
    apps += [a for a in db.scalars(select(Application).where(Application.submitted_at.is_(None),
                                                             Application.status.in_(SENT)))]
    evs, mails = _status_events(db), _first_mail(db)
    facts = [_facts(db, a, profiles, evs.get(a.id, []), mails) for a in apps]
    n = len(facts)
    resp, itv = sum(f["responded"] for f in facts), sum(f["interview"] for f in facts)
    days = [f["days_to_response"] for f in facts if f["days_to_response"] is not None]
    by = {d: _rows(facts, d) for d in DIMENSIONS}
    experiments = [_compare(d, by[d]) for d in DIMENSIONS]

    companies: dict[str, dict] = {}
    for f in facts:
        c = companies.setdefault(f["company"], {"company": f["company"], "applied": 0, "responses": 0,
                                                "interviews": 0, "days": []})
        c["applied"] += 1
        c["responses"] += f["responded"]
        c["interviews"] += f["interview"]
        if f["days_to_response"] is not None:
            c["days"].append(f["days_to_response"])
    company_rows = [{**{k: v for k, v in c.items() if k != "days"},
                     "median_days_to_response": median(c["days"]) if c["days"] else None}
                    for c in sorted(companies.values(), key=lambda c: (-c["applied"], c["company"]))]

    now = utcnow()
    follow_up = [{"application_id": f["id"], "company": f["company"], "title": f["title"],
                  "days_since_applied": _days(f["submitted_at"], now)}
                 for f in facts if not f["responded"] and f["submitted_at"] and (_days(f["submitted_at"], now) or 0) >= 14]
    suggestions = []
    if n < MIN_SAMPLE * 2:
        suggestions.append(f"Only {n} submitted application(s) so far. Comparisons become meaningful after about "
                           f"{MIN_SAMPLE} per variant; until then the numbers below are a log, not a verdict.")
    for e in experiments:
        if e["verdict"] == "difference":
            suggestions.append(e["text"])
    if follow_up:
        suggestions.append(f"{len(follow_up)} application(s) have had no response for 14+ days - a short, polite "
                           "follow-up can help (JobHunter drafts nothing without your approval).")
    if days:
        suggestions.append(f"Typical time to first response so far: {median(days)} days (from {len(days)} response(s)).")
    return {
        "generated_at": now, "min_sample": MIN_SAMPLE,
        "totals": {"submitted": n, "responses": resp, "interviews": itv,
                   "offers": sum(f["offer"] for f in facts), "rejections": sum(f["rejected"] for f in facts),
                   "response_rate": _rate(resp, n), "interview_rate": _rate(itv, n),
                   "interview_conversion": _rate(itv, resp), "median_days_to_response": median(days) if days else None},
        "dimensions": DIMENSIONS, "by": by, "companies": company_rows, "experiments": experiments,
        "follow_up": follow_up, "suggestions": suggestions,
    }
