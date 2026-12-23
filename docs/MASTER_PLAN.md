# Resumeit Master Plan (v2)

Audience: the owner and any AI coding agent (Claude Code, Cursor, Codex) that will execute this plan.
Read `AGENTS.md` first (project map, rules). Read `docs/PLAN.md` section 1 (non-negotiable rules). This file is the next-phase roadmap: `docs/PLAN.md` items A-H are all done.

Status (2026-12-23): P0, P1 and P2 are done except the items marked *skipped* or *partly* in section 13. P3 is skipped, P4 waits until the app goes public. Sections 1 to 12 describe the original proposal; where they differ, section 13 and `AGENTS.md` are right.

---

## 0. Purpose, scope, principles

### 0.1 Goal
Resumeit must work **correctly and predictably** for its owner today, and be **safe for strangers** if the owner makes it public later. "Works perfectly" is defined by measurable targets in section 0.4, not by feel.

### 0.2 Product in one paragraph
A user uploads a resume. The app parses it into a profile, scrapes jobs, computes free (no-AI) facts per job, and lets the user choose jobs. For each chosen job, an AI rewrites the resume using **only facts already in the profile**. The result is validated in code, fitted to one page, and exported as PDF/DOCX. The user reviews and applies **by hand**.

### 0.3 Non-negotiable rules (inherited, never trade away)
| # | Rule | Enforced by |
|---|---|---|
| R1 | Never auto-apply (no forms, emails, Easy Apply). "Applied" is set only by a user click. | No such code path; `POST /api/jobs/{id}/track` is the only writer; tests in `test_plan.py` |
| R2 | No invented facts in a resume. | `app/guard.py` (code), plus the prompt |
| R3 | One page (two only if the 2nd page is at least ~30% full). | `resume.fit_one_page`, `export.save_fit` |
| R4 | Local by default (127.0.0.1). Public hosting is explicit. | `local_only` middleware in `app/main.py` |
| R5 | Finding jobs spends no AI calls unless the user asks. | `auto` flag, Build button |

Any task in this plan that conflicts with R1-R5 is wrong and must not be built.

### 0.4 Measurable targets (definition of "works perfectly")
| ID | Target | How it is measured |
|---|---|---|
| T1 | 100% of delivered resumes pass the truth guard | guard runs on every build; red-team corpus (P1) |
| T2 | 0 delivered resumes over 2 pages; >=95% of builds are exactly 1 page on the golden set | golden suite with `pypdf` page count |
| T3 | Every failure is visible (job `error` + `issues` row). Zero silent failures | fault-injection tests (P2) |
| T4 | A provider outage (timeout, 429, 5xx) never crashes the server or loses data | fault-injection tests |
| T5 | Parse accuracy on the eval set: name/email/phone >=98%, skills >=90%, experience entries >=90% | `tests/eval/parse` (P1) |
| T6 | Seniority/location flags: precision and recall >=90% on the labelled JD set | `tests/eval/jobs` (P1) |
| T7 | Public mode: a user can never read or change another user's data | isolation tests, every route (P4) |
| T8 | Jobs page usable with 5,000 stored jobs (first paint < 1.5 s on a normal laptop) | pagination + perf test (P3) |

### 0.5 Engineering principles
1. Trust before features. New features wait until safety and tests for existing ones are solid.
2. Fail loudly and locally. Reject early (empty profile, no AI configured) before spending an AI call.
3. Small reversible steps. One task = one PR = tests green. Every schema change has a migration and a rollback note.
4. Boring technology. Keep FastAPI + SQLite + vanilla JS until a measured need says otherwise (see ADRs, section 9).
5. Explainable filters. No opaque AI score may hide or rank jobs. Filters are text/regex facts the user can see.
6. Privacy by default. Resume text goes only to the chosen AI provider. Never into logs, error messages, analytics.

---

## 1. Current architecture (as audited)

### 1.1 Component view
```
Browser (static/index.html, vanilla JS, polls /api/jobs + /api/status)
   |  HTTP/JSON
   v
FastAPI app (app/main.py, ~700 lines)
   |-- local_only middleware: Host check, optional Basic auth (APP_PASSWORD), Origin check on writes
   |-- routes /api/*: profile, search, jobs, tailor, queue, track, diff, cover, backup, saved-search, chat
   |-- ThreadPoolExecutor pool(2) bulk queue + fast_pool(2) single clicks; _futs dict (in memory)
   |
   |-- resume.py   parse (PDF/DOCX/TXT -> profile JSON), relevance(), tailor prompt, 7 HTML templates, PDF/DOCX render, fit_one_page
   |-- guard.py    truth_problems(r, profile) -> check() raises ValueError
   |-- ai.py       complete()/complete_json() over: claude_cli | anthropic | openai | gemini | opencode
   |-- scrape.py   JobSpy wrapper (one term x site at a time)   boards.py  key-less APIs (remotive, arbeitnow, remoteok, jobicy)
   |-- flags.py    years/US-only/clearance/sponsorship, my_years(), is_senior()
   |-- details.py  salary, work mode, job type, region, location_ok, age
   |-- fetch.py    read a job posting from a URL
   |-- export.py   writes jobs/<date>/<company_title>/resume.pdf|docx|html
   |-- diff.py, cover.py, scan.py (daily scan), mcp_server.py
   v
SQLite data/resumeit.db  (tables: kv, jobs, issues; one global lock, new connection per query)
Filesystem jobs/<date>/...   Headless Chromium (PDF)   External: AI providers, job sites
```

