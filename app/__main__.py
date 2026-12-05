"""Start the web app:  python -m app   (HOST / PORT from the environment or .env; default 127.0.0.1:8000)."""
import logging, os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
LOCAL = ("127.0.0.1", "localhost")


def settings():
    default_host = "0.0.0.0" if (os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_HOSTNAME")) else "127.0.0.1"
    host, port = os.getenv("HOST") or default_host, os.getenv("PORT") or "8000"
    if host not in LOCAL and not os.getenv("APP_PASSWORD"):
        logging.getLogger("resumeit").warning("Public mode WITHOUT a password: anyone with the link can see your resume. Set APP_PASSWORD to lock it.")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise SystemExit(f"PORT={port} is not a valid port number")
    return host, int(port)


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host, port = settings()
    uvicorn.run("app.main:app", host=host, port=port)
