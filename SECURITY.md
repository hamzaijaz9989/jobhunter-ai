# Security & Privacy

## Threat model

Single user on a personal Windows laptop. Main risks: other software / web pages on the
same machine reaching the local API, credential leakage (Git, logs), malicious uploaded
files, and the AI fabricating qualifications or acting without consent.

## Controls in place

| Control | Implementation |
|---|---|
| Network exposure | Backend binds `127.0.0.1` only and **refuses to start** on any other address unless `JOBHUNTER_ALLOW_NETWORK=true` is set explicitly; n8n and Ollama already loopback-bound. |
| DNS-rebinding defence | Host header must be `127.0.0.1`/`localhost`. |
| Authentication | Every `/api` call needs the session cookie (HttpOnly, SameSite=Strict) or `X-JobHunter-Token`. Token in `data/api_token.txt`, exchanged once via the launcher URL, then stripped from the address bar. |
| CSRF | SameSite=Strict cookie + JSON bodies. |
| Credential storage | Windows DPAPI (`CryptProtectData`), user-bound, `data/secrets.bin`. API is write-only for values. |
| Log hygiene | Keys named like key/token/secret/password/authorization/cookie are redacted before logging. |
| Upload validation | Extension allow-list, magic-byte check, size limit (never buffers more than the limit), DOCX structure + macro + zip-bomb checks, filename sanitisation, content-addressed storage. |
| Rate limiting | Per-route-group limit on mutating requests. |
| Security headers | Dashboard: Content-Security-Policy (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'self'`, no third-party origins). API: `Cache-Control: no-store` (personal data stays out of the browser cache). All: `nosniff`, `X-Frame-Options: SAMEORIGIN` (PDF preview), `no-referrer`. |
| Audit trail | Append-only `audit_log` for secrets changes, uploads, profile verification, START/STOP. |
| No autostart | Nothing is registered in Startup, Run keys or Task Scheduler. |
| Git | `.gitignore` excludes `data/`, `.env`, secrets, OAuth files, DBs. |
| Untrusted XML | Job-board RSS/Atom feeds are parsed with `defusedxml` (no entity expansion, no external entities). |
| Backups | Verified ZIP in `data/backups/`; secrets, API token, browser profile and logs are never included; download path confined to that folder; never deleted automatically; restore is manual. |

## AI honesty controls

* Extracted facts must be grounded in a verbatim source quote or they are dropped.
* Only **user-verified** facts are exposed to generators (`/api/profile/master`).
* Missing LLM → heuristic mode, flagged; never silent fabrication.
* Generated resumes: structural facts are copied from verified items, never written by the
  model; every AI sentence must cite verified items and pass the numbers / skills / names
  fact-check, otherwise it is replaced with the original verified wording. Genuine skill gaps
  are reported to you, never inserted.
* `X-Frame-Options: SAMEORIGIN` (was DENY) so the dashboard can preview PDFs in an iframe.

## Fraud protection (Phase 5)

* Every vacancy is scanned for fraud indicators; high-risk vacancies are hidden from
  Recommended and block tailored resumes and applications until you record a review
  (with a note, in the audit log). Trust overrides also require a reason and are audited.
* Company websites are fetched read-only with robots.txt respected; a refusal, CAPTCHA or
  rate limit is recorded as "could not check" and never worked around. LinkedIn,
  Handelsregister and review sites are not accessed automatically.
* Links found on company pages (e.g. LinkedIn) are stored, never opened by JobHunter.

## Approval gates (Phase 6)

* Submitting an application or sending an e-mail needs your explicit approval (checkbox +
  button, `confirm: true`), recorded in the audit log with a hash of exactly what you saw.
  The submit step re-checks that hash; any change afterwards withdraws the approval.
* Declarations and consent boxes are never ticked by JobHunter; you confirm each one.
* Salary, notice period, start date, work permit, diversity questions are filled only from
  answers you saved yourself, never guessed.
* A submission runs at most once (no retries). If JobHunter stops mid-way the application
  becomes "result unclear", never "submitted". "Submitted" needs evidence: the employer's
  confirmation page, the Gmail send result, a confirmation e-mail, or your own note.

## Browser automation (Phase 6)

* Runs in a separate Chrome profile (`data/browser-profile/chrome`, never in Git). You sign in to
  marketplaces there yourself; JobHunter never sees or stores those passwords.
* Only employer application pages are filled. LinkedIn, Indeed, StepStone, XING, Wellfound
  and your own added marketplaces are never automated (refused by the API); you apply there.
* CAPTCHAs, sign-in walls, changed forms and extra steps are handed to you, never bypassed.

## Gmail (Phase 6/8)

* OAuth with your own Google client, PKCE and a one-time state; scopes `gmail.readonly` and
  `gmail.compose` only (no delete, no settings). Token encrypted with DPAPI; Disconnect revokes it.
* The OAuth callback is the only unauthenticated endpoint besides health; it accepts only
  a state it issued in the last 10 minutes, once.
* Recipients come from the vacancy text, the sender of an e-mail you received, or you (with
  a note on where you got it). JobHunter never sends anything except an application or reply you approved.
* Replies: the recipient is fixed to the sender of the e-mail being answered (no-reply senders are refused);
  AI sentences are fact-checked against your verified profile and standard answers; accepting offers or
  terms is never drafted; [placeholders] block approval; approval is for the exact text (an edit withdraws
  it); an interrupted send is marked "check Gmail's Sent folder" and never retried automatically.

## Known limitations

* Data at rest (SQLite DB, uploaded documents) is protected by your Windows account and
  BitLocker if enabled — it is not separately encrypted.
* Any process running as your Windows user can read `data/api_token.txt`.

## Security review (Phase 10, 2026-12-18)

| Check | Result |
|---|---|
| Git history (all commits): API keys, OAuth tokens, private keys, databases, CVs, personal e-mail/phone | none found; author is the GitHub no-reply address |
| `pip-audit` (Python dependencies) | 0 known vulnerabilities |
| `npm audit` (dashboard dependencies) | 0 known vulnerabilities |
| `bandit -r app` (static analysis) | 1 medium (stdlib XML parsing of feeds) → fixed with `defusedxml`; 22 low reviewed: output escaping, labels flagged as "passwords", internal asserts, a fixed-argument `subprocess` call without shell that opens your own browser, best-effort cleanup `except: pass` |
| Manual review | added CSP, `no-store` on API responses, bounded upload reads, loopback bind guard; confirmed host allow-list, HttpOnly/SameSite=Strict session, constant-time token check, OAuth state + PKCE, path confinement of every file download |

Re-run: `cd backend; .venv\Scripts\python.exe -m pip_audit; .venv\Scripts\python.exe -m bandit -r app -q`
and `cd frontend; npm audit`.

## Your marketplace accounts (LinkedIn, Indeed, ...)

LinkedIn and Indeed restrict accounts that use bots, scrapers or browser automation. JobHunter is built so that
**its own traffic never reaches them** (`services/account_guard.py`, tested in `tests/test_account_guard.py`):

| Path | Protection |
|---|---|
| Job sources, company research, redirects | Every web request is checked before it is sent (redirects too); marketplace hosts (LinkedIn, licdn, lnkd.in, all Indeed domains, Glassdoor, XING, StepStone, Wellfound, Rozee, Mustakbil, Bayt and marketplaces you add) are refused. |
| JobHunter's automated browser window | Refuses to open marketplace pages, and aborts every request to LinkedIn/Indeed from inside employer pages ("Apply with LinkedIn" buttons, Indeed pixels), checked in real Chrome. A sign-in stored in that window is therefore never sent. |
| Sign-ins, "apply yourself" pages | Opened in your normal browser, which JobHunter cannot see or control. The old "Check sign-in" (which started the automated window) is removed. |
| Data from marketplaces | Only job-alert e-mails they sent you (read from Gmail, links never opened), text you paste (recruiter posts), and screen captures you take with the capture key. |
| Screen capture (1.1) | Runs outside the browser: one Windows screenshot of the window in front when you press the key, read by the offline Windows OCR engine. No extension, no script in the page, no request to LinkedIn; the screenshot is never saved, only the text. The key is off until you enable it and exists only while the backend runs; it receives one Windows hotkey message, it does not log keystrokes. |

What remains your responsibility: applying on LinkedIn/Indeed yourself at a normal pace, and not installing other
automation tools on those accounts.
