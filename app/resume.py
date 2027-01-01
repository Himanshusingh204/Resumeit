"""Parse base resume -> profile JSON; tailor profile to a JD; render HTML / PDF / DOCX."""
import atexit, base64, copy, html, io, json, os, re, shutil, signal, subprocess, tempfile, threading, time
from pathlib import Path

from websockets.sync.client import connect

from . import ai, chromium

SCHEMA = """{"name":"","email":"","phone":"","location":"","links":["url"],"summary":"",
"skills":["..."],"skill_groups":[{"name":"","items":["..."]}],"experience":[{"company":"","title":"","start":"","end":"","bullets":["..."]}],
"projects":[{"name":"","tech":"","about":"one line description","bullets":["..."]}],"education":[{"school":"","degree":"","year":"","grade":""}],
"certifications":["..."],"languages":["..."],"achievements":["..."]}"""


def extract_text(name, data):
    if name.lower().endswith(".pdf"):
        from pypdf import PdfReader
        out = []
        for p in PdfReader(io.BytesIO(data)).pages:
            out.append(p.extract_text() or "")
            # "LinkedIn" in the text is often only a link: keep its address too
            for a in p.get("/Annots") or []:
                uri = str((a.get_object().get("/A") or {}).get("/URI") or "")
                if uri.startswith("http"):
                    out.append(uri)
        return "\n".join(out)
    if name.lower().endswith(".docx"):
        from docx import Document
        d = Document(io.BytesIO(data))
        # page headers (often name/contact) and tables (many resumes are laid out in them) are not in d.paragraphs
        parts = [p.text for sec in d.sections for p in sec.header.paragraphs] + [p.text for p in d.paragraphs]
        parts += [c.text for t in d.tables for row in t.rows for c in dict.fromkeys(row.cells)]
        return "\n".join(x for x in parts if x.strip())
    return data.decode("utf-8", "ignore")


# ---------------------------------------------------------------- keywords (field-agnostic, no AI)
# Each row is one concept: the first entry is the display name, all entries are accepted spellings of it.
TERMS = [t.split("|") for t in (
    # accounts / finance / tax
    "Excel|ms excel|microsoft excel|advanced excel|ms-excel", "MS Office|microsoft office|office 365|ms word|microsoft word|powerpoint|ms powerpoint",
    "Tally|tally erp|tally erp 9|tally prime|tallyprime", "GST|goods and services tax|gst returns|gstr", "TDS|tax deducted at source",
    "SAP|sap erp|sap fico|sap mm|sap sd|sap hana|sap s/4hana", "QuickBooks|quick books", "Zoho Books|zoho", "Busy Accounting|busy software",
    "Accounts Payable|account payable|a/p|creditors", "Accounts Receivable|account receivable|a/r|debtors", "Bank Reconciliation|bank reco|reconciliation",
    "Financial Reporting|mis reporting|mis reports|mis", "Balance Sheet|trial balance|profit and loss|p&l", "Journal Entries|general ledger|ledger",
    "Taxation|income tax|vat|tax filing", "Audit|auditing|internal audit|statutory audit", "Budgeting|budget|forecasting", "Payroll|salary processing",
    "Invoicing|invoice processing|billing|invoices", "Cash Flow|working capital", "Financial Analysis|financial modelling|financial modeling",
    "Costing|cost accounting|cost control", "Accounting|bookkeeping|book keeping", "VLOOKUP|hlookup|xlookup", "Pivot Table|pivot tables|pivot",
    "ERP|enterprise resource planning", "Chartered Accountant|ca inter|cma|icwa", "B.Com|bcom|bachelor of commerce", "MBA|master of business administration",
    # supply chain / logistics / operations
    "Supply Chain|supply chain management|scm", "Logistics", "Inventory Management|inventory control|stock management|inventory", "Warehouse Management|warehousing|warehouse|wms",
    "Import Export Documentation|import export|export import|exim|import/export", "Customs Clearance|customs|custom clearance", "Freight Forwarding|freight|shipping",
    "E-Way Bill|eway bill|e way bill", "Procurement|purchasing", "Vendor Management|vendor development|supplier management", "Purchase Order|purchase orders|po processing",
    "Dispatch|dispatching", "Transportation|transport management|fleet management", "3PL|third party logistics", "Demand Planning|production planning|ppc", "Quality Control|quality assurance|qa/qc",
    "Lean|six sigma|kaizen", "Letter of Credit|bill of lading|packing list|shipping bill",
    # sales / marketing / hr / support
    "Sales|business development|lead generation", "Customer Service|customer support|client servicing|customer relationship", "CRM|salesforce|hubspot",
    "Negotiation|negotiations", "Recruitment|talent acquisition|hiring", "Onboarding|employee engagement|hr operations", "Training|learning and development",
    "SEO|search engine optimization", "Social Media|social media marketing|smm", "Content Writing|copywriting|content creation", "Digital Marketing|performance marketing",
    "Project Management|project coordination|program management", "Stakeholder Management|stakeholder", "Data Entry", "Reporting|report preparation",
    "Compliance|regulatory compliance|statutory compliance", "Documentation|record keeping|record maintenance",
    # healthcare / education / design
    "Patient Care|nursing", "Teaching|lesson planning|classroom management", "AutoCAD|auto cad", "Communication|communication skills",
    # tech
    "Python", "Java", "JavaScript|js|ecmascript", "TypeScript", "C++", "C#", "C", "R", "Go|golang", "SQL|t-sql|pl/sql", "NoSQL",
    "React|react.js|reactjs", "Node.js|nodejs|node js", "Angular", "Vue|vue.js", "HTML", "CSS", "FastAPI", "Django", "Flask", "Spring Boot|springboot", "REST API|rest apis|restful",
    "AWS|amazon web services", "Azure", "GCP|google cloud", "Docker", "Kubernetes|k8s", "Git|github|gitlab", "Linux", "CI/CD|jenkins|github actions", "Terraform",
    "Machine Learning|ml", "Deep Learning", "Data Analysis|data analytics", "Power BI|powerbi", "Tableau", "Pandas", "NumPy", "TensorFlow", "PyTorch", "Android",
)]
_SEP = r"[\s\-./&]*"
_EDGE_L, _EDGE_R = r"(?<![A-Za-z0-9+#])", r"(?![A-Za-z0-9+#])"


def _tok(s):
    return re.findall(r"[a-z0-9+#]+", s.lower())


_GROUP = {}
for _i, _row in enumerate(TERMS):
    for _v in _row:
        _GROUP.setdefault(" ".join(_tok(_v)), _i)


