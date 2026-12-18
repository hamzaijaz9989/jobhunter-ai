"""Company research API (Phase 5)."""
from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.engine import engine
from app.core.logs import audit
from app.db import get_db, session_scope, utcnow
from app.models import Company, Job
from app.services.company_research import LEVEL_LABEL, LEVELS
from app.services.companies import effective_level, link_all, reassess, risk_gate
from app.services.vacancy_risk import registrable_domain

router = APIRouter(prefix="/api", tags=["companies"])
OPEN = ("active", "saved")


def link_existing() -> None:
    with session_scope() as s:
        link_all(s)


def _manual_links(c: Company) -> list[dict[str, str]]:
    n = quote_plus(c.legal_name or c.name)
    return [
        {"label": "Handelsregister (official German register)", "url": "https://www.handelsregister.de/rp_web/normalesuche/welcome.xhtml",
         "hint": f"Search for \"{c.legal_name or c.name}\" - automated queries are not permitted there."},
        {"label": "LinkedIn company search", "url": f"https://www.linkedin.com/search/results/companies/?keywords={n}",
         "hint": "Check that a company page exists and employees list it as their employer."},
        {"label": "Employer reviews (kununu / Glassdoor)", "url": f"https://duckduckgo.com/?q={n}+kununu+OR+glassdoor",
         "hint": "Read a few recent reviews."},
        {"label": "Fraud reports", "url": f"https://duckduckgo.com/?q={n}+Betrug+OR+scam+OR+Fake",
         "hint": "Look for warnings about fake job offers using this name."},
    ]


def _brief(c: Company, stats: dict[int, tuple[int, int | None, int]] | None = None) -> dict[str, Any]:
    n, best, hr = (stats or {}).get(c.id, (0, None, 0))
    return {"id": c.id, "name": c.name, "legal_name": c.legal_name, "website": c.website, "domain": c.domain,
            "trust_level": effective_level(c), "computed_level": c.trust_level, "override": c.trust_override,
            "research_status": c.research_status, "researched_at": c.researched_at, "city": c.city,
            "open_jobs": n, "best_score": best, "high_risk_jobs": hr,
            "warnings": sum(1 for f in (c.flags or []) if f["severity"] in ("critical", "major"))}


def _stats(db: Session, ids: list[int]) -> dict[int, tuple[int, int | None, int]]:
    if not ids:
        return {}
    rows = db.execute(select(Job.company_id, func.count(), func.max(Job.match_score),
                             func.sum(case((Job.trust_level == "high_risk", 1), else_=0)))
                      .where(Job.company_id.in_(ids), Job.status.in_(OPEN)).group_by(Job.company_id))
    return {cid: (n, best, int(hr or 0)) for cid, n, best, hr in rows}


@router.get("/companies")
def list_companies(db: Session = Depends(get_db), q: str | None = None, trust: str | None = None,
                   status: Literal["all", "open"] = "open", limit: int = 100, offset: int = 0):
    stmt = select(Company)
    if status == "open":
        stmt = stmt.where(Company.id.in_(select(Job.company_id).where(Job.status.in_(OPEN))))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.legal_name.ilike(like), Company.domain.ilike(like)))
    if trust:
        want = trust.split(",")
        eff = func.coalesce(Company.trust_override, Company.trust_level)
        cond = eff.in_([w for w in want if w != "unassessed"])
        stmt = stmt.where(or_(cond, eff.is_(None)) if "unassessed" in want else cond)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(Company.researched_at.is_(None).desc(), Company.name)
                           .limit(min(max(limit, 1), 300)).offset(max(offset, 0))))
    st = _stats(db, [c.id for c in rows])
    counts = dict(db.execute(select(func.coalesce(Company.trust_override, Company.trust_level), func.count())
                             .where(Company.id.in_(select(Job.company_id).where(Job.status.in_(OPEN))))
                             .group_by(func.coalesce(Company.trust_override, Company.trust_level))).all())
    return {"total": total, "items": [_brief(c, st) for c in rows],
            "by_level": {(k or "unassessed"): v for k, v in counts.items()},
            "levels": [{"id": lv, "label": LEVEL_LABEL[lv]} for lv in LEVELS]}


@router.get("/companies/{cid}")
def get_company(cid: int, db: Session = Depends(get_db)):
    c = db.get(Company, cid) or _404()
    d = _brief(c, _stats(db, [c.id]))
    d.update({
        "register_number": c.register_number, "register_court": c.register_court, "vat_id": c.vat_id, "lei": c.lei,
        "wikidata_id": c.wikidata_id, "country": c.country, "employees": c.employees, "founded": c.founded,
        "linkedin_url": c.linkedin_url, "website_source": c.website_source, "evidence": c.evidence or [],
        "flags": c.flags or [], "reasons": c.trust_reasons or [], "summary": c.summary,
        "override_note": c.override_note, "research_error": c.research_error,
        "manual_checks": {k: v for k, v in (c.manual_checks or {}).items() if not k.startswith("_")},
        "manual_links": _manual_links(c),
        "jobs": [{"id": j.id, "title": j.title, "location": j.location, "status": j.status,
                  "match_score": j.match_score, "trust_level": j.trust_level, "risk_flags": j.risk_flags or [],
                  "risk_gate": risk_gate(j)}
                 for j in db.scalars(select(Job).where(Job.company_id == c.id, Job.status != "merged")
                                     .order_by(Job.match_score.desc().nulls_last()))],
    })
    return d