### 1.2 Data flow today (single user)
```
upload file/text
  -> resume.parse_profile -> kv["profile"]  (one global profile)
search (user clicks / daily scan)
  -> scrape.scrape / boards -> INSERT jobs (dedupe by url, then title+company)
  -> _score_fit (skills matched)  _score_req (years/US/clearance)  _score_info (salary/mode/type/tags)   [all free]
GET /api/jobs
  -> adds senior, region, location_ok, min_years (using flags.my_years) -> UI filters/sort
user clicks Build
  -> _queue: skip jobs with zero skill overlap (status 'skipped', no AI call)
  -> pool.submit(_tailor)
_tailor(job):  status 'tailoring'
  -> resume.tailor (AI) -> resume.validate -> guard.check ; on ValueError retry once with the reason
  -> UPDATE jobs status='done', resume, match
  -> export.save_fit (render, fit to page, write files) ; failure here records an issue but keeps the resume
  -> on any exception: status='error', error text, issues row
user reviews diff -> downloads PDF/DOCX -> applies by hand -> clicks Track
```

### 1.3 Job status state machine (today)
```
new -> queued -> tailoring -> done
                          \-> error
new -> skipped (low match)
restart: queued|tailoring -> new   (in-memory queue is lost; not resumed)
tracking (separate column): applied | interview | rejected | offer   (user only)
```

### 1.4 Findings that drive this plan
| ID | Finding | Evidence | Severity |
|---|---|---|---|
| F1 | One global profile; `jobs.url` is globally UNIQUE; no `user_id` anywhere. Public hosting would mix everyone's data. | `app/db.py` schema; `kv_get("profile")` | Critical if public |
| F2 | Public hosts accept any Host header, and with no `APP_PASSWORD` there is no auth at all. | `local_only`, lines 36-42 | Critical if public |
| F3 | CI workflow file lives at `tests/tests.yml`, not `.github/workflows/`. CI likely never runs. | repo tree | High |
| F4 | Guard misses *reworded* claims (contributed -> led), scope inflation (team of 3 -> "led a team"), and invented years in the summary. | `app/guard.py` checks only skills, identity, companies, titles, dates, education, certs, numbers | High |
| F5 | Anthropic/OpenAI paths have no retry, backoff, or 429 handling. Only Gemini has model fallback. No per-run call cap. | `app/ai.py` | High |
| F6 | `fetch.py` reads arbitrary URLs: SSRF risk when hosted (internal IPs, cloud metadata). | `app/fetch.py` | High if public |
| F7 | `POST /api/folder` and `/api/jobs/{id}/folder` open a folder on the server's OS; meaningless or unsafe when hosted. | `main.py` `_open` | Medium |
| F8 | Queue is in memory; restart silently turns queued jobs back to `new`. Not recorded in `issues`. | `main.py` line 51 | Medium |
| F9 | Schema migration is an ad-hoc `ALTER TABLE` loop; no version number. | `db.init` | Medium |
| F10 | `index.html` is ~3,400 lines (HTML+CSS+JS), `main.py` ~700 lines mixing routes, queue, auth. Hard to change safely. | wc -l | Medium (maintainability) |
| F11 | Hosted disk may be ephemeral (Render free tier): `data/` and `jobs/` can vanish. Backup is manual. | `render.yaml`, `/api/backup` | High if hosted |
| F12 | Windows Task Scheduler is the only scheduler; nothing for hosted/Linux. | `scripts/`, `scan.py` | Low |
| F13 | `GET /api/jobs` returns the full list; the UI re-renders all rows. Will degrade with thousands of jobs. | `main.py` `/api/jobs` | Low now |

---

## 2. Roadmap overview

```
P0 Foundation        (must)   CI, safe public default, secrets, health, hosted persistence
P1 Output quality    (must)   stronger guard, golden + red-team tests, parse/seniority evals
P2 Reliability       (must)   AI layer policy, durable queue, scraper health, migrations
P3 Code health       (should) split modules, pagination, lint/types, front-end modules
P4 Public-ready      (only if public) users, auth, tenant isolation, abuse limits, privacy, ops
P5 Polish            (nice)   onboarding, a11y, saved searches, docs
```
Dependencies: P0 -> P1 -> P2 are strictly ordered by risk. P3 may start after P1. P4 requires P0, P1, P2 and ideally P3 (smaller modules make tenant filters easier to audit). P5 is last.

Execution protocol for an AI agent, for every task:
1. Read `AGENTS.md`, then the files named in the task.
2. Write the failing test first (tests never touch real `data/` or `jobs/`; `conftest.py` isolates the DB and stubs the PDF renderer).
3. Implement the smallest change. No new dependency unless the task says so.
4. Run `python -m pytest -q`. Everything green.
5. Update `AGENTS.md` / `docs/` when behavior or structure changes.
6. Never add AI as co-author in commits (see AGENTS.md conventions).

---

## 3. P0: Foundation

Objective: what exists today becomes trustworthy to run and to host.

### P0-1. Make CI run
- Problem: F3.
- Design: move `tests/tests.yml` to `.github/workflows/tests.yml`. Matrix: Python 3.12, ubuntu-latest (and windows-latest as a second job since Windows is the primary platform). Steps: checkout, setup-python with pip cache, `pip install -r requirements.txt`, `python -m pytest -q`. PDF rendering is stubbed in tests, so no Chromium install is needed in CI.
- Files: `.github/workflows/tests.yml`, README badge.
- Acceptance: a pull request shows a green check; deliberately breaking a test turns it red.
- Rollback: delete the workflow file.

