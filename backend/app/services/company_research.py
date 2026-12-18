"""Company research collectors. Network only, no database access (the agent stores the result).

Sources, all public and free:
* the company's own website: home page + legal notice (Impressum), robots.txt respected, max ~4 pages;
* GLEIF (Global Legal Entity Identifier Foundation) public API: official legal-entity records;
* Wikidata API (only when a contact for the User-Agent is configured, as Wikimedia's policy requires);
* RDAP: domain registration date (not published for .de by DENIC).

Not automated, because no permitted access exists: LinkedIn (company page / employees), the German
Handelsregister (its terms forbid automated queries), employer-review sites. The UI offers links
for you to check those yourself and record the result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from rapidfuzz import fuzz

from app.db import utcnow
from app.services.discovery import norm_company
from app.services.sources.base import Http, SourceBlocked, SourceError, html_to_text, parse_dt
from app.services.vacancy_risk import FREEMAIL, emails_in, is_job_platform, registrable_domain

GLEIF = "https://api.gleif.org/api/v1/lei-records"
WIKIDATA = "https://www.wikidata.org/w/api.php"
RDAP = "https://rdap.org/domain/"

_REGISTER = re.compile(r"\b(HRB|HRA|GnR|PR|VR)\s*(?:Nr\.?|No\.?)?\s*[:.]?\s*(\d{1,7})(?:\s?([A-Z]{1,2})\b)?")
_COURT = re.compile(r"(?:Amtsgericht|Registergericht|Register court|Local court|AG)\s*:?\s*"
                    r"([A-ZÄÖÜ][a-zäöüß]+(?:[- ](?:am|an der|im|in der|\(?[A-ZÄÖÜ][a-zäöüß]+\)?))*)")
_VAT = re.compile(r"\b(DE\s?\d{9}|ATU\s?\d{8}|CHE-?\d{3}\.?\d{3}\.?\d{3}|NL\d{9}B\d{2}|FR[0-9A-Z]{2}\d{9}|IE\d{7}[A-Z]{1,2})\b")
_A = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
_IMPRESSUM_TEXT = re.compile(r"impressum|imprint|legal notice|legal disclosure|site notice|anbieterkennzeichnung|"
                             r"rechtliche hinweise|corporate information|^\s*legal\s*$", re.I)
_IMPRESSUM_HREF = re.compile(r"impressum|imprint|legal[-_]?notice|site[-_]?notice|legal[-_]?disclosure", re.I)
_LINKEDIN = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/company/[A-Za-z0-9_%.-]+", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)

# Wikidata "instance of" values that describe an organisation (direct values; no subclass reasoning).
_ORG_TYPES = {"Q4830453", "Q783794", "Q6881511", "Q891723", "Q1589009", "Q43229", "Q18388277", "Q163740",
              "Q210167", "Q22687", "Q1058914", "Q2085381", "Q167037", "Q1331793", "Q15911314", "Q219577",
              "Q431289", "Q1616075", "Q161726", "Q1137109", "Q46970", "Q1194970", "Q7275", "Q178706", "Q1785733"}


@dataclass
class Research:
    evidence: list[dict[str, Any]] = field(default_factory=list)
    flags: list[dict[str, Any]] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)  # fields to store on the company
    signals: dict[str, Any] = field(default_factory=dict)  # inputs for the trust assessment
    requests: int = 0
    partial: bool = False

    def ev(self, check: str, result: str, detail: str, url: str | None = None) -> None:
        """result: positive | negative | neutral | unavailable"""
        self.evidence.append({"check": check, "result": result, "detail": detail, "url": url,
                              "at": utcnow().isoformat(timespec="seconds")})

    def flag(self, code: str, severity: str, title: str, detail: str) -> None:
        self.flags.append({"code": code, "severity": severity, "title": title, "detail": detail})


def name_in_text(name: str, text: str) -> bool:
    n, t = norm_company(name), norm_company(text)
    if not n or len(n) < 2:
        return False
    if re.search(rf"(^|\s){re.escape(n)}(\s|$)", t):
        return True
    return len(n) >= 5 and fuzz.partial_ratio(n, t) >= 92


def domain_matches_name(domain: str, name: str) -> bool:
    label = domain.split(".")[0].replace("-", "")
    n = norm_company(name).replace(" ", "")
    if not label or not n:
        return False
    return label == n or (len(n) >= 4 and (n in label or label in n)) or fuzz.ratio(label, n) >= 85


def parse_legal_notice(text: str, company: str) -> dict[str, Any]:
    out: dict[str, Any] = {"name_found": name_in_text(company, text)}
    regs = [(m.group(1), m.group(2), m.group(3)) for m in _REGISTER.finditer(text)]
    if regs:
        typ, num, suf = sorted(regs, key=lambda r: r[0] != "HRB")[0]
        out["register_number"] = f"{typ} {num}" + (f" {suf}" if suf else "")
        out["register_numbers"] = sorted({f"{a} {b}" + (f" {c}" if c else "") for a, b, c in regs})[:5]
    if (m := _COURT.search(text)):
        out["register_court"] = m.group(1).strip()
    vats = sorted({v.replace(" ", "") for v in _VAT.findall(text)})
    if vats:
        out["vat_id"] = vats[0]
        out["vat_ids"] = vats[:5]
    return out


def _page(http: Http, url: str) -> tuple[httpx.Response | None, str | None]:
    """(response, problem). Robots and blocking are reported, never worked around."""
    try:
        r = http.get(url, check_robots=True)
    except SourceBlocked as e:
        return None, "blocked: " + str(e)
    except SourceError as e:
        return None, str(e)
    if r.status_code >= 400:
        return r, f"HTTP {r.status_code}"
    return r, None


def check_website(http: Http, url: str, company: str, res: Research) -> dict[str, Any]:
    """Home page + legal notice. Returns {ok, final_url, domain, https, title, legal{...}, linkedin}."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    out: dict[str, Any] = {"ok": False, "url": url}
    r, problem = _page(http, url)
    if problem and url.startswith("https://") and r is None and "blocked" not in problem and "robots" not in problem:
        r2, p2 = _page(http, "http://" + url[8:])  # some small sites still lack TLS
        if r2 is not None and not p2:
            r, problem = r2, None
    if problem or r is None:
        out["problem"] = problem
        soft = any(k in (problem or "") for k in ("blocked", "robots", "rate-limited", "stopped"))
        out["unavailable"] = soft
        if not soft:
            res.signals["site_failed"] = True
        res.ev("Website", "unavailable" if soft else "negative",
               f"{url} could not be checked automatically ({problem})." if soft else f"{url} did not respond ({problem}).", url)
        return out
    final = str(r.url)
    html = r.text[:600_000]
    out.update(ok=True, final_url=final, domain=registrable_domain(final), https=final.startswith("https://"))
    if (m := _TITLE.search(html)):
        out["title"] = " ".join(html_to_text(m.group(1)).split())[:160]
    res.ev("Website", "positive", f"{final} is online{' over HTTPS' if out['https'] else ' (no HTTPS)'}"
           + (f' - "{out["title"]}"' if out.get("title") else "") + ".", final)
    if (li := _LINKEDIN.search(html)):
        out["linkedin"] = li.group(0)
    # legal notice
    links = []
    for href, label in _A.findall(html):
        label_t = html_to_text(label)
        if _IMPRESSUM_TEXT.search(label_t) or _IMPRESSUM_HREF.search(href):
            full = urljoin(final, href.strip())
            if registrable_domain(full) == out["domain"] and full not in links:
                links.append(full)
    tried = links[:1] or [urljoin(final, "/impressum"), urljoin(final, "/imprint")]
    for lu in tried:
        lr, lp = _page(http, lu)
        if lr is None or lp:
            continue
        text = html_to_text(lr.text[:600_000])
        legal = parse_legal_notice(text, company)
        legal["url"] = str(lr.url)
        if legal.get("register_number") or legal.get("vat_id") or legal["name_found"] or links:
            out["legal"] = legal
            break
    legal = out.get("legal")
    if legal:
        bits = []
        if legal.get("register_number"):
            bits.append(f"commercial register {legal['register_number']}"
                        + (f" (Amtsgericht {legal['register_court']})" if legal.get("register_court") else ""))
        if legal.get("vat_id"):
            bits.append(f"VAT ID {legal['vat_id']}")
        named = "names the company" if legal["name_found"] else f"does not mention \"{company}\""
        res.ev("Legal notice (Impressum)", "positive" if legal["name_found"] and bits else "neutral",
               f"Legal notice {named}" + (f"; lists {', '.join(bits)}" if bits else "; no register number or VAT ID found")
               + ".", legal["url"])
    else:
        res.ev("Legal notice (Impressum)", "negative", "No legal notice (Impressum) page found on the website.", final)
    return out


