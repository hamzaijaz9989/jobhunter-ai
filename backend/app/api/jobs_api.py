"""Job discovery API: vacancies, job sources (marketplaces), search profiles, discovery runs."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.engine import engine
from app.core.logs import audit
from app.core.secrets import secrets
from app.db import get_db, session_scope, utcnow
from app.models import Company, Job, JobListing, JobSource, Resume, SearchProfile
from app.services.companies import effective_level, refresh_job_risk, risk_gate
from app.services.discovery import DedupeIndex, _desc_hash, freshness, upsert_listing
from app.services.jd_analysis import detect_language
from app.services.matching import score_job
from app.services.profile import verified_profile
from app.services.sources import BUILTIN_SOURCES, PLUGINS, get_plugin
from app.services.sources.alerts import detect_marketplace
from app.services.sources.base import Listing

router = APIRouter(prefix="/api", tags=["jobs"])
OPEN = ("active", "saved")


def seed_sources() -> None:
    """Create built-in sources once; never re-enables something the user disabled."""
    with session_scope() as s:
        have = set(s.scalars(select(JobSource.key)))
        for key, kind, name, enabled, cfg in BUILTIN_SOURCES:
            if key not in have:
                s.add(JobSource(key=key, kind=kind, name=name, enabled=enabled, config=cfg, builtin=True,
                                rate_limit_s=get_plugin(kind).default_rate_limit_s))


def _404(what: str = "not found"):
    raise HTTPException(404, what)


# ================================================================ jobs
def _job(j: Job, full: bool = False, db: Session | None = None) -> dict[str, Any]:
    d = {"id": j.id, "title": j.title, "company": j.company, "location": j.location, "url": j.url,
         "apply_url": j.apply_url, "source": j.source, "language": j.language, "created_at": j.created_at,
         "posted_at": j.posted_at, "last_seen_at": j.last_seen_at, "last_verified_at": j.last_verified_at,
         "status": j.status, "freshness": freshness(j) if j.status != "merged" else j.freshness,
         "remote": j.remote, "employment_type": j.employment_type, "salary": j.salary,
         "match_score": j.match_score, "needs_description": j.needs_description, "analysis": j.analysis,
         "match_summary": _summary(j.match_report), "company_id": j.company_id, "trust_level": j.trust_level,
         "risk_count": sum(1 for f in (j.risk_flags or []) if f["severity"] in ("critical", "major"))}
    if full and db is not None:
        d["description"] = j.description
        d["match_report"] = j.match_report
        d["merged_into_id"] = j.merged_into_id
        d["listings"] = [{"source": src.key, "source_name": src.name, "external_id": li.external_id, "url": li.url,
                          "first_seen_at": li.first_seen_at, "last_seen_at": li.last_seen_at,
                          "still_listed": li.still_listed, "duplicate_reason": li.duplicate_reason,
                          "posted_at": li.posted_at}
                         for li, src in db.execute(select(JobListing, JobSource)
                                                   .join(JobSource, JobSource.id == JobListing.source_id)
                                                   .where(JobListing.job_id == j.id).order_by(JobListing.id))]
        d["risk_flags"] = j.risk_flags or []
        d["risk_gate"] = risk_gate(j)
        d["risk_ack_note"] = j.risk_ack_note
        c = db.get(Company, j.company_id) if j.company_id else None
        d["company_info"] = None if not c else {
            "id": c.id, "name": c.name, "trust_level": effective_level(c), "computed_level": c.trust_level,
            "override": c.trust_override, "summary": c.summary, "website": c.website,
            "research_status": c.research_status, "researched_at": c.researched_at,
            "flags": c.flags or [], "reasons": c.trust_reasons or []}
        d["resumes"] = [{"id": r.id, "version": r.version, "template": r.template, "status": r.status}
                        for r in db.scalars(select(Resume).where(Resume.job_id == j.id).order_by(Resume.id))]
    return d


def _summary(rep: dict | None) -> dict | None:
    if not rep:
        return None
    return {"matched_required": rep.get("matched_required", [])[:8], "missing_required": rep.get("missing_required", [])[:8],
            "excluded_by": rep.get("excluded_by"), "note": rep.get("note"), "confidence": rep.get("confidence")}


def _threshold(db: Session) -> int:
    v = db.scalar(select(func.min(SearchProfile.min_score)).where(SearchProfile.enabled.is_(True)))
    return int(v) if v is not None else 60


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db), q: str | None = None, status: str = "active,saved",
              min_score: int | None = None, recommended: bool = False, source: str | None = None,
              freshness: str | None = None, remote: str | None = None, trust: str | None = None,
              sort: Literal["score", "posted", "seen", "created"] = "score", limit: int = 50, offset: int = 0):
    stmt = select(Job)
    sts = [x for x in status.split(",") if x]
    if sts and sts != ["all"]:
        stmt = stmt.where(Job.status.in_(sts))
    else:
        stmt = stmt.where(Job.status != "merged")
    if recommended:
        min_score = max(min_score or 0, _threshold(db))
    if min_score is not None:
        stmt = stmt.where(Job.match_score >= min_score)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Job.title.ilike(like), Job.company.ilike(like), Job.location.ilike(like)))
    if source:
        stmt = stmt.where(Job.id.in_(select(JobListing.job_id).join(JobSource, JobSource.id == JobListing.source_id)
                                     .where(JobSource.key == source)))
    if remote:
        stmt = stmt.where(Job.remote == remote)
    if trust:
        want = trust.split(",")
        cond = Job.trust_level.in_([w for w in want if w != "unassessed"])
        stmt = stmt.where(or_(cond, Job.trust_level.is_(None)) if "unassessed" in want else cond)
    if recommended:
        stmt = stmt.where(or_(Job.trust_level.is_(None), Job.trust_level != "high_risk"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {"score": (Job.match_score.is_(None), Job.match_score.desc(), Job.posted_at.desc()),
             "posted": (Job.posted_at.is_(None), Job.posted_at.desc()),
             "seen": (Job.last_seen_at.desc(),), "created": (Job.id.desc(),)}[sort]
    rows = list(db.scalars(stmt.order_by(*order).limit(min(max(limit, 1), 200)).offset(max(offset, 0))))
    items = [_job(j) for j in rows]
    if freshness:
        items = [i for i in items if i["freshness"] in freshness.split(",")]
    src_map: dict[int, list[str]] = {}
    if rows:
        for jid, key in db.execute(select(JobListing.job_id, JobSource.key).join(JobSource, JobSource.id == JobListing.source_id)
                                   .where(JobListing.job_id.in_([j.id for j in rows]))):
            src_map.setdefault(jid, []).append(key)
    for i in items:
        i["sources"] = sorted(set(src_map.get(i["id"], [i["source"]])))
    return {"total": total, "items": items, "threshold": _threshold(db)}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    j = db.get(Job, job_id) or _404("job not found")
    return _job(j, True, db)


class JobIn(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    company: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=100_000)
    location: str | None = Field(default=None, max_length=300)
    url: str | None = Field(default=None, max_length=1000, pattern=r"^(https?://.*)?$")
    # the employer's own application page/form, when it differs from the listing (e.g. a job board link)
    apply_url: str | None = Field(default=None, max_length=1000, pattern=r"^(https?://.*)?$")
    source: str | None = Field(default=None, max_length=60)  # marketplace key; detected from URL if omitted


def _score_inline(db: Session, job: Job) -> None:
    vp = verified_profile(db)
    profiles = list(db.scalars(select(SearchProfile).where(SearchProfile.enabled.is_(True))))
    best: tuple[int | None, dict] = (None, {})
    for sp in profiles or [None]:  # type: ignore[list-item]
        sc, rep = score_job(job, vp, sp)
        if best[0] is None or (sc is not None and sc > best[0]):
            best = (sc, rep)
    job.match_score, job.match_report = best


@router.post("/jobs")
def create_job(body: JobIn, db: Session = Depends(get_db)):
    """Manual import (any website, or a marketplace listing you copied). De-duplicated like discovery."""
    desc = body.description.strip()
    if 0 < len(desc) < 50:
        raise HTTPException(400, "description is too short - paste the full vacancy text, or leave it empty")
    det = detect_marketplace(body.url or "")
    key = body.source or (det[0].key if det else "manual")
    src = db.scalar(select(JobSource).where(JobSource.key == key)) or _404(f"unknown source '{key}'")
    ext = det[1] if det and det[0].key == key else \
        "manual:" + hashlib.sha256(f"{body.url or ''}|{body.company}|{body.title}".lower().encode()).hexdigest()[:20]
    li = Listing(external_id=ext, title=body.title.strip(), company=body.company.strip(), url=det[2] if det else body.url,
                 location=body.location, description=desc, description_complete=bool(desc),
                 apply_url=body.apply_url or None, raw={"imported": "manual"})
    outcome, job = upsert_listing(db, src, li, DedupeIndex.build(db))
    if desc and job.description != desc and outcome != "new" and job.needs_description:
        job.description, job.needs_description = desc, False
        refresh_job_risk(db, job)
    db.flush()
    _score_inline(db, job)
    audit("user", "job.import_manual", f"job:{job.id}", {"title": job.title, "outcome": outcome, "source": key}, db=db)
    return {**_job(job, True, db), "outcome": outcome}


class JobPatch(BaseModel):
    status: Literal["active", "saved", "dismissed"] | None = None
    description: str | None = Field(default=None, min_length=50, max_length=100_000)
    # set the employer's own application page you found (e.g. behind a job board's Apply button); "" clears it
    apply_url: str | None = Field(default=None, max_length=1000, pattern=r"^(https?://.*)?$")


@router.patch("/jobs/{job_id}")
def patch_job(job_id: int, body: JobPatch, db: Session = Depends(get_db)):
    j = db.get(Job, job_id) or _404("job not found")
    if j.status == "merged":
        raise HTTPException(409, f"this vacancy was merged into #{j.merged_into_id}")
    if body.status:
        j.status = body.status
    if body.apply_url is not None:
        j.apply_url = body.apply_url or None
    if body.description is not None:
        if j.description and not j.needs_description:
            raise HTTPException(409, "the stored original description is kept unchanged")
        j.description, j.needs_description = body.description.strip(), False
        j.description_hash, j.language, j.analysis = _desc_hash(j.description), detect_language(j.description), None
        _score_inline(db, j)
        refresh_job_risk(db, j)
    audit("user", "job.update", f"job:{j.id}", body.model_dump(exclude_none=True, exclude={"description"})
          | ({"description_added": True} if body.description else {}), db=db)
    return _job(j, True, db)


@router.post("/jobs/import-alert")
async def import_alert(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Import vacancies from a job-alert email you received (.eml, or saved .html/.txt)."""
    name = (file.filename or "").lower()
    if not name.endswith((".eml", ".html", ".htm", ".txt", ".mht", ".msg")) or name.endswith(".msg"):
        raise HTTPException(400, "upload the alert email as .eml (or a saved .html / .txt)")
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(413, "file too large (max 5 MB)")
    from app.services.alert_import import NoListings, import_alert_bytes

    try:
        res = import_alert_bytes(db, raw, _score_inline)
    except NoListings as e:
        raise HTTPException(422, "no LinkedIn / Indeed / StepStone / XING / Wellfound (or your own marketplace) "
                                 "job links found in this file") from e
    audit("user", "job.import_alert", None, {"marketplace": res["marketplace"],
                                              **{k: res[k] for k in ("new", "updated", "duplicate")}}, db=db)
    return res


