"""Phase 4: job sources, compliance behaviour, de-duplication, freshness, matching, alert import, API."""
import base64
import json
from datetime import timedelta

import httpx
import pytest

import app.services.sources.base as srcbase
from app.db import session_scope, utcnow
from app.models import Job, JobListing, JobSource, ProfileItem, SearchProfile, Task
from app.services.discovery import (DedupeIndex, fingerprint, freshness, mark_absent, norm_company, norm_title,
                                    upsert_listing, url_norm)
from app.services.matching import score_job
from app.services.sources import PLUGINS
from app.services.sources.alerts import detect_marketplace, parse_alert
from app.services.sources.base import Http, Listing, SearchQuery, SourceBlocked, SourceError
from tests.conftest import wait_for

D = lambda days: (utcnow() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731

JD_EN = """We are hiring a Backend Engineer to build our logistics platform.

Your tasks
- Build REST APIs in Python and FastAPI
- Own PostgreSQL schemas

Requirements
- 3+ years of experience with Python
- FastAPI, PostgreSQL, Docker

Nice to have
- Kubernetes
"""

JD_DE = """Wir suchen eine/n Backend Entwickler/in für unser Team in Berlin.

Ihre Aufgaben
- Entwicklung von REST APIs mit Python und FastAPI
- Betrieb von PostgreSQL Datenbanken

Ihr Profil
- Mindestens 3 Jahre Erfahrung mit Python
- Sehr gute Deutschkenntnisse
"""


# ---------------------------------------------------------------- mock network
class Net:
    def __init__(self):
        self.calls: list[str] = []
        self.routes: dict[str, object] = {}

    def route(self, prefix, resp):
        self.routes[prefix] = resp

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(url)
        for prefix in sorted(self.routes, key=len, reverse=True):
            if url.startswith(prefix):
                r = self.routes[prefix]
                r = r(request) if callable(r) else r
                if isinstance(r, httpx.Response):
                    return r
                return httpx.Response(200, json=r)
        return httpx.Response(404, text="not mocked")


@pytest.fixture
def net(monkeypatch):
    n = Net()
    monkeypatch.setattr(srcbase, "transport_override", httpx.MockTransport(n))
    return n


BA = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"


def ba_routes(net, refs):
    net.route(f"{BA}/pc/v6/jobs", {"ergebnisliste": [
        {"referenznummer": r, "stellenangebotsTitel": t, "firma": f,
         "stellenlokationen": [{"adresse": {"ort": "Berlin", "region": "BERLIN"}}],
         "datumErsteVeroeffentlichung": D(age)[:10], "arbeitszeitVollzeit": True} for r, t, f, age in refs],
        "maxErgebnisse": len(refs)})
    for r, *_ in refs:
        net.route(f"{BA}/pc/v4/jobdetails/{base64.b64encode(r.encode()).decode()}",
                  {"stellenangebotsBeschreibung": JD_EN, "externeUrl": f"https://careers.example.test/{r}"})


# ---------------------------------------------------------------- plugins & compliance
def test_ba_plugin_search_and_details(net):
    ba_routes(net, [("10000-1-S", "Backend Engineer (m/w/d)", "Acme Logistics GmbH", 2)])
    p = PLUGINS["bundesagentur"]
    with Http(0) as h:
        res = p.search(h, {"pages": "1"}, SearchQuery(keywords=["Backend"], locations=["Berlin"]), {})
        li = res.listings[0]
        assert li.title == "Backend Engineer (m/w/d)" and li.location == "Berlin, BERLIN"
        assert not li.description_complete and li.url.endswith("/jobdetail/10000-1-S")
        p.fetch_details(h, {}, li)
    assert li.description_complete and "FastAPI" in li.description and li.apply_url.endswith("10000-1-S")
    q = httpx.URL(next(c for c in net.calls if "/pc/v6/jobs" in c)).params
    assert q["was"] == "Backend" and q["wo"] == "Berlin" and q["umkreis"] == "30"


def test_board_plugins_parse(net):
    net.route("https://boards-api.greenhouse.io/v1/boards/acme/jobs", {"jobs": [
        {"id": 11, "title": "Backend Engineer ", "absolute_url": "https://boards.greenhouse.io/acme/jobs/11",
         "location": {"name": "Berlin"}, "content": "&lt;p&gt;Build &lt;b&gt;FastAPI&lt;/b&gt; services&lt;/p&gt;",
         "first_published": D(1), "company_name": "Acme"},
        {"id": 12, "title": "Office Manager", "location": {"name": "Berlin"}, "content": "", "updated_at": D(1)}]})
    net.route("https://api.lever.co/v0/postings/acme", [
        {"id": "a-1", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acme/a-1",
         "categories": {"location": "Remote", "commitment": "Full-time"}, "workplaceType": "remote",
         "descriptionPlain": "Intro", "lists": [{"text": "Requirements", "content": "<li>Python</li>"}],
         "createdAt": 1765000000000}])
    net.route("https://api.ashbyhq.com/posting-api/job-board/acme", {"jobs": [
        {"id": "x", "title": "Backend Engineer", "location": "Berlin", "isRemote": False, "workplaceType": "Hybrid",
         "jobUrl": "https://jobs.ashbyhq.com/acme/x", "descriptionPlain": "Python", "publishedAt": D(3), "isListed": True},
        {"id": "hidden", "title": "Backend Engineer", "isListed": False}]})
    q = SearchQuery(keywords=["backend engineer"])
    with Http(0) as h:
        gh = PLUGINS["greenhouse"].search(h, {"board": "acme"}, q, {})
        lv = PLUGINS["lever"].search(h, {"site": "acme"}, q, {})
        ab = PLUGINS["ashby"].search(h, {"board": "acme"}, q, {})
    assert [x.title for x in gh.listings] == ["Backend Engineer "] and gh.all_ids == {"11", "12"}
    assert gh.listings[0].description == "Build FastAPI services" and gh.complete_list
    assert lv.listings[0].remote == "remote" and "- Python" in lv.listings[0].description
    assert ab.listings[0].remote == "hybrid" and ab.all_ids == {"x"}


def test_http_never_circumvents_blocks(net):
    net.route("https://blocked.example.test/api", httpx.Response(403, text="Forbidden"))
    net.route("https://captcha.example.test/api", httpx.Response(200, headers={"content-type": "text/html"},
                                                                  text="<html>Please solve the CAPTCHA</html>"))
    state = {"n": 0}

    def flaky(_req):
        state["n"] += 1
        return httpx.Response(429, headers={"retry-after": "1"}) if state["n"] == 1 else httpx.Response(200, json={"ok": 1})
    net.route("https://slow.example.test/api", flaky)
    with Http(0) as h:
        with pytest.raises(SourceBlocked):
            h.get("https://blocked.example.test/api")
        assert sum("blocked.example" in c for c in net.calls) == 1  # no retry on 403
        with pytest.raises(SourceBlocked):
            h.get("https://captcha.example.test/api")
        assert h.json("https://slow.example.test/api") == {"ok": 1}  # 429 honoured, then retried


def test_feed_respects_robots(net):
    rss = """<?xml version="1.0"?><rss><channel>
      <item><title>Python Developer at Feedco</title><link>https://feed.example.test/j/1</link>
      <guid>j1</guid><description>&lt;p&gt;Python, FastAPI&lt;/p&gt;</description><pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate></item>
    </channel></rss>"""
    net.route("https://feed.example.test/robots.txt", httpx.Response(200, text="User-agent: *\nDisallow: /private\n"))
    net.route("https://feed.example.test/jobs.rss", httpx.Response(200, text=rss))
    p = PLUGINS["feed"]
    with Http(0) as h:
        res = p.search(h, {"url": "https://feed.example.test/jobs.rss"}, SearchQuery(keywords=["python"]), {})
        assert res.listings[0].company == "Feedco" and res.listings[0].title == "Python Developer"
        with pytest.raises(SourceBlocked):
            p.search(h, {"url": "https://feed.example.test/private/jobs.rss"}, SearchQuery(), {})


# ---------------------------------------------------------------- normalisation & de-duplication
def test_normalisation():
    assert norm_title("Backend Engineer (m/w/d)") == norm_title("Backend Engineer (f/m/x)") == "backend engineer"
    assert norm_company("Acme Logistics GmbH") == norm_company("ACME Logistics") == "acme logistics"
    assert norm_company("via Futuri GmbH") == "futuri"
    assert url_norm("https://www.Indeed.de/viewjob?jk=abc123&from=mail&utm=x") == "indeed.de/viewjob?jk=abc123"
    assert fingerprint("Acme GmbH", "Dev (m/w/d)") == fingerprint("ACME", "Dev")


def _src(s, key):
    return s.query(JobSource).filter_by(key=key).one()


def test_cross_marketplace_dedupe_and_expiry(client):
    with session_scope() as s:
        ix = DedupeIndex.build(s)
        ba, an = _src(s, "bundesagentur"), _src(s, "arbeitnow")
        a = Listing("D-1", "Platform Engineer (m/w/d)", "Dedupe Corp GmbH", url="https://ba.example.test/D-1",
                    location="Hamburg", description=JD_EN, posted_at=utcnow())
        b = Listing("slug-d1", "Platform Engineer", "DEDUPE CORP", url="https://arbeitnow.example.test/slug-d1",
                    location="Hamburg, Germany", description=JD_EN + "\nApply now.", posted_at=utcnow())
        c = Listing("D-2", "Platform Engineer", "Dedupe Corp GmbH", url="https://ba.example.test/D-2",
                    location="München", description=JD_EN)
        o1, j1 = upsert_listing(s, ba, a, ix)
        o2, j2 = upsert_listing(s, an, b, ix)
        o3, j3 = upsert_listing(s, ba, c, ix)
        o4, j4 = upsert_listing(s, ba, a, ix)  # seen again
        assert (o1, o2, o3, o4) == ("new", "duplicate", "new", "updated")
        assert j1.id == j2.id == j4.id and j3.id != j1.id  # other city = other vacancy
        reason = s.query(JobListing).filter_by(external_id="slug-d1").one().duplicate_reason
        assert reason == "same company + title + location"
        # the BA "board" no longer lists D-1, arbeitnow still does -> still active
        mark_absent(s, ba, {"D-2"})
        assert s.get(Job, j1.id).status == "active"
        mark_absent(s, an, set())  # gone everywhere -> expired
        assert s.get(Job, j1.id).status == "expired" and s.get(Job, j3.id).status == "active"
        upsert_listing(s, an, b, ix)  # re-listed -> active again
        assert s.get(Job, j1.id).status == "active"


def test_freshness_buckets():
    now = utcnow()
    mk = lambda d: Job(posted_at=now - timedelta(days=d), created_at=now, status="active")  # noqa: E731
    assert [freshness(mk(d), now) for d in (1, 10, 20, 45)] == ["new", "fresh", "aging", "stale"]
    assert freshness(Job(status="expired", created_at=now), now) == "expired"


# ---------------------------------------------------------------- matching
VP_ITEMS = [
    ("personal", {"field": "name", "value": "Kim Discovery"}),
    ("experience", {"employer": "Old Co", "title": "Backend Engineer", "start": "2020-01", "end": None,
                    "technologies": ["Python", "FastAPI", "PostgreSQL"]}),
    ("skill", {"name": "Docker"}),
    ("language", {"name": "English", "proficiency": "C1"}),
]


@pytest.fixture(scope="module")
def verified(client):
    ids = []
    with session_scope() as s:
        for cat, data in VP_ITEMS:
            it = ProfileItem(category=cat, data=data, status="verified", origin="user", confidence=1)
            s.add(it)
            s.flush()
            ids.append(it.id)
    yield
    with session_scope() as s:
        for i in ids:
            s.query(ProfileItem).filter_by(id=i).delete()


def _vp():
    from app.services.profile import verified_profile

    with session_scope() as s:
        return verified_profile(s)


def test_match_score_is_explained(verified):
    sp = SearchProfile(id=1, name="x", keywords=["Backend Engineer"], locations=["Berlin"], remote="any",
                       exclude_keywords=["Werkstudent"], min_score=60)
    en = Job(title="Senior Backend Engineer", company="A", location="Berlin", description=JD_EN, status="active")
    de = Job(title="Backend Entwickler (m/w/d)", company="B", location="Berlin", description=JD_DE, status="active")
    ex = Job(title="Werkstudent Backend", company="C", location="Berlin", description=JD_EN, status="active")
    s_en, r_en = score_job(en, _vp(), sp)
    s_de, r_de = score_job(de, _vp(), sp)
    s_ex, r_ex = score_job(ex, _vp(), sp)
    assert s_en >= 80 and {c["key"] for c in r_en["components"]} == {"skills", "title", "experience", "location", "language"}
    assert set(r_en["matched_required"]) >= {"Python", "FastAPI", "PostgreSQL", "Docker"}
    assert "Kubernetes" in r_en["missing_preferred"]
    lang = next(c for c in r_de["components"] if c["key"] == "language")
    assert lang["score"] <= 0.1 and "German not in your verified profile" in lang["detail"] and s_de < s_en
    assert s_ex == 0 and r_ex["excluded_by"] == ["Werkstudent"]
    assert abs(sum(c["points"] for c in r_en["components"]) - s_en) <= 1


def test_match_requires_verified_profile():
    with session_scope() as s:
        saved = [(i.id, i.status) for i in s.query(ProfileItem)]
        for i in s.query(ProfileItem):
            i.status = "proposed"
    try:
        sc, rep = score_job(Job(title="Dev", company="X", description=JD_EN, status="active"), _vp(), None)
        assert sc is None and "Verify" in rep["note"]
    finally:
        with session_scope() as s:
            for iid, st in saved:
                s.get(ProfileItem, iid).status = st


# ---------------------------------------------------------------- alert emails
ALERT = b"""From: LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>
To: me@example.test
Subject: 2 new jobs for Backend Engineer
MIME-Version: 1.0
Content-Type: text/html; charset=utf-8

<html><body>
<table><tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc&refId=x">Backend Engineer</a>
<p>Alertco GmbH \xc2\xb7 Berlin, Germany</p></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=dup">View job</a></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4099999999/">Python Developer</a>
<p>Snake Systems</p><p>Munich</p></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/psettings/email-unsubscribe">Unsubscribe</a></td></tr>
</table></body></html>
"""


def test_alert_parsing_and_marketplace_detection():
    r = parse_alert(ALERT)
    assert r["marketplace"] == "linkedin" and "Backend Engineer" in r["subject"]
    by = {li.external_id: li for li in r["listings"]}
    assert set(by) == {"4012345678", "4099999999"}
    assert by["4012345678"].url == "https://www.linkedin.com/jobs/view/4012345678/"  # tracking stripped
    assert by["4012345678"].company == "Alertco GmbH" and by["4012345678"].location == "Berlin, Germany"
    assert by["4099999999"].company == "Snake Systems" and by["4099999999"].location == "Munich"
    assert not by["4012345678"].description_complete
    m, ext, url = detect_marketplace("https://de.indeed.com/rc/clk?jk=1a2b3c4d5e6f7a8b&from=ja")
    assert (m.key, ext, url) == ("indeed", "1a2b3c4d5e6f7a8b", "https://de.indeed.com/viewjob?jk=1a2b3c4d5e6f7a8b")
    m, ext, _ = detect_marketplace("https://www.stepstone.de/stellenangebote--Backend-Dev-Berlin-Acme--12345678-inline.html?x=1")
    assert (m.key, ext) == ("stepstone", "12345678")
    m, ext, url = detect_marketplace("https://pk.indeed.com/viewjob?jk=0a1b2c3d4e5f6a7b&from=ja")
    assert (m.key, ext, url) == ("indeed", "0a1b2c3d4e5f6a7b", "https://pk.indeed.com/viewjob?jk=0a1b2c3d4e5f6a7b")
    m, ext, url = detect_marketplace("https://us.mustakbil.com/jobs/job/1439326?utm_source=mail")
    assert (m.key, ext, url) == ("mustakbil", "1439326", "https://www.mustakbil.com/jobs/job/1439326")
    m, ext, url = detect_marketplace("https://www.rozee.pk/acme-software-engineer-lahore-jobs-1234567?utm=x")
    assert (m.key, ext, url) == ("rozee", "1234567", "https://www.rozee.pk/acme-software-engineer-lahore-jobs-1234567")
    m, ext, url = detect_marketplace("https://www.bayt.com/en/pakistan/jobs/backend-developer-5012345/?x=1")
    assert (m.key, ext, url) == ("bayt", "5012345", "https://www.bayt.com/en/pakistan/jobs/backend-developer-5012345/")


# ---------------------------------------------------------------- end-to-end through the API & engine
def _wait(client, tid, timeout=30):
    return wait_for(lambda: next((t for t in client.get("/api/tasks?limit=300").json()
                                  if t["id"] == tid and t["status"] in ("completed", "failed")), None), timeout=timeout)


def test_discovery_end_to_end(client, net, verified, engine_stopped):
    srcs = {s["key"]: s for s in client.get("/api/sources").json()}
    assert {"bundesagentur", "arbeitnow", "adzuna", "linkedin", "indeed", "stepstone", "xing", "wellfound", "rozee", "mustakbil", "bayt"} <= set(srcs)
    assert srcs["linkedin"]["plugin"]["access"] == "import_only" and not srcs["linkedin"]["plugin"]["can_search"]
    assert not srcs["adzuna"]["enabled"]
    assert not srcs["bundesagentur"]["enabled"] and srcs["remotive"]["enabled"]  # Pakistan first; Germany later
    for k in ("bundesagentur", "arbeitnow"):  # this test exercises the German sources: switch them on
        assert client.patch(f"/api/sources/{srcs[k]['id']}", json={"enabled": True}).status_code == 200

    # a company board the user adds; plus a broken one to prove isolation
    gh = client.post("/api/sources", json={"kind": "greenhouse", "name": "E2E Corp", "config": {"board": "e2ecorp"}}).json()
    bad = client.post("/api/sources", json={"kind": "ashby", "name": "Blocked Inc", "config": {"board": "blockedinc"}}).json()
    assert client.post("/api/sources", json={"kind": "greenhouse", "name": "Bad", "config": {"board": "bad board!"}}).status_code == 400
    assert client.post("/api/sources", json={"kind": "bundesagentur", "name": "Dup BA", "config": {}}).status_code == 400

    ba_routes(net, [("E2E-1", "Backend Engineer (m/w/d)", "E2E Corp GmbH", 1),
                    ("E2E-OLD", "Backend Engineer", "Ancient AG", 90)])
    net.route("https://www.arbeitnow.com/api/job-board-api", {"data": [
        {"slug": "e2e-backend", "title": "Backend Engineer", "company_name": "E2E Corp", "location": "Berlin",
         "url": "https://www.arbeitnow.com/jobs/e2e-backend", "description": f"<p>{JD_EN}</p>", "remote": False,
         "tags": ["python"], "job_types": ["full time"], "created_at": int(utcnow().timestamp()) - 3600}],
        "links": {"next": None}})
    net.route("https://boards-api.greenhouse.io/v1/boards/e2ecorp/jobs", {"jobs": [
        {"id": 501, "title": "Backend Engineer", "absolute_url": "https://boards.greenhouse.io/e2ecorp/jobs/501",
         "location": {"name": "Berlin"}, "content": JD_EN, "first_published": D(1), "company_name": "E2E Corp"},
        {"id": 502, "title": "Werkstudent Backend Engineer", "location": {"name": "Berlin"}, "content": JD_EN,
         "first_published": D(1)}]})
    net.route("https://api.ashbyhq.com/posting-api/job-board/blockedinc", httpx.Response(403, text="no"))

    prof = client.post("/api/search-profiles", json={
        "name": "Backend Berlin", "keywords": ["Backend Engineer"], "locations": ["Berlin"],
        "exclude_keywords": ["Werkstudent"], "max_age_days": 30, "min_score": 60,
        "source_keys": ["bundesagentur", "arbeitnow", gh["key"], bad["key"]]}).json()
    assert client.post("/api/search-profiles", json={"name": "empty", "keywords": []}).status_code == 400

    tid = client.post("/api/discovery/run", json={"profile_ids": [prof["id"]]}).json()["task_id"]
    client.post("/api/system/start")
    t = _wait(client, tid)
    assert t["status"] == "completed", t
    runs = {r["source"]: r for r in t["result"]["runs"]}
    assert runs[bad["key"]]["status"] == "blocked"                      # recorded, others continued
    assert runs["bundesagentur"]["filtered"] == 1                       # 90-day-old listing dropped
    assert runs[gh["key"]]["filtered"] == 1                             # Werkstudent excluded
    assert t["result"]["new_jobs"] == 1 and t["result"]["duplicates"] == 2  # one vacancy on three sources
    with session_scope() as s:  # employers of new vacancies are handed to company research
        assert s.query(Task).filter(Task.agent == "company_investigation",
                                    Task.idempotency_key == f"companies:after:{tid}").count() == 1
    assert not any("api.ashbyhq.com" in c and c.count("blockedinc") > 1 for c in net.calls)

    jobs = client.get("/api/jobs?q=E2E").json()["items"]
    assert len(jobs) == 1
    j = client.get(f"/api/jobs/{jobs[0]['id']}").json()
    assert {l["source"] for l in j["listings"]} == {"bundesagentur", "arbeitnow", gh["key"]}
    assert j["match_score"] >= 60 and "FastAPI" in j["description"]
    assert client.get("/api/jobs?recommended=true&q=E2E").json()["total"] == 1
    srcs = {s["key"]: s for s in client.get("/api/sources").json()}
    assert srcs[bad["key"]]["last_status"] == "blocked" and srcs[gh["key"]]["last_status"] == "ok"
    assert srcs[gh["key"]]["last_stats"]["requests"] == 1 and srcs[bad["key"]]["last_stats"]["requests"] == 1
    assert client.delete(f"/api/sources/{srcs[gh['key']]['id']}").status_code == 409   # has history
    assert client.get("/api/overview").json()["metrics"]["jobs_discovered"] >= 1

    # board drops the job -> greenhouse listing marked gone on next run, job still listed elsewhere
    net.route("https://boards-api.greenhouse.io/v1/boards/e2ecorp/jobs", {"jobs": []})
    tid = client.post("/api/discovery/run", json={"profile_ids": [prof["id"]], "source_keys": [gh["key"]]}).json()["task_id"]
    t = _wait(client, tid)
    assert t["result"]["runs"][0]["no_longer_listed"] == 1
    assert client.get(f"/api/jobs/{j['id']}").json()["status"] == "active"

    # freshness agent: BA says the vacancy is gone; arbeitnow cannot verify -> stays active
    net.route(f"{BA}/pc/v4/jobdetails/{base64.b64encode(b'E2E-1').decode()}", httpx.Response(404))
    tid = client.post("/api/jobs/maintenance/verify").json()["task_id"]
    t = _wait(client, tid)
    assert t["status"] == "completed" and t["result"]["gone"] >= 1
    assert client.get(f"/api/jobs/{j['id']}").json()["status"] == "active"
    client.post("/api/search-profiles", json={"name": "unused"} | {"keywords": ["x"], "enabled": False})


def test_alert_import_manual_import_and_resume_guard(client, verified, engine_stopped):
    r = client.post("/api/jobs/import-alert", files={"file": ("alert.eml", ALERT, "message/rfc822")}).json()
    assert r["marketplace"] == "linkedin" and r["new"] == 2
    jid = next(x["id"] for x in r["jobs"] if x["title"] == "Backend Engineer")
    j = client.get(f"/api/jobs/{jid}").json()
    assert j["needs_description"] and j["description"] == "" and j["match_report"]["confidence"].startswith("low")
    again = client.post("/api/jobs/import-alert", files={"file": ("alert.eml", ALERT, "message/rfc822")}).json()
    assert again["new"] == 0 and again["updated"] == 2  # idempotent
    assert client.post("/api/jobs/import-alert", files={"file": ("x.eml", b"Subject: hi\n\nno links", "message/rfc822")}).status_code == 422

    # a resume cannot be generated until the real description is pasted
    t = client.post("/api/resumes/generate", json={"job_id": jid, "template": "modern", "force_new_version": True}).json()
    client.post("/api/system/start")
    assert "no description yet" in _wait(client, t["task_id"])["error"]
    client.post("/api/system/stop")
    p = client.patch(f"/api/jobs/{jid}", json={"description": JD_EN}).json()
    assert not p["needs_description"] and p["match_report"]["confidence"] == "normal"
    assert client.patch(f"/api/jobs/{jid}", json={"description": JD_EN + " changed"}).status_code == 409  # original kept

    # pasting the same LinkedIn listing manually merges with the alert import
    m = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Alertco GmbH",
                                       "url": "https://www.linkedin.com/jobs/view/4012345678/?utm=1",
                                       "description": JD_EN}).json()
    assert m["id"] == jid and m["outcome"] == "updated"
    other = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Alertco", "location": "Berlin",
                                           "url": "https://alertco.example.test/careers/7", "description": JD_EN}).json()
    assert other["id"] == jid and other["outcome"] == "duplicate"
    assert client.patch(f"/api/jobs/{jid}", json={"status": "saved"}).json()["status"] == "saved"