def gleif_lookup(http: Http, company: str, register_number: str | None, city_hint: str | None,
                 res: Research) -> dict[str, Any] | None:
    def rec(x: dict) -> dict[str, Any]:
        a, e = x["attributes"], x["attributes"]["entity"]
        return {"lei": a["lei"], "legal_name": e["legalName"]["name"], "city": e["legalAddress"].get("city"),
                "country": e["legalAddress"].get("country"), "registered_as": e.get("registeredAs"),
                "entity_status": e.get("status"), "registration_status": a["registration"].get("status"),
                "initial_registration": (a["registration"].get("initialRegistrationDate") or "")[:10],
                "legal_form": (e.get("legalForm") or {}).get("other") or (e.get("legalForm") or {}).get("id")}

    cands: list[dict] = []
    how = ""
    try:
        if register_number:
            for q in dict.fromkeys([register_number, " ".join(register_number.split()[:2])]):
                data = http.json(GLEIF, params={"filter[entity.registeredAs]": q, "page[size]": 10})
                cands = [rec(x) for x in data.get("data", []) if fuzz.token_set_ratio(
                    norm_company(x["attributes"]["entity"]["legalName"]["name"]), norm_company(company)) >= 80]
                if cands:
                    how = f"register number {q}"
                    break
        if not cands:
            data = http.json(GLEIF, params={"filter[fulltext]": company, "page[size]": 15})
            n = norm_company(company)
            cands = [rec(x) for x in data.get("data", [])
                     if norm_company(x["attributes"]["entity"]["legalName"]["name"]) == n]
            how = "exact name"
            if len(cands) > 1 and city_hint:
                same_city = [c for c in cands if c["city"] and norm_company(c["city"]) in norm_company(city_hint)]
                if len(same_city) == 1:
                    cands, how = same_city, "exact name and city"
    except SourceError as e:
        res.partial = True
        res.ev("GLEIF legal-entity register", "unavailable", f"Lookup failed: {e}", GLEIF)
        return None
    if not cands:
        res.ev("GLEIF legal-entity register", "neutral",
               "No LEI record under this name. Normal for most small and medium companies (an LEI is only "
               "needed for financial-market activity), so this is not a negative sign.", None)
        return None
    if len(cands) > 1:
        res.ev("GLEIF legal-entity register", "neutral",
               f"{len(cands)} registered entities share this name ({', '.join(c['city'] or '?' for c in cands[:4])}); "
               "cannot tell which one posted the vacancy.", None)
        return None
    c = cands[0]
    c["matched_by"] = how
    url = f"https://search.gleif.org/#/record/{c['lei']}"
    active = c["entity_status"] == "ACTIVE"
    res.ev("GLEIF legal-entity register", "positive" if active else "negative",
           f"{c['legal_name']}, {c['city']} ({c['country']}), {c['registered_as'] or 'no register number'}; entity "
           f"{c['entity_status']}, LEI {c['registration_status']} - matched by {how}.", url)
    return c