# ================================================================ discovery control
class RunIn(BaseModel):
    profile_ids: list[int] | None = None
    source_keys: list[str] | None = None


@router.post("/discovery/run")
def run_discovery(body: RunIn, db: Session = Depends(get_db)):
    tid, _ = engine.enqueue("job_discovery", body.model_dump(exclude_none=True), max_attempts=2, priority=50,
                            idempotency_key=f"discovery:manual:{utcnow().isoformat()}", db=db)
    audit("user", "discovery.run", f"task:{tid}", body.model_dump(exclude_none=True), db=db)
    return {"task_id": tid, "engine": engine.state}


@router.post("/jobs/maintenance/{what}")
def maintenance(what: Literal["rescore", "verify", "dedupe"], db: Session = Depends(get_db)):
    agent = {"rescore": "job_matching", "verify": "job_freshness", "dedupe": "duplicate_detection"}[what]
    tid, _ = engine.enqueue(agent, {}, max_attempts=2, priority=60,
                            idempotency_key=f"{agent}:manual:{utcnow().isoformat()}", db=db)
    return {"task_id": tid, "agent": agent, "engine": engine.state}


@router.get("/discovery/summary")
def discovery_summary(db: Session = Depends(get_db)):
    from app.core.scheduler import intervals

    by_status = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    open_jobs = list(db.execute(select(Job.posted_at, Job.created_at, Job.status).where(Job.status.in_(OPEN))))
    fresh: dict[str, int] = {}
    for posted, created, st in open_jobs:
        f = freshness(Job(posted_at=posted, created_at=created, status=st))
        fresh[f] = fresh.get(f, 0) + 1
    thr = _threshold(db)
    return {
        "by_status": by_status, "by_freshness": fresh, "threshold": thr,
        "recommended": db.scalar(select(func.count()).select_from(Job).where(
            Job.status.in_(OPEN), Job.match_score >= thr,
            or_(Job.trust_level.is_(None), Job.trust_level != "high_risk"))) or 0,
        "unscored": db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(OPEN), Job.match_score.is_(None))) or 0,
        "needs_description": db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(OPEN), Job.needs_description.is_(True))) or 0,
        "profiles": db.scalar(select(func.count()).select_from(SearchProfile).where(SearchProfile.enabled.is_(True))) or 0,
        "schedule": intervals(), "engine": engine.state,
    }


