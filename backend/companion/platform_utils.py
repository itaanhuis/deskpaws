"""Small cross-platform helpers (OS detection, subprocess, opening files/URLs)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

# Hide console windows for child processes on Windows.
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW


def os_family() -> str:
    return "windows" if IS_WINDOWS else "macos" if IS_MAC else "linux"


def os_display_name() -> str:
    if IS_MAC:
        return f"macOS {platform.mac_ver()[0]}"
    if IS_WINDOWS:
        return f"Windows {platform.release()} ({platform.version()})"
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return f"Linux {platform.release()}"


def is_wayland() -> bool:
    return IS_LINUX and (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
    )


def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)


def run(argv: Sequence[str], timeout: float = 60.0, input_text: Optional[str] = None, env: Optional[dict] = None,
        cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run a command, capture text output, never raise on non-zero exit."""
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        input=input_text,
        env={**os.environ, **env} if env else None,
        cwd=cwd,
        creationflags=_NO_WINDOW,
    )


def popen_detached(argv: Sequence[str], cwd: Optional[str] = None) -> subprocess.Popen:
    """Start a process that outlives us and doesn't share our console/stdio."""
    kwargs: dict = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(list(argv), **kwargs)


def open_with_default_app(target: str) -> None:
    """Open a file or URL with the user's default handler."""
    if IS_WINDOWS:
        os.startfile(target)  # type: ignore[attr-defined]
    elif IS_MAC:
        popen_detached(["open", target])
    else:
        opener = which("xdg-open") or which("gio")
        if opener is None:
            raise RuntimeError("No xdg-open/gio found to open files")
        popen_detached([opener, "open", target] if opener.endswith("gio") else [opener, target])


def truncate(text: str, limit: int = 4000) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: limit - 40] + f"\n…[truncated {len(text) - limit + 40} chars]"
