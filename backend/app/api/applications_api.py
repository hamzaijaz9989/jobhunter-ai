"""Applications, approvals, cover letters, saved answers, marketplaces & accounts, Gmail, browser."""
from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.engine import engine
from app.core.logs import audit
from app.core.secrets import secrets
from app.db import get_db, session_scope, utcnow
from app.models import (Application, ApplicationEvent, Company, CoverLetter, EmailMessage, Job, JobListing, JobSource,
                        Marketplace, SavedAnswer)
from app.services import applications as A
from app.services import crm
from app.services import gmail as G
from app.services import marketplaces as M
from app.services.companies import effective_level, risk_gate

router = APIRouter(prefix="/api", tags=["applications"])


def _404(what: str = "not found"):
    raise HTTPException(404, what)


def startup() -> None:
    with session_scope() as s:
        M.seed(s)
        # The engine is not running yet, so anything still "submitting" was cut off by a stop or crash.
        for a in s.scalars(select(Application).where(Application.status == "submitting")):
            A.mark(s, a, "submission_unclear", "JobHunter stopped during the submission - check the employer's page "
                                               "and your e-mail before trying again")


# ================================================================ applications
def _app(a: Application, db: Session, full: bool = False) -> dict[str, Any]:
    job = db.get(Job, a.job_id)
    d: dict[str, Any] = {
        "id": a.id, "job_id": a.job_id, "status": a.status, "method": a.method, "target_url": a.target_url,
        "title": job.title if job else None, "company": job.company if job else None,
        "trust_level": job.trust_level if job else None, "created_at": a.created_at, "updated_at": a.updated_at,
        "approved_at": a.approved_at, "submitted_at": a.submitted_at, "needs_you_reason": a.needs_you_reason,
        "recipient": a.recipient, "location": job.location if job else None,
        "marketplace": crm.marketplace_of(db, a, job) if job else None, "interview_at": a.interview_at,
        "archived": bool(a.archived_at), "open_items": len(A.approval_problems(db, a, job)) if job and a.method in
        ("employer_form", "email") and a.status in ("awaiting_approval", "needs_you") else 0}
    if not full:
        return d
    comp = db.get(Company, a.company_id) if a.company_id else None
    d.update({
        "job": {"id": job.id, "title": job.title, "company": job.company, "location": job.location, "url": job.url,
                "apply_url": job.apply_url, "match_score": job.match_score, "risk_gate": risk_gate(job)},
        "company_info": comp and {"id": comp.id, "name": comp.name, "trust_level": effective_level(comp),
                                  "website": comp.website, "domain": comp.domain, "summary": comp.summary},
        "fields": a.fields or [], "form_fingerprint": a.form_fingerprint, "recipient_source": a.recipient_source,
        "email_subject": a.email_subject, "email_body": a.email_body, "gmail_draft_id": a.gmail_draft_id,
        "documents": [{k: x.get(k) for k in ("kind", "id", "name", "sha256", "version", "checks")} for x in A.documents(db, a)],
        "archived_documents": [{k: x[k] for k in ("kind", "name", "sha256", "bytes")} for x in (a.record or {}).get("documents", [])],
        "submitted_documents": a.documents if a.status in A.SENT else None,
        "screenshot": bool(a.screenshot_path and Path(a.screenshot_path).exists()),
        "result_screenshot": bool(a.result_screenshot_path and Path(a.result_screenshot_path).exists()),
        "eml": (A.app_dir(a.id) / "application-email.eml").exists(),
        "submission_evidence": a.submission_evidence, "approval_snapshot": a.approval_snapshot,
        "problems": A.approval_problems(db, a, job) if a.method in ("employer_form", "email") else [],
        "recipient_warnings": A.recipient_warnings(a, job, comp.domain if comp else None) if a.recipient else [],
        "vacancy_recipients": A.recipients_in_vacancy(job),
        "events": [{"ts": e.ts, "kind": e.kind, "actor": e.actor, "message": e.message}
                   for e in db.scalars(select(ApplicationEvent).where(ApplicationEvent.application_id == a.id)
                                       .order_by(ApplicationEvent.id.desc()))],
        "emails": [{"id": m.id, "direction": m.direction, "from": m.from_addr, "subject": m.subject, "sent_at": m.sent_at,
                    "classification": m.classification} for m in db.scalars(
            select(EmailMessage).where(EmailMessage.application_id == a.id).order_by(EmailMessage.id.desc()))],
        "marketplace": M.marketplace_for_url(a.target_url),
        "record": a.record, "archived_at": a.archived_at, "notes": a.notes, "experiment_tag": a.experiment_tag,
        "duplicates": crm.find_duplicates(db, job) if job else [],
    })
    return d


