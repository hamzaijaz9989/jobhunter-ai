# JobHunter AI

A local-first, multi-agent job-hunting system: it builds a verified Master Professional
Profile from your documents, and (in later phases) finds, scores and de-duplicates
vacancies, researches companies, tailors ATS-friendly resumes, prepares applications
for your approval, tracks every application immutably, and reads recruiter email.

**Mission:** maximise genuine interviews, not application volume. Nothing is invented,
nothing is sent or submitted without your explicit approval.

## Quick start (Windows 11)

```powershell
# one-time (creates backend\.venv, builds the dashboard, adds a Desktop shortcut)
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Shortcut
```

Then double-click **JobHunter AI** on the Desktop → **START JOBHUNTER**.
The dashboard opens at `http://127.0.0.1:8765`. Press **STOP JOBHUNTER** when done.

* Nothing runs at Windows startup. The engine only works between START and STOP.
* Closing the Control Center while running performs a graceful STOP first.
* After a crash or power-off, the next START recovers interrupted work from its checkpoint.

## First steps

1. **Settings → API keys**: add an Anthropic (Claude) key and/or Gemini key. Without a
   key, document analysis falls back to conservative heuristics (clearly flagged).
2. **Master Professional Profile → Upload documents**: add every resume version,
   certificates, project write-ups.
3. Press **Start**; the Profile Intelligence Agent extracts facts. Each fact carries a
   verbatim source quote; anything it cannot find in your document is dropped.
4. Review: verify, edit or reject facts, resolve conflicts between resume versions,
   fill missing information. **Only verified facts are ever used in generated documents.**
5. **Resume Library**: add a target vacancy (paste the full job description), pick a template
   (Modern / Classic / Compact) and language, and generate. You get an editable DOCX and a PDF,
   an ATS report (keyword coverage, genuine gaps) and a fact-check report.
6. **Job Search Configuration**: create a search profile (titles, locations, exclusions,
   threshold). **Job Marketplace Management**: enable sources and add company career boards.
   Press **Start** — discovery runs now and then every 6 hours while JobHunter is running.
   LinkedIn / Indeed / StepStone / XING / Wellfound: upload their job-alert emails in
   **Job Discovery → Import** (JobHunter never scrapes them).
7. **Company Research**: employers of relevant vacancies are checked automatically (website and
   Impressum, official register, domain age, fraud signs in the ad). Each vacancy shows a trust
   level; record your own LinkedIn / Handelsregister checks there. High-risk vacancies are
   blocked until you review the warning.

## Documentation

| File | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, agents, data model, lifecycle |
| [CONFIGURATION.md](CONFIGURATION.md) | `.env`, model routing, API keys, job sources |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Dev setup, tests, migrations, adding agents/sources |
| [SECURITY.md](SECURITY.md) | Threat model and controls |
| [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) | What works, what's tested, what's next |

API docs (while running): `http://127.0.0.1:8765/docs`.