# ================================================================ sources
def _source(src: JobSource, db: Session) -> dict[str, Any]:
    p = PLUGINS.get(src.kind)
    st = secrets().status()
    return {"id": src.id, "key": src.key, "kind": src.kind, "name": src.name, "config": src.config,
            "enabled": src.enabled, "builtin": src.builtin, "rate_limit_s": src.rate_limit_s,
            "last_run_at": src.last_run_at, "last_status": src.last_status, "last_error": src.last_error,
            "last_stats": src.last_stats, "plugin": p.describe() if p else None,
            "secrets_ok": all(st.get(n) for n in (p.secrets if p else [])),
            "listings": db.scalar(select(func.count()).select_from(JobListing).where(JobListing.source_id == src.id)) or 0,
            "listed_now": db.scalar(select(func.count()).select_from(JobListing)
                                    .where(JobListing.source_id == src.id, JobListing.still_listed.is_(True))) or 0}


@router.get("/sources")
def list_sources(db: Session = Depends(get_db)):
    return [_source(s, db) for s in db.scalars(select(JobSource).order_by(JobSource.builtin.desc(), JobSource.id))]


@router.get("/sources/plugins")
def list_plugins():
    return [{**p.describe(), "addable": p.access in ("public_board", "feed")} for p in PLUGINS.values()]


