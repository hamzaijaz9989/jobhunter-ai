"""Service health probes shown in the dashboard and the launcher."""
from __future__ import annotations

import time
from typing import Any

import httpx
from sqlalchemy import text

from app.config import get_settings
from app.core.secrets import secrets
from app.db import session_scope


def _http(url: str) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        r = httpx.get(url, timeout=2.5)
        return {"ok": r.status_code < 500, "status_code": r.status_code,
                "latency_ms": int((time.monotonic() - t0) * 1000)}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}


def probe_all() -> dict[str, dict[str, Any]]:
    s = get_settings()
    out: dict[str, dict[str, Any]] = {}
    try:
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        out["database"] = {"ok": True, "url": "sqlite (local file)" if s.db_url.startswith("sqlite") else "external"}
    except Exception as e:
        out["database"] = {"ok": False, "error": str(e)[:200]}
    out["n8n"] = {**_http(s.n8n_url.rstrip("/") + "/healthz"), "url": s.n8n_url, "optional": True}
    out["ollama"] = {**_http(s.ollama_url.rstrip("/") + "/api/tags"), "url": s.ollama_url, "optional": True}
    st = secrets().status()
    out["anthropic"] = {"ok": st.get("anthropic_api_key", False), "configured": st.get("anthropic_api_key", False), "optional": True}
    out["gemini"] = {"ok": st.get("gemini_api_key", False), "configured": st.get("gemini_api_key", False), "optional": True}
    out["gmail"] = {"ok": False, "configured": st.get("google_oauth_token", False), "optional": True,
                    "note": "Gmail integration arrives in Phase 8"}
    return out
