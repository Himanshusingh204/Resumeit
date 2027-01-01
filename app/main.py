import asyncio, base64, hashlib, io, json, logging, os, re, secrets, shutil, sqlite3, subprocess, sys, tempfile, threading, zipfile
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import asynccontextmanager, closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel

from . import ai, chromium, config, cover, db, details, diff, export, fetch, flags, guard, keepalive, resume, scrape, seo

log = logging.getLogger("resumeit")


def _reset_queue():
    """The build queue lives in memory. After a restart put unfinished jobs back and say so."""
    n = len(db.q("SELECT id FROM jobs WHERE status IN ('queued','tailoring')"))
    if n:
        db.x("UPDATE jobs SET status='new', error=NULL WHERE status IN ('queued','tailoring')")
        db.issue("interrupted", f"{n} job(s)", "the app was restarted while these were waiting or building; press Build again")


@asynccontextmanager
async def _lifespan(_app):
    _reset_queue()  # only when the web server starts: the daily scan and the MCP server import this module too
    if not resume._browser() and chromium.supported():
        chromium.install_in_background()
    keepalive.start()
    yield


app = FastAPI(lifespan=_lifespan)
LOCAL_HOSTS = ("127.0.0.1", "localhost", "testserver")
MAX_UPLOAD = 10 * 1024 * 1024  # a resume is never bigger than this


@app.middleware("http")
async def local_only(request, call_next):
    """Local: only answer the local browser (blocks DNS-rebinding and foreign Origins). Hosted (APP_PASSWORD set):
    require that password via HTTP Basic auth, and only accept writes from this site's own origin."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    origin = request.headers.get("origin")
    pw = os.getenv("APP_PASSWORD")
    if request.url.path == "/ping":  # health check and keep-awake: no password, and it reveals nothing
        return PlainTextResponse("ok")
    if request.url.path in seo.PATHS:
        return await call_next(request)
    if pw:
        try:
            given = base64.b64decode((request.headers.get("authorization") or "")[6:]).decode().partition(":")[2]
        except Exception:
            given = ""
        if not secrets.compare_digest(given.encode(), pw.encode()):
            if request.headers.get("authorization"):
                await asyncio.sleep(1)  # shortcut: slows password guessing, add a per-address limit if this ever serves strangers
            return PlainTextResponse("Login required", 401, {"WWW-Authenticate": 'Basic realm="Resumeit"'})
        allowed = (host,)
    else:
        allowed = (host,) if config.is_public() else LOCAL_HOSTS  # deployed: any host name is fine
        if host not in allowed:
            return PlainTextResponse("Forbidden host. Run it locally, or deploy it with HOST=0.0.0.0.", 403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and (urlparse(origin).hostname or "") not in allowed:
        return PlainTextResponse("Forbidden origin", 403)
    return await call_next(request)


db.init()
pool = ThreadPoolExecutor(2)       # bulk queue (search / "build all"); shortcut: 2 parallel AI calls
fast_pool = ThreadPoolExecutor(2)  # single clicks never wait behind a long bulk queue
_futs = {}                         # job id -> queued bulk future, so the queue can be stopped
_click_lock = threading.Lock()     # two quick clicks on Build must not start (and pay for) the same job twice
state = {"scraping": False, "msg": ""}


def _pages():
    """'auto' (default): one page, or two when the content really needs it. 'one': always one page."""
    return db.kv_get("pages") or "auto"


def _tailor(jid):
    rows = db.q("SELECT * FROM jobs WHERE id=?", jid)
    if not rows:  # deleted while it waited in the queue
        return
    job = rows[0]
    db.x("UPDATE jobs SET status='tailoring', error=NULL WHERE id=?", jid)
    try:
        profile = db.kv_get("profile")
        if resume.profile_problem(profile):  # fail locally, do not spend an AI call on an empty profile
            raise ValueError("resume profile is empty: re-upload your resume")
        why = None
        for attempt in (1, 2):  # a rejected answer is retried once, telling the AI what was wrong
            try:
                r, m = resume.tailor(profile, job, why)
                bad = resume.validate(r, profile)
                if bad:
                    raise ValueError("incomplete: " + bad)
                guard.check(r, profile)  # rule 1.2: nothing that is not already in the profile
                break
            except ValueError as e:
                if attempt == 2:
                    raise
                why = str(e)
                log.info("job %s rejected (%s), retrying once", jid, why)
        db.x("UPDATE jobs SET status='done', resume=?, match=?, flag=NULL WHERE id=?", json.dumps(r), json.dumps(m), jid)
        try:  # the resume is already safe in the DB; a disk/PDF problem must not undo that
            _, r2, flag = export.save_fit(job, r, m, _styled(), _pages())
            db.x("UPDATE jobs SET resume=?, flag=? WHERE id=?", json.dumps(r2), flag, jid)  # r2 = trimmed to one page
            if flag:
                db.issue("manual_trim", f"job {jid}: {job['title']} @ {job['company']}", flag)
        except Exception as e:
            db.issue("export_failed", f"job {jid}: {job['title']} @ {job['company']}", e)
    except Exception as e:
        log.warning("tailor failed for job %s: %s", jid, e)
        db.x("UPDATE jobs SET status='error', error=? WHERE id=?", str(e)[:500], jid)
        db.issue("tailor_failed", f"job {jid}: {job['title']} @ {job['company']}", e)


def _score_fit(ids=None):
    """Free, no-AI check: which of your skills a job mentions. Lets you pick jobs before spending AI calls."""
    if ids is not None and not ids:
        return
    profile = db.kv_get("profile")
    if resume.profile_problem(profile):
        return
    rows = db.q("SELECT id,title,description FROM jobs WHERE id IN (%s)" % ",".join(map(str, ids))) if ids else \
        db.q("SELECT id,title,description FROM jobs WHERE fit IS NULL")
    for j in rows:
        db.x("UPDATE jobs SET fit=? WHERE id=?", json.dumps(resume.relevance(profile, j)), j["id"])


def _score_req():
    """Free: years / US-only / clearance / sponsorship read from each new job's text (needs no profile)."""
    for j in db.q("SELECT id,description FROM jobs WHERE req IS NULL"):
        db.x("UPDATE jobs SET req=? WHERE id=?", json.dumps(flags.requirements(j["description"])), j["id"])


