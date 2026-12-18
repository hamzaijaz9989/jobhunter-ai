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


_NET: dict[tuple[str, str], tuple[float, tuple]] = {}


def _network_probes(a: str, b: str) -> tuple[dict, dict]:
    """Probe local helper services in parallel; reuse the answer for 10 s (the UI polls often)."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    hit = _NET.get((a, b))
    if hit and time.monotonic() - hit[0] < 10:
        return hit[1]
    with ThreadPoolExecutor(2) as ex:
        res = tuple(ex.map(_http, (a, b)))
    _NET[(a, b)] = (time.monotonic(), res)
    return res  # type: ignore[return-value]


def probe_all() -> dict[str, dict[str, Any]]:
    s = get_settings()
    out: dict[str, dict[str, Any]] = {}
    try:
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        out["database"] = {"ok": True, "url": "sqlite (local file)" if s.db_url.startswith("sqlite") else "external"}
    except Exception as e:
        out["database"] = {"ok": False, "error": str(e)[:200]}
    n8n, oll = _network_probes(s.n8n_url.rstrip("/") + "/healthz", s.ollama_url.rstrip("/") + "/api/tags")
    out["n8n"] = {**n8n, "url": s.n8n_url, "optional": True}
    out["ollama"] = {**oll, "url": s.ollama_url, "optional": True}
    st = secrets().status()
    out["anthropic"] = {"ok": st.get("anthropic_api_key", False), "configured": st.get("anthropic_api_key", False), "optional": True}
    out["gemini"] = {"ok": st.get("gemini_api_key", False), "configured": st.get("gemini_api_key", False), "optional": True}
    try:
        from app.services.gmail import connected
        g = connected()
    except Exception:  # noqa: BLE001
        g = {"connected": False}
    out["gmail"] = {"ok": bool(g.get("connected")), "configured": st.get("google_oauth_token", False), "optional": True,
                    **({"account": g["email"]} if g.get("email") else {})}
    return out
