# Implementation Status

_Last updated: 2026-12-18 — version 1.0: all ten phases complete._

Legend: ✅ done & tested · 🟡 partial · ⬜ not started

## Phase 1 — Foundation ✅

| Item | Status | Evidence |
|---|---|---|
| Environment audit | ✅ | n8n `n8n_private` @127.0.0.1:5679 healthy; Ollama `qwen2.5:3b`; Python 3.12; Docker; Node.js installed (was missing) |
| Independent project, Git, `.gitignore` for personal data | ✅ | `Job Hunter/` only; n8n folder/volumes untouched |
| FastAPI backend, OpenAPI docs | ✅ | `/docs` |
| SQLite + SQLAlchemy + Alembic migrations | ✅ | `migrations/versions/0001_*` applied at startup |
| Orchestrator + durable task queue | ✅ | `test_lifecycle.py` |
| START/STOP (graceful, checkpoints, crash recovery, idempotency) | ✅ | `test_lifecycle.py` (7 tests) + launcher E2E |
| Control Center launcher + Desktop shortcut, no autostart | ✅ | Headless E2E: spawn → START → STOP → shutdown |
| Logs: JSONL file, activity feed, audit trail, notifications | ✅ | UI + tests |
| System health (DB, n8n, Ollama, model keys) | ✅ | UI + launcher |
| React dashboard: all 15 sections; unbuilt ones explicitly "Not yet implemented" | ✅ | Browser check |
| Security: loopback, host check, session auth, DPAPI secrets, redaction, rate limit | ✅ | `test_security.py` (6 tests) |
| Model router (Claude / Gemini / OpenAI / Ollama, fallback) | ✅ | live with your Gemini key + local Ollama (2026-12-18); room for Gemini "thinking" tokens; empty or malformed-JSON replies fall through to the next model (`test_malformed_json_reply_falls_through_to_next_model`) |

## Phase 2 — Professional Intelligence ✅

| Item | Status | Evidence |
|---|---|---|
| Upload with validation (PDF/DOCX/TXT/MD) & SHA-256 dedupe | ✅ | `test_profile.py` |
| Text extraction (pypdf, python-docx) | ✅ | DOCX/TXT tested; PDF path implemented, scanned PDFs flagged (no OCR) |
| LLM structured extraction | ✅ | run on your CV with Gemini: 34 facts proposed, 0 ungrounded; you verified 39 facts |
| Heuristic fallback extraction | ✅ | tested, flagged low-confidence |
| Grounding check (anti-fabrication) | ✅ | tested |
| Consolidation: duplicates, conflicts, missing info | ✅ | tested |
| Verification UI (verify / edit / reject / add / bulk / resolve conflicts) | ✅ | UI checked in browser |
| Verified-only master profile API | ✅ | tested |
| Resume library with version history | ✅ | delivered in Phase 3 |

## Phase 3 — Resume Creator ✅

| Item | Status | Evidence |
|---|---|---|
| Target vacancies (manual entry, original JD stored permanently) | ✅ | `POST /api/jobs`; Phase 4 discovery will fill the same table |
| Vacancy analysis: required / preferred skills, seniority, years, language | ✅ | heuristic tested; LLM path grounded (keywords must occur in JD), used live with Gemini |
| Resume assembly from verified facts only, relevance ranking | ✅ | `test_assemble_uses_only_verified`, unstructured facts skipped with a warning |
| AI tailoring (rephrase + summary with per-sentence citations) | ✅ | tested with a simulated fabricating model; run live with Gemini for CloudSEK (CV v2: 0 issues, 0 reverted; letter v4: 2 unsupported sentences removed) |
| QA & Risk fact-checker (numbers, skills, names, citations, tampered titles/dates) | ✅ | `test_fact_check_reverts_fabrications`, lying-LLM test |
| Style QA (clichés, repeated openers, long bullets, keyword stuffing) | ✅ | advisory warnings |
| Templates: Modern, Classic, Compact; EN + DE headings | ✅ | rendered & visually checked in browser |
| DOCX (editable) + PDF output | ✅ | read back with python-docx / pypdf in tests |
| ATS readability check on rendered files + JD comparison (coverage, genuine gaps) | ✅ | tested; shown in UI |
| Resume library: immutable files, unique names, versions, SHA-256, profile hash, traceable to vacancy | ✅ | tested |
| Approve / archive / re-check facts / new version | ✅ | QA re-check flags resumes after a fact is rejected (tested) |
| Resume Library UI with PDF preview, downloads, ATS + fact-check reports | ✅ | browser check on demo data |
| Spelling/grammar check | ✅ | report-only (never rewrites facts): offline checks + model proofreading whose findings must quote the document; shown next to each document (`tests/test_proofread.py`) |

