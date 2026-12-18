"""Resume Library (vacancies live in jobs_api)."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.engine import engine
from app.core.logs import audit
from app.db import get_db, utcnow
from app.models import Job, Resume
from app.services.profile import verified_profile
from app.services.render import TEMPLATES
from app.services.resume_builder import profile_hash

router = APIRouter(prefix="/api", tags=["resumes"])


# ---------------------------------------------------------------- resumes
@router.get("/resumes/templates")
def templates():
    return [{"key": t.key, "label": t.label, "description": t.description} for t in TEMPLATES.values()]


class GenerateIn(BaseModel):
    job_id: int | None = None
    template: str = "modern"
    language: Literal["en", "de"] | None = None
    use_ai: bool = True
    force_new_version: bool = False


@router.post("/resumes/generate")
def generate(body: GenerateIn, db: Session = Depends(get_db)):
    if body.template not in TEMPLATES:
        raise HTTPException(400, "unknown template")
    if body.job_id and not db.get(Job, body.job_id):
        raise HTTPException(404, "job not found")
    ph = profile_hash(verified_profile(db))
    key = f"resume:{body.job_id or 'general'}:{body.template}:{body.language or 'auto'}:{int(body.use_ai)}:{ph[:16]}"
    if body.force_new_version:
        key += f":{utcnow().isoformat()}"
    tid, created = engine.enqueue("resume_architect", body.model_dump(exclude={"force_new_version"}),
                                  idempotency_key=key, max_attempts=2, db=db)
    audit("user", "resume.generate", f"task:{tid}", body.model_dump(), db=db)
    return {"task_id": tid, "created": created, "engine": engine.state,
            "note": None if created else "Same profile + settings already generated; use force_new_version for another version."}


def _resume(r: Resume, full: bool = False) -> dict:
    d = {"id": r.id, "job_id": r.job_id, "version": r.version, "template": r.template, "language": r.language,
         "filename_base": r.filename_base, "generation_method": r.generation_method, "ats_score": r.ats_score,
         "qa_passed": r.qa_passed, "status": r.status, "created_at": r.created_at, "profile_hash": r.profile_hash[:12],
         "parent_id": r.parent_id}
    if full:
        d.update(content=r.content, ats_report=r.ats_report, qa_report=r.qa_report,
                 docx_sha256=r.docx_sha256, pdf_sha256=r.pdf_sha256)
    return d


@router.get("/resumes")
def list_resumes(db: Session = Depends(get_db), job_id: int | None = None, status: str | None = None):
    q = select(Resume).order_by(Resume.id.desc())
    if job_id is not None:
        q = q.where(Resume.job_id == job_id)
    if status:
        q = q.where(Resume.status == status)
    rs = list(db.scalars(q))
    ids = {r.job_id for r in rs if r.job_id}
    jobs = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_(ids)))} if ids else {}
    out = []
    for r in rs:
        d = _resume(r)
        j = jobs.get(r.job_id) if r.job_id else None
        d["job"] = {"title": j.title, "company": j.company} if j else None
        out.append(d)
    return out


@router.get("/resumes/{rid}")
def get_resume(rid: int, db: Session = Depends(get_db)):
    r = db.get(Resume, rid) or _404()
    d = _resume(r, True)
    j = db.get(Job, r.job_id) if r.job_id else None
    d["job"] = {"id": j.id, "title": j.title, "company": j.company, "location": j.location,
                "url": j.url, "source": j.source} if j else None
    return d


@router.get("/resumes/{rid}/file")
def resume_file(rid: int, format: Literal["pdf", "docx"] = "pdf", download: bool = False, db: Session = Depends(get_db)):
    r = db.get(Resume, rid) or _404()
    p = Path(r.pdf_path if format == "pdf" else r.docx_path or "")
    if not p.exists():
        raise HTTPException(410, "file missing from archive")
    media = "application/pdf" if format == "pdf" else \
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(p, media_type=media, filename=p.name,
                        content_disposition_type="attachment" if download or format == "docx" else "inline")


class StatusIn(BaseModel):
    status: Literal["draft", "approved", "archived"]


@router.patch("/resumes/{rid}")
def set_resume_status(rid: int, body: StatusIn, db: Session = Depends(get_db)):
    r = db.get(Resume, rid) or _404()
    r.status = body.status
    audit("user", f"resume.{body.status}", f"resume:{rid}", db=db)
    return _resume(r)


@router.post("/resumes/{rid}/recheck")
def recheck(rid: int, db: Session = Depends(get_db)):
    db.get(Resume, rid) or _404()
    tid, _ = engine.enqueue("qa_risk", {"resume_id": rid}, idempotency_key=f"qa:{rid}:{utcnow().isoformat()}", db=db)
    return {"task_id": tid}


def _404():
    raise HTTPException(404, "not found")