### P0-2. Safe public default (fixes F2)
- Design: introduce one function `is_public()` in a new `app/config.py` (move the `HOST`/`RENDER` logic there). Startup rule: if `is_public()` and `APP_PASSWORD` is empty, **refuse to start** with a clear message, unless `ALLOW_OPEN_PUBLIC=1` is set explicitly (an escape hatch for the owner who knowingly wants it open).
- Also: add a minimum password length check (>= 12 chars) when public; add a failed-auth throttle (in-memory counter per client IP: 5 failures -> 60 s delay) to slow brute force.
- Files: `app/config.py` (new), `app/main.py` (middleware uses it), `app/__main__.py` (startup check), `render.yaml` (declare `APP_PASSWORD` as a required env var), `tests/test_hosting.py`.
- Data flow: request -> middleware -> `config.is_public()` -> if public and no password: unreachable (process never started) -> else Basic auth check with `secrets.compare_digest` -> Host/Origin checks -> route.
- Acceptance tests: public + no password + no override -> process exits non-zero with message; public + password -> 401 without credentials, 200 with; local mode unchanged; throttle returns 429 after repeated failures.
- Note: this deliberately removes the recent "open Render deploy without password" behavior (commit 6c59f43). It is the owner's decision to keep it behind `ALLOW_OPEN_PUBLIC=1`.

### P0-3. Secrets and response hygiene
- Design: (a) scan git history once for committed keys (`git log -p -S"API_KEY"`), rotate if found; (b) ensure `.env` is git-ignored (it is) and only `.env.example` is tracked; (c) add a test that fetches every GET route and asserts no response body contains the value of any `*_API_KEY` / `APP_PASSWORD` env var; (d) logging policy: never log request bodies, resume text, job descriptions; `db.issue` messages are truncated to 500 chars already, keep it.
- Files: `tests/test_hardening.py`.
- Acceptance: the leak test passes with fake keys set in env.

### P0-4. Hosted persistence and backup (fixes F11)
- Design: `DATA_DIR` env (default `./data`) and `JOBS_DIR` env (default `./jobs`) so a hosted deployment can mount a persistent volume. `render.yaml` declares a disk mounted at `/data`. If public mode runs without a writable persistent path, show a banner in the UI: "Data may be lost on restart". Backup button already exists (`/api/backup`); add a restore endpoint `POST /api/restore` (zip upload, validated: must contain `resumeit.db` with the expected tables, size limit, replaces data atomically after writing a pre-restore copy).
- Files: `app/db.py` (path from config), `app/export.py` (jobs dir from config), `app/main.py`, `render.yaml`, `Dockerfile`, tests.
- Acceptance: backup then restore into an empty temp dir reproduces profile + jobs; a malformed zip is rejected without touching existing data.

### P0-5. Health and diagnostics
- Design: `GET /api/health` already exists; extend it to report `{db: ok, ai: provider|NOT CONFIGURED, chromium: ok|missing, disk_writable: bool, version, queue: {queued, tailoring}}`. No secrets, no PII. Add structured logging: one JSON line per request (method, path, status, duration, no query strings containing text).
- Acceptance: health reflects a missing Chromium and a missing AI key accurately; tests cover both.

### P0-6. Disable server-side OS actions when public (fixes F7)
- Design: `/api/folder` and `/api/jobs/{id}/folder` return 404 when `is_public()`. The UI hides the "open folder" button using a `public` flag from `/api/health`.
- Acceptance: test in public mode returns 404; local mode unchanged.

P0 exit criteria: CI green; public-without-password refuses; health honest; restore works; secrets-leak test passes.

---

## 4. P1: Output quality (the product's reason to exist)

Objective: every resume that leaves the system is truthful, readable, and the right length, and we can prove it.

### P1-1. Guard v2: provenance, verb strength, scope, years (fixes F4)

Current guard validates the *set* of facts. It cannot tell whether a rewritten bullet still *means* the same thing. Guard v2 adds bullet-level checks.

Design (all deterministic, no AI, in `app/guard.py`):
1. **Bullet provenance.** Each tailored bullet must be traceable to exactly one source bullet in the same role/project. Compute content-word overlap (lowercase, stopwords removed, simple stemming) between the tailored bullet and each source bullet. Require overlap >= 0.5 with the best source bullet. Reject bullets with no source (an invented achievement).
2. **Verb strength ladder.** Maintain tiers: `support < assist/help/contribute < build/develop/implement < design/optimize < lead/own/architect/manage`. A tailored bullet may not use a verb of a higher tier than the verb of its source bullet. Source "contributed to the payment service" -> tailored "led the payment service" is rejected.
3. **Scope inflation.** Tokens that raise scope (`team`, `led`, `managed`, `company-wide`, `enterprise`, `global`, `millions`, `senior`, `principal`, `architect`) must appear in the source bullet or elsewhere in the same role in the profile. Otherwise reject.
4. **Tool and technology mentions.** Any token that matches the known-skills list (from the profile skills plus a built-in vocabulary of common technologies in `resume.py`) must be in the profile skills or in the source bullet.
5. **Years claims.** In the summary and bullets, any "N years" / "N+ years" must be <= `flags.my_years(...)`. Prevents "8 years of experience" on a 2-year profile.
6. **Dates and ordering.** Existing start/end equality stays. Add: the number of roles and their order may not change.
7. **Return structure.** `truth_problems` keeps returning a list of human-readable strings (the UI shows them). Add a stable `code` prefix per rule (e.g. `VERB_UPGRADE:`) so tests and metrics can group them.