def test_duplicate_agent_merges_existing_duplicates(client, engine_stopped):
    with session_scope() as s:
        a = Job(title="Data Analyst (w/m/d)", company="Merge Me GmbH", location="Köln", description=JD_EN,
                status="active", fingerprint="legacy-a")
        b = Job(title="Data Analyst", company="Merge Me", location="Köln", description=JD_EN, status="saved",
                fingerprint="legacy-b")
        s.add_all([a, b])
        s.flush()
        man = s.query(JobSource).filter_by(key="manual").one()
        s.add(JobListing(job_id=b.id, source_id=man.id, external_id="legacy-b", title=b.title, company=b.company))
        ids = (a.id, b.id)
    tid = client.post("/api/jobs/maintenance/dedupe").json()["task_id"]
    client.post("/api/system/start")
    t = _wait(client, tid)
    assert any(m["merged"] == ids[1] and m["into"] == ids[0] for m in t["result"]["merged"]), t
    with session_scope() as s:
        a, b = s.get(Job, ids[0]), s.get(Job, ids[1])
        assert b.status == "merged" and b.merged_into_id == a.id and a.status == "saved"
        assert s.query(JobListing).filter_by(external_id="legacy-b").one().job_id == a.id
    assert client.patch(f"/api/jobs/{ids[1]}", json={"status": "active"}).status_code == 409