class SourceIn(BaseModel):
    kind: str
    name: str = Field(min_length=2, max_length=200)
    config: dict[str, Any] = {}
    rate_limit_s: float | None = Field(default=None, ge=0.5, le=600)


@router.post("/sources")
def add_source(body: SourceIn, db: Session = Depends(get_db)):
    p = PLUGINS.get(body.kind) or _404("unknown source type")
    if p.access not in ("public_board", "feed"):
        raise HTTPException(400, "this source type is built in; enable or configure the existing entry instead")
    try:
        cfg = p.validate_config(body.config)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    ident = next(iter(cfg.values()), body.name)
    key = f"{body.kind}:{re.sub(r'[^a-z0-9]+', '-', str(ident).lower()).strip('-')[:60]}"
    if db.scalar(select(JobSource).where(JobSource.key == key)):
        raise HTTPException(409, "this source is already configured")
    src = JobSource(key=key, kind=body.kind, name=body.name.strip(), config=cfg, enabled=True, builtin=False,
                    rate_limit_s=body.rate_limit_s or p.default_rate_limit_s)
    db.add(src)
    db.flush()
    audit("user", "source.add", f"source:{key}", {"kind": body.kind, "config": cfg}, db=db)
    return _source(src, db)


class SourcePatch(BaseModel):
    enabled: bool | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    config: dict[str, Any] | None = None
    rate_limit_s: float | None = Field(default=None, ge=0.5, le=600)


