"""Application CRM (Phase 7): frozen records, archived document copies, duplicate checks, search.

When an application becomes "submitted", archive() freezes it:
- copies of the exact files that went out (resume, cover letter, e-mail, screenshots) are written to
  data/applications/app-<id>/submitted/, marked read-only, with their SHA-256;
- `record` stores the vacancy as it was (title, location, full original description, links, marketplace,
  listing ids, dates, match score), the company research and trust assessment at that moment, the
  application method, form answers, approval snapshot and submission evidence.
Later edits to your profile, resumes or the vacancy never change an archived record.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, ApplicationEvent, Company, CoverLetter, EmailMessage, Job, JobListing, JobSource, Resume
from app.services import marketplaces as M
from app.services.discovery import norm_company, norm_title

RECORD_VERSION = 1
# the statuses of the CRM pipeline, in order (vacancy-level ones first)
PIPELINE = ("discovered", "shortlisted", "awaiting_approval", "approved", "submitted", "response_received",
            "interview_scheduled", "interview_completed", "offer", "rejected", "withdrawn", "listing_expired")
CLOSED = ("withdrawn", "listing_expired", "failed")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def archive_dir(app_id: int) -> Path:
    from app.services.applications import app_dir
    d = app_dir(app_id) / "submitted"
    d.mkdir(parents=True, exist_ok=True)
    return d


def marketplace_of(db: Session, app: Application | None, job: Job) -> str | None:
    """Where you applied / found it: marketplace key of the target page, else the vacancy's first source."""
    if app is not None:
        mk = M.marketplace_for_url(app.target_url)
        if mk:
            return mk
    return M.marketplace_for_url(job.apply_url) or M.marketplace_for_url(job.url) or job.source


def _files(db: Session, app: Application) -> list[tuple[str, Path]]:
    from app.services.applications import app_dir
    out: list[tuple[str, Path]] = []
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    c = db.get(CoverLetter, app.cover_letter_id) if app.cover_letter_id else None
    for kind, obj in (("resume", r), ("cover_letter", c)):
        if obj:
            for attr in ("pdf_path", "docx_path"):
                p = getattr(obj, attr, None)
                if p and Path(p).is_file():
                    out.append((kind, Path(p)))
    for kind, p in (("email", app_dir(app.id) / "application-email.eml"),
                    ("form_screenshot", Path(app.screenshot_path) if app.screenshot_path else None),
                    ("result_screenshot", Path(app.result_screenshot_path) if app.result_screenshot_path else None)):
        if p and p.is_file():
            out.append((kind, p))
    return out


def _job_snapshot(db: Session, job: Job) -> dict[str, Any]:
    listings = [{"source": src.key, "external_id": li.external_id, "url": li.url}
                for li, src in db.execute(select(JobListing, JobSource).join(JobSource, JobSource.id == JobListing.source_id)
                                          .where(JobListing.job_id == job.id))]
    return {"id": job.id, "title": job.title, "company": job.company, "location": job.location,
            "work_arrangement": job.remote, "employment_type": job.employment_type, "salary": job.salary,
            "url": job.url, "apply_url": job.apply_url, "source": job.source, "listings": listings,
            "discovered_at": job.created_at, "posted_at": job.posted_at, "match_score": job.match_score,
            "language": job.language, "description": job.description, "trust_level": job.trust_level}


def _company_snapshot(db: Session, cid: int | None) -> dict[str, Any] | None:
    c = db.get(Company, cid) if cid else None
    if not c:
        return None
    return {"id": c.id, "name": c.name, "website": c.website, "domain": c.domain, "summary": c.summary,
            "trust_level": c.trust_override or c.trust_level, "trust_reasons": c.trust_reasons,
            "flags": c.flags, "evidence": c.evidence, "research_status": c.research_status,
            "city": c.city, "country": c.country, "employees": c.employees, "founded": c.founded}


