# AGENTS.md — Resumeit project guide for AI assistants

> **Hinglish note:** Ye file AI ko project samjhane ke liye hai (Claude Code, Cursor, Codex, ChatGPT sab padh sakte hain).
> Design ke liye `DESIGN.md` dekho. Product ke rules ke liye `docs/PLAN.md`.

## What this is
Single-user, local-first job tool. User uploads a resume -> app scrapes jobs -> shows free (no-AI) facts per job ->
user picks jobs -> AI builds a tailored one-page resume per job (only facts from the user's own resume) -> user
reviews, downloads PDF/DOCX and applies **by hand**.

## Non-negotiable rules (never break)
1. **Never auto-apply.** No forms, emails, "Easy Apply". "Applied" status is set only by the user's click (`/api/jobs/{id}/track`).
2. **No lies in resumes.** Only facts from the profile. Enforced in code by `app/guard.py` (not only by the prompt).
3. **One page** (two if really needed). Enforced by `resume.fit_one_page` / `export.save_fit`.
4. Local by default (127.0.0.1, non-local Host rejected). Deployed with `HOST=0.0.0.0` (or on Render, `RENDER` env set) any host works; `APP_PASSWORD` is optional and adds HTTP Basic auth.
5. Finding jobs must not spend AI calls unless the user asks (`auto` flag / Build button).

## Run, test
```
run.bat            # Windows (creates .env, opens browser)   | ./run.sh on Linux/Mac
python -m app      # http://127.0.0.1:8000  (HOST / PORT / APP_PASSWORD from .env)
python -m pytest -q          # tests are isolated (temp DB); full run takes a few minutes
python -m app.scan           # daily scan (never applies)
```
Stack: Python 3.12+, FastAPI, SQLite (`data/resumeit.db`), JobSpy, headless Chromium for PDF, vanilla JS front end.

## Folder map
| Path | What it does |
|---|---|
| `app/main.py` | FastAPI app: all `/api/*` routes, build queue (`_tailor`, `_queue`), jobs list + filters (`/api/jobs`), auth middleware |
| `app/resume.py` | Resume parsing (PDF/DOCX/TXT -> profile JSON), keyword extraction, `relevance()` skill matching, tailoring prompts, 12 HTML templates, PDF/DOCX render, one-page fit |
| `app/chromium.py` | Public Linux hosts without a browser: downloads a pinned, checksum-verified Chromium for PDFs. To update: change `VERSION` and `SHA512`, then try it in a Debian 12 container with 512 MB |
| `app/ai.py` | AI provider switch: Gemini, Claude CLI, Anthropic, OpenAI, OpenCode (`AI_PROVIDER` in `.env`); retries busy answers, readable errors, optional `AI_MAX_CALLS_PER_DAY` |
| `app/config.py` | Loads `.env`, folders (`DATA_DIR`, `JOBS_DIR`), `is_public()`. Import settings from here |
| `app/guard.py` | Truth guard: rejects any skill/title/company/number not in the profile, and exaggeration (see below) |
| `app/scrape.py` | JobSpy wrapper, one (term, site) at a time; stores jobs; dedupes by URL and title+company; a board with 3 errors in a row is paused for 30 minutes (`kv.site_health`) |
| `app/boards.py` | Free key-less job APIs (remotive, arbeitnow, remoteok, jobicy) |
| `app/flags.py` | Free text reading: years required, US-only, clearance, sponsorship; **`my_years()` + `is_senior()`** |
| `app/details.py` | Free facts: salary, work mode, job type, warning tags, region (India/abroad), `location_ok`, age |
| `app/fetch.py` | Read a job posting from a URL; on a public server it refuses private network addresses |
| `app/export.py` | Writes `jobs/<date>/<company_title>/resume.pdf/.docx/.html` |
| `app/keepalive.py` | On Render only: pings `/ping` every 10 min so the free service does not sleep (`KEEP_AWAKE=0` turns it off) |
| `app/seo.py` + `static/about.html` | The only public, indexable page (`/about`, robots, sitemap, llms.txt). No personal data; the app itself is `noindex` |
| `app/diff.py`, `app/cover.py` | "What changed" diff; optional cover letter |
| `app/scan.py` | Daily scan (Task Scheduler), respects `max_resumes` cap and `data/STOP` file |
| `app/mcp_server.py` | MCP server so Claude Desktop/agents can query jobs |
| `app/db.py` | SQLite helpers (`q`, `x`, `kv_get`, `kv_set`); tables `kv`, `jobs`, `issues` |
| `static/index.html` | **Whole front end** (HTML + CSS + JS in one file, no build step) |
| `tests/` | pytest suite; `conftest.py` isolates DB and stubs the PDF renderer |
| `docs/PLAN.md` | Product plan and rules (Hinglish) |
| `scripts/` | `e2e_check.py`, `screenshots.py` (needs playwright), daily-task installer |
| `data/`, `jobs/` | User data (git-ignored). Never commit or delete |
| `Dockerfile`, `render.yaml` | Hosting (`APP_PASSWORD` optional) |

## Data flow
`upload` -> `resume.parse_profile` -> `kv.profile` -> `scrape.scrape` -> `jobs` rows -> `_score_fit/_score_req/_score_info`
fill `fit` (skills matched), `req` (years etc.), `info` (salary/mode/type/tags) with **no AI** -> `GET /api/jobs` adds
`senior`, `region`, `location_ok`, `min_years` -> UI filters -> `Build` -> `_tailor` (AI + `validate` + `guard.check`) ->
`export.save_fit` -> PDF/DOCX.

## Experience / "best match" logic (important)
- User experience = `flags.my_years(profile, kv "my_years")`: user-set value > years from resume dates > "N years" in
  summary > default 1. Set through the UI field "my experience" -> `POST /api/years`.
- A job is `senior` if it asks more than `my_years + 1` years (read from the text; company claims like
  "we have 15 years of experience" are ignored) or has a Senior/Lead/Manager/Head title while `my_years < 4`.
- "Best match" sort = built score, else matched-skill count x 8; senior jobs are pushed down, India/remote and fresh jobs get a small boost.
- `Build N matching` only counts and builds jobs that are not senior and pass the location rule.

## AI Resume Builder (`#builder` screen)
`POST /api/builder` (old resume file and/or a message; `start=scratch` ignores the saved resume; typed facts are allowed by `resume.allowed_for_builder`; `PUT` is the no-AI form; accent colour is `kv.accent`, carried as `template@rrggbb`) -> `resume.build` -> `guard.check` -> draft in `kv.builder`. The profile is
untouched until `POST /api/builder/save`. Any profile change (upload, edit, delete, save) drops the draft and re-counts job
matches (`_profile_changed`). `/ping` (returns `ok`) and the search pages in `seo.PATHS` are the only routes that skip `APP_PASSWORD`.

## Truth guard (`app/guard.py`)
Plain code, no AI. Besides new skills, employers, titles, dates, degrees and numbers it rejects: a leadership verb when the source role
mentions no leadership; "contributed/assisted/helped" being dropped; company-wide/global/millions that the role does not say; a bullet that shares almost
no words with its role; more years than the resume shows; a named tool (Python, SAP, AWS...) that is nowhere in the profile.
What the user types in the chat counts as their own fact. It compares words, not meaning, so "What changed" must stay easy to reach.
Any rule change needs a row in both lists of `tests/test_guard.py` (must reject / must accept).

## Queue, restart, restore
- The build queue is in memory. `_reset_queue()` runs only when the web server starts (never on import: `scan` and `mcp_server` import `main`)
  and writes an `interrupted` issue. A job that is already queued or building is not started twice.
- `POST /api/restore` checks the zip and the database first, keeps the current one as `data/before_restore_*.db`, and answers 409 while anything is running.
- `/api/health`: `ok, ai, jobs, pdf (browser found), disk_writable, queued, building`. `/api/profile` also returns `public` and `open` (public without a password) for the UI warning.
- Every PDF starts a browser, which is slow to shut down on Windows: keep the number of renders low (`_least_trim` searches instead of cutting one by one).

## Front end notes (`static/index.html`)
- State: `jobs` (from `/api/jobs`, polled by `tick()`), filters read straight from DOM controls in `okFilters()`; `draw()` re-renders (row cache by job id).
- Filter ids: `fsal fhas fmode ftype fage hsr myyrs fres fskill fwarn`; `resetFilters()` clears all.
- Design tokens are CSS variables in `:root` and `:root[data-theme="dark"]`. See `DESIGN.md`.
- Mobile: breakpoints at 980 / 768 / 600 px; touch targets 44 px; keep `scrollWidth == viewport`.

## Conventions
- **Never add Claude/AI as a co-author or contributor**: no `Co-Authored-By:` trailers, no "Generated with" lines in commits, PRs or files. Commits are authored by the repo owner only.
- Small, plain Python; no new dependencies without a reason. Comments say *why*.
- Tests set `DATA_DIR` to a temp folder before importing the app (`tests/conftest.py`).
- Add/adjust a test in `tests/` for any behavior change; tests never touch real `data/` or `jobs/`.
- Do not log or send the user's resume to anything except the chosen AI provider.
- Windows is the primary platform (PowerShell/Git Bash); keep paths cross-platform (`pathlib`).