def _word(w):
    if len(w) > 3 and w.endswith("y"):
        return re.escape(w[:-1]) + "(?:y|ies)"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return re.escape(w) + ("(?:s|es)?" if len(w) > 2 else "")


def _rx(variant):
    t = _tok(variant)
    if not t:
        return re.compile(r"(?!)")
    if len("".join(t)) <= 2:  # 'C', 'R', 'AP': exact case, and never inside words, C++ or R&D
        return re.compile(r"(?<![\w+#&])" + re.escape(re.sub(r"[^A-Za-z0-9+#]", "", variant)) + r"(?![\w+#&])")
    return re.compile(_EDGE_L + _SEP.join(map(_word, t)) + _EDGE_R, re.I)


def _concept(term):
    """(group key, [regexes]) for one keyword; a known concept accepts all its spellings."""
    key = " ".join(_tok(term))
    g = _GROUP.get(key)
    if g is None:  # 'Tally ERP 9 (2019)' -> drop version numbers; 'SAP FICO' -> brand head
        base = " ".join(w for w in key.split() if not re.fullmatch(r"v?\d[\d.]*", w))
        g = _GROUP.get(base)
        if g is None and base.split()[:1] in (["sap"], ["tally"]):
            g = _GROUP[base.split()[0]]
    if g is not None:
        return ("g", g), [_rx(v) for v in TERMS[g]]
    return ("t", key), [_rx(term)]


def _pieces(skill):
    """'MS Excel (VLOOKUP, Pivot)' -> 3 keywords; 'Python, SQL' -> 2; 'HTML/CSS' -> 2."""
    out = []
    for part in re.split(r"[;|,]", re.sub(r"[()\[\]]", ",", _s(skill))):
        part = part.strip(" -:.")
        subs = part.split("/")
        out += subs if len(subs) > 1 and all(" " not in x.strip() for x in subs) else [part]
    return [x.strip() for x in out if x.strip()]


def _text(v):
    if isinstance(v, dict):
        return " ".join(_text(x) for x in v.values())
    return " ".join(map(_text, v)) if isinstance(v, list) else ("" if v is None else str(v))


def profile_keywords(profile):
    """Every skill/tool/certification/title/domain keyword the resume itself contains (nothing invented):
    its explicit lists first, then known terms that appear anywhere in the resume text. -> [(display, regexes)]."""
    p = profile or {}
    raw = list(p.get("skills") or []) + list(p.get("certifications") or [])
    for x in p.get("projects") or []:
        raw += [x.get("tech")] if isinstance(x, dict) else []
    for x in p.get("experience") or []:  # multi-word titles only: 'Developer' alone would match every job
        t = _s(x.get("title")) if isinstance(x, dict) else ""
        if len(t.split()) > 1:
            raw.append(t)
    out, seen = [], set()

    def add(display, concept):
        if display and concept[0] not in seen:
            seen.add(concept[0])
            out.append((display, concept[1]))

    for r in raw:
        for piece in _pieces(r):
            add(piece, _concept(piece))
    blob = _text({k: v for k, v in p.items() if k not in ("email", "phone", "links")})
    for i, row in enumerate(TERMS):
        if ("g", i) not in seen and any(rx.search(blob) for rx in map(_rx, row)):
            add(row[0], _concept(row[0]))
    return out


def relevance(profile, job):
    """Profile keywords that appear in the job text. Empty = job has nothing to do with the resume."""
    text = f"{job.get('title') or ''} {job.get('description') or ''}"
    return [d for d, rxs in profile_keywords(profile) if any(rx.search(text) for rx in rxs)]


def enrich_skills(profile, text, cap=25):
    """Add known terms found in the resume TEXT but missing from the AI's skills list (the AI often lists only a few)."""
    have = {_concept(p)[0] for s in profile.get("skills") or [] for p in _pieces(s)}
    add = [row[0] for i, row in enumerate(TERMS) if ("g", i) not in have and any(rx.search(text) for rx in map(_rx, row))]
    if add:
        profile["skills"] = [*(profile.get("skills") or []), *add[:cap]]
    return profile


def _list(v):
    return [v] if isinstance(v, (str, dict)) else [x for x in v or [] if x]


def _groups(v):
    """[{name, items}]: headings for the skills list. Only a way of showing `skills`, never a second source of them."""
    out = []
    for g in v if isinstance(v, list) else []:
        if isinstance(g, dict) and _s(g.get("name")):
            items = g.get("items")
            out.append({"name": _s(g["name"]), "items": _strs(items if isinstance(items, list) else _s(items).split(","))})
    return out


def normalize(p, text):
    """The AI sometimes returns a string for a list, null for a section, or misses the contact line: make the
    profile the shape the rest of the app expects, and fill email/phone/links from the raw text."""
    for k in ("name", "email", "phone", "location", "summary"):
        p[k] = _s(p.get(k))
    p["skills"] = list(dict.fromkeys(x.strip() for s in _list(p.get("skills")) for x in re.split(r"[;,\n]", str(s)) if x.strip()))
    p["certifications"] = [str(x) for x in _list(p.get("certifications"))]
    for k in ("links", "languages", "achievements"):
        p[k] = [str(x) for x in _list(p.get(k))]
    for k in ("experience", "projects", "education"):
        p[k] = [x for x in _list(p.get(k)) if isinstance(x, dict)]
    for x in p["experience"] + p["projects"]:
        x["bullets"] = [str(b) for b in _list(x.get("bullets"))]
    p["skill_groups"] = _groups(p.get("skill_groups"))
    if not p["email"] and (m := re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)):
        p["email"] = m.group(0)
    if not p["phone"] and (m := re.search(r"(?<!\d)(?:\+?\d[\s-]?){9,13}\d(?!\d)", text)):
        p["phone"] = m.group(0).strip()
    for m in re.findall(r"(?:https?://)?(?:www\.)?(?:linkedin\.com|github\.com)/[\w./%-]+", text):
        if not any(m.rstrip("/") in l for l in p["links"]):
            p["links"].append(m)
    return p


def parse_profile(text):
    p = ai.complete_json(
        "You convert a resume into structured JSON. Copy facts exactly; never add anything that is not written in the resume. "
        "Be COMPLETE: in `skills` list EVERY skill, tool, software, system, technique, language and domain keyword the resume "
        "mentions anywhere (skills section, experience, projects, education), whatever the field - e.g. Tally, GST, SAP, MS Excel, "
        "supply chain, inventory management, accounts payable, import/export documentation, customer service, Python, SQL. "
        "Keep each as a short name (1-4 words), one per item, no duplicates, no sentences. Put licences and courses in `certifications`. "
        "Keep every job, project and degree. Use this shape (use empty values if absent): " + SCHEMA, text[:20000])
    return enrich_skills(normalize(p, text), text[:20000]) if isinstance(p, dict) else p