Retry loop (already exists in `_tailor`, once): pass the *specific* guard messages back to the AI as `why`; keep the cap at one retry (cost control).

Acceptance (red-team corpus, see P1-2): every adversarial output is rejected with the expected code; every legitimate rewrite in the corpus is accepted (false-positive rate < 5% on the clean set).
Risk: provenance can over-reject good rewrites. Mitigation: thresholds are constants in one place, tuned on the corpus, and the rejection message tells the user which bullet failed. A rejected build never ships a resume (fail closed).

### P1-2. Test assets: golden set and red-team corpus
- `tests/fixtures/profiles/*.json`: 10 profiles (fresher, 2 years, 5 years, 10 years, career gap, career switcher, non-tech, very long, very short, non-English names).
- `tests/fixtures/jobs/*.json`: 20 job descriptions across roles and seniority.
- `tests/fixtures/ai_outputs/clean/*.json` and `.../adversarial/*.json`: pre-recorded AI answers. Adversarial examples: invented skill, invented company, changed title, changed dates, new number, verb upgrade, scope inflation, added certification, summary years inflated, bullet with no source.
- A **FakeAI** (monkeypatch `ai.complete_json`) returns fixtures, so the whole `_tailor` pipeline runs offline and deterministically.
- Golden test matrix: 10 profiles x 7 templates x 2 page modes. Assertions: PDF page count (via `pypdf`), no empty section heading, no text overflow beyond margins, guard passes, DOCX opens.
- Acceptance: suite runs in CI in a few minutes; adding a new adversarial JSON file requires no code change.

### P1-3. Parse evaluation (T5)
- `tests/eval/parse/`: 15 sample resumes (text/DOCX/PDF made from fixtures: two-column, tables, header/footer contact info, icons, bullet glyph variants, scanned-image PDF).
- Each has an `expected.json`. A script scores field-level accuracy and prints a table; a test asserts thresholds from T5.
- Scanned/image-only PDFs: detect "no extractable text" and return a clear message ("This PDF has no selectable text. Export it as text PDF or paste the text."). No OCR in this phase (new dependency, out of scope).
- Add profile review UI nudge: after upload show "We found: name, email, N roles, M skills. Is this right?" so the user catches a bad parse before building.

### P1-4. Seniority/location evaluation (T6)
- `tests/eval/jobs/labelled.jsonl`: 60 real-style JD snippets labelled `min_years`, `us_only`, `clearance`, `no_sponsorship`, `senior_title`.
- Metrics script prints precision/recall; test asserts >= 0.9. Include traps: "we have 15 years of experience as a company", "0-2 years", "5 to 7 years", "minimum of five (5) years", "8+ yrs", ranges in other languages of phrasing.
- Any fix lands as a regex change plus a new labelled row.

### P1-5. Review-before-send affordance
- The "what changed" diff (`/api/jobs/{id}/diff`) opens by default after a build; the Download button shows a one-line note "Read what changed before sending" the first time per session. Not a blocker (the user stays in control).

P1 exit criteria: T1, T2, T5, T6 measured and passing; red-team corpus in CI.

---

## 5. P2: Reliability

Objective: bad networks, bad providers, restarts, and block-happy job sites never corrupt data or hang the app.

### P2-1. AI layer policy (fixes F5)

Design: keep `complete(system, user)` as the single entry point and wrap provider calls with a policy in `app/ai.py`.
```
complete()
  -> check STOP file and per-run/day call cap   (raise AIBudgetExceeded)
  -> call provider with timeout
  -> classify failure:
       retryable:   timeout, connection error, HTTP 429, 500-504
       fatal:       HTTP 400/401/403, missing key, content blocked
  -> retryable: up to 2 retries, exponential backoff with jitter (1 s, 3 s), honor Retry-After
  -> repeated failures open a per-provider circuit for 60 s (fail fast, message "provider unavailable")
  -> optional fallback provider from AI_FALLBACK env (e.g. gemini -> opencode), only if configured
  -> record usage: kv["ai_usage"][date] += 1, latency, outcome
```
- Typed errors: `AIError(kind="timeout|rate_limit|auth|blocked|unavailable|budget", retry_after=None)`. `_tailor` maps kinds to user-friendly messages and leaves jobs retryable.
- Budgets: `AI_MAX_CALLS_PER_RUN` (bulk queue) and `AI_MAX_CALLS_PER_DAY`, both optional, default generous; hitting a cap stops the queue and records one `issues` row. The existing `max_resumes` in `scan.py` stays.
- `claude_cli` and `opencode` run subprocesses with 300 s timeouts; keep, but kill the process tree on timeout.
- Acceptance: fault-injection tests with a fake `httpx` transport: 429 then 200 succeeds; 401 fails immediately without retry; repeated 503 opens the circuit; budget cap stops the queue; the server never raises an unhandled exception to the user.

