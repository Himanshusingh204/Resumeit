"""Start the web app:  python -m app   (HOST / PORT from the environment or .env; default 127.0.0.1:8000)."""
import logging, os

from . import config


def settings():
    default_host = "0.0.0.0" if config.on_render() else "127.0.0.1"
    host, port = os.getenv("HOST") or default_host, os.getenv("PORT") or "8000"
    if host not in config.LOCAL and not os.getenv("APP_PASSWORD"):
        logging.getLogger("resumeit").warning("Public mode WITHOUT a password: anyone with the link can see your resume. Set APP_PASSWORD to lock it.")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise SystemExit(f"PORT={port} is not a valid port number")
    return host, int(port)


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host, port = settings()
    uvicorn.run("app.main:app", host=host, port=port)
