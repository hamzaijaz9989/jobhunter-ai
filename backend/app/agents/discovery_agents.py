"""Phase 4 agents: Job Discovery, Job Matching, Duplicate Detection, Job Freshness.

Each source is isolated: a failing or blocked source is recorded and the others continue.
Progress is checkpointed per (search profile, source) so STOP / crash resumes, not restarts.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from app.agents.base import Agent, AgentContext, PermanentError
from app.core.logs import notify
from app.core.secrets import secrets
from app.db import session_scope, utcnow
from app.models import Job, JobListing, JobSource, SearchProfile
from app.services.discovery import (DedupeIndex, freshness, mark_absent, merge_into, set_listing_verified,
                                    upsert_listing)
from app.services.matching import score_job
from app.services.profile import verified_profile
from app.services.sources import get_plugin
from app.services.sources.base import (Http, Listing, SearchQuery, SourceBlocked, SourceError,
                                       SourceNotConfigured, SourcePlugin)

OPEN = ("active", "saved")


def _secrets(plugin: SourcePlugin) -> dict[str, str]:
    out = {}
    for name in plugin.secrets:
        v = secrets().get(name)
        if v:
            out[name] = v
    return out


def _query(sp: SearchProfile | None) -> SearchQuery:
    if not sp:
        return SearchQuery()
    return SearchQuery(keywords=list(sp.keywords), locations=list(sp.locations), radius_km=sp.radius_km,
                       remote=sp.remote, max_age_days=sp.max_age_days)


def _best_score(job: Job, vp: dict, profiles: list[SearchProfile]) -> None:
    best: tuple[int | None, dict] = (None, {})
    for sp in profiles or [None]:  # type: ignore[list-item]
        sc, rep = score_job(job, vp, sp)
        if best[0] is None or (sc is not None and sc > best[0]):
            best = (sc, rep)
    job.match_score, job.match_report = best


# ================================================================ discovery
class DiscoveryIn(BaseModel):
    profile_ids: list[int] | None = None
    source_keys: list[str] | None = None
    dry_run: bool = False


class DiscoveryOut(BaseModel):
    runs: list[dict[str, Any]]
    new_jobs: int
    updated: int
    duplicates: int
    recommended_new: int
    dry_run: bool = False
    sample: list[dict[str, Any]] = []


class JobDiscoveryAgent(Agent):
    name = "job_discovery"
    title = "Job Discovery Agent"
    responsibility = ("Queries enabled job sources with your search profiles through their source modules "
                      "(public APIs / feeds only), stores full vacancy snapshots, de-duplicates and scores them.")
    phase = 4
    exclusive_group = "jobs"
    input_model = DiscoveryIn
    output_model = DiscoveryOut

    def run(self, ctx: AgentContext, inp: DiscoveryIn) -> DiscoveryOut:  # type: ignore[override]
        with session_scope() as s:
            q = select(SearchProfile).where(SearchProfile.enabled.is_(True))
            if inp.profile_ids:
                q = select(SearchProfile).where(SearchProfile.id.in_(inp.profile_ids))
            profiles = list(s.scalars(q))
            for p in profiles:
                s.expunge(p)
            sq = select(JobSource).where(JobSource.enabled.is_(True))
            if inp.source_keys:
                sq = select(JobSource).where(JobSource.key.in_(inp.source_keys))
            sources = [(src.id, src.key, src.kind, dict(src.config or {}), src.rate_limit_s)
                       for src in s.scalars(sq)]
            vp = verified_profile(s)
        if not profiles and not inp.dry_run:
            raise PermanentError("No enabled search profile. Create one in Job Search Configuration first.")
        plan = []
        for sp in profiles or [None]:  # type: ignore[list-item]
            for sid, key, kind, cfg, rate in sources:
                plugin = get_plugin(kind)
                if not plugin.can_search:
                    continue
                if sp and sp.source_keys and key not in sp.source_keys:
                    continue
                plan.append((sp, sid, key, plugin, cfg, rate))
        if not plan:
            raise PermanentError("No searchable source is enabled for the selected profile(s).")

        done: list[str] = list(ctx.checkpoint.get("done", []))
        runs: list[dict] = list(ctx.checkpoint.get("runs", []))
        sample: list[dict] = []
        for sp, sid, key, plugin, cfg, rate in plan:
            tag = f"{sp.id if sp else 0}:{key}"
            if tag in done:
                continue
            ctx.raise_if_stopping()
            stat = self._run_one(ctx, sp, sid, key, plugin, cfg, rate, vp, profiles, inp.dry_run, sample)
            runs.append(stat)
            done.append(tag)
            if not inp.dry_run:
                ctx.save_checkpoint(done=done, runs=runs)
        tot = lambda k: sum(r.get(k, 0) for r in runs)  # noqa: E731
        rec = tot("recommended_new")
        if not inp.dry_run and (tot("new") or tot("duplicates")):
            from app.core.engine import engine  # research employers of relevant new vacancies next

            engine.enqueue("company_investigation", {"pending": True}, idempotency_key=f"companies:after:{ctx.task_id}",
                           priority=150, max_attempts=2)
        if rec and not inp.dry_run:
            notify(f"{rec} new recommended job(s) found", f"Discovery stored {tot('new')} new vacancies.",
                   kind="jobs", link="/recommended")
        return DiscoveryOut(runs=runs, new_jobs=tot("new"), updated=tot("updated"), duplicates=tot("duplicates"),
                            recommended_new=rec, dry_run=inp.dry_run, sample=sample[:10])

    def _run_one(self, ctx: AgentContext, sp: SearchProfile | None, sid: int, key: str, plugin: SourcePlugin,
                 cfg: dict, rate: float, vp: dict, profiles: list[SearchProfile], dry: bool,
                 sample: list[dict]) -> dict[str, Any]:
        stat: dict[str, Any] = {"source": key, "profile": sp.name if sp else None, "status": "ok", "fetched": 0,
                                "new": 0, "updated": 0, "duplicates": 0, "filtered": 0, "details_fetched": 0,
                                "no_longer_listed": 0, "recommended_new": 0, "requests": 0}
        q = _query(sp)
        cutoff = utcnow() - timedelta(days=q.max_age_days)
        excl = [k.lower() for k in (sp.exclude_keywords if sp else []) if k]
        http = Http(rate, should_stop=ctx.should_stop)
        try:
            res = plugin.search(http, cfg, q, _secrets(plugin))
            stat["fetched"] = len(res.listings)
            keep: list[Listing] = []
            for li in res.listings:
                if li.posted_at and li.posted_at < cutoff:
                    stat["filtered"] += 1
                elif any(k in li.title.lower() for k in excl):
                    stat["filtered"] += 1
                else:
                    keep.append(li)
            if dry:
                sample.extend({"title": li.title, "company": li.company, "location": li.location,
                               "url": li.url, "posted_at": li.posted_at.isoformat() if li.posted_at else None}
                              for li in keep[:5])
                stat["would_store"] = len(keep)
                return stat
            with session_scope() as s:
                known = set(s.scalars(select(JobListing.external_id).where(JobListing.source_id == sid)))
            limit = int(cfg.get("detail_limit", 40))
            for li in keep:
                if not li.description_complete and li.external_id not in known and stat["details_fetched"] < limit:
                    ctx.raise_if_stopping()
                    try:
                        plugin.fetch_details(http, cfg, li)
                        stat["details_fetched"] += 1
                    except SourceBlocked:
                        raise
                    except SourceError as e:
                        stat.setdefault("detail_errors", 0)
                        stat["detail_errors"] += 1
                        stat["last_detail_error"] = str(e)[:200]
            min_score = sp.min_score if sp else 60
            with session_scope() as s:
                src = s.get(JobSource, sid)
                assert src
                ix = DedupeIndex.build(s)
                for li in keep:
                    outcome, job = upsert_listing(s, src, li, ix)
                    stat["new" if outcome == "new" else "updated" if outcome == "updated" else "duplicates"] += 1
                    if outcome != "updated" or job.match_score is None or job.analysis is None:
                        _best_score(job, vp, profiles)
                    if outcome == "new" and job.match_score is not None and job.match_score >= min_score:
                        stat["recommended_new"] += 1
                if res.complete_list and res.all_ids is not None:
                    stat["no_longer_listed"] = mark_absent(s, src, res.all_ids)
                stat["requests"] = http.requests
                src.last_run_at, src.last_status, src.last_error = utcnow(), "ok", None
                src.last_stats = dict(stat)
            ctx.log(f"{key}: {stat['fetched']} fetched, {stat['new']} new, {stat['duplicates']} duplicates, "
                    f"{stat['filtered']} filtered", agent=self.name, data=stat)
        except (SourceBlocked, SourceNotConfigured, SourceError) as e:
            if ctx.should_stop():
                ctx.raise_if_stopping()
            stat["status"] = ("blocked" if isinstance(e, SourceBlocked) else
                              "not_configured" if isinstance(e, SourceNotConfigured) else "error")
            stat["error"] = str(e)[:300]
            stat["requests"] = http.requests
            if not dry:
                with session_scope() as s:
                    src = s.get(JobSource, sid)
                    if src:
                        src.last_run_at, src.last_status, src.last_error, src.last_stats = \
                            utcnow(), stat["status"], stat["error"], dict(stat)
            ctx.log(f"{key}: {stat['status']} - {stat['error']}", agent=self.name,
                    level="warning" if stat["status"] != "error" else "error")
        finally:
            stat["requests"] = http.requests
            http.close()
        return stat


# ================================================================ matching
class MatchIn(BaseModel):
    job_ids: list[int] | None = None


class MatchOut(BaseModel):
    scored: int
    unscored: int


class JobMatchingAgent(Agent):
    name = "job_matching"
    title = "Job Matching Agent"
    responsibility = "Scores vacancies 0-100 against your verified profile and search profiles with a transparent breakdown."
    phase = 4
    exclusive_group = "jobs"
    input_model = MatchIn
    output_model = MatchOut

    def run(self, ctx: AgentContext, inp: MatchIn) -> MatchOut:  # type: ignore[override]
        scored = unscored = 0
        last = int(ctx.checkpoint.get("last_id", 0))
        with session_scope() as s:
            vp = verified_profile(s)
            profiles = list(s.scalars(select(SearchProfile).where(SearchProfile.enabled.is_(True))))
            for p in profiles:
                s.expunge(p)
        while True:
            ctx.raise_if_stopping()
            with session_scope() as s:
                q = select(Job).where(Job.id > last, Job.status.in_(OPEN + ("expired",))).order_by(Job.id).limit(100)
                if inp.job_ids:
                    q = q.where(Job.id.in_(inp.job_ids))
                batch = list(s.scalars(q))
                if not batch:
                    break
                for j in batch:
                    _best_score(j, vp, profiles)
                    scored += j.match_score is not None
                    unscored += j.match_score is None
                last = batch[-1].id
            ctx.save_checkpoint(last_id=last)
        return MatchOut(scored=scored, unscored=unscored)


# ================================================================ duplicates
class DedupeIn(BaseModel):
    pass


class DedupeOut(BaseModel):
    checked: int
    merged: list[dict[str, Any]]


class DuplicateDetectionAgent(Agent):
    name = "duplicate_detection"
    title = "Duplicate Detection Agent"
    responsibility = ("Merges the same vacancy found on several marketplaces (URL, IDs, normalised company/title/"
                      "location, description similarity). Every merge records its reason.")
    phase = 4
    exclusive_group = "jobs"
    input_model = DedupeIn
    output_model = DedupeOut

    def run(self, ctx: AgentContext, inp: DedupeIn) -> DedupeOut:  # type: ignore[override]
        merged: list[dict] = []
        with session_scope() as s:
            ix = DedupeIndex()
            jobs = list(s.scalars(select(Job).where(Job.status != "merged").order_by(Job.id)))
            for j in jobs:
                li = Listing(external_id="", title=j.title, company=j.company, url=j.url, location=j.location,
                             description=j.description or "")
                hit = ix.find(li, exclude=j.id)
                keep = s.get(Job, hit[0]) if hit else None
                if hit and keep and keep.status != "merged":
                    merge_into(s, j, keep, hit[1])
                    merged.append({"merged": j.id, "into": keep.id, "reason": hit[1], "title": j.title})
                else:
                    ix.add(j)
        if merged:
            ctx.log(f"merged {len(merged)} duplicate vacancy(ies)", agent=self.name, data={"merged": merged[:50]})
        return DedupeOut(checked=len(jobs), merged=merged)


# ================================================================ freshness
class FreshIn(BaseModel):
    max_checks: int = 150


class FreshOut(BaseModel):
    recomputed: int
    verified: int
    gone: int
    unverifiable: int


class JobFreshnessAgent(Agent):
    name = "job_freshness"
    title = "Job Freshness Agent"
    responsibility = ("Tracks publication and last-seen dates, re-verifies listings with sources that allow it, "
                      "and marks vacancies expired when no source lists them any more.")
    phase = 4
    exclusive_group = "jobs"
    input_model = FreshIn
    output_model = FreshOut

    def run(self, ctx: AgentContext, inp: FreshIn) -> FreshOut:  # type: ignore[override]
        verified = gone = unverifiable = 0
        stale_before = utcnow() - timedelta(hours=20)
        with session_scope() as s:
            todo = [(li.id, src.kind, dict(src.config or {}), src.rate_limit_s, li.external_id)
                    for li, src in s.execute(
                        select(JobListing, JobSource).join(JobSource, JobSource.id == JobListing.source_id)
                        .join(Job, Job.id == JobListing.job_id)
                        .where(JobListing.still_listed.is_(True), Job.status.in_(OPEN), JobSource.enabled.is_(True),
                               (Job.last_verified_at.is_(None)) | (Job.last_verified_at < stale_before))
                        .order_by(Job.last_verified_at.is_not(None), Job.last_verified_at).limit(inp.max_checks))]
        https: dict[str, Http] = {}
        try:
            for lid, kind, cfg, rate, ext in todo:
                ctx.raise_if_stopping()
                plugin = get_plugin(kind)
                if not plugin.can_verify:
                    unverifiable += 1
                    continue
                http = https.setdefault(kind, Http(rate, should_stop=ctx.should_stop))
                try:
                    ok = plugin.verify(http, cfg, ext)
                except SourceBlocked as e:
                    ctx.log(f"{kind}: verification blocked ({e}); skipping this source", agent=self.name,
                            level="warning")
                    todo = [t for t in todo if t[1] != kind]
                    continue
                except SourceError:
                    ok = None
                with session_scope() as s:
                    li = s.get(JobListing, lid)
                    if li:
                        set_listing_verified(s, li, ok)
                verified += ok is True
                gone += ok is False
                unverifiable += ok is None
        finally:
            for h in https.values():
                h.close()
        n = 0
        with session_scope() as s:
            for j in s.scalars(select(Job).where(Job.status != "merged")):
                j.freshness = freshness(j)
                n += 1
        return FreshOut(recomputed=n, verified=verified, gone=gone, unverifiable=unverifiable)


class RecruiterPostIn(BaseModel):
    text: str
    post_url: str | None = None
    poster: str | None = None
    title: str
    company: str
    location: str | None = None
    recipient: str | None = None  # must appear in the post text
    confirm_not_hiring: bool = False


class RecruiterPostOut(BaseModel):
    job_id: int
    outcome: str
    recipient: str | None
    match_score: int | None
    warnings: list[str]


class RecruiterPostAgent(Agent):
    name = "linkedin_recruiter"
    title = "LinkedIn Recruiter Opportunity Agent"
    responsibility = ("Turns a recruiter's hiring post you pasted into a vacancy: requirements, company, the application "
                      "address from the post itself (never invented), match score, then company research. "
                      "Never reads LinkedIn itself; applying still needs your approval.")
    phase = 4
    input_model = RecruiterPostIn
    output_model = RecruiterPostOut

    def run(self, ctx: AgentContext, inp: RecruiterPostIn) -> RecruiterPostOut:  # type: ignore[override]
        from app.services import recruiter_posts as RP
        from app.services.companies import refresh_job_risk

        a = RP.analyse(inp.text, inp.post_url)
        if not a["is_hiring"] and not inp.confirm_not_hiring:
            raise PermanentError("This text does not look like a hiring post. Confirm it is one to add it anyway.")
        rcpt = (inp.recipient or "").strip().lower() or None
        if rcpt and rcpt not in a["emails"]:
            raise PermanentError(f"{rcpt} is not written in the post. JobHunter only uses addresses from the post itself.")
        if not rcpt and len(a["emails"]) == 1:
            rcpt = a["emails"][0]
        desc = RP.vacancy_text(inp.text, inp.post_url, inp.poster)
        if rcpt:
            desc += f"\n\nApplication e-mail (from the post): {rcpt}"
        with session_scope() as s:
            src = s.scalar(select(JobSource).where(JobSource.key == "recruiter_post"))
            if src is None:
                raise PermanentError("recruiter_post source missing - restart JobHunter once")
            import hashlib
            ext = "post:" + hashlib.sha256(" ".join(inp.text.lower().split()).encode()).hexdigest()[:24]
            li = Listing(external_id=ext, title=inp.title.strip(), company=inp.company.strip(), url=inp.post_url,
                         location=inp.location or ", ".join(a["locations"]) or None, description=desc,
                         description_complete=True, apply_url=None if rcpt else (a["links"][0] if a["links"] else None),
                         raw={"imported": "recruiter_post", "poster": inp.poster, "analysis": a})
            outcome, job = upsert_listing(s, src, li, DedupeIndex.build(s))
            s.flush()
            refresh_job_risk(s, job)
            vp = verified_profile(s)
            profiles = list(s.scalars(select(SearchProfile).where(SearchProfile.enabled.is_(True))))
            best: tuple[int | None, dict] = (None, {})
            for sp in profiles or [None]:  # type: ignore[list-item]
                sc, rep = score_job(job, vp, sp)
                if best[0] is None or (sc is not None and sc > best[0]):
                    best = (sc, rep)
            job.match_score, job.match_report = best
            jid, score = job.id, job.match_score
        from app.core.engine import engine
        engine.enqueue("company_investigation", {"pending": True}, idempotency_key=f"companies:after:{ctx.task_id}",
                       priority=150, max_attempts=2)
        notify("Recruiter post added", f"{inp.title} at {inp.company}" + (f" - apply to {rcpt}" if rcpt else ""),
               kind="jobs", link="/discovery")
        return RecruiterPostOut(job_id=jid, outcome=outcome, recipient=rcpt, match_score=score, warnings=a["warnings"])