def _score_info():
    """Free: salary, work mode, job type and warning tags for jobs that have none yet."""
    for j in db.q("SELECT id,title,description,board FROM jobs WHERE info IS NULL"):
        db.x("UPDATE jobs SET info=? WHERE id=?",
             json.dumps(details.details(j["description"], details.parse(j["board"]), j["title"])), j["id"])


def _queue(ids):
    """Tailor only jobs that share at least one skill with the resume; mark the rest 'skipped' (no AI call)."""
    profile, futures = db.kv_get("profile"), []
    for i in ids:
        rows = db.q("SELECT * FROM jobs WHERE id=?", i)
        if not rows:
            continue
        job = rows[0]
        if job["status"] in ("queued", "tailoring"):
            continue  # already on its way
        if resume.relevance(profile, job):
            db.x("UPDATE jobs SET status='queued', error=NULL WHERE id=?", i)
            f = _futs[i] = pool.submit(_tailor, i)
            f.add_done_callback(lambda fut, i=i: _futs.pop(i, None) if _futs.get(i) is fut else None)  # no stale futures
            futures.append(f)
        else:
            db.x("UPDATE jobs SET status='skipped', error='Low match: none of your skills appear in this job' WHERE id=?", i)
    return futures


def _years():
    return flags.my_years(db.kv_get("profile"), db.kv_get("my_years"))


def _need_profile():
    bad = resume.profile_problem(db.kv_get("profile"))
    if bad:
        raise HTTPException(400, f"Upload your base resume first ({bad})")


def _ai_name():
    try:
        return ai.provider()
    except Exception as e:
        return f"NOT CONFIGURED: {e}"


_score_fit()  # jobs scraped before the fit column existed
_score_req()
_score_info()


@app.get("/")
def index():
    return FileResponse(config.ROOT / "static" / "index.html")


@app.get("/about")
@app.get("/robots.txt")
@app.get("/sitemap.xml")
@app.get("/llms.txt")
def public_page(request: Request):
    text, media = seo.page(request.url.path, request.base_url)
    return Response(text, media_type=media)


@app.get("/api/health")
def health():
    """For a quick check that the server, database and AI setting are fine."""
    try:
        db.q("SELECT 1")
        ok = True
    except Exception:
        ok = False
    count = {r["status"]: r["n"] for r in db.q("SELECT status, count(*) n FROM jobs GROUP BY status")} if ok else {}
    return {"ok": ok, "ai": _ai_name(), "jobs": sum(count.values()) if ok else None, "pdf": bool(resume._browser()),
            "disk_writable": os.access(db.DB.parent, os.W_OK), "queued": count.get("queued", 0), "building": count.get("tailoring", 0)}


