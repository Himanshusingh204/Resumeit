"""Settings that more than one module needs. Importing this loads .env, so it must come before anything reads the environment."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

LOCAL = ("127.0.0.1", "localhost")
# Point these at a mounted volume when hosting, otherwise a restart wipes the data
DATA_DIR = Path(os.getenv("DATA_DIR") or ROOT / "data")
JOBS_DIR = Path(os.getenv("JOBS_DIR") or ROOT / "jobs")


def on_render():
    return bool(os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_HOSTNAME"))


def is_public():
    """Can people other than the owner reach this server?"""
    return (os.getenv("HOST") or "127.0.0.1") not in LOCAL or on_render()
