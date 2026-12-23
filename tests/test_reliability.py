"""What happens when things go wrong: busy AI, blocked boards, double clicks, restarts, bad backups, hosted mode."""
import io, json, sqlite3, subprocess, sys, zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ai, config, db, export, fetch, main, scrape
from conftest import PROFILE

client = TestClient(main.app)


@pytest.fixture
def profile():
    db.kv_set("profile", PROFILE)


# ------------------------------------------------------------------ AI
@pytest.fixture
def openai(monkeypatch):
    """Feed complete() a list of answers: status codes, (429, headers) or exceptions. Returns (calls, waits)."""
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.delenv("AI_MAX_CALLS_PER_DAY", raising=False)
    calls, waits = [], []
    monkeypatch.setattr(ai.time, "sleep", waits.append)

    def use(*answers):
        def post(url, **kw):
            a = answers[min(len(calls), len(answers) - 1)]
            calls.append(url)
            if isinstance(a, Exception):
                raise a
            code, headers = a if isinstance(a, tuple) else (a, {})
            return httpx.Response(code, headers=headers, json={"choices": [{"message": {"content": "hi"}}]}, request=httpx.Request("POST", url))
        monkeypatch.setattr(ai.httpx, "post", post)
        return calls, waits
    return use


def test_busy_ai_is_retried_and_retry_after_is_respected(openai):
    calls, waits = openai((429, {"retry-after": "7"}), 503, 200)
    assert ai.complete("s", "u") == "hi"
    assert len(calls) == 3 and waits == [7, ai.RETRY_WAITS[1]]


@pytest.mark.parametrize("answer,tries,words", [
    (401, 1, "refused the API key"), (429, 3, "free quota"), (503, 3, "not answering"),
    (httpx.ReadTimeout("slow"), 1, "not answering"), (httpx.ConnectError("down"), 3, "not answering"), (400, 1, "request failed")])
def test_ai_failures_give_a_readable_reason(openai, answer, tries, words):
    calls, _ = openai(answer)
    with pytest.raises(RuntimeError, match=words):
        ai.complete("s", "u")
    assert len(calls) == tries


def test_daily_ai_cap(openai, monkeypatch):
    calls, _ = openai(200)
    monkeypatch.setenv("AI_MAX_CALLS_PER_DAY", "2")
    ai.complete("s", "u"), ai.complete("s", "u")
    with pytest.raises(RuntimeError, match="Daily limit of 2"):
        ai.complete("s", "u")
    assert len(calls) == 2
    db.kv_set("ai_usage", {"day": "2000-01-01", "calls": 99})  # yesterday does not count
    assert ai.complete("s", "u") == "hi"


# ------------------------------------------------------------------ queue
def test_double_click_builds_once(profile, monkeypatch, job_row):
    sent = []
    monkeypatch.setattr(main.fast_pool, "submit", lambda *a: sent.append(a))
    jid = job_row()
    for _ in range(2):
        assert client.post(f"/api/jobs/{jid}/tailor").status_code == 200
    db.x("UPDATE jobs SET status='tailoring' WHERE id=?", jid)
    client.post(f"/api/jobs/{jid}/tailor")
    assert len(sent) == 1 and main._queue([jid]) == []


def test_restart_puts_unfinished_jobs_back_and_says_so(job_row):
    a, b = job_row("https://j/a"), job_row("https://j/b")
    db.x("UPDATE jobs SET status='tailoring' WHERE id=?", a)
    with TestClient(main.app) as c:  # entering the context runs the server start-up
        assert {j["status"] for j in c.get("/api/jobs").json()} == {"new"}
        assert [i["kind"] for i in c.get("/api/issues").json()] == ["interrupted"]
    with TestClient(main.app) as c:
        assert len(c.get("/api/issues").json()) == 1  # nothing was waiting this time


def test_scan_and_mcp_do_not_reset_a_running_queue(tmp_path, job_row):
    jid = job_row()
    db.x("UPDATE jobs SET status='tailoring' WHERE id=?", jid)
    copy = tmp_path / "data"
    copy.mkdir()
    db.copy_to(copy / "resumeit.db")
    import os
    subprocess.run([sys.executable, "-c", "import app.scan, app.mcp_server"], check=True, cwd=config.ROOT, timeout=60, env={**os.environ, "DATA_DIR": str(copy)})
    c = sqlite3.connect(copy / "resumeit.db")
    assert c.execute("SELECT status FROM jobs").fetchone()[0] == "tailoring"
    c.close()


# ------------------------------------------------------------------ job boards
def test_failing_board_is_paused_then_tried_again(monkeypatch):
    now, calls, broken = [1000.0], [], [True]
    monkeypatch.setattr(scrape.time, "time", lambda: now[0])

    def board(**kw):
        calls.append(kw["search_term"])
        if broken[0]:
            raise RuntimeError("blocked")
        return []
    monkeypatch.setattr(scrape, "_jobspy", board)
    for t in "abcde":
        scrape.scrape(t, sites=("linkedin",))
    assert calls == ["a", "b", "c"] and scrape.paused() == ["linkedin"]
    assert "board_paused" in [i["kind"] for i in client.get("/api/issues").json()]
    now[0] += scrape.PAUSE_SECONDS + 1
    broken[0] = False
    scrape.scrape("f", sites=("linkedin",))
    assert calls[-1] == "f" and scrape.paused() == [] and db.kv_get("site_health") == {}