@app.get("/api/profile")
def get_profile():
    p = db.kv_get("profile")
    return {"profile": p, "ai": _ai_name(), "problem": resume.profile_problem(p), "template": db.kv_get("template") or "classic", "accent": db.kv_get("accent") or "", "pages": _pages(),
            "years": _years(), "years_set": db.kv_get("my_years") is not None,
            "public": config.is_public(), "open": config.is_public() and not os.getenv("APP_PASSWORD")}


class Years(BaseModel):
    years: int | None = None  # None = work it out from the resume


@app.post("/api/years")
def set_years(b: Years):
    """Your experience in years. Used to hide jobs that ask for much more."""
    if b.years is None:
        db.x("DELETE FROM kv WHERE k='my_years'")
    else:
        db.kv_set("my_years", max(0, min(b.years, 50)))
    return {"years": _years()}


class Tpl(BaseModel):
    t: str


@app.post("/api/template")
def set_template(b: Tpl):
    if b.t not in resume.TEMPLATES:
        raise HTTPException(400, "unknown template")
    db.kv_set("template", b.t)  # used for the PDFs written to the jobs folder
    return {"ok": True}


class Pages(BaseModel):
    p: str


@app.get("/api/templates/preview")
def template_preview(t: str = "classic", builder: bool = False):
    """A template filled with your own resume (the builder draft if asked), or a made-up one before you upload."""
    r = (_draft().get("resume") if builder else None) or db.kv_get("profile")
    return HTMLResponse(resume.render_html(r if not resume.profile_problem(r) else resume.SAMPLE, _styled(t)))


@app.post("/api/pages")
def set_pages(b: Pages):
    if b.p not in ("auto", "one"):
        raise HTTPException(400, "p must be 'auto' or 'one'")
    db.kv_set("pages", b.p)
    return {"ok": True}


def _open(path):
    if config.is_public():
        raise HTTPException(404, "Folders open only when Resumeit runs on your own computer. Use PDF, DOCX or Backup.")
    path.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(path)  # noqa: S606
    else:
        try:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except OSError:
            raise HTTPException(501, f"Could not open the folder here; it is at {path}")


@app.post("/api/folder")
def open_jobs_folder():
    _open(export.JOBS_DIR)
    return {"path": str(export.JOBS_DIR)}


@app.post("/api/jobs/{jid}/folder")
def open_job_folder(jid: int):
    d = export.folder(job(jid))
    if not d.exists():
        raise HTTPException(404, "No folder yet for this job (resume not built)")
    _open(d)
    return {"path": str(d)}


def _profile_changed():
    """Keep the rest of the app in step with a new resume: re-count matching skills, drop a builder draft of the old one."""
    db.x("DELETE FROM kv WHERE k='builder'")
    db.x("UPDATE jobs SET fit=NULL")
    _score_fit()


def _parse(text):
    """Resume text -> profile, or an error the user can act on."""
    if len(text.strip()) < 80:
        raise HTTPException(422, "No readable text found (scanned or image PDF?). Upload a DOCX/TXT or use 'Paste text'.")
    try:
        p = resume.parse_profile(text)
    except Exception as e:
        raise HTTPException(500, str(e))
    bad = resume.profile_problem(p)
    if bad:
        raise HTTPException(422, f"The resume could not be understood ({bad}). Your previous profile was kept.")
    return p


def _save_profile(p):
    db.kv_set("profile", p)
    _profile_changed()
    return p


async def _read_upload(f):
    try:
        data = await f.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "File is larger than 10 MB. Use a smaller file or 'Paste text'.")
        return resume.extract_text(f.filename or "", data)
    except HTTPException:
        raise
    except Exception as e:  # corrupt, empty or password-protected file
        raise HTTPException(422, f"Could not open this file ({type(e).__name__}). Try a DOCX/TXT or 'Paste text'.")


@app.post("/api/profile/upload")
async def upload(f: UploadFile):
    return _save_profile(_parse(await _read_upload(f)))


class Text(BaseModel):
    text: str


@app.post("/api/profile/text")
def profile_text(t: Text):
    return _save_profile(_parse(t.text))


@app.delete("/api/profile")
def delete_profile():
    db.x("DELETE FROM kv WHERE k='profile'")  # tailored resumes already built are kept
    _profile_changed()
    return {"ok": True}


@app.put("/api/profile")
def put_profile(p: dict):
    return _save_profile(p)