def extract_terms(profile, n=5):
    """Job-search queries from the resume: titles the candidate fits, most specific first."""
    kw = [d for d, _ in profile_keywords(profile)][:25]
    out = ai.complete_json(
        f"From this candidate profile, give up to {n} short job-board search queries (2-4 words each, e.g. "
        '"staff nurse icu", "accounts executive tally gst", "logistics coordinator") for roles they are qualified for, '
        "in THEIR field (any field, not only tech), based on their real titles, skills, tools, certifications and projects. "
        "Fresher: use their degree and skills. Most fitting first. Return {\"terms\": [\"...\"]}. "
        "Key skills found in the resume: " + ", ".join(kw), json.dumps(profile))
    terms = [t.strip() for t in (out.get("terms") or []) if isinstance(t, str) and t.strip()]
    if not terms:  # AI gave nothing: fall back to the candidate's own latest title
        terms = [_s(x.get("title")) for x in profile.get("experience") or [] if isinstance(x, dict) and _s(x.get("title"))]
    return list(dict.fromkeys(terms))[:n]  # dedupe, keep order


def profile_problem(p):
    """Why a parsed profile is unusable (None if fine). Guards against a blank parse being saved."""
    if not isinstance(p, dict) or not p.get("name"):
        return "no name found"
    if not (p.get("skills") or p.get("experience") or p.get("projects")):
        return "no skills or experience found"
    return None


def validate(r, profile):
    """Problem string if the tailored resume is unusable/incomplete, else None."""
    if not isinstance(r, dict) or not r.get("name"):
        return "resume has no name"
    if profile.get("experience") and not r.get("experience") and not r.get("projects"):
        return "tailored resume dropped all experience and projects"
    if not r.get("skills") and profile.get("skills"):
        return "tailored resume has no skills"
    return None


RULES = ("You tailor a candidate's resume to one job description. HARD RULES: use ONLY facts present in the "
         "candidate profile - never invent employers, titles, dates, degrees, metrics, tools or skills. "
         "You may reorder, select, and reword bullets to mirror the JD's language when the candidate truly did it. "
         "Write it like a strong recruiter-ready resume: a sharp 2 line summary aimed at THIS role (title + strongest "
         "matching strengths), bullets that start with a strong action verb and say what was done, how, and the result "
         "(only results already in the profile), mirror the JD's exact keywords where the candidate truly has them, "
         "no filler or buzzwords, consistent tense, one idea per bullet. "
         "Never make the candidate's part bigger than the profile says: 'assisted' or 'contributed' stays that way, and do not write "
         "led, managed or owned, or company-wide or global, unless the same role says so. "
         "Put the most relevant skills/experience/projects first (most relevant bullet first inside each role), "
         "drop irrelevant ones. Aim for ONE page: at most 3 bullets for older roles, at most 3 projects, at most 12 skills. "
         "If the candidate has substantial RELEVANT experience, up to TWO pages is fine: then up to 5 bullets for the "
         "two most recent roles. Never pad; never exceed two pages. Group skills with the JD-relevant ones first. "
         "Copy company, title, dates, degrees, certifications and skill names exactly as in the profile; "
         "do not write any number that is not in the profile. "
         'Return JSON: {"resume": <same shape as the profile>, "match": {"score": 0-100, '
         '"matched": [JD keywords the candidate genuinely has], "gaps": [JD requirements the profile lacks]}}. '
         "Profile shape: " + SCHEMA)


CHAT_RULES = ("You edit ONE tailored resume exactly as the candidate asks in their message (reorder, shorten, reword, "
              "drop or emphasise things, add a skill or number the candidate states in the message). HARD RULES: keep "
              "everything else unchanged; use ONLY facts from the candidate profile or stated in the message; never invent "
              "employers, titles, dates, degrees, projects or numbers; keep name, email and phone; keep it recruiter-ready "
              "and short enough for one page. If the request cannot be done without inventing something, change nothing "
              'and say why in the reply. Return JSON: {"resume": <the full resume, same shape as given>, '
              '"reply": "one short sentence saying what you changed"}. Resume shape: ' + SCHEMA)


def chat_edit(profile, current, message, job):
    """One chat turn: returns (new resume, reply). The caller must run guard on the result with allowed_for_chat()."""
    jd = f"{job['title']} at {job['company']}\n\n{job['description'] or ''}"[:6000]
    out = ai.complete_json(CHAT_RULES, f"CANDIDATE PROFILE:\n{json.dumps(profile)}\n\nJOB:\n{jd}\n\n"
                                       f"CURRENT RESUME:\n{json.dumps(current)}\n\nCANDIDATE MESSAGE:\n{message}")
    if not isinstance(out, dict) or not isinstance(out.get("resume"), dict):
        reply = out.get("reply") if isinstance(out, dict) else None
        raise ValueError(str(reply or "AI did not return an updated resume"))
    return out["resume"], str(out.get("reply") or "Done.")[:300]


BUILDER_RULES = ("You write or update a candidate's resume the way they ask in their message. SOURCE holds every fact about "
                 "them; CURRENT is the draft so far. The message may itself contain new facts (a new job, a degree, or their whole "
                 "old resume pasted in): add those. SOURCE may be empty: then write the resume from the message alone. HARD RULES: use ONLY facts from SOURCE or stated in the message; never "
                 "invent employers, titles, dates, degrees, projects, numbers, tools or skills; copy company, title, dates, "
                 "degrees, certifications, languages, achievements and skill names exactly as they are written (dates too: "
                 "fix capital letters, but never reformat or expand them); keep name, email, phone and links; keep every job, project "
                 "and degree unless the candidate asks to drop it. Write it recruiter-ready: a sharp 2 line summary, bullets "
                 "that start with a strong action verb, no filler. Never make their part bigger than SOURCE says. "
                 'Return JSON: {"resume": <same shape as SOURCE>, "reply": "one or two short sentences saying what you did, '
                 'or what you could not do without inventing it"}. Resume shape: ' + SCHEMA)


