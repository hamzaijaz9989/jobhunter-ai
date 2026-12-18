"""Company career boards via the public job-board APIs that ATS vendors publish for embedding,
plus generic RSS/Atom feeds. These read one employer's own published openings."""
from __future__ import annotations

import xml.etree.ElementTree as ET  # nosec B405 - types only; parsing goes through defusedxml

import defusedxml.ElementTree as DET
from defusedxml import DefusedXmlException
from typing import Any

from app.services.sources.base import (FetchResult, Http, Listing, SearchQuery, SourceError, SourcePlugin,
                                       html_to_text, keyword_hit, location_hit, parse_dt)

_SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}"


def _remote(flag: Any, workplace: Any = None) -> str | None:
    w = str(workplace or "").lower()
    if "hybrid" in w:
        return "hybrid"
    if flag is True or "remote" in w:
        return "remote"
    if w in ("onsite", "on-site", "on_site", "in office"):
        return "onsite"
    return None


def _keep(it: Listing, q: SearchQuery) -> bool:
    return keyword_hit(it.title, q.keywords) and location_hit(it.location, it.remote, q)


class GreenhousePlugin(SourcePlugin):
    kind = "greenhouse"
    label = "Greenhouse career board"
    access = "public_board"
    description = "A company's own openings from its Greenhouse job board."
    compliance = "Greenhouse Job Board API (public, documented for embedding career pages)."
    config_fields = [{"key": "board", "label": "Board token (boards.greenhouse.io/<token>)", "required": True,
                      "placeholder": "examplecompany", "pattern": _SLUG}]
    can_verify = True

    def _fetch(self, http: Http, board: str) -> list[Listing]:
        d = http.json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
        out = []
        for it in d.get("jobs", []):
            loc = (it.get("location") or {}).get("name")
            out.append(Listing(
                external_id=str(it["id"]), title=it.get("title", ""), company=it.get("company_name") or board,
                url=it.get("absolute_url"), location=loc, description=html_to_text(it.get("content")),
                posted_at=parse_dt(it.get("first_published") or it.get("updated_at")),
                remote=_remote(None, loc), raw={k: v for k, v in it.items() if k != "content"}))
        return out

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        allj = self._fetch(http, config["board"])
        return FetchResult([j for j in allj if _keep(j, q)], complete_list=True, all_ids=_ids(allj),
                           notes=[f"{len(allj)} openings on board"])

    def verify(self, http: Http, config: dict[str, Any], external_id: str) -> bool | None:
        r = http.get(f"https://boards-api.greenhouse.io/v1/boards/{config['board']}/jobs/{external_id}")
        return True if r.status_code == 200 else False if r.status_code == 404 else None


class LeverPlugin(SourcePlugin):
    kind = "lever"
    label = "Lever career board"
    access = "public_board"
    description = "A company's own openings from its Lever postings page."
    compliance = "Lever Postings API (public, documented for career sites)."
    config_fields = [{"key": "site", "label": "Site name (jobs.lever.co/<site>)", "required": True,
                      "placeholder": "examplecompany", "pattern": _SLUG},
                     {"key": "region", "label": "Region (global or eu)", "required": False, "placeholder": "global",
                      "pattern": r"global|eu"}]

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        host = "api.eu.lever.co" if config.get("region") == "eu" else "api.lever.co"
        d = http.json(f"https://{host}/v0/postings/{config['site']}", params={"mode": "json"})
        if not isinstance(d, list):
            raise SourceError("unexpected Lever response")
        allj = []
        for it in d:
            cat = it.get("categories") or {}
            parts = [it.get("descriptionPlain") or html_to_text(it.get("description"))]
            for lst in it.get("lists") or []:
                parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content'))}")
            parts.append(it.get("additionalPlain") or "")
            allj.append(Listing(
                external_id=str(it["id"]), title=it.get("text", ""), company=config["site"],
                url=it.get("hostedUrl"), apply_url=it.get("applyUrl"), location=cat.get("location"),
                description="\n\n".join(p for p in parts if p).strip(), posted_at=parse_dt(it.get("createdAt")),
                employment_type=cat.get("commitment"), remote=_remote(None, it.get("workplaceType")),
                raw={k: v for k, v in it.items() if k not in ("description", "descriptionPlain", "lists",
                                                              "additional", "additionalPlain")}))
        return FetchResult([j for j in allj if _keep(j, q)], complete_list=True, all_ids=_ids(allj))