# ---------------------------------------------------------------- AI Resume Builder: a draft kept apart until saved
def _draft():
    return db.kv_get("builder") or {}


def _view(d):
    return {"resume": d.get("resume"), "reply": d.get("reply"), "notes": d.get("notes") or []}


@app.get("/api/builder")
def builder_get():
    return _view(_draft())


@app.post("/api/builder")
async def builder_make(message: str = Form(""), start: str = Form(""), f: UploadFile | None = File(None)):
    """A dropped file (or start=scratch) begins a new draft; otherwise continue the draft, or start from the saved resume,
    or from the typed text alone."""
    msg, d = message.strip()[:12000], {} if start == "scratch" else _draft()
    text = await _read_upload(f) if f else None
    return await asyncio.to_thread(_build_draft, msg, d, text, start == "scratch")  # AI calls must not freeze the server


def _build_draft(msg, d, text, scratch):
    if text is not None:
        d = {"source": _parse(text)}
    source = d.get("source") or (None if scratch else db.kv_get("profile"))
    if not source:
        if not msg:
            raise HTTPException(400, "Type your details, or drop your old resume")
        source = resume.normalize({}, "")
    notes = [*(d.get("notes") or []), *([msg] if msg else [])]
    typed = "\n".join(notes)  # what the user typed in any turn is their own fact
    why = None
    for attempt in (1, 2):  # a rejected answer is retried once, telling the AI what was wrong
        try:
            r, reply = resume.build(source, d.get("resume") or source, msg, why)
            bad = resume.validate(r, source)
            if bad == "resume has no name":
                raise ValueError("no name: add your name to what you type, for example 'My name is Asha Verma'")
            if bad:
                raise ValueError("incomplete: " + bad)
            allowed, added = resume.allowed_for_builder(source, r, typed)
            guard.check(r, allowed)
            break
        except ValueError as e:
            if attempt == 2:
                raise HTTPException(422, str(e))
            why = str(e)
        except RuntimeError as e:
            raise HTTPException(502, str(e))
    for new, made in added:  # checked now: they are part of the facts for the next turn
        new["bullets"] = made.get("bullets") or []
    allowed.pop("user_note", None)
    d = {"source": allowed, "resume": r, "reply": reply, "notes": notes[-20:]}
    db.kv_set("builder", d)
    return _view(d)


@app.put("/api/builder")
def builder_edit(p: dict):
    """The draft filled in by hand: no AI, and what you type is your own fact."""
    r = resume.normalize(p, "")
    if not r["name"]:
        raise HTTPException(422, "Your name is needed")
    d = {"source": r, "resume": r, "reply": "Edited by you.", "notes": _draft().get("notes") or []}
    db.kv_set("builder", d)
    return _view(d)


class Check(BaseModel):
    job: str = ""
    builder: bool = False


@app.post("/api/resume/check")
def resume_check(c: Check):
    r = _draft().get("resume") if c.builder else db.kv_get("profile")
    if not r:
        raise HTTPException(409, "Make or upload a resume first")
    return resume.review(r, c.job[:20000])


class Accent(BaseModel):
    c: str = ""  # six hex digits, empty = the template's own colour


@app.post("/api/accent")
def set_accent(a: Accent):
    if a.c and not re.fullmatch(r"[0-9a-f]{6}", a.c):
        raise HTTPException(400, "unknown colour")
    db.kv_set("accent", a.c)
    return {"ok": True}


def _styled(t=None):
    """Template name with the chosen accent colour, for every preview and file."""
    t = t or db.kv_get("template") or "classic"
    accent = db.kv_get("accent")
    return f"{t}@{accent}" if accent else t


@app.post("/api/builder/save")
def builder_save():
    """Make the draft the resume that job matching and every new build use."""
    d = _draft()
    if not d.get("resume"):
        raise HTTPException(409, "Make a resume first")
    _save_profile(d["resume"])
    db.kv_set("builder", {**d, "source": d["resume"]})
    return {"ok": True}


@app.delete("/api/builder")
def builder_clear():
    db.x("DELETE FROM kv WHERE k='builder'")
    return {"ok": True}


@app.get("/api/builder/resume.{fmt}")
def builder_download(fmt: str, t: str | None = None):
    r = _draft().get("resume")
    if not r:
        raise HTTPException(409, "Make a resume first")
    return _file(r, fmt, t, r.get("name") or "resume")


