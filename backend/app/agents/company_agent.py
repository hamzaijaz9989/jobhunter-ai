"""Company Investigation Agent (Phase 5)."""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.agents.base import Agent, AgentContext, PermanentError
from app.core.logs import notify
from app.db import session_scope, utcnow
from app.models import Company, Job, SearchProfile, Setting
from app.services.company_research import research_company
from app.services.companies import apply_research, jobs_payload

RESEARCH_MAX_AGE_DAYS = 30
CONTACT_RE = re.compile(r"^([^@\s]+@[^@\s]+\.[a-z]{2,}|https?://\S+)$", re.I)


def wikimedia_contact(s) -> str | None:
    row = s.get(Setting, "pref:research")
    v = (row.value or {}).get("wikimedia_contact") if row and isinstance(row.value, dict) else None
    return v.strip() if isinstance(v, str) and CONTACT_RE.match(v.strip()) else None


class CompanyIn(BaseModel):
    company_ids: list[int] | None = None
    pending: bool = False  # research companies of relevant open vacancies that are new or stale
    force: bool = False  # re-research even if recent
    max_companies: int = Field(default=25, ge=1, le=100)


class CompanyOut(BaseModel):
    researched: int
    results: list[dict[str, Any]]
    errors: int = 0
    high_risk_jobs: int = 0


class CompanyInvestigationAgent(Agent):
    name = "company_investigation"
    title = "Company Investigation Agent"
    responsibility = ("Checks employers before you apply: official website and legal notice, the GLEIF legal-entity "
                      "register, Wikidata, domain age, where the vacancy was published, and fraud signs in the "
                      "vacancy text. Assigns a trust level with the evidence behind it.")
    phase = 5
    exclusive_group = "companies"
    input_model = CompanyIn
    output_model = CompanyOut

    def _targets(self, inp: CompanyIn) -> list[int]:
        stale = utcnow() - timedelta(days=RESEARCH_MAX_AGE_DAYS)
        with session_scope() as s:
            if inp.company_ids:
                q = select(Company.id).where(Company.id.in_(inp.company_ids))
                if not inp.force:
                    q = q.where(or_(Company.researched_at.is_(None), Company.researched_at < stale))
                return list(s.scalars(q))[: inp.max_companies]
            thr = s.scalar(select(SearchProfile.min_score).where(SearchProfile.enabled.is_(True))
                           .order_by(SearchProfile.min_score)) or 60
            relevant = (select(Job.company_id).where(Job.company_id.is_not(None), Job.status.in_(["active", "saved"]),
                                                     or_(Job.status == "saved", Job.match_score >= thr - 10)))
            q = (select(Company.id).where(Company.id.in_(relevant))
                 .where(or_(Company.researched_at.is_(None), Company.researched_at < stale))
                 .order_by(Company.researched_at.is_not(None), Company.id))
            return list(s.scalars(q.limit(inp.max_companies)))

    def run(self, ctx: AgentContext, inp: CompanyIn) -> CompanyOut:  # type: ignore[override]
        if not inp.company_ids and not inp.pending:
            raise PermanentError("Say which companies to research (company_ids) or use pending=true.")
        targets = ctx.checkpoint.get("targets") or self._targets(inp)
        done: list[int] = list(ctx.checkpoint.get("done", []))
        results: list[dict[str, Any]] = list(ctx.checkpoint.get("results", []))
        ctx.save_checkpoint(targets=targets)
        with session_scope() as s:
            contact = wikimedia_contact(s)
        for cid in targets:
            if cid in done:
                continue
            ctx.raise_if_stopping()
            with session_scope() as s:
                c = s.get(Company, cid)
                if not c:
                    done.append(cid)
                    continue
                name, website = c.name, (c.website if c.website_source == "user" else None)
                jobs = jobs_payload(s, c)
            try:
                res = research_company(name, website=website, jobs=jobs, wikimedia_contact=contact,
                                       should_stop=ctx.should_stop)
                ctx.raise_if_stopping()
                with session_scope() as s:
                    c = s.get(Company, cid)
                    if c:
                        apply_research(s, c, res)
                        results.append({"id": cid, "name": name, "level": c.trust_level, "requests": res.requests,
                                        "partial": res.partial})
                ctx.log(f"{name}: {results[-1]['level']} ({res.requests} requests)", agent=self.name)
            except Exception as e:  # one company never stops the others
                if ctx.should_stop():
                    ctx.raise_if_stopping()
                with session_scope() as s:
                    c = s.get(Company, cid)
                    if c:
                        c.research_status, c.research_error = "error", f"{type(e).__name__}: {e}"[:500]
                results.append({"id": cid, "name": name, "error": str(e)[:200]})
                ctx.log(f"{name}: research failed - {e}", agent=self.name, level="warning")
            done.append(cid)
            ctx.save_checkpoint(done=done, results=results)
        with session_scope() as s:
            ids = [r["id"] for r in results if "level" in r]
            hr = s.query(Job).filter(Job.company_id.in_(ids), Job.trust_level == "high_risk",
                                     Job.status.in_(["active", "saved"])).count() if ids else 0
        if hr:
            notify(f"{hr} vacanc{'y' if hr == 1 else 'ies'} flagged HIGH RISK",
                   "Company research found serious warning signs. Review them before applying.",
                   kind="warning", link="/companies")
        return CompanyOut(researched=sum(1 for r in results if "level" in r), results=results,
                          errors=sum(1 for r in results if "error" in r), high_risk_jobs=hr)
