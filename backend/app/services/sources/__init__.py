"""Job-source plugin registry and built-in source definitions.

Adding a source = add a SourcePlugin subclass and list it in PLUGINS. Users add their own
instances (e.g. a company's Greenhouse board) in Job Marketplace Management.
"""
from __future__ import annotations

from typing import Any

from app.services.sources.alerts import MARKETPLACES, CustomImportPlugin, ImportOnlyPlugin
from app.services.sources.apis import AdzunaPlugin, ArbeitnowPlugin, BundesagenturPlugin
from app.services.sources.base import SourcePlugin
from app.services.sources.remote import HimalayasPlugin, RemotivePlugin
from app.services.sources.boards import (AshbyPlugin, FeedPlugin, GreenhousePlugin, LeverPlugin, RecruiteePlugin,
                                         SmartRecruitersPlugin)

PLUGINS: dict[str, SourcePlugin] = {p.kind: p for p in [
    RemotivePlugin(), HimalayasPlugin(), BundesagenturPlugin(), ArbeitnowPlugin(), AdzunaPlugin(),
    GreenhousePlugin(), LeverPlugin(), AshbyPlugin(), SmartRecruitersPlugin(), RecruiteePlugin(), FeedPlugin(),
    *[ImportOnlyPlugin(m) for m in MARKETPLACES.values()], CustomImportPlugin(),
]}

# (key, kind, name, enabled, config). Seeded once; the user can disable/enable them.
BUILTIN_SOURCES: list[tuple[str, str, str, bool, dict[str, Any]]] = [
    # Pakistan & remote first; the German sources are kept but start switched off (enable them later).
    ("remotive", "remotive", "Remotive (remote jobs)", True, {}),
    ("himalayas", "himalayas", "Himalayas (remote jobs)", True, {"country": "PK"}),
    ("bundesagentur", "bundesagentur", "Bundesagentur für Arbeit", False, {}),
    ("arbeitnow", "arbeitnow", "Arbeitnow", False, {}),
    ("adzuna", "adzuna", "Adzuna", False, {"country": "de"}),
    *[(m.key, f"import:{m.key}", m.label, True, {}) for m in MARKETPLACES.values()],
    ("manual", "manual", "Manual entry", True, {}),
    ("recruiter_post", "recruiter_post", "Recruiter posts (LinkedIn etc.)", True, {}),
]


class ManualPlugin(SourcePlugin):
    kind = "manual"
    label = "Manual entry"
    access = "import_only"
    description = "Vacancies you paste yourself (any website, newspaper, referral)."
    compliance = "Only the text you provide."
    can_search = False


class RecruiterPostPlugin(SourcePlugin):
    kind = "recruiter_post"
    label = "Recruiter posts"
    access = "import_only"
    description = ("Hiring posts by recruiters and HR people (\"We're hiring...\", \"send your CV to...\") that you copy "
                   "from LinkedIn or elsewhere into Job Discovery -> Recruiter post.")
    compliance = "No LinkedIn access at all: only the text you paste. Recipients come only from that text."
    can_search = False


PLUGINS["manual"] = ManualPlugin()
PLUGINS["recruiter_post"] = RecruiterPostPlugin()


def get_plugin(kind: str) -> SourcePlugin:
    if kind not in PLUGINS:
        raise KeyError(f"unknown source type '{kind}'")
    return PLUGINS[kind]
