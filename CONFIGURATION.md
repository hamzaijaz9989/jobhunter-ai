# Configuration

## 1. Environment (`.env`, non-secret)

Copy `.env.example` to `.env`. All keys are prefixed `JOBHUNTER_`:

| Key | Default | Notes |
|---|---|---|
| `HOST` | `127.0.0.1` | Loopback only. Any other value is refused at startup unless `ALLOW_NETWORK=true`. |
| `ALLOW_NETWORK` | `false` | Explicit opt-in to listen beyond this computer. Leave it off. |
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

## 5. Gmail (Phase 6/8)

JobHunter uses **your own** Google OAuth client, so no third party is involved:

1. <https://console.cloud.google.com/> → create a project (e.g. "JobHunter").
2. *APIs & Services → Library* → enable **Gmail API**.
3. *OAuth consent screen* → External → app name "JobHunter", your e-mail; scopes
   `.../auth/gmail.readonly` and `.../auth/gmail.compose`; add **your own address as a test user**.
4. *Credentials → Create credentials → OAuth client ID* → application type **Desktop app**.
   Download the JSON.
5. JobHunter → **Settings → Gmail** → paste the JSON → Save client → **Connect Gmail** →
   approve on Google's page.

In "Testing" mode Google expires the refresh token after 7 days: click Connect again then.
Costs: none.

## 6. Browser and marketplaces (Phase 6)

| `.env` | Default | Meaning |
|---|---|---|
| `JOBHUNTER_BROWSER_CHANNEL` | `chrome` | installed browser Playwright drives (`chrome` or `msedge`); nothing is downloaded; each has its own profile |
| `JOBHUNTER_BROWSER_HEADLESS` | `false` | keep `false`: you see the window and take over when needed |
| `JOBHUNTER_BROWSER_TIMEOUT_S` | `45` | per-step timeout |

Sign in to marketplaces in **Job Marketplace Management → Marketplace accounts → Open sign-in**. This opens your normal Chrome (your own profile and sign-ins), because Google and others refuse sign-in in a browser that software controls. JobHunter cannot read that window; you confirm with "I'm signed in". The automated window is used only for employer forms.
Add other marketplaces there (domain, an example job link, optional job-id pattern with one
`( )` group, alert e-mail senders).

## 7. Recruiter replies (Gmail)

Inbox → open an e-mail → **Draft a reply**. A plain reply appears at once; with an AI key an
improved, fact-checked version replaces it a moment later (only while JobHunter is started, and only if
you have not edited the draft). Save your **standard answers** (Applications page) for things recruiters
ask often — availability, notice period, salary expectation — with keywords such as `available`,
`notice`, `salary`; they are used verbatim. Everything else stays a `[placeholder]` you must fill before
**Approve & send**.

## 8. Backups and restore

* **Back up**: Settings → Backups → *Back up now*, or *Back up my data* in the Control Center. Files go to
  `data\backups\jobhunter-backup-YYYYMMDD-HHMMSS.zip` (database snapshot, uploads, documents, frozen
  application records). Copy them to an external drive or cloud folder yourself if you want an off-site copy.
* **Not included**: API keys, the Gmail connection, marketplace sign-ins (browser profile), logs.
* **Restore** (manual, replaces your data): STOP JobHunter and close the Control Center → rename `data` to
  e.g. `data-old` → create an empty `data` folder → unzip the backup into it → START. Then re-enter API keys
  (Settings) and reconnect Gmail. Delete `data-old` only once everything looks right.
