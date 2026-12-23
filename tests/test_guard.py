"""Truth guard against exaggeration: what must be rejected, and honest rewording that must pass."""
import copy

import pytest

from app import guard

TECH = {"name": "Asha Rao", "summary": "Backend developer", "skills": ["Python", "FastAPI", "SQL", "Redis"],
        "experience": [{"company": "Acme", "title": "Developer", "start": "2022", "end": "2024", "bullets": [
            "Contributed to the payment service in Python", "Built REST APIs with FastAPI and SQL", "Wrote unit tests for the billing module"]}],
        "projects": [{"name": "Tracker", "tech": "Python, SQL", "bullets": ["Made a small expense tracking app"]}]}


def _with_bullet(profile, text, key="experience"):
    r = copy.deepcopy(profile)
    r[key][0]["bullets"] = [text]
    return r


@pytest.mark.parametrize("bullet,reason", [
    ("Led the payment service in Python", "leadership"),
    ("Built REST APIs with FastAPI and managed a team of developers", "leadership"),
    ("Built the payment service in Python", "drops that"),
    ("Built REST APIs with FastAPI used company-wide", "bigger scope"),
    ("Built REST APIs with FastAPI serving millions of requests", "bigger scope"),
    ("Negotiated vendor contracts and reduced office spending", "no source"),
    ("Built REST APIs with FastAPI and Kubernetes", "tool not in profile: Kubernetes"),
])
def test_exaggerated_bullets_are_rejected(bullet, reason):
    assert any(reason in p for p in guard.truth_problems(_with_bullet(TECH, bullet), TECH))


@pytest.mark.parametrize("summary,reason", [
    ("Backend developer with 8 years of experience", "claims 8 years"),
    ("Backend developer skilled in AWS and Python", "tool not in profile: AWS"),
])
def test_exaggerated_summary_is_rejected(summary, reason):
    assert any(reason in p for p in guard.truth_problems({**copy.deepcopy(TECH), "summary": summary}, TECH))


def test_project_bullets_are_checked_too():
    assert guard.truth_problems(_with_bullet(TECH, "Led hiring across four regional offices", "projects"), TECH)


def _role(title, bullets, skills, summary=""):
    return {"name": "N", "summary": summary, "skills": skills,
            "experience": [{"company": "Co", "title": title, "start": "2021", "end": "2024", "bullets": bullets}]}


@pytest.mark.parametrize("source,skills,rewrite", [
    ("Built REST APIs with FastAPI and SQL", ["FastAPI", "SQL"], "Designed and built REST APIs using FastAPI and SQL"),
    ("Cut p95 latency by 30% with caching", ["Redis"], "Reduced p95 latency by 30% through caching"),
    ("Contributed to the payment service", ["Python"], "Contributed to the payment service, improving its Python code"),
    ("Helped migrate the database to MySQL", ["MySQL"], "Helped the team migrate its database to MySQL"),
    ("Led a team of 4 developers", ["Java"], "Managed a team of 4 developers"),
    ("Prepared GST returns and TDS filings in Tally", ["Tally", "GST"], "Filed GST returns and TDS using Tally"),
    ("Did bank reconciliation every month for 12 accounts", ["Excel"], "Completed monthly bank reconciliation for 12 accounts in Excel"),
    ("Handled accounts payable and vendor invoices", ["Accounts Payable"], "Processed vendor invoices and accounts payable on schedule"),
    ("Managed warehouse inventory of 2,000 items", ["Inventory"], "Managed inventory of 2,000 items across the warehouse"),
    ("Prepared packing lists and shipping bills for export", ["Logistics"], "Prepared export documentation including packing lists and shipping bills"),
    ("Coordinated dispatch with transporters", ["Logistics"], "Coordinated daily dispatch schedules with transporters"),
    ("Cared for ICU patients and recorded vital signs", ["Patient Care"], "Monitored ICU patients and recorded their vital signs"),
    ("Assisted doctors during ward rounds", ["Nursing"], "Assisted doctors on ward rounds and patient updates"),
    ("Answered customer calls and emails", ["Customer Service"], "Resolved customer questions by phone calls and emails"),
    ("Taught maths to class 8 students", ["Teaching"], "Taught class 8 maths with clear lesson plans"),
])
def test_honest_rewording_is_accepted(source, skills, rewrite):
    p = _role("Associate", [source], skills)
    assert guard.truth_problems(_with_bullet(p, rewrite), p) == []


def test_fresher_with_only_projects_is_accepted():
    p = {"name": "N", "skills": ["Java", "MySQL"], "projects": [{"name": "Library", "tech": "Java, MySQL", "bullets": ["Made a library app with login"]}],
         "education": [{"school": "U", "degree": "BCA", "year": "2026"}]}
    r = {**copy.deepcopy(p), "summary": "BCA graduate with hands-on Java and MySQL project work"}
    r["projects"][0]["bullets"] = ["Developed a library app with login in Java"]
    assert guard.truth_problems(r, p) == []


def test_two_roles_at_the_same_company_are_both_accepted():
    p = {"name": "N", "skills": ["SQL"], "experience": [
        {"company": "Acme", "title": "Analyst", "start": "2022", "end": "2024", "bullets": ["Built SQL reports"]},
        {"company": "Acme", "title": "Trainee", "start": "2021", "end": "2022", "bullets": ["Cleaned SQL data"]}]}
    assert guard.truth_problems(copy.deepcopy(p), p) == []
    r = copy.deepcopy(p)
    r["experience"][1]["title"] = "Senior Analyst"
    assert any("title" in x for x in guard.truth_problems(r, p))


def test_what_you_type_in_chat_counts_as_your_own_fact():
    r = _with_bullet(TECH, "Led the payment service in Python")
    assert guard.truth_problems(r, {**TECH, "user_note": "I led the payment service"}) == []
