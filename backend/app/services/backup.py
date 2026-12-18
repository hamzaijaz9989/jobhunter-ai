"""Local data backup (Phase 10).

One ZIP with a consistent snapshot of the database (SQLite online-backup API, safe while JobHunter runs),
your uploads, generated documents and the frozen application records.

Deliberately NOT included: secrets.bin (API keys, Gmail token - encrypted to this Windows account and useless
elsewhere), api_token.txt, the browser profile (marketplace sign-in cookies) and logs. After a restore you
re-enter keys and reconnect Gmail.

Backups are written to data/backups/ and never deleted automatically. Restoring is a manual step
(see CONFIGURATION.md) because it replaces your current data.
"""
from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import get_settings

INCLUDE_DIRS = ("uploads", "documents", "applications")
NAME_FMT = "jobhunter-backup-%Y%m%d-%H%M%S.zip"


def backup_dir() -> Path:
    d = get_settings().data_dir / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _db_path() -> Path | None:
    url = get_settings().db_url
    return Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite:///") else None


def create() -> dict[str, Any]:
    data = get_settings().data_dir
    db = _db_path()
    if not db or not db.exists():
        raise RuntimeError("only the local SQLite database can be backed up")
    out = backup_dir() / datetime.now().strftime(NAME_FMT)
    files = 0
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "jobhunter.db"
        src = sqlite3.connect(str(db))
        dst = sqlite3.connect(str(snap))
        try:
            src.backup(dst)  # consistent even while the app writes
        finally:
            dst.close()
            src.close()
        tmp_out = out.with_suffix(".partial")
        with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "jobhunter.db")
            files += 1
            for name in INCLUDE_DIRS:
                root = data / name
                if not root.exists():
                    continue
                for f in sorted(root.rglob("*")):
                    if f.is_file():
                        z.write(f, f"{name}/{f.relative_to(root).as_posix()}")
                        files += 1
            z.writestr("README.txt", (
                "JobHunter AI backup\n\nContains: jobhunter.db (database snapshot), uploads/, documents/, applications/.\n"
                "Not contained: API keys, Gmail connection, marketplace sign-ins (re-enter / reconnect after restoring).\n"
                "Restore: STOP JobHunter, rename the data folder, create a new empty data folder, unzip this file into it,\n"
                "START JobHunter.\n"))
        tmp_out.replace(out)  # never leave a half-written backup under the final name
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
    if bad:
        raise RuntimeError(f"backup verification failed at {bad}")
    return {"name": out.name, "size": out.stat().st_size, "files": files, "path": str(out)}


def list_backups() -> list[dict[str, Any]]:
    return [{"name": p.name, "size": p.stat().st_size,
             "created_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
            for p in sorted(backup_dir().glob("jobhunter-backup-*.zip"), reverse=True)]


def path_of(name: str) -> Path | None:
    p = (backup_dir() / name).resolve()
    return p if p.parent == backup_dir().resolve() and p.is_file() and p.name.startswith("jobhunter-backup-") else None
