# Architecture

```
 Desktop shortcut
      │
 ┌────▼─────────────────────┐   spawns / stops    ┌──────────────────────────────────────────┐
 │ Control Center (Tkinter) │ ──────────────────► │ FastAPI backend  127.0.0.1:8765          │
 │ START / STOP, services,  │  X-JobHunter-Token  │  ├─ SecurityMiddleware (host, session,   │
 │ live agent activity      │ ◄────────────────── │  │   rate limit, headers)                │
 └──────────────────────────┘                     │  ├─ API routers (system, profile, ...)   │
                                                  │  ├─ Engine / Orchestrator                │
 ┌──────────────────────────┐   same-origin       │  │   durable task queue → agents (threads)│
 │ React dashboard (Vite)   │ ◄─────────────────► │  ├─ Agents (typed in/out, validation)    │
 │ served from frontend/dist│   HttpOnly cookie   │  ├─ LLM router (Claude/Gemini/Ollama)    │
 └──────────────────────────┘                     │  ├─ SecretStore (Windows DPAPI)          │
                                                  │  └─ SQLAlchemy + Alembic → SQLite         │
                                                  └───────┬──────────────┬───────────────────┘
                                                          │              │
                                              n8n (Docker, 127.0.0.1:5679)   Ollama (127.0.0.1:11434)
                                              scheduled/event workflows      local classification model
```

## Layers (`backend/app`)

| Path | Responsibility |
|---|---|
| `config.py` | Environment config (`JOBHUNTER_*`, `.env`). No secrets. |
| `db.py`, `models/`, `migrations/` | SQLAlchemy 2.0 models; every change ships an Alembic migration. SQLite in WAL mode; portable to Postgres. |
| `core/engine.py` | Orchestrator + START/STOP lifecycle. |
| `core/security.py` | Host allow-list, session cookie/token auth, rate limiting, security headers. |
| `core/secrets.py` | DPAPI-encrypted credential store (`data/secrets.bin`). |
| `core/logs.py` | JSON-lines file log, activity feed, append-only audit trail, notifications, credential redaction. |
| `agents/` | Agent contract (`base.py`), registry, implementations. |
| `llm/router.py` | Model routing by tier with fallback chain. |
| `services/` | Domain logic (documents, profile consolidation, health). |
| `api/` | HTTP routers; thin, validate input, delegate to services/engine. |

## Engine (orchestrator) and lifecycle

States: `stopped → running → stopping → stopped`.

* **Tasks are durable rows** (`tasks` table). Agents never run from HTTP handlers;
  handlers enqueue, the engine executes. This gives uniform START/STOP, retry,
  idempotency and audit.
* **Atomic claim**: `UPDATE tasks SET status='running' WHERE id=? AND status='queued'`.
* **Idempotency**: `idempotency_key` is unique, so re-enqueueing the same logical work
  (e.g. analysing a document with the same SHA-256) is a no-op — no duplicate processing
  after restarts.
* **Graceful STOP**: no new claims; agents receive a cooperative stop signal
  (`ctx.raise_if_stopping()`); the engine waits up to `graceful_stop_timeout_s`; anything
  still running is recorded as `interrupted` with its checkpoint. Never silently abandoned.
* **Checkpoints**: agents call `ctx.save_checkpoint(...)`; a resumed task continues from it.
* **Crash recovery**: on START, a previous run still marked `running` becomes `crashed`
  and its orphaned tasks are re-queued (until `max_attempts`).
* **Errors**: `PermanentError` → failed (no retry); other exceptions → retried;
  `AgentStopped` → interrupted.

## Agent contract

Each agent declares `name`, `responsibility`, `phase`, typed `input_model` /
`output_model` (Pydantic), `validate_output()` and `requires_approval`. `PlannedAgent` remains as the
extension point for future agents (shown as *planned*, refuses to run); in 1.0 every agent of the brief is implemented.