### P2-2. Durable, idempotent build queue (fixes F8)
Scope for single-instance deployment (P4 revisits for multi-instance).
- On startup, instead of silently resetting `queued/tailoring` to `new`, set them to `new` **and** write one `issues` row "N builds were interrupted by a restart" so it is visible. (Not auto-resumed: R5, the user decides.)
- Idempotency: `_queue` skips ids already `queued/tailoring` (today it re-submits); `_tailor` uses a compare-and-set `UPDATE ... WHERE status IN ('new','error','done') ` so two clicks cannot run the same job twice.
- Add `jobs.attempts` and `jobs.last_error_kind` (migration) for diagnostics and for the "retry failed" button.
- Stop: `/api/queue/stop` cancels pending futures and also marks them `new`; a `data/STOP` file does the same for scans (exists).
- Acceptance: double-click Build builds once; restart during a run leaves no job stuck in `tailoring`; an issues row is created.

### P2-3. Scraper health and fallback strategy (F: fragile scraping)
- Add table `site_health(site TEXT PRIMARY KEY, last_ok TEXT, last_error TEXT, consecutive_failures INT, cooldown_until TEXT)`.
- `scrape.py`: before querying a site, skip it if `cooldown_until` is in the future (cooldown doubles with consecutive failures, capped at 24 h). Record success/failure after each (term, site).
- UI: small status line per source ("LinkedIn: blocked, retry in 2 h"). The key-less boards in `boards.py` are the reliable base; JobSpy sites are best-effort and labelled as such.
- Always keep "paste a job description / URL" working (no scraper dependency).
- Acceptance: simulated block (empty results / exception) increments the counter, sets cooldown, and the next search skips that site; one site failing never aborts the whole search.

### P2-4. Export robustness
- Chromium missing or slow: PDF render has a timeout (30 s) and one retry; on failure still write DOCX/HTML, set `issues('export_failed')`, and show "PDF unavailable: DOCX is ready". Health reports Chromium status (P0-5).
- Atomic writes: write to `*.tmp` then rename so a crash never leaves a half PDF.
- Filenames: sanitize company/title (strip path separators, limit length) to prevent path traversal and Windows-reserved names.

### P2-5. Database hygiene and migrations (fixes F9)
- Enable `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=30000; PRAGMA foreign_keys=ON` at connection time.
- Introduce `kv["schema_version"]` and an ordered list `MIGRATIONS = [(1, sql), (2, sql), ...]` in `db.py`. `init()` applies pending ones in a transaction. The current `ALTER` loop becomes migration 1 (idempotent). Each future schema change is a numbered migration with a test that upgrades a fixture DB created by the previous version.
- Indexes: `jobs(status)`, `jobs(created)`, `jobs(company,title)`, `jobs(track)`.
- Backup before migrating: copy `resumeit.db` to `resumeit.db.bak-<version>` if any migration will run.
- Acceptance: tests upgrade an old-schema fixture DB without data loss; running `init()` twice is a no-op.

P2 exit criteria: T3, T4 verified by fault-injection tests; queue behavior documented in `AGENTS.md`.

---

## 6. P3: Code health and scalability of the codebase

Objective: make later work (especially P4) cheap and safe. Behavior must not change; existing tests are the safety net.

### P3-1. Split `app/main.py`
Target layout:
```
app/
  main.py            create_app(): middleware, include routers, startup
  config.py          env parsing: is_public(), paths, limits   (from P0-2)
  security.py        auth, host/origin checks, throttle, CSRF helpers
  queue.py           pool, _futs, queue_jobs(), tailor_job()   (the _tailor/_queue logic)
  scoring.py         _score_fit/_score_req/_score_info
  routes/
    profile.py       upload, text, put, delete, years, template, pages
    jobs.py          list, get, create, delete, track, diff, resume.{fmt}
    build.py         tailor, tailor-pending, queue/stop, status, estimate, chat, cover-letter
    search.py        search, terms, saved-search
    admin.py         health, backup, restore, issues
```
Rules: pure moves, no logic edits; one router per PR; imports updated; tests unchanged.

### P3-2. Split `app/resume.py` (556 lines)
`parse.py` (file -> text -> profile), `keywords.py` (extract, relevance), `prompts.py` (tailor/chat prompts), `templates.py` (7 HTML templates), `render.py` (PDF/DOCX, fit_one_page). Keep `resume.py` as a thin re-export shim for one release so imports do not all change at once.

### P3-3. Front end without a build step
Split `static/index.html` into `static/css/app.css` and ES modules `static/js/{state,api,filters,render,build,theme}.js` loaded with `<script type="module">`. No framework, no bundler (ADR D2). Keep CSS variables and `DESIGN.md` tokens. Keep filter ids (`fsal fhas fmode ftype fage hsr myyrs fres fskill fwarn`) and `resetFilters()` behavior. `tests/test_ui_static.py` updated to read the new files.

### P3-4. API pagination and incremental rendering (fixes F13, T8)
- `GET /api/jobs?limit=100&cursor=...&status=...`: server-side filter for the heavy filters (status, track, search text) and keyset pagination by `(created, id)`. Keep sorting that depends on computed fields (best match) in Python but over the filtered set.
- UI: virtualized or "Load more" list; `tick()` polls only `/api/status` plus changed ids (`?since=<ts>`) instead of refetching everything.
- Acceptance: 5,000-job fixture loads first page in < 300 ms server time; UI never scrolls horizontally on mobile (`scrollWidth == viewport`).

### P3-5. Quality tooling
`ruff` (lint+format check) and `mypy --ignore-missing-imports` on `app/` in CI, introduced non-blocking first, then blocking once clean. Type hints on public functions of `guard.py`, `ai.py`, `db.py`, `flags.py`.