class AshbyPlugin(SourcePlugin):
    kind = "ashby"
    label = "Ashby career board"
    access = "public_board"
    description = "A company's own openings from its Ashby job board."
    compliance = "Ashby Job Posting API (public, documented for career pages)."
    config_fields = [{"key": "board", "label": "Board name (jobs.ashbyhq.com/<name>)", "required": True,
                      "placeholder": "examplecompany", "pattern": _SLUG}]

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        d = http.json(f"https://api.ashbyhq.com/posting-api/job-board/{config['board']}",
                      params={"includeCompensation": "true"})
        allj = []
        for it in d.get("jobs", []):
            if it.get("isListed") is False:
                continue
            comp = (it.get("compensation") or {}).get("compensationTierSummary")
            allj.append(Listing(
                external_id=str(it["id"]), title=it.get("title", ""), company=config["board"],
                url=it.get("jobUrl"), apply_url=it.get("applyUrl"), location=it.get("location"),
                description=it.get("descriptionPlain") or html_to_text(it.get("descriptionHtml")),
                posted_at=parse_dt(it.get("publishedAt")), employment_type=it.get("employmentType"),
                remote=_remote(it.get("isRemote"), it.get("workplaceType")), salary=comp,
                raw={k: v for k, v in it.items() if k not in ("descriptionHtml", "descriptionPlain")}))
        return FetchResult([j for j in allj if _keep(j, q)], complete_list=True, all_ids=_ids(allj))


class SmartRecruitersPlugin(SourcePlugin):
    kind = "smartrecruiters"
    label = "SmartRecruiters career board"
    access = "public_board"
    description = "A company's own openings from SmartRecruiters (searched by your keywords)."
    compliance = "SmartRecruiters Posting API (public)."
    config_fields = [{"key": "company", "label": "Company identifier (jobs.smartrecruiters.com/<id>)",
                      "required": True, "placeholder": "ExampleCompany", "pattern": _SLUG}]

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        c = config["company"]
        out: dict[str, Listing] = {}
        for kw in (q.keywords or [""])[:6]:
            params: dict[str, Any] = {"limit": 100}
            if kw:
                params["q"] = kw
            d = http.json(f"https://api.smartrecruiters.com/v1/companies/{c}/postings", params=params)
            for it in d.get("content", []):
                loc = it.get("location") or {}
                lstr = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x) or None
                li = Listing(
                    external_id=str(it["id"]), title=it.get("name", ""), company=(it.get("company") or {}).get("name") or c,
                    url=f"https://jobs.smartrecruiters.com/{c}/{it['id']}", location=lstr,
                    posted_at=parse_dt(it.get("releasedDate")), remote=_remote(loc.get("remote")),
                    employment_type=(it.get("typeOfEmployment") or {}).get("label"), description_complete=False,
                    raw=it)
                if location_hit(li.location, li.remote, q):
                    out[li.external_id] = li
        return FetchResult(list(out.values()))

    def fetch_details(self, http: Http, config: dict[str, Any], item: Listing) -> Listing:
        d = http.json(f"https://api.smartrecruiters.com/v1/companies/{config['company']}/postings/{item.external_id}")
        secs = ((d.get("jobAd") or {}).get("sections") or {})
        parts = [f"{s.get('title', '')}\n{html_to_text(s.get('text'))}" for k in
                 ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
                 if (s := secs.get(k)) and s.get("text")]
        if parts:
            item.description, item.description_complete = "\n\n".join(parts), True
        item.url = d.get("postingUrl") or item.url
        item.apply_url = d.get("applyUrl") or item.apply_url
        return item