Known limitations: the deterministic (no-AI) mode reuses your verified wording and
only reorders/selects it — it cannot write a summary unless your profile has a verified
`summary`. Generic soft-skill words are not matched as keywords unless they are in the
vocabulary.

## Phase 4 — Job Discovery ✅ (Adzuna 🟡)

| Item | Status | Evidence |
|---|---|---|
| Source plugin system, central rate limiting, block/CAPTCHA/robots handling | ✅ | `test_http_never_circumvents_blocks`, `test_feed_respects_robots` |
| Bundesagentur für Arbeit (search, details, re-verification) | ✅ | live run on demo data; mock tests. Unofficial-but-public service — may change |
| Arbeitnow (official public API) | ✅ | live smoke test; mock tests |
| Adzuna (official API) | 🟡 | built; **needs your free key — not exercised** |
| Company boards: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee; RSS/Atom feeds | ✅ | live smoke test (Greenhouse, Ashby, SmartRecruiters, Recruitee); mock tests incl. Lever, RSS |
| LinkedIn, Indeed, StepStone, XING, Wellfound | ✅ import-only | alert-email (.eml) import + paste; no automated access by design. Gmail import → Phase 8 |
| Add Job Source (per company board / feed), enable/disable, dry-run test, delete without history | ✅ | API tests; Marketplaces page |
| Search profiles (titles, locations, radius, work mode, exclusions, max age, threshold, sources) | ✅ | API + UI |
| Full vacancy snapshot (original description, raw payload, first/last seen, publication date) | ✅ | stored per listing |
| Duplicate detection across marketplaces with recorded reasons; retro merge agent | ✅ | `test_cross_marketplace_dedupe_and_expiry`, `test_duplicate_agent_merges_existing_duplicates` |
| Freshness: new/fresh/aging/stale/expired, board take-down detection, BA/Greenhouse re-verification | ✅ | tested end-to-end |
| Match score 0–100 with transparent breakdown (verified facts only) | ✅ | `test_match_score_is_explained`; low-confidence flag when no skill keywords / no description |
| Scheduler while running (interval from last run), agents in the `jobs` group never overlap | ✅ | `test_scheduler_counts_from_last_run_and_never_doubles`, `test_discovery_agents_never_run_concurrently` |
| UI: Job Discovery, Recommended Jobs, Job Search Configuration, Job Marketplace Management | ✅ | browser check on demo data with real BA/Arbeitnow results |
| Overview metrics: jobs discovered, relevant, shortlisted | ✅ | real counts; the rest stay "not available" until their phase |

Found and fixed during the live check: a manual run and the first scheduled run executed
in parallel (duplicate requests to the source) → exclusive agent group + interval counted
from the last run; vacancies without recognisable skill keywords scored too generously →
neutral value lowered and flagged low-confidence.

Known limitations: matching is keyword-based (a vacancy describing a skill in other words
is not credited); "max age" uses the first publication date; Arbeitnow cannot be
re-verified, so its listings only expire when another source or a board says so.

## Phase 5 — Company Intelligence ✅ (Wikidata 🟡 needs your contact)

