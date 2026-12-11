"""Application control: discover, open, list and close apps on Windows/macOS/Linux."""

from __future__ import annotations

import configparser
import difflib
import getpass
import logging
import os
import re
import shlex
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import psutil

from ..platform_utils import IS_LINUX, IS_MAC, IS_WINDOWS, open_with_default_app, popen_detached, run, which
from ..safety import ConfirmSpec, Risk
from . import ToolContext, ToolError, params, tool

log = logging.getLogger(__name__)


@dataclass
class AppEntry:
    name: str
    target: str                    # path / desktop-id / command
    kind: str                      # "shortcut" | "bundle" | "desktop" | "command" | "uri"
    aliases: list[str] = field(default_factory=list)
    exec_line: str = ""
    terminal: bool = False

    def all_names(self) -> list[str]:
        return [self.name, *self.aliases]


# Friendly aliases → per-OS command / bundle names
_COMMON_ALIASES: dict[str, dict[str, str]] = {
    "calculator": {"windows": "calc", "macos": "Calculator", "linux": "gnome-calculator"},
    "notepad": {"windows": "notepad", "macos": "TextEdit", "linux": "gedit"},
    "text editor": {"windows": "notepad", "macos": "TextEdit", "linux": "gedit"},
    "terminal": {"windows": "wt", "macos": "Terminal", "linux": "x-terminal-emulator"},
    "file manager": {"windows": "explorer", "macos": "Finder", "linux": "nautilus"},
    "files": {"windows": "explorer", "macos": "Finder", "linux": "nautilus"},
    "settings": {"windows": "ms-settings:", "macos": "System Settings", "linux": "gnome-control-center"},
    "task manager": {"windows": "taskmgr", "macos": "Activity Monitor", "linux": "gnome-system-monitor"},
    "paint": {"windows": "mspaint", "macos": "Preview", "linux": "pinta"},
}

# Never close these — they are part of the OS session.
PROTECTED_PROCESSES = {
    "explorer", "winlogon", "csrss", "lsass", "services", "svchost", "dwm", "smss", "wininit", "system",
    "launchd", "windowserver", "loginwindow", "dock", "finder", "systemuiserver", "kernel_task",
    "systemd", "init", "xorg", "xwayland", "gnome-shell", "plasmashell", "kwin_x11", "kwin_wayland",
    "mutter", "sway", "hyprland", "gdm", "sddm", "lightdm", "dbus-daemon", "pipewire", "pulseaudio",
    "sshd", "ollama", "deskpaws", "deskpaws-backend", "electron",
}


def _os_key() -> str:
    return "windows" if IS_WINDOWS else "macos" if IS_MAC else "linux"


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #
_FIELD_CODES = re.compile(r"%[fFuUdDnNickvm]")


def parse_desktop_file(path: Path, lang: str = "") -> Optional[AppEntry]:
    """Parse a freedesktop .desktop file into an AppEntry (None if hidden/invalid)."""
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str  # keep key case (Name[nl])
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if not cp.has_section("Desktop Entry"):
        return None
    sec = cp["Desktop Entry"]
    if sec.get("Type", "Application") != "Application":
        return None
    if sec.get("NoDisplay", "false").lower() == "true" or sec.get("Hidden", "false").lower() == "true":
        return None
    name = sec.get("Name")
    exec_line = sec.get("Exec", "")
    if not name or not exec_line:
        return None
    aliases = []
    for key in (f"Name[{lang}]", "GenericName", f"GenericName[{lang}]"):
        if lang or not key.endswith("[]"):
            v = sec.get(key)
            if v and v != name:
                aliases.append(v)
    aliases.append(path.stem)  # desktop id, e.g. org.mozilla.firefox
    return AppEntry(name=name, target=path.stem, kind="desktop", aliases=aliases,
                    exec_line=exec_line, terminal=sec.get("Terminal", "false").lower() == "true")


def _linux_app_dirs() -> list[Path]:
    dirs: list[Path] = []
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    dirs.append(data_home / "applications")
    for d in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":"):
        if d:
            dirs.append(Path(d) / "applications")
    dirs += [
        Path("/var/lib/flatpak/exports/share/applications"),
        Path.home() / ".local/share/flatpak/exports/share/applications",
        Path("/var/lib/snapd/desktop/applications"),
    ]
    seen, out = set(), []
    for d in dirs:
        if d not in seen and d.is_dir():
            seen.add(d)
            out.append(d)
    return out


