"""The browser that a host without Chromium downloads for PDFs. The real download is checked in a Linux container, not here."""
import httpx
import pytest

from app import chromium


def test_only_on_a_public_linux_server(monkeypatch, tmp_path):
    monkeypatch.setattr(chromium, "HOME", tmp_path / "browser")
    monkeypatch.setattr(chromium.httpx, "stream", lambda *a, **k: pytest.fail("nothing may be downloaded"))
    monkeypatch.setattr(chromium.platform, "system", lambda: "Linux")
    monkeypatch.setattr(chromium.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(chromium.config, "is_public", lambda: False)  # your own computer: use the installed browser
    assert chromium.install() is None
    monkeypatch.setattr(chromium.config, "is_public", lambda: True)
    monkeypatch.setattr(chromium.platform, "system", lambda: "Windows")
    assert chromium.install() is None


def test_a_changed_download_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(chromium, "HOME", tmp_path / "browser")
    monkeypatch.setattr(chromium, "supported", lambda: True)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"not the real package"))
    monkeypatch.setattr(chromium.httpx, "stream", httpx.Client(transport=transport).stream)
    with pytest.raises(RuntimeError, match="checksum"):
        chromium.install()
    assert chromium.path() is None and [f.name for f in tmp_path.iterdir()] == ["t.db"]  # only the test database
