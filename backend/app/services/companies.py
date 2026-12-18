"""Company records, job<->company linking and vacancy-level trust (database side)."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Company, Job, JobListing, JobSource
from app.services.company_research import (LEVEL_LABEL, LEVELS, Research, assess, summarize, worse)
from app.services.discovery import norm_company
from app.services.vacancy_risk import SEVERITY_RANK, scan_vacancy

UNKNOWN = {"", "unknown company", "confidential", "vertraulich", "anonym", "n a"}


def company_for(s: Session, name: str) -> Company | None:
    n = norm_company(name)
    if n in UNKNOWN:
        return None
    c = s.scalar(select(Company).where(Company.norm_name == n))
    if not c:
        c = Company(name=" ".join(name.split())[:300], norm_name=n, evidence=[], flags=[], trust_reasons=[],
                    manual_checks={}, research_status="pending")
        s.add(c)
        s.flush()
    return c


def effective_level(c: Company | None) -> str | None:
    if c is None:
        return None
    return c.trust_override or c.trust_level


def refresh_job_risk(s: Session, job: Job, company: Company | None = None) -> None:
    """Scan the vacancy text and combine with the company assessment."""
    if company is None and job.company_id:
        company = s.get(Company, job.company_id)
    flags = scan_vacancy(job.title, job.description, job.company, job.apply_url, company.domain if company else None)
    flags.sort(key=lambda f: -SEVERITY_RANK[f["severity"]])
    job.risk_flags = flags
    level = effective_level(company)
    if any(f["severity"] == "critical" for f in flags):
        level = "high_risk"
    elif any(f["severity"] == "major" for f in flags):
        level = worse(level or "suspicious", "suspicious")
    job.trust_level = level  # None = company not researched yet and nothing alarming in the text


def link_job(s: Session, job: Job) -> Company | None:
    c = company_for(s, job.company)
    job.company_id = c.id if c else None
    refresh_job_risk(s, job, c)
    return c


def link_all(s: Session) -> int:
    """Startup: link jobs that have no company yet (backfill after migration 0004) and re-scan open
    vacancies, so improved fraud rules apply to stored jobs too. Local text checks only. Idempotent."""
    n = 0
    for job in s.scalars(select(Job).where(Job.status != "merged")):
        if job.company_id is None:
            n += link_job(s, job) is not None
        elif job.status in ("active", "saved"):
            refresh_job_risk(s, job)
    return n


def jobs_payload(s: Session, c: Company) -> list[dict[str, Any]]:
    out = []
    for j in s.scalars(select(Job).where(Job.company_id == c.id, Job.status != "merged")):
        srcs = [{"key": src.key, "kind": src.kind} for src in s.scalars(
            select(JobSource).join(JobListing, JobListing.source_id == JobSource.id).where(JobListing.job_id == j.id))]
        out.append({"id": j.id, "title": j.title, "url": j.url, "apply_url": j.apply_url,
                    "description": j.description or "", "location": j.location, "sources": srcs})
    return out


def apply_research(s: Session, c: Company, res: Research) -> None:
    for k, v in res.facts.items():
        if v is None:
            continue
        if k in ("website", "website_source") and c.website_source == "user":
            continue  # never replace a website you entered
        setattr(c, k, v)
    c.evidence, c.flags = res.evidence, res.flags
    c.researched_at = utcnow()
    c.research_status = "partial" if res.partial else "done"
    c.research_error = None
    c.manual_checks = c.manual_checks or {}
    c.trust_level, c.trust_reasons = assess(res.signals, res.flags, c.manual_checks)
    c.manual_checks = {**c.manual_checks, "_signals": res.signals}  # keep inputs to re-assess after manual checks
    _finish(s, c)


def reassess(s: Session, c: Company) -> None:
    """After a manual check or override: recompute without new network requests."""
    if c.research_status in ("done", "partial"):
        c.trust_level, c.trust_reasons = assess((c.manual_checks or {}).get("_signals", {}), c.flags or [],
                                                c.manual_checks or {})
    elif (c.manual_checks or {}).get("reported_scam"):
        c.trust_level, c.trust_reasons = "high_risk", ["You marked this company as fraudulent."]
    _finish(s, c)


def _finish(s: Session, c: Company) -> None:
    jobs = list(s.scalars(select(Job).where(Job.company_id == c.id, Job.status != "merged")))
    for j in jobs:
        refresh_job_risk(s, j, c)
    level = effective_level(c)
    if level:
        facts = {k: getattr(c, k) for k in ("legal_name", "website", "domain", "register_number", "register_court",
                                             "vat_id", "lei", "city", "country", "employees", "founded")}
        reasons = list(c.trust_reasons or [])
        if c.trust_override:
            reasons = [f"Set by you: {LEVEL_LABEL[c.trust_override]}" + (f" - {c.override_note}" if c.override_note else "")] + reasons
        c.summary = summarize(c.name, facts, level, reasons, c.flags or [], len(jobs), c.researched_at)


def risk_gate(job: Job) -> dict[str, Any]:
    """Applications (Phase 6) and tailored resumes for high-risk vacancies need an explicit review."""
    if job.trust_level != "high_risk":
        return {"allowed": True, "requires_ack": False}
    reasons = [f["title"] for f in (job.risk_flags or []) if f["severity"] == "critical"] or \
              ["The company was assessed as high risk."]
    return {"allowed": job.risk_ack_at is not None, "requires_ack": True, "acknowledged_at": job.risk_ack_at,
            "reasons": reasons}


def level_rank(level: str | None) -> int:
    return LEVELS.index(level) if level in LEVELS else 2
