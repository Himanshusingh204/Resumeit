"""Truth guard: a tailored resume may only contain facts that are already in the profile (rule 1.2)."""
import json, re

from . import flags, resume

_NUM = re.compile(r"\d[\d,.]*\d%?|\d%?")
# Leading something, said as the main verb: "Led ...", "built and managed ..."
_LEADS = re.compile(r"(?:^|\band\s+|,\s*)(led|managed|headed|directed|oversaw|supervised|spearheaded|owned|architected|mentored)\b", re.I)
_LEAD_ANY = re.compile(r"\b(?:lead|leads|leading|led|leader|leadership|manag\w+|head|headed|heading|direct(?:ed|or|ing)|overs[ae]\w+|supervis\w+|"
                       r"spearhead\w*|own(?:ed|er|ership|ing)|architect\w*|mentor\w*|founder|founded|captain|in[- ]charge)\b", re.I)
_ASSISTED = re.compile(r"\b(?:assist\w*|help(?:ed|ing|s)?|contribut\w+|participat\w+)\b", re.I)
_SCOPE = re.compile(r"\b(?:company|organi[sz]ation|enterprise|nation|world)[- ]?wide\b|\bmillions?\b|\bglobal(?:ly)?\b", re.I)
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.I)
_STOP = set("a an and the of to for in on with by from at as is was were that this it its into using used use via per across through".split())
# Named tools are plain to spot in a sentence. Broad terms ("reporting", "sales") are left out: rewording may use them honestly.
_TOOLS = {"SAP", "QuickBooks", "Zoho Books", "Tally", "AutoCAD", "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "NoSQL", "SQL", "React",
          "Node.js", "Angular", "Vue", "FastAPI", "Django", "Flask", "Spring Boot", "AWS", "Azure", "GCP", "Docker", "Kubernetes", "Terraform",
          "Power BI", "Tableau", "Pandas", "NumPy", "TensorFlow", "PyTorch"}
_TOOL_RX = [(row[0], row, [resume._rx(v) for v in row]) for row in resume.TERMS if row[0] in _TOOLS]
MIN_SHARED = 0.15  # share of a bullet's words that must come from the same role (or your skills)