@router.patch("/sources/{sid}")
def patch_source(sid: int, body: SourcePatch, db: Session = Depends(get_db)):
    src = db.get(JobSource, sid) or _404("source not found")
    p = get_plugin(src.kind)
    if body.config is not None:
        try:
            src.config = p.validate_config(body.config)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    if body.enabled is not None:
        src.enabled = body.enabled
    if body.name:
        src.name = body.name.strip()
    if body.rate_limit_s is not None:
        src.rate_limit_s = max(body.rate_limit_s, p.default_rate_limit_s / 2)
    audit("user", "source.update", f"source:{src.key}", body.model_dump(exclude_none=True), db=db)
    return _source(src, db)


@router.delete("/sources/{sid}")
def delete_source(sid: int, db: Session = Depends(get_db)):
    src = db.get(JobSource, sid) or _404("source not found")
    if src.builtin:
        raise HTTPException(400, "built-in sources can be disabled, not deleted")
    if db.scalar(select(func.count()).select_from(JobListing).where(JobListing.source_id == sid)):
        raise HTTPException(409, "this source has stored vacancies; disable it instead (history is kept)")
    db.delete(src)
    audit("user", "source.delete", f"source:{src.key}", None, db=db)
    return {"deleted": src.key}


@router.post("/sources/{sid}/test")
def test_source(sid: int, db: Session = Depends(get_db)):
    src = db.get(JobSource, sid) or _404("source not found")
    if not get_plugin(src.kind).can_search:
        raise HTTPException(400, "import-only sources cannot be searched automatically")
    prof = db.scalar(select(SearchProfile).where(SearchProfile.enabled.is_(True)).order_by(SearchProfile.id))
    tid, _ = engine.enqueue("job_discovery", {"source_keys": [src.key], "dry_run": True,
                                              "profile_ids": [prof.id] if prof else None},
                            idempotency_key=f"source-test:{src.key}:{utcnow().isoformat()}", max_attempts=1,
                            priority=40, db=db)
    return {"task_id": tid, "engine": engine.state}


# ================================================================ search profiles
class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    keywords: list[str] = Field(default_factory=list, max_length=12)
    locations: list[str] = Field(default_factory=list, max_length=10)
    radius_km: int = Field(default=30, ge=0, le=200)
    remote: Literal["any", "remote", "hybrid", "onsite"] = "any"
    exclude_keywords: list[str] = Field(default_factory=list, max_length=30)
    max_age_days: int = Field(default=30, ge=1, le=120)
    min_score: int = Field(default=60, ge=0, le=100)
    source_keys: list[str] = Field(default_factory=list)
    enabled: bool = True


def _clean(xs: list[str]) -> list[str]:
    return [x for x in dict.fromkeys(" ".join(str(v).split())[:80] for v in xs) if x]


