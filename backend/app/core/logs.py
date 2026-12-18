"""Structured logging: JSON-lines file + activity table + audit trail."""
from __future__ import annotations

import json
import logging
import logging.handlers
from typing import Any

from app.config import get_settings
from app.db import session_scope
from app.models import ActivityLog, AuditLog, Notification

_REDACT_KEYS = ("key", "token", "secret", "password", "authorization", "cookie")


def redact(data: Any) -> Any:
    """Recursively blank out anything that looks like a credential."""
    if isinstance(data, dict):
        return {k: ("***" if any(r in k.lower() for r in _REDACT_KEYS) else redact(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [redact(v) for v in data]
    return data


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def configure_logging() -> None:
    root = logging.getLogger()
    if any(getattr(h, "_jobhunter", False) for h in root.handlers):
        return
    fh = logging.handlers.RotatingFileHandler(
        get_settings().logs_dir / "jobhunter.jsonl", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(JsonFormatter())
    fh._jobhunter = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    root.setLevel(logging.INFO)


class _WindowsDisconnectNoise(logging.Filter):
    """Windows asyncio logs a full error each time a browser tab drops its connection (harmless, Python issue
    39010); keep the log readable so real errors stand out."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not ("_ProactorBasePipeTransport._call_connection_lost" in msg or
                    (record.exc_info and isinstance(record.exc_info[1], ConnectionResetError) and record.name == "asyncio"))


logging.getLogger("asyncio").addFilter(_WindowsDisconnectNoise())
log = logging.getLogger("jobhunter")


def activity(message: str, *, source: str = "system", level: str = "info",
             data: dict[str, Any] | None = None, task_id: int | None = None, db=None) -> None:
    """Record a user-visible activity event (shown in Agent Activity & Logs)."""
    data = redact(data) if data else None
    getattr(log, level if level in ("info", "warning", "error") else "info")(f"[{source}] {message}")
    row = ActivityLog(level=level, source=source, message=message, data=data, task_id=task_id)
    if db is not None:  # join the caller's transaction (SQLite allows one writer)
        db.add(row)
        return
    try:
        with session_scope() as s:
            s.add(row)
    except Exception:  # logging must never crash the caller
        log.exception("failed to persist activity log")


def audit(actor: str, action: str, target: str | None = None, details: dict[str, Any] | None = None,
          db=None) -> None:
    row = AuditLog(actor=actor, action=action, target=target, details=redact(details) if details else None)
    if db is not None:
        db.add(row)
        return
    with session_scope() as s:
        s.add(row)


def notify(title: str, body: str | None = None, *, kind: str = "info", link: str | None = None) -> None:
    with session_scope() as s:
        s.add(Notification(title=title, body=body, kind=kind, link=link))