def build(source, current, message, feedback=None):
    """One builder turn: returns (resume, reply). The caller must run guard on the result."""
    fix = f"\n\nYOUR PREVIOUS ANSWER WAS REJECTED: {feedback}\nFix exactly that." if feedback else ""
    out = ai.complete_json(BUILDER_RULES, f"SOURCE:\n{json.dumps(source)}\n\nCURRENT:\n{json.dumps(current)}\n\n"
                                          f"CANDIDATE MESSAGE:\n{message or 'Make a clean, strong, recruiter-ready version.'}{fix}")
    if not isinstance(out, dict) or not isinstance(out.get("resume"), dict):
        raise ValueError(str((isinstance(out, dict) and out.get("reply")) or "AI did not return a resume"))
    return normalize(out["resume"], ""), str(out.get("reply") or "Done.")[:300]


def allowed_for_chat(profile, r, message):
    """The profile plus what the candidate typed themselves: a skill they name and numbers they write are their own facts.
    Companies, projects and degrees can not be added from chat (edit the profile for that)."""
    msg = message.lower()
    extra = [s for s in r.get("skills") or [] if isinstance(s, str) and s.strip() and s.strip().lower() in msg]
    return {**profile, "skills": [*(profile.get("skills") or []), *extra], "user_note": message}


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_NOW = {"present", "current", "currently", "now", "since", "today"}


def _typed(value, text):
    """Is this value something the candidate wrote? Every word of it must be in their text (Jan = January, B.Com = BCom)."""
    v, low = _s(value).lower(), text.lower()
    words = set(re.findall(r"[a-z0-9+#]+", low))

    def has(t):
        month = next((m for m in _MONTHS if t in (m, m[:3])), None)
        return t in words or bool(month and words & {month, month[:3]}) or (t in _NOW and bool(words & _NOW))

    squashed = re.sub(r"[^a-z0-9]", "", v)
    return all(map(has, re.findall(r"[a-z0-9+#]+", v))) or (len(squashed) >= 4 and squashed in re.sub(r"[^a-z0-9]", "", low))


def allowed_for_builder(source, r, typed):
    """SOURCE plus every fact in `r` that the candidate typed themselves (name, jobs, degrees...). Anything else stays
    rejected by the guard. -> (allowed profile, [(new job or project in it, the one in r)])."""
    allowed = allowed_for_chat(source, r, typed)
    for k in ("name", "email", "phone", "location"):
        if r.get(k) and _typed(r[k], typed):
            allowed[k] = r[k]
    for k in ("links", "certifications", "languages", "achievements"):
        allowed[k] = [*(source.get(k) or []), *(x for x in _list(r.get(k)) if _typed(x, typed))]
    added = []
    for key, who, fields in (("experience", "company", ("company", "title", "start", "end")), ("projects", "name", ("name", "tech")),
                             ("education", "school", ("school", "degree", "year", "grade"))):
        allowed[key] = list(source.get(key) or [])
        for x in _list(r.get(key)):
            if not isinstance(x, dict) or not (_s(x.get(who)) or _s(x.get(fields[1]))):
                continue
            old = [p for p in source.get(key) or [] if _s(p.get(who)).lower() == _s(x.get(who)).lower()]
            if any(all(_s(p.get(f)).lower() == _s(x.get(f)).lower() for f in fields) for p in old):
                continue
            if all(_typed(x.get(f), typed) or any(_s(p.get(f)).lower() == _s(x.get(f)).lower() for p in old) for f in fields):
                new = {f: _s(x.get(f)) for f in fields}
                if key != "education":
                    new["bullets"] = []  # their bullets are still checked against the words typed
                    added.append((new, x))
                allowed[key] = [new, *(p for p in allowed[key] if not (key == "projects" and p in old))]
    return allowed, added


def review(p, job=""):
    """Free resume check, no AI: what a recruiter or applicant tracking system looks for, and the job's keywords."""
    p = _norm(p)
    bullets = [b for k in ("experience", "projects") for x in p[k] for b in x["bullets"]]
    words = len(_text(p).split())
    checks = (  # (points, passed, what to do if not)
        (15, p["email"] and p["phone"], "Add both an email address and a phone number."),
        (10, len(p["summary"].split()) >= 12, "Add a 2 line summary saying the role you want and your strongest points."),
        (15, len(p["skills"]) >= 6, "List at least 6 skills or tools you really use."),
        (20, p["experience"] or p["projects"], "Add a job, internship or project."),
        (10, p["education"], "Add your education."),
        (10, len(bullets) >= 3, "Describe your work in at least 3 bullet points."),
        (10, any(numbers_in(b) for b in bullets), "Put a real number in a bullet (people served, files handled, time saved)."),
        (10, 120 <= words <= 900, "The resume is very short: add detail." if words < 120 else "The resume is long: cut what the job does not need."),
    )
    score = sum(n for n, ok, _ in checks if ok)
    wanted = profile_keywords({"summary": job}) if job.strip() else []
    own = _text(p)
    matched = [d for d, rxs in wanted if any(rx.search(own) for rx in rxs)]
    missing = [d for d, _ in wanted if d not in matched]
    if wanted:
        score = round(score * 0.6 + 40 * len(matched) / len(wanted))
    return {"score": score, "tips": [tip for _, ok, tip in checks if not ok], "matched": matched, "missing": missing}


def numbers_in(text):
    return re.search(r"\d", text)


def tailor(profile, job, feedback=None):
    jd = f"{job['title']} at {job['company']}\n\n{job['description']}"[:12000]
    fix = f"\n\nYOUR PREVIOUS ANSWER WAS REJECTED: {feedback}\nFix exactly that. Use only facts already in the profile." if feedback else ""
    out = ai.complete_json(RULES, f"CANDIDATE PROFILE:\n{json.dumps(profile)}\n\nJOB DESCRIPTION:\n{jd}{fix}")
    return out["resume"], out.get("match", {})


# ---------------------------------------------------------------- rendering
BASE = """*{box-sizing:border-box}@page{size:A4;margin:12mm}
body{margin:0 auto;max-width:790px;padding:26px 30px;color:#1a1a1a}
h1{margin:0}p{margin:0 0 6px}ul{margin:3px 0 0;padding-left:18px}li{margin:1px 0}
.row{display:flex;justify-content:space-between;gap:12px}.row .d{white-space:nowrap}.row>span:first-child{min-width:0}
.item{margin-top:9px;break-inside:avoid}h2+.item{margin-top:0}li{overflow-wrap:anywhere}body{overflow-wrap:anywhere}"""  # anywhere: a long URL or word wraps instead of leaving the page