def _n(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def numbers(text):
    return {m.group(0).rstrip(".,") for m in _NUM.finditer(str(text or ""))}


def _profile_numbers(profile):
    return numbers(json.dumps(profile, ensure_ascii=False))


def _bullets(x):
    return [str(b) for b in x["bullets"]] if isinstance(x.get("bullets"), list) else []


def _stems(text):
    return {w[:6] for w in re.findall(r"[a-z0-9+#]{2,}", str(text).lower()) if w not in _STOP}


def _bullet_problems(item, source, profile):
    """Rewording is fine. Claiming a bigger part than the source role does is not."""
    note = str(profile.get("user_note") or "")  # what the user typed in the chat is their own fact
    role = f"{resume._text(source)} {note}"
    known = _stems(role) | _stems(resume._text(profile.get("skills")))
    out = []
    for b in _bullets(item):
        short = b if len(b) <= 70 else b[:67] + "..."
        words = _stems(b)
        if words and len(words & known) / len(words) < MIN_SHARED:
            out.append(f"bullet has no source in that role: {short}")
            continue
        if (m := _LEADS.search(b)) and not _LEAD_ANY.search(role):
            out.append(f"'{m.group(1)}' claims leadership the profile does not mention: {short}")
        if (m := _SCOPE.search(b)) and m.group(0).lower() not in role.lower():
            out.append(f"'{m.group(0)}' is a bigger scope than the profile says: {short}")
        origin = max(_bullets(source), key=lambda s: len(_stems(s) & words), default="")
        own_words = _LEADS.search(b) and _LEAD_ANY.search(note)  # the user said in the chat that they led it
        if not own_words and _ASSISTED.match(origin) and _stems(origin) & words and not _ASSISTED.search(f"{b} {note}"):
            out.append(f"profile says '{origin.split()[0].lower()}', the resume drops that: {short}")
    return out


def _claim_problems(text, profile):
    """Years of experience and named tools mentioned in the summary, bullets or a cover letter."""
    own = resume._text(profile)
    low, out = own.lower(), []
    years, stated = flags.profile_years(profile), {m.group(1) for m in _YEARS.finditer(own)}
    for m in _YEARS.finditer(text):
        if years is not None and int(m.group(1)) > years + 1 and m.group(1) not in stated:
            out.append(f"claims {m.group(0)}, the profile shows about {years}")
    for name, spellings, rxs in _TOOL_RX:
        if any(rx.search(text) for rx in rxs) and not any(v.lower() in low for v in spellings) and not any(rx.search(own) for rx in rxs):
            out.append(f"tool not in profile: {name}")
    return out


def truth_problems(r, profile):
    """List of facts in `r` that are not in `profile` (empty list = clean)."""
    out = []
    skills = {_n(s) for s in profile.get("skills") or []}
    for s in r.get("skills") or []:
        if _n(s) not in skills:
            out.append(f"skill not in profile: {s}")
    for f in ("name", "email", "phone"):
        if r.get(f) and _n(r[f]) != _n(profile.get(f)):
            out.append(f"{f} changed: {r[f]}")
    links = {_n(x) for x in profile.get("links") or []}
    out += [f"link not in profile: {x}" for x in r.get("links") or [] if _n(x) not in links]
    for e in r.get("experience") or []:
        # the same company can appear twice (a promotion): compare with the role that fits best
        same = [p for p in profile.get("experience") or [] if _n(p.get("company")) == _n(e.get("company"))]
        if not same:
            out.append(f"company not in profile: {e.get('company')}")
            continue
        wrong, p = min((([f for f in ("title", "start", "end") if _n(e.get(f)) != _n(p.get(f))], p) for p in same), key=lambda x: len(x[0]))
        out += [f"{f} differs at {e.get('company')}: {e.get(f)!r} vs {p.get(f)!r}" for f in wrong]
        out += _bullet_problems(e, p, profile)
    proj = {_n(x.get("name")): x for x in profile.get("projects") or []}
    for x in r.get("projects") or []:
        p = proj.get(_n(x.get("name")))
        if not p:
            out.append(f"project not in profile: {x.get('name')}")
            continue
        if x.get("tech") and not _toks(x["tech"]) <= _toks(p.get("tech")):
            out.append(f"project tech changed: {x.get('name')}")
        about = [x["about"]] if x.get("about") and _n(x["about"]) != _n(p.get("about")) else []
        out += _bullet_problems({"bullets": _bullets(x) + about}, p, profile)
    edu = {(_n(x.get("school")), _n(x.get("degree")), _n(x.get("year"))) for x in profile.get("education") or []}
    for x in r.get("education") or []:
        if (_n(x.get("school")), _n(x.get("degree")), _n(x.get("year"))) not in edu:
            out.append(f"education not in profile: {x.get('degree')} {x.get('school')}")
    grades = {_n(x.get("grade")) for x in profile.get("education") or []}
    out += [f"grade not in profile: {x['grade']}" for x in r.get("education") or [] if x.get("grade") and _n(x["grade"]) not in grades]
    certs = {_n(c) for c in profile.get("certifications") or []}
    out += [f"certification not in profile: {c}" for c in r.get("certifications") or [] if _n(c) not in certs]
    for k, one in (("languages", "language"), ("achievements", "achievement")):
        have = {_n(x) for x in profile.get(k) or []}
        out += [f"{one} not in profile: {x}" for x in r.get(k) or [] if _n(x) not in have]
    text = " ".join([str(r.get("summary") or "")] + [b for k in ("experience", "projects") for x in r.get(k) or [] for b in [*_bullets(x), str(x.get("about") or "")]])
    new = numbers(text) - _profile_numbers(profile)
    if new:
        out.append("numbers not in profile: " + ", ".join(sorted(new)))
    return out + _claim_problems(text, profile)


def _toks(s):
    return {_n(t) for t in re.split(r"[,/|;]", s or "") if t.strip()}


def check(r, profile):
    """Raise ValueError (shown on the job and in Issues) if the resume invents anything."""
    bad = truth_problems(r, profile)
    if bad:
        raise ValueError("truth guard rejected resume: " + "; ".join(bad[:5]) + (f" (+{len(bad) - 5} more)" if len(bad) > 5 else ""))
