import os, sys, tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# app.main opens its database on import: point it at a throwaway folder before that happens
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="resumeit_tests_")
os.environ["JOBS_DIR"] = os.path.join(os.environ["DATA_DIR"], "jobs")

from app import db, export, resume  # noqa: E402

PROFILE = {"name": "Rahul Sen", "email": "r@x.com", "skills": ["Python", "SQL"],
           "experience": [{"company": "Acme", "title": "Dev", "start": "2021", "end": "2024",
                           "bullets": ["Built REST APIs"]}],
           "projects": [], "education": [], "certifications": []}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own empty SQLite file; the real data/ folder is never touched."""
    monkeypatch.setattr(db, "DB", tmp_path / "t.db")
    db.init()
    yield
    main = sys.modules.get("app.main")
    for name in ("pool", "fast_pool") if main else ():  # a build still running would write into the next test's database
        pool = getattr(main, name)
        pool.shutdown(wait=True)
        setattr(main, name, type(pool)(2))


@pytest.fixture(autouse=True)
def isolated_export(tmp_path, monkeypatch):
    """Tests write to a temp jobs/ folder and skip the slow real PDF (one test uses the real browser)."""
    monkeypatch.setattr(export, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(resume, "render_pdf", lambda r, t="classic", scale=1.0: b"%PDF-stub")
    monkeypatch.setattr(resume, "pdf_pages", lambda pdf: 1)
    monkeypatch.setattr(resume, "page_fill", lambda pdf: 0.0)


@pytest.fixture
def job_row():
    def make(url="https://j/1", desc="Python and Kubernetes", title="Backend Engineer", company="Foo"):
        return db.x("INSERT INTO jobs(url,site,title,company,description) VALUES(?,?,?,?,?)",
                    url, "indeed", title, company, desc)
    return make