def test_scheduler_counts_from_last_run_and_never_doubles(client, engine_stopped):
    from app.core.scheduler import tick

    pid = client.post("/api/search-profiles", json={"name": "Sched", "keywords": ["x"]}).json()["id"]
    client.put("/api/settings/prefs/schedule", json={"value": {"discovery_hours": 6, "freshness_hours": 0}})
    try:
        with session_scope() as s:  # a discovery finished 1 hour ago -> not due yet
            s.add(Task(agent="job_discovery", status="completed", payload={}, finished_at=utcnow() - timedelta(hours=1)))
        assert tick() == []
        with session_scope() as s:  # ...7 hours ago -> due, exactly once
            for t in s.query(Task).filter(Task.agent == "job_discovery", Task.status == "completed"):
                t.finished_at = utcnow() - timedelta(hours=7)
        assert tick() == ["job_discovery"] and tick() == []
        with session_scope() as s:
            assert s.query(Task).filter(Task.idempotency_key.like("sched:job_discovery:%")).count() == 1
            s.query(Task).filter(Task.idempotency_key.like("sched:%"), Task.status == "queued").update(
                {"status": "failed", "error": "test cleanup"}, synchronize_session=False)
    finally:
        client.put("/api/settings/prefs/schedule", json={"value": {"discovery_hours": 0, "freshness_hours": 0}})
        client.delete(f"/api/search-profiles/{pid}")
    assert tick() == []