def archive(db: Session, app: Application) -> dict[str, Any]:
    """Freeze the application (idempotent: an archived record is never rewritten)."""
    if app.archived_at and app.record:
        return app.record
    job = db.get(Job, app.job_id)
    d = archive_dir(app.id)
    docs = []
    for kind, src in _files(db, app):
        dst = d / src.name
        if not dst.exists():
            shutil.copy2(src, dst)
            os.chmod(dst, stat.S_IREAD)  # read-only copy
        docs.append({"kind": kind, "name": dst.name, "archive_path": str(dst), "original_path": str(src),
                     "sha256": _sha(dst), "bytes": dst.stat().st_size})
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    c = db.get(CoverLetter, app.cover_letter_id) if app.cover_letter_id else None
    fields = [{k: f.get(k) for k in ("label", "kind", "value", "source", "user_confirmed")}
              for f in app.fields or [] if f.get("value") not in (None, "", False)]
    rec = {
        "record_version": RECORD_VERSION, "frozen_at": utcnow(),
        "job": _job_snapshot(db, job), "company": _company_snapshot(db, app.company_id or job.company_id),
        "application": {"id": app.id, "method": app.method, "target_url": app.target_url,
                        "marketplace": marketplace_of(db, app, job), "recipient": app.recipient,
                        "recipient_source": app.recipient_source, "email_subject": app.email_subject,
                        "email_body": app.email_body, "form_answers": fields, "approved_at": app.approved_at,
                        "approval_snapshot": app.approval_snapshot, "submitted_at": app.submitted_at,
                        "submission_evidence": app.submission_evidence},
        "documents": docs,
        "versions": {"resume": {"id": r.id, "version": r.version, "template": r.template,
                                "generation_method": r.generation_method} if r else None,
                     "cover_letter": {"id": c.id, "version": c.version, "language": c.language,
                                      "text": c.text} if c else None},
    }
    rec = json.loads(json.dumps(rec, default=lambda o: o.isoformat() if isinstance(o, datetime) else str(o)))
    (d / "record.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    app.record, app.archived_at = rec, utcnow()
    return rec


def export_zip(db: Session, app: Application) -> bytes:
    """The complete record as a ZIP: record.json, history, linked e-mails and the archived files."""
    from app.services.applications import SENT
    if app.status in SENT and not app.archived_at:
        archive(db, app)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        events = [{"ts": e.ts.isoformat(), "kind": e.kind, "actor": e.actor, "message": e.message}
                  for e in db.scalars(select(ApplicationEvent).where(ApplicationEvent.application_id == app.id)
                                      .order_by(ApplicationEvent.id))]
        mails = [{"direction": m.direction, "from": m.from_addr, "subject": m.subject,
                  "sent_at": m.sent_at.isoformat() if m.sent_at else None, "classification": m.classification}
                 for m in db.scalars(select(EmailMessage).where(EmailMessage.application_id == app.id))]
        z.writestr("record.json", json.dumps(app.record or {"note": "not submitted yet - nothing frozen"},
                                              ensure_ascii=False, indent=2))
        z.writestr("history.json", json.dumps(events, ensure_ascii=False, indent=2))
        z.writestr("emails.json", json.dumps(mails, ensure_ascii=False, indent=2))
        if app.record:
            z.writestr("job-description.txt", app.record["job"].get("description") or "")
        for doc in (app.record or {}).get("documents", []):
            p = Path(doc["archive_path"])
            if p.is_file():
                z.write(p, f"documents/{p.name}")
    return buf.getvalue()


def find_duplicates(db: Session, job: Job) -> list[dict[str, Any]]:
    """Applications (active or sent) for the SAME position under another vacancy record, e.g. the same job
    seen on two marketplaces: same company and a near-identical title."""
    from app.services.applications import ACTIVE
    from app.services.applications import SENT as S
    nc, nt = norm_company(job.company), norm_title(job.title)
    if not nc:
        return []
    out = []
    q = (select(Application, Job).join(Job, Job.id == Application.job_id)
         .where(Application.job_id != job.id, Application.status.in_(ACTIVE + S)))
    for a, j in db.execute(q):
        if norm_company(j.company) != nc:
            continue
        if fuzz.token_sort_ratio(norm_title(j.title), nt) >= 90:
            out.append({"application_id": a.id, "status": a.status, "title": j.title, "company": j.company,
                        "submitted_at": a.submitted_at, "marketplace": marketplace_of(db, a, j)})
    return out


def search(db: Session, *, q: str | None = None, company: str | None = None, title: str | None = None,
           status: list[str] | None = None, marketplace: str | None = None, location: str | None = None,
           applied_from: datetime | None = None, applied_to: datetime | None = None,
           sort: str = "updated", limit: int = 50, offset: int = 0) -> tuple[list[Application], int]:
    stmt = select(Application).join(Job, Job.id == Application.job_id)
    like = lambda s: f"%{s.strip().lower()}%"  # noqa: E731
    if q and q.strip():
        mail_hit = select(EmailMessage.application_id).where(
            EmailMessage.application_id.isnot(None),
            or_(func.lower(EmailMessage.subject).like(like(q)), func.lower(EmailMessage.from_addr).like(like(q))))
        stmt = stmt.where(or_(func.lower(Job.company).like(like(q)), func.lower(Job.title).like(like(q)),
                              func.lower(Job.description).like(like(q)), func.lower(Job.location).like(like(q)),
                              func.lower(func.coalesce(Application.notes, "")).like(like(q)),
                              func.lower(func.coalesce(Application.recipient, "")).like(like(q)),
                              Application.id.in_(mail_hit)))
    if company:
        stmt = stmt.where(func.lower(Job.company).like(like(company)))
    if title:
        stmt = stmt.where(func.lower(Job.title).like(like(title)))
    if location:
        stmt = stmt.where(func.lower(func.coalesce(Job.location, "")).like(like(location)))
    if status:
        stmt = stmt.where(Application.status.in_(status))
    if applied_from:
        stmt = stmt.where(Application.submitted_at >= applied_from)
    if applied_to:
        stmt = stmt.where(Application.submitted_at <= applied_to)
    order = {"applied": Application.submitted_at.desc(), "company": func.lower(Job.company),
             "status": Application.status}.get(sort, Application.updated_at.desc())
    rows = list(db.scalars(stmt.order_by(order, Application.id.desc())))
    if marketplace:  # derived from URLs, so filtered here
        rows = [a for a in rows if marketplace_of(db, a, db.get(Job, a.job_id)) == marketplace]
    return rows[offset:offset + limit], len(rows)


def pipeline_counts(db: Session) -> dict[str, int]:
    by = dict(db.execute(select(Application.status, func.count()).group_by(Application.status)).all())
    jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    out = {s: int(by.get(s, 0)) for s in PIPELINE}
    out["discovered"] = int(sum(v for k, v in jobs.items() if k not in ("merged",)))
    out["shortlisted"] = int(jobs.get("saved", 0))
    out["awaiting_approval"] = int(sum(by.get(s, 0) for s in ("awaiting_approval", "needs_you", "manual_ready",
                                                                "draft", "preparing", "submission_unclear")))
    return out
