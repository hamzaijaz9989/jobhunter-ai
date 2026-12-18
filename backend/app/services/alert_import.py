"""Turn a job-alert e-mail (uploaded .eml or read from Gmail) into stored vacancies."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobSource
from app.services.discovery import DedupeIndex, upsert_listing
from app.services.sources.alerts import parse_alert


class NoListings(ValueError):
    pass


def import_alert_bytes(db: Session, raw: bytes, score) -> dict[str, Any]:
    """score(db, job) scores new vacancies. Raises NoListings when the mail has no recognisable job links."""
    res = parse_alert(raw)
    if not res["listings"]:
        raise NoListings("no job links from a known marketplace found in this e-mail")
    ix = DedupeIndex.build(db)
    counts = {"new": 0, "updated": 0, "duplicate": 0}
    jobs = []
    for li in res["listings"]:
        key = li.raw.get("marketplace") or res["marketplace"]
        src = db.scalar(select(JobSource).where(JobSource.key == key))
        if not src:
            continue
        li.raw["alert_subject"] = res["subject"][:200]
        outcome, job = upsert_listing(db, src, li, ix)
        counts[outcome] += 1
        db.flush()
        if outcome == "new":
            score(db, job)
        jobs.append({"id": job.id, "title": job.title, "company": job.company, "outcome": outcome})
    return {"marketplace": res["marketplace"], "subject": res["subject"], **counts, "jobs": jobs,
            "skipped_without_title": res["skipped_without_title"]}
