"""Gmail via Google's official OAuth + Gmail REST API (no password ever stored).

Scopes (least privilege that covers the features):
* gmail.readonly - read recruiter replies and job-alert e-mails
* gmail.compose  - create drafts and send them (sending happens only after your approval in JobHunter)

The OAuth client JSON you create in Google Cloud is stored encrypted (secret `google_oauth_client`);
the token Google issues is stored encrypted (secret `google_oauth_token`). The sign-in uses PKCE and a
one-time state; Google redirects back to 127.0.0.1 only.
"""
from __future__ import annotations

import base64
import email
import email.policy
import hashlib
import json
import mimetypes
import secrets as pysecrets
import threading
import time
from email.message import EmailMessage as MimeMessage
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.secrets import secrets
from app.services.sources.base import html_to_text

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose"]
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"

_pending: dict[str, dict[str, Any]] = {}  # state -> {verifier, redirect_uri, expires}
_plock = threading.Lock()
transport_override: httpx.BaseTransport | None = None  # tests


class GmailNotConnected(Exception):
    pass


class GmailError(Exception):
    pass


def _http() -> httpx.Client:
    return httpx.Client(timeout=30, transport=transport_override, headers={"User-Agent": "JobHunterAI/0.6"})


def client_config() -> dict[str, str]:
    raw = secrets().get("google_oauth_client")
    if not raw:
        raise GmailNotConnected("Add your Google OAuth client JSON first (Settings → Gmail).")
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise GmailNotConnected("The stored Google OAuth client is not valid JSON.") from e
    d = d.get("installed") or d.get("web") or d
    if not d.get("client_id") or not d.get("client_secret"):
        raise GmailNotConnected("The Google OAuth client JSON has no client_id / client_secret.")
    return {"client_id": d["client_id"], "client_secret": d["client_secret"]}


def validate_client_json(raw: str) -> None:
    d = json.loads(raw)
    inner = d.get("installed") or d.get("web")
    if not inner or not inner.get("client_id") or not inner.get("client_secret"):
        raise ValueError("expected the JSON file downloaded from Google Cloud (with an 'installed' section)")
    if not str(inner["client_id"]).endswith(".apps.googleusercontent.com"):
        raise ValueError("client_id does not look like a Google OAuth client id")


def start_auth(redirect_uri: str) -> str:
    cfg = client_config()
    state = pysecrets.token_urlsafe(32)
    verifier = pysecrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with _plock:
        now = time.time()
        for k in [k for k, v in _pending.items() if v["expires"] < now]:
            _pending.pop(k)
        _pending[state] = {"verifier": verifier, "redirect_uri": redirect_uri, "expires": now + 600}
    return AUTH_URI + "?" + urlencode({
        "client_id": cfg["client_id"], "redirect_uri": redirect_uri, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "include_granted_scopes": "false"})


def finish_auth(code: str, state: str) -> dict[str, Any]:
    with _plock:
        p = _pending.pop(state, None)
    if not p or p["expires"] < time.time():
        raise GmailError("This sign-in link expired or was already used. Start “Connect Gmail” again.")
    cfg = client_config()
    with _http() as h:
        r = h.post(TOKEN_URI, data={"code": code, "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                                    "redirect_uri": p["redirect_uri"], "grant_type": "authorization_code",
                                    "code_verifier": p["verifier"]})
    if r.status_code != 200:
        raise GmailError(f"Google refused the sign-in ({r.status_code}): {r.text[:200]}")
    tok = r.json()
    granted = set((tok.get("scope") or "").split())
    if not set(SCOPES) <= granted:
        raise GmailError("Not all requested permissions were granted (read + compose are both needed).")
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
    secrets().set("google_oauth_token", json.dumps(tok))
    prof = Gmail().get("/profile")
    tok["email"] = prof.get("emailAddress")
    secrets().set("google_oauth_token", json.dumps(tok))
    return {"email": tok["email"], "scopes": sorted(granted)}


def connected() -> dict[str, Any]:
    raw = secrets().get("google_oauth_token")
    has_client = bool(secrets().get("google_oauth_client"))
    if not raw:
        return {"connected": False, "client_configured": has_client}
    tok = json.loads(raw)
    return {"connected": True, "client_configured": has_client, "email": tok.get("email"),
            "scopes": (tok.get("scope") or "").split()}