def test_discovery_agents_never_run_concurrently(client, engine_stopped):
    from app.core.engine import engine

    with session_scope() as s:
        s.add(Task(agent="job_discovery", status="running", payload={}, idempotency_key="fake-running"))
    try:
        tid, _ = engine.enqueue("job_matching", {}, idempotency_key="excl-1")
        with session_scope() as s:  # only our task is queued
            s.query(Task).filter(Task.status == "queued", Task.id != tid).update({"status": "failed"}, synchronize_session=False)
        assert engine._claim_next() is None  # matching waits while discovery runs
        with session_scope() as s:
            s.query(Task).filter_by(idempotency_key="fake-running").update({"status": "failed"})
        assert engine._claim_next() == tid
    finally:
        with session_scope() as s:
            s.query(Task).filter(Task.idempotency_key.in_(["fake-running", "excl-1"])).update(
                {"status": "failed"}, synchronize_session=False)


def test_source_errors_are_isolated_but_not_hidden(net):
    net.route("https://www.arbeitnow.com/api/job-board-api", httpx.Response(500, text="oops"))
    with Http(0) as h, pytest.raises(SourceError):
        PLUGINS["arbeitnow"].search(h, {"pages": "1"}, SearchQuery(), {})
    with Http(0) as h, pytest.raises(Exception, match="Adzuna app id/key not set"):
        PLUGINS["adzuna"].search(h, {}, SearchQuery(keywords=["x"]), {})
    assert json.dumps(PLUGINS["import:linkedin"].describe())  # import-only plugin describes itself
