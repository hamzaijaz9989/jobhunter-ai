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


# ---------------------------------------------------------------- Phase 6: applications


class CoverLetter(Base):
    """A generated cover letter version. Every sentence cites verified profile items (QA-checked)."""

    __tablename__ = "cover_letters"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    language: Mapped[str] = mapped_column(String(5), default="en")
    filename_base: Mapped[str] = mapped_column(String(255), unique=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSON)  # {salutation, paragraphs:[{text, source_ids}], closing, name}
    text: Mapped[str] = mapped_column(Text)  # plain text (form fields / email body)
    docx_path: Mapped[str | None] = mapped_column(String(500))
    pdf_path: Mapped[str | None] = mapped_column(String(500))
    pdf_sha256: Mapped[str | None] = mapped_column(String(64))
    generation_method: Mapped[str] = mapped_column(String(60))
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Application(Base):
    """One application to one vacancy. Never marked submitted without recorded evidence."""

    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    # draft|preparing|awaiting_approval|approved|submitting|needs_you|submitted|submission_unclear|failed|withdrawn
    # later (CRM): response_received|interview_scheduled|interview_completed|offer|rejected|listing_expired
    method: Mapped[str] = mapped_column(String(30))  # employer_form|email|marketplace_manual|manual
    target_url: Mapped[str | None] = mapped_column(String(1000))  # form page / listing to apply on
    recipient: Mapped[str | None] = mapped_column(String(320))  # email method
    recipient_source: Mapped[str | None] = mapped_column(String(200))  # where the address was found
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id"))
    cover_letter_id: Mapped[int | None] = mapped_column(ForeignKey("cover_letters.id"))
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # detected form fields + planned values
    form_fingerprint: Mapped[str | None] = mapped_column(String(64))  # what was approved
    email_subject: Mapped[str | None] = mapped_column(String(300))
    email_body: Mapped[str | None] = mapped_column(Text)
    gmail_draft_id: Mapped[str | None] = mapped_column(String(100))
    gmail_message_id: Mapped[str | None] = mapped_column(String(100))
    screenshot_path: Mapped[str | None] = mapped_column(String(500))  # filled form before submit
    result_screenshot_path: Mapped[str | None] = mapped_column(String(500))  # page after submit
    documents: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # exact files submitted [{kind,path,sha256}]
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # exactly what was approved
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    submission_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # confirmation text/url/email id
    needs_you_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    # ---- Phase 7: CRM. `record` is frozen when the application is submitted: vacancy, company, answers and
    # the archived copies of the exact documents sent. Later profile/resume changes never alter it.
    record: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime)
    interview_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)  # your own notes (editable, not part of the frozen record)
    # ---- Phase 9: your own label for an application approach you want to compare (e.g. "short letter")
    experiment_tag: Mapped[str | None] = mapped_column(String(60))


class ApplicationEvent(Base):
    """Append-only history of an application (preparation, approvals, submission attempts, replies)."""

    __tablename__ = "application_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    kind: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(40), default="system")  # user|agent|system
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class SavedAnswer(Base):
    """Your own answers to recurring application questions (notice period, work permit...). Never generated."""

    __tablename__ = "saved_answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(String(300))
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)  # matched against field labels
    answer: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Marketplace(Base):
    """A job marketplace: link recognition, alert senders, and your browser sign-in status."""

    __tablename__ = "marketplaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(60), unique=True)
    label: Mapped[str] = mapped_column(String(120))
    domains: Mapped[list[str]] = mapped_column(JSON, default=list)
    job_url_pattern: Mapped[str | None] = mapped_column(String(500))  # regex, group 1 = job id (custom only)
    alert_senders: Mapped[list[str]] = mapped_column(JSON, default=list)
    login_url: Mapped[str | None] = mapped_column(String(500))
    session_cookie: Mapped[str | None] = mapped_column(String(80))  # cookie that indicates a signed-in browser
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    batch: Mapped[int] = mapped_column(Integer, default=1)  # connection order
    account_status: Mapped[str] = mapped_column(String(20), default="not_connected")  # not_connected|connected
    account_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EmailMessage(Base):
    """A Gmail message JobHunter read (recruiter/alert mail) or an e-mail it drafted for you."""

    __tablename__ = "emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    gmail_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    thread_id: Mapped[str | None] = mapped_column(String(100), index=True)
    direction: Mapped[str] = mapped_column(String(4))  # in|out
    from_addr: Mapped[str | None] = mapped_column(String(320))
    to_addr: Mapped[str | None] = mapped_column(String(1000))
    subject: Mapped[str | None] = mapped_column(String(500))
    snippet: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    classification: Mapped[str | None] = mapped_column(String(30), index=True)
    # interview|rejection|documents_request|acknowledgement|job_alert|recruiter|other
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"))
    handled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class InterviewPrep(Base):
    """Interview preparation for one application (only after a relevant response). Answers cite verified facts."""

    __tablename__ = "interview_preps"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    trigger: Mapped[str | None] = mapped_column(String(120))
    generation_method: Mapped[str] = mapped_column(String(60))
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MockAttempt(Base):
    """One practice answer in the mock interview, with feedback."""

    __tablename__ = "mock_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    prep_id: Mapped[int] = mapped_column(ForeignKey("interview_preps.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    feedback: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # deterministic checks
    ai_feedback: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # optional model review
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReplyDraft(Base):
    """A reply to a received recruiter e-mail. Recipient = that e-mail's sender; sent only after your approval."""

    __tablename__ = "reply_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    to_addr: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    attach_resume: Mapped[bool] = mapped_column(Boolean, default=False)
    generation_method: Mapped[str] = mapped_column(String(60))
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|approved|sending|sent|failed|discarded
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_snapshot: Mapped[str | None] = mapped_column(String(64))
    gmail_draft_id: Mapped[str | None] = mapped_column(String(100))
    gmail_message_id: Mapped[str | None] = mapped_column(String(100))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PostCapture(Base):
    """A hiring post read from your screen when you pressed the capture key (or pasted a screenshot).

    Only the OCR text is kept; the screenshot itself is never stored. It becomes a vacancy only when you
    review it and click "Add as vacancy" (task_id then points to the recruiter-post task).
    """

    __tablename__ = "post_captures"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(20))  # hotkey|paste
    window_title: Mapped[str | None] = mapped_column(String(200))
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new|added|dismissed
    parts: Mapped[int] = mapped_column(Integer, default=1)
    task_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