TEMPLATES = {
    # serif, centred, plain rules: the safest layout for applicant tracking systems
    "classic": """body{font:10.5pt/1.4 Georgia,'Times New Roman',serif}
h1{font-size:23pt;text-align:center;letter-spacing:.02em}.c{text-align:center;color:#444;font-size:9.5pt;margin-top:3px}
h2{font-size:10.5pt;text-transform:uppercase;letter-spacing:.12em;border-bottom:1px solid #1a1a1a;margin:16px 0 6px;padding-bottom:2px}
.t{font-weight:700}.d{font-style:italic}.sub{font-style:italic;color:#444}""",
    # sans, left aligned, one navy accent, generous spacing
    "modern": """body{font:10pt/1.5 'Segoe UI',Helvetica,Arial,sans-serif;color:#222}
h1{font-size:27pt;font-weight:300;letter-spacing:-.01em;color:#1f3a5f}.c{color:#666;font-size:9pt;margin-top:4px}
header{border-bottom:3px solid #1f3a5f;padding-bottom:12px}
h2{font-size:9pt;text-transform:uppercase;letter-spacing:.18em;color:#1f3a5f;margin:18px 0 6px;font-weight:700}
.t{font-weight:600}.d{color:#777;font-size:9pt}.sub{color:#666}li::marker{color:#1f3a5f}""",
    # dense, small type, fits a lot on one page
    "compact": """body{font:9.5pt/1.3 Calibri,Arial,sans-serif;padding:18px 24px}
h1{font-size:18pt}header{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;border-bottom:1px solid #999;padding-bottom:5px}
.c{color:#444;font-size:9pt}h2{font-size:9.5pt;text-transform:uppercase;font-weight:700;background:#f0f0f0;padding:2px 6px;margin:10px 0 4px}
.t{font-weight:700}.d{color:#555;font-size:9pt}.sub{color:#555}ul{padding-left:15px}li{margin:0}p{margin-bottom:3px}.item{margin-top:4px}""",
    # no rules or colour, lots of air: reads clean in any viewer
    "minimal": """body{font:10pt/1.5 Helvetica,Arial,sans-serif;color:#222}
h1{font-size:22pt;font-weight:600;letter-spacing:-.01em}.c{color:#666;font-size:9pt;margin-top:3px}
h2{font-size:9pt;text-transform:uppercase;letter-spacing:.2em;color:#888;margin:18px 0 6px;font-weight:600}
.t{font-weight:600}.d{color:#888;font-size:9pt}.sub{color:#666}""",
    # solid dark name band, strong section bars
    "executive": """body{font:10pt/1.45 'Segoe UI',Arial,sans-serif;color:#1c1c1c;padding-top:0}
header{background:#1b2430;color:#fff;margin:0 -30px;padding:22px 30px}h1{font-size:24pt;font-weight:600;letter-spacing:.02em}
.c{color:#cfd6df;font-size:9pt;margin-top:4px}h2{font-size:10pt;text-transform:uppercase;letter-spacing:.1em;color:#1b2430;border-bottom:2px solid #1b2430;margin:16px 0 6px;padding-bottom:2px}
.t{font-weight:700}.d{color:#555;font-size:9pt}.sub{color:#555}""",
    # monospace accents for engineers, one green accent
    "tech": """body{font:9.5pt/1.45 'Segoe UI',Arial,sans-serif;color:#1a1a1a}
h1{font:700 20pt Consolas,'Courier New',monospace;color:#0b6b4d}.c{font:8.5pt Consolas,'Courier New',monospace;color:#555;margin-top:3px}
header{border-bottom:2px solid #0b6b4d;padding-bottom:8px}h2{font:700 9.5pt Consolas,'Courier New',monospace;color:#0b6b4d;margin:14px 0 5px}h2:before{content:"// "}
.t{font-weight:700}.d{font:8.5pt Consolas,'Courier New',monospace;color:#666}.sub{color:#555}li::marker{color:#0b6b4d}""",
    # refined serif, small caps headings, thin double rule
    "elegant": """body{font:10.5pt/1.45 'Palatino Linotype',Palatino,'Book Antiqua',Georgia,serif;color:#222}
header{text-align:center;border-bottom:3px double #444;padding-bottom:8px}h1{font-size:24pt;font-weight:400;letter-spacing:.08em;font-variant:small-caps}.c{color:#555;font-size:9.5pt;margin-top:4px}
h2{font-size:11pt;font-variant:small-caps;letter-spacing:.1em;font-weight:700;color:#333;margin:15px 0 5px;border-bottom:1px solid #bbb}
.t{font-weight:700}.d{font-style:italic;color:#555}.sub{font-style:italic;color:#555}""",
    # the next five are our own takes on layouts popular in LaTeX CV galleries
    # dark name band, grey left column for skills and education
    "sidebar": """body{font:9.5pt/1.45 'Segoe UI',Helvetica,Arial,sans-serif;color:#222}
header{background:#3d3d3d;color:#fff;margin:-26px -30px 0;padding:24px 30px;text-align:center}h1{font-size:25pt;font-weight:300}.c{color:#ddd;font-size:9pt;margin-top:4px}
.cols{display:grid;grid-template-columns:28% minmax(0,1fr);gap:18px}.main{grid-column:2;grid-row:1}.side{grid-column:1;grid-row:1;background:#ebebeb;margin-left:-30px;padding:2px 12px 14px 30px}
h2{font-size:10pt;font-variant:small-caps;letter-spacing:.06em;font-size:12pt;border-bottom:1px solid #555;margin:14px 0 6px}.side h2{color:#0b6f94;border-color:#0b6f94}
.side .row{display:block}.side .d{display:block}.t{font-weight:700}.d{color:#666;font-size:8.5pt}.sub{color:#555}""",
    # two columns, wine-red headings over a warm rule
    "duo": """body{font:9.5pt/1.45 Calibri,'Segoe UI',Arial,sans-serif;color:#333}
h1{font-size:24pt;text-transform:uppercase;color:#111}.c{color:#7a1f2b;font-size:9pt;margin-top:3px}
.cols{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(0,1fr);gap:22px}
h2{font:700 11.5pt Georgia,serif;text-transform:uppercase;color:#7a1f2b;border-bottom:3px solid #d8c38a;margin:15px 0 6px;padding-bottom:2px}
.side .row{display:block}.side .d{display:block}.t{font-weight:700}.sub{color:#7a1f2b;font-weight:600}.d{color:#666;font-size:8.5pt}""",
    # academic: dates in a left margin, red markers
    "scholar": """body{font:10.5pt/1.4 'Palatino Linotype',Palatino,Georgia,serif;color:#1c1c1c}
h1{font:700 20pt 'Segoe UI',Arial,sans-serif}.c{color:#444;font-size:9pt;margin-top:3px}
h2{font:700 11.5pt 'Segoe UI',Arial,sans-serif;border-bottom:2px solid #c9cf9a;margin:16px 0 7px;padding-bottom:2px}
.item{position:relative;padding-left:104px}.row{display:block}.row .d{position:absolute;left:0;top:0;width:92px;white-space:normal;font-size:9pt;color:#444}
.t{font-weight:700}.sub{color:#444}li::marker{color:#8c1334}""",
    # a line down the left ties the roles together
    "timeline": """body{font:10pt/1.45 'Segoe UI',Helvetica,Arial,sans-serif;color:#1f2430}
h1{font-size:24pt;font-weight:700;color:#14365c}.c{color:#5b6473;font-size:9pt;margin-top:3px}
h2{font-size:10.5pt;color:#14365c;margin:17px 0 7px;font-weight:700}
.item{border-left:2px solid #b9c7da;padding-left:14px;position:relative}.item:before{content:"";position:absolute;left:-5px;top:5px;width:8px;height:8px;border-radius:50%;background:#14365c}
.t{font-weight:700}.sub{color:#5b6473}.d{color:#14365c;font-size:9pt;font-weight:600}""",
    # teal bar beside each heading
    "slate": """body{font:10pt/1.45 Helvetica,Arial,sans-serif;color:#23272b}
header{border-left:8px solid #0f766e;padding-left:14px}h1{font-size:23pt;font-weight:700}.c{color:#555;font-size:9pt;margin-top:3px}
h2{font-size:10.5pt;border-left:4px solid #0f766e;padding-left:8px;margin:16px 0 6px;color:#0f766e}
.t{font-weight:700}.sub{color:#555}.d{color:#555;font-size:9pt}li::marker{color:#0f766e}""",
}
# the colour(s) each template is drawn in; templates not listed are black, so their headings take the accent
_HUES = {"modern": ("#1f3a5f",), "executive": ("#1b2430",), "tech": ("#0b6b4d",), "sidebar": ("#0b6f94",), "duo": ("#7a1f2b",),
         "scholar": ("#8c1334",), "timeline": ("#14365c",), "slate": ("#0f766e",)}