| Item | Status | Evidence |
|---|---|---|
| Company records linked to every vacancy (name variants merged), backfill of existing jobs | ✅ | `test_company_research_end_to_end`, `test_startup_links_and_rescans_stored_vacancies` |
| Website + legal notice check (register number, court, VAT ID, company named, LinkedIn link) | ✅ | mocked tests; live: N26, Zalando, NOX WHITE, PerZukunft |
| GLEIF official register lookup (by register number, else unique exact name) | ✅ | mocked tests; live: N26 SE, Zalando SE, Personio, Hays, FourEnergy |
| Domain age via RDAP | ✅ | live (.com); `.de` dates are not published by DENIC |
| Wikidata (size, founding year, official site) | 🟡 | built and tested offline; **off until you add a contact** in Settings (Wikimedia policy) |
| LinkedIn presence, employees, Handelsregister, reviews | ✅ manual | no permitted automated access: links + recorded checks on the Company Research page |
| Vacancy fraud signs (payment demands, money mules, cheque scams, early ID/bank requests, crypto, messenger-only, free-mail, domain mismatch, agency info) | ✅ | `test_vacancy_scan_finds_fraud_signs_without_false_alarms` |
| Trust levels: Verified / Appears legitimate / Needs verification / Suspicious / High risk, with reasons and summary | ✅ | `test_assessment_rules`, `test_research_*` |
| High-risk gate: hidden from Recommended, tailored resume refused until you review (audited) | ✅ | `test_high_risk_vacancy_needs_explicit_review`; checked in the browser |
| Your overrides (reason required) and manual checks, audited | ✅ | API test |
| UI: Company Research page; trust column, filter and Employer check card on vacancies; Settings card | ✅ | browser check on demo data |

Live check (fictional profile, real public vacancies): 7 employers researched with real
requests (1–5 each): 4 appear legitimate, 3 need verification, none flagged. A made-up
"Finanzagent" ad was flagged high risk with quoted evidence.

Known limitations: Bundesagentur listings carry no employer website, so for those the
website comes from e-mail addresses in the ad, Wikidata or you; GLEIF name matching is
exact, so e.g. "PricewaterhouseCoopers GmbH WPG" (registered with the long form
"Wirtschaftsprüfungsgesellschaft") stays "needs verification"; fraud detection is
rule-based and catches typical patterns, not every scam.

## Phase 6 — Application Engine ✅ (+ Gmail from Phase 8)

| Item | Status | Evidence |
|---|---|---|
| Cover letters (EN/DE, DOCX + PDF) from verified facts only; AI draft is fact-checked sentence by sentence, unsupported sentences dropped, deterministic fallback | ✅ | `test_cover_letter_is_fact_checked` |
| Applications with status history, timeline and audit; one active application per vacancy; high-risk vacancies refused | ✅ | API tests |
| Employer application forms: real Chrome (Playwright) reads the form, fills it from your verified profile, documents and **your saved answers**, screenshots the preview **without sending** | ✅ | `test_employer_form_prepared_approved_and_submitted_in_real_browser` (real headless Chrome against a local test form) |
| Never auto-filled: salary, notice period, start date, work permit, gender/diversity, "company" fields; declarations/consent never ticked — you confirm each one | ✅ | `test_form_plan_uses_only_verified_facts_and_your_answers` |
| Approval screen: every answer, its source, the documents, the screenshot; approval frozen as a snapshot hash — any later change withdraws it | ✅ | tests + browser check |
| Submission only after approval; a changed form, sign-in wall, CAPTCHA, missing submit button or extra step is handed to you; no confirmation → "result unclear", never "submitted"; never submitted twice (crash → "result unclear") | ✅ | `test_captcha_is_handed_over_…`, `test_submit_refuses_without_valid_approval`, `test_closed_browser_window_…` |
| Marketplaces — now (Pakistan & remote): LinkedIn, Indeed Pakistan, Rozee.pk, Mustakbil.com, Bayt.com, Wellfound; later (Germany, parked): StepStone, XING: accounts page, you sign in yourself in your normal Chrome (Google blocks sign-in in automated browsers); listing opened in your Chrome, you apply, then "I submitted it" with a note | ✅ manual by design | their terms forbid bots; marketplace URLs are refused for automation (tested) |
| Add your own job marketplace (domains, job-link pattern validated against an example, alert senders, sign-in page) — recognised in imports and alerts | ✅ | `test_custom_marketplace_and_no_marketplace_automation` |
| Gmail: OAuth (PKCE, one-time state), read + compose scopes only; application e-mail as Gmail draft with resume + cover letter; sent only after approval; recipient must come from the vacancy, a received e-mail or you (with a note) | ✅ | `test_gmail_connect_send_after_approval_and_inbox_sync` (mocked Google endpoints) |
| Inbox: recruiter replies classified (interview, rejection, documents request, confirmation, job alert), linked to applications, status updated; job-alert e-mails become vacancies; reading never sends | ✅ | same test |
| UI: Applications (approval screen, standard answers), Apply on vacancies, Marketplace accounts + Add marketplace, Gmail card in Settings, Inbox | ✅ | browser check on demo data (fictional profile, local test form) |