class Search(BaseModel):
    terms: list[str] = []  # empty = extract from the resume
    location: str = ""
    country: str = "in"
    sites: list[str] = ["indeed", "linkedin", "naukri"]
    results: int = 20
    hours_old: int = 168
    remote: bool = False
    auto: bool = False  # off by default: finding jobs must not spend AI calls unless asked


def _run_search(s):
    state.update(scraping=True, msg="Scraping job boards...")
    try:
        terms = [t.strip() for t in s.terms if t.strip()]
        if not terms:
            state["msg"] = "Reading keywords from your resume..."
            try:
                terms = resume.extract_terms(db.kv_get("profile"))
            except Exception as e:
                db.issue("keywords_failed", "resume", e)
        if not terms:
            state["msg"] = "No search terms: add some manually (see Issues)"
            return
        ids = []
        for i, t in enumerate(terms, 1):
            state["msg"] = f"Scraping {i}/{len(terms)}: {t}"
            ids += scrape.scrape(t, s.location, s.country, s.sites, s.results, s.hours_old, s.remote)
        _score_fit(ids)
        _score_req()
        _score_info()
        state["msg"] = f"{len(ids)} new jobs" + (", building resumes..." if s.auto else "")
        if s.auto:
            wait(_queue(ids))
        resting = [x for x in scrape.paused() if x in s.sites]
        state["msg"] = (f"Done: {len(ids)} new jobs" + ("" if s.auto else ". Pick the ones you want and press Build.")
                        + (f" Skipped for now because it keeps failing: {', '.join(resting)}." if resting else ""))
    except Exception as e:
        log.exception("search failed")
        state["msg"] = f"Scrape failed: {e}"
    finally:
        state["scraping"] = False


@app.get("/api/terms")
def terms():
    _need_profile()
    try:
        return {"terms": resume.extract_terms(db.kv_get("profile"))}
    except Exception as e:
        db.issue("keywords_failed", "resume", e)
        raise HTTPException(500, str(e))


@app.get("/api/issues")
def issues():
    return db.q("SELECT * FROM issues ORDER BY id DESC LIMIT 200")


@app.delete("/api/issues")
def clear_issues():
    db.x("DELETE FROM issues")
    return {"ok": True}


@app.post("/api/search")
def search(s: Search):
    _need_profile()
    if state["scraping"]:
        raise HTTPException(409, "A search is already running")
    state["scraping"] = True  # claim before the thread starts, else two quick clicks both pass
    threading.Thread(target=_run_search, args=(s,), daemon=True).start()
    return state


class Ids(BaseModel):
    ids: list[int] = []


@app.post("/api/jobs/tailor-pending")
def tailor_pending(b: Ids | None = None):
    """Build resumes for jobs still queued or failed (e.g. after fixing a bad profile)."""
    _need_profile()
    if state["scraping"]:
        raise HTTPException(409, "A search is running; its jobs are already queued")
    ids = [r["id"] for r in db.q("SELECT id FROM jobs WHERE status IN ('new','error') ORDER BY id DESC")]
    if b and b.ids:  # the page sends only the jobs you can see (not senior / abroad ones), so no AI call is wasted
        ids = [i for i in ids if i in set(b.ids)]
    return {"queued": len(_queue(ids))}  # jobs unrelated to the resume are skipped, not counted


@app.get("/api/status")
def status():
    return state


class Manual(BaseModel):
    title: str = ""
    company: str = ""
    url: str = ""
    description: str = ""  # empty + a url = read the posting from the link


@app.post("/api/jobs")
def add_job(m: Manual):
    _need_profile()
    title, company, desc = m.title, m.company, m.description.strip()
    if not desc:
        if not m.url.startswith("http"):
            raise HTTPException(422, "Paste the job description or give a job link")
        try:
            t, c, desc = fetch.job_from_url(m.url)
        except ValueError as e:
            raise HTTPException(422, str(e))
        title, company = title or t, company or c
    url = m.url or "manual:" + hashlib.sha1(desc.encode()).hexdigest()[:16]  # hash() changes every restart
    if db.q("SELECT 1 FROM jobs WHERE url=?", url):
        raise HTTPException(409, "Job already added")
    jid = db.x("INSERT INTO jobs(url,site,title,company,description) VALUES(?,?,?,?,?)",
               url, "manual", title or "Job", company or "-", desc)
    _score_fit([jid])
    _score_req()
    _score_info()
    fast_pool.submit(_tailor, jid)
    return {"id": jid}


TRACK = ("Applied", "Interview", "Rejected", "Offer")
HIDDEN_BY_DEFAULT = ("Applied", "Rejected")


