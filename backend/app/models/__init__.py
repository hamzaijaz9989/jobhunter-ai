"""ORM models. Every schema change ships with an Alembic migration."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utcnow

# ---------------------------------------------------------------- Phase 1: system


class SystemRun(Base):
    """One START->STOP session of the engine."""

    __tablename__ = "system_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|stopped|crashed
    stop_reason: Mapped[str | None] = mapped_column(String(200))


class Task(Base):
    """Durable unit of agent work. idempotency_key prevents duplicate processing."""

    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent: Mapped[str] = mapped_column(String(60), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    # queued|running|completed|failed|interrupted|cancelled
    priority: Mapped[int] = mapped_column(Integer, default=100)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    checkpoint: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("system_runs.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class ActivityLog(Base):
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(10), default="info")
    source: Mapped[str] = mapped_column(String(60), default="system")
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    task_id: Mapped[int | None] = mapped_column(Integer, index=True)


class AuditLog(Base):
    """Append-only record of security-relevant and user-approved actions."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(40), default="info")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(200))
    read: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------------------------------------------------------- Phase 2: profile


class Document(Base):
    """An uploaded source document (resume, certificate, project write-up...)."""

    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    mime: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30), default="resume")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    extraction_status: Mapped[str] = mapped_column(String(20), default="pending")
    # pending|text_extracted|analyzed|failed
    extraction_method: Mapped[str | None] = mapped_column(String(40))
    extracted_text: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class ProfileItem(Base):
    """One fact in the Master Professional Profile.

    Only ``status == 'verified'`` items may be used in generated documents.
    """

    __tablename__ = "profile_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(30), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)
    # proposed|verified|rejected|superseded
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    origin: Mapped[str] = mapped_column(String(20), default="extracted")  # extracted|user
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str | None] = mapped_column(String(200), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)


class ProfileIssue(Base):
    """Conflicts and missing information that need the user's decision."""

    __tablename__ = "profile_issues"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # conflict|missing|duplicate
    message: Mapped[str] = mapped_column(Text)
    item_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|resolved|dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------- Phase 3: vacancies + resumes


class Job(Base):
    """A canonical vacancy. Each marketplace sighting is a JobListing pointing here."""

    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(300))
    url: Mapped[str | None] = mapped_column(String(1000))
    source: Mapped[str] = mapped_column(String(60), default="manual")  # source key of first sighting
    description: Mapped[str] = mapped_column(Text)  # original JD, stored permanently ("" if not available)
    language: Mapped[str | None] = mapped_column(String(5))
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # cached requirement analysis
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # ---- Phase 4: discovery
    apply_url: Mapped[str | None] = mapped_column(String(1000))
    employment_type: Mapped[str | None] = mapped_column(String(80))
    remote: Mapped[str | None] = mapped_column(String(20))  # remote|hybrid|onsite|None (unknown)
    salary: Mapped[str | None] = mapped_column(String(200))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)  # norm(company|title)
    description_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|saved|dismissed|expired
    freshness: Mapped[str | None] = mapped_column(String(20))  # new|fresh|aging|stale|expired|unknown
    match_score: Mapped[int | None] = mapped_column(Integer, index=True)
    match_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    needs_description: Mapped[bool] = mapped_column(Boolean, default=False)
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))  # set when status == merged
    # ---- Phase 5: company intelligence / vacancy risk
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    risk_flags: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)  # vacancy-text findings
    trust_level: Mapped[str | None] = mapped_column(String(30), index=True)  # vacancy-level assessment
    risk_ack_at: Mapped[datetime | None] = mapped_column(DateTime)  # user reviewed a high-risk warning
    risk_ack_note: Mapped[str | None] = mapped_column(Text)


