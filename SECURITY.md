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

## Approval gates (enforced from Phase 6/8)

Submitting applications, sending email, accepting legal declarations, contacting a
recipient, and any external action involving your identity require an explicit approval
record. Approval-gated agents are marked `requires_approval` in the registry.

## Known limitations

* Data at rest (SQLite DB, uploaded documents) is protected by your Windows account and
  BitLocker if enabled — it is not separately encrypted.
* Any process running as your Windows user can read `data/api_token.txt`.