P3 exit criteria: all tests unchanged and green; no file over ~400 lines in `app/`; front end split.

---

## 7. P4: Public-ready (build only if the app goes public)

Everything here assumes P0-P2 are done. If the app stays personal, skip P4 entirely.

### 7.1 Target architecture
```
Browser
  | HTTPS (TLS terminated by the host / reverse proxy)
  v
FastAPI (stateless workers, N instances possible)
  |-- security middleware: session cookie -> user, CSRF, rate limits, request size limits
  |-- routers (all take `user: User = Depends(current_user)`)
  |-- Repo(user_id): the ONLY data-access layer; every query is scoped by user_id
  |-- BuildQueue (DB-backed): jobs table rows with status + lease
  |-- ObjectStore(user_id): files under  <JOBS_DIR>/<user_id>/<date>/...   (or S3-compatible later)
  v
Database: SQLite (WAL) for one instance; Postgres when >1 instance or > few GB
Workers: in-process thread pool (v1) -> separate worker process polling the queue (v2)
Scheduler: in-app periodic task or platform cron calling `python -m app.scan --user <id>`
External: AI providers (per-user key or server key + quota), job sources
```

### 7.2 Data model changes (migrations)
```
users(id PK, email UNIQUE, pw_hash, created, last_login, status, plan, ai_provider, ai_key_enc)
sessions(id PK, user_id FK, created, expires, ip, ua_hash)
kv            -> user_kv(user_id, k, v, PRIMARY KEY(user_id,k))     profile, template, pages, my_years, saved search...
jobs          + user_id FK; UNIQUE(user_id, url)  (replaces global UNIQUE(url))
issues        + user_id FK
ai_usage(user_id, day, calls, tokens_in, tokens_out)
audit_log(id, user_id, ts, action, ref)       login, delete-account, export, track changes
```
Migration path for the existing owner data: create user #1 from `OWNER_EMAIL`, backfill `user_id=1` on all rows, move `kv` rows to `user_kv`.

### 7.3 Tenant isolation (T7)
- A single `Repo` class takes `user_id` in its constructor and exposes methods (`jobs.list()`, `jobs.get(id)`, `profile.get()`...). Raw `db.q/x` are no longer imported by route modules (enforced by a test that greps for `from app import db` in `app/routes/`).
- Row access is by `(user_id, id)` always; a request for another user's job id returns 404 (not 403, to avoid id probing).
- Isolation test: parametrized over **every route** in `app.routes`: create user A and B, create data as A, call the route as B with A's ids, assert 404/empty and that A's data is unchanged. A new route without a matching isolation test fails a meta-test that enumerates routes.
- Files: path is derived from `user_id` server-side, never from client input; downloads re-check ownership.

### 7.4 Authentication and sessions
- Replace the shared Basic-auth password with accounts. Options and choice in ADR D4: v1 = email + password (argon2id via `argon2-cffi`, the one justified new dependency) with email verification deferred; v2 = Google OAuth.
- Sessions: random 256-bit token, stored hashed in `sessions`, cookie `HttpOnly; Secure; SameSite=Lax`, 14-day sliding expiry, logout and "log out everywhere".
- CSRF: double-submit token header on all non-GET requests plus the existing Origin check.
- Password reset: single-use time-limited token (needs an email sender: out of scope until chosen; v1 can use owner-assisted reset).
- Throttle login and signup per IP and per account.

### 7.5 Abuse and cost controls
| Surface | Control |
|---|---|
| Upload | max 5 MB, type sniffing (magic bytes) not just extension, page limit on PDF, parse in a subprocess with timeout |
| AI | per-user daily call cap, per-user concurrency 1, global concurrency cap, per-user kill switch |
| Scrape | per-user searches per hour, global concurrency cap, shared cache of job results keyed by (term, site, day) to cut outbound load |
| Fetch URL (F6) | SSRF guard: resolve DNS, reject private/loopback/link-local/metadata IPs, only http/https, follow redirects manually and re-check each hop, response size and time limits |
| Headless Chromium | render with JS disabled, network disabled (data URL / local file only), user text HTML-escaped (audit task: verify escaping in every template), per-render timeout, concurrency 1-2 |
| Export | filenames sanitized (P2-4) |
| API | global and per-user rate limits (in-memory token bucket v1; Redis if multi-instance) |

### 7.6 AI keys and cost model (decision D3)
Default: **bring your own key (BYOK)**. The user pastes a provider key, stored encrypted at rest (Fernet with `SECRET_KEY` env), never returned by any API after saving (write-only), never logged. Alternative: server key with a small free quota per user, then BYOK. Do not ship a server key without per-user quotas.

### 7.7 Privacy and compliance
- Data inventory and retention page: what is stored (profile, jobs, generated resumes), where, how long.
- "Delete my account and all data" button: removes DB rows and the user's files; verified by a test that nothing remains.
- "Export my data" (zip) per user, reusing backup logic scoped to `user_id`.
- Resume text is sent only to the provider the user chose; stated on the signup page.
- No third-party analytics. Error tracking (e.g. Sentry) must scrub request bodies.
- Terms/privacy text drafted by the owner; add the notice that generated resumes must be reviewed by the user before use.

