# Configuration

## 1. Environment (`.env`, non-secret)

Copy `.env.example` to `.env`. All keys are prefixed `JOBHUNTER_`:

| Key | Default | Notes |
|---|---|---|
| `HOST` | `127.0.0.1` | Loopback only. Do not change without a deliberate decision. |
| `PORT` | `8765` | Launcher reads `JOBHUNTER_PORT` too. |
| `DATA_DIR` | `<project>/data` | DB, uploads, generated documents, logs, secrets. Git-ignored. |
| `WORKER_CONCURRENCY` | `2` | Parallel agent tasks. |
| `GRACEFUL_STOP_TIMEOUT_S` | `30` | How long STOP waits for in-flight work. |
| `MAX_UPLOAD_MB` | `15` | |
| `N8N_URL` | `http://127.0.0.1:5679` | Your existing `n8n_private` container. Use the IP: `localhost` adds ~2 s IPv6 fallback. |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | |
| `MODEL_REASONING` / `MODEL_EXTRACTION` / `MODEL_CLASSIFICATION` | see `.env.example` | `provider:model`; also editable in Settings (UI wins). |
| `MODEL_FALLBACKS` | JSON list | |

## 2. Secrets (Settings → API keys)

Stored DPAPI-encrypted in `data/secrets.bin`, bound to your Windows account. The API
only reports whether each is set.

| Secret | Needed for | Cost |
|---|---|---|
| `anthropic_api_key` | Best extraction/tailoring quality | Pay-per-use (console.anthropic.com) |
| `gemini_api_key` | Optional alternative/fallback | Free tier available |
| `openai_api_key` | Optional | Pay-per-use |
| `google_oauth_client` | Gmail (Phase 8) — OAuth client JSON from Google Cloud | Free |
| `adzuna_app_id` / `adzuna_app_key` | Job aggregator API (Phase 4) | Free tier |
| `ba_api_key` | Bundesagentur für Arbeit Jobsuche API (Phase 4) | Free |
| `telegram_bot_token` | Optional notifications | Free |

## 3. Job sources (Phase 4, verified against the live services 2026-12-18)

| Platform | Access in JobHunter | Notes |
|---|---|---|
| Bundesagentur für Arbeit | Automated search + per-vacancy details + re-verification | Public Jobsuche service used by the BA's own website, documented by the bundesAPI open-data project. **Not an officially supported API**; it may change. 1.5 s between requests; details only for new vacancies (max 40/run, configurable). |
| Arbeitnow | Automated (official free public API) | Filtered locally by your keywords/locations. |
| Adzuna | Automated (official API) — **disabled until you add `adzuna_app_id` + `adzuna_app_key`** | Free developer key. Returns description *snippets* only, so jobs are marked "description needed". Not exercised yet (no key). |
| Company boards: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee | Automated, per company you add | The public job-board APIs these ATS vendors publish for career pages. A full board read also detects vacancies that were taken down. |
| RSS / Atom feeds | Automated, per feed you add | robots.txt is checked before every fetch. |
| LinkedIn, Indeed, StepStone, XING, Wellfound | **Import only** | No API JobHunter may use for searching; no scraping, no automated login, no page fetching. Upload their **job-alert emails** (.eml) or paste a listing. Gmail-based alert import comes in Phase 8. |

Rules enforced centrally for every source: per-host minimum interval, `JobHunterAI/0.4`
user agent, HTTP 401/403 or CAPTCHA pages stop that source for the run (never retried or
circumvented — shown as **blocked**), 429 honours `Retry-After`, failures of one source never
stop the others.

Scheduling (only while the engine is running): discovery every
`JOBHUNTER_DISCOVERY_INTERVAL_HOURS` (default 6) and freshness checks every
`JOBHUNTER_FRESHNESS_INTERVAL_HOURS` (default 24), counted from the last finished run;
change both in **Job Search Configuration → Schedule** (0 = off).

## 4. Company research (Phase 5)

| Source | Use | Notes |
|---|---|---|
| Company website + legal notice (Impressum) | identity, register number, VAT ID, LinkedIn link | robots.txt respected, max ~4 pages per company, 3 s between page requests |
| GLEIF API (`api.gleif.org`) | official legal-entity record (LEI) | free, no key. Most small companies have no LEI — absence is not negative |
| Wikidata API | size, founding year, official website | **off until you add a contact** (Settings → Company research): Wikimedia requires automated clients to identify themselves. The contact goes only to wikidata.org |
| RDAP (`rdap.org`) | domain registration date | DENIC publishes no dates for `.de` |
| Handelsregister, LinkedIn, kununu/Glassdoor | **manual only** | no permitted automated access; the Company Research page gives links and lets you record what you found |

Research runs automatically after discovery for relevant vacancies, or on demand per company.
Costs: none (free public services, no model calls).