def wikidata_lookup(http: Http, company: str, domain: str | None, res: Research) -> dict[str, Any] | None:
    try:
        hits = http.json(WIKIDATA, params={"action": "wbsearchentities", "search": company, "language": "en",
                                           "uselang": "en", "type": "item", "format": "json", "limit": 5})["search"]
        if not hits:
            res.ev("Wikidata", "neutral", "No Wikidata entry (most companies have none).", None)
            return None
        ids = [h["id"] for h in hits]
        ents = http.json(WIKIDATA, params={"action": "wbgetentities", "ids": "|".join(ids), "format": "json",
                                           "props": "claims|labels|descriptions", "languages": "en|de"})["entities"]
    except (SourceError, KeyError) as e:
        res.partial = True
        res.ev("Wikidata", "unavailable", f"Lookup failed: {e}", None)
        return None

    def vals(cl: dict, p: str) -> list:
        return [v["mainsnak"].get("datavalue", {}).get("value") for v in cl.get(p, []) if v.get("mainsnak")]

    best = None
    for qid in ids:
        e = ents.get(qid, {})
        cl = e.get("claims", {})
        label = (e.get("labels", {}).get("en") or e.get("labels", {}).get("de") or {}).get("value", "")
        sites = [registrable_domain(u) for u in vals(cl, "P856") if isinstance(u, str)]
        types = {v.get("id") for v in vals(cl, "P31") if isinstance(v, dict)}
        if domain and domain in sites:
            best = (qid, label, cl, sites, "official website matches")
            break
        if not domain and norm_company(label) == norm_company(company) and types & _ORG_TYPES:
            best = best or (qid, label, cl, sites, "name and type match")
    if not best:
        res.ev("Wikidata", "neutral", "No Wikidata entry that clearly belongs to this company.", None)
        return None
    qid, label, cl, sites, how = best
    out: dict[str, Any] = {"qid": qid, "label": label, "websites": [s for s in sites if s], "matched_by": how}
    emp = [v for v in vals(cl, "P1128") if isinstance(v, dict) and v.get("amount")]
    if emp:
        try:
            out["employees"] = int(float(emp[-1]["amount"]))
        except ValueError:
            pass
    inc = [v for v in vals(cl, "P571") if isinstance(v, dict) and v.get("time")]
    if inc:
        out["founded"] = inc[0]["time"].lstrip("+")[:4]
    res.ev("Wikidata", "positive" if how.startswith("official") else "neutral",
           f"{label} ({how})" + (f"; about {out['employees']:,} employees" if out.get("employees") else "")
           + (f"; founded {out['founded']}" if out.get("founded") else "") + ".",
           f"https://www.wikidata.org/wiki/{qid}")
    return out