| Agent | Phase | Status |
|---|---|---|
| System Health (internal) | 1 | implemented |
| Profile Intelligence | 2 | implemented |
| Resume Architect, QA & Risk | 3 | implemented |
| Job Discovery, Matching, Duplicate Detection, Freshness | 4 | implemented (exclusive group `jobs`: never run concurrently) |
| LinkedIn Recruiter Opportunity (pasted posts) | 4 | implemented (`services/recruiter_posts.py`, `RecruiterPostAgent`) |
| Company Investigation | 5 | implemented (exclusive group `companies`) |
| Cover Letter, Application (approval-gated) | 6 | implemented |
| Application CRM (frozen records, archive, search) | 7 | implemented (`services/crm.py`) |
| Gmail Intelligence, Reply Writer, Reply Sender (approval-gated) | 8 | implemented (`application_agents.py`, `intelligence_agents.py`) |
| Interview Prep, Mock Coach, Career Development, Application Analytics | 9 | implemented (`intelligence_agents.py`) |

## Profile pipeline (Phase 2)

`upload → validate (type, magic bytes, size, zip-bomb/macro checks) → store by SHA-256 →
enqueue profile_intelligence → extract text (pypdf / python-docx) → LLM structured
extraction (tier "extraction"; fallback: heuristics) → grounding check: every item's
source_quote must appear in the document (else dropped) → fingerprint dedupe (normalised
company/title etc.) → conflict issues when versions disagree → missing-info issues →
user verifies`.

`GET /api/profile/master` returns **verified items only** — the single source of truth
for all future document generation.

## Resume pipeline (Phase 3)

```
verified profile ─► structured_only (drops facts still flagged needs_structuring)
vacancy ─► jd_analysis (LLM, grounded: every keyword must occur in the JD; fallback: vocabulary heuristics)
        ─► assemble: header/roles/dates/degrees copied verbatim from profile items; bullets ranked by
           JD relevance + achievement/quantified bonus; JD-relevant skills first
        ─► llm_tailor (optional): rephrases bullets + writes summary, citing item ids per sentence
        ─► fact_check (QA): blocks numbers, skills/technologies and capitalised names not present in
           the cited verified items; restores tampered titles/employers/dates; reverts failing AI
           sentences to the original verified wording; advisory style warnings (clichés, repetition,
           stuffing, long bullets)
        ─► render DOCX + PDF (template: modern / classic / compact; single column, no tables,
           contact info in body, standard headings, EN/DE headings)
        ─► ats_check on the rendered files (pypdf / python-docx read-back): extractability,
           headings, contact, structure, length, date consistency, required/preferred keyword
           coverage split into "in your profile but missing" vs "genuine gap", stuffing
        ─► resumes row: content snapshot with source ids, profile hash, file SHA-256s, reports
```

Files live in `data/documents/resumes/job-<id>/` with unique names
(`<Name>_<Company>_<Title>_<template>_v<N>_<timestamp>`); they are never overwritten — a
change is always a new version. Generation is idempotent per (vacancy, template,
language, AI flag, profile hash). The QA & Risk agent can re-check any stored resume
against the *current* profile and flags it if facts were later rejected or edited.

## Discovery pipeline (Phase 4)

```
scheduler (while running) / "Run discovery now"
  -> job_discovery: for each (search profile x enabled searchable source), checkpointed:
       plugin.search()  -> listings          (rate-limited Http; blocked/errored source recorded, others continue)
       filter: max age (first publication), exclude keywords
       fetch_details() for NEW listings only (BA, SmartRecruiters), capped per run
       upsert_listing(): same source+id -> update last_seen | duplicate of a known vacancy -> extra listing
                         with reason | else new Job
       complete board list -> listings missing from it marked "no longer listed"; job expires when
                         every listing is gone
       score_job() against the verified profile (best of the enabled search profiles)
  -> job_freshness:  re-verify listings via sources that support it (BA detail, Greenhouse),
                     recompute new/fresh/aging/stale/expired
  -> duplicate_detection: retro-merge pass (keeps merged rows, status "merged", never deletes)
  -> job_matching:   re-score after profile changes
```

Duplicate rules, in order: same normalised URL; identical description text + same company +
compatible location; same normalised company+title (gender markers and legal suffixes
removed) + compatible location; fuzzy company >= 90 and title >= 92 with compatible location
and (when both texts exist) description similarity >= 70. Different cities stay separate
vacancies.

Match score (0-100, deterministic, every point explained): skills 40 (verified skills and
technologies vs. required/preferred terms in the vacancy), role/title 25, experience level 15,
location/work mode 10, language 10 (German vacancies need verified German). Exclude keywords
force 0. No verified profile -> no score.