@app.get("/api/jobs")
def jobs(hide_senior: bool = False, track: str = "", min_salary: float = 0, has_salary: bool = False, mode: str = "",
         type: str = "", max_age_days: int = 0, india_only: bool = False, only_my_skills: bool = False):
    """track: '' = everything, 'open' = hide Applied/Rejected, or one of TRACK.
    min_salary: lakh INR per year (USD etc. converted roughly); mode: remote|hybrid|onsite; type: full-time|contract|internship...;
    india_only: keep India jobs, and jobs abroad only if they are remote (not US-citizen/clearance only).
    only_my_skills: keep jobs that mention at least one skill from your resume."""
    rows = db.q("SELECT id,url,site,title,company,location,posted,status,error,match,fit,req,info,flag,track,tracked_at,"
                "(cover IS NOT NULL) AS has_cover FROM jobs ORDER BY id DESC")
    years = _years()
    out = []
    for j in rows:
        req = flags.parse(j.pop("req"))
        j["flags"], j["senior"], j["min_years"] = flags.labels(req), flags.is_senior(req, years, j["title"]), req.get("min_years")
        info = details.parse(j.pop("info"))
        j.update(salary=info.get("salary"), salary_lakh=info.get("salary_lakh"), salary_src=info.get("salary_src"),
                 mode=info.get("mode"), jtype=info.get("type"), tags=info.get("tags") or [], age_days=details.age_days(j["posted"]))
        j["region"] = details.region(j["location"], j["site"])
        j["location_ok"] = details.location_ok(j["region"], j["mode"], req)
        if hide_senior and j["senior"]:
            continue
        if (has_salary or min_salary) and j["salary_lakh"] is None:
            continue
        if min_salary and j["salary_lakh"] < min_salary:
            continue
        if mode and j["mode"] != mode:
            continue
        if type and j["jtype"] != type:
            continue
        if max_age_days and (j["age_days"] is None or j["age_days"] > max_age_days):
            continue
        if india_only and not j["location_ok"]:
            continue
        if only_my_skills and not json.loads(j["fit"] or "[]"):
            continue
        if track == "open" and j["track"] in HIDDEN_BY_DEFAULT:
            continue
        if track in TRACK and j["track"] != track:
            continue
        out.append(j)
    return out


class Track(BaseModel):
    status: str = ""  # one of TRACK, or "" to clear


@app.post("/api/jobs/{jid}/track")
def set_track(jid: int, b: Track):
    """The ONLY way a job becomes Applied/Interview/...: you press the button. The app never calls this itself."""
    job(jid)
    if b.status and b.status not in TRACK:
        raise HTTPException(400, "status must be one of " + ", ".join(TRACK) + " or empty")
    db.x("UPDATE jobs SET track=?, tracked_at=? WHERE id=?",
         b.status or None, datetime.now().strftime("%Y-%m-%d %H:%M") if b.status else None, jid)
    return {"ok": True}


@app.get("/api/jobs/{jid}/diff")
def job_diff(jid: int):
    j = job(jid)
    if not j["resume"]:
        raise HTTPException(409, "Resume not ready")
    return diff.diff(db.kv_get("profile") or {}, json.loads(j["resume"]))


@app.post("/api/jobs/{jid}/cover-letter")
def cover_letter(jid: int):
    """Optional, only when you ask. One AI call, facts from your profile only."""
    _need_profile()
    j = job(jid)
    try:
        text = cover.generate(db.kv_get("profile"), j)
    except Exception as e:
        db.issue("cover_failed", f"job {jid}: {j['title']} @ {j['company']}", e)
        raise HTTPException(422, str(e))
    db.x("UPDATE jobs SET cover=? WHERE id=?", text, jid)
    try:
        d = export.folder(j)
        d.mkdir(parents=True, exist_ok=True)
        (d / "cover_letter.md").write_text(text, encoding="utf-8")
    except Exception as e:
        db.issue("export_failed", f"job {jid} cover letter", e)
    return {"cover": text}


def _refit(jid):
    """Re-render an already built resume to one page. No AI call; only removes content."""
    rows = db.q("SELECT * FROM jobs WHERE id=?", jid)
    if not rows:
        return
    j = rows[0]
    try:
        _, r2, flag = export.save_fit(j, json.loads(j["resume"]), flags.parse(j["match"]), _styled(), _pages())
        db.x("UPDATE jobs SET resume=?, flag=? WHERE id=?", json.dumps(r2), flag, jid)
        if flag:
            db.issue("manual_trim", f"job {jid}: {j['title']} @ {j['company']}", flag)
    except Exception as e:
        db.issue("export_failed", f"job {jid}: refit", e)