class Company(Base):
    """An employer, researched from public sources. Every finding keeps its source URL."""

    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))  # display name (as first seen)
    norm_name: Mapped[str] = mapped_column(String(300), unique=True)
    website: Mapped[str | None] = mapped_column(String(500))  # confirmed or user-set homepage
    website_source: Mapped[str | None] = mapped_column(String(40))  # user|apply_url|wikidata|email|listing
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    legal_name: Mapped[str | None] = mapped_column(String(300))
    register_number: Mapped[str | None] = mapped_column(String(80))  # e.g. HRB 12345 B
    register_court: Mapped[str | None] = mapped_column(String(120))
    vat_id: Mapped[str | None] = mapped_column(String(30))
    lei: Mapped[str | None] = mapped_column(String(20))
    wikidata_id: Mapped[str | None] = mapped_column(String(20))
    city: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str | None] = mapped_column(String(2))
    employees: Mapped[int | None] = mapped_column(Integer)
    founded: Mapped[str | None] = mapped_column(String(10))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))  # linked from the official website (not fetched)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{check, result, detail, url, at}]
    flags: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{code, severity, title, detail}]
    summary: Mapped[str | None] = mapped_column(Text)
    trust_level: Mapped[str | None] = mapped_column(String(30), index=True)  # computed
    trust_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    manual_checks: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # user-recorded checks
    trust_override: Mapped[str | None] = mapped_column(String(30))
    override_note: Mapped[str | None] = mapped_column(Text)
    research_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|done|partial|error
    research_error: Mapped[str | None] = mapped_column(Text)
    researched_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JobSource(Base):
    """A configured job source (marketplace API, company career board, feed, or import-only)."""

    __tablename__ = "job_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)
    kind: Mapped[str] = mapped_column(String(40))  # plugin id
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    rate_limit_s: Mapped[float] = mapped_column(Float, default=2.0)  # min seconds between requests
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_status: Mapped[str | None] = mapped_column(String(20))  # ok|error|blocked|skipped
    last_error: Mapped[str | None] = mapped_column(Text)
    last_stats: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SearchProfile(Base):
    """What to look for. Discovery runs every enabled profile against eligible sources."""

    __tablename__ = "search_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)  # job titles / search terms
    locations: Mapped[list[str]] = mapped_column(JSON, default=list)
    radius_km: Mapped[int] = mapped_column(Integer, default=30)
    remote: Mapped[str] = mapped_column(String(20), default="any")  # any|remote|hybrid|onsite
    exclude_keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    max_age_days: Mapped[int] = mapped_column(Integer, default=30)
    min_score: Mapped[int] = mapped_column(Integer, default=60)  # threshold for "Recommended"
    source_keys: Mapped[list[str]] = mapped_column(JSON, default=list)  # empty = all enabled
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JobListing(Base):
    """One sighting of a vacancy on one source. Duplicates across sources share job_id."""

    __tablename__ = "job_listings"
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_listing_source_ext"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("job_sources.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(300))
    url: Mapped[str | None] = mapped_column(String(1000))
    url_norm: Mapped[str | None] = mapped_column(String(1000), index=True)
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str] = mapped_column(String(300))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    still_listed: Mapped[bool | None] = mapped_column(Boolean, default=True)  # None = cannot verify
    duplicate_reason: Mapped[str | None] = mapped_column(String(200))  # why it was merged into job_id
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # source payload snapshot


class Resume(Base):
    """A generated resume version. Files are immutable; a change = a new version row."""

    __tablename__ = "resumes"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    template: Mapped[str] = mapped_column(String(40))
    language: Mapped[str] = mapped_column(String(5), default="en")
    filename_base: Mapped[str] = mapped_column(String(255), unique=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSON)  # structured snapshot incl. source item ids
    profile_hash: Mapped[str] = mapped_column(String(64))
    docx_path: Mapped[str | None] = mapped_column(String(500))
    pdf_path: Mapped[str | None] = mapped_column(String(500))
    docx_sha256: Mapped[str | None] = mapped_column(String(64))
    pdf_sha256: Mapped[str | None] = mapped_column(String(64))
    generation_method: Mapped[str] = mapped_column(String(60))
    ats_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    ats_score: Mapped[int | None] = mapped_column(Integer)
    qa_passed: Mapped[bool | None] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|approved|archived
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
