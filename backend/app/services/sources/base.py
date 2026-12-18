"""Job-source plugin contract, shared parsing helpers and a polite HTTP client.

Compliance rules enforced here (not left to individual plugins):
* only documented/public APIs and feeds are fetched -- no HTML page scraping;
* a per-host minimum interval between requests (rate limit);
* 401/403 and CAPTCHA/anti-bot answers stop the source (SourceBlocked) -- never retried or circumvented;
* 429 honours Retry-After (bounded), then gives up;
* arbitrary user-supplied feed URLs are checked against robots.txt first.
"""
from __future__ import annotations

import html
import re
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Callable, ClassVar
from urllib.parse import urlsplit

import httpx

from app.services.account_guard import ProtectedHost

USER_AGENT = "JobHunterAI/0.6 (personal, non-commercial job search; runs locally)"

# Tests install an httpx.MockTransport here; production uses the real network.
transport_override: httpx.BaseTransport | None = None


class SourceError(Exception):
    """A source could not be read this time (network, 5xx, bad payload)."""


class SourceBlocked(SourceError):
    """The source refused access (401/403/CAPTCHA/robots). Never circumvented."""


class SourceNotConfigured(SourceError):
    """Missing configuration or credentials."""


@dataclass
class SearchQuery:
    keywords: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    radius_km: int = 30
    remote: str = "any"
    max_age_days: int = 30


@dataclass
class Listing:
    external_id: str
    title: str
    company: str
    url: str | None = None
    apply_url: str | None = None
    location: str | None = None
    description: str = ""
    posted_at: datetime | None = None
    employment_type: str | None = None
    remote: str | None = None  # remote|hybrid|onsite|None
    salary: str | None = None
    description_complete: bool = True  # False: snippet only / description must be added by the user
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchResult:
    listings: list[Listing]
    complete_list: bool = False  # True: all_ids is the source's FULL current list (absence => no longer listed)
    all_ids: set[str] | None = None
    requests: int = 0
    notes: list[str] = field(default_factory=list)


class Http:
    """Rate-limited client shared by one discovery run."""

    _last: dict[str, float] = {}
    _lock = threading.Lock()

    def __init__(self, min_interval_s: float = 2.0, should_stop: Callable[[], bool] = lambda: False,
                 user_agent: str = USER_AGENT, page_mode: bool = False):
        # page_mode: fetching ordinary web pages (company websites). Many pages embed a reCAPTCHA widget
        # in a contact form, so only a real challenge page counts as "blocked" there.
        self.page_mode = page_mode
        self.min_interval_s = max(0.0, min_interval_s)
        self.should_stop = should_stop
        self.requests = 0
        from app.services.account_guard import httpx_hook
        self._client = httpx.Client(timeout=25, follow_redirects=True, transport=transport_override,
                                    headers={"User-Agent": user_agent, "Accept": "application/json, */*"},
                                    event_hooks={"request": [httpx_hook]})
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Http:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _wait_turn(self, host: str) -> None:
        if transport_override is not None:
            return  # tests: no real waiting
        while True:
            with self._lock:
                wait = self._last.get(host, 0) + self.min_interval_s - time.monotonic()
                if wait <= 0:
                    self._last[host] = time.monotonic()
                    return
            if self.should_stop():
                raise SourceError("stopped")
            time.sleep(min(wait, 0.5))

    def allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
            try:
                r = self._client.get(base + "/robots.txt")
            except ProtectedHost:
                r = None
            try:
                if r is None:
                    rp = None
                elif r.status_code in (401, 403):
                    rp.disallow_all = True  # type: ignore[union-attr]
                elif r.status_code >= 400:
                    rp.allow_all = True  # type: ignore[union-attr]
                else:
                    rp.parse(r.text.splitlines())  # type: ignore[union-attr]
            except httpx.HTTPError:
                rp = None  # unknown -> be conservative below
            self._robots[base] = rp
        rp = self._robots[base]
        return bool(rp and rp.can_fetch(USER_AGENT, url))

    def get(self, url: str, *, params: dict | None = None, headers: dict | None = None,
            check_robots: bool = False) -> httpx.Response:
        if check_robots and not self.allowed_by_robots(url):
            raise SourceBlocked(f"robots.txt disallows {urlsplit(url).netloc}{urlsplit(url).path}")
        host = urlsplit(url).netloc
        for attempt in range(3):
            if self.should_stop():
                raise SourceError("stopped")
            self._wait_turn(host)
            self.requests += 1
            try:
                r = self._client.get(url, params=params, headers=headers)
            except ProtectedHost as e:
                raise SourceBlocked(str(e)) from e
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise SourceError(f"network error: {type(e).__name__}") from e
                time.sleep(1.5 * (attempt + 1)) if transport_override is None else None
                continue
            body_head = r.text[:2000].lower() if "html" in r.headers.get("content-type", "") else ""
            if r.status_code in (401, 403) or _is_challenge(body_head, self.page_mode):
                raise SourceBlocked(f"{host} refused access (HTTP {r.status_code}); not retried")
            if r.status_code == 429:
                if attempt == 2:
                    raise SourceError(f"{host} rate-limited us (429); will try next run")
                ra = r.headers.get("retry-after", "10")
                delay = min(float(ra) if ra.isdigit() else 10.0, 60.0)
                if transport_override is None:
                    time.sleep(delay)
                continue
            if r.status_code >= 500 and attempt < 2:
                continue
            return r
        raise SourceError(f"{host} unavailable")

    def json(self, url: str, **kw: Any) -> Any:
        r = self.get(url, **kw)
        if r.status_code == 404:
            raise SourceError(f"not found: {url}")
        if r.status_code >= 400:
            raise SourceError(f"HTTP {r.status_code} from {urlsplit(url).netloc}")
        try:
            return r.json()
        except ValueError as e:
            raise SourceError("response was not JSON") from e