Known limitations: single-page forms only — multi-step forms and forms behind a sign-in are
prepared up to that point and handed to you; JavaScript-heavy custom widgets (e.g. searchable
drop-downs) may need you; Gmail is untested against the live Google service until you create
your OAuth client (Testing mode refresh tokens expire after 7 days — reconnect then).

## Phase 7 — Application CRM ✅

| Item | Status | Evidence |
|---|---|---|
| Frozen record on submission: vacancy as it was (title, location, work arrangement, full original description, links, marketplace, listing ids, discovered/posted dates, match score), company research + trust assessment, method, form answers, approval snapshot, submission evidence | ✅ | `test_submission_freezes_record_and_archives_exact_files` |
| Immutable document snapshots: read-only copies of the exact resume (PDF + DOCX), cover letter, e-mail and screenshots, with SHA-256; downloads serve the archived copy after submission even if the original changes | ✅ | same test (original edited afterwards → archived copy unchanged) |
| Applications submitted before Phase 7 are frozen the first time you open them | ✅ | backfill in `GET /api/applications/{id}` |
| Status tracking: discovered → shortlisted → awaiting approval → approved → applied → response → interview scheduled (with date) → interview completed → offer / rejected / withdrawn / listing expired; timestamped history | ✅ | tests + pipeline counts in the UI |
| Search: company, job title, job description, your notes, recipient, linked recruiter e-mails; filters: status, marketplace, location, date applied; sort; paging | ✅ | `test_search_and_filters` |
| Duplicate applications across marketplaces (same company + near-identical title, Pakistani legal suffixes like Pvt Ltd handled) need your confirmation | ✅ | `test_duplicate_across_marketplaces_needs_confirmation` |
| Your notes per application (searchable, not part of the frozen record) | ✅ | test |
| Download the full record as ZIP (record.json, history, e-mails, job description, archived files) | ✅ | test + demo check |
| UI: Application History page with pipeline, search/filters, frozen record, archived copies, interview date, notes, export | ✅ | browser check on a demo instance with fictional data |

## Phase 9 — Advanced Intelligence ✅

| Item | Status | Evidence |
|---|---|---|
| Interview preparation stays inactive until an application gets a response, interview invitation, interview or offer (counted from its history: a later rejection does not erase an interview) | ✅ | `test_interview_prep_only_after_response_and_answers_are_fact_checked` (409 before, auto-queued after) |
| Starts automatically on the status change (also when a recruiter e-mail moves the status) | ✅ | same test |
| Uses the exact job description from the frozen record, the archived resume files, company research and the requirement analysis | ✅ | same test (job description = frozen copy) |
| Likely, role, technical/practical, behavioural and gap questions, plus questions to ask the company (company-specific when research exists; region/time-zone question for remote-region roles) | ✅ | test + demo check |
| Suggested answers use only verified facts: each AI sentence is fact-checked like a cover letter; fabricated claims are removed (count shown). Without a model: talking points from your verified profile, and honest guidance for requirements you don't meet | ✅ | same test (a sentence claiming a made-up employer/team size is removed; an unknown-tool question to ask is dropped) |
| Mock interview: offline feedback (length, Situation-Action-Result, mentions the skill asked about, filler words, claims not in your verified profile) + optional AI coach as a task (respects START/STOP) | ✅ | `test_mock_interview_feedback` + demo check |
| Career development: missing skills/tools ranked by how many relevant vacancies ask for them (required vs nice-to-have, example vacancies), experience level vs stated years, certifications and languages mentioned, requirements missing in rejected applications | ✅ | `test_career_evidence_and_advice_cite_evidence` |
| AI advice (projects, portfolio, learning, certifications) must cite evidence keys; anything without evidence is dropped and listed; nothing is added to your profile | ✅ | same test |
| Analytics: submitted, response / interview / offer rates, interview conversion, median days to first response | ✅ | `test_analytics_counts_reached_stages_and_needs_enough_data` |
| Breakdowns by resume version, cover letter, channel, marketplace, job title / search profile, industry (keyword-detected), time since posting, match score, your experiment tags; company response patterns; follow-up list (14+ days, no response) | ✅ | same test + demo check |
| Experiments: tag an application with the approach you are testing; a difference is only reported with ≥ 5 applications per variant and ≥ 15 points gap, and is labelled a hint, not proof | ✅ | same test (2 → "not enough data"; 5 vs 5 → reported) |
| UI: Interview Preparation (with mock interview), Career Recommendations, Application Analytics pages; experiment field on Application History | ✅ | browser check on a demo instance with fictional data |

