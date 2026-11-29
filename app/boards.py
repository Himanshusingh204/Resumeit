"""Free, key-less job-board APIs (official public feeds, no scraping). Rows use JobSpy's column names so scrape.py stores both alike.
Mostly remote jobs; every row links back to the source site, which is where you apply."""
import re
from datetime import datetime, timezone

import httpx

from .fetch import UA, to_text

APIS = ("remotive", "arbeitnow", "remoteok", "jobicy")


def _get(url, **params):
    r = httpx.get(url, params=params, headers=UA, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r.json()


def _row(site, url, title, company, location, posted, html, **extra):
    return {"site": site, "job_url": url, "title": title, "company": company, "location": location,
            "date_posted": posted, "description": to_text(html or ""), "is_remote": site != "arbeitnow", **extra}


def _fetch(site, term):
    if site == "remotive":
        return [_row(site, j["url"], j["title"], j["company_name"], j.get("candidate_required_location"),
                     (j.get("publication_date") or "")[:10], j.get("description"), job_type=j.get("job_type"))
                for j in _get("https://remotive.com/api/remote-jobs", search=term, limit=50).get("jobs", [])]
    if site == "arbeitnow":  # Europe, often with visa/relocation; no server-side search
        return [_row(site, j["url"], j["title"], j["company_name"], j.get("location"),
                     datetime.fromtimestamp(j["created_at"], timezone.utc).date().isoformat() if j.get("created_at") else None,
                     j.get("description"), is_remote=bool(j.get("remote"))) for j in _get("https://www.arbeitnow.com/api/job-board-api").get("data", [])]
    if site == "remoteok":  # element 0 is the legal notice
        return [_row(site, j["url"], j.get("position"), j.get("company"), j.get("location"), (j.get("date") or "")[:10],
                     j.get("description"), min_amount=j.get("salary_min") or None, max_amount=j.get("salary_max") or None,
                     currency="USD", interval="yearly") for j in _get("https://remoteok.com/api")[1:] if j.get("url")]
    if site == "jobicy":
        return [_row(site, j["url"], j["jobTitle"], j["companyName"], j.get("jobGeo"), (j.get("pubDate") or "")[:10],
                     j.get("jobDescription")) for j in _get("https://jobicy.com/api/v2/remote-jobs", count=50, tag=term).get("jobs", [])]
    raise ValueError(site)


def search(site, term, results=20):
    """Jobs whose title shares a word with the search term (the feeds are small, so we filter here)."""
    tokens = re.findall(r"\w+", term.lower())
    words = {w for w in tokens if len(w) > 2} or {w for w in tokens if len(w) >= 2} or set(tokens)
    rows = [r for r in _fetch(site, term) if r["title"] and words & set(re.findall(r"\w+", r["title"].lower()))]
    return rows[:results]