def _profile(p: SearchProfile) -> dict[str, Any]:
    return {c: getattr(p, c) for c in ("id", "name", "keywords", "locations", "radius_km", "remote",
                                       "exclude_keywords", "max_age_days", "min_score", "source_keys",
                                       "enabled", "created_at")}


@router.get("/search-profiles")
def list_profiles(db: Session = Depends(get_db)):
    return [_profile(p) for p in db.scalars(select(SearchProfile).order_by(SearchProfile.id))]


def _apply(p: SearchProfile, body: ProfileIn, db: Session) -> None:
    known = set(db.scalars(select(JobSource.key)))
    bad = [k for k in body.source_keys if k not in known]
    if bad:
        raise HTTPException(400, f"unknown sources: {', '.join(bad)}")
    p.name, p.radius_km, p.remote = body.name.strip(), body.radius_km, body.remote
    p.keywords, p.locations = _clean(body.keywords), _clean(body.locations)
    p.exclude_keywords, p.source_keys = _clean(body.exclude_keywords), body.source_keys
    p.max_age_days, p.min_score, p.enabled = body.max_age_days, body.min_score, body.enabled


@router.post("/search-profiles")
def create_profile(body: ProfileIn, db: Session = Depends(get_db)):
    if not body.keywords:
        raise HTTPException(400, "add at least one job title / keyword")
    p = SearchProfile()
    _apply(p, body, db)
    db.add(p)
    db.flush()
    audit("user", "search_profile.create", f"search_profile:{p.id}", _profile(p) | {"created_at": None}, db=db)
    return _profile(p)


@router.put("/search-profiles/{pid}")
def update_profile(pid: int, body: ProfileIn, db: Session = Depends(get_db)):
    p = db.get(SearchProfile, pid) or _404("search profile not found")
    _apply(p, body, db)
    audit("user", "search_profile.update", f"search_profile:{p.id}", None, db=db)
    return _profile(p)


@router.delete("/search-profiles/{pid}")
def delete_profile(pid: int, db: Session = Depends(get_db)):
    p = db.get(SearchProfile, pid) or _404("search profile not found")
    db.delete(p)
    audit("user", "search_profile.delete", f"search_profile:{pid}", {"name": p.name}, db=db)
    return {"deleted": pid}



# ================================================================ recruiter posts (brief §14)
class PostText(BaseModel):
    text: str = Field(min_length=20, max_length=20_000)
    post_url: str | None = Field(default=None, max_length=1000, pattern=r"^(https?://.*)?$")


class PostAdd(PostText):
    poster: str | None = Field(default=None, max_length=200)
    title: str = Field(min_length=2, max_length=300)
    company: str = Field(min_length=1, max_length=300)
    location: str | None = Field(default=None, max_length=200)
    recipient: str | None = Field(default=None, max_length=320)
    confirm_not_hiring: bool = False


@router.post("/recruiter-posts/analyse")
def analyse_post(body: PostText):
    """Read-only: what the pasted post literally says (nothing is stored)."""
    from app.services.recruiter_posts import analyse
    return analyse(body.text, body.post_url or None)


@router.post("/recruiter-posts")
def add_post(body: PostAdd, db: Session = Depends(get_db)):
    return _add_post(body, db)


def _add_post(body: PostAdd, db: Session) -> dict[str, Any]:
    from app.services.recruiter_posts import analyse
    a = analyse(body.text, body.post_url or None)
    if body.recipient and body.recipient.strip().lower() not in a["emails"]:
        raise HTTPException(400, "That address is not in the post. JobHunter only uses addresses written in the post.")
    if not a["is_hiring"] and not body.confirm_not_hiring:
        raise HTTPException(400, "This does not look like a hiring post - confirm it is one to add it anyway.")
    tid, _ = engine.enqueue("linkedin_recruiter", body.model_dump(), priority=40, max_attempts=1,
                            idempotency_key="post:" + hashlib.sha256(" ".join(body.text.lower().split()).encode()).hexdigest()[:24]
                            + f":{utcnow().isoformat()}", db=db)
    audit("user", "recruiter_post.add", None, {"title": body.title, "company": body.company,
                                                "recipient": bool(body.recipient)}, db=db)
    return {"task_id": tid, "engine": engine.state}