_CHALLENGE = ("cf-chl", "challenge-platform", "just a moment...", "px-captcha", "verify you are human",
              "attention required! | cloudflare", "access denied")


def _is_challenge(body_head: str, page_mode: bool) -> bool:
    if not body_head:
        return False
    if not page_mode:
        return "captcha" in body_head
    m = re.search(r"<title[^>]*>(.*?)</title>", body_head, re.S)
    title = m.group(1) if m else ""
    return "captcha" in title or any(c in body_head for c in _CHALLENGE[:3]) or any(c in title for c in _CHALLENGE[3:])


class SourcePlugin:
    kind: ClassVar[str]
    label: ClassVar[str]
    access: ClassVar[str]  # api | public_board | feed | import_only
    description: ClassVar[str]
    compliance: ClassVar[str]
    config_fields: ClassVar[list[dict[str, Any]]] = []  # [{key, label, required, placeholder}]
    secrets: ClassVar[list[str]] = []  # secret names required (DPAPI store)
    default_rate_limit_s: ClassVar[float] = 2.0
    can_search: ClassVar[bool] = True
    can_verify: ClassVar[bool] = False

    def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for f in self.config_fields:
            v = str(config.get(f["key"], "") or "").strip()
            if f.get("required") and not v:
                raise ValueError(f"'{f['label']}' is required")
            if v and f.get("pattern") and not re.fullmatch(f["pattern"], v):
                raise ValueError(f"'{f['label']}' has an invalid format")
            if v:
                out[f["key"]] = v
        return out

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery,
               secrets: dict[str, str]) -> FetchResult:
        raise SourceError(f"{self.label} does not support automated search")

    def fetch_details(self, http: Http, config: dict[str, Any], item: Listing) -> Listing:
        return item

    def verify(self, http: Http, config: dict[str, Any], external_id: str) -> bool | None:
        """True still listed, False gone, None cannot tell."""
        return None

    def describe(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "access": self.access, "description": self.description,
                "compliance": self.compliance, "config_fields": self.config_fields, "secrets": self.secrets,
                "can_search": self.can_search, "can_verify": self.can_verify,
                "default_rate_limit_s": self.default_rate_limit_s}


# ---------------------------------------------------------------- parsing helpers
class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(data)


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    if "<" not in s and "&lt;" in s:
        s = html.unescape(s)  # Greenhouse double-escapes
    p = _Text()
    p.feed(s)
    t = "".join(p.out).replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n\s*\n+", "\n\n", t)
    return "\n".join(line.strip() for line in t.splitlines()).strip()


def parse_dt(v: Any) -> datetime | None:
    """ISO strings, dates, epoch seconds or milliseconds -> naive UTC datetime."""
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            n = float(v)
            if n > 1e11:
                n /= 1000
            return datetime.fromtimestamp(n, tz=timezone.utc).replace(tzinfo=None)
        s = str(v).strip().replace(" UTC", "+00:00").replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}.*", s):
            s = s.replace(" ", "T", 1)
        d = datetime.fromisoformat(s)
        return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
    except (ValueError, OverflowError, OSError):
        from email.utils import parsedate_to_datetime

        try:
            d = parsedate_to_datetime(str(v))
            return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
        except (TypeError, ValueError):
            return None


def keyword_hit(text: str, keywords: list[str]) -> bool:
    """True if any keyword phrase matches (all its words present, word-boundary)."""
    if not keywords:
        return True
    low = text.lower()
    for kw in keywords:
        words = [w for w in re.split(r"[\s/,]+", kw.lower()) if w]
        if words and all(re.search(rf"(?<![a-z0-9]){re.escape(w)}", low) for w in words):
            return True
    return False


def location_hit(loc: str | None, remote: str | None, q: SearchQuery) -> bool:
    if not q.locations:
        return True
    if remote == "remote" and q.remote in ("any", "remote"):
        return True
    low = (loc or "").lower()
    return any(l.lower() in low for l in q.locations) or not low