def disconnect() -> None:
    raw = secrets().get("google_oauth_token")
    if raw:
        tok = json.loads(raw)
        try:
            with _http() as h:
                h.post(REVOKE_URI, data={"token": tok.get("refresh_token") or tok.get("access_token")})
        except httpx.HTTPError:
            pass  # local removal still happens
        secrets().delete("google_oauth_token")


class Gmail:
    """Minimal Gmail REST client with automatic token refresh."""

    def _token(self) -> str:
        raw = secrets().get("google_oauth_token")
        if not raw:
            raise GmailNotConnected("Gmail is not connected (Settings → Gmail).")
        tok = json.loads(raw)
        if tok.get("expires_at", 0) - 60 > time.time():
            return tok["access_token"]
        if not tok.get("refresh_token"):
            raise GmailNotConnected("Gmail sign-in expired. Connect Gmail again.")
        cfg = client_config()
        with _http() as h:
            r = h.post(TOKEN_URI, data={"client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                                        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        if r.status_code in (400, 401):
            raise GmailNotConnected("Google no longer accepts the saved sign-in (expired or revoked). Connect Gmail again.")
        r.raise_for_status()
        new = r.json()
        tok.update(access_token=new["access_token"], expires_at=time.time() + int(new.get("expires_in", 3600)))
        secrets().set("google_oauth_token", json.dumps(tok))
        return tok["access_token"]

    def _req(self, method: str, path: str, **kw: Any) -> Any:
        with _http() as h:
            r = h.request(method, API + path, headers={"Authorization": f"Bearer {self._token()}"}, **kw)
        if r.status_code == 401:
            raise GmailNotConnected("Gmail rejected the token. Connect Gmail again.")
        if r.status_code >= 400:
            raise GmailError(f"Gmail API {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def get(self, path: str, **params: Any) -> Any:
        return self._req("GET", path, params=params)

    def search(self, q: str, max_results: int = 100) -> list[str]:
        ids: list[str] = []
        token = None
        while len(ids) < max_results:
            d = self.get("/messages", q=q, maxResults=min(100, max_results - len(ids)), **({"pageToken": token} if token else {}))
            ids += [m["id"] for m in d.get("messages", [])]
            token = d.get("nextPageToken")
            if not token:
                break
        return ids

    def raw_message(self, mid: str) -> tuple[bytes, dict[str, Any]]:
        d = self.get(f"/messages/{mid}", format="raw")
        return base64.urlsafe_b64decode(d["raw"] + "=" * (-len(d["raw"]) % 4)), d

    def create_draft(self, mime: MimeMessage, thread_id: str | None = None) -> str:
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
        msg: dict[str, Any] = {"raw": raw}
        if thread_id:
            msg["threadId"] = thread_id
        return self._req("POST", "/drafts", json={"message": msg})["id"]

    def update_draft(self, draft_id: str, mime: MimeMessage) -> str:
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
        return self._req("PUT", f"/drafts/{draft_id}", json={"id": draft_id, "message": {"raw": raw}})["id"]

    def send_draft(self, draft_id: str) -> dict[str, Any]:
        return self._req("POST", "/drafts/send", json={"id": draft_id})


def parse_message(raw: bytes) -> dict[str, Any]:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    text, html = "", ""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        try:
            payload = part.get_content()
        except (LookupError, KeyError, AttributeError):
            payload = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
        if part.get_content_type() == "text/plain" and not text:
            text = payload if isinstance(payload, str) else ""
        elif part.get_content_type() == "text/html" and not html:
            html = payload if isinstance(payload, str) else ""
    body = text.strip() or html_to_text(html)
    frm = getaddresses([str(msg.get("From", ""))])
    try:
        sent = parsedate_to_datetime(str(msg.get("Date"))).astimezone(tz=None).replace(tzinfo=None) if msg.get("Date") else None
    except (TypeError, ValueError):
        sent = None
    return {"from_name": frm[0][0] if frm else "", "from_addr": (frm[0][1] if frm else "").lower(),
            "to": str(msg.get("To", ""))[:1000], "subject": str(msg.get("Subject", ""))[:500], "body": body[:50000],
            "sent_at": sent, "message_id": str(msg.get("Message-ID", ""))}


def build_mime(sender: str | None, to: str, subject: str, body: str, attachments: list[tuple[Path, str]]) -> MimeMessage:
    m = MimeMessage()
    if sender:
        m["From"] = sender
    m["To"] = to
    m["Subject"] = subject
    m.set_content(body)
    for path, name in attachments:
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        main, sub = ctype.split("/", 1)
        m.add_attachment(Path(path).read_bytes(), maintype=main, subtype=sub, filename=name)
    return m
