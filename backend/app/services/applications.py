"""Applications: channel choice, history, approval snapshots.

Rules enforced here (and re-checked by the Application Agent right before any external action):
* a high-risk vacancy needs your reviewed warning first (risk gate);
* marketplace sites (LinkedIn, Indeed, StepStone, XING, Wellfound, yours) are never automated -> you apply there;
* an e-mail goes only to an address found in the vacancy text, in a reply from the employer, or one you entered
  and said where it came from;
* what you approve is frozen (fields, values, files with checksums, recipient, text). Any later change voids
  the approval. An application is "submitted" only with evidence (confirmation page, sent e-mail, or your word).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import Application, ApplicationEvent, CoverLetter, Job, Resume
from app.services.form_fill import readiness
from app.services.marketplaces import marketplace_for_url
from app.services.vacancy_risk import FREEMAIL, emails_in, registrable_domain

ACTIVE = ("draft", "preparing", "awaiting_approval", "approved", "submitting", "needs_you", "manual_ready",
          "submission_unclear")
SENT = ("submitted", "response_received", "interview_scheduled", "interview_completed", "offer", "rejected")
CRM = ("response_received", "interview_scheduled", "interview_completed", "offer", "rejected", "withdrawn",
       "listing_expired")
METHODS = ("employer_form", "email", "marketplace_manual", "manual")


def app_dir(app_id: int) -> Path:
    d = get_settings().data_dir / "applications" / f"app-{app_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def event(db: Session, app: Application, kind: str, message: str, actor: str = "agent",
          details: dict[str, Any] | None = None) -> None:
    db.add(ApplicationEvent(application_id=app.id, kind=kind, actor=actor, message=message[:2000], details=details))


def recipients_in_vacancy(job: Job) -> list[str]:
    return [e for e in emails_in(job.description or "")
            if not re.match(r"^(no-?reply|noreply|donotreply|privacy|datenschutz)@", e)]


def suggest(job: Job) -> dict[str, Any]:
    """Recommend how to apply. You can always choose another channel."""
    url = job.apply_url or job.url
    if getattr(job, "source", None) == "recruiter_post" and not job.apply_url and recipients_in_vacancy(job):
        # the post asks for an e-mail application; the post link (e.g. LinkedIn) is only where you saw it
        return {"method": "email", "target_url": job.url, "recipients": recipients_in_vacancy(job), "marketplace": None}
    if _on_job_board(url):  # Himalayas / Remotive pages: you click through to the employer yourself
        return {"method": "marketplace_manual", "target_url": job.url or url, "recipients": recipients_in_vacancy(job),
                "marketplace": None}
    mk = marketplace_for_url(url)
    mails = recipients_in_vacancy(job)
    if job.apply_url and not marketplace_for_url(job.apply_url):
        return {"method": "employer_form", "target_url": job.apply_url, "recipients": mails, "marketplace": None}
    if mk:
        return {"method": "marketplace_manual", "target_url": url, "recipients": mails, "marketplace": mk}
    if mails:
        return {"method": "email", "target_url": url, "recipients": mails, "marketplace": None}
    return {"method": "employer_form" if url else "manual", "target_url": url, "recipients": [], "marketplace": None}


JOB_BOARDS = ("himalayas.app", "remotive.com")


def _on_job_board(url: str | None) -> bool:
    host = (re.match(r"^https?://([^/?#]+)", url or "") or [None, ""])[1].lower()
    return any(host == d or host.endswith("." + d) for d in JOB_BOARDS)


def check_target(method: str, url: str | None) -> None:
    if method == "employer_form":
        if not url or not re.match(r"^https?://", url):
            raise ValueError("an employer application form needs its web address (https://…)")
        if _on_job_board(url):
            raise ValueError(f"{url.split('/')[2]} is a job board, not the employer's form. Open it, click Apply, and "
                             "use the employer's form address - or apply there yourself.")
        mk = marketplace_for_url(url)
        if mk:
            raise ValueError(f"{url.split('/')[2]} is a job marketplace ({mk}). JobHunter does not automate "
                             "marketplaces: choose “Apply on the marketplace yourself”.")


def check_recipient(db: Session, app: Application, job: Job) -> list[str]:
    """Problems with the e-mail recipient (empty = acceptable). Never a guessed address."""
    from app.models import EmailMessage

    r = (app.recipient or "").strip().lower()
    if not r or not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", r):
        return ["no valid recipient address"]
    src = app.recipient_source or ""
    if src == "vacancy":
        return [] if r in [x.lower() for x in recipients_in_vacancy(job)] else ["the address is not in the vacancy text"]
    if src.startswith("reply:"):
        m = db.get(EmailMessage, int(src[6:])) if src[6:].isdigit() else None
        return [] if m and m.direction == "in" and (m.from_addr or "").lower() == r else \
            ["the address is not the sender of the referenced e-mail"]
    if src.startswith("user:"):
        return [] if len(src[5:].strip()) >= 5 else ["say where you got this address (e.g. 'phone call with Ms Weber')"]
    return ["the address has no recorded source"]


def recipient_warnings(app: Application, job: Job, company_domain: str | None) -> list[str]:
    r = (app.recipient or "").lower()
    w = []
    dom = r.split("@")[-1] if "@" in r else ""
    if dom in FREEMAIL:
        w.append(f"{dom} is a free-mail address, not a company domain")
    if company_domain and dom and registrable_domain(dom) != registrable_domain(company_domain):
        w.append(f"{dom} differs from the company website domain {company_domain}")
    return w


def documents(db: Session, app: Application) -> list[dict[str, Any]]:
    docs = []
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    if r and r.pdf_path:
        docs.append({"kind": "resume", "id": r.id, "path": r.pdf_path, "name": Path(r.pdf_path).name, "sha256": r.pdf_sha256,
                     "version": r.version, "checks": _checks(r.qa_report)})
    c = db.get(CoverLetter, app.cover_letter_id) if app.cover_letter_id else None
    if c and c.pdf_path:
        docs.append({"kind": "cover_letter", "id": c.id, "path": c.pdf_path, "name": Path(c.pdf_path).name,
                     "sha256": c.pdf_sha256, "version": c.version, "checks": _checks(c.qa_report)})
    return docs


def _checks(qa: dict | None) -> list[str]:
    """Fact-check and proofreading notes to show next to a document (advisory, never blocking)."""
    qa = qa or {}
    out = [f"Removed (not in your verified profile): '{i.get('text', '')[:90]}'" for i in qa.get("issues", [])
           if isinstance(i, dict) and i.get("text")]
    return out + [w for w in qa.get("warnings", []) if not w.startswith("AI writing unavailable")][:20]


def snapshot(db: Session, app: Application) -> dict[str, Any]:
    """Everything that leaves your computer for this application."""
    fields = [{k: f.get(k) for k in ("jid", "label", "kind", "value", "source", "user_confirmed")}
              for f in app.fields or [] if f.get("value") not in (None, "", False) or f.get("status") == "declaration"]
    return {"method": app.method, "target_url": app.target_url, "recipient": app.recipient,
            "subject": app.email_subject, "body": app.email_body, "fields": fields,
            "form_fingerprint": app.form_fingerprint,
            "documents": [{k: d[k] for k in ("kind", "name", "sha256")} for d in documents(db, app)]}


def snapshot_hash(snap: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, default=str).encode()).hexdigest()


def approval_problems(db: Session, app: Application, job: Job) -> list[str]:
    from app.services.companies import risk_gate

    probs = []
    gate = risk_gate(job)
    if not gate["allowed"]:
        probs.append("high-risk vacancy: review the warning on the vacancy first")
    if app.method == "employer_form":
        if not app.fields:
            probs.append("the form has not been read yet (prepare first)")
        probs += readiness(app.fields or [])
    elif app.method == "email":
        probs += check_recipient(db, app, job)
        if not (app.email_subject or "").strip() or not (app.email_body or "").strip():
            probs.append("subject and message are required")
    else:
        probs.append("you apply on this channel yourself; use “I submitted it” afterwards")
    if not app.resume_id:
        probs.append("no resume attached")
    return probs


def void_approval(db: Session, app: Application, why: str) -> None:
    if app.status == "approved":
        app.status, app.approved_at, app.approval_snapshot = "awaiting_approval", None, None
        event(db, app, "approval_voided", f"Approval withdrawn: {why}", "system")


def latest_resume(db: Session, job_id: int) -> Resume | None:
    return db.scalar(select(Resume).where(Resume.job_id == job_id, Resume.status != "archived",
                                          Resume.qa_passed.isnot(False)).order_by(Resume.id.desc()))


def latest_cover(db: Session, job_id: int) -> CoverLetter | None:
    return db.scalar(select(CoverLetter).where(CoverLetter.job_id == job_id).order_by(CoverLetter.id.desc()))


def email_text(job: Job, name: str, lang: str) -> tuple[str, str]:
    """A short cover e-mail. Only framing sentences; facts are in the attached documents."""
    if lang == "de":
        return (f"Bewerbung: {job.title}",
                f"Sehr geehrte Damen und Herren,\n\nanbei sende ich Ihnen meine Bewerbung für die Position "
                f"{job.title}. Lebenslauf und Anschreiben finden Sie im Anhang.\n\nÜber eine Rückmeldung freue ich "
                f"mich.\n\nMit freundlichen Grüßen\n{name}")
    return (f"Application: {job.title}",
            f"Dear Hiring Team,\n\nplease find attached my application for the position of {job.title}, "
            f"including my resume and cover letter.\n\nI look forward to hearing from you.\n\nKind regards,\n{name}")


def mark(db: Session, app: Application, status: str, message: str, actor: str = "agent",
         details: dict[str, Any] | None = None) -> None:
    old = app.status
    app.status = status
    app.updated_at = utcnow()
    event(db, app, "status", f"{old} → {status}: {message}", actor, details)
    if status == "submitted" and not app.archived_at:
        from app.services.crm import archive
        app.submitted_at = app.submitted_at or utcnow()
        app.documents = documents(db, app)
        archive(db, app)
        event(db, app, "archived", f"Record frozen: {len(app.record['documents'])} file(s) archived read-only", "system")
    if status in ("response_received", "interview_scheduled", "interview_completed", "offer"):
        from app.services.interview_prep import activate
        db.flush()
        if activate(db, app, f"status: {status}"):
            event(db, app, "interview_prep", "Interview preparation started automatically", "system")