## Company intelligence (Phase 5)

```
every stored vacancy  -> company_for(normalised name)   (same employer, different spellings -> one record)
                      -> scan_vacancy(text)              (local rules, no network): payment demands,
                         money/parcel forwarding, cheque schemes, early ID/bank requests, crypto,
                         messenger-only contact, free-mail recruiters, apply/e-mail domain mismatch
after discovery       -> company_investigation {pending}: companies of relevant open vacancies
                         (score >= threshold-10 or shortlisted) not researched in 30 days, max 25/run
  per company: website (from your entry, apply links, e-mail domains, Wikidata) -> home page +
  legal notice (robots.txt respected, <= 4 pages) -> register no. / VAT ID / named company;
  GLEIF by register number, else unique exact legal name; Wikidata (only with a contact);
  RDAP domain age (not for .de); where the vacancy was published
  -> assess(): high_risk > suspicious > verified > appears_legitimate > needs_verification
```

* **verified** = an active official register record (GLEIF, or your own Handelsregister check)
  tied to a website whose legal notice names the company.
* **appears legitimate** = register record without website, or website + legal notice with
  register/VAT number, or Wikidata confirms the website, or the company's own ATS board.
* A major warning makes it **suspicious**; a critical one (or your report) **high risk**.
* The vacancy level is the worse of company level and its own text findings. High-risk
  vacancies are excluded from Recommended, and tailored resumes (and, from Phase 6,
  applications) are refused until you record a review (`POST /api/jobs/{id}/risk-ack`, audited).
* Summaries are assembled from stored findings only; no model writes them.

## Application engine (Phase 6)

```
Apply (vacancy) -> application {draft} -> application agent "prepare":
   resume (Phase 3) + cover letter (verified facts, fact-checked) ->
   employer_form: Chrome opens the page, reads fields, plans values (profile / saved answers /
                  documents; declarations + sensitive questions left to you), fills, screenshots
                  -> awaiting_approval | needs_you
   email:         recipient from the vacancy, subject/body, .eml + Gmail draft -> awaiting_approval
   marketplace / manual: documents ready -> manual_ready ("I submitted it")
approve (snapshot hash) -> application agent "submit" (max 1 attempt):
   re-check hash + problems -> submitting -> fill + click submit -> confirmation? submitted
                                                                   : needs_you | submission_unclear
   email: Gmail drafts.send -> submitted (message id)
gmail_intelligence (on demand): search job-related mail -> store -> classify -> link
   (thread, company domain, recipient, company name) -> status effects; alerts -> vacancies
```

The browser runs on its own thread (Playwright sync API) with a persistent profile in
`data/browser-profile`; one application at a time (`exclusive_group = "applications"`).

## Model routing

| Tier | Default | Used for |
|---|---|---|
| reasoning | `anthropic:claude-sonnet-5-5` | tailoring, matching rationale |
| extraction | `anthropic:claude-haiku-5-5` | document → structured facts |
| classification | `ollama:qwen2.5:3b` | cheap labels (email type, etc.) |
| fallbacks | `gemini:gemini-3.8-flash`, `ollama:qwen2.5:3b` | tried in order |

Providers without credentials or reachability are skipped. If all fail, callers degrade
visibly (never fabricate). Extraction never uses the small local model.

## Data model (current)

`system_runs`, `tasks`, `activity_log`, `audit_log`, `settings`, `notifications`,
`documents`, `profile_items`, `profile_issues`, `jobs` (canonical vacancy, original
description stored permanently, score + report, freshness, status
active/saved/dismissed/expired/merged), `job_listings` (one row per sighting on a source,
with `duplicate_reason`, `still_listed`, raw payload snapshot), `job_sources`,
`search_profiles`, `resumes`, `companies` (identity facts, evidence list with source URLs, flags,
computed trust level, your manual checks and override). `jobs` also carry `company_id`,
`risk_flags`, a vacancy-level `trust_level` and your high-risk acknowledgement. Phase 6 adds `applications` (approval
snapshot + hash, evidence), `application_events`, `cover_letters`, `saved_answers`, `marketplaces`, `emails`.

## Extensibility