def _accented(name, accent):
    css = TEMPLATES.get(name, TEMPLATES["classic"])
    if not re.fullmatch(r"[0-9a-f]{6}", accent):
        return css
    if name not in _HUES:
        return css + f"h1,h2{{color:#{accent};border-color:#{accent}}}"
    for hue in _HUES[name]:
        css = css.replace(hue, "#" + accent)
    return css


COLUMNS = ("sidebar", "duo")  # these put skills, education and certificates in their own column

SAMPLE = {"name": "Asha Verma", "email": "asha@example.com", "phone": "+91 98765 43210", "location": "Pune", "links": [],
          "summary": "Accounts executive with three years in GST filing, reconciliation and monthly closing.",
          "skills": ["Tally Prime", "GST", "TDS", "Excel", "Bank Reconciliation", "SAP FICO"],
          "experience": [{"title": "Accounts Executive", "company": "Northwind Traders", "start": "2023", "end": "Present",
                          "bullets": ["Filed monthly GST returns for two entities", "Reconciled 40 vendor ledgers each month"]},
                         {"title": "Accounts Assistant", "company": "Lotus Foods", "start": "2021", "end": "2023",
                          "bullets": ["Prepared bank reconciliation statements", "Maintained purchase and sales registers"]}],
          "projects": [{"name": "Invoice tracker", "tech": "Excel", "bullets": ["Built a sheet that flags overdue invoices"]}],
          "education": [{"degree": "B.Com", "school": "Pune University", "year": "2021"}], "certifications": ["GST Practitioner course"], "languages": ["English", "Hindi", "Marathi"]}


_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|[%s-%s%s%s]" % tuple(map(chr, (0xD800, 0xDFFF, 0xFFFE, 0xFFFF))))  # PDFs leave these behind; they break DOCX/XML and UTF-8 files


def _s(v):
    """Any value -> clean text ('' for None). AI output does not always match the shape asked for, so lists/dicts are flattened."""
    if isinstance(v, dict):
        v = v.get("url") or v.get("name") or " ".join(map(str, v.values()))
    elif isinstance(v, (list, tuple)):
        v = ", ".join(map(_s, v))
    return _BAD.sub("", "" if v is None else str(v)).strip()


def _strs(v):
    return [t for t in map(_s, v if isinstance(v, list) else [v]) if t]


def _norm(r):
    """Same resume with every field the right type and free of characters that break rendering. Idempotent; the stored resume is never changed."""
    r = r if isinstance(r, dict) else {}
    o = {k: _s(r.get(k)) for k in ("name", "email", "phone", "location", "summary")}
    o.update(links=_strs(r.get("links")), skills=_strs(r.get("skills")), certifications=_strs(r.get("certifications")),
             languages=_strs(r.get("languages")), achievements=_strs(r.get("achievements")))
    for key, fields in (("experience", ("company", "title", "start", "end")), ("projects", ("name", "tech", "about")), ("education", ("school", "degree", "year", "grade"))):
        o[key] = [{**{f: _s(x.get(f)) for f in fields}, "bullets": _strs(x.get("bullets"))}
                  for x in (r.get(key) if isinstance(r.get(key), list) else []) if isinstance(x, dict)]
    o["skill_groups"] = _groups(r.get("skill_groups"))
    return o


def _skill_rows(r):
    """[(heading, skills)] in order; skills under no heading come last."""
    have, rows, used = {k.lower(): k for k in r["skills"]}, [], set()
    for g in r["skill_groups"]:
        items = [have[i.lower()] for i in g["items"] if i.lower() in have and i.lower() not in used]
        used |= {i.lower() for i in items}
        if items:
            rows.append((g["name"], items))
    rest = [k for k in r["skills"] if k.lower() not in used]
    return rows + ([("Other" if rows else "", rest)] if rest else [])


def _e(s):
    return html.escape(_s(s))


def _contact(r):
    return [x for x in [r.get("email"), r.get("phone"), r.get("location"), *(r.get("links") or [])] if x]


def _bul(x):
    return "<ul>" + "".join(f"<li>{_e(b)}</li>" for b in x.get("bullets") or []) + "</ul>"


def _item(left, sub, right, x=None):
    return (f"<div class=item><div class=row><span><span class=t>{_e(left)}</span>"
            f"{' <span class=sub>| ' + _e(sub) + '</span>' if sub else ''}</span><span class=d>{_e(right)}</span></div>"
            + (f"<p>{_e(x['about'])}</p>" if x and x.get("about") else "") + (_bul(x) if x else "") + "</div>")