class RecruiteePlugin(SourcePlugin):
    kind = "recruitee"
    label = "Recruitee career board"
    access = "public_board"
    description = "A company's own openings from its Recruitee careers site."
    compliance = "Recruitee Careers Site API (public)."
    config_fields = [{"key": "subdomain", "label": "Subdomain (<name>.recruitee.com)", "required": True,
                      "placeholder": "examplecompany", "pattern": _SLUG}]

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        d = http.json(f"https://{config['subdomain']}.recruitee.com/api/offers/")
        allj = []
        for it in d.get("offers", []):
            desc = html_to_text(it.get("description")) + "\n\n" + html_to_text(it.get("requirements"))
            loc = it.get("location") or ", ".join(x for x in (it.get("city"), it.get("country")) if x) or None
            allj.append(Listing(
                external_id=str(it["id"]), title=it.get("title", ""), company=it.get("company_name") or config["subdomain"],
                url=it.get("careers_url"), apply_url=it.get("careers_apply_url"), location=loc,
                description=desc.strip(), posted_at=parse_dt(it.get("published_at") or it.get("created_at")),
                remote=_remote(it.get("remote"), "hybrid" if it.get("hybrid") else None),
                employment_type=it.get("employment_type_code"),
                raw={k: v for k, v in it.items() if k not in ("description", "requirements")}))
        return FetchResult([j for j in allj if _keep(j, q)], complete_list=True, all_ids=_ids(allj))


class FeedPlugin(SourcePlugin):
    kind = "feed"
    label = "RSS / Atom job feed"
    access = "feed"
    description = "Any job feed you subscribe to (company careers feed, job board RSS)."
    compliance = "Feeds are published for automated reading; robots.txt is checked before each fetch."
    config_fields = [{"key": "url", "label": "Feed URL", "required": True, "placeholder": "https://example.com/jobs.rss",
                      "pattern": r"https://\S+"},
                     {"key": "company", "label": "Company (if the feed is one employer)", "required": False,
                      "placeholder": ""}]
    default_rate_limit_s = 5.0

    def search(self, http: Http, config: dict[str, Any], q: SearchQuery, secrets: dict[str, str]) -> FetchResult:
        r = http.get(config["url"], check_robots=True)
        if r.status_code >= 400:
            raise SourceError(f"feed returned HTTP {r.status_code}")
        try:
            root = DET.fromstring(r.content)  # defusedxml: no entity expansion / external entities
        except (ET.ParseError, DefusedXmlException) as e:
            raise SourceError("not a valid RSS/Atom feed") from e
        ns = {"a": "http://www.w3.org/2005/Atom"}
        items = root.findall(".//item") or root.findall(".//a:entry", ns)
        out = []
        for it in items:
            def g(tag: str) -> str:
                el = it.find(tag)
                if el is None:
                    el = it.find(f"a:{tag}", ns)
                return (el.text or "").strip() if el is not None and el.text else ""
            link = g("link")
            if not link:
                el = it.find("a:link", ns)
                link = el.get("href", "") if el is not None else ""
            title = html_to_text(g("title"))
            company = config.get("company") or ""
            if not company and " at " in title:
                title, company = title.rsplit(" at ", 1)
            li = Listing(external_id=g("guid") or g("id") or link or title, title=title.strip(),
                         company=company.strip() or "(not stated in feed)", url=link or None,
                         description=html_to_text(g("description") or g("summary") or g("content")),
                         posted_at=parse_dt(g("pubDate") or g("published") or g("updated")))
            if li.title and _keep(li, q):
                out.append(li)
        return FetchResult(out)


def _ids(allj: list[Listing]) -> set[str]:
    return {j.external_id for j in allj}