class AppIndex:
    TTL = 300.0

    def __init__(self) -> None:
        self._entries: list[AppEntry] = []
        self._built = 0.0
        self._lock = threading.Lock()

    def entries(self, lang: str = "") -> list[AppEntry]:
        with self._lock:
            if time.monotonic() - self._built > self.TTL or not self._entries:
                try:
                    self._entries = self._scan(lang)
                except Exception:
                    log.exception("App scan failed")
                    self._entries = []
                self._built = time.monotonic()
            return list(self._entries)

    def _scan(self, lang: str) -> list[AppEntry]:
        if IS_WINDOWS:
            return self._scan_windows()
        if IS_MAC:
            return self._scan_mac()
        return self._scan_linux(lang)

    @staticmethod
    def _scan_windows() -> list[AppEntry]:
        roots = [
            Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        ]
        entries: dict[str, AppEntry] = {}
        for root in roots:
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                if p.suffix.lower() in (".lnk", ".url", ".appref-ms"):
                    name = p.stem
                    if re.search(r"uninstall|readme|help|documentation|website", name, re.I):
                        continue
                    entries.setdefault(name.casefold(), AppEntry(name=name, target=str(p), kind="shortcut"))
        for cmd in ("notepad", "calc", "mspaint", "explorer", "cmd", "powershell", "wt", "taskmgr", "control", "snippingtool"):
            if which(cmd):
                entries.setdefault(cmd, AppEntry(name=cmd, target=cmd, kind="command"))
        entries.setdefault("settings", AppEntry(name="Settings", target="ms-settings:", kind="uri"))
        return list(entries.values())

    @staticmethod
    def _scan_mac() -> list[AppEntry]:
        roots = [Path("/Applications"), Path("/System/Applications"), Path("/System/Applications/Utilities"),
                 Path("/Applications/Utilities"), Path.home() / "Applications"]
        entries: dict[str, AppEntry] = {}
        for root in roots:
            if not root.is_dir():
                continue
            for p in root.glob("*.app"):
                entries.setdefault(p.stem.casefold(), AppEntry(name=p.stem, target=str(p), kind="bundle"))
        return list(entries.values())

    @staticmethod
    def _scan_linux(lang: str) -> list[AppEntry]:
        entries: dict[str, AppEntry] = {}
        for d in _linux_app_dirs():
            for p in d.glob("*.desktop"):
                e = parse_desktop_file(p, lang)
                if e and e.target not in entries:  # earlier dirs (user) take precedence
                    entries[e.target] = e
        return list(entries.values())

    def find(self, query: str, lang: str = "") -> list[AppEntry]:
        q = query.casefold().strip()
        q = re.sub(r"^(the|de|het)\s+|\s+(app|application|applicatie|programma)$", "", q)
        alias = _COMMON_ALIASES.get(q, {}).get(_os_key())
        entries = self.entries(lang)
        scored: list[tuple[int, AppEntry]] = []
        for e in entries:
            names = [n.casefold() for n in e.all_names()]
            if q in names or (alias and alias.casefold() in names):
                scored.append((0, e))
            elif any(n.startswith(q) for n in names):
                scored.append((1, e))
            elif any(re.search(rf"\b{re.escape(q)}\b", n) for n in names):
                scored.append((2, e))
        if not scored:
            all_names = {n.casefold(): e for e in entries for n in e.all_names()}
            for match in difflib.get_close_matches(q, list(all_names), n=3, cutoff=0.72):
                scored.append((3, all_names[match]))
        if not scored and alias and which(alias):
            return [AppEntry(name=alias, target=alias, kind="command")]
        if not scored and which(q):
            return [AppEntry(name=q, target=q, kind="command")]
        scored.sort(key=lambda t: (t[0], len(t[1].name)))
        seen, out = set(), []
        for _, e in scored:
            if id(e) not in seen:
                seen.add(id(e))
                out.append(e)
        return out


APP_INDEX = AppIndex()


def launch(entry: AppEntry) -> None:
    if entry.kind in ("shortcut", "uri"):
        open_with_default_app(entry.target)
    elif entry.kind == "bundle":
        popen_detached(["open", "-a", entry.target])
    elif entry.kind == "desktop":
        if which("gtk-launch"):
            popen_detached(["gtk-launch", entry.target])
        elif which("gio"):
            for d in _linux_app_dirs():
                f = d / f"{entry.target}.desktop"
                if f.exists():
                    popen_detached(["gio", "launch", str(f)])
                    break
        else:
            argv = shlex.split(_FIELD_CODES.sub("", entry.exec_line).replace("%%", "%"))
            if entry.terminal and which("x-terminal-emulator"):
                argv = ["x-terminal-emulator", "-e", *argv]
            popen_detached(argv)
    elif IS_MAC and entry.kind == "command" and not which(entry.target):
        popen_detached(["open", "-a", entry.target])
    else:
        popen_detached([entry.target])


# --------------------------------------------------------------------------- #
# Process helpers
# --------------------------------------------------------------------------- #
def _base(name: str) -> str:
    n = Path(name).name.casefold()
    for suffix in (".exe", ".app", ".bin"):
        if n.endswith(suffix):
            n = n[: -len(suffix)]
    return n


def _current_user() -> str:
    try:
        return getpass.getuser().casefold()
    except Exception:
        return ""