### 7.8 Operations
- Build and deploy via Docker; config only through env; `/api/health` for the platform probe; a separate `/api/ready` that checks DB and disk.
- Daily DB backup to external storage; restore drill documented and tested.
- Metrics (counters in DB or a lightweight exporter): builds started/succeeded/failed, guard rejects by code, AI latency p50/p95, scrape failures by site, signup/login counts.
- Scheduler: a single leader (DB advisory lock or one worker role) runs scheduled scans; each scan respects the same `max_resumes` and STOP rules (R1, R5).
- Postgres migration criteria: more than one app instance, or DB > 1 GB, or write contention seen in metrics. The `Repo` layer makes the swap local.

P4 exit criteria: isolation suite green on all routes; load test with 10 concurrent users x 3 simultaneous builds shows no cross-user data and no queue starvation; account deletion verified.

---

## 8. P5: Polish
- Onboarding: upload -> "here is what we found, is it right?" -> choose roles/cities -> first search. Three steps, no empty screens.
- Empty, loading, and error states on every screen; plain-language errors with a next action.
- Accessibility: keyboard navigation for the jobs list, focus rings, color contrast AA in both themes, labels on controls, reduced-motion.
- Saved searches, job notes, tracker timeline (applied/interview/offer dates).
- Template quality pass: ATS-safe text extraction check (run `pypdf` text extraction on the golden PDFs and assert reading order and no missing words).
- Docs: update `docs/index.html`, add a 2-minute demo, `CONTRIBUTING.md`, a "how the truth guard works" explainer for users.

---

## 9. Architecture decision records (summary)

| ID | Decision | Why | Revisit when |
|---|---|---|---|
| D1 | Stay on SQLite (WAL) through P3 | Single writer, simple backup, zero ops | >1 instance or DB > 1 GB or visible write contention (P4.8) |
| D2 | No front-end framework or bundler; ES modules | No build step is a core project property; app is list + filters + preview | UI needs > ~8k lines or complex shared state |
| D3 | BYOK for AI in public mode | Protects the owner from open-ended cost | A paid plan exists |
| D4 | Email+password (argon2id) first, OAuth later | Fewest moving parts for v1; OAuth needs app registration | Users ask for social login |
| D5 | In-process thread-pool queue until P4 | Matches single instance; DB-backed lease queue when workers are separate | A second worker process or instance |
| D6 | Deterministic guard (no AI-judging-AI) | Predictable, testable, free, auditable | Never replace; may add AI as an extra advisory layer |
| D7 | Fail closed on guard failure | A wrong resume is worse than no resume | Never |
| D8 | Free filters stay explainable text/regex rules | R5 and user trust; no hidden ranking | Never hide jobs by AI score |
| D9 | One retry on AI rejection, then fail | Bounded cost; failure is visible | Quota economics change |

---

## 10. Cross-cutting concerns

### 10.1 Test strategy
| Layer | What | Where |
|---|---|---|
| Unit | guard rules, flags regex, details parsing, relevance, filename sanitizer | `tests/test_*.py` |
| Contract | every route: status codes, JSON shape, auth, public/local modes | `tests/test_api.py`, `test_hosting.py` |
| Pipeline | upload -> search (stub) -> build (FakeAI) -> export -> track | `tests/test_pipeline.py` (new) |
| Golden | 10 profiles x 7 templates x page modes, page counts, no empty sections | `tests/test_golden.py` (P1) |
| Red-team | adversarial AI outputs must be rejected | `tests/test_guard_redteam.py` (P1) |
| Eval | parse and seniority accuracy thresholds | `tests/eval/` (P1) |
| Fault injection | AI 429/401/timeout, Chromium missing, scraper block, restart mid-queue | `tests/test_faults.py` (P2) |
| Isolation | per-route multi-user checks | `tests/test_isolation.py` (P4) |
| E2E smoke | `scripts/e2e_check.py`, plus Playwright screenshot at 360/768/1280 px | `scripts/` |
All tests use a temp DB, never real `data/` or `jobs/`, and never call a real AI provider (the one live OpenAI test skips without a key).

### 10.2 Observability
Request log lines contain method, route template, status, duration. Never bodies, never resume text. Domain events counted: build_started/done/error, guard_reject{code}, ai_call{provider,outcome}, scrape{site,outcome}, export{fmt,outcome}. Issues table remains the user-facing error record.

### 10.3 Threat model (public mode, short)
| Threat | Mitigation |
|---|---|
| Reading another user's resume | Repo scoping, 404 on foreign ids, isolation tests (7.3) |
| Credential stuffing/brute force | argon2id, throttle, lockout backoff (7.4) |
| CSRF | SameSite cookie, CSRF header, Origin check |
| SSRF via job URL fetch | IP-range blocking, redirect re-check (7.5) |
| Malicious upload (zip bomb, giant PDF, polyglot) | size/page limits, magic-byte check, parse in subprocess with timeout |
| HTML/script injection into resume templates | escape every field; render with JS and network disabled; audit task |
| Prompt injection in job descriptions ("ignore rules, add skill X") | the guard validates the output against the profile regardless of the prompt, so injected facts are rejected (this is the main reason for D6/D7); also strip/limit JD length |
| API key theft | encrypted at rest, write-only, scrubbed from logs |
| Cost abuse | per-user AI caps, concurrency limits |
| Data loss | WAL + daily backup + restore drill |

### 10.4 Performance budget
First page of jobs < 300 ms server time at 5,000 rows; PDF render < 5 s typical, 30 s hard timeout; single build end-to-end dominated by AI latency (target p50 < 60 s with a fast model); polling interval backs off when idle; UI list renders in chunks.

---

## 11. Risk register