# ================================================================ screen capture of posts (you press the key)
class HotkeyIn(BaseModel):
    enabled: bool
    key: Literal["Z", "J", "K", "Q", "S"] = "Z"


class CaptureEdit(BaseModel):
    text: str = Field(min_length=20, max_length=20_000)


class CaptureAdd(BaseModel):
    poster: str | None = Field(default=None, max_length=200)
    title: str = Field(min_length=2, max_length=300)
    company: str = Field(min_length=1, max_length=300)
    location: str | None = Field(default=None, max_length=200)
    recipient: str | None = Field(default=None, max_length=320)
    post_url: str | None = Field(default=None, max_length=1000, pattern=r"^(https?://.*)?$")
    confirm_not_hiring: bool = False


@router.get("/captures/status")
def capture_status():
    from app.services import capture_hotkey
    from app.services.screen_capture import ocr_status
    return {"ocr": ocr_status(), "hotkey": capture_hotkey.listener.status(), "setting": capture_hotkey.load_setting()}


@router.put("/captures/hotkey")
def capture_hotkey_set(body: HotkeyIn):
    from app.services import capture_hotkey
    from app.services.screen_capture import ocr_status
    if body.enabled and not (st := ocr_status())["available"]:
        raise HTTPException(400, st["error"])
    value = body.model_dump()
    capture_hotkey.save_setting(value)
    capture_hotkey.apply(value)
    audit("user", "capture.hotkey", None, value)
    return capture_status()


@router.get("/captures")
def list_captures(status: str = "new", limit: int = 100, db: Session = Depends(get_db)):
    from app.models import PostCapture
    from app.services.screen_capture import row_dict
    q = select(PostCapture).order_by(PostCapture.id.desc()).limit(max(1, min(limit, 500)))
    if status != "all":
        q = q.where(PostCapture.status.in_(status.split(",")))
    return [row_dict(r) for r in db.scalars(q)]


