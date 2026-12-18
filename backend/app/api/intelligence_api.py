"""Phase 9: application analytics & experiments, interview preparation + mock interview, career recommendations."""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.engine import engine
from app.core.logs import audit
from app.db import get_db, utcnow
from app.models import Application, EmailMessage, InterviewPrep, Job, MockAttempt, ReplyDraft, Setting, Task
from app.services import analytics as AN
from app.services import career as C
from app.services import interview_prep as IP
from app.services.profile import verified_profile

router = APIRouter(prefix="/api", tags=["intelligence"])


def _404(what: str):
    raise HTTPException(404, what)


# ================================================================ analytics
@router.get("/analytics")
def analytics(db: Session = Depends(get_db)):
    return AN.report(db)


class TagIn(BaseModel):
    tag: str | None = Field(default=None, max_length=60)


@router.put("/applications/{aid}/experiment")
def set_experiment(aid: int, body: TagIn, db: Session = Depends(get_db)):
    """Label an application with the approach you are testing (e.g. 'short letter', 'applied same day')."""
    a = db.get(Application, aid) or _404("application not found")
    a.experiment_tag = (body.tag or "").strip() or None
    audit("user", "application.experiment", f"application:{aid}", {"tag": a.experiment_tag}, db=db)
    return {"id": a.id, "experiment_tag": a.experiment_tag}


@router.get("/experiments/tags")
def experiment_tags(db: Session = Depends(get_db)):
    return sorted({t for (t,) in db.execute(select(Application.experiment_tag).where(Application.experiment_tag.isnot(None)))})


# ================================================================ interview preparation
def _prep(p: InterviewPrep, db: Session) -> dict[str, Any]:
    attempts = [{"id": m.id, "question": m.question, "answer": m.answer, "feedback": m.feedback,
                 "ai_feedback": m.ai_feedback, "created_at": m.created_at}
                for m in db.scalars(select(MockAttempt).where(MockAttempt.prep_id == p.id).order_by(MockAttempt.id.desc()))]
    return {"id": p.id, "application_id": p.application_id, "version": p.version, "trigger": p.trigger,
            "generation_method": p.generation_method, "created_at": p.created_at, "content": p.content,
            "qa_report": p.qa_report, "attempts": attempts}


@router.get("/interviews")
def interviews(db: Session = Depends(get_db)):
    """Applications with a response (prep available) and the rest (prep stays inactive)."""
    from app.services.analytics import _status_events
    out, waiting = [], 0
    evs = _status_events(db)
    for a in db.scalars(select(Application).order_by(Application.updated_at.desc())):
        ok = bool(AN.reached(db, a, evs.get(a.id, [])) & IP.ELIGIBLE)
        if not ok:
            waiting += a.status == "submitted"
            continue
        why = None
        job = db.get(Job, a.job_id)
        latest = db.scalar(select(InterviewPrep).where(InterviewPrep.application_id == a.id).order_by(InterviewPrep.id.desc()))
        out.append({"application_id": a.id, "title": job.title, "company": job.company, "status": a.status,
                    "interview_at": a.interview_at, "eligible": ok, "reason": None if ok else why,
                    "prep": latest and {"id": latest.id, "version": latest.version, "created_at": latest.created_at,
                                        "generation_method": latest.generation_method,
                                        "questions": len(latest.content.get("questions", []))}})
    return {"items": out, "waiting": waiting}


