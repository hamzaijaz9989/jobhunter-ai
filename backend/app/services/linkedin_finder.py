"""Find on LinkedIn: a daily plan of ready-made searches built from your search profiles.

JobHunter does the "what do I type into LinkedIn" part for you:
- Hiring posts: post searches for your job titles with hiring wording ("hiring", "send your CV"...),
  your cities or remote, newest first, from the last 24 hours (or week). Job seekers' "open to work"
  posts and your excluded words are filtered out in the query itself.
- Jobs: LinkedIn Jobs searches per title group and city, newest first, posted in the last 24 hours.
- Recruiters: people searches for HR / talent acquisition people in your city and field. Following them
  makes LinkedIn show their hiring posts in your own feed every day.
- Also: the same job searches on Indeed Pakistan.

What JobHunter does NOT do: it never sends a request to LinkedIn (account_guard). It only builds links.
You open them in your own browser, where LinkedIn sees a person searching, and you press the capture key
on the posts you like. The plan remembers which searches you opened today and which ones led to
captured posts, so the searches that work for you move up.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

from app.db import utcnow

GROUP = 3  # titles combined per search with OR (LinkedIn accepts OR, AND, NOT and "quotes")
DEFAULT = {"period": "past-24h", "kinds": ["posts", "jobs", "recruiters", "other"], "max_titles": 15}
PERIODS = {"past-24h": ("r86400", 1), "past-week": ("r604800", 7)}
POST_VARIANTS = [
    ("hiring", '(hiring OR "we are hiring" OR "we\'re hiring" OR vacancy OR "job opening")'),
    ("send your CV", '("send your CV" OR "share your CV" OR "send your resume" OR "drop your CV" OR "email your CV")'),
]
_GENERIC = {"senior", "junior", "sr", "jr", "lead", "head", "of", "and", "the", "executive", "manager", "officer",
            "specialist", "associate", "assistant", "representative", "intern", "trainee", "mid", "level", "&", "-",
            "/", "i", "ii", "iii"}
CAPTURE_WINDOW = timedelta(minutes=30)  # a capture this soon after opening a search counts for that search


def _sid(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:12]


def _q(term: str) -> str:
    term = term.replace('"', "").strip()
    return f'"{term}"' if " " in term or "-" in term else term


def _titles(profiles: list[Any], limit: int) -> list[str]:
    seen: dict[str, str] = {}
    for p in profiles:
        for k in p.keywords or []:
            k = re.sub(r"\s+", " ", str(k)).strip()
            if 2 <= len(k) <= 80 and k.lower() not in seen:
                seen[k.lower()] = k
    return list(seen.values())[:limit]


def _places(profiles: list[Any]) -> tuple[list[str], bool]:
    cities: dict[str, str] = {}
    remote = False
    for p in profiles:
        remote = remote or (p.remote or "any") in ("any", "remote")
        for loc in p.locations or []:
            loc = str(loc).strip()
            if loc.lower() in ("remote", "anywhere", "worldwide"):
                remote = True
            elif loc:
                cities.setdefault(loc.split(",")[0].strip().lower(), loc.split(",")[0].strip())
    return list(cities.values())[:4], remote


def _excludes(profiles: list[Any]) -> list[str]:
    out: list[str] = []
    for p in profiles:
        for x in p.exclude_keywords or []:
            x = str(x).strip()
            if x and x.lower() not in (o.lower() for o in out):
                out.append(x)
    return out[:3]


def _field_words(titles: list[str]) -> list[str]:
    """The words your titles are about (sales, marketing, security...) for recruiter searches."""
    count: dict[str, int] = {}
    for t in titles:
        for w in re.findall(r"[A-Za-z+#]{2,}", t.lower()):
            if w not in _GENERIC:
                count[w] = count.get(w, 0) + 1
    return [w for w, _ in sorted(count.items(), key=lambda kv: -kv[1])][:3]


def build_plan(profiles: list[Any], settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    s = {**DEFAULT, **(settings or {})}
    titles = _titles([p for p in profiles if p.enabled], int(s["max_titles"]))
    if not titles:
        return []
    cities, remote = _places([p for p in profiles if p.enabled])
    excl = _excludes([p for p in profiles if p.enabled])
    period = s["period"] if s["period"] in PERIODS else "past-24h"
    tpr, days = PERIODS[period]
    groups = [titles[i:i + GROUP] for i in range(0, len(titles), GROUP)]
    where = [*cities, *(["remote"] if remote else [])]
    where_q = ("(" + " OR ".join(_q(c) for c in where) + ")") if where else ""
    not_q = " NOT (" + " OR ".join(['"open to work"', '"looking for a job"', *(_q(x) for x in excl)]) + ")"
    plan: list[dict[str, Any]] = []

    def add(kind: str, label: str, query: str, url: str, note: str = "") -> None:
        plan.append({"id": _sid(url), "kind": kind, "label": label, "query": query, "url": url, "note": note})

    if "posts" in s["kinds"]:
        for g in groups:
            roles = "(" + " OR ".join(_q(t) for t in g) + ")"
            for name, words in POST_VARIANTS:
                q = " AND ".join(x for x in (roles, words, where_q) if x) + not_q
                url = "https://www.linkedin.com/search/results/content/?" + urlencode(
                    {"keywords": q, "datePosted": f'"{period}"', "sortBy": '"date_posted"', "origin": "FACETED_SEARCH"},
                    quote_via=quote)
                add("posts", f"{', '.join(g)} · {name}", q, url,
                    f"Posts from the last {'24 hours' if days == 1 else 'week'}, newest first")
    if "jobs" in s["kinds"]:
        for g in groups:
            q = " OR ".join(_q(t) for t in g)
            for c in cities or ["Pakistan"]:
                url = "https://www.linkedin.com/jobs/search/?" + urlencode(
                    {"keywords": q, "location": c, "f_TPR": tpr, "sortBy": "DD"}, quote_via=quote)
                add("jobs", f"{', '.join(g)} · {c}", q, url, "LinkedIn Jobs, newest first")
            if remote:
                url = "https://www.linkedin.com/jobs/search/?" + urlencode(
                    {"keywords": q, "location": "Pakistan", "f_WT": "2", "f_TPR": tpr, "sortBy": "DD"}, quote_via=quote)
                add("jobs", f"{', '.join(g)} · remote", q, url, "Remote jobs open to Pakistan, newest first")
    if "recruiters" in s["kinds"]:
        field = _field_words(titles)
        for c in cities or ["Pakistan"]:
            for role in ('"Talent Acquisition"', '"HR Executive" OR "HR Manager"', "Recruiter"):
                q = f"({role}) {c}" + (f" ({' OR '.join(field)})" if field and role == "Recruiter" else "")
                url = "https://www.linkedin.com/search/results/people/?" + urlencode(
                    {"keywords": q, "origin": "GLOBAL_SEARCH_HEADER"}, quote_via=quote)
                add("recruiters", f"{role.replace(chr(34), '')} · {c}", q, url,
                    "Follow the ones in your field: their hiring posts then appear in your feed")
        q = '"#hiring" ' + (where_q or "")
        url = "https://www.linkedin.com/search/results/content/?" + urlencode(
            {"keywords": q.strip(), "datePosted": f'"{period}"', "sortBy": '"date_posted"', "origin": "FACETED_SEARCH"},
            quote_via=quote)
        add("recruiters", "#hiring posts near you (find active recruiters)", q.strip(), url,
            "Any field: see who is posting jobs in your city, follow the relevant recruiters")
    if "other" in s["kinds"]:
        for g in groups:
            q = " or ".join(t for t in g)
            for c in cities or [""]:
                url = "https://pk.indeed.com/jobs?" + urlencode(
                    {"q": q, "l": c, "fromage": str(days), "sort": "date"}, quote_via=quote)
                add("other", f"Indeed Pakistan: {', '.join(g)}" + (f" · {c}" if c else ""), q, url,
                    "Indeed, newest first")
    return plan


# ---------------------------------------------------------------- progress and what worked
def _today() -> str:
    return utcnow().date().isoformat()


def load_state(db) -> dict[str, Any]:
    from app.models import Setting

    st = db.get(Setting, "linkedin_finder")
    v = dict(st.value) if st and isinstance(st.value, dict) else {}
    v.setdefault("settings", dict(DEFAULT))
    v.setdefault("stats", {})
    if v.get("day") != _today():
        v["day"], v["done"] = _today(), []
    v.setdefault("done", [])
    return v


def save_state(db, v: dict[str, Any]) -> None:
    from app.models import Setting

    st = db.get(Setting, "linkedin_finder")
    if st:
        st.value = dict(v)
    else:
        db.add(Setting(key="linkedin_finder", value=dict(v)))


def mark_opened(db, sid: str) -> dict[str, Any]:
    v = load_state(db)
    if sid not in v["done"]:
        v["done"] = [*v["done"], sid]
    stats = dict(v["stats"])
    s = dict(stats.get(sid, {"opened": 0, "captures": 0}))
    s["opened"] += 1
    s["last_opened"] = utcnow().isoformat()
    stats[sid] = s
    v["stats"], v["last_open"] = stats, {"id": sid, "at": utcnow().isoformat()}
    save_state(db, v)
    return v


def credit_capture(db) -> None:
    """A new captured post shortly after opening a search counts for that search (ranks it higher)."""
    v = load_state(db)
    last = v.get("last_open")
    if not last:
        return
    try:
        at = datetime.fromisoformat(last["at"])
    except (KeyError, ValueError):
        return
    if utcnow() - at > CAPTURE_WINDOW:
        return
    stats = dict(v["stats"])
    s = dict(stats.get(last["id"], {"opened": 1, "captures": 0}))
    s["captures"] = s.get("captures", 0) + 1
    stats[last["id"]] = s
    v["stats"] = stats
    save_state(db, v)


ORDER = {"posts": 0, "jobs": 1, "recruiters": 2, "other": 3}


def ranked(plan: list[dict[str, Any]], v: dict[str, Any]) -> list[dict[str, Any]]:
    """Not-yet-opened-today first, then the searches that found the most posts per visit, then plan order."""
    out = []
    for i, p in enumerate(plan):
        s = v["stats"].get(p["id"], {})
        opened, caps = s.get("opened", 0), s.get("captures", 0)
        out.append({**p, "done_today": p["id"] in v["done"], "opened": opened, "captures": caps,
                    "last_opened": s.get("last_opened"), "_k": (ORDER[p["kind"]], p["id"] in v["done"],
                                                                 -(caps / opened if opened else 0.0), i)})
    out.sort(key=lambda x: x["_k"])
    for x in out:
        x.pop("_k")
    return out
