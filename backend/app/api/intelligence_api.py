"""Phase 9: application analytics & experiments, interview preparation + mock interview, career recommendations."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.engine import engine
from app.core.logs import audit
from app.db import get_db, utcnow
from app.models import Application, InterviewPrep, Job, MockAttempt, Setting, Task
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
    out = []
    for a in db.scalars(select(Application).order_by(Application.updated_at.desc())):
        ok, why = IP.eligible(db, a)
        if not ok and a.status not in ("submitted",):
            continue
        job = db.get(Job, a.job_id)
        latest = db.scalar(select(InterviewPrep).where(InterviewPrep.application_id == a.id).order_by(InterviewPrep.id.desc()))
        out.append({"application_id": a.id, "title": job.title, "company": job.company, "status": a.status,
                    "interview_at": a.interview_at, "eligible": ok, "reason": None if ok else why,
                    "prep": latest and {"id": latest.id, "version": latest.version, "created_at": latest.created_at,
                                        "generation_method": latest.generation_method,
                                        "questions": len(latest.content.get("questions", []))}})
    return out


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
    ev = C.evidence(db, vp, max(7, min(days, 365)))
    st = db.get(Setting, "career_advice")
    return {"evidence": ev, "baseline": C.baseline_recommendations(ev), "advice": st.value if st else None}


class CareerReq(BaseModel):
    days: int = Field(default=60, ge=7, le=365)


@router.post("/career/advice")
def career_advice(body: CareerReq, db: Session = Depends(get_db)):
    tid, _ = engine.enqueue("career_development", {"days": body.days}, priority=60, max_attempts=1,
                            idempotency_key=f"career:{utcnow().isoformat()}", db=db)
    return {"task_id": tid, "engine": engine.state}