def domain_age(http: Http, domain: str, res: Research) -> int | None:
    if domain.endswith(".de"):
        res.ev("Domain age", "unavailable", "DENIC does not publish registration dates for .de domains.", None)
        return None
    try:
        data = http.json(RDAP + domain)
    except SourceError as e:
        res.ev("Domain age", "unavailable", f"RDAP lookup failed: {e}", None)
        return None
    reg = next((ev.get("eventDate") for ev in data.get("events", []) if ev.get("eventAction") == "registration"), None)
    dt = parse_dt(reg) if reg else None
    if not dt:
        res.ev("Domain age", "unavailable", "The registry does not publish a registration date.", RDAP + domain)
        return None
    days = (utcnow() - dt).days
    years = days / 365.25
    res.ev("Domain age", "positive" if days >= 730 else "neutral" if days >= 365 else "negative",
           f"{domain} registered {dt.date().isoformat()} ({years:.1f} years ago).", RDAP + domain)
    return days


def research_company(name: str, *, website: str | None, jobs: list[dict[str, Any]],
                     wikimedia_contact: str | None = None, should_stop=lambda: False) -> Research:
    """jobs: [{title, url, apply_url, description, location, sources:[{key, kind}]}]"""
    res = Research()
    if norm_company(name) in ("", "unknown company"):
        res.ev("Company", "negative", "The vacancy does not name an employer; nothing can be verified.", None)
        return res
    city_hint = next((j.get("location") for j in jobs if j.get("location")), None)

    # where the vacancies came from
    kinds = {s["kind"] for j in jobs for s in j.get("sources", [])}
    if kinds & {"greenhouse", "lever", "ashby", "smartrecruiters", "recruitee"}:
        res.signals["own_ats_board"] = True
        res.ev("Vacancy source", "positive", "Published on the company's own applicant-tracking board (added by you).", None)
    if "bundesagentur" in kinds:
        res.ev("Vacancy source", "neutral", "Listed on the Bundesagentur für Arbeit job portal (employers register "
               "there, but listings are not individually vetted).", "https://www.arbeitsagentur.de/jobsuche/")

    # candidate websites: user-set > apply/listing links > e-mail domains
    cands: list[tuple[str, str]] = []
    if website:
        cands.append((website, "user"))
    for j in jobs:
        for u in (j.get("apply_url"), j.get("url")):
            d = registrable_domain(u)
            if d and (not is_job_platform(d) or domain_matches_name(d, name)):
                cands.append((f"https://{urlsplit(u).netloc}", "apply_url"))
        for e in emails_in(j.get("description", "")):
            d = registrable_domain(e)
            if d and d not in FREEMAIL and not is_job_platform(d):
                cands.append((f"https://{d}", "email"))
    seen: set[str] = set()
    cands = [(u, s) for u, s in cands if not (registrable_domain(u) in seen or seen.add(registrable_domain(u)))]

    api = Http(1.0, should_stop=should_stop)
    pages = Http(3.0, should_stop=should_stop, page_mode=True)
    try:
        site: dict[str, Any] | None = None
        for u, src in cands[:3]:
            if should_stop():
                break
            d = registrable_domain(u) or ""
            if src != "user" and not domain_matches_name(d, name):
                # only accept a non-obvious domain if its legal notice names the company
                w = check_website(pages, u, name, res)
                if w.get("ok") and (w.get("legal") or {}).get("name_found"):
                    site, site_src = w, src
                    break
                continue
            w = check_website(pages, u, name, res)
            if w.get("ok"):
                site, site_src = w, src
                break
        if site is None and not cands:
            res.ev("Website", "neutral", "No company website found in the vacancy data.", None)

        legal = (site or {}).get("legal") or {}
        gle = gleif_lookup(api, name, legal.get("register_number"), legal.get("register_court") or city_hint, res)

        wd = None
        if wikimedia_contact:
            wapi = Http(1.0, should_stop=should_stop,
                        user_agent=f"JobHunterAI/0.5 (personal job-search tool; contact: {wikimedia_contact}) "
                                   f"httpx/{httpx.__version__}")
            try:
                wd = wikidata_lookup(wapi, name, (site or {}).get("domain"), res)
            finally:
                res.requests += wapi.requests
                wapi.close()
            if site is None and wd and wd["websites"]:
                w = check_website(pages, "https://" + wd["websites"][0], name, res)
                if w.get("ok"):
                    site, site_src = w, "wikidata"
                    legal = site.get("legal") or {}
        else:
            res.ev("Wikidata", "unavailable", "Skipped: Wikimedia requires a contact address in the User-Agent. "
                   "Add one under Settings to enable this lookup.", None)

        age = None
        if site and site.get("domain"):
            age = domain_age(api, site["domain"], res)
    finally:
        res.requests += api.requests + pages.requests
        api.close()
        pages.close()

    # ---- facts
    f = res.facts
    if site:
        f.update(website=site["final_url"], website_source=site_src, domain=site["domain"], linkedin_url=site.get("linkedin"))
        if site.get("linkedin"):
            res.ev("LinkedIn", "neutral", "The official website links to a LinkedIn company page (not opened - "
                   "LinkedIn offers no permitted automated access; check it yourself).", site["linkedin"])
    if legal:
        f.update(register_number=legal.get("register_number"), register_court=legal.get("register_court"),
                 vat_id=legal.get("vat_id"))
    if gle:
        f.update(legal_name=gle["legal_name"], lei=gle["lei"], city=gle["city"], country=gle["country"])
        if not f.get("register_number") and gle.get("registered_as"):
            f["register_number"] = gle["registered_as"]
    if wd:
        f.update(wikidata_id=wd["qid"], employees=wd.get("employees"), founded=wd.get("founded"))

    # ---- signals + company-level flags
    s = res.signals
    s["website_ok"] = bool(site)
    s["https"] = bool(site and site.get("https"))
    s["legal_named"] = bool(legal.get("name_found"))
    s["legal_ids"] = bool(legal.get("register_number") or legal.get("vat_id"))
    s["gleif"] = bool(gle)
    s["gleif_active"] = bool(gle and gle["entity_status"] == "ACTIVE")
    s["gleif_by_register"] = bool(gle and gle.get("matched_by", "").startswith("register"))
    s["register_consistent"] = bool(gle and legal.get("register_number") and gle.get("registered_as") and
                                    legal["register_number"].split()[:2] == gle["registered_as"].split()[:2])
    s["wikidata_domain"] = bool(wd and wd["matched_by"].startswith("official"))
    s["domain_age_days"] = age
    if gle and gle["entity_status"] != "ACTIVE":
        res.flag("entity_inactive", "major", "Registered entity is not active",
                 f"GLEIF lists {gle['legal_name']} as {gle['entity_status']}.")
    if age is not None and age < 90:
        res.flag("young_domain", "major", "Website domain is only weeks old",
                 f"{site['domain']} was registered {age} days ago. Fraudsters often use fresh lookalike domains.")
    elif age is not None and age < 365:
        res.flag("young_domain", "minor", "Website domain is less than a year old", f"Registered {age} days ago.")
    if site and not site.get("https"):
        res.flag("no_https", "minor", "Website has no HTTPS", "Do not send documents through this site.")
    if site and site.get("domain", "").endswith(".de") and not legal:
        res.flag("no_legal_notice", "minor", "No legal notice (Impressum)",
                 "German commercial websites must name the company behind them.")
    if legal and not legal.get("name_found"):
        res.flag("legal_notice_other_name", "minor", "Legal notice names a different company",
                 "Could be a parent company or a different operator - check the relationship.")
    if not site and s.get("site_failed"):
        res.flag("website_unreachable", "minor", "Company website did not respond",
                 "The website linked from the vacancy is down or does not exist.")
    return res


