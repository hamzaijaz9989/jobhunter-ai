"""Master Professional Profile API: documents, items, verification, issues."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.engine import engine
from app.core.logs import activity, audit
from app.db import get_db, utcnow
from app.models import Document, ProfileIssue, ProfileItem
from app.services.documents import UploadRejected, store_upload, validate_upload
from app.services.profile import CATEGORIES, fingerprint, refresh_missing_info, set_status, verified_profile

router = APIRouter(prefix="/api/profile", tags=["profile"])

DOC_KINDS = ("resume", "certificate", "project", "work_history", "other")


def _doc(d: Document) -> dict[str, Any]:
    return {"id": d.id, "filename": d.filename, "kind": d.kind, "size_bytes": d.size_bytes,
            "uploaded_at": d.uploaded_at, "extraction_status": d.extraction_status,
            "extraction_method": d.extraction_method, "error": d.error,
            "text_chars": len(d.extracted_text or "")}


def _item(i: ProfileItem) -> dict[str, Any]:
    return {"id": i.id, "category": i.category, "data": i.data, "status": i.status,
            "confidence": round(i.confidence, 2), "origin": i.origin, "source_document_id": i.source_document_id,
            "source_excerpt": i.source_excerpt, "verified_at": i.verified_at, "updated_at": i.updated_at}


@router.post("/documents")
async def upload(file: UploadFile = File(...), kind: str = "resume", db: Session = Depends(get_db)):
    if kind not in DOC_KINDS:
        raise HTTPException(400, f"kind must be one of {DOC_KINDS}")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)  # never buffer more than the limit
    try:
        validate_upload(file.filename or "upload", data)
    except UploadRejected as e:
        raise HTTPException(400, str(e)) from e
    path, sha = store_upload(file.filename or "upload", data)
    existing = db.scalar(select(Document).where(Document.sha256 == sha))
    if existing:
        return {"document": _doc(existing), "duplicate": True, "task_id": None}
    doc = Document(filename=file.filename or "upload", stored_path=str(path), sha256=sha,
                   mime=file.content_type, size_bytes=len(data), kind=kind)
    db.add(doc)
    db.flush()
    task_id, _ = engine.enqueue("profile_intelligence", {"document_id": doc.id},
                                idempotency_key=f"profile:doc:{sha}", db=db)
    activity(f"Uploaded {doc.filename}; analysis queued" + ("" if engine.state == "running" else " (runs after START)"),
             source="profile", db=db)
    audit("user", "document.upload", f"document:{doc.id}", {"filename": doc.filename, "kind": kind}, db=db)
    return {"document": _doc(doc), "duplicate": False, "task_id": task_id}


@router.get("/documents")
def list_documents(db: Session = Depends(get_db)):
    return [_doc(d) for d in db.scalars(select(Document).order_by(Document.id.desc()))]


@router.get("/documents/{doc_id}/text")
def document_text(doc_id: int, db: Session = Depends(get_db)):
    d = db.get(Document, doc_id) or _404()
    return {"id": d.id, "text": d.extracted_text}


@router.get("/documents/{doc_id}/file")
def document_file(doc_id: int, db: Session = Depends(get_db)):
    d = db.get(Document, doc_id) or _404()
    return FileResponse(d.stored_path, filename=d.filename)


@router.post("/documents/{doc_id}/reanalyze")
def reanalyze(doc_id: int, db: Session = Depends(get_db)):
    d = db.get(Document, doc_id) or _404()
    tid, _ = engine.enqueue("profile_intelligence", {"document_id": d.id},
                            idempotency_key=f"profile:doc:{d.sha256}:re:{utcnow().isoformat()}", db=db)
    return {"task_id": tid}


@router.get("/items")
def list_items(db: Session = Depends(get_db), category: str | None = None, status: str | None = None):
    q = select(ProfileItem).order_by(ProfileItem.category, ProfileItem.id)
    if category:
        q = q.where(ProfileItem.category == category)
    if status:
        q = q.where(ProfileItem.status == status)
    else:
        q = q.where(ProfileItem.status.in_(["proposed", "verified"]))
    return [_item(i) for i in db.scalars(q)]


class ItemBody(BaseModel):
    category: Literal["personal", "experience", "education", "skill", "certification", "language",
                      "project", "achievement", "preference"]
    data: dict[str, Any]


@router.post("/items")
def add_item(body: ItemBody, db: Session = Depends(get_db)):
    """User-entered fact (explicitly approved additional information) -> verified."""
    i = ProfileItem(category=body.category, data=body.data, status="verified", origin="user", confidence=1.0,
                    fingerprint=fingerprint(body.category, body.data), verified_at=utcnow())
    db.add(i)
    db.flush()
    refresh_missing_info(db)
    audit("user", "profile.item.add", f"item:{i.id}", {"category": body.category}, db=db)
    return _item(i)


class ItemPatch(BaseModel):
    data: dict[str, Any] | None = None
    status: Literal["proposed", "verified", "rejected"] | None = None


@router.patch("/items/{item_id}")
def update_item(item_id: int, body: ItemPatch, db: Session = Depends(get_db)):
    i = db.get(ProfileItem, item_id) or _404()
    if body.data is not None:
        i.data = {k: v for k, v in body.data.items() if k != "needs_structuring"}
        i.fingerprint = fingerprint(i.category, i.data)
        i.origin = "user" if i.origin == "user" else "extracted+edited"
    if body.status:
        set_status(db, i, body.status)
    db.flush()
    refresh_missing_info(db)
    audit("user", f"profile.item.{body.status or 'edit'}", f"item:{i.id}", db=db)
    return _item(i)


class BulkVerify(BaseModel):
    ids: list[int]
    status: Literal["verified", "rejected"]


@router.post("/items/bulk")
def bulk_status(body: BulkVerify, db: Session = Depends(get_db)):
    n = 0
    for i in db.scalars(select(ProfileItem).where(ProfileItem.id.in_(body.ids))):
        set_status(db, i, body.status)
        n += 1
    refresh_missing_info(db)
    audit("user", f"profile.bulk.{body.status}", None, {"count": n}, db=db)
    return {"updated": n}


@router.get("/issues")
def issues(db: Session = Depends(get_db), status: str = "open"):
    return [{"id": x.id, "kind": x.kind, "message": x.message, "item_ids": x.item_ids, "status": x.status,
             "created_at": x.created_at} for x in
            db.scalars(select(ProfileIssue).where(ProfileIssue.status == status).order_by(ProfileIssue.id))]


class IssuePatch(BaseModel):
    status: Literal["resolved", "dismissed", "open"]
    keep_item_id: int | None = None  # for conflicts: keep this version, supersede the others


@router.patch("/issues/{issue_id}")
def resolve_issue(issue_id: int, body: IssuePatch, db: Session = Depends(get_db)):
    x = db.get(ProfileIssue, issue_id) or _404()
    if body.keep_item_id is not None:
        if body.keep_item_id not in x.item_ids:
            raise HTTPException(400, "keep_item_id not part of this issue")
        for iid in x.item_ids:
            it = db.get(ProfileItem, iid)
            if it:
                set_status(db, it, "verified" if iid == body.keep_item_id else "rejected")
                if iid != body.keep_item_id:
                    it.status = "superseded"
    x.status = body.status
    x.resolved_at = utcnow() if body.status != "open" else None
    audit("user", "profile.issue." + body.status, f"issue:{x.id}", db=db)
    return {"ok": True}


@router.get("/master")
def master(db: Session = Depends(get_db)):
    """Verified-only profile: the single source of truth for document generation."""
    return verified_profile(db)


@router.get("/categories")
def categories():
    return CATEGORIES


def _404():
    raise HTTPException(404, "not found")
