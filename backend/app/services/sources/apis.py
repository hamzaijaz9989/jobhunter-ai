"""Marketplace search APIs: Bundesagentur für Arbeit, Arbeitnow, Adzuna."""
from __future__ import annotations

import base64
from typing import Any

from app.services.sources.base import (FetchResult, Http, Listing, SearchQuery, SourceNotConfigured,
                                       SourcePlugin, html_to_text, keyword_hit, location_hit, parse_dt)

BA = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
BA_HEADERS = {"X-API-Key": "jobboerse-jobsuche"}  # public client id used by the BA's own web app


class BundesagenturPlugin(SourcePlugin):
    kind = "bundesagentur"
    label = "Bundesagentur für Arbeit (Jobbörse)"
    access = "api"
    description = "Germany's federal job board. Searched via the public Jobsuche service, details fetched per vacancy."
    compliance = ("Public REST service behind jobsuche.arbeitsagentur.de, documented by the bundesAPI open-data "
                  "project (not an officially supported API - it may change). Low request rate; details are "
                  "fetched only for new vacancies.")
    config_fields = [{"key": "detail_limit", "label": "Max. new vacancy details per run", "required": False,
                      "placeholder": "40", "pattern": r"\d{1,3}"},
                     {"key": "pages", "label": "Result pages per search (50 each)", "required": False,
                      "placeholder": "2", "pattern": r"[1-5]"}]
    default_rate_limit_s = 1.5
    can_verify = True

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        out: dict[str, Listing] = {}
        pages = int(config.get("pages", 2))
        for kw in (q.keywords or [""])[:6]:
            for loc in (q.locations or [None])[:4]:
                for page in range(1, pages + 1):
                    params: dict[str, Any] = {"angebotsart": 1, "size": 50, "page": page,
                                              "veroeffentlichtseit": q.max_age_days}
                    if kw:
                        params["was"] = kw
                    if loc:
                        params["wo"], params["umkreis"] = loc, q.radius_km
                    d = http.json(f"{BA}/pc/v6/jobs", params=params, headers=BA_HEADERS)
                    items = d.get("ergebnisliste") or d.get("stellenangebote") or []
                    for it in items:
                        ref = it.get("referenznummer") or it.get("refnr")
                        if not ref or ref in out:
                            continue
                        locs = it.get("stellenlokationen") or [{}]
                        adr = (locs[0] or {}).get("adresse") or it.get("arbeitsort") or {}
                        location = ", ".join(x for x in (adr.get("ort"), adr.get("region")) if x) or None
                        out[ref] = Listing(
                            external_id=ref, title=it.get("stellenangebotsTitel") or it.get("titel") or "",
                            company=it.get("firma") or it.get("arbeitgeber") or "", location=location,
                            url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
                            posted_at=parse_dt(it.get("datumErsteVeroeffentlichung")
                                               or it.get("aktuelleVeroeffentlichungsdatum")),
                            employment_type="full-time" if it.get("arbeitszeitVollzeit") else None,
                            description_complete=False, raw=it)
                    if len(items) < 50:
                        break
        return FetchResult(list(out.values()), complete_list=False)

    def fetch_details(self, http: Http, config: dict[str, Any], item: Listing) -> Listing:
        b64 = base64.b64encode(item.external_id.encode()).decode()
        d = http.json(f"{BA}/pc/v4/jobdetails/{b64}", headers=BA_HEADERS)
        desc = d.get("stellenangebotsBeschreibung") or ""
        if desc:
            item.description, item.description_complete = desc.strip(), True
        ext = d.get("externeUrl") or d.get("allianzpartnerUrl")
        if ext:
            item.apply_url = ext
        item.raw = {**item.raw, "detail": {k: v for k, v in d.items() if k != "stellenangebotsBeschreibung"}}
        return item

    def verify(self, http: Http, config: dict[str, Any], external_id: str) -> bool | None:
        b64 = base64.b64encode(external_id.encode()).decode()
        r = http.get(f"{BA}/pc/v4/jobdetails/{b64}", headers=BA_HEADERS)
        if r.status_code == 200:
            return True
        if r.status_code in (404, 410):
            return False
        return None


