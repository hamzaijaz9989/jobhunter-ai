# Security & Privacy

## Threat model

Single user on a personal Windows laptop. Main risks: other software / web pages on the
same machine reaching the local API, credential leakage (Git, logs), malicious uploaded
files, and the AI fabricating qualifications or acting without consent.

## Controls in place (Phase 1–2)

| Control | Implementation |
|---|---|
| Network exposure | Backend binds `127.0.0.1` only; n8n and Ollama already loopback-bound. |
| DNS-rebinding defence | Host header must be `127.0.0.1`/`localhost`. |
| Authentication | Every `/api` call needs the session cookie (HttpOnly, SameSite=Strict) or `X-JobHunter-Token`. Token in `data/api_token.txt`, exchanged once via the launcher URL, then stripped from the address bar. |
| CSRF | SameSite=Strict cookie + JSON bodies. |
| Credential storage | Windows DPAPI (`CryptProtectData`), user-bound, `data/secrets.bin`. API is write-only for values. |
| Log hygiene | Keys named like key/token/secret/password/authorization/cookie are redacted before logging. |
| Upload validation | Extension allow-list, magic-byte check, size limit, DOCX structure + macro + zip-bomb checks, filename sanitisation, content-addressed storage. |
| Rate limiting | Per-route-group limit on mutating requests. |
| Security headers | `nosniff`, `X-Frame-Options: DENY`, `no-referrer`. |
| Audit trail | Append-only `audit_log` for secrets changes, uploads, profile verification, START/STOP. |
| No autostart | Nothing is registered in Startup, Run keys or Task Scheduler. |
| Git | `.gitignore` excludes `data/`, `.env`, secrets, OAuth files, DBs. |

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
  a note on where you got it). JobHunter never sends anything except an application you approved.

## Known limitations

* Data at rest (SQLite DB, uploaded documents) is protected by your Windows account and
  BitLocker if enabled — it is not separately encrypted.
* Any process running as your Windows user can read `data/api_token.txt`.
