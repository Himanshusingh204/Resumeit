import base64

from fastapi.testclient import TestClient

from app import boards, db, scrape
from app.main import app

c = TestClient(app, base_url="http://myapp.onrender.com")


def _auth(pw):
    return {"authorization": "Basic " + base64.b64encode(f"u:{pw}".encode()).decode()}


def test_hosted_needs_password(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    assert c.get("/api/health").status_code == 401
    assert c.get("/api/health", headers=_auth("bad")).status_code == 401
    assert c.get("/api/health", headers=_auth("s3cret")).status_code == 200
    assert c.post("/api/queue/stop", headers={**_auth("s3cret"), "origin": "https://evil.com"}).status_code == 403


def test_not_hosted_still_local_only(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.delenv("RENDER", raising=False)
    assert c.get("/api/health").status_code == 403


def test_render_without_host_env_loads(monkeypatch):
    """Render service started without our Dockerfile (no HOST env) must still answer its public host name."""
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.setenv("RENDER", "true")
    assert c.get("/api/health", headers={"host": "resumeit-he9g.onrender.com"}).status_code == 200


def test_public_without_password_loads(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.setenv("HOST", "0.0.0.0")
    assert c.get("/api/health").status_code == 200
    assert c.post("/api/queue/stop", headers={"origin": "https://evil.com"}).status_code == 403


def test_api_board_rows_are_stored_and_filtered(monkeypatch):
    rows = [boards._row("remotive", "https://r/1", "Shipping Technician", "Acme", "Worldwide", "2026-11-01", "<p>Pack boxes</p>"),
            boards._row("remotive", "https://r/2", "Python Dev", "Foo", "EU", "2026-11-01", "<p>Code</p>")]
    monkeypatch.setattr(boards, "_fetch", lambda site, term: rows)
    assert [r["title"] for r in boards.search("remotive", "shipping technician")] == ["Shipping Technician"]
    monkeypatch.setattr(boards, "search", lambda site, term, n: rows[:1])
    assert len(scrape.scrape("shipping technician", sites=("remotive",))) == 1
    assert db.q("SELECT description FROM jobs")[0]["description"].strip() == "Pack boxes"