# ------------------------------------------------------------------ backup / restore, files
def _restore(data):
    return client.post("/api/restore", files={"f": ("b.zip", data, "application/zip")})


def _zip(**files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def test_backup_then_restore_brings_everything_back(profile, job_row):
    job_row()
    (export.JOBS_DIR / "d").mkdir(parents=True)
    (export.JOBS_DIR / "d" / "resume.txt").write_text("mine")
    saved = client.get("/api/backup").content
    client.delete("/api/jobs"), client.delete("/api/profile")
    (export.JOBS_DIR / "d" / "resume.txt").unlink()
    r = _restore(saved)
    assert r.status_code == 200 and r.json()["jobs"] == 1
    assert db.kv_get("profile") == PROFILE and (export.JOBS_DIR / "d" / "resume.txt").read_text() == "mine"
    assert (db.DB.parent / r.json()["previous"]).exists()  # what was there before is kept


@pytest.mark.parametrize("data", [b"not a zip", _zip(**{"other.txt": "x"}), _zip(**{"resumeit.db": "garbage" * 200}), _zip(**{"resumeit.db": ""})])
def test_bad_backup_changes_nothing(profile, job_row, data):
    job_row()
    assert _restore(data).status_code == 422
    assert db.kv_get("profile") == PROFILE and len(client.get("/api/jobs").json()) == 1


def test_restore_waits_for_running_builds(job_row):
    db.x("UPDATE jobs SET status='queued' WHERE id=?", job_row())
    assert _restore(client.get("/api/backup").content).status_code == 409


def test_export_leaves_no_temp_files(job_row):
    j = db.q("SELECT * FROM jobs WHERE id=?", job_row())[0]
    d = export.save(j, PROFILE, {})
    assert (d / "resume.pdf").exists() and not list(d.glob("*.tmp"))


# ------------------------------------------------------------------ hosted mode
@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.delenv("APP_PASSWORD", raising=False)


def test_health_reports_what_works(job_row):
    db.x("UPDATE jobs SET status='queued' WHERE id=?", job_row())
    h = client.get("/api/health").json()
    assert h["ok"] and h["jobs"] == 1 and h["queued"] == 1 and h["building"] == 0 and h["disk_writable"] and isinstance(h["pdf"], bool)


def test_public_mode_warns_and_never_opens_folders(public, monkeypatch, job_row):
    p = client.get("/api/profile").json()
    assert p["public"] and p["open"]
    assert client.post("/api/folder").status_code == 404
    db.x("UPDATE jobs SET resume='{}' WHERE id=?", jid := job_row())
    export.folder(db.q("SELECT * FROM jobs WHERE id=?", jid)[0]).mkdir(parents=True)
    assert client.post(f"/api/jobs/{jid}/folder").status_code == 404


def test_local_mode_is_not_marked_open(monkeypatch):
    monkeypatch.setenv("HOST", "127.0.0.1")
    p = client.get("/api/profile").json()
    assert not p["public"] and not p["open"]


@pytest.fixture
def web(monkeypatch):
    """Fake DNS and web: name -> ip, url -> response."""
    dns = {"good.example": "93.184.216.34", "inside.example": "10.0.0.5"}
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", (dns.get(host, host), port))])
    seen = []

    def get(url, **kw):
        seen.append(url)
        req = httpx.Request("GET", url)
        if "/jump" in url:
            r = httpx.Response(302, headers={"location": "http://inside.example/secret"}, request=req)
            r.next_request = httpx.Request("GET", "http://inside.example/secret")  # httpx.get fills this in
            return r
        return httpx.Response(200, text="<title>Dev</title>" + "Real job text. " * 30, request=req)
    monkeypatch.setattr(fetch.httpx, "get", get)
    return seen


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://169.254.169.254/latest/meta-data", "http://inside.example/", "http://[::1]/", "http://good.example/jump"])
def test_public_server_does_not_read_private_addresses(public, web, url):
    with pytest.raises(ValueError, match="public web page"):
        fetch.job_from_url(url)
    assert not any("inside" in u or "169.254" in u for u in web)


def test_public_server_still_reads_normal_links(public, web):
    assert fetch.job_from_url("https://good.example/job")[0] == "Dev"


def test_local_server_may_read_any_link(monkeypatch, web):
    monkeypatch.setenv("HOST", "127.0.0.1")
    assert fetch.job_from_url("http://inside.example/")[0] == "Dev"


def test_no_response_contains_a_secret(profile, monkeypatch, job_row):
    keys = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "APP_PASSWORD")
    for k in keys:
        monkeypatch.setenv(k, f"SECRET-{k}")
    jid = job_row()
    db.x("UPDATE jobs SET resume=? WHERE id=?", json.dumps(PROFILE), jid)
    monkeypatch.setattr(ai, "complete_json", lambda s, u: {"terms": ["dev"]})
    checked = 0
    for path, ops in main.app.openapi()["paths"].items():
        if "get" in ops:
            r = client.get(path.replace("{jid}", str(jid)).replace("{fmt}", "html"), auth=("u", "SECRET-APP_PASSWORD"))
            assert r.status_code < 500 and r.status_code != 401, path
            assert b"SECRET-" not in r.content, path
            checked += 1
    assert checked >= 10
