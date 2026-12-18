"""Storing discovered listings: normalisation, duplicate detection, freshness.

One vacancy posted on several marketplaces becomes ONE Job with several JobListing rows.
Every merge records its reason, so it can be inspected (and is never silent).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Job, JobListing, JobSource
from app.services.jd_analysis import detect_language
from app.services.sources.base import Listing

_GENDER = re.compile(r"\((?:[mwfdxi]\s*[/|,]\s*){1,3}[mwfdxi]\)|\b(all genders|alle geschlechter)\b|\*in\b|:in\b", re.I)
_LEGAL = re.compile(r"\b(private\s+limited|gmbh|ag|se|ug|kg|kgaa|ohg|gbr|e\.?\s?v|co|inc|ltd|pvt|smc|pte|llc|plc|bv|sarl|sa|s\.?a|limited|"
                    r"holding|group|gruppe|deutschland|germany|pakistan)\b\.?", re.I)
_KEEP_QUERY = {"jk", "gh_jid", "id", "jobid", "job_id", "refnr"}


def norm_title(s: str) -> str:
    s = _GENDER.sub(" ", s or "").lower()
    s = re.sub(r"[^a-z0-9äöüß+#]+", " ", s)
    return " ".join(s.split())


def norm_company(s: str) -> str:
    s = (s or "").lower().replace("&", " ")
    s = re.sub(r"^(via|über)\s+", "", s)
    s = _LEGAL.sub(" ", s)
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s)
    return " ".join(s.split())


def norm_location(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"\b(deutschland|germany|de|remote|hybrid|homeoffice)\b", " ", s)
    return " ".join(re.sub(r"[^a-zäöüß ]+", " ", s).split())


def fingerprint(company: str, title: str) -> str:
    return hashlib.sha256(f"{norm_company(company)}|{norm_title(title)}".encode()).hexdigest()[:32]


def url_norm(url: str | None) -> str | None:
    if not url:
        return None
    p = urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    q = [(k, v) for k, v in parse_qsl(p.query) if k.lower() in _KEEP_QUERY]
    path = re.sub(r"/+$", "", p.path)
    return f"{host}{path}" + (f"?{urlencode(sorted(q))}" if q else "")


def _desc_hash(d: str) -> str | None:
    t = " ".join((d or "").lower().split())
    return hashlib.sha256(t.encode()).hexdigest()[:32] if len(t) > 80 else None


def locations_compatible(a: str | None, b: str | None) -> bool:
    na, nb = norm_location(a), norm_location(b)
    if not na or not nb:
        return True
    return na in nb or nb in na or fuzz.token_set_ratio(na, nb) >= 80


@dataclass
class _Entry:
    job_id: int
    company: str
    title: str
    location: str | None
    desc: str


@dataclass
class DedupeIndex:
    """In-memory index of open jobs, built once per run (local data -> small)."""

    by_fp: dict[str, list[int]] = field(default_factory=dict)
    by_url: dict[str, int] = field(default_factory=dict)
    by_desc: dict[str, int] = field(default_factory=dict)
    entries: dict[int, _Entry] = field(default_factory=dict)
    by_company: dict[str, list[int]] = field(default_factory=dict)

    @classmethod
    def build(cls, s: Session, days: int = 180) -> DedupeIndex:
        ix = cls()
        since = utcnow() - timedelta(days=days)
        for j in s.scalars(select(Job).where(Job.status != "merged", Job.created_at >= since)):
            ix.add(j)
        for li in s.scalars(select(JobListing).where(JobListing.url_norm.is_not(None))):
            ix.by_url.setdefault(li.url_norm, li.job_id)  # type: ignore[arg-type]
        return ix

    def add(self, j: Job) -> None:
        self.by_fp.setdefault(j.fingerprint or fingerprint(j.company, j.title), []).append(j.id)
        if j.url and (u := url_norm(j.url)):
            self.by_url.setdefault(u, j.id)
        if j.description_hash:
            self.by_desc.setdefault(j.description_hash, j.id)
        self.entries[j.id] = _Entry(j.id, norm_company(j.company), norm_title(j.title), j.location,
                                    " ".join((j.description or "").lower().split())[:1500])
        self.by_company.setdefault(norm_company(j.company)[:4], []).append(j.id)

    def find(self, li: Listing, exclude: int | None = None) -> tuple[int, str] | None:
        """-> (job_id, reason) if this listing is a vacancy we already have."""
        u = url_norm(li.url)
        if u and (jid := self.by_url.get(u)) and jid != exclude:
            return jid, "same URL"
        dh = _desc_hash(li.description)
        nc, nt = norm_company(li.company), norm_title(li.title)
        if dh and (jid := self.by_desc.get(dh)) and jid != exclude:
            e = self.entries.get(jid)
            if e and (fuzz.token_set_ratio(nc, e.company) >= 85 or not nc) \
                    and locations_compatible(li.location, e.location):
                return jid, "identical description text"
        for jid in self.by_fp.get(fingerprint(li.company, li.title), []):
            e = self.entries.get(jid)
            if jid != exclude and e and locations_compatible(li.location, e.location):
                return jid, "same company + title + location"
        desc = " ".join((li.description or "").lower().split())[:1500]
        for jid in self.by_company.get(nc[:4], []):
            e = self.entries.get(jid)
            if not e or jid == exclude:
                continue
            cs, ts = fuzz.token_set_ratio(nc, e.company), fuzz.token_set_ratio(nt, e.title)
            if cs >= 90 and ts >= 92 and locations_compatible(li.location, e.location):
                if desc and e.desc and len(desc) > 200 and len(e.desc) > 200:
                    ds = fuzz.ratio(desc, e.desc)
                    if ds < 70:
                        continue
                    return jid, f"similar company/title ({int(cs)}/{int(ts)}%) and description ({int(ds)}%)"
                return jid, f"similar company/title ({int(cs)}/{int(ts)}%)"
        return None


def _fill(job: Job, li: Listing, source_key: str) -> list[str]:
    """Enrich a canonical job from another sighting. Never overwrites a stored description."""
    changed = []
    if li.description and li.description_complete and (job.needs_description or not job.description):
        job.description, job.needs_description = li.description, False
        job.description_hash, job.language, job.analysis = _desc_hash(li.description), detect_language(li.description), None
        changed.append("description")
    for attr in ("apply_url", "salary", "employment_type", "remote", "location"):
        if not getattr(job, attr) and getattr(li, attr):
            setattr(job, attr, getattr(li, attr))
            changed.append(attr)
    if li.posted_at and (not job.posted_at or li.posted_at < job.posted_at):
        job.posted_at = li.posted_at
    if job.company.startswith("(") and li.company and not li.company.startswith("("):
        job.company, job.fingerprint = li.company, fingerprint(li.company, job.title)
        changed.append("company")
    return changed


def _link(s: Session, job: Job) -> None:
    from app.services.companies import link_job  # local import: companies imports this module

    link_job(s, job)


def upsert_listing(s: Session, src: JobSource, li: Listing, ix: DedupeIndex) -> tuple[str, Job]:
    """-> ("new"|"updated"|"duplicate", job)."""
    now = utcnow()
    li.title, li.company = " ".join(li.title.split()), " ".join((li.company or "").split()) or "(unknown company)"
    existing = s.scalar(select(JobListing).where(JobListing.source_id == src.id,
                                                 JobListing.external_id == li.external_id))
    if existing:
        existing.last_seen_at, existing.still_listed = now, True
        job = s.get(Job, existing.job_id)
        assert job
        if job.status == "merged" and job.merged_into_id:
            job = s.get(Job, job.merged_into_id) or job
        job.last_seen_at = now
        if job.status == "expired":
            job.status = "active"
        _fill(job, li, src.key)
        _link(s, job)
        return "updated", job

    raw = {**li.raw, "_listing": {"title": li.title, "company": li.company, "location": li.location,
                                  "description_complete": li.description_complete}}
    dup = ix.find(li)
    if dup:
        job = s.get(Job, dup[0])
        assert job
        _fill(job, li, src.key)
        job.last_seen_at = now
        s.add(JobListing(job_id=job.id, source_id=src.id, external_id=li.external_id, url=li.url,
                         url_norm=url_norm(li.url), title=li.title, company=li.company, posted_at=li.posted_at,
                         duplicate_reason=dup[1], raw=raw))
        if (u := url_norm(li.url)):
            ix.by_url.setdefault(u, job.id)
        _link(s, job)
        return "duplicate", job

    desc = li.description if li.description else ""
    job = Job(title=li.title, company=li.company, location=li.location, url=li.url, apply_url=li.apply_url,
              source=src.key, description=desc, language=detect_language(desc) if desc else None,
              employment_type=li.employment_type, remote=li.remote, salary=li.salary, posted_at=li.posted_at,
              last_seen_at=now, fingerprint=fingerprint(li.company, li.title), description_hash=_desc_hash(desc),
              needs_description=not (desc and li.description_complete), status="active")
    job.freshness = freshness(job, now)
    s.add(job)
    s.flush()
    s.add(JobListing(job_id=job.id, source_id=src.id, external_id=li.external_id, url=li.url,
                     url_norm=url_norm(li.url), title=li.title, company=li.company, posted_at=li.posted_at, raw=raw))
    ix.add(job)
    _link(s, job)
    return "new", job


def freshness(job: Job, now: datetime | None = None) -> str:
    if job.status == "expired":
        return "expired"
    ref = job.posted_at or job.created_at
    if not ref:
        return "unknown"
    days = ((now or utcnow()) - ref).total_seconds() / 86400
    return "new" if days <= 3 else "fresh" if days <= 14 else "aging" if days <= 30 else "stale"


def mark_absent(s: Session, src: JobSource, present_ids: set[str]) -> int:
    """A complete board listing no longer contains these ids -> no longer listed there."""
    n = 0
    for li in s.scalars(select(JobListing).where(JobListing.source_id == src.id, JobListing.still_listed.is_(True))):
        if li.external_id not in present_ids:
            li.still_listed = False
            n += 1
            _maybe_expire(s, li.job_id)
    return n


def _maybe_expire(s: Session, job_id: int) -> None:
    job = s.get(Job, job_id)
    if not job or job.status not in ("active",):
        return
    states = [li.still_listed for li in s.scalars(select(JobListing).where(JobListing.job_id == job_id))]
    if states and all(st is False for st in states):
        job.status, job.freshness = "expired", "expired"


def set_listing_verified(s: Session, li: JobListing, ok: bool | None) -> None:
    now = utcnow()
    job = s.get(Job, li.job_id)
    if ok is None or not job:
        return
    li.still_listed = ok
    job.last_verified_at = now
    if ok:
        li.last_seen_at = now
        if job.status == "expired":
            job.status = "active"
            job.freshness = freshness(job, now)
    else:
        _maybe_expire(s, job.id)


def merge_into(s: Session, dup: Job, keep: Job, reason: str) -> None:
    """Move dup's listings onto keep; dup stays (resumes may reference it) but is hidden as merged."""
    for li in s.scalars(select(JobListing).where(JobListing.job_id == dup.id)):
        li.job_id = keep.id
        li.duplicate_reason = li.duplicate_reason or f"merged: {reason}"
    if dup.description and (keep.needs_description or not keep.description):
        keep.description, keep.needs_description = dup.description, dup.needs_description
        keep.description_hash, keep.language, keep.analysis = dup.description_hash, dup.language, None
    for attr in ("apply_url", "salary", "employment_type", "remote", "location"):
        if not getattr(keep, attr) and getattr(dup, attr):
            setattr(keep, attr, getattr(dup, attr))
    if dup.status == "saved" and keep.status == "active":
        keep.status = "saved"
    dup.status, dup.merged_into_id = "merged", keep.id