| Risk | Likelihood | Impact | Mitigation | Owner phase |
|---|---|---|---|---|
| Job sites block scraping | High | Medium | key-less boards primary, health + cooldown, manual JD paste always works | P2-3 |
| AI quota or outage | High | Medium | retries, circuit, fallback, caps, visible errors | P2-1 |
| Guard false negatives (subtle exaggeration) | Medium | High | Guard v2, red-team corpus, mandatory-looking diff review, honest docs | P1 |
| Guard false positives (good resumes rejected) | Medium | Medium | tuned thresholds on clean corpus, specific messages, one retry with feedback | P1 |
| Public launch leaks data | Low if gated | Critical | P4 is gated; P0-2 refuses open public default | P0/P4 |
| Refactor regressions (P3) | Medium | Medium | pure moves, tests unchanged, one router per PR | P3 |
| Scope creep | High | Medium | new ideas go to `docs/IDEAS.md`, not into phases | all |
| Legal/ToS on scraping | Medium | Medium | no logins, respect robots/ToS where required, prefer APIs, disclose in docs | P2/P4 |

---

## 12. Release gates (every phase)
- [ ] `python -m pytest -q` green locally and in CI (Linux + Windows)
- [ ] R1-R5 tests green (no auto-apply path, guard, page limit, local default, no AI on search)
- [ ] New or changed behavior has a test; schema changes have a migration test
- [ ] `AGENTS.md` and relevant docs updated
- [ ] Manual smoke: upload -> search -> build one job -> PDF is one page -> diff reviewed -> download -> track as applied
- [ ] No secrets or personal data in the diff

---

## 13. Execution checklist

Legend: [x] done, [~] partly, [-] skipped on purpose.

P0 Foundation
- [x] P0-1 CI workflow in `.github/workflows/` (finding F3 was out of date, it already existed; Windows only)
- [~] P0-2 Slower answers after a wrong password. *Skipped:* refusing to start without `APP_PASSWORD`. The owner chose an open deploy and the next deploy would break, so the UI shows a warning instead
- [x] P0-3 Test that no GET response contains a key or password. Git history searched for Google, Anthropic and OpenAI key patterns: none found
- [~] P0-4 `DATA_DIR`/`JOBS_DIR` and restore. The disk is only described in `render.yaml`, because the free plan has none
- [~] P0-5 `/api/health` reports PDF browser, disk and queue. *Skipped:* JSON request logs, nobody reads them on a single-user tool
- [x] P0-6 Folder endpoints return 404 in public mode

P1 Output quality
- [x] P1-1 Guard v2: leadership verbs, dropped "contributed", scope, source of each bullet, tools, years. The source check is loose (15% shared words) so that honest rewording passes. Role order is not checked, reordering by relevance is allowed
- [~] P1-2 Must-reject and must-accept lists in `tests/test_guard.py`. *Skipped:* the full profile x template x mode matrix; real PDFs are tested for every template with a short and a very long resume
- [~] P1-3 Scanned PDF message existed; the profile opens as a form for checking. Parse accuracy on sample files not measured, it needs a live AI
- [x] P1-4 Labelled job texts, 31 rows (`tests/test_flags_accuracy.py`)
- [x] P1-5 Downloads in the preview stay locked until you confirm you read it, with "What changed" next to it

P2 Reliability
- [~] P2-1 Retry with backoff, readable errors, daily cap. *Skipped:* circuit breaker (three tries is enough for one user) and a fallback provider (it would send the resume to a second company unasked)
- [~] P2-2 No double builds, issue row after a restart. *Skipped:* attempts column, nothing would use it
- [x] P2-3 Boards pause after 3 errors in a row, shown in the search message and in Issues (kept in `kv`, no new table)
- [x] P2-4 Files are written to a temp name and swapped in; one hidden browser prints all PDFs, closes 20 seconds after the last one and is replaced if it hangs
- [-] P2-5 WAL, versioned migrations, indexes. Queries already run one at a time behind a lock, new columns are added safely at start, and the job list is small

P3 Code health
- [-] P3-1, P3-2, P3-3 Splitting `main.py`, `resume.py`, `index.html`: no change for the user and a high risk of breaking things. Do it when a file gets in the way
- [-] P3-4 Pagination. Measured with 5,000 jobs: `/api/jobs` takes about 0.6 to 1.2 s and sends 2.1 MB. The page draws 50 rows at a time. Fine for hundreds of jobs; revisit above about 2,000
- [-] P3-5 ruff + mypy in CI

P4 Public-ready (only if strangers will use it): not started. Done early because hosting already needs it: the server refuses links to private network addresses
- [ ] P4-1 Users/sessions/migration of owner data
- [ ] P4-2 `Repo(user_id)` layer, isolation test suite and meta-test
- [ ] P4-3 Auth (argon2id), CSRF, throttles
- [ ] P4-4 Upload/AI/scrape/Chromium abuse controls
- [ ] P4-5 BYOK encrypted key storage
- [ ] P4-6 Privacy: delete account, export data, retention page
- [ ] P4-7 Ops: backups, metrics, scheduler leader, Postgres decision

P5 Polish
- [~] Onboarding, empty and error states, responsive layout, profile form and docs are in place. ATS text check, job notes and demo not done

---

## 14. First sprint (concrete)
Order: P0-1 (CI) -> P0-2 (refuse open public) -> P0-3 (leak test) -> P1-2 (FakeAI + fixtures, the base for everything after) -> P1-1 (guard v2). These five give the largest trust gain for the smallest change.
