# Development

## Environment notes (this machine)

* **Windows Application Control blocks some downloaded binaries**: console-script
  `.exe` shims in the venv (e.g. `alembic.exe`, `uvicorn.exe`) and SQLAlchemy 2.1's
  Cython modules. Therefore:
  * always run tools as `python -m <tool>`;
  * SQLAlchemy is pinned `<2.1` (2.0 falls back to pure Python when its extension is blocked).
* Node.js LTS was installed via winget (`C:\Program Files\nodejs`). New terminals pick up
  PATH automatically; old ones may need `$env:Path = "C:\Program Files\nodejs;$env:Path"`.

## Backend

```powershell
cd backend
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\python.exe -m pytest -q                 # tests (isolated temp data dir)
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

Migrations:

```powershell
.venv\Scripts\python.exe -m alembic revision --autogenerate -m "describe change"
.venv\Scripts\python.exe -m alembic upgrade head      # also applied automatically at startup
```

## Frontend

```powershell
cd frontend
npm install
npm run dev     # http://127.0.0.1:5173, proxies /api to :8765
npm run build   # output served by the backend from frontend/dist
```

In dev, open `http://127.0.0.1:5173/?session=<token from data/api_token.txt>` once to get the cookie.

## Tests

| Suite | Covers |
|---|---|
| `tests/test_lifecycle.py` | START/STOP, no work while stopped, idempotency, graceful stop with checkpoint → resume, crash recovery, planned agents refuse to run |
| `tests/test_security.py` | session auth, host allow-list, DPAPI encryption at rest, secrets never returned, log redaction, routing validation |
| `tests/test_profile.py` | upload validation (type/magic/zip), grounding blocks fabricated facts, dedupe, conflicts, upload→extract→verify flow, conflict resolution |
| `tests/test_resume.py` | JD analysis, experience-years union, verified-only assembly, QA reverts fabricated numbers/skills/names/ids/titles, end-to-end DOCX+PDF generation with text read-back, ATS coverage & gaps, idempotency and immutable versions, German headings, a simulated *lying LLM* whose fabrications never reach the files, QA re-check after a fact is rejected, refusal without verified profile, unstructured-fact skipping |
| `tests/test_companies.py` | fraud-sign rules in German/English incl. negations ("we cover your fees"), legal-notice parsing, assessment rules, research against mocked website/GLEIF/RDAP (verified path, robots.txt respected without fetching, young domain + inactive entity, unrelated apply domain rejected), API end-to-end through the engine (name variants share a company, override needs a reason, audit), high-risk gate blocks resumes until reviewed, exclusive group, startup backfill and re-scan |
| `tests/test_applications.py` | form planning (no guessed salary/consent, saved answers), cover-letter fact-check, custom marketplace + no marketplace automation, **real headless Chrome** against a local form: prepare without sending, approval problems, submit with confirmation, CAPTCHA hand-over, unclear result, closed-window recovery, crash before submit; stale approval refused; Gmail OAuth/draft/send-after-approval/inbox sync with mocked Google |
| `tests/test_discovery.py` | BA / Greenhouse / Lever / Ashby / RSS parsing (mock network), no retry on 403/CAPTCHA, 429 back-off, robots.txt, normalisation, cross-marketplace de-duplication (and different cities kept apart), expiry and re-listing, freshness buckets, explained match score, exclusions, German-language penalty, alert-email parsing (LinkedIn/Indeed/StepStone), end-to-end discovery through engine and API with a blocked source, board take-down detection, freshness verification, alert import + description paste + resume guard, manual-import de-duplication, retro duplicate merge, scheduler interval/idempotency, exclusive agent group |

| `tests/test_crm.py` | frozen record + read-only archive + ZIP export, interview date with time zone, duplicates across marketplaces, search/filters |
| `tests/test_intelligence.py` | analytics from status history, "not enough data" until 5 per variant, experiments; interview prep only after a response, auto-start, fact-checked AI answers; mock-interview feedback; career evidence and evidence-cited advice |
| `tests/test_replies.py` | reply recipient = sender, placeholders block approval, standard answers used, Gmail send once in thread (In-Reply-To), edit withdraws approval, AI sentences fact-checked, your edit wins over a pending AI rewrite, no-reply senders refused |
| `tests/test_recruiter_posts.py` | post analysis (titles, company, address, job-seeker posts, missing address), invented recipient refused, post → vacancy → e-mail channel to the post's address |
| `tests/test_backup.py` | consistent DB snapshot + files, no secrets/token/browser profile, confined downloads |
| `tests/test_end_to_end.py` | one vacancy through every phase: match → documents → approval → send → frozen record → recruiter reply → status → interview prep → reply → analytics → backup → STOP/START without reprocessing |

Network: tests never touch the internet. `app.services.sources.base.transport_override`
is set to an `httpx.MockTransport`; scheduled discovery is disabled via env in `conftest.py`.

Security tooling (dev extras): `python -m pip_audit`, `python -m bandit -r app -q`; frontend `npm audit`.

Performance: checked with 6,000 fictional vacancies, 1,500 companies, 400 applications and 3,000 e-mails in a
scratch data dir — every dashboard request under ~0.4 s (Career Recommendations ~3 s on first load after the
vacancies change, then cached).

The launcher was additionally exercised end-to-end (real backend spawn, START, health
agent, STOP/shutdown) with a headless script.

## Adding an agent

1. Create `app/agents/<name>.py` subclassing `Agent` with typed input/output.
2. Use `ctx.save_checkpoint()` for resumable progress and `ctx.raise_if_stopping()` between steps.
3. Raise `PermanentError` for non-retryable problems.
4. Register in `agents/registry.py` (replace the `PlannedAgent` entry).
5. Add tests; update `IMPLEMENTATION_STATUS.md`.

## Conventions

* Do not rewrite UTF-8 source files with Windows PowerShell 5.1 `Get-Content`/`Set-Content`
  (it mis-decodes them as ANSI and corrupts characters like `·` and `…`). Use the editor
  tools or Python with `encoding="utf-8"`.

* HTTP handlers that write and also log/audit/enqueue must pass `db=db` so everything
  happens in **one** SQLite transaction (SQLite allows one writer).
* Never put personal data, documents or secrets in the repo (`data/` is git-ignored).
