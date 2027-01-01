# Resumeit — Design Brief (give this file to any design AI)

> **Hinglish note (for you):** Ye file kisi bhi AI (Claude, ChatGPT, Stitch, v0, Figma AI...) ko do aur bolo:
> *"Is DESIGN.md ke hisaab se Resumeit ka naya UI design/redesign banao."* Isme colors, fonts, layout, components,
> aur rules sab hain. Real values `static/index.html` ke `:root` CSS variables se liye gaye hain.

## 1. What the product is
Resumeit is a **single-user job-search tool**. The user uploads their resume once. The app finds jobs on several
boards, shows them in one list with free (no-AI) facts, and builds a **tailored one-page resume per job** using
only facts from the user's own resume. The user reads it, confirms it is true, downloads PDF/DOCX and applies
themselves. **The app never applies for the user.**

Audience: job seekers, many of them freshers or first-job-changers in India, often on a **phone**. Not a tech-only crowd.
Tone: calm, trustworthy, plain language, no hype, no jargon.

## 2. Design principles
1. **Clarity over decoration.** A job card must be understood in 3 seconds: title, company, match, salary, mode, one action.
2. **Mobile first.** Every screen works at 360 px wide. Tap targets >= 44 px. No horizontal page scroll. Ever.
3. **Honest UI.** Never imply the app applied or that a resume is "verified". Truth checkbox gates downloads.
4. **Calm, not flashy.** Neutral surfaces, one blue accent, status colors only for meaning.
5. **Light and dark** themes, both fully designed (dark follows `prefers-color-scheme` and a manual toggle).
6. **Accessible:** visible focus ring, AA contrast, labels on every control, reduced-motion respected.

## 3. Design tokens

### Color — light
| Token | Value | Use |
|---|---|---|
| `--bg` | `#f8fafc` | page background |
| `--bg-subtle` | `#f1f5f9` | subtle fills |
| `--panel` | `#ffffff` | cards, panels |
| `--hover` | `#f1f5f9` | hover fill |
| `--line` / `--line2` | `#e2e8f0` / `#cbd5e1` | borders / stronger borders |
| `--fg` | `#0f172a` | main text |
| `--mut` | `#64748b` | secondary text |
| `--faint` | `#94a3b8` | placeholder, tertiary |
| `--ink` / `--onink` | `#0f172a` / `#ffffff` | primary (dark) buttons, badges |
| `--accent` | `#2563eb` (hover `#1d4ed8`, subtle `#eff6ff`) | links, selection, highlights |
| success | text `#166534`, bg `#f0fdf4`, border `#bbf7d0` | match high, "Ready" |
| warning | text `#92400e`, bg `#fffbeb`, border `#fde68a` | gaps, warnings, mid match |
| error | text `#b91c1c`, bg `#fef2f2`, border `#fecaca` | failed, senior-level badge |
| info | text `#1e40af`, bg `#eff6ff`, border `#bfdbfe` | neutral info |

### Color — dark
`--bg #09090b`, `--bg-subtle #121215`, `--panel #141418`, raised `#1c1c22`, `--hover #1f1f26`, `--line #27272a`,
`--line2 #3f3f46`, `--fg #fafafa`, `--mut #a1a1aa`, `--faint #71717a`, `--ink #fafafa`, `--onink #09090b`,
`--accent #3b82f6` (hover `#60a5fa`, subtle `#172554`), success `#4ade80 / #052e16 / #14532d`,
warning `#fbbf24 / #3a1d05 / #78350f`, error `#f87171 / #3b0d0c / #7f1d1d`, info `#60a5fa / #0f2552 / #1e3a8a`.

### Typography
- **Sans (UI):** Geist 400/500/600/700, fallback system-ui. Base size **14px / 1.55**.
- **Mono (numbers, tags, counters):** Geist Mono 400/500/600.
- **Serif accent (logo wordmark only):** Newsreader *italic* 500/600.

### Radius, elevation, spacing
- Radius: 6 (chips/inputs) · 8 (buttons/cards) · 12 (panels) · 16 (dialogs).
- Shadows: soft slate shadows `xs → lg`, plus one "float" for popovers. Dark theme uses heavier black shadows.
- Spacing: 4px scale (4, 8, 12, 16, 24). Page gutter: 12–14 px on mobile, wider on desktop.

## 4. Layout
- **Desktop (> 980 px):** top bar, then two columns — **left sidebar** (setup steps) and **right main area** (jobs).
- **Tablet / mobile (<= 980 px):** single column; setup cards stack above the job list.
- **Top bar:** logo "Resumeit", AI status pill (green dot = AI ready), Template select, Length select, theme toggle, menu.
  On phones the controls wrap so all of them stay visible, and the header scrolls away with the page. Below 980 px a
  "See N jobs" link jumps past the setup cards.