@app.post("/api/jobs/refit")
def refit_all():
    """Fix resumes built before the one-page guard existed. No AI calls."""
    ids = [r["id"] for r in db.q("SELECT id FROM jobs WHERE status='done' AND resume IS NOT NULL")]
    for i in ids:
        pool.submit(_refit, i)
    return {"queued": len(ids)}


@app.post("/api/estimate")
def estimate(b: Ids):
    """How many AI calls a Build of these jobs would use (jobs sharing no skill with your resume are skipped free)."""
    profile = db.kv_get("profile") or {}
    rows = [r for i in b.ids for r in db.q("SELECT title,description FROM jobs WHERE id=?", i)]
    n = sum(1 for r in rows if resume.relevance(profile, r))
    return {"ai_calls": n, "skipped": len(rows) - n}


class SavedSearch(BaseModel):
    terms: list[str] = []
    location: str = ""
    country: str = "in"
    sites: list[str] = ["indeed", "linkedin", "naukri"]
    results: int = 20
    hours_old: int = 24
    remote: bool = False
    max_resumes: int = 5       # hard cap of AI calls per daily run
    hide_senior: bool = True   # do not spend AI calls on jobs above your level
    min_salary_lakh: float = 0  # skip jobs whose KNOWN salary is below this (lakh INR/yr); unknown salary is kept
    india_only: bool = True     # India jobs, or remote jobs abroad; skip on-site jobs abroad


@app.get("/api/saved-search")
def get_saved_search():
    return db.kv_get("saved_search") or {}


@app.put("/api/saved-search")
def put_saved_search(b: SavedSearch):
    db.kv_set("saved_search", b.model_dump())
    return b


