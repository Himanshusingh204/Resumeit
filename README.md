# Resumeit

<p align="center">
  <a href="https://github.com/Himanshusingh204/Resumeit/actions"><img src="https://img.shields.io/badge/tests-passing-brightgreen?style=flat-square" alt="Tests"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-blue?style=flat-square" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/license-MIT-green?style=flat-square" alt="License">
  <img src="https://img.shields.io/badge/privacy-100%25%20local%20first-blueviolet?style=flat-square" alt="Privacy">
  <img src="https://img.shields.io/badge/UI-modern%20%26%20responsive-informational?style=flat-square" alt="UI">
</p>

A local, single-user tool that finds jobs across top boards and generates a **tailored, one-page resume for each job description** based strictly on your own profile. You review the resume, confirm its truthfulness, and apply yourself.

![Resumeit Home](docs/img/home.png)

---

## ✨ Features

- **Upload Once**: Upload a resume in PDF, DOCX, TXT, or pasted text. It is automatically parsed into a structured, editable profile.
- **Multi-Board Search**: Search LinkedIn, Indeed, Naukri, Glassdoor, and Google via [JobSpy](https://github.com/speedyapply/JobSpy), or paste a job link/description directly.
- **Zero-AI Skill Matching**: Every job card instantly displays matched skills, salary, work mode, job type, posting age, and flags (night shift, bond, seniority, clearance) *without consuming any AI quota*.
- **Tailored Resumes (12 Templates)**: Pick from a visual gallery: Classic, Modern, Compact, Minimal, Executive, Tech, Elegant, Sidebar, Two column, Scholar, Timeline or Slate with instant PDF & DOCX export.
- **Truth Guard**: Algorithmic verification prevents AI hallucinations. Any fabricated skill, title, company, or metric is automatically rejected, and so is a bigger claim than your resume makes ("contributed" turned into "led", inflated years, tools you never listed).
- **Strict 1-Page Guarantee**: Headless browser renders and page-counts each PDF, automatically scaling typography and trimming non-essential lines to maintain an exact 1-page fit (or comfortable 2-page fit if selected).
- **"What Changed" Diff**: Side-by-side diff highlights every reworded bullet, dropped line, and emphasized skill before sending.
- **AI Resume Builder**: A separate screen. Drop your old resume, type your details from scratch, or fill in a form with no AI; ask for changes, preview, then save it as the resume the whole app uses. Includes accent colours, languages and achievements, and a free resume check with job keyword gaps.
- **Resume Chat Customizer**: Fine-tune your tailored resume in natural language (e.g. *"Emphasize cloud architecture"*, *"Shorten summary"*).
- **Backup & Restore**: Download everything as one zip and load it back later. Your current data is kept aside before a restore.
- **Keeps Going When Things Fail**: Busy AI providers are retried, job boards that keep failing are paused for 30 minutes, and every failure is listed under Issues.
- **Application Tracker**: Manual status management (`Not applied`, `Applied`, `Interview`, `Rejected`, `Offer`) to keep search pipelines clean.
- **Modern Responsive UI**: Clean light and dark modes, high-contrast accessible design system, and full mobile optimization.
- **Daily Background Scanner & MCP Server**: Automate daily job sweeps via Task Scheduler and query jobs via Claude Desktop or MCP agents.

| Preview & "What Changed" | Dark Theme | Mobile Responsive |
|:---:|:---:|:---:|
| ![Preview](docs/img/preview.png) | ![Dark](docs/img/home-dark.png) | ![Mobile](docs/img/mobile.png) |

---

## 🔒 Non-Negotiable Core Rules

1. **It Never Applies For You**: No forms, emails, or "Easy Apply" automation. You apply on the original hiring site yourself. Status changes are only set manually by you.
2. **Zero Lies (The Truth Guard)**: Only verified facts from your uploaded profile are included. Missing requirements are clearly flagged as skill gaps.
3. **One-Page Fit**: Resumes are dynamically styled and trimmed to fit standard single-page A4 format without awkward whitespace or spillover.

---

## 🛠️ Architecture & Data Flow

```mermaid
flowchart LR
    U[You] -->|upload / paste| P[Parse resume<br/>pypdf, python-docx]
    P --> DB[(SQLite<br/>data/resumeit.db)]
    U -->|titles, city, boards| S[Scraper<br/>JobSpy]
    S --> F[Offline analysis<br/>skill fit, salary, flags]
    F --> DB
    DB --> UI[Web UI<br/>FastAPI + Modern SPA]
    U -->|press Build| Q[Build queue]
    Q --> AI[AI provider<br/>Gemini / Claude / OpenAI]
    AI --> G[Truth guard +<br/>1-page guard]
    G -->|pass| O[jobs/date/company_title/<br/>resume.pdf, .docx, .html]
    G -->|fail| I[Issues log]
    O --> UI
    UI -->|open job link| A[You apply on the hiring site]
```

### Project Layout

| Path | Description |
|---|---|
| `app/main.py`, `app/__main__.py` | FastAPI application, route handlers, queue engine, CLI entry point (`python -m app`) |
| `app/resume.py`, `app/guard.py`, `app/diff.py` | Profile tailoring, truth verification, 1-page fitter, and diff engine |
| `app/scrape.py`, `app/boards.py`, `app/fetch.py`, `app/details.py`, `app/flags.py` | Job search scrapers, key-less board APIs, URL fetcher, salary & tag parsers |
| `app/ai.py`, `app/cover.py` | Multi-provider AI adapters, cover letter generator |
| `app/config.py`, `app/db.py`, `app/export.py` | Settings and folders, SQLite database, PDF and DOCX export |
| `app/scan.py`, `app/mcp_server.py` | Scheduled daily background scan, MCP server tool interface |
| `static/index.html` | Modern, responsive, human-crafted single-page frontend |
| `scripts/`, `tests/` | Helper scripts (`e2e_check.py`, `install_daily_task.bat`) and pytest test suite |

---

## 🚀 Quick Setup & Installation

### Prerequisites
- Python 3.12 or newer
- Microsoft Edge or Google Chrome (used for headless PDF generation)

### Windows
```bat
git clone https://github.com/Himanshusingh204/Resumeit.git
cd resumeit
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
run.bat
```

### macOS & Linux
```bash
git clone https://github.com/Himanshusingh204/Resumeit.git
cd resumeit
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app
```
Open **`http://127.0.0.1:8000`** in your browser.

---

## ⚙️ Configuration (`.env`)

| Variable | Description |
|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL` | **Free recommended option.** Get a free API key at [Google AI Studio](https://aistudio.google.com/apikey). |
| `AI_PROVIDER` | `auto` (first configured), `gemini`, `claude_cli`, `anthropic`, `openai`, `opencode` |
| `CLAUDE_BIN`, `CLAUDE_MODEL` | Claude Code CLI path and model (uses existing local CLI auth, no separate API key required). |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Anthropic Claude API key and model (e.g. `claude-sonnet-5-5`). |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI API key and model (e.g. `gpt-4o`). |
| `OPENCODE_BIN`, `OPENCODE_MODEL` | OpenCode CLI (`npm i -g opencode-ai`), free community models. |
| `HOST`, `PORT`, `LOG_LEVEL` | Server bind address (default `127.0.0.1:8000`) and uvicorn log level (`INFO`). |
| `APP_PASSWORD` | Optional login password when hosting on `0.0.0.0` (any username). Recommended. |
| `AI_MAX_CALLS_PER_DAY` | Optional daily limit on AI calls. Empty means no limit. |
| `DATA_DIR`, `JOBS_DIR` | Optional folders for the database and finished resumes. Point them at a mounted disk when hosting. |

---

## 🛡️ Privacy & Zero Data Leak Guarantee

- **100% Local-First**: By default the server binds to `127.0.0.1` and rejects non-local `Host` headers and foreign `Origin` requests (DNS rebinding and drive-by protection). When `APP_PASSWORD` is set for self-hosting, it listens behind HTTP Basic Auth.
- **Strictly Ignored Personal Data**: All applicant resumes, parsed databases (`data/resumeit.db`), logs (`data/issues.log`), and tailored exports (`jobs/`) are protected by comprehensive `.gitignore` rules. No personal information or credentials are ever pushed to GitHub.
- **Direct AI Calls Only**: Your base profile is sent solely to your chosen, configured AI provider to rewrite relevant experience for the selected job posting. Nothing is sent to third-party tracking services.

---

## 🤖 Model Context Protocol (MCP) Server

Resumeit includes a fully featured MCP server for integration with Claude Desktop, Cursor, or AI agents:

```bash
claude mcp add resumeit -- D:\path\to\resumeit\.venv\Scripts\python.exe -m app.mcp_server
```

**Exposed Tools**: `get_profile`, `list_jobs`, `get_job`, `search_jobs`, `estimate_ai_calls`, `build_resume`, `what_changed`, `write_cover_letter`, `run_daily_scan`, `list_issues`. *(Tools to auto-apply or overwrite tracker status are omitted by design).*

---

## 🧪 Testing

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The 306 tests execute with stubbed AI and mock scrapers to verify guards, scrapers, APIs, exports, and UI contracts (1 optional live OpenAI test skips without `OPENAI_API_KEY`, and `real_pdf` tests use a local Edge/Chrome browser when available).

---

## 📄 License

Distributed under the [MIT License](LICENSE).

---

## ☁️ Free hosting (Render)

1. Push to GitHub, then on [render.com](https://render.com) choose **New → Blueprint** and pick the repo (`render.yaml` + `Dockerfile` do the rest; Chromium for PDFs is installed in the image). A plain Python service works too: it has no browser, so the app downloads a fixed, checksum-verified Chromium when it starts (about 75 MB, `app/chromium.py`). PDFs are ready some seconds after a start.
2. Optionally set `GEMINI_API_KEY`. **Without `APP_PASSWORD` the site is open: anyone with the link can see your resume and use your AI key.** They can also delete your data. Set `APP_PASSWORD` to add a login (any username); this is strongly recommended. The app shows a warning while the site is open.
3. Free tier caveats: the service sleeps after idle, and its disk is wiped on restart, so use **More > Backup** before you leave and **Restore** after a restart, or on a paid plan mount a disk and set `DATA_DIR` and `JOBS_DIR` to it. Fly.io / Railway / any Docker host work the same way.

4. **Stays awake:** on Render the app pings itself every 10 minutes (`KEEP_AWAKE=0` turns this off). It does not protect data from a restart or redeploy.
5. **Search engines** see only `/about` (plus `robots.txt`, `sitemap.xml`, `llms.txt`); the app itself is marked `noindex`. To get listed, add the site in [Google Search Console](https://search.google.com/search-console) (set `GOOGLE_SITE_VERIFICATION` to the code it gives), submit `/sitemap.xml`, and do the same in Bing Webmaster Tools.

## 🌍 More job sources

Besides LinkedIn / Indeed / Naukri / Glassdoor / Google, you can tick **Remotive, RemoteOK, Jobicy, Arbeitnow**: free official job feeds (no scraping, no key). They are mostly remote roles. Search terms come from your resume in any field (e.g. *shipping technician*, *staff nurse*), so other trades get matching jobs too.