- **Left sidebar — 3 numbered steps:** (1) Upload resume (drop zone, "Paste text"), (2) Find jobs (search terms chips,
  location, boards, "Find jobs" button, optional "also build resumes"), (3) Add a job by link/paste.
- **Hosted notice:** when the app runs on a public address, a warning strip sits above the jobs (no password set; data can be lost).
- **Main area — Jobs:** title + summary line, tabs, toolbar, filter drawer, job list.

## 5. Screens and components

### 5.1 Jobs list (the main screen)
- **Tabs** (with counts): All · Ready · Not built · In progress · Low match · Failed · Applied.
- **Toolbar:** search box, sort select (Newest / Best match), "Build N matching" primary button, "Stop queue".
- **Filters drawer** (collapsible, shows a count badge): min salary (LPA), "salary shown", work mode
  (remote/hybrid/on-site), job type, posted date, **"only jobs for my level" + "my experience (yrs)"**,
  "India, or remote if abroad", "matches my resume skills", "hide warnings".
- **Job card** (grid: score | details | actions):
  - Left: circular/boxed **score** — `78% match` after a resume is built, or `N skills` before; thin progress bar.
    Colors: >= 70 green, 45–69 amber, < 45 red/neutral.
  - Middle: **title**, `company · location · posted · board · open link`, info chips (salary, mode, type, age),
    skill chips (matched = green, gaps = amber "gap: X"), error/flag text.
  - Right: flags (e.g. `7+ yrs` in red if above your level), **Application status select**
    (Not applied / Applied / Interview / Rejected / Offer — set by hand), status tag, action buttons:
    Not built → **Build**; Ready → **Preview**, PDF, DOCX, Folder, Cover letter, Rebuild; always a delete icon.
  - On mobile the card stacks: score + title on top, chips, then wrapped full-width action buttons.
- **Empty states:** no resume → "Upload resume" button; no jobs → "Find jobs"/"Add a job"; filtered out → "Show all jobs".
- **Loading:** skeleton rows; progress bar while scraping/building.

### 5.2 Resume preview dialog
Header: title, **template select** (12, also picked from a thumbnail gallery; `#templates` page; footer links every page), PDF and DOCX buttons
(**locked until the user ticks** "I have read this resume and checked it is true"), close. Body: match summary,
"What changed" diff (open by default), live resume iframe preview, and a **chat box** ("Customize with chat") for edits in plain language.

### 5.3 Other dialogs
Paste resume text, add job (link or description), issues log, AI setup help. **Review your resume** is a normal form (contact,
summary, skills, repeatable jobs / projects / education with Add and Remove); raw JSON sits under "Advanced".
**More menu:** Jobs folder (local only), Backup, Restore backup (asks first), Fix 2-page PDFs.
On phones every dialog fills the screen, with the title and Close button in the first row.

### 5.4 Buttons, inputs, tags
- Buttons: default (outlined, 8px radius), **primary** (`--ink` fill), `sm`, `ghost`, `icon`. Min height 44px on touch, 24px with a mouse.
- Inputs/selects: 1px `--line2` border, 8px radius, focus ring `--ring`. 16px text on touch, or iOS zooms the page.
- Tags/chips: small mono text, pill shape; green (matched/ready), amber (gap/warning), red (failed/senior), neutral.

## 6. Hard UX rules (do not design against these)
1. No "Auto-apply" or "Apply for me" button, anywhere. Only an "open job" link to the original site.
2. Resume downloads stay locked until the truth checkbox is ticked.
3. Missing skills are shown as **gaps**, never hidden or faked.
4. Cost-aware: anything that uses an AI call says so (e.g. "Build 12 matching — about 12 AI calls").
5. Filters must never silently hide everything: always offer "Show all jobs (clear filters)".

## 7. Things a redesign may change / must keep
**May change:** visual style, spacing, icons, card arrangement, onboarding flow, illustrations, micro-animation.
**Must keep:** the features and rules above, light + dark, mobile-first behavior, plain-language copy,
the 12 resume templates, and the accessibility points in section 2.

## 8. Reference
- Current implementation: `static/index.html` (single file: HTML + CSS + vanilla JS, no framework).
- Layout check from 320 to 1920 px, both themes: `python scripts/e2e_check.py`.
- Screenshots of the current UI: `docs/img/home.png`, `home-dark.png`, `preview.png`, `mobile.png`.
- Product rules in depth: `docs/PLAN.md`.

## 9. Ready-to-paste prompt for a design AI
> You are a senior product designer. Read the attached `DESIGN.md` and screenshots. Design a modern, calm,
> mobile-first UI for Resumeit (job list + resume preview + onboarding), in light and dark. Keep the tokens,
> rules and components in the brief. Deliver: (1) mobile 390px and desktop 1280px screens for the Jobs list,
> a job card in every state, the Filters drawer, the Preview dialog and the empty/onboarding state;
> (2) a short component list; (3) any token changes you propose and why.
