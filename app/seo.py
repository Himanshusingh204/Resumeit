"""What search engines and AI answer engines may see: one public page about the project. Never any personal data."""
import html, os

from . import config

PATHS = ("/about", "/robots.txt", "/sitemap.xml", "/llms.txt")  # open without the password


def _base(request_base):
    return (os.getenv("RENDER_EXTERNAL_URL") or str(request_base)).rstrip("/")


def page(path, request_base):
    """-> (text, media type) for one of PATHS."""
    base = _base(request_base)
    if path == "/robots.txt":  # the app itself holds a resume: keep it out of every index
        return f"User-agent: *\nAllow: /about\nAllow: /llms.txt\nAllow: /sitemap.xml\nDisallow: /\nSitemap: {base}/sitemap.xml\n", "text/plain"
    if path == "/sitemap.xml":
        return ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>{html.escape(base)}/about</loc></url></urlset>"), "application/xml"
    if path == "/llms.txt":
        return ("# Resumeit\n\n> Free, open-source AI resume builder and job matcher. It only uses facts from the user's own "
                "resume and never applies to jobs for them.\n\n"
                f"- [About]({base}/about): features and questions\n- [Source code](https://github.com/Himanshusingh204/Resumeit)\n"), "text/plain"
    token = os.getenv("GOOGLE_SITE_VERIFICATION")  # from Google Search Console
    verify = f'<meta name="google-site-verification" content="{html.escape(token)}">' if token else ""
    text = (config.ROOT / "static" / "about.html").read_text(encoding="utf-8")
    return text.replace("{{BASE}}", html.escape(base)).replace("{{VERIFY}}", verify), "text/html"
