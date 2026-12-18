"""Local access control.

* Host-header allow-list (defends against DNS-rebinding from web pages).
* Session cookie: the launcher opens the dashboard with a one-time
  ``?session=<launch token>``; the backend exchanges it for an HttpOnly,
  SameSite=Strict cookie. Every /api call (except health + exchange) must carry
  the cookie or an ``X-JobHunter-Token`` header (used by the launcher / n8n).
* Simple in-memory rate limiting for mutating calls.
"""
from __future__ import annotations

import hmac
import secrets as pysecrets
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings

COOKIE_NAME = "jobhunter_session"
HEADER_NAME = "x-jobhunter-token"
# The Gmail OAuth callback arrives as a cross-site redirect from Google, which never carries the SameSite=Strict
# cookie; it is protected by a one-time state (10 min) + PKCE instead.
PUBLIC_PATHS = {"/api/health", "/api/session/exchange", "/docs", "/openapi.json", "/redoc", "/api/gmail/oauth/callback"}


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'self'")
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def assert_local_bind(host: str, allow_network: bool) -> None:
    """Refuse to listen beyond this computer unless you explicitly allowed it (JOBHUNTER_ALLOW_NETWORK=true)."""
    if host not in LOOPBACK and not allow_network:
        raise RuntimeError(f"JOBHUNTER_HOST={host} would expose JobHunter to the network. It binds to 127.0.0.1 by default; "
                           "set JOBHUNTER_ALLOW_NETWORK=true only if you really want that.")


def _token_path():
    return get_settings().data_dir / "api_token.txt"


def get_api_token() -> str:
    """Long-lived local API token (file readable only by this Windows user)."""
    p = _token_path()
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    tok = pysecrets.token_urlsafe(32)
    p.write_text(tok, encoding="utf-8")
    return tok


def token_matches(candidate: str | None) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate, get_api_token())  # type: ignore[arg-type]


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, rate_per_minute: int = 240):
        super().__init__(app)
        self.rate = rate_per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        s = get_settings()
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in s.allowed_hosts and not s.testing:
            return JSONResponse({"detail": "host not allowed"}, status_code=400)

        path = request.url.path
        if path.startswith("/api") and path not in PUBLIC_PATHS and not s.testing:
            cand = request.cookies.get(COOKIE_NAME) or request.headers.get(HEADER_NAME)
            if not token_matches(cand):
                return JSONResponse({"detail": "not authenticated - open JobHunter from the launcher"},
                                    status_code=401)

        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            now = time.monotonic()
            q = self.hits[path.split("/")[2] if path.count("/") >= 2 else path]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.rate:
                return JSONResponse({"detail": "rate limit exceeded"}, status_code=429)
            q.append(now)

        resp = await call_next(request)
        if path.startswith("/api"):
            resp.headers.setdefault("Cache-Control", "no-store")  # personal data: keep it out of the browser cache
        elif path not in ("/docs", "/redoc"):  # Swagger UI loads its own scripts from a CDN
            resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"  # PDF preview iframe
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp
