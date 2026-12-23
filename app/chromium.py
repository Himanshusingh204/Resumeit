"""A private Chromium for hosts that have none and allow no system packages (Render's plain Python service).
It is the build made for AWS Lambda (npm @sparticuz/chromium, MIT), which brings its own libraries. Fixed version, checksum verified."""
import hashlib, logging, os, platform, shutil, tarfile, tempfile, threading
from pathlib import Path

import httpx

from . import config

VERSION = "158.0.1"
URL = f"https://registry.npmjs.org/@sparticuz/chromium/-/chromium-{VERSION}.tgz"
SHA512 = "0e47bee3d11584765316268d57ae55efe53458240cbd0a757034acd78cf2e6548fbb9850824bf4675dcbf493827d328c18898712137d47f0653ae80b13e1b957"
HOME = Path(tempfile.gettempdir()) / f"resumeit-chromium-{VERSION}"
# The libraries go to this browser only, not to our own process
LAUNCHER = """#!/bin/sh
d=$(dirname "$0")
export LD_LIBRARY_PATH="$d/lib" FONTCONFIG_FILE="$d/fonts.conf" HOME="$d"
exec "$d/chromium" --no-zygote "$@"
"""
# The server's own fonts first (so serif templates stay serif), then the one that comes with the browser
FONTS = """<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><dir>/usr/share/fonts</dir><dir>{home}/fonts</dir><cachedir>{home}/cache</cachedir>
<include ignore_missing="yes">/etc/fonts/conf.d</include></fontconfig>
"""
log = logging.getLogger("resumeit")
_lock = threading.Lock()


def supported():
    return config.is_public() and platform.system() == "Linux" and platform.machine() == "x86_64"


def path():
    p = HOME / "launch.sh"
    return str(p) if p.exists() else None


def _unbrotli(src, dst):
    """In small pieces: the browser unpacks to about 200 MB and small servers have 512 MB of memory."""
    import brotli  # only installed on Linux
    d = brotli.Decompressor()
    while chunk := src.read(1 << 16):
        dst.write(d.process(chunk))


def install():
    """-> path of the browser, downloading it the first time. None where it cannot run."""
    with _lock:  # the start-up thread and the first PDF may both ask
        if path() or not supported():
            return path()
        log.info("no browser on this server: downloading Chromium %s for PDF export", VERSION)
        with tempfile.TemporaryDirectory(dir=HOME.parent, ignore_cleanup_errors=True) as tmp:
            tmp, digest = Path(tmp), hashlib.sha512()
            with open(tmp / "c.tgz", "wb") as f, httpx.stream("GET", URL, timeout=60) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes():
                    digest.update(chunk)
                    f.write(chunk)
            if digest.hexdigest() != SHA512:
                raise RuntimeError("the downloaded Chromium does not match its checksum")
            new = tmp / "browser"
            new.mkdir()
            with tarfile.open(tmp / "c.tgz") as pkg:
                with open(new / "chromium", "wb") as out:
                    _unbrotli(pkg.extractfile("package/bin/chromium.br"), out)
                for name in ("al2023", "fonts"):
                    with open(tmp / name, "w+b") as t:
                        _unbrotli(pkg.extractfile(f"package/bin/{name}.tar.br"), t)
                        t.seek(0)
                        with tarfile.open(fileobj=t) as inner:
                            inner.extractall(new, filter="data")
            (new / "launch.sh").write_text(LAUNCHER, newline="\n")
            (new / "fonts.conf").write_text(FONTS.format(home=HOME))
            for f in ("chromium", "launch.sh"):
                (new / f).chmod(0o755)
            shutil.rmtree(HOME, ignore_errors=True)
            os.replace(new, HOME)
        log.info("Chromium is ready")
        return path()


def install_in_background():
    def run():
        try:
            install()
        except Exception as e:  # the first PDF tries again and shows the error
            log.warning("Chromium download failed: %s", e)
    threading.Thread(target=run, daemon=True).start()