def _404(what: str = "company not found"):
    raise HTTPException(404, what)


@router.post("/companies/{cid}/research")
def research_one(cid: int, db: Session = Depends(get_db)):
    c = db.get(Company, cid) or _404()
    tid, _ = engine.enqueue("company_investigation", {"company_ids": [c.id], "force": True}, priority=60,
                            idempotency_key=f"company:{c.id}:{utcnow().isoformat()}", max_attempts=2, db=db)
    audit("user", "company.research", f"company:{c.id}", {"name": c.name}, db=db)
    return {"task_id": tid, "engine": engine.state}


@router.post("/companies/research-pending")
def research_pending(db: Session = Depends(get_db)):
    tid, _ = engine.enqueue("company_investigation", {"pending": True}, priority=120,
                            idempotency_key=f"companies:manual:{utcnow().isoformat()}", max_attempts=2, db=db)
    audit("user", "company.research_pending", f"task:{tid}", {}, db=db)
    return {"task_id": tid, "engine": engine.state}


class ManualChecks(BaseModel):
    linkedin: Literal["found", "not_found", "not_checked"] | None = None
    register_confirmed: bool | None = None
    reviews_note: str | None = Field(default=None, max_length=1000)
    reported_scam: bool | None = None


class CompanyPatch(BaseModel):
    website: str | None = Field(default=None, max_length=500, pattern=r"^(https?://)?[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/\S*)?$|^$")
    manual_checks: ManualChecks | None = None
    trust_override: Literal["verified", "appears_legitimate", "needs_verification", "suspicious", "high_risk", "none"] | None = None
    override_note: str | None = Field(default=None, max_length=1000)


@router.patch("/companies/{cid}")
def patch_company(cid: int, body: CompanyPatch, db: Session = Depends(get_db)):
    c = db.get(Company, cid) or _404()
    changes: dict[str, Any] = {}
    if body.website is not None:
        w = body.website.strip()
        if w and not w.startswith(("http://", "https://")):
            w = "https://" + w
        c.website, c.website_source, c.domain = (w or None), ("user" if w else None), registrable_domain(w) if w else None
        changes["website"] = c.website
    if body.manual_checks is not None:
        mc = dict(c.manual_checks or {})
        for k, v in body.manual_checks.model_dump(exclude_none=True).items():
            mc[k] = v
        mc["_updated_at"] = utcnow().isoformat(timespec="seconds")
        c.manual_checks = mc
        changes["manual_checks"] = body.manual_checks.model_dump(exclude_none=True)
    if body.trust_override is not None:
        if body.trust_override == "none":
            c.trust_override, c.override_note = None, None
        else:
            if not (body.override_note or "").strip():
                raise HTTPException(400, "say why you are overriding the assessment (override_note)")
            c.trust_override, c.override_note = body.trust_override, body.override_note.strip()
        changes["trust_override"] = body.trust_override
        changes["override_note"] = c.override_note
    reassess(db, c)
    audit("user", "company.update", f"company:{c.id}", changes, db=db)
    if body.website is not None and c.website:
        engine.enqueue("company_investigation", {"company_ids": [c.id], "force": True}, priority=60,
                       idempotency_key=f"company:{c.id}:site:{utcnow().isoformat()}", max_attempts=2, db=db)
    return get_company(c.id, db)


class RiskAck(BaseModel):
    note: str = Field(min_length=5, max_length=1000)


@router.post("/jobs/{job_id}/risk-ack")
def acknowledge_risk(job_id: int, body: RiskAck, db: Session = Depends(get_db)):
    """You reviewed the high-risk warning for this vacancy and still want to prepare an application."""
    j = db.get(Job, job_id) or _404("job not found")
    if j.trust_level != "high_risk":
        raise HTTPException(409, "this vacancy is not flagged high risk")
    j.risk_ack_at, j.risk_ack_note = utcnow(), body.note.strip()
    audit("user", "job.risk_acknowledged", f"job:{j.id}",
          {"note": j.risk_ack_note, "flags": [f["code"] for f in (j.risk_flags or [])]}, db=db)
    return risk_gate(j)


@router.delete("/jobs/{job_id}/risk-ack")
def withdraw_risk_ack(job_id: int, db: Session = Depends(get_db)):
    j = db.get(Job, job_id) or _404("job not found")
    j.risk_ack_at, j.risk_ack_note = None, None
    audit("user", "job.risk_ack_withdrawn", f"job:{j.id}", {}, db=db)
    return risk_gate(j)