def find_processes(query: str) -> list[psutil.Process]:
    q = _base(query)
    candidates = {q}
    for e in APP_INDEX.find(query)[:1]:
        candidates.add(_base(e.name))
        if e.exec_line:
            try:
                candidates.add(_base(shlex.split(_FIELD_CODES.sub("", e.exec_line))[0]))
            except (ValueError, IndexError):
                pass
        if e.kind == "bundle":
            candidates.add(_base(e.name))
    me = os.getpid()
    protected_pids = {me, os.getppid()}
    user = _current_user()
    found = []
    for p in psutil.process_iter(["pid", "name", "username", "exe"]):
        try:
            name = _base(p.info["name"] or "")
            exe = _base(p.info["exe"] or "")
            if p.pid in protected_pids or name in PROTECTED_PROCESSES:
                continue
            owner = (p.info["username"] or "").casefold()
            if user and owner and not owner.endswith(user):
                continue  # only the user's own processes
            if name in candidates or exe in candidates:
                found.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #
@tool(
    "open_app",
    "Open (launch) an installed application by name, e.g. 'Firefox', 'calculator', 'Spotify'.",
    params({"name": {"type": "string", "description": "Application name"}}, ["name"]),
    group="apps",
)
def open_app(ctx: ToolContext, name: str) -> str:
    if re.fullmatch(r"(web )?browser|internet|webbrowser", name.strip(), re.I):
        from .browser import search_url_home
        open_with_default_app(search_url_home(ctx.settings))
        return "Opened the default web browser."
    matches = APP_INDEX.find(name, ctx.settings.language)
    if not matches:
        raise ToolError(f"No installed application matching '{name}' was found.")
    entry = matches[0]
    launch(entry)
    return f"Launched {entry.name}."


@tool(
    "list_installed_apps",
    "List installed applications, optionally filtered by a search word.",
    params({"filter": {"type": "string", "description": "Optional search word"}}),
    group="apps",
)
def list_installed_apps(ctx: ToolContext, filter: str = "") -> str:
    entries = APP_INDEX.find(filter, ctx.settings.language) if filter else APP_INDEX.entries(ctx.settings.language)
    names = sorted({e.name for e in entries}, key=str.casefold)
    if not names:
        return "No applications found."
    shown = names[:60]
    more = f" (+{len(names) - len(shown)} more)" if len(names) > len(shown) else ""
    return f"{len(names)} apps: " + ", ".join(shown) + more


@tool(
    "list_running_apps",
    "List the applications currently running for this user, with memory use.",
    group="apps",
)
def list_running_apps(ctx: ToolContext) -> str:
    user = _current_user()
    groups: dict[str, list[int]] = {}
    for p in psutil.process_iter(["name", "username", "memory_info"]):
        try:
            owner = (p.info["username"] or "").casefold()
            if user and owner and not owner.endswith(user):
                continue
            name = _base(p.info["name"] or "?")
            if name in PROTECTED_PROCESSES:
                continue
            mem = p.info["memory_info"].rss if p.info["memory_info"] else 0
            groups.setdefault(name, []).append(mem)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    top = sorted(groups.items(), key=lambda kv: -sum(kv[1]))[:25]
    return "\n".join(f"{name}: {len(m)} process(es), {sum(m) / 1e6:.0f} MB" for name, m in top) or "Nothing found."


def _confirm_close(args: dict, ctx: ToolContext) -> ConfirmSpec:
    procs = find_processes(args["name"])
    if not procs:
        raise ToolError(f"No running application matching '{args['name']}'.")
    names = sorted({_base(p.info.get('name') or '') for p in procs})
    return ConfirmSpec(
        title=f"Close {', '.join(names)}?",
        details=f"{len(procs)} process(es) will be asked to quit. Unsaved work may be lost.",
        voice_prompt=f"Shall I close {', '.join(names)}?",
    )


@tool(
    "close_app",
    "Close (quit) a running application by name. The user is asked to confirm.",
    params({"name": {"type": "string", "description": "Application name"}}, ["name"]),
    risk=Risk.CONFIRM,
    confirm=_confirm_close,
    group="apps",
)
def close_app(ctx: ToolContext, name: str) -> str:
    procs = find_processes(name)
    if not procs:
        return f"'{name}' is not running anymore."
    if IS_MAC:
        for entry in APP_INDEX.find(name)[:1]:
            if entry.kind == "bundle":
                run(["osascript", "-e", f'tell application "{entry.name}" to quit'], timeout=15)
    elif IS_WINDOWS:
        for p in procs:
            run(["taskkill", "/PID", str(p.pid)], timeout=10)  # graceful WM_CLOSE (no /F)
    else:
        for p in procs:
            try:
                p.terminate()  # SIGTERM lets the app save state
            except psutil.Error:
                pass
    gone, alive = psutil.wait_procs(procs, timeout=6)
    if alive:
        return (f"Asked {name} to quit; {len(gone)} process(es) closed, {len(alive)} still running "
                "(it may be waiting for you to save).")
    return f"Closed {name} ({len(gone)} process(es))."