def render_html(r, template="classic", scale=1.0):
    r = _norm(r)
    name, _, accent = template.partition("@")  # "modern@1f4e79": the accent travels with the template everywhere
    css = BASE + _accented(name, accent) + (f"html{{zoom:{scale:.3f}}}" if scale != 1.0 else "")
    o = [f"<header><h1>{_e(r.get('name'))}</h1><div class=c>{' &nbsp;|&nbsp; '.join(map(_e, _contact(r)))}</div></header>"]
    if r.get("summary"):
        o.append(f"<h2>Summary</h2><p>{_e(r['summary'])}</p>")
    if r.get("skills"):  # short skills never break mid-name ("MS / Excel"); a very long one may still wrap
        o.append("<h2>Skills</h2>" + "".join(
            "<p>" + (f"<b>{_e(head)}:</b> " if head else "")
            + " &middot; ".join(f"<span style='white-space:nowrap'>{_e(k)}</span>" if len(k) <= 30 else _e(k) for k in items) + "</p>"
            for head, items in _skill_rows(r)))
    exp = ("<h2>Experience</h2>" + "".join(_item(x.get("title"), x.get("company"), " - ".join(filter(None, (x["start"], x["end"]))), x)
                                            for x in r["experience"])) if r.get("experience") else ""
    proj = ("<h2>Projects</h2>" + "".join(_item(x.get("name"), x.get("tech"), "", x) for x in r["projects"])) if r.get("projects") else ""
    edu = ("<h2>Education</h2>" + "".join(_item(x.get("degree"), ", ".join(filter(None, (x.get("school"), x.get("grade")))), x.get("year")) for x in r["education"])) if r.get("education") else ""
    # a fresher with no experience leads with education, the way recruiters expect
    certs = f"<h2>Certifications</h2><p>{_e('; '.join(r['certifications']))}</p>" if r.get("certifications") else ""
    if r.get("achievements"):
        certs += "<h2>Achievements</h2><ul>" + "".join(f"<li>{_e(a)}</li>" for a in r["achievements"]) + "</ul>"
    if r.get("languages"):
        certs += f"<h2>Languages</h2><p>{_e(', '.join(r['languages']))}</p>"
    if name in COLUMNS:  # main column first in the file, so text extraction reads summary and work before the side list
        skills = o.pop() if r.get("skills") else ""
        o = [o[0], "<div class=cols><div class=main>", *o[1:], exp, proj, "</div><div class=side>", skills, edu, certs, "</div></div>"]
    else:
        o += ([exp, proj, edu] if r.get("experience") else [edu, proj]) + [certs]
    return (f"<!doctype html><meta charset=utf-8><title>{_e(r.get('name'))} - Resume</title>"
            f"<style>{css}</style>" + "".join(o))


def _browser():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if Path(p).exists():
            return p
    for n in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(n):
            return shutil.which(n)
    return chromium.path()