@router.post("/captures/image")
async def capture_image(file: UploadFile = File(...)):
    """A screenshot you pasted (Win+Shift+S, then Ctrl+V). Read in memory; only the text is stored."""
    import asyncio

    from app.services.screen_capture import MAX_IMAGE_BYTES, CaptureUnavailable, capture_once, load_image, ocr_status
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "image too large (max 15 MB)")
    if not (st := ocr_status())["available"]:
        raise HTTPException(400, st["error"])
    try:
        img = load_image(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    try:
        row = await asyncio.to_thread(capture_once, "paste", img)
    except (ValueError, CaptureUnavailable) as e:
        raise HTTPException(422, str(e)) from e
    audit("user", "capture.paste", f"post_capture:{row['id']}", {"outcome": row["outcome"]})
    return row


@router.patch("/captures/{cid}")
def edit_capture(cid: int, body: CaptureEdit, db: Session = Depends(get_db)):
    """Correct what OCR read; the post is analysed again."""
    from app.models import PostCapture
    from app.services.recruiter_posts import analyse
    from app.services.screen_capture import norm_hash, row_dict
    c = db.get(PostCapture, cid) or _404("capture not found")
    c.text, c.text_hash, c.analysis, c.updated_at = body.text.strip(), norm_hash(body.text), analyse(body.text), utcnow()
    return row_dict(c)


@router.post("/captures/{cid}/add")
def add_capture(cid: int, body: CaptureAdd, db: Session = Depends(get_db)):
    """Turn a reviewed capture into a vacancy: exactly the same checks as a pasted recruiter post."""
    from app.models import PostCapture
    from app.services.screen_capture import row_dict
    c = db.get(PostCapture, cid) or _404("capture not found")
    if c.status == "added":
        raise HTTPException(409, "this capture was already added as a vacancy")
    res = _add_post(PostAdd(text=c.text, **body.model_dump()), db)
    c.status, c.task_id, c.updated_at = "added", res["task_id"], utcnow()
    return {**res, "capture": row_dict(c)}


@router.post("/captures/{cid}/dismiss")
def dismiss_capture(cid: int, db: Session = Depends(get_db)):
    from app.models import PostCapture
    from app.services.screen_capture import row_dict
    c = db.get(PostCapture, cid) or _404("capture not found")
    c.status, c.updated_at = "dismissed", utcnow()
    return row_dict(c)


@router.delete("/captures")
def clear_captures(status: str = "dismissed", db: Session = Depends(get_db)):
    """Delete captured text you no longer need (dismissed ones by default; 'all' clears everything)."""
    from sqlalchemy import delete

    from app.models import PostCapture
    q = delete(PostCapture)
    if status != "all":
        q = q.where(PostCapture.status.in_(status.split(",")))
    n = db.execute(q).rowcount
    audit("user", "capture.clear", None, {"status": status, "deleted": n}, db=db)
    return {"deleted": n}


# ================================================================ Find on LinkedIn (links only; you open them)
class FinderSettings(BaseModel):
    period: Literal["past-24h", "past-week"] = "past-24h"
    kinds: list[Literal["posts", "jobs", "recruiters", "other"]] = ["posts", "jobs", "recruiters", "other"]
    max_titles: int = Field(default=15, ge=1, le=60)


def _finder(db: Session) -> dict[str, Any]:
    from app.services import linkedin_finder as lf
    v = lf.load_state(db)
    profiles = list(db.scalars(select(SearchProfile)))
    plan = lf.ranked(lf.build_plan(profiles, v["settings"]), v)
    lf.save_state(db, v)  # starts a fresh checklist on a new day
    titles = lf._titles([p for p in profiles if p.enabled], 10_000)
    return {"day": v["day"], "settings": v["settings"], "searches": plan,
            "done_today": sum(1 for p in plan if p["done_today"]), "total": len(plan),
            "profiles": sum(1 for p in profiles if p.enabled), "titles": len(titles),
            "titles_used": min(len(titles), int(v["settings"].get("max_titles", 15)))}


@router.get("/finder")
def finder_plan(db: Session = Depends(get_db)):
    return _finder(db)


@router.put("/finder/settings")
def finder_settings(body: FinderSettings, db: Session = Depends(get_db)):
    from app.services import linkedin_finder as lf
    v = lf.load_state(db)
    v["settings"] = body.model_dump()
    lf.save_state(db, v)
    db.flush()
    return _finder(db)


@router.post("/finder/{sid}/opened")
def finder_opened(sid: str, db: Session = Depends(get_db)):
    """You opened this search in your browser (JobHunter itself never contacts LinkedIn)."""
    from app.services import linkedin_finder as lf
    if not re.fullmatch(r"[0-9a-f]{12}", sid):
        raise HTTPException(400, "unknown search")
    lf.mark_opened(db, sid)
    db.flush()
    return _finder(db)


@router.post("/finder/{sid}/undo")
def finder_undo(sid: str, db: Session = Depends(get_db)):
    from app.services import linkedin_finder as lf
    v = lf.load_state(db)
    v["done"] = [x for x in v["done"] if x != sid]
    lf.save_state(db, v)
    db.flush()
    return _finder(db)


@router.post("/finder/reset")
def finder_reset(db: Session = Depends(get_db)):
    """Start today's checklist again (what each search found is kept)."""
    from app.services import linkedin_finder as lf
    v = lf.load_state(db)
    v["done"] = []
    lf.save_state(db, v)
    db.flush()
    return _finder(db)
