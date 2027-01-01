"""Render's free web service sleeps after 15 minutes without a request. While it runs there, it calls itself."""
import logging, os, threading, time
from urllib.request import urlopen

EVERY = 10 * 60
log = logging.getLogger("resumeit")


def url():
    """Where to ping, or None (not on Render, or turned off with KEEP_AWAKE=0)."""
    base = os.getenv("RENDER_EXTERNAL_URL")  # set by Render itself
    return f"{base.rstrip('/')}/ping" if base and os.getenv("KEEP_AWAKE") != "0" else None


def _loop(target):
    while True:
        time.sleep(EVERY)
        try:
            urlopen(target, timeout=30).close()
        except Exception as e:  # a missed ping is not worth more than a line in the log
            log.info("keep-awake ping failed: %s", e)


def start():
    target = url()
    if not target:
        return None
    t = threading.Thread(target=_loop, args=(target,), daemon=True)
    t.start()
    return t
