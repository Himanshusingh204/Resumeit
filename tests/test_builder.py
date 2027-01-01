"""AI Resume Builder: drop an old resume, ask for changes, save it as the profile the whole app uses."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app import ai, db, keepalive, main, resume
from conftest import PROFILE

client = TestClient(main.app)
OLD = ("Rahul Sen r@x.com Developer at Acme 2021-2024. Built REST APIs with Python and SQL. "
       "Maintained services used by the billing team every day.")


def reply_with(resume, seen=None):
    def fake(system, user):
        if seen is not None:
            seen.append(user)
        if "convert a resume" in system:
            return copy.deepcopy(PROFILE)
        return {"resume": copy.deepcopy(resume), "reply": "Done."}
    return fake


def make(message="", file=None):
    return client.post("/api/builder", data={"message": message}, files={"f": file} if file else None)


def test_dropped_resume_makes_a_draft_without_touching_the_profile(monkeypatch):
    monkeypatch.setattr(ai, "complete_json", reply_with(PROFILE))
    r = make("make it neat", ("old.txt", OLD.encode()))
    assert r.status_code == 200 and r.json()["resume"]["name"] == "Rahul Sen"
    assert db.kv_get("profile") is None
    assert client.get("/api/builder").json()["resume"]["skills"] == ["Python", "SQL"]  # survives a reload


def test_without_a_file_it_works_on_the_saved_resume_and_then_on_the_draft(monkeypatch):
    db.kv_set("profile", PROFILE)
    first = {**PROFILE, "summary": "Developer who built REST APIs"}
    monkeypatch.setattr(ai, "complete_json", reply_with(first))
    assert make("add a summary").status_code == 200
    seen = []
    monkeypatch.setattr(ai, "complete_json", reply_with(first, seen))
    make("shorter please")
    assert "Developer who built REST APIs" in seen[0] and "shorter please" in seen[0]


def test_needs_a_resume_or_some_text_to_start_from():
    assert make("").status_code == 400


def test_invented_facts_are_rejected_and_the_old_draft_stays(monkeypatch):
    db.kv_set("profile", PROFILE)
    monkeypatch.setattr(ai, "complete_json", reply_with(PROFILE))
    make()
    fake = copy.deepcopy(PROFILE)
    fake["experience"][0]["company"] = "Google"
    monkeypatch.setattr(ai, "complete_json", reply_with(fake))
    assert make("make it impressive").status_code == 422
    assert client.get("/api/builder").json()["resume"]["experience"][0]["company"] == "Acme"


def test_a_skill_the_user_typed_earlier_still_counts_on_the_next_turn(monkeypatch):
    db.kv_set("profile", PROFILE)
    with_tally = {**PROFILE, "skills": ["Python", "SQL", "Tally"]}
    monkeypatch.setattr(ai, "complete_json", reply_with(with_tally))
    assert make("add Tally").status_code == 200
    assert make("shorter").status_code == 200


def test_saving_updates_the_profile_and_job_matching(monkeypatch, job_row):
    db.kv_set("profile", PROFILE)
    jid = job_row(desc="We need Tally")
    main._score_fit()
    monkeypatch.setattr(ai, "complete_json", reply_with({**PROFILE, "skills": ["Python", "SQL", "Tally"]}))
    make("add Tally")
    assert client.post("/api/builder/save").status_code == 200
    assert "Tally" in db.kv_get("profile")["skills"]
    assert json.loads(db.q("SELECT fit FROM jobs WHERE id=?", jid)[0]["fit"]) == ["Tally"]
    assert client.get("/api/builder").json()["resume"]  # the draft is still there to download


def test_editing_the_profile_elsewhere_rescores_jobs_and_drops_the_stale_draft(monkeypatch, job_row):
    db.kv_set("profile", PROFILE)
    jid = job_row(desc="We need Tally")
    main._score_fit()
    monkeypatch.setattr(ai, "complete_json", reply_with(PROFILE))
    make()
    client.put("/api/profile", json={**PROFILE, "skills": ["Tally"]})
    assert json.loads(db.q("SELECT fit FROM jobs WHERE id=?", jid)[0]["fit"]) == ["Tally"]
    assert client.get("/api/builder").json()["resume"] is None


def test_draft_downloads_and_start_over(monkeypatch):
    assert client.get("/api/builder/resume.pdf").status_code == 409
    db.kv_set("profile", PROFILE)
    monkeypatch.setattr(ai, "complete_json", reply_with(PROFILE))
    make()
    assert "Rahul Sen" in client.get("/api/builder/resume.html?t=modern").text
    assert client.get("/api/builder/resume.pdf").content == b"%PDF-stub"
    assert client.get("/api/builder/resume.docx").content[:2] == b"PK"
    client.delete("/api/builder")
    assert client.get("/api/builder").json()["resume"] is None


def test_keep_awake_runs_only_on_render(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    assert keepalive.start() is None
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com/")
    assert keepalive.url() == "https://x.onrender.com/ping"
    monkeypatch.setenv("KEEP_AWAKE", "0")
    assert keepalive.url() is None


def test_ping_answers_without_the_password_and_shows_nothing(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    assert client.get("/ping").text == "ok"
    assert client.get("/api/builder").status_code == 401


def test_search_engines_get_a_public_page_and_never_the_app(monkeypatch):
    db.kv_set("profile", PROFILE)
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    about = client.get("/about")
    assert about.status_code == 200 and 'href="https://x.onrender.com/about"' in about.text and "Rahul" not in about.text
    ld = about.text.split('<script type="application/ld+json">')[1].split("</script>")[0]
    assert json.loads(ld)["@graph"][1]["@type"] == "FAQPage"
    assert "Disallow: /\n" in client.get("/robots.txt").text
    assert "https://x.onrender.com/about" in client.get("/sitemap.xml").text
    assert client.get("/llms.txt").status_code == 200
    assert client.get("/").status_code == 401


def test_two_column_templates_keep_every_section_and_read_work_first():
    from app import resume
    for t in resume.COLUMNS:
        html = resume.render_html(resume.SAMPLE, t)
        assert "class=cols" in html
        order = [html.index(f"<h2>{h}</h2>") for h in ("Summary", "Experience", "Projects", "Skills", "Education", "Certifications")]
        assert order == sorted(order)


def test_template_preview_uses_your_resume_or_a_made_up_one():
    assert "Asha Verma" in client.get("/api/templates/preview?t=duo").text
    db.kv_set("profile", PROFILE)
    assert "Rahul Sen" in client.get("/api/templates/preview?t=duo").text


TYPED = "I am Rahul Sen, r@x.com. I worked as Developer at Acme from January 2021 to 2024 and built REST APIs. B.Com from Pune University 2020."
SCRATCH = {"name": "Rahul Sen", "email": "r@x.com",
           "experience": [{"company": "Acme", "title": "Developer", "start": "Jan 2021", "end": "2024", "bullets": ["Built REST APIs"]}],
           "education": [{"school": "Pune University", "degree": "B.Com", "year": "2020"}]}


def test_writes_a_resume_from_typed_text_alone(monkeypatch):
    monkeypatch.setattr(ai, "complete_json", reply_with(SCRATCH))
    r = make(TYPED)
    assert r.status_code == 200, r.json()
    assert r.json()["resume"]["experience"][0]["company"] == "Acme"
    assert make("shorter please").status_code == 200  # typed facts still count on the next turn


def test_a_job_typed_in_the_message_can_be_added_to_the_saved_resume(monkeypatch):
    db.kv_set("profile", PROFILE)
    r = copy.deepcopy(PROFILE)
    r["experience"].insert(0, {"company": "Zeta Labs", "title": "Engineer", "start": "2025", "end": "Present", "bullets": ["Built REST APIs"]})
    monkeypatch.setattr(ai, "complete_json", reply_with(r))
    assert make("I now work as Engineer at Zeta Labs since 2025, I build REST APIs").status_code == 200


def test_from_scratch_still_rejects_what_was_never_typed(monkeypatch):
    fake = copy.deepcopy(SCRATCH)
    fake["experience"][0]["company"] = "Google"
    monkeypatch.setattr(ai, "complete_json", reply_with(fake))
    assert make(TYPED).status_code == 422


def test_start_from_a_blank_page_ignores_the_saved_resume(monkeypatch):
    db.kv_set("profile", PROFILE)
    seen = []
    monkeypatch.setattr(ai, "complete_json", reply_with(SCRATCH, seen))
    assert client.post("/api/builder", data={"message": TYPED, "start": "scratch"}).status_code == 200
    assert "Python" not in seen[0]


def test_a_long_pasted_resume_is_not_cut_off(monkeypatch):
    seen = []
    monkeypatch.setattr(ai, "complete_json", reply_with(SCRATCH, seen))
    make(TYPED + " filler" * 600 + " LASTWORD")
    assert "LASTWORD" in seen[0]


def test_filling_the_form_by_hand_needs_no_ai():
    r = client.put("/api/builder", json={"name": "Rahul Sen", "skills": "Tally, GST", "languages": ["Hindi"]})
    assert r.status_code == 200 and r.json()["resume"]["skills"] == ["Tally", "GST"]
    assert client.post("/api/builder/save").status_code == 200
    assert db.kv_get("profile")["languages"] == ["Hindi"]


def test_languages_and_achievements_print_and_cannot_be_invented(monkeypatch):
    html = resume.render_html({**PROFILE, "languages": ["Hindi"], "achievements": ["Won a hackathon"]})
    assert "Hindi" in html and "Won a hackathon" in html
    db.kv_set("profile", PROFILE)
    monkeypatch.setattr(ai, "complete_json", reply_with({**PROFILE, "languages": ["French"]}))
    assert make("make it neat").status_code == 422


@pytest.mark.parametrize("name", list(resume.TEMPLATES))
def test_every_template_takes_an_accent_colour(name):
    assert "#123456" in resume.render_html(PROFILE, f"{name}@123456")
    assert "#123456" not in resume.render_html(PROFILE, name)


def test_resume_check_scores_and_names_missing_job_keywords():
    db.kv_set("profile", PROFILE)
    r = client.post("/api/resume/check", json={"job": "Need Python, Docker and Tally"}).json()
    assert 0 < r["score"] < 100 and r["tips"]
    assert "Python" in r["matched"] and {"Docker", "Tally"} <= set(r["missing"])


GROUPED = {**PROFILE, "skill_groups": [{"name": "Backend", "items": ["Python", "Cobol"]}],
           "projects": [{"name": "Shop", "tech": "Python", "about": "A booking site", "bullets": []}],
           "education": [{"school": "Pune University", "degree": "BCA", "year": "2023 - 2026", "grade": "75%"}]}


def test_skill_headings_project_line_and_percentage_print():
    html = resume.render_html(GROUPED)
    assert "Backend" in html and "A booking site" in html and "75%" in html
    assert "Cobol" not in html  # a heading only lists skills the resume has
    assert "SQL" in html  # skills under no heading are still printed


def test_ai_cannot_change_a_percentage(monkeypatch):
    db.kv_set("profile", GROUPED)
    r = copy.deepcopy(GROUPED)
    r["education"][0]["grade"] = "95%"
    monkeypatch.setattr(ai, "complete_json", reply_with(r))
    assert make("improve it").status_code == 422
