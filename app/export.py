"""Writes every finished resume to disk: jobs/<date>/<company>_<title>_<id>/{jd.md, match.txt, resume.docx, resume.html, resume.pdf}."""
import os, re
from datetime import date

from . import config, resume

JOBS_DIR = config.JOBS_DIR


def _slug(s):
    return re.sub(r"\W+", "-", s or "", flags=re.A).strip("-")[:40] or "x"


def folder(job):
    day = (job.get("created") or date.today().isoformat())[:10]
    return JOBS_DIR / day / f"{_slug(job.get('company'))}_{_slug(job.get('title'))}_{job['id']}"


def _write(path, data):
    """Write to a temp file, then swap it in: a crash half way never leaves a broken resume behind."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def save(job, r, match, template="classic"):
    return save_fit(job, r, match, template)[0]


def save_fit(job, r, match, template="classic", pages="one"):
    """Writes the job folder. -> (folder, final resume, flag). The resume is trimmed to one page if needed
    (flag says when that was not possible). Raises only after every other file is written."""
    d = folder(job)
    d.mkdir(parents=True, exist_ok=True)
    (d / "jd.md").write_text(
        f"# {job.get('title')}\n\n- Company: {job.get('company')}\n- Location: {job.get('location') or '-'}\n"
        f"- Link: {job.get('url')}\n\n---\n\n{job.get('description') or ''}\n", encoding="utf-8")
    (d / "match.txt").write_text(
        f"Match: {match.get('score', '?')}%\n\nYou have:\n" + "".join(f"- {x}\n" for x in match.get("matched", []))
        + "\nNot in your resume:\n" + "".join(f"- {x}\n" for x in match.get("gaps", [])), encoding="utf-8")
    err, pdf, flag = None, None, None
    try:
        r, pdf, _, flag = resume.fit_one_page(r, template, pages)
    except Exception as e:
        err = e
    _write(d / "resume.html", resume.render_html(r, template).encode("utf-8"))
    _write(d / "resume.docx", resume.render_docx(r))
    if pdf:
        _write(d / "resume.pdf", pdf)
    if err:
        raise err
    return d, r, flag
