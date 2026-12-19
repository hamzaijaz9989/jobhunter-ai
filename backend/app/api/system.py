"""System: session, START/STOP, health, capabilities, overview, logs, tasks."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents.registry import all_agents
from app.config import get_settings
from app.core.engine import engine
from app.core.security import COOKIE_NAME, token_matches
from app.db import get_db
from app.models import (ActivityLog, Application, AuditLog, Document, Job, Notification, ProfileIssue, ProfileItem, Resume,
                        SystemRun, Task)
from app.services.health import probe_all
from app.api.jobs_api import _threshold

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------- session
class Exchange(BaseModel):
    token: str


@router.post("/session/exchange", tags=["session"])
def exchange(body: Exchange, response: Response):
    if not token_matches(body.token):
        raise HTTPException(401, "invalid launch token")
    response.set_cookie(COOKIE_NAME, body.token, httponly=True, samesite="strict", secure=False, max_age=60 * 60 * 24 * 7)
    return {"ok": True}


@router.get("/health", tags=["system"])
def health():
    return {"ok": True, "engine": engine.state}


# ---------------------------------------------------------------- engine
@router.get("/system/status", tags=["system"])
def system_status():
    return {"engine": engine.status(), "services": probe_all()}


@router.get("/system/engine", tags=["system"])
def engine_status():
    """Cheap engine-only status for frequent polling (no service probes)."""
    return engine.status()


@router.post("/system/start", tags=["system"])
async def system_start():
    st = await engine.start()
    engine.enqueue("system_health", {}, idempotency_key=f"health:run:{st['run_id']}", priority=10)
    return st


class StopBody(BaseModel):
    reason: str = "user"


@router.post("/system/stop", tags=["system"])
async def system_stop(body: StopBody | None = None):
    return await engine.stop((body.reason if body else "user")[:60])


@router.get("/system/runs", tags=["system"])
def runs(db: Session = Depends(get_db), limit: int = Query(20, le=200)):
    rows = db.scalars(select(SystemRun).order_by(SystemRun.id.desc()).limit(limit))
    return [{"id": r.id, "started_at": r.started_at, "stopped_at": r.stopped_at, "status": r.status,
             "stop_reason": r.stop_reason} for r in rows]


# ---------------------------------------------------------------- capabilities
SECTIONS = [
    ("overview", "Overview", 1, True), ("find", "Find on LinkedIn", 4, True), ("discovery", "Job Discovery", 4, True),
    ("recommended", "Recommended Jobs", 4, True), ("search-config", "Job Search Configuration", 4, True),
    ("resumes", "Resume Library", 3, True), ("profile", "Master Professional Profile", 2, True),
    ("applications", "Application History", 7, True), ("companies", "Company Research", 5, True),
    ("inbox", "Gmail & Recruiter Inbox", 8, True), ("interviews", "Interview Preparation", 9, True),
    ("career", "Career Recommendations", 9, True), ("analytics", "Application Analytics", 9, True),
    ("marketplaces", "Job Marketplace Management", 4, True), ("settings", "Settings", 1, True),
    ("activity", "Agent Activity & Logs", 1, True),
]


@router.get("/capabilities", tags=["system"])
def capabilities():
    return {
        "sections": [{"id": i, "title": t, "phase": p, "implemented": impl} for i, t, p, impl in SECTIONS],
        "agents": [a.describe() for a in all_agents()],
    }


@router.get("/overview", tags=["system"])
def overview(db: Session = Depends(get_db)):
    def count(model, *where):
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    return {
        "metrics": {
            "jobs_discovered": count(Job, Job.status != "merged"),
            "relevant_jobs": count(Job, Job.status.in_(["active", "saved"]), Job.match_score >= _threshold(db),
                                   or_(Job.trust_level.is_(None), Job.trust_level != "high_risk")),
            "shortlisted": count(Job, Job.status == "saved"),
            "awaiting_approval": count(Application, Application.status.in_(["awaiting_approval", "needs_you"])),
            "applications_submitted": count(Application, Application.submitted_at.isnot(None)),
            "responses": count(Application, Application.status.in_(
                ["response_received", "interview_scheduled", "interview_completed", "offer", "rejected"])),
            "interviews": count(Application, Application.status.in_(["interview_scheduled", "interview_completed"])),
            "offers": count(Application, Application.status == "offer"),
            "rejections": count(Application, Application.status == "rejected"),
        },
        "profile": {
            "documents": count(Document),
            "items_verified": count(ProfileItem, ProfileItem.status == "verified"),
            "items_pending": count(ProfileItem, ProfileItem.status == "proposed"),
            "open_issues": count(ProfileIssue, ProfileIssue.status == "open"),
        },
        "resumes": {"total": count(Resume), "approved": count(Resume, Resume.status == "approved")},
        "engine": engine.status(),
    }


# ---------------------------------------------------------------- logs
@router.get("/activity", tags=["logs"])
def activity_feed(db: Session = Depends(get_db), limit: int = Query(100, le=1000), level: str | None = None,
                  source: str | None = None, before_id: int | None = None):
    q = select(ActivityLog).order_by(ActivityLog.id.desc()).limit(limit)
    if level:
        q = q.where(ActivityLog.level == level)
    if source:
        q = q.where(ActivityLog.source == source)
    if before_id:
        q = q.where(ActivityLog.id < before_id)
    return [{"id": r.id, "ts": r.ts, "level": r.level, "source": r.source, "message": r.message,
             "data": r.data, "task_id": r.task_id} for r in db.scalars(q)]


@router.get("/audit", tags=["logs"])
def audit_feed(db: Session = Depends(get_db), limit: int = Query(100, le=1000)):
    return [{"id": r.id, "ts": r.ts, "actor": r.actor, "action": r.action, "target": r.target,
             "details": r.details} for r in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]


@router.get("/notifications", tags=["logs"])
def notifications(db: Session = Depends(get_db), unread_only: bool = False):
    q = select(Notification).order_by(Notification.id.desc()).limit(50)
    if unread_only:
        q = q.where(Notification.read.is_(False))
    return [{"id": n.id, "ts": n.ts, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link,
             "read": n.read} for n in db.scalars(q)]


@router.post("/notifications/read-all", tags=["logs"])
def notifications_read(db: Session = Depends(get_db)):
    for n in db.scalars(select(Notification).where(Notification.read.is_(False))):
        n.read = True
    return {"ok": True}


# ---------------------------------------------------------------- tasks
@router.get("/tasks", tags=["tasks"])
def tasks(db: Session = Depends(get_db), status: str | None = None, limit: int = Query(100, le=500)):
    q = select(Task).order_by(Task.id.desc()).limit(limit)
    if status:
        q = q.where(Task.status == status)
    return [{"id": t.id, "agent": t.agent, "status": t.status, "attempts": t.attempts,
             "max_attempts": t.max_attempts, "error": t.error, "result": t.result, "payload": t.payload,
             "created_at": t.created_at, "started_at": t.started_at, "finished_at": t.finished_at}
            for t in db.scalars(q)]


@router.post("/tasks/{task_id}/retry", tags=["tasks"])
def retry_task(task_id: int, db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404)
    if t.status not in ("failed", "interrupted", "cancelled"):
        raise HTTPException(409, f"task is {t.status}")
    t.status, t.error, t.attempts = "queued", None, 0
    return {"ok": True}


@router.post("/tasks/{task_id}/cancel", tags=["tasks"])
def cancel_task(task_id: int, db: Session = Depends(get_db)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404)
    if t.status != "queued":
        raise HTTPException(409, "only queued tasks can be cancelled")
    t.status = "cancelled"
    return {"ok": True}


@router.get("/config/public", tags=["system"])
def public_config():
    s = get_settings()
    return {"host": s.host, "port": s.port, "n8n_url": s.n8n_url, "max_upload_mb": s.max_upload_mb,
            "allowed_upload_ext": s.allowed_upload_ext}


# ---------------------------------------------------------------- backups (Phase 10)
@router.post("/system/backup", tags=["system"])
def make_backup(db: Session = Depends(get_db)):
    """Write a verified ZIP of your data to data/backups/ (keys, tokens and sign-ins are not included)."""
    from app.core.logs import audit
    from app.services import backup as B
    try:
        r = B.create()
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    audit("user", "backup.create", r["name"], {"size": r["size"], "files": r["files"]}, db=db)
    return r


@router.get("/system/backups", tags=["system"])
def list_backups():
    from app.services import backup as B
    return {"folder": str(B.backup_dir()), "items": B.list_backups()}


@router.get("/system/backups/{name}", tags=["system"])
def download_backup(name: str):
    from fastapi.responses import FileResponse

    from app.services import backup as B
    p = B.path_of(name)
    if not p:
        raise HTTPException(404, "backup not found")
    return FileResponse(p, media_type="application/zip", filename=p.name)
