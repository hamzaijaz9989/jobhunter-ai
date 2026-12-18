"""Remote-job APIs open to applicants in Pakistan: Remotive and Himalayas.

Both are official, free, public APIs. Their terms (checked 2026-12-18):
- Remotive (github.com/remotive-com/remote-jobs-api): link back to the Remotive job URL and name Remotive as the
  source; at most ~4 requests a day. JobHunter keeps the Remotive URL as the job link and caches the feed for 5 hours.
- Himalayas (himalayas.app/api, terms #api): use applicationLink unchanged for applying, show a link to the job on
  Himalayas, do not pass jobs on to other boards. JobHunter is a private tool: nothing is republished.

Only jobs a candidate in the chosen country may apply for are kept (worldwide, or the country / its region named).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.services.sources.base import (FetchResult, Http, Listing, SearchQuery, SourcePlugin, html_to_text,
                                       keyword_hit, parse_dt)

# Words in a job's location restriction that include a candidate living in Pakistan.
OPEN_TO_PK = ("worldwide", "anywhere", "global", "pakistan", "asia", "apac", "south asia", "emea", "middle east",
              "mena", "gmt+5", "utc+5", "pkt")
_COUNTRY_FIELD = {"key": "country", "label": "Your country (ISO code)", "required": False, "placeholder": "PK",
                  "pattern": r"[A-Za-z]{2}"}


def open_to(restriction: str | None, words: tuple[str, ...] = OPEN_TO_PK) -> bool:
    """True if a remote job's candidate-location text admits you. Empty = no restriction."""
    low = (restriction or "").strip().lower()
    return not low or any(w in low for w in words)


def _where(names: list[str]) -> str:
    if not names:
        return "Remote (worldwide)"
    if len(names) <= 4:
        return f"Remote ({', '.join(names)})"
    pk = " incl. Pakistan" if any("pakistan" in n.lower() for n in names) else ""
    return f"Remote ({len(names)} countries{pk})"


class RemotivePlugin(SourcePlugin):
    kind = "remotive"
    label = "Remotive (remote jobs)"
    access = "api"
    description = ("Remote jobs worldwide. Only jobs open to candidates in Pakistan (worldwide / Asia / EMEA) are kept. "
                   "Note: the free public feed is a small sample (about a dozen listings), so it often finds nothing.")
    compliance = ("Official free public API (remotive.com/api/remote-jobs). Jobs link back to Remotive, which is "
                  "named as the source; the feed is read at most once per 5 hours (their limit: 4 a day).")
    default_rate_limit_s = 30.0
    _cache: tuple[float, list[dict[str, Any]]] | None = None
    _lock = threading.Lock()
    CACHE_S = 5 * 3600

    def _feed(self, http: Http) -> list[dict[str, Any]]:
        with self._lock:
            c = RemotivePlugin._cache
            if c and time.monotonic() - c[0] < self.CACHE_S:
                return c[1]
            jobs = http.json("https://remotive.com/api/remote-jobs").get("jobs") or []
            RemotivePlugin._cache = (time.monotonic(), jobs)
            return jobs

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        out = []
        for it in self._feed(http):
            if not open_to(it.get("candidate_required_location")):
                continue
            if not keyword_hit(f"{it.get('title', '')} {it.get('category', '')}", q.keywords):
                continue
            loc = it.get("candidate_required_location") or "Worldwide"
            out.append(Listing(
                external_id=str(it.get("id")), title=it.get("title", ""), company=it.get("company_name", ""),
                url=it.get("url"), location=f"Remote ({loc})", remote="remote",
                description=html_to_text(it.get("description")), posted_at=parse_dt(it.get("publication_date")),
                employment_type=(it.get("job_type") or "").replace("_", "-") or None, salary=it.get("salary") or None,
                raw={**{k: v for k, v in it.items() if k != "description"}, "source_credit": "Remotive"}))
        return FetchResult(out, complete_list=False)


class HimalayasPlugin(SourcePlugin):
    kind = "himalayas"
    label = "Himalayas (remote jobs)"
    access = "api"
    description = "Remote jobs open to your country (the country filter includes worldwide roles)."
    compliance = ("Official free public API (himalayas.app/jobs/api/search, no key). Apply links are used unchanged "
                  "and each job links to Himalayas. Nothing is republished.")
    config_fields = [_COUNTRY_FIELD, {"key": "pages", "label": "Result pages per keyword (20 each)", "required": False,
                                      "placeholder": "1", "pattern": r"[1-5]"}]
    default_rate_limit_s = 3.0
    can_verify = True

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        country = (config.get("country") or "PK").upper()
        out: dict[str, Listing] = {}
        for kw in (q.keywords or [""])[:12]:  # every title of the profile (max 12); results cached by Himalayas
            for page in range(1, int(config.get("pages", 1)) + 1):
                params: dict[str, Any] = {"country": country, "sort": "recent", "page": page}
                if kw:
                    params["q"] = kw
                jobs = http.json("https://himalayas.app/jobs/api/search", params=params).get("jobs") or []
                for it in jobs:
                    guid = str(it.get("guid") or "")
                    if not guid or guid in out:
                        continue
                    restr = it.get("locationRestrictions") or []
                    names = [r if isinstance(r, str) else (r or {}).get("name", "") for r in restr]
                    if names and not any(country.lower() == n.lower() or "pakistan" in n.lower() for n in names) \
                            and country == "PK":
                        continue
                    sal = None
                    if it.get("minSalary"):
                        sal = f"{int(it['minSalary'])}-{int(it.get('maxSalary') or it['minSalary'])} " \
                              f"{it.get('currency') or ''} {it.get('salaryPeriod') or 'annual'}".strip()
                    posted = None
                    if isinstance(it.get("pubDate"), (int, float)):
                        posted = datetime.fromtimestamp(it["pubDate"], tz=timezone.utc).replace(tzinfo=None)
                    out[guid] = Listing(
                        external_id=guid, title=it.get("title", ""), company=it.get("companyName", ""),
                        url=guid if guid.startswith("http") else None, apply_url=it.get("applicationLink"),
                        location=_where(names), remote="remote",
                        description=html_to_text(it.get("description") or it.get("excerpt")), posted_at=posted,
                        employment_type=it.get("employmentType"), salary=sal,
                        raw={**{k: v for k, v in it.items() if k != "description"}, "source_credit": "Himalayas"})
                if len(jobs) == 0:
                    break
        return FetchResult(list(out.values()), complete_list=False)

    def verify(self, http: Http, config: dict[str, Any], external_id: str) -> bool | None:
        if not external_id.startswith("https://himalayas.app/"):
            return None
        r = http.get(external_id.replace("https://himalayas.app/", "https://himalayas.app/jobs/api/", 1)
                     if "/jobs/api/" not in external_id else external_id)
        if r.status_code == 200:
            return True
        if r.status_code in (404, 410):
            return False
        return None