@router.get("/applications")
def list_applications(db: Session = Depends(get_db), status: str | None = None, job_id: int | None = None,
                      q: str | None = Query(None, max_length=200), company: str | None = Query(None, max_length=200),
                      title: str | None = Query(None, max_length=200), location: str | None = Query(None, max_length=200),
                      marketplace: str | None = Query(None, max_length=120), applied_from: datetime | None = None,
                      applied_to: datetime | None = None, sort: Literal["updated", "applied", "company", "status"] = "updated",
                      limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    """Application history: search (company, title, description, notes, recipient, linked e-mails) and filters."""
    if job_id:
        rows = list(db.scalars(select(Application).where(Application.job_id == job_id).order_by(Application.id.desc())))
        total = len(rows)
    else:
        rows, total = crm.search(db, q=q, company=company, title=title, location=location, marketplace=marketplace,
                                 status=status.split(",") if status else None, applied_from=applied_from,
                                 applied_to=applied_to, sort=sort, limit=limit, offset=offset)
    by = dict(db.execute(select(Application.status, func.count()).group_by(Application.status)).all())
    return {"items": [_app(a, db) for a in rows], "total": total, "by_status": by,
            "pipeline": crm.pipeline_counts(db)}


@router.get("/applications/suggest/{job_id}")
def suggest_method(job_id: int, db: Session = Depends(get_db)):
    job = db.get(Job, job_id) or _404("job not found")
    return {**A.suggest(job), "risk_gate": risk_gate(job)}


@router.get("/applications/{aid}")
def get_application(aid: int, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if a.status in A.SENT and not a.archived_at:  # submitted before Phase 7: freeze it now
        crm.archive(db, a)
        A.event(db, a, "archived", "Record frozen (submitted before archiving existed)", "system")
    return _app(a, db, True)


class AppCreate(BaseModel):
    job_id: int
    method: Literal["employer_form", "email", "marketplace_manual", "manual"] | None = None
    target_url: str | None = Field(default=None, max_length=1000)
    recipient: str | None = Field(default=None, max_length=320)
    recipient_note: str | None = Field(default=None, max_length=300)
    # the same company + title already has an application from another listing: you confirm it is a different job
    confirm_different_position: bool = False


def _set_recipient(a: Application, job: Job, recipient: str | None, note: str | None) -> None:
    if recipient is None:
        return
    r = recipient.strip().lower()
    if not r:
        a.recipient, a.recipient_source = None, None
        return
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", r):
        raise HTTPException(400, "not a valid e-mail address")
    if r in [x.lower() for x in A.recipients_in_vacancy(job)]:
        a.recipient, a.recipient_source = r, "vacancy"
    elif note and note.strip().startswith("reply:"):
        a.recipient, a.recipient_source = r, note.strip()
    elif note and len(note.strip()) >= 5:
        a.recipient, a.recipient_source = r, "user:" + note.strip()
    else:
        raise HTTPException(400, "this address is not in the vacancy - say where you got it (recipient_note)")


def _enqueue(db: Session, aid: int, action: str) -> int:
    tid, _ = engine.enqueue("application", {"application_id": aid, "action": action}, priority=20 if action == "submit" else 40,
                            max_attempts=1 if action == "submit" else 2,
                            idempotency_key=f"application:{aid}:{action}:{utcnow().isoformat()}", db=db)
    return tid


@router.post("/applications")
def create_application(body: AppCreate, db: Session = Depends(get_db)):
    job = db.get(Job, body.job_id) or _404("job not found")
    if job.status == "merged":
        raise HTTPException(409, f"this vacancy was merged into #{job.merged_into_id}")
    gate = risk_gate(job)
    if not gate["allowed"]:
        raise HTTPException(409, "High-risk vacancy: review the warning on the vacancy first (" + "; ".join(gate["reasons"]) + ")")
    existing = db.scalar(select(Application).where(Application.job_id == job.id,
                                                   Application.status.in_(A.ACTIVE + A.SENT)))
    if existing:
        raise HTTPException(409, f"there is already an application for this vacancy (#{existing.id}, {existing.status})")
    dups = crm.find_duplicates(db, job)
    if dups and not body.confirm_different_position:
        d0 = dups[0]
        raise HTTPException(409, f"possible duplicate: application #{d0['application_id']} ({d0['status']}) for "
                                 f"'{d0['title']}' at {d0['company']}"
                                 f"{' via ' + d0['marketplace'] if d0.get('marketplace') else ''}. If this is a "
                                 f"different position, confirm it (confirm_different_position).")
    sug = A.suggest(job)
    method = body.method or sug["method"]
    target = body.target_url or (job.apply_url or job.url if method != "employer_form" else sug["target_url"])
    try:
        A.check_target(method, target)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    a = Application(job_id=job.id, company_id=job.company_id, method=method, target_url=target, status="draft",
                    fields=[], documents=[])
    db.add(a)
    db.flush()
    if method == "email":
        _set_recipient(a, job, body.recipient, body.recipient_note)
    A.event(db, a, "created", f"Application created ({method.replace('_', ' ')})", "user",
            {"target_url": target, "suggested": sug["method"]})
    if dups:
        A.event(db, a, "duplicate_confirmed", "You confirmed this is a different position than application(s) "
                + ", ".join(f"#{d['application_id']}" for d in dups), "user")
    if job.status == "active":
        job.status = "saved"
    tid = _enqueue(db, a.id, "prepare")
    audit("user", "application.create", f"application:{a.id}", {"job_id": job.id, "method": method}, db=db)
    return {**_app(a, db, True), "task_id": tid, "engine": engine.state}


@router.post("/applications/{aid}/prepare")
def prepare(aid: int, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if a.status in A.SENT or a.status in ("submitting", "withdrawn"):
        raise HTTPException(409, f"application is {a.status}")
    A.void_approval(db, a, "prepared again")
    tid = _enqueue(db, aid, "prepare")
    return {"task_id": tid, "engine": engine.state}


class FieldAnswer(BaseModel):
    jid: str
    value: Any = None
    confirmed: bool | None = None  # declarations: your explicit yes / no


class AppPatch(BaseModel):
    fields: list[FieldAnswer] | None = None
    recipient: str | None = None
    recipient_note: str | None = Field(default=None, max_length=300)
    email_subject: str | None = Field(default=None, max_length=300)
    email_body: str | None = Field(default=None, max_length=20000)
    method: Literal["employer_form", "email", "marketplace_manual", "manual"] | None = None
    target_url: str | None = Field(default=None, max_length=1000)


@router.patch("/applications/{aid}")
def patch_application(aid: int, body: AppPatch, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if a.status in A.SENT or a.status in ("submitting", "withdrawn"):
        raise HTTPException(409, f"application is {a.status} and can no longer be edited")
    job = db.get(Job, a.job_id)
    changed: list[str] = []
    if body.method or body.target_url:
        method, target = body.method or a.method, body.target_url or a.target_url
        try:
            A.check_target(method, target)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        a.method, a.target_url, a.fields, a.form_fingerprint = method, target, [], None
        a.status = "draft"
        changed.append("channel")
    if body.fields:
        by = {f["jid"]: f for f in (a.fields or [])}
        new = [dict(f) for f in a.fields or []]
        idx = {f["jid"]: i for i, f in enumerate(new)}
        for ans in body.fields:
            f = by.get(ans.jid) or _404(f"unknown field {ans.jid}")
            g = new[idx[ans.jid]]
            if f["status"] == "declaration":
                if ans.confirmed is None:
                    raise HTTPException(400, "declarations need confirmed: true or false")
                g.update(user_confirmed=bool(ans.confirmed), value=bool(ans.confirmed), source="user")
            else:
                v = ans.value
                if f["kind"] == "file":
                    raise HTTPException(400, "file fields use the attached resume / cover letter")
                if f["kind"] in ("select", "radio") and v not in (None, "") and \
                        str(v) not in [str(o.get("value")) for o in f.get("options") or []]:
                    raise HTTPException(400, f"“{v}” is not an option of “{f.get('label')}”")
                if isinstance(v, str) and len(v) > 10000:
                    raise HTTPException(400, "answer too long")
                g.update(value=v, source="user", status="filled" if v not in (None, "", False) else
                         ("needs_user" if f.get("required") else "empty"))
        a.fields = new
        changed.append("answers")
    if body.recipient is not None:
        _set_recipient(a, job, body.recipient, body.recipient_note)
        changed.append("recipient")
    if body.email_subject is not None:
        a.email_subject = body.email_subject.strip()
        changed.append("subject")
    if body.email_body is not None:
        a.email_body = body.email_body.strip()
        changed.append("message")
    if changed:
        A.void_approval(db, a, f"you changed: {', '.join(changed)}")
        A.event(db, a, "edited", f"You changed: {', '.join(changed)}", "user")
        audit("user", "application.edit", f"application:{aid}", {"changed": changed}, db=db)
    return _app(a, db, True)


class ApproveIn(BaseModel):
    confirm: Literal[True]
    note: str | None = Field(default=None, max_length=500)


@router.post("/applications/{aid}/approve")
def approve(aid: int, body: ApproveIn, db: Session = Depends(get_db)):
    """Your explicit approval of exactly what is shown. The submission starts afterwards (engine running)."""
    a = db.get(Application, aid) or _404("application not found")
    if a.status not in ("awaiting_approval", "needs_you"):
        raise HTTPException(409, f"cannot approve an application that is {a.status}")
    job = db.get(Job, a.job_id)
    probs = A.approval_problems(db, a, job)
    if probs:
        raise HTTPException(409, {"message": "not ready to approve", "problems": probs})
    snap = A.snapshot(db, a)
    a.approval_snapshot = {"hash": A.snapshot_hash(snap), "content": snap, "note": body.note}
    a.approved_at = utcnow()
    a.needs_you_reason = None
    A.mark(db, a, "approved", "approved by you", "user", {"hash": a.approval_snapshot["hash"]})
    audit("user", "application.approved", f"application:{aid}",
          {"method": a.method, "target": a.target_url, "recipient": a.recipient, "hash": a.approval_snapshot["hash"],
           "documents": snap["documents"]}, db=db)
    tid = _enqueue(db, aid, "submit")
    return {**_app(a, db, True), "task_id": tid, "engine": engine.state}


@router.delete("/applications/{aid}/approve")
def withdraw_approval(aid: int, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if a.status != "approved":
        raise HTTPException(409, f"application is {a.status}")
    A.void_approval(db, a, "withdrawn by you")
    audit("user", "application.approval_withdrawn", f"application:{aid}", None, db=db)
    return _app(a, db, True)


class ConfirmIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)
    evidence_url: str | None = Field(default=None, max_length=1000)


@router.post("/applications/{aid}/confirm-submitted")
def confirm_submitted(aid: int, body: ConfirmIn, db: Session = Depends(get_db)):
    """You applied yourself (marketplace, CAPTCHA hand-over, unclear result): record it with your note."""
    a = db.get(Application, aid) or _404("application not found")
    if a.status not in ("manual_ready", "needs_you", "submission_unclear", "awaiting_approval", "approved", "draft"):
        raise HTTPException(409, f"application is {a.status}")
    a.documents = A.documents(db, a)
    a.submitted_at = utcnow()
    a.submission_evidence = {"type": "user_confirmed", "note": body.note, "url": body.evidence_url}
    A.mark(db, a, "submitted", f"you confirmed: {body.note}", "user")
    audit("user", "application.confirmed_submitted", f"application:{aid}", {"note": body.note}, db=db)
    return _app(a, db, True)


class StatusIn(BaseModel):
    status: Literal["response_received", "interview_scheduled", "interview_completed", "offer", "rejected",
                    "withdrawn", "listing_expired"]
    note: str | None = Field(default=None, max_length=1000)
    when: datetime | None = None  # interview date/time, offer date...


@router.post("/applications/{aid}/status")
def set_status(aid: int, body: StatusIn, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if a.status == "submitting":
        raise HTTPException(409, "a submission is in progress")
    if body.status not in ("withdrawn", "listing_expired") and a.status not in A.SENT:
        raise HTTPException(409, "replies and interviews can be recorded once the application was submitted")
    if body.when and body.when.tzinfo:  # stored like every other time: UTC without zone
        from datetime import timezone
        body.when = body.when.astimezone(timezone.utc).replace(tzinfo=None)
    if body.status == "interview_scheduled" and body.when:
        a.interview_at = body.when
    A.mark(db, a, body.status, (body.note or "updated by you") + (f" (date: {body.when:%Y-%m-%d %H:%M})" if body.when else ""),
           "user", {"when": body.when.isoformat()} if body.when else None)
    audit("user", "application.status", f"application:{aid}", {"status": body.status}, db=db)
    return _app(a, db, True)


class NotesIn(BaseModel):
    notes: str = Field(max_length=10_000)


@router.put("/applications/{aid}/notes")
def set_notes(aid: int, body: NotesIn, db: Session = Depends(get_db)):
    """Your own notes on an application (not part of the frozen record)."""
    a = db.get(Application, aid) or _404("application not found")
    a.notes = body.notes.strip() or None
    return {"id": a.id, "notes": a.notes}


@router.get("/applications/{aid}/export")
def export_application(aid: int, db: Session = Depends(get_db)):
    """Download the complete record (frozen vacancy + company, history, e-mails, archived files) as a ZIP."""
    a = db.get(Application, aid) or _404("application not found")
    data = crm.export_zip(db, a)
    audit("user", "application.export", f"application:{aid}", {"bytes": len(data)}, db=db)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="application-{aid}-record.zip"'})


@router.get("/applications/{aid}/archived/{name}")
def archived_file(aid: int, name: str, db: Session = Depends(get_db)):
    """One of the read-only copies archived when the application was submitted."""
    a = db.get(Application, aid) or _404("application not found")
    doc = next((d for d in (a.record or {}).get("documents", []) if d["name"] == name), None)
    if not doc:
        _404("file not archived")
    path = Path(doc["archive_path"]).resolve()
    if crm.archive_dir(aid).resolve() != path.parent or not path.is_file():
        _404("file not available")
    return FileResponse(path, filename=path.name)


@router.post("/applications/{aid}/open")
def open_in_browser(aid: int, db: Session = Depends(get_db)):
    """Open the listing / form in YOUR own Chrome (your sign-ins), to apply yourself. Nothing is filled or clicked."""
    from app.services.browser import BrowserUnavailable, open_in_user_browser

    a = db.get(Application, aid) or _404("application not found")
    job = db.get(Job, a.job_id)
    url = a.target_url or job.apply_url or job.url
    if not url:
        raise HTTPException(400, "no web address for this vacancy")
    try:
        r = open_in_user_browser(url)
    except (BrowserUnavailable, ValueError) as e:
        raise HTTPException(503, str(e)) from e
    A.event(db, a, "opened", f"Opened {url} in your browser", "user")
    return r


_FILES = {"screenshot": "screenshot_path", "result": "result_screenshot_path"}


@router.get("/applications/{aid}/file/{name}")
def app_file(aid: int, name: Literal["screenshot", "result", "eml", "resume", "cover_letter"], db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    if name in _FILES:
        p = getattr(a, _FILES[name])
    elif name == "eml":
        p = str(A.app_dir(aid) / "application-email.eml")
    else:
        # after submission: the archived read-only copy of exactly what was sent
        arch = next((x for x in (a.record or {}).get("documents", [])
                     if x["kind"] == name and x["name"].lower().endswith(".pdf")), None)
        d = next((x for x in A.documents(db, a) if x["kind"] == name), None)
        p = arch["archive_path"] if arch else (d["path"] if d else None)
    if not p or not Path(p).is_file():
        _404("file not available")
    path = Path(p).resolve()
    if get_settings().data_dir.resolve() not in path.parents:
        _404("file not available")
    return FileResponse(path, filename=path.name)


# ================================================================ cover letters
@router.get("/cover-letters")
def list_cover_letters(job_id: int | None = None, db: Session = Depends(get_db)):
    q = select(CoverLetter).order_by(CoverLetter.id.desc())
    if job_id:
        q = q.where(CoverLetter.job_id == job_id)
    return [{"id": c.id, "job_id": c.job_id, "version": c.version, "language": c.language, "method": c.generation_method,
             "created_at": c.created_at, "text": c.text, "qa": c.qa_report} for c in db.scalars(q.limit(200))]


class CoverCreate(BaseModel):
    job_id: int
    language: str | None = Field(default=None, pattern="^(en|de)$")
    use_ai: bool = True


@router.post("/cover-letters")
def create_cover_letter(body: CoverCreate, db: Session = Depends(get_db)):
    db.get(Job, body.job_id) or _404("job not found")
    tid, _ = engine.enqueue("cover_letter", body.model_dump(), max_attempts=2, priority=60,
                            idempotency_key=f"cover:{body.job_id}:{utcnow().isoformat()}", db=db)
    return {"task_id": tid, "engine": engine.state}


@router.get("/cover-letters/{cid}/file/{fmt}")
def cover_file(cid: int, fmt: Literal["pdf", "docx"], db: Session = Depends(get_db)):
    c = db.get(CoverLetter, cid) or _404("cover letter not found")
    p = Path(c.pdf_path if fmt == "pdf" else c.docx_path or "")
    if not p.is_file():
        _404("file missing")
    return FileResponse(p, filename=p.name)


# ================================================================ saved answers
class AnswerIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    keywords: list[str] = Field(min_length=1, max_length=12)
    answer: str = Field(min_length=1, max_length=5000)


def _answer(x: SavedAnswer) -> dict[str, Any]:
    return {"id": x.id, "question": x.question, "keywords": x.keywords, "answer": x.answer}


@router.get("/answers")
def list_answers(db: Session = Depends(get_db)):
    return [_answer(x) for x in db.scalars(select(SavedAnswer).order_by(SavedAnswer.id))]


@router.post("/answers")
def add_answer(body: AnswerIn, db: Session = Depends(get_db)):
    x = SavedAnswer(question=body.question.strip(), keywords=[k.strip().lower() for k in body.keywords if k.strip()],
                    answer=body.answer.strip())
    db.add(x)
    db.flush()
    audit("user", "answer.add", f"answer:{x.id}", {"question": x.question}, db=db)
    return _answer(x)


@router.put("/answers/{xid}")
def update_answer(xid: int, body: AnswerIn, db: Session = Depends(get_db)):
    x = db.get(SavedAnswer, xid) or _404()
    x.question, x.answer = body.question.strip(), body.answer.strip()
    x.keywords = [k.strip().lower() for k in body.keywords if k.strip()]
    return _answer(x)


@router.delete("/answers/{xid}")
def delete_answer(xid: int, db: Session = Depends(get_db)):
    x = db.get(SavedAnswer, xid) or _404()
    db.delete(x)
    return {"deleted": xid}


# ================================================================ marketplaces & accounts
def _mk(m: Marketplace, db: Session) -> dict[str, Any]:
    src = db.scalar(select(JobSource).where(JobSource.key == m.key))
    n = db.scalar(select(func.count()).select_from(JobListing).where(JobListing.source_id == src.id)) if src else 0
    return {"key": m.key, "label": m.label, "domains": m.domains, "job_url_pattern": m.job_url_pattern,
            "alert_senders": m.alert_senders, "login_url": m.login_url, "builtin": m.builtin, "batch": m.batch,
            "account_status": m.account_status, "account_checked_at": m.account_checked_at,
            "can_check_cookie": False, "listings": n or 0,
            "applications": db.scalar(select(func.count()).select_from(Application).join(Job, Job.id == Application.job_id)
                                      .where(Job.source == m.key)) or 0}


@router.get("/marketplaces")
def list_marketplaces(db: Session = Depends(get_db)):
    return [_mk(m, db) for m in db.scalars(select(Marketplace).order_by(Marketplace.batch, Marketplace.id))]


class MarketIn(BaseModel):
    key: str = Field(min_length=2, max_length=41)
    label: str = Field(min_length=2, max_length=120)
    domains: list[str] = Field(min_length=1, max_length=5)
    job_url_pattern: str | None = Field(default=None, max_length=400)
    example_url: str | None = Field(default=None, max_length=1000)
    alert_senders: list[str] = Field(default_factory=list, max_length=5)
    login_url: str | None = Field(default=None, max_length=500, pattern=r"^(https://.*)?$")


@router.post("/marketplaces")
def add_marketplace(body: MarketIn, db: Session = Depends(get_db)):
    try:
        v = M.validate_custom(body.key, body.label, body.domains, body.job_url_pattern, body.example_url, body.alert_senders)
        m = M.add_custom(db, v, body.login_url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    audit("user", "marketplace.add", f"marketplace:{m.key}", {"domains": m.domains}, db=db)
    return _mk(m, db)


@router.delete("/marketplaces/{key}")
def delete_marketplace(key: str, db: Session = Depends(get_db)):
    m = db.scalar(select(Marketplace).where(Marketplace.key == key)) or _404("marketplace not found")
    if m.builtin:
        raise HTTPException(400, "built-in marketplaces cannot be deleted (disable the source instead)")
    src = db.scalar(select(JobSource).where(JobSource.key == key))
    if src and db.scalar(select(func.count()).select_from(JobListing).where(JobListing.source_id == src.id)):
        raise HTTPException(409, "this marketplace has stored vacancies; history is kept, so it cannot be deleted")
    if src:
        db.delete(src)
    db.delete(m)
    db.flush()
    M.refresh_cache(db)
    audit("user", "marketplace.delete", f"marketplace:{key}", None, db=db)
    return {"deleted": key}


@router.post("/marketplaces/{key}/sign-in")
def open_sign_in(key: str, db: Session = Depends(get_db)):
    """Open the marketplace in YOUR own Chrome (normal profile). You sign in yourself; nothing is typed for you.

    Not the automated window: Google and others block sign-in in a browser that software controls."""
    from app.services.browser import BrowserUnavailable, open_in_user_browser

    m = db.scalar(select(Marketplace).where(Marketplace.key == key)) or _404("marketplace not found")
    try:
        r = open_in_user_browser(m.login_url or f"https://{m.domains[0]}/")
    except (BrowserUnavailable, ValueError) as e:
        raise HTTPException(503, str(e)) from e
    audit("user", "marketplace.sign_in_opened", f"marketplace:{key}", None, db=db)
    return r


class AccountIn(BaseModel):
    connected: bool


@router.post("/marketplaces/{key}/check")
def check_account(key: str, db: Session = Depends(get_db)):
    """Looks for the marketplace's sign-in cookie in JobHunter's browser profile (no request to the site)."""
    from app.services.browser import BrowserUnavailable, browser

    m = db.scalar(select(Marketplace).where(Marketplace.key == key)) or _404("marketplace not found")
    if not m.session_cookie:
        return {**_mk(m, db), "check": "not_supported"}
    try:
        ok = browser().cookie_present(m.domains, m.session_cookie)
    except BrowserUnavailable as e:
        raise HTTPException(503, str(e)) from e
    m.account_status, m.account_checked_at = ("connected" if ok else "not_connected"), utcnow()
    return {**_mk(m, db), "check": "signed_in" if ok else "not_signed_in"}


@router.put("/marketplaces/{key}/account")
def set_account(key: str, body: AccountIn, db: Session = Depends(get_db)):
    m = db.scalar(select(Marketplace).where(Marketplace.key == key)) or _404("marketplace not found")
    m.account_status, m.account_checked_at = ("connected" if body.connected else "not_connected"), utcnow()
    audit("user", "marketplace.account", f"marketplace:{key}", {"connected": body.connected}, db=db)
    return _mk(m, db)


@router.get("/browser/status")
def browser_status():
    from app.services.browser import browser

    return browser().status()


# ================================================================ gmail
@router.get("/gmail/status")
def gmail_status(db: Session = Depends(get_db)):
    last = db.scalar(select(func.max(EmailMessage.created_at)).where(EmailMessage.direction == "in"))
    return {**G.connected(), "scopes_requested": G.SCOPES, "last_message_stored_at": last,
            "redirect_uri": _redirect_uri()}


class ClientIn(BaseModel):
    client_json: str = Field(min_length=20, max_length=20000)


@router.put("/gmail/client")
def set_gmail_client(body: ClientIn):
    try:
        G.validate_client_json(body.client_json)
    except ValueError as e:
        raise HTTPException(400, f"not a Google OAuth client file: {e}") from e
    secrets().set("google_oauth_client", body.client_json.strip())
    audit("user", "gmail.client_set", None, None)
    return G.connected()


def _redirect_uri() -> str:
    s = get_settings()
    return f"http://127.0.0.1:{s.port}/api/gmail/oauth/callback"


@router.post("/gmail/connect")
def gmail_connect():
    try:
        url = G.start_auth(_redirect_uri())
    except G.GmailNotConnected as e:
        raise HTTPException(400, str(e)) from e
    audit("user", "gmail.connect_started", None, None)
    return {"auth_url": url}


def _page(title: str, msg: str, ok: bool) -> HTMLResponse:
    color = "#15803d" if ok else "#b91c1c"
    return HTMLResponse(f"""<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>
<body style="font-family:system-ui;max-width:560px;margin:80px auto;color:#1f2937">
<h2 style="color:{color}">{html.escape(title)}</h2><p>{html.escape(msg)}</p>
<p><a href="/settings">Back to JobHunter settings</a></p></body>""", status_code=200 if ok else 400)


@router.get("/gmail/oauth/callback", include_in_schema=False)
def gmail_callback(state: str = "", code: str | None = None, error: str | None = None):
    """Google redirects here after you approved access. Protected by the one-time state + PKCE."""
    if error:
        audit("user", "gmail.connect_declined", None, {"error": error[:100]})
        return _page("Gmail not connected", f"Google reported: {error}", False)
    if not code or not state:
        return _page("Gmail not connected", "The sign-in response was incomplete.", False)
    try:
        info = G.finish_auth(code, state)
    except (G.GmailError, G.GmailNotConnected) as e:
        return _page("Gmail not connected", str(e), False)
    audit("user", "gmail.connected", None, {"email": info["email"], "scopes": info["scopes"]})
    return _page("Gmail connected", f"JobHunter can now read job-related e-mails and prepare drafts for "
                                    f"{info['email']}. Nothing is sent without your approval.", True)


@router.post("/gmail/disconnect")
def gmail_disconnect():
    G.disconnect()
    audit("user", "gmail.disconnected", None, None)
    return G.connected()


class SyncIn(BaseModel):
    days: int = Field(default=14, ge=1, le=90)


@router.post("/gmail/sync")
def gmail_sync(body: SyncIn, db: Session = Depends(get_db)):
    if not G.connected()["connected"]:
        raise HTTPException(400, "Gmail is not connected")
    tid, _ = engine.enqueue("gmail_intelligence", {"days": body.days}, max_attempts=2, priority=70,
                            idempotency_key=f"gmail:manual:{utcnow().isoformat()}", db=db)
    return {"task_id": tid, "engine": engine.state}


@router.get("/inbox")
def inbox(db: Session = Depends(get_db), classification: str | None = None, application_id: int | None = None,
          handled: bool | None = None, limit: int = Query(200, le=500)):
    q = select(EmailMessage).where(EmailMessage.direction == "in").order_by(EmailMessage.sent_at.desc().nullslast(),
                                                                          EmailMessage.id.desc())
    if classification:
        q = q.where(EmailMessage.classification.in_(classification.split(",")))
    if application_id:
        q = q.where(EmailMessage.application_id == application_id)
    if handled is not None:
        q = q.where(EmailMessage.handled.is_(handled))
    by = dict(db.execute(select(EmailMessage.classification, func.count()).where(EmailMessage.direction == "in")
                         .group_by(EmailMessage.classification)).all())
    items = []
    for m in db.scalars(q.limit(limit)):
        app = db.get(Application, m.application_id) if m.application_id else None
        job = db.get(Job, app.job_id) if app else None
        items.append({"id": m.id, "from": m.from_addr, "subject": m.subject, "snippet": m.snippet, "sent_at": m.sent_at,
                      "classification": m.classification, "handled": m.handled, "application_id": m.application_id,
                      "application": app and {"id": app.id, "status": app.status, "title": job.title if job else None,
                                              "company": job.company if job else None}})
    return {"items": items, "by_class": by, "gmail": G.connected()}


@router.get("/inbox/{mid}")
def inbox_message(mid: int, db: Session = Depends(get_db)):
    m = db.get(EmailMessage, mid) or _404("message not found")
    return {"id": m.id, "from": m.from_addr, "to": m.to_addr, "subject": m.subject, "body": m.body_text,
            "sent_at": m.sent_at, "classification": m.classification, "application_id": m.application_id,
            "handled": m.handled, "direction": m.direction}


class InboxPatch(BaseModel):
    handled: bool | None = None
    application_id: int | None = None
    classification: Literal["interview", "rejection", "documents_request", "acknowledgement", "job_alert",
                            "recruiter", "other"] | None = None


@router.patch("/inbox/{mid}")
def patch_message(mid: int, body: InboxPatch, db: Session = Depends(get_db)):
    from app.services.inbox import apply_effect

    m = db.get(EmailMessage, mid) or _404("message not found")
    if body.handled is not None:
        m.handled = body.handled
    if body.classification:
        m.classification = body.classification
    if body.application_id is not None:
        a = db.get(Application, body.application_id) or _404("application not found")
        m.application_id, m.company_id = a.id, a.company_id
        apply_effect(db, a, m.classification or "other", m)
    audit("user", "inbox.update", f"email:{mid}", body.model_dump(exclude_none=True), db=db)
    return inbox_message(mid, db)