@app.get("/api/backup")
def backup():
    """Zip of the database (a consistent copy) and the jobs/ folder."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if db.DB.exists():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # unique per call: parallel backups cannot collide
                tmp = Path(d) / "resumeit.db"
                db.copy_to(tmp)
                z.write(tmp, "resumeit.db")
        if export.JOBS_DIR.exists():
            for f in export.JOBS_DIR.rglob("*"):
                if f.is_file():
                    z.write(f, "jobs/" + f.relative_to(export.JOBS_DIR).as_posix())
    return Response(buf.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="resumeit_backup_{datetime.now():%Y%m%d_%H%M}.zip"'})


MAX_RESTORE = 1024 ** 3  # unpacked size


def _check_db(path):
    try:
        with closing(sqlite3.connect(path)) as c:
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            fine = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and {"kv", "jobs", "issues"} <= names
    except sqlite3.DatabaseError:
        fine = False
    if not fine:
        raise HTTPException(422, "The database in this backup is damaged. Nothing was changed.")


@app.post("/api/restore")
def restore(f: UploadFile):
    """Load a zip made by Backup. Everything is checked first, and the current database is kept as data/before_restore_*.db."""
    if state["scraping"] or db.q("SELECT 1 FROM jobs WHERE status IN ('queued','tailoring') LIMIT 1"):
        raise HTTPException(409, "Wait for the running search or builds to finish (or stop the queue), then restore")
    try:
        with zipfile.ZipFile(f.file) as z, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            if "resumeit.db" not in z.namelist():
                raise HTTPException(422, "This is not a Resumeit backup (no resumeit.db inside). Nothing was changed.")
            if sum(i.file_size for i in z.infolist()) > MAX_RESTORE:
                raise HTTPException(413, "This backup is too large to restore here")
            z.extractall(d)  # zipfile strips '..' and drive letters, so nothing lands outside d
            new = Path(d) / "resumeit.db"
            _check_db(new)
            kept = db.DB.parent / f"before_restore_{datetime.now():%Y%m%d_%H%M%S}.db"
            db.copy_to(kept)
            if (Path(d) / "jobs").is_dir():
                shutil.copytree(Path(d) / "jobs", export.JOBS_DIR, dirs_exist_ok=True)
            db.replace_from(new)
    except zipfile.BadZipFile:
        raise HTTPException(422, "This file is not a zip backup. Nothing was changed.")
    db.x("UPDATE jobs SET status='new', error=NULL WHERE status IN ('queued','tailoring')")  # the backup may be from mid-build
    return {"jobs": db.q("SELECT count(*) n FROM jobs")[0]["n"], "previous": kept.name}


@app.get("/api/jobs/{jid}")
def job(jid: int):
    r = db.q("SELECT * FROM jobs WHERE id=?", jid)
    if not r:
        raise HTTPException(404)
    return r[0]


@app.post("/api/jobs/{jid}/tailor")
def retailor(jid: int):
    _need_profile()
    with _click_lock:
        status = job(jid)["status"]
        f = _futs.pop(jid, None)
        waiting = bool(f and f.cancel())  # was in the bulk queue: this click wins
        if status == "tailoring" or (status == "queued" and not waiting):
            return {"ok": True}  # this job is already being built
        db.x("UPDATE jobs SET status='queued', error=NULL WHERE id=?", jid)  # at once, so the page never sees the old state and misses the finish
        fast_pool.submit(_tailor, jid)
    return {"ok": True}


@app.post("/api/queue/stop")
def stop_queue():
    n = 0
    for jid, f in list(_futs.items()):
        if f.cancel():
            db.x("UPDATE jobs SET status='new' WHERE id=? AND status='queued'", jid)
            n += 1
        _futs.pop(jid, None)
    return {"stopped": n}


@app.put("/api/jobs/{jid}/resume")
def edit(jid: int, r: dict):
    job(jid)  # 404 instead of silently saving nothing
    db.x("UPDATE jobs SET resume=? WHERE id=?", json.dumps(r), jid)
    return {"ok": True}


class Chat(BaseModel):
    message: str


@app.post("/api/jobs/{jid}/chat")
def chat(jid: int, b: Chat):
    """Edit a built resume by talking to it. Same truth guard and one-page fit as a normal build; nothing is saved if either fails."""
    j = job(jid)
    msg = b.message.strip()[:2000]
    if not msg:
        raise HTTPException(400, "Write what to change")
    if not j.get("resume"):
        raise HTTPException(400, "Build this resume first")
    profile = db.kv_get("profile") or {}
    try:
        r, reply = resume.chat_edit(profile, json.loads(j["resume"]), msg, j)
        bad = resume.validate(r, profile)
        if bad:
            raise ValueError("that change would leave the resume incomplete: " + bad)
        guard.check(r, resume.allowed_for_chat(profile, r, msg))
    except ValueError as e:  # includes the guard's rejection: show it, keep the old resume
        raise HTTPException(422, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    match = json.loads(j["match"]) if j.get("match") else {}
    try:
        _, r2, flag = export.save_fit(j, r, match, _styled(), _pages())
    except Exception as e:  # the PDF is a convenience; keep the edit
        db.issue("export_failed", f"job {jid}: {j['title']} @ {j['company']}", e)
        r2, flag = r, None
    db.x("UPDATE jobs SET resume=?, flag=? WHERE id=?", json.dumps(r2), flag, jid)
    return {"reply": reply, "resume": r2, "flag": flag}


@app.delete("/api/jobs")
def clear_jobs(status: str = ""):
    """status=error clears failed jobs; empty clears every job."""
    if status not in ("", "error"):
        raise HTTPException(400, "status must be empty or 'error'")
    db.x("DELETE FROM jobs WHERE status='error'" if status else "DELETE FROM jobs")
    return {"ok": True}


@app.delete("/api/jobs/{jid}")
def delete(jid: int):
    db.x("DELETE FROM jobs WHERE id=?", jid)
    return {"ok": True}


def _file(r, fmt, t, name):
    if fmt not in ("html", "pdf", "docx"):
        raise HTTPException(404)
    t = _styled(t)
    name = re.sub(r"[^\w-]+", "_", name, flags=re.A)[:80]  # ASCII: headers must be latin-1
    try:
        if fmt == "html":
            return HTMLResponse(resume.render_html(r, t))
        if fmt == "pdf":
            body, mt = resume.fit_one_page(r, t, _pages())[1], "application/pdf"  # same page rules as the saved file
        else:
            body, mt = resume.render_docx(r), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    except Exception as e:
        raise HTTPException(500, str(e))
    return Response(body, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})


@app.get("/api/jobs/{jid}/resume.{fmt}")
def download(jid: int, fmt: str, t: str | None = None):
    j = job(jid)
    if not j["resume"]:
        raise HTTPException(409, "Resume not ready")
    r = json.loads(j["resume"])
    return _file(r, fmt, t, f"{r.get('name', 'resume')}_{j['company']}_{j['title']}")