Limits: industry is detected from keywords in the vacancy/company text (“Other / unclear” when nothing
matches). With few applications the analytics are a log, not a verdict — the page says so.

## Phase 8 completion — Recruiter reply drafts ✅

| Item | Status | Evidence |
|---|---|---|
| Draft a reply to a received e-mail; recipient fixed to its sender; no-reply senders refused | ✅ | `test_reply_needs_your_input_approval_and_is_sent_once_in_thread`, `test_no_reply_senders_are_refused` |
| Plain reply at once; AI version as a task, sentences fact-checked against verified facts + your standard answers; accepting terms never drafted | ✅ | `test_edit_withdraws_approval_and_ai_draft_is_fact_checked` |
| Questions only you can answer (times, salary, start date) become [placeholders]; approval refused until filled; standard answers fill them verbatim | ✅ | same tests |
| Approval-controlled sending through Gmail, same thread (In-Reply-To), exactly once; edit withdraws approval; your edit wins over a pending AI rewrite; interrupted send never retried | ✅ | tests above + `test_your_edit_wins_over_a_pending_ai_rewrite` |
| UI: Reply panel on the Inbox page | ✅ | browser check on demo data |

## Phase 10 — Final Integration ✅

| Item | Status | Evidence |
|---|---|---|
| Last placeholder agent replaced: LinkedIn Recruiter Opportunity agent (brief §14) from posts you paste; recipient only from the post text; job-seeker posts refused; e-mail channel proposed | ✅ | `test_recruiter_posts.py` (2) + browser check |
| End-to-end test through every phase (match → documents → approval → Gmail send → frozen record → recruiter reply → status → interview prep → reply → analytics → backup → STOP/START without reprocessing) | ✅ | `test_end_to_end.py::test_whole_journey` |
| Performance at volume (6,000 vacancies, 1,500 companies, 400 applications, 3,000 e-mails): every dashboard request < 0.4 s; Career Recommendations 42 s → 3 s first load, 34 ms cached; system status 0.7 s → 9 ms | ✅ | benchmark on fictional data in a scratch folder (DEVELOPMENT.md) |
| Security review: git history scan, `pip-audit`, `npm audit`, `bandit`, manual review; fixes: defusedxml, CSP, no-store, bounded uploads, loopback bind guard | ✅ | SECURITY.md "Security review"; `test_phase10_hardening` |
| Robustness fixes found on the way: reply draft could stay "sending" after a failed pre-send step; recording a sent e-mail crashed if a sync had already stored it (also for applications) | ✅ | covered by reply + end-to-end tests |
| Backup: verified ZIP from Settings or the Control Center, no secrets, manual restore documented | ✅ | `test_backup_contains_data_but_no_secrets` + browser check |
| Documentation: README, ARCHITECTURE, CONFIGURATION (replies, backup/restore, ALLOW_NETWORK), DEVELOPMENT (all suites, tooling, performance), SECURITY (review), this file; version 1.0.0 | ✅ | |