LEVELS = ["verified", "appears_legitimate", "needs_verification", "suspicious", "high_risk"]
LEVEL_LABEL = {"verified": "Verified", "appears_legitimate": "Appears legitimate",
               "needs_verification": "Needs further verification", "suspicious": "Suspicious", "high_risk": "High risk"}


def worse(a: str | None, b: str | None) -> str | None:
    if a is None or b is None:
        return a or b
    return a if LEVELS.index(a) >= LEVELS.index(b) else b


def assess(signals: dict[str, Any], flags: list[dict[str, Any]], manual: dict[str, Any]) -> tuple[str, list[str]]:
    """Company trust level + plain-language reasons. Order: high risk > suspicious > verified > ..."""
    reasons: list[str] = []
    crit = [f for f in flags if f["severity"] == "critical"]
    major = [f for f in flags if f["severity"] == "major"]
    if manual.get("reported_scam"):
        return "high_risk", ["You marked this company as fraudulent."]
    if crit:
        return "high_risk", [f["title"] for f in crit]
    if major:
        return "suspicious", [f["title"] for f in major]
    registry = bool(signals.get("gleif_active")) or bool(manual.get("register_confirmed"))
    identity_site = signals.get("website_ok") and (signals.get("legal_named") or signals.get("wikidata_domain"))
    # the register entry must be tied to the website (same register number, or the notice names the company)
    tied = signals.get("gleif_by_register") or signals.get("register_consistent") or signals.get("legal_named") \
        or bool(manual.get("register_confirmed"))
    if registry and identity_site and tied:
        reasons.append("Official register entry confirmed" + (" by you" if manual.get("register_confirmed")
                                                               and not signals.get("gleif_active") else " (GLEIF)"))
        reasons.append("Company website and legal notice match")
        return "verified", reasons
    if registry:
        reasons.append("Official register entry confirmed, but no matching website was found")
        return "appears_legitimate", reasons
    if identity_site and (signals.get("legal_ids") or signals.get("wikidata_domain")):
        reasons.append("Website online with a legal notice naming the company"
                       + (" and its register/VAT number" if signals.get("legal_ids") else ""))
        if signals.get("wikidata_domain"):
            reasons.append("Wikidata lists this website as the company's official site")
        return "appears_legitimate", reasons
    if signals.get("own_ats_board") and signals.get("website_ok"):
        return "appears_legitimate", ["Vacancy is on the company's own job board and its website is online"]
    if not signals.get("website_ok"):
        reasons.append("No company website could be confirmed")
    elif not signals.get("legal_named"):
        reasons.append("Website found, but its legal notice does not identify the company")
    else:
        reasons.append("Legal notice found but without register or VAT number")
    if not signals.get("gleif"):
        reasons.append("No official register record found automatically - check the Handelsregister yourself")
    return "needs_verification", reasons