class ArbeitnowPlugin(SourcePlugin):
    kind = "arbeitnow"
    label = "Arbeitnow"
    access = "api"
    description = "Free public job board API focused on Germany / Europe (many English-speaking roles)."
    compliance = "Official free public API (arbeitnow.com/api/job-board-api). Filtered locally by your keywords."
    config_fields = [{"key": "pages", "label": "Pages to read (100 jobs each)", "required": False,
                      "placeholder": "3", "pattern": r"[1-5]"}]
    default_rate_limit_s = 2.0

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        out = []
        for page in range(1, int(config.get("pages", 3)) + 1):
            d = http.json("https://www.arbeitnow.com/api/job-board-api", params={"page": page})
            for it in d.get("data", []):
                remote = "remote" if it.get("remote") else None
                text = f"{it.get('title', '')} {' '.join(it.get('tags') or [])}"
                if not keyword_hit(text, q.keywords) or not location_hit(it.get("location"), remote, q):
                    continue
                out.append(Listing(
                    external_id=str(it.get("slug")), title=it.get("title", ""), company=it.get("company_name", ""),
                    url=it.get("url"), location=it.get("location"), description=html_to_text(it.get("description")),
                    posted_at=parse_dt(it.get("created_at")), remote=remote,
                    employment_type=", ".join(it.get("job_types") or []) or None,
                    raw={k: v for k, v in it.items() if k != "description"}))
            if not (d.get("links") or {}).get("next"):
                break
        return FetchResult(out, complete_list=False)


class AdzunaPlugin(SourcePlugin):
    kind = "adzuna"
    label = "Adzuna"
    access = "api"
    description = "Job search aggregator with an official API (free developer key required)."
    compliance = ("Official API (developer.adzuna.com). Requires your own app id/key. Adzuna returns a description "
                  "snippet only; open the original listing to read the full text.")
    config_fields = [{"key": "country", "label": "Country code", "required": False, "placeholder": "de",
                      "pattern": r"[a-z]{2}"}]
    secrets = ["adzuna_app_id", "adzuna_app_key"]
    default_rate_limit_s = 2.0

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        app_id, app_key = secrets.get("adzuna_app_id"), secrets.get("adzuna_app_key")
        if not app_id or not app_key:
            raise SourceNotConfigured("Adzuna app id/key not set (Settings -> API keys)")
        country = config.get("country", "de")
        out: dict[str, Listing] = {}
        for kw in (q.keywords or [""])[:6]:
            for loc in (q.locations or [None])[:4]:
                params: dict[str, Any] = {"app_id": app_id, "app_key": app_key, "results_per_page": 50,
                                          "max_days_old": q.max_age_days, "content-type": "application/json"}
                if kw:
                    params["what"] = kw
                if loc:
                    params["where"], params["distance"] = loc, q.radius_km
                d = http.json(f"https://api.adzuna.com/v1/api/jobs/{country}/search/1", params=params)
                for it in d.get("results", []):
                    i = str(it.get("id"))
                    sal = None
                    if it.get("salary_min"):
                        sal = f"{int(it['salary_min'])}-{int(it.get('salary_max') or it['salary_min'])} (Adzuna estimate)" \
                            if it.get("salary_is_predicted") == "1" else f"{int(it['salary_min'])}-{int(it.get('salary_max') or it['salary_min'])}"
                    out[i] = Listing(
                        external_id=i, title=html_to_text(it.get("title")), company=(it.get("company") or {}).get("display_name", ""),
                        url=it.get("redirect_url"), location=(it.get("location") or {}).get("display_name"),
                        description=html_to_text(it.get("description")), posted_at=parse_dt(it.get("created")),
                        employment_type=it.get("contract_time"), salary=sal, description_complete=False,
                        raw={k: v for k, v in it.items() if k not in ("description",)})
        return FetchResult(list(out.values()))