def _kill_tree(p):
    """Stop the browser and its children. Killing only the parent lets a dozen renderers linger and slow the PC."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:  # already gone
            pass
    if p.poll() is None:
        p.kill()


class _Printer:
    """One headless Edge/Chrome that prints any number of pages, driven over its DevTools socket.
    Starting a browser costs far more than printing, and fitting a long resume to one page can take a dozen prints."""

    def __init__(self):
        browser = _browser() or chromium.install()
        if not browser:
            raise RuntimeError("Edge/Chrome not found for PDF export; use the HTML or DOCX download")
        self.dir, self.ws, self.n = tempfile.TemporaryDirectory(ignore_cleanup_errors=True), None, 0
        self.proc = subprocess.Popen(
            [browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage", "--no-first-run", "--disable-extensions",
             "--disable-background-networking", "--remote-debugging-port=0", f"--user-data-dir={self.dir.name}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            self.ws = connect(self._address(), max_size=None).__enter__()
            target = self._call("Target.createTarget", url="about:blank")["targetId"]
            self.page = self._call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
            self.frame = self._call("Page.getFrameTree")["frameTree"]["frame"]["id"]
        except Exception as e:
            self.close()
            raise RuntimeError(f"The browser did not start for PDF export ({type(e).__name__}); use the HTML or DOCX download") from e

    def _address(self):
        """The browser picks a free port and writes it, then the socket path, to this file."""
        f, end = Path(self.dir.name) / "DevToolsActivePort", time.time() + 30
        while time.time() < end and self.proc.poll() is None:
            try:
                lines = f.read_text().split()
            except OSError:  # not there yet, or being written right now
                lines = []
            if len(lines) == 2:
                return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
            time.sleep(0.05)
        raise TimeoutError("no DevTools port")

    def _call(self, method, **params):
        self.n += 1
        page = getattr(self, "page", None)
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params, **({"sessionId": page} if page else {})}))
        while True:  # events arrive on the same socket: skip them until our answer comes
            reply = json.loads(self.ws.recv(timeout=15))
            if reply.get("id") == self.n:
                if "error" in reply:
                    raise RuntimeError("PDF export failed: " + str(reply["error"].get("message")))
                return reply["result"]

    def pdf(self, markup):
        self._call("Page.setDocumentContent", frameId=self.frame, html=markup)
        return base64.b64decode(self._call("Page.printToPDF", preferCSSPageSize=True, printBackground=True)["data"])

    def close(self):
        """In the background: Windows can take most of a minute to end a browser, and nobody needs to wait for that."""
        threading.Thread(target=self._shut_down, daemon=True).start()

    def _shut_down(self):
        try:
            self.page = None
            self._call("Browser.close")
            self.proc.wait(20)
        except Exception:  # it hangs, or never started properly
            _kill_tree(self.proc)
        self.dir.cleanup()


IDLE_SECONDS = 20  # keep the browser this long after the last PDF: builds usually come several at a time
_print_lock = threading.Lock()
_printer = _idle = None


def _drop_printer():
    global _printer
    with _print_lock:
        if _printer:
            _printer.close()
        _printer = None


@atexit.register
def _stop_browser():
    if _printer:
        _kill_tree(_printer.proc)


def render_pdf(r, template="classic", scale=1.0):
    global _printer, _idle
    markup = render_html(r, template, scale)
    with _print_lock:
        if _idle:
            _idle.cancel()
        for last_try in (False, True):  # a browser that hangs or crashed is replaced once
            try:
                _printer = _printer or _Printer()
                pdf = _printer.pdf(markup)
                break
            except Exception as e:
                if _printer:
                    _printer.close()
                    _printer = None
                if last_try:
                    raise e if isinstance(e, RuntimeError) else RuntimeError(f"PDF export failed ({type(e).__name__}); use the HTML or DOCX download") from e
        _idle = threading.Timer(IDLE_SECONDS, _drop_printer)
        _idle.daemon = True
        _idle.start()
    return pdf


# ---------------------------------------------------------------- one page (rule 1.3)
BASE_PT = {"classic": 10.5, "modern": 10.0, "compact": 9.5, "minimal": 10.0, "executive": 10.0, "tech": 9.5, "elegant": 10.5,
           "sidebar": 9.5, "duo": 9.5, "scholar": 10.5, "timeline": 10.0, "slate": 10.0}
MIN_PT = 9.0  # never shrink body text below this


def pdf_pages(pdf):
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(pdf)).pages)


def _trim_one(r):
    """Remove the least relevant item (the AI orders most relevant first, so the last one). Never adds anything."""
    def pop(lst):
        lst.pop()
        return True

    def bullets(keep):
        c = [x for x in r.get("experience") or [] if isinstance(x, dict) and len(x.get("bullets") or []) > keep]
        return pop(max(c, key=lambda x: len(x["bullets"]))["bullets"]) if c else False

    skills, projects = r.get("skills") or [], r.get("projects") or []
    steps = (lambda: len(projects) > 2 and pop(projects), lambda: bullets(2), lambda: len(skills) > 10 and pop(skills),
             lambda: bool(projects) and pop(projects), lambda: bullets(1), lambda: len(skills) > 6 and pop(skills))
    return any(s() for s in steps)


def page_fill(pdf):
    """How full the last page is compared with the first (0..1), by text length."""
    from pypdf import PdfReader
    p = PdfReader(io.BytesIO(pdf)).pages
    first = len(p[0].extract_text() or "") or 1
    return min(1.0, len(p[-1].extract_text() or "") / first)


MIN_SECOND_PAGE = 0.30  # a second page must be at least this full, or the resume is trimmed back to one page


def _least_trim(r, fits):
    """Remove as few items as possible until fits(resume). Binary search: every check prints a PDF, and a long
    resume can need dozens of cuts. Returns the fully trimmed resume when nothing fits."""
    cuts = [r]
    while _trim_one(nxt := copy.deepcopy(cuts[-1])):
        cuts.append(nxt)
    lo, hi = 0, len(cuts) - 1  # cuts[0] is known not to fit
    while lo < hi:
        mid = (lo + hi) // 2
        if mid and fits(cuts[mid]):
            hi = mid
        else:
            lo = mid + 1
    return cuts[hi]


def fit_one_page(r, template="classic", pages="one"):
    """-> (resume, pdf bytes, pages, flag).
    pages='one': always one page (shrinks type to 9pt, then drops the least relevant content).
    pages='auto': one page when it fits at a comfortable size; otherwise TWO pages if the second page is
    substantial (>=30% full), so relevant content is kept at normal size instead of being cut. Never more than two.
    flag is None when the result is fine, else a 'manual trim needed' message."""
    return (pages == "auto" and _fit_auto(r, template)) or _fit_strict(r, template)


def _fit_strict(r, template):
    """Always one page."""
    r = copy.deepcopy(r)
    floor = max(MIN_PT / BASE_PT.get(template.partition("@")[0], 10.5), 0.8)
    scales = [1.0] + [round(1.0 - (1.0 - floor) * i / 3, 3) for i in (1, 2, 3)]

    def attempt(res, steps):
        pdf = pages = None
        for sc in steps:
            pdf = render_pdf(res, template, sc)
            pages = pdf_pages(pdf)
            if pages == 1:
                break
        return pdf, pages

    pdf, pages = attempt(r, scales)
    if pages > 1:
        r = _least_trim(r, lambda x: attempt(x, [floor])[1] == 1)
        pdf, pages = attempt(r, scales)  # fits at the smallest type: see if a bigger one also fits
    flag = None if pages == 1 else f"Manual trim needed: still {pages} pages at {MIN_PT:g}pt"
    return r, pdf, pages, flag


def _fit_auto(r, template):
    """Comfortable 1 page, or a well-filled 2 pages at normal size. None = use the strict one-page fit."""
    r = copy.deepcopy(r)
    floor = max(MIN_PT / BASE_PT.get(template.partition("@")[0], 10.5), 0.8)
    for sc in (1.0, max(0.96, floor), max(0.92, floor)):  # at most ~8% smaller: still easy to read
        pdf = render_pdf(r, template, sc)
        if pdf_pages(pdf) == 1:
            return r, pdf, 1, None
    pdf = render_pdf(r, template, 1.0)
    n = pdf_pages(pdf)
    if n > 2:  # never more than two pages
        r = _least_trim(r, lambda x: pdf_pages(render_pdf(x, template, 1.0)) <= 2)
        pdf = render_pdf(r, template, 1.0)
        n = pdf_pages(pdf)
    if n == 2 and page_fill(pdf) >= MIN_SECOND_PAGE:
        return r, pdf, 2, None
    return None


def render_docx(r):
    from docx import Document
    r = _norm(r)
    d = Document()
    d.add_heading(r.get("name") or "", 0)
    d.add_paragraph(" | ".join(_contact(r)))
    if r.get("summary"):
        d.add_heading("Summary", 2); d.add_paragraph(r["summary"])
    if r.get("skills"):
        d.add_heading("Skills", 2)
        for head, items in _skill_rows(r):
            d.add_paragraph((f"{head}: " if head else "") + ", ".join(items))
    for key, title, head in (
            ("experience", "Experience", lambda x: ", ".join(filter(None, (x["title"], x["company"]))) + (f" ({' - '.join(filter(None, (x['start'], x['end'])))})" if x["start"] or x["end"] else "")),
            ("projects", "Projects", lambda x: " - ".join(filter(None, (x["name"], x["tech"]))))):
        if r.get(key):
            d.add_heading(title, 2)
            for x in r[key]:
                d.add_paragraph().add_run(head(x)).bold = True
                if x.get("about"):
                    d.add_paragraph(x["about"])
                for b in x.get("bullets") or []:
                    d.add_paragraph(b, style="List Bullet")
    if r.get("education"):
        d.add_heading("Education", 2)
        for x in r["education"]:
            d.add_paragraph(f"{', '.join(filter(None, (x['degree'], x['school'], x['grade'])))} {x['year']}".strip())
    if r.get("certifications"):
        d.add_heading("Certifications", 2); d.add_paragraph("; ".join(r["certifications"]))
    if r.get("achievements"):
        d.add_heading("Achievements", 2)
        for a in r["achievements"]:
            d.add_paragraph(a, style="List Bullet")
    if r.get("languages"):
        d.add_heading("Languages", 2); d.add_paragraph(", ".join(r["languages"]))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