def summarize(name: str, facts: dict[str, Any], level: str, reasons: list[str], flags: list[dict],
              n_jobs: int, researched_at: datetime | None) -> str:
    """Plain summary built only from stored findings (no model, nothing invented)."""
    parts = [f"{facts.get('legal_name') or name}: {LEVEL_LABEL[level].lower()}."]
    if facts.get("website"):
        parts.append(f"Website {facts['domain'] or facts['website']}.")
    ids = [x for x in (facts.get("register_number") and f"register {facts['register_number']}"
                       + (f" (Amtsgericht {facts['register_court']})" if facts.get("register_court") else ""),
                       facts.get("vat_id") and f"VAT ID {facts['vat_id']}",
                       facts.get("lei") and f"LEI {facts['lei']}") if x]
    if ids:
        parts.append("Identifiers: " + ", ".join(ids) + ".")
    if facts.get("city"):
        parts.append(f"Registered in {facts['city']}{' (' + facts['country'] + ')' if facts.get('country') else ''}.")
    if facts.get("employees") or facts.get("founded"):
        parts.append("Wikidata: " + ", ".join(x for x in (facts.get("employees") and f"~{facts['employees']:,} employees",
                                                           facts.get("founded") and f"founded {facts['founded']}") if x) + ".")
    if reasons:
        parts.append("Why: " + "; ".join(reasons) + ".")
    warn = [f["title"] for f in flags if f["severity"] in ("critical", "major", "minor")]
    if warn:
        parts.append("Warnings: " + "; ".join(warn) + ".")
    parts.append(f"{n_jobs} vacanc{'y' if n_jobs == 1 else 'ies'} in JobHunter.")
    return " ".join(parts)