## 1.0.1 — account protection, accuracy, speed ✅

| Item | Status | Evidence |
|---|---|---|
| Central guard: no request from JobHunter to LinkedIn/Indeed/other marketplaces (HTTP + redirects + automated browser incl. embedded widgets); old cookie check removed | ✅ | `test_account_guard.py` (real Chrome) |
| E-mail sorting: newsletters, social notifications, marketing and spam no longer "recruiter"; job-alert digests no longer "interview"; "thanks for applying"/"your application was sent" recognised; one-time re-sort of stored labels (never of mail linked to an application, never hiding a possible interview) | ✅ | `test_inbox_classify.py` (18), dry run on the live inbox: 11 of 72 labels corrected |
| AI models that fail with "retired"/"quota"/"overloaded" are skipped for a while instead of being retried on every call; Gemini client reused | ✅ | `test_failing_models_are_skipped_for_a_while` |
| Ollama model list cached 60 s (Settings page 1.25 s → ~0.05 s) | ✅ | timing |
| Closed browser window reopens instead of failing; harmless Windows disconnect errors kept out of the log | ✅ | log review |

## 1.1 — capture hiring posts from your screen ✅

You scroll LinkedIn (or any site) yourself; JobHunter never touches it.

| Item | Status | Evidence |
|---|---|---|
| Capture key (Ctrl+Alt+Z; Z/J/K/Q/S selectable), off until you switch it on in Job Discovery. One press = one screenshot of the window in front (never the whole desktop), read with the offline Windows OCR engine; the image is discarded, only the text is stored (`post_captures`, migration 0010) | ✅ | `test_capture_key_press_takes_one_capture` (real Windows key registration; the press is simulated without injecting keystrokes) |
| Paste a screenshot instead (Win+Shift+S, then Ctrl+V on Job Discovery); PNG/JPEG only, 15 MB and 40 MP limits | ✅ | `test_pasted_screenshot_is_read_and_analysed`, `test_paste_rejects_non_images_and_blank_screens` |
| LinkedIn buttons, counters, menus and "…see more" removed from the text (OCR misreads like "lw" for "1w" too) | ✅ | `test_clean_text_drops_linkedin_buttons_and_counters` |
| A tall post captured in two presses (within 45 s, overlapping lines) is joined into one; the same post twice is recognised | ✅ | `test_tall_post_in_two_presses_is_joined`, `test_merge_joins_two_overlapping_captures_only` |
| Review list: each capture analysed like a pasted post (role, company, e-mail, location, hiring or not, warnings); correct OCR mistakes, then "Add as vacancy" with exactly the same rules (recipient must be in the post) | ✅ | `test_capture_becomes_vacancy_with_the_same_rules` |
| Only the post in the middle of the feed is read: the centre column is found from where the text lines start, the post cards from the screenshot itself (light and dark mode); your profile on the left, ads on the right (even "See who's hiring"), the previous and next post and "X likes this" are ignored. The middle post wins even if another post says hiring. A snip of one post is read completely | ✅ | `test_feed_capture_keeps_only_the_middle_post` (light/dark), `test_the_middle_post_wins_even_if_another_one_says_hiring`, `test_a_snip_of_one_post_is_read_completely`, `test_hotkey_on_a_feed_window_stores_only_the_middle_post` |
| Posts that say "Apply now: 03xx…" : phone numbers are read (salaries and times are not), the poster's name is filled in from "Name • 3rd+", and you are told to call or WhatsApp yourself (JobHunter never does) | ✅ | `test_phone_numbers_are_read_but_salaries_and_times_are_not` |
| No network use at all while capturing and reading | ✅ | `test_capture_makes_no_network_requests` |
| Clear captured text | ✅ | `test_clear_removes_captured_text` |

Not included on purpose: continuous watching of the screen, reading LinkedIn pages automatically, sending DMs or
invites. OCR language follows Windows (English installed here); other languages need a Windows language pack.

## 1.2 — Find on LinkedIn ✅

