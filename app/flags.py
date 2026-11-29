"""Free (no AI) reading of a job text: years required, US-only, clearance, no sponsorship."""
import json, re
from datetime import date

_YRS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b", re.I)
_EXP = re.compile(r"exp", re.I)
_COMPANY = re.compile(r"\b(?:we|we have|our|company|firm|founded)\b[^.\n]{0,25}$", re.I)  # "we have 15 years of experience" is the company, not the job
SENIOR_TITLE = re.compile(r"\b(?:senior|sr\.?|lead|principal|staff|head|director|manager|architect|vp|chief)\b", re.I)
DEFAULT_YEARS = 1  # used when the resume has no dates and you have not set your experience
US = re.compile(r"\bu\.?s\.?\s*(?:citizen|citizenship|person)|united states citizen|citizen(?:ship)? of the (?:u\.?s|united states)", re.I)
CLEAR = re.compile(r"security clearance|\bts/sci\b|secret clearance|clearance required", re.I)
NOSPON = re.compile(r"(?:no|not|cannot|unable to|without)\s+(?:\w+\s+){0,3}sponsorship|sponsorship\s+(?:is\s+)?not\s+(?:available|offered|provided)|will not sponsor", re.I)


def requirements(text):
    text = text or ""
    yrs = []
    for m in _YRS.finditer(text):
        before = text[max(0, m.start() - 40): m.start()]
        if _EXP.search(text[max(0, m.start() - 40): m.end() + 45]) and not _COMPANY.search(before):
            yrs.append(int(m.group(1)))  # for "8-10 years" the lower number is the requirement
    return {"min_years": max(yrs) if yrs else None, "us_only": bool(US.search(text)),
            "clearance": bool(CLEAR.search(text)), "no_sponsorship": bool(NOSPON.search(text))}


def profile_years(profile):
    """Years of experience from the first start year to the last end year; None if no dates."""
    ys = []
    for e in (profile or {}).get("experience") or []:
        s = re.findall(r"(?:19|20)\d\d", str(e.get("start") or ""))
        en = re.findall(r"(?:19|20)\d\d", str(e.get("end") or ""))
        if s:
            ys += [int(s[0]), int(en[-1]) if en else date.today().year]
    if ys:
        return max(ys) - min(ys)
    m = re.search(r"(\d{1,2})\+?\s*(?:years?|yrs?)", str((profile or {}).get("summary") or ""), re.I)
    return int(m.group(1)) if m else None


def my_years(profile, override=None):
    """Your experience in years: what you set > read from the resume > a fresher-level default (never 'unknown')."""
    if override is not None:
        return int(override)
    y = profile_years(profile)
    return DEFAULT_YEARS if y is None else y


def labels(req):
    """Short badges for the job card."""
    out = []
    if req.get("min_years"):
        out.append(f"{req['min_years']}+ yrs")
    if req.get("clearance"):
        out.append("clearance")
    if req.get("no_sponsorship"):
        out.append("no sponsorship")
    return out


SLACK = 1  # a job asking 1 year more than you have is still shown


def is_senior(req, have_years, title=""):
    """Needs clearly more years than you have, or has a senior title (Lead/Manager/Head...) while you have under 4 years."""
    n = req.get("min_years")
    if have_years is None:
        return False
    if n and n > have_years + SLACK:
        return True
    return have_years < 4 and not n and bool(SENIOR_TITLE.search(title or ""))


def parse(raw):
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}
