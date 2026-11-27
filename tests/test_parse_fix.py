import io

from docx import Document

from app import resume


def test_docx_reads_tables_and_header():
    d = Document()
    d.sections[0].header.paragraphs[0].text = "Asha Rao asha@x.com"
    d.add_paragraph("Body line")
    d.add_table(rows=1, cols=2).rows[0].cells[0].text = "Skills: Tally, GST"
    buf = io.BytesIO(); d.save(buf)
    t = resume.extract_text("a.docx", buf.getvalue())
    assert "Asha Rao" in t and "Body line" in t and "Tally, GST" in t


def test_normalize_fixes_bad_shapes_and_fills_contact():
    text = "Ravi Kumar\nCall +91 98765 43210 ravi@mail.com linkedin.com/in/ravik"
    p = resume.normalize({"name": "Ravi Kumar", "skills": "Tally, GST; SAP", "experience": None,
                          "projects": [{"name": "x", "bullets": "did it"}], "certifications": None, "links": None}, text)
    assert p["skills"] == ["Tally", "GST", "SAP"]
    assert p["experience"] == [] and p["projects"][0]["bullets"] == ["did it"]
    assert p["email"] == "ravi@mail.com" and "98765" in p["phone"]
    assert any("linkedin.com/in/ravik" in l for l in p["links"])
