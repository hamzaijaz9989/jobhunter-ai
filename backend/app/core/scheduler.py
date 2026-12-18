"""Recurring work while the engine is RUNNING (never when stopped, never at Windows startup).

An agent is due when nothing of it is pending and its last completed run is older than the
interval (so it also survives restarts). Intervals: JOBHUNTER_DISCOVERY_INTERVAL_HOURS / _FRESHNESS_INTERVAL_HOURS
(0 disables), overridable in the UI via the "schedule" preference.
"""
from __future__ import annotations

import time

from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope, utcnow
from app.models import SearchProfile, Setting, Task


def intervals() -> dict[str, float]:
    s = get_settings()
    out = {"discovery_hours": s.discovery_interval_hours, "freshness_hours": s.freshness_interval_hours}
    with session_scope() as db:
        row = db.get(Setting, "pref:schedule")
        if row and isinstance(row.value, dict):
            for k in out:
                v = row.value.get(k)
                if isinstance(v, (int, float)) and 0 <= v <= 24 * 7:
                    out[k] = float(v)
    return out


def _due(db, agent: str, hours: float) -> bool:
    """Due when nothing is pending and the last finished run is older than the interval."""
    if hours <= 0:
        return False
    pending = db.scalar(select(func.count()).select_from(Task)
                        .where(Task.agent == agent, Task.status.in_(["queued", "running", "interrupted"])))
    if pending:
        return False
    last = db.scalar(select(func.max(Task.finished_at)).where(Task.agent == agent, Task.status == "completed"))
    return last is None or (utcnow() - last).total_seconds() >= hours * 3600


def tick() -> list[str]:
    """Enqueue scheduled agents that are due. Interval counts from the last finished run, so a
    manual run postpones the next scheduled one instead of being repeated right after it."""
    from app.core.engine import engine

    queued = []
    iv = intervals()
    with session_scope() as db:
        has_profile = (db.scalar(select(func.count()).select_from(SearchProfile)
                                 .where(SearchProfile.enabled.is_(True))) or 0) > 0
        due = {"job_discovery": has_profile and _due(db, "job_discovery", iv["discovery_hours"]),
               "job_freshness": _due(db, "job_freshness", iv["freshness_hours"])}
    slot = int(time.time() // 60)  # idempotency: at most one enqueue per agent per minute
    for agent, prio in (("job_discovery", 200), ("job_freshness", 250)):
        if due[agent]:
            _, created = engine.enqueue(agent, {}, idempotency_key=f"sched:{agent}:{slot}", priority=prio,
                                        max_attempts=2)
            if created:
                queued.append(agent)
    return queued
