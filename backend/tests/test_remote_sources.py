"""Remotive and Himalayas plugins: only jobs open to candidates in Pakistan are kept; no real network."""
from app.services.sources.base import SearchQuery
from app.services.sources.remote import HimalayasPlugin, RemotivePlugin, open_to


class FakeHttp:
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def json(self, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        return self.replies(url, params or {})


def test_open_to_pakistan():
    assert open_to("Worldwide") and open_to("") and open_to(None) and open_to("APAC, EMEA") and open_to("Pakistan")
    assert not open_to("USA only") and not open_to("Germany")


def test_remotive_filters_location_and_keywords_and_caches():
    RemotivePlugin._cache = None
    jobs = [
        {"id": 1, "title": "Python Developer", "company_name": "A", "url": "https://remotive.com/remote-jobs/dev/python-1",
         "candidate_required_location": "Worldwide", "description": "<p>Build APIs</p>", "publication_date": "2026-12-10T10:00:00"},
        {"id": 2, "title": "Python Developer", "company_name": "B", "url": "https://remotive.com/remote-jobs/dev/python-2",
         "candidate_required_location": "USA Only", "description": "x"},
        {"id": 3, "title": "Sales Manager", "company_name": "C", "url": "https://remotive.com/x-3",
         "candidate_required_location": "Worldwide", "description": "x"},
    ]
    http = FakeHttp(lambda u, p: {"jobs": jobs})
    p = RemotivePlugin()
    r = p.search(http, {}, SearchQuery(keywords=["python developer"]), {})
    assert [x.external_id for x in r.listings] == ["1"]
    li = r.listings[0]
    assert li.url.startswith("https://remotive.com/") and li.remote == "remote" and li.raw["source_credit"] == "Remotive"
    p.search(http, {}, SearchQuery(keywords=["python"]), {})
    assert len(http.calls) == 1  # feed cached: Remotive asks for at most ~4 requests a day


def test_himalayas_asks_for_pakistan_and_drops_other_country_restrictions():
    def replies(url, params):
        if params.get("page") == 1:
            return {"jobs": [
                {"guid": "https://himalayas.app/companies/a/jobs/dev", "title": "Backend Engineer", "companyName": "A",
                 "applicationLink": "https://a.example/apply", "locationRestrictions": [], "pubDate": 1797500000,
                 "minSalary": 30000, "maxSalary": 50000, "currency": "USD", "employmentType": "Full Time"},
                {"guid": "https://himalayas.app/companies/b/jobs/dev", "title": "Backend Engineer", "companyName": "B",
                 "locationRestrictions": ["United States"]},
                {"guid": "https://himalayas.app/companies/c/jobs/dev", "title": "Backend Engineer", "companyName": "C",
                 "locationRestrictions": [{"name": "Pakistan"}]},
            ]}
        return {"jobs": []}
    http = FakeHttp(replies)
    r = HimalayasPlugin().search(http, {"country": "PK"}, SearchQuery(keywords=["backend engineer"]), {})
    assert {x.company for x in r.listings} == {"A", "C"}
    a = next(x for x in r.listings if x.company == "A")
    assert a.apply_url == "https://a.example/apply" and a.url.startswith("https://himalayas.app/")
    assert "USD" in a.salary and a.location == "Remote (worldwide)"
    assert http.calls[0] == ("https://himalayas.app/jobs/api/search",
                             {"country": "PK", "sort": "recent", "page": 1, "q": "backend engineer"})


def test_german_sources_start_off_pakistan_sources_on():
    from app.services.sources import BUILTIN_SOURCES
    on = {k: en for k, _kind, _n, en, _c in BUILTIN_SOURCES}
    assert on["remotive"] and on["himalayas"] and not on["bundesagentur"] and not on["arbeitnow"]


def test_long_country_lists_are_shortened():
    from app.services.sources.remote import _where
    assert _where([]) == "Remote (worldwide)" and _where(["Pakistan"]) == "Remote (Pakistan)"
    assert _where(["India", "Pakistan", "Nepal", "Bhutan", "Fiji"]) == "Remote (5 countries incl. Pakistan)"


def test_job_board_links_are_not_automated():
    from types import SimpleNamespace

    import pytest

    from app.services import applications as A
    job = SimpleNamespace(apply_url="https://himalayas.app/companies/x/jobs/y?utm_source=api",
                          url="https://himalayas.app/companies/x/jobs/y", description="", title="t", company="c")
    assert A.suggest(job)["method"] == "marketplace_manual"
    with pytest.raises(ValueError, match="job board"):
        A.check_target("employer_form", "https://remotive.com/remote-jobs/sales/x-1")


def test_migration_shortens_stored_long_locations():
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location(
        "m6", pathlib.Path(__file__).parents[1] / "migrations/versions/0006_shorten_remote_locations.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.short("Remote (Fiji, India, Nepal, Pakistan, Tonga)") == "Remote (5 countries incl. Pakistan)"
    assert m.short("Remote (Pakistan)") is None and m.short("Lahore") is None


def test_employer_page_set_on_job_board_vacancy_enables_form_filling(client):
    from types import SimpleNamespace

    from app.services import applications as A
    j = client.post("/api/jobs", json={"title": "Sales Development Representative", "company": "Boardco",
                                       "url": "https://himalayas.app/companies/boardco/jobs/sdr",
                                       "apply_url": "https://himalayas.app/companies/boardco/jobs/sdr?utm_source=api"}).json()
    r = client.patch(f"/api/jobs/{j['id']}", json={"apply_url": "https://jobs.lever.co/boardco/123/apply"})
    assert r.status_code == 200 and r.json()["apply_url"] == "https://jobs.lever.co/boardco/123/apply"
    assert client.patch(f"/api/jobs/{j['id']}", json={"apply_url": "javascript:alert(1)"}).status_code == 422
    job = SimpleNamespace(apply_url=r.json()["apply_url"], url=j["url"], description="", title="t", company="c")
    assert A.suggest(job)["method"] == "employer_form"