@router.get("/interviews/{aid}")
def interview(aid: int, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    ok, why = IP.eligible(db, a)
    p = db.scalar(select(InterviewPrep).where(InterviewPrep.application_id == aid).order_by(InterviewPrep.id.desc()))
    pending = [t for t in db.scalars(select(Task).where(Task.agent == "interview_prep",
                                                         Task.status.in_(["queued", "pending", "running"])))
               if (t.payload or {}).get("application_id") == aid]
    return {"application_id": aid, "eligible": ok, "reason": None if ok else why, "status": a.status,
            "interview_at": a.interview_at, "prep": _prep(p, db) if p else None, "pending": bool(pending)}


class PrepReq(BaseModel):
    use_ai: bool = True


@router.post("/interviews/{aid}/prepare")
def prepare_interview(aid: int, body: PrepReq, db: Session = Depends(get_db)):
    a = db.get(Application, aid) or _404("application not found")
    ok, why = IP.eligible(db, a)
    if not ok:
        raise HTTPException(409, why)
    tid, _ = engine.enqueue("interview_prep", {"application_id": aid, "trigger": "requested by you", "use_ai": body.use_ai},
                            priority=40, max_attempts=2, idempotency_key=f"interview_prep:{aid}:{utcnow().isoformat()}", db=db)
    audit("user", "interview_prep.request", f"application:{aid}", None, db=db)
    return {"task_id": tid, "engine": engine.state}


class MockReq(BaseModel):
    question_id: str | None = Field(default=None, max_length=20)
    question: str = Field(min_length=5, max_length=600)
    answer: str = Field(min_length=1, max_length=8000)
    ai: bool = True


@router.post("/interviews/{aid}/mock")
def mock_answer(aid: int, body: MockReq, db: Session = Depends(get_db)):
    """Practice: instant offline feedback; optional model coaching runs as a task (respects START/STOP)."""
    p = db.scalar(select(InterviewPrep).where(InterviewPrep.application_id == aid).order_by(InterviewPrep.id.desc())) \
        or _404("prepare the interview first")
    q = next((x for x in p.content.get("questions", []) if x["id"] == body.question_id), None) or \
        {"question": body.question, "category": "behavioral" if "time you" in body.question.lower() else "role"}
    vp = verified_profile(db)
    fb = IP.feedback(q, body.answer, vp, p.content.get("analysis") or {})
    m = MockAttempt(prep_id=p.id, question=body.question, answer=body.answer, feedback=fb, created_at=utcnow())
    db.add(m)
    db.flush()
    tid = None
    if body.ai:
        tid, _ = engine.enqueue("mock_coach", {"attempt_id": m.id}, priority=30, max_attempts=1,
                                idempotency_key=f"mock_coach:{m.id}", db=db)
    return {"id": m.id, "feedback": fb, "task_id": tid, "engine": engine.state}


# ================================================================ career
@router.get("/career")
def career(days: int = 60, db: Session = Depends(get_db)):
    vp = verified_profile(db)
    ev = C.evidence_cached(db, vp, max(7, min(days, 365)))
    st = db.get(Setting, "career_advice")
    return {"evidence": ev, "baseline": C.baseline_recommendations(ev), "advice": st.value if st else None}


class CareerReq(BaseModel):
    days: int = Field(default=60, ge=7, le=365)


@router.post("/career/advice")
def career_advice(body: CareerReq, db: Session = Depends(get_db)):
    tid, _ = engine.enqueue("career_development", {"days": body.days}, priority=60, max_attempts=1,
                            idempotency_key=f"career:{utcnow().isoformat()}", db=db)
    return {"task_id": tid, "engine": engine.state}


# ================================================================ recruiter reply drafts (Phase 8)
def _reply(d: ReplyDraft) -> dict[str, Any]:
    from app.services.replies import placeholders, snapshot
    return {"id": d.id, "email_id": d.email_id, "application_id": d.application_id, "to": d.to_addr,
            "subject": d.subject, "body": d.body, "attach_resume": d.attach_resume,
            "generation_method": d.generation_method, "qa_report": d.qa_report, "status": d.status,
            "approved": d.status == "approved" and d.approval_snapshot == snapshot(d),
            "placeholders": placeholders(d.body), "error": d.error, "sent_at": d.sent_at,
            "created_at": d.created_at, "updated_at": d.updated_at}


class ReplyReq(BaseModel):
    use_ai: bool = True


@router.post("/inbox/{mid}/reply")
def draft_reply(mid: int, body: ReplyReq, db: Session = Depends(get_db)):
    """Prepare (or re-prepare) a reply to a received e-mail. Nothing is sent."""
    from app.services.replies import build
    m = db.get(EmailMessage, mid) or _404("message not found")
    if m.direction != "in" or not m.from_addr or "@" not in m.from_addr:
        raise HTTPException(400, "only received e-mails with a sender address can be answered")
    if re.search(r"(?i)no-?reply|do-?not-?reply|mailer-daemon|notifications?@", m.from_addr):
        raise HTTPException(400, f"{m.from_addr} does not accept replies - answer through the link in the e-mail instead")
    data = build(db, m, verified_profile(db), use_ai=False)  # instant plain draft; AI version follows as a task
    d = db.scalar(select(ReplyDraft).where(ReplyDraft.email_id == mid, ReplyDraft.status.in_(["draft", "approved", "failed"]))
                  .order_by(ReplyDraft.id.desc()))
    if not d:
        d = ReplyDraft(email_id=mid, created_at=utcnow())
        db.add(d)
    for k, v in data.items():
        setattr(d, k, v)
    d.status, d.approved_at, d.approval_snapshot, d.error = "draft", None, None, None
    db.flush()
    out = _reply(d)
    if body.use_ai:
        from app.services.replies import snapshot
        tid, _ = engine.enqueue("reply_draft", {"draft_id": d.id, "base": snapshot(d)}, priority=40, max_attempts=1,
                                idempotency_key=f"reply_draft:{d.id}:{utcnow().isoformat()}", db=db)
        d.qa_report = {**(d.qa_report or {}), "ai_pending": True}
        out = {**_reply(d), "task_id": tid, "engine": engine.state}
    audit("user", "reply.draft", f"email:{mid}", {"method": d.generation_method, "ai": body.use_ai}, db=db)
    return out


@router.get("/inbox/{mid}/replies")
def list_replies(mid: int, db: Session = Depends(get_db)):
    return [_reply(d) for d in db.scalars(select(ReplyDraft).where(ReplyDraft.email_id == mid).order_by(ReplyDraft.id.desc()))]


class ReplyEdit(BaseModel):
    subject: str | None = Field(default=None, min_length=1, max_length=500)
    body: str | None = Field(default=None, min_length=1, max_length=20000)
    attach_resume: bool | None = None


@router.put("/replies/{rid}")
def edit_reply(rid: int, body: ReplyEdit, db: Session = Depends(get_db)):
    """Your edits. The recipient cannot be changed: it is the sender of the e-mail you answer."""
    d = db.get(ReplyDraft, rid) or _404("reply not found")
    if d.status in ("sending", "sent"):
        raise HTTPException(409, "already sent")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(d, k, v)
    d.status, d.approved_at, d.approval_snapshot = "draft", None, None  # an edit withdraws the approval
    if (d.qa_report or {}).get("ai_pending"):
        d.qa_report = {**d.qa_report, "ai_pending": False}  # your text wins over a pending AI rewrite
    db.flush()
    return _reply(d)


@router.post("/replies/{rid}/approve")
def approve_reply(rid: int, db: Session = Depends(get_db)):
    """Your approval to send exactly this text to this recipient. Sends via Gmail as a task (respects START/STOP)."""
    from app.services import gmail as G
    from app.services.replies import placeholders, resume_attachment, snapshot
    d = db.get(ReplyDraft, rid) or _404("reply not found")
    if d.status in ("sending", "sent"):
        raise HTTPException(409, "already sent")
    if ph := placeholders(d.body):
        raise HTTPException(400, "Fill in the placeholders first: " + ", ".join(ph))
    if d.attach_resume and not resume_attachment(db, db.get(Application, d.application_id) if d.application_id else None):
        raise HTTPException(400, "No resume found to attach - untick 'attach resume' or link the e-mail to an application")
    if not G.connected()["connected"]:
        raise HTTPException(400, "Gmail is not connected")
    d.status, d.approved_at, d.approval_snapshot, d.error = "approved", utcnow(), snapshot(d), None
    tid, _ = engine.enqueue("gmail_reply", {"draft_id": d.id}, priority=20, max_attempts=1,
                            idempotency_key=f"reply:{d.id}:{d.approval_snapshot[:16]}:{utcnow().isoformat()}", db=db)
    audit("user", "reply.approve", f"reply:{rid}", {"to": d.to_addr, "snapshot": d.approval_snapshot}, db=db)
    return {**_reply(d), "task_id": tid, "engine": engine.state}


@router.post("/replies/{rid}/discard")
def discard_reply(rid: int, db: Session = Depends(get_db)):
    d = db.get(ReplyDraft, rid) or _404("reply not found")
    if d.status in ("sending", "sent"):
        raise HTTPException(409, "already sent")
    d.status, d.approved_at, d.approval_snapshot = "discarded", None, None
    return _reply(d)