* **Agents**: subclass `Agent`, `register_agent()`.
* **Model providers**: add a function to `PROVIDERS` in `llm/router.py`.
* **Job sources**: subclass `SourcePlugin` (`services/sources/`) with `search()`,
  optional `fetch_details()` / `verify()`, `config_fields`, `secrets`, `compliance` text;
  list it in `PLUGINS`. All HTTP goes through the shared rate-limited `Http` client.
  Board/feed plugins can be added per company from *Job Marketplace Management*.
* **n8n**: calls the API with the `X-JobHunter-Token` header (loopback only).

## Application CRM (Phase 7)

`applications.mark(..., "submitted")` calls `crm.archive()` once: read-only copies of the files sent go to
`data/applications/app-<id>/submitted/` (with SHA-256) and `applications.record` freezes the vacancy, company
research, answers, approval and evidence. Archived records are never rewritten; file downloads after submission
serve the archived copy. `crm.search()` backs `GET /api/applications` (q, company, title, location, status,
marketplace, applied_from/to, sort, paging); `crm.find_duplicates()` blocks a second application to the same
company + near-identical title from another listing unless you confirm it is a different position.
`GET /api/applications/{id}/export` returns the whole record as a ZIP. Migration 0007 adds `record`,
`archived_at`, `interview_at`, `notes`.

## Advanced Intelligence (Phase 9)

- `services/analytics.py` — deterministic. Counts only submitted applications; the stages an application
  reached are parsed from its status history. Breakdowns per dimension; `_compare()` reports a difference
  only with `MIN_SAMPLE` (5) per variant and `MIN_GAP` (15 points). `Application.experiment_tag` is your label.
- `services/interview_prep.py` — `eligible()` (response/interview/offer reached), `activate()` (called from
  `applications.mark()`), `gather()` (frozen JD, archived resume, company, analysis), `deterministic()`
  questions with talking points, `ai_questions()` + `fact_check()` (resume QA per sentence), `feedback()` for
  mock answers; `MockCoachAgent` adds optional model feedback.
- `services/career.py` — `evidence()` from relevant vacancies (match score ≥ 40, last N days) vs the verified
  profile; `advice()` keeps only recommendations citing evidence keys; stored in Setting `career_advice`.
- API: `api/intelligence_api.py`. Migration 0008: `applications.experiment_tag`, `interview_preps`, `mock_attempts`.

## Recruiter replies (Phase 8 completion)

`services/replies.py` builds a reply to an `EmailMessage`: recipient = its sender; `template()` by classification;
`ai_body()` + `fact_check()` (resume QA per sentence, sources = verified profile ids or `answer:<id>`);
`PLACEHOLDER` marks what only you can decide. `ReplyDraft` (migration 0009) stores the draft with an approval
snapshot (sha256 of recipient, subject, body, attachment flag). `ReplyDraftAgent` (task `reply_draft`) upgrades
an unedited plain draft; `ReplySendAgent` (task `gmail_reply`) sends an approved, unchanged draft once, in the
thread (`In-Reply-To` from the original Message-ID), and records it idempotently.

## Final integration (Phase 10)

* `services/backup.py`: SQLite online-backup snapshot + `uploads/`, `documents/`, `applications/` into a verified
  ZIP under `data/backups/` (written as `.partial`, then renamed). `POST/GET /api/system/backup(s)`; launcher button.
* Performance: `jd_analysis.find_terms` substring pre-check + cached regexes; `career.evidence_cached()` keyed by a
  data fingerprint; health probes parallel + 10 s cache; analytics/interviews load status history in one query.
* Security middleware: CSP for the dashboard, `no-store` for `/api`, `assert_local_bind()` at startup.

## Recruiter post opportunities (brief §14)

LinkedIn offers no API JobHunter may use and its terms forbid automated reading, so the input is the post text
you paste (Job Discovery → *Paste a recruiter post*). `recruiter_posts.analyse()` is deterministic and read-only:
hiring phrases, role titles, company candidates (an e-mail-domain guess is labelled as such), e-mail addresses,
links, locations, what is missing, warnings (job-seeker posts, free-mail addresses). You confirm title, company and
recipient; the recipient must be one of the addresses written in the post (checked in the API and again in the
agent). `RecruiterPostAgent` stores the vacancy under source `recruiter_post` (de-duplicated by post text), scores
it, queues company research; `applications.suggest()` then proposes an e-mail application to that address, which,
like every application, is sent only after your approval.
