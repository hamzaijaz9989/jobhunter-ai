"""Find on LinkedIn: searches built from your search profiles; JobHunter only builds links, never visits them."""
from types import SimpleNamespace as N
from urllib.parse import parse_qs, urlparse

from app.services import linkedin_finder as lf


def _profile(**kw):
    base = dict(enabled=True, keywords=["Business Development Executive", "Sales Executive", "Account Manager", "SDR"],
                locations=["Lahore", "Remote"], remote="any", exclude_keywords=["unpaid", "commission only"])
    return N(**{**base, **kw})


def _kw(url: str) -> str:
    return parse_qs(urlparse(url).query)["keywords"][0]


def test_plan_covers_posts_jobs_recruiters_and_indeed():
    plan = lf.build_plan([_profile()])
    kinds = {p["kind"] for p in plan}
    assert kinds == {"posts", "jobs", "recruiters", "other"}
    assert len({p["id"] for p in plan}) == len(plan)  # stable, unique ids
    for p in plan:
        host = urlparse(p["url"]).hostname
        assert host in ("www.linkedin.com", "pk.indeed.com"), host
    posts = [p for p in plan if p["kind"] == "posts"]
    q = _kw(posts[0]["url"])
    assert '"Business Development Executive" OR "Sales Executive" OR "Account Manager"' in q
    assert "hiring" in q and "(Lahore OR remote)" in q
    assert 'NOT ("open to work" OR "looking for a job" OR unpaid OR "commission only")' in q
    qs = parse_qs(urlparse(posts[0]["url"]).query)
    assert qs["datePosted"] == ['"past-24h"'] and qs["sortBy"] == ['"date_posted"']
    assert any('"send your CV"' in _kw(p["url"]) for p in posts)
    assert any("SDR" in _kw(p["url"]) for p in posts)  # 4 titles -> 2 groups
    jobs = [p for p in plan if p["kind"] == "jobs"]
    j = parse_qs(urlparse(jobs[0]["url"]).query)
    assert j["location"] == ["Lahore"] and j["f_TPR"] == ["r86400"] and j["sortBy"] == ["DD"]
    assert any(parse_qs(urlparse(x["url"]).query).get("f_WT") == ["2"] for x in jobs)  # remote
    rec = [p for p in plan if p["kind"] == "recruiters"]
    assert any("Talent Acquisition" in _kw(p["url"]) and "Lahore" in _kw(p["url"]) for p in rec)
    assert any("business" in _kw(p["url"]) or "sales" in _kw(p["url"]) for p in rec)  # your field


def test_settings_change_the_plan():
    week = lf.build_plan([_profile()], {"period": "past-week", "kinds": ["posts", "jobs"], "max_titles": 2})
    assert {p["kind"] for p in week} == {"posts", "jobs"}
    assert all("SDR" not in p["query"] and "Account Manager" not in p["query"] for p in week)
    assert all(('"past-week"' in parse_qs(urlparse(p["url"]).query).get("datePosted", ['"past-week"'])[0]) for p in week)
    assert any(parse_qs(urlparse(p["url"]).query).get("f_TPR") == ["r604800"] for p in week)
    onsite = lf.build_plan([_profile(locations=["Karachi"], remote="onsite")])
    assert not any("remote" in p["label"] for p in onsite)
    assert lf.build_plan([_profile(enabled=False)]) == [] and lf.build_plan([_profile(keywords=[])]) == []


def test_daily_checklist_and_what_worked(client, monkeypatch):
    client.post("/api/search-profiles", json={"name": "finder test", "keywords": ["Cloud Support Engineer"],
                                             "locations": ["Islamabad"], "remote": "onsite"})
    client.post("/api/finder/reset")
    plan = client.get("/api/finder").json()
    mine = [s for s in plan["searches"] if "Cloud Support Engineer" in s["query"]]
    assert mine and plan["total"] >= len(mine) and plan["profiles"] >= 1
    s = mine[0]
    after = client.post(f"/api/finder/{s['id']}/opened").json()
    row = next(x for x in after["searches"] if x["id"] == s["id"])
    assert row["done_today"] and row["opened"] >= 1 and after["done_today"] >= 1
    # a post captured right after opening the search counts for that search
    from app.db import session_scope
    with session_scope() as db:
        lf.credit_capture(db)
    row = next(x for x in client.get("/api/finder").json()["searches"] if x["id"] == s["id"])
    assert row["captures"] >= 1
    # undo, and a new day starts a fresh checklist (what worked is kept)
    undone = client.post(f"/api/finder/{s['id']}/undo").json()
    assert not next(x for x in undone["searches"] if x["id"] == s["id"])["done_today"]
    client.post(f"/api/finder/{s['id']}/opened")
    from datetime import timedelta
    real = lf.utcnow
    monkeypatch.setattr(lf, "utcnow", lambda: real() + timedelta(days=1))
    tomorrow = client.get("/api/finder").json()
    row = next(x for x in tomorrow["searches"] if x["id"] == s["id"])
    assert not row["done_today"] and row["captures"] >= 1 and tomorrow["done_today"] == 0
    assert client.post("/api/finder/not-a-search/opened").status_code == 400


def test_searches_that_found_posts_move_up():
    plan = lf.build_plan([_profile()])
    posts = [p for p in plan if p["kind"] == "posts"]
    state = {"done": [], "stats": {posts[-1]["id"]: {"opened": 2, "captures": 5}}}
    ranked = [p for p in lf.ranked(plan, state) if p["kind"] == "posts"]
    assert ranked[0]["id"] == posts[-1]["id"] and ranked[0]["captures"] == 5
    state["done"] = [posts[-1]["id"]]  # already opened today -> after the ones you haven't opened
    assert [p for p in lf.ranked(plan, state) if p["kind"] == "posts"][-1]["id"] == posts[-1]["id"]


def test_finder_never_contacts_linkedin(client, monkeypatch):
    import httpx

    def boom(*a, **k):
        raise AssertionError("Find on LinkedIn must only build links")
    monkeypatch.setattr(httpx.Client, "send", boom)
    monkeypatch.setattr(httpx.AsyncClient, "send", boom)
    assert client.get("/api/finder").status_code == 200
