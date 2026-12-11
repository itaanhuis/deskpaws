"""Entry point:  python -m companion --port 8765 --token <random>

Normally launched by Electron, which passes a free port, a random token and its
own PID (the backend exits automatically when the app goes away).
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import secrets
import socket
import sys
import threading
import time

from . import __version__
from .config import Paths


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _setup_logging(paths: Paths, level: str) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level.upper())
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    root.addHandler(console)
    try:
        fh = logging.handlers.RotatingFileHandler(paths.backend_log, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:
        pass
    for noisy in ("httpx", "httpcore", "uvicorn.access", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _watch_parent(pid: int) -> None:
    """Exit when the Electron parent process disappears (no orphaned sidecar)."""
    import psutil

    def run() -> None:
        while True:
            time.sleep(2)
            if not psutil.pid_exists(pid):
                logging.getLogger(__name__).info("Parent %s gone – exiting", pid)
                os._exit(0)

    threading.Thread(target=run, name="parent-watchdog", daemon=True).start()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="deskpaws-backend", description="DeskPaws AI companion backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("DESKPAWS_PORT", "0")))
    parser.add_argument("--token", default=os.environ.get("DESKPAWS_TOKEN", ""))
    parser.add_argument("--parent-pid", type=int, default=int(os.environ.get("DESKPAWS_PARENT_PID", "0")))
    parser.add_argument("--log-level", default=os.environ.get("DESKPAWS_LOG_LEVEL", "info"))
    parser.add_argument("--no-voice", action="store_true", help="disable microphone/speaker pipeline")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        parser.error("For security the backend only listens on localhost")

    paths = Paths().ensure()
    _setup_logging(paths, args.log_level)
    port = args.port or _free_port()
    token = args.token or secrets.token_urlsafe(32)
    if not args.token:
        print(f"DESKPAWS_TOKEN={token}", flush=True)
    if args.parent_pid:
        _watch_parent(args.parent_pid)

    import uvicorn

    from .server import create_app
    from .services import Services

    services = Services(paths, token, enable_voice=not args.no_voice)
    app = create_app(services)
    print(f"DESKPAWS_READY port={port}", flush=True)
    uvicorn.run(app, host=args.host, port=port, log_level="warning", access_log=False, lifespan="on")


if __name__ == "__main__":
    main()