New page "Find on LinkedIn": the searches you would type yourself, written from your search profiles.

| Item | Status | Evidence |
|---|---|---|
| Hiring-post searches per group of 3 titles: hiring wording and "send your CV" wording, your cities or remote, newest first, last 24 h or week; "open to work", "looking for a job" and your excluded words filtered out in the query | ✅ | `test_plan_covers_posts_jobs_recruiters_and_indeed` |
| LinkedIn Jobs searches per title group and city (plus remote for Pakistan), newest first; recruiter searches (talent acquisition, HR, recruiters in your field) and "#hiring" posts near you; the same job searches on Indeed Pakistan | ✅ | same test |
| Settings: period, number of titles, which kinds | ✅ | `test_settings_change_the_plan` |
| Daily checklist: "Open next search", opened searches marked, a new list every day; a post captured within 30 min after opening a search counts for that search, and searches that found posts move up | ✅ | `test_daily_checklist_and_what_worked`, `test_searches_that_found_posts_move_up` |
| JobHunter only builds links: no request to LinkedIn; links open in your browser without telling LinkedIn where they came from (noreferrer) | ✅ | `test_finder_never_contacts_linkedin` |

Not built on purpose: a browser extension that reads LinkedIn, automatic searching or scrolling. LinkedIn's User
Agreement bans scraping plug-ins and restricts accounts that use them.

## Not available / your decisions

* LinkedIn, Indeed, StepStone, XING, Wellfound: no automated access by design (their terms) — job-alert
  e-mail import and manual application with prepared documents instead.
* Cloudflare / CAPTCHA pages are always handed to you.
* Gmail is untested against the live Google service for *sending replies* until you use it (mocked in tests);
  the live connection and inbox sync were checked earlier.

## What you need to configure

1. Anthropic API key (recommended) and/or Gemini key — Settings → API keys.
2. Upload your resumes and verify the extracted facts.
3. Create a search profile (Job Search Configuration) and review sources (Job Marketplace Management).
4. Optional: free Adzuna developer key (`adzuna_app_id`, `adzuna_app_key`), then enable Adzuna.
5. Optional: a contact (e-mail or URL) under Settings → Company research to enable Wikidata lookups.
6. Gmail: your own Google OAuth client (CONFIGURATION.md §5), then Settings → Gmail → Connect.
7. Marketplace accounts: Job Marketplace Management → Open sign-in, sign in yourself.
8. Applications → Your standard answers (notice period, start date, work permit, salary).

## Test summary

`backend: 149 passed` (`python -m pytest -q`, 2026-12-19). Frontend: type-checked production build.

## Pakistan focus (2026-12-18)

| Item | State | Notes |
|---|---|---|
| Job search sources for Pakistan: Remotive, Himalayas (official free APIs; remote jobs open to candidates in Pakistan) | ✅ tested with mocked replies (`tests/test_remote_sources.py`) | Remotive feed cached 5 h (their limit ~4/day); jobs link back to the source |
| Bundesagentur, Arbeitnow (Germany) | parked: off by default, can be switched on again | |
| Rozee.pk, Mustakbil, Bayt, Indeed Pakistan | link recognition + alert e-mails only | no public search API that allows automated use |
| Job-board vacancies (Himalayas, Remotive) | apply yourself on the board, or paste the employer's own application page on the vacancy and JobHunter fills that form | job-board pages are never automated as employer forms (tested) |
| Remotive | ✅ working, but its free public feed is only ~13 listings (checked live 2026-12-18) | finding 0 matches is normal |

## Completion pass (2026-12-18)

- Spelling/grammar check for CVs and cover letters (report-only).
- Employer application page can be set on any vacancy (job-board listings → real employer form).
- Preparing an application again attaches the newest CV and cover letter.
- Malformed model JSON → next model is tried; Gemini thinking-token headroom (fixes empty replies).
- Migration 0006 shortens long "Remote (55 countries…)" locations; pages stack on narrow windows.

Still open in Phases 1–6 (need you, not code): Adzuna key (optional), Wikidata contact (optional),
Gmail reconnect every 7 days while the OAuth app is in Testing mode.

