"""How well the free text reading does on job texts written the way real postings are."""
from app import flags

# text, years asked, US citizens only, clearance, no sponsorship
SAMPLES = [
    ("5+ years of experience with Java", 5, 0, 0, 0),
    ("Experience: 3-5 years", 3, 0, 0, 0),
    ("5 to 7 years of relevant experience required", 5, 0, 0, 0),
    ("0-2 years of experience", 0, 0, 0, 0),
    ("Minimum of five (5) years of experience", 5, 0, 0, 0),
    ("8+ yrs exp in SAP FICO", 8, 0, 0, 0),
    ("At least 2 years' experience in accounts", 2, 0, 0, 0),
    ("We have 15 years of experience in logistics", None, 0, 0, 0),
    ("Our company has over 20 years of experience. Freshers welcome.", None, 0, 0, 0),
    ("Founded 12 years ago, we build trucks", None, 0, 0, 0),
    ("Staff nurse, 1 year experience in ICU", 1, 0, 0, 0),
    ("Freshers can apply. Training provided.", None, 0, 0, 0),
    ("10+ years of progressive experience in finance", 10, 0, 0, 0),
    ("Looking for someone with 4 years experience in Tally and GST", 4, 0, 0, 0),
    ("Required experience - 6 yrs", 6, 0, 0, 0),
    ("Must be 18 years or older", None, 0, 0, 0),
    ("Contract for 2 years, extendable", None, 0, 0, 0),
    ("3 years of experience in React and 5 years of experience in Node", 5, 0, 0, 0),
    ("Must be a US citizen", None, 1, 0, 0),
    ("U.S. citizenship is required for this role", None, 1, 0, 0),
    ("Applicants must be United States citizens", None, 1, 0, 0),
    ("Work with our US clients from Pune", None, 0, 0, 0),
    ("Active secret clearance needed, 7+ years experience", 7, 0, 1, 0),
    ("Security clearance required", None, 0, 1, 0),
    ("TS/SCI with polygraph", None, 0, 1, 0),
    ("Handle customs clearance for imports", None, 0, 0, 0),
    ("We are unable to provide visa sponsorship", None, 0, 0, 1),
    ("Visa sponsorship is not available", None, 0, 0, 1),
    ("This employer will not sponsor work visas", None, 0, 0, 1),
    ("Visa sponsorship available for the right candidate", None, 0, 0, 0),
    ("Remote, India. 2+ years of experience with Python.", 2, 0, 0, 0),
]


def test_precision_and_recall_are_at_least_90_percent():
    hit, wrong, missed = 0, [], []
    for text, *want in SAMPLES:
        r = flags.requirements(text)
        for name, expected in zip(("min_years", "us_only", "clearance", "no_sponsorship"), want):
            got = r[name]
            said, should = (got is not None, expected is not None) if name == "min_years" else (got, bool(expected))
            if said and should and (name != "min_years" or got == expected):
                hit += 1
                continue
            if said:
                wrong.append((text, name, got))
            if should:
                missed.append((text, name, expected))
    assert hit / (hit + len(wrong)) >= 0.9, wrong
    assert hit / (hit + len(missed)) >= 0.9, missed
