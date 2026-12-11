"""OS / package updates: winget + choco (Windows), brew + softwareupdate (macOS),
apt / dnf / pacman / zypper / flatpak / snap (Linux).

Checking is read-only. Installing is ``Risk.DANGEROUS``: it requires explicit
confirmation (spoken "confirm" or a UI click) and runs as a background job.
Privilege elevation is delegated to the OS (pkexec/polkit, UAC, macOS admin
prompt) — DeskPaws never stores or asks for your sudo password.
"""

from __future__ import annotations

import concurrent.futures
import re
from dataclasses import dataclass
from typing import Callable, Optional

from ..platform_utils import IS_LINUX, IS_MAC, IS_WINDOWS, run, which
from ..safety import ConfirmSpec, Risk
from . import ToolContext, ToolError, params, tool


def _lines(out: str) -> list[str]:
    return [l.rstrip() for l in out.splitlines() if l.strip()]


def _count_apt(out: str) -> list[str]:
    return [l for l in _lines(out) if "upgradable from" in l]


def _count_dnf(out: str) -> list[str]:
    pkgs = []
    for l in _lines(out):
        if l.lower().startswith(("obsoleting", "last metadata", "security:")):
            break
        if len(l.split()) == 3 and "." in l.split()[0]:
            pkgs.append(l)
    return pkgs


def _count_plain(out: str) -> list[str]:
    return [l for l in _lines(out) if not re.search(r"up to date|no updates|nothing to do|^listing", l, re.I)]


def _count_zypper(out: str) -> list[str]:
    return [l for l in _lines(out) if l.startswith("v ")]


def _count_snap(out: str) -> list[str]:
    ls = _lines(out)
    return [] if not ls or "up to date" in ls[0].lower() else ls[1:]


def _count_softwareupdate(out: str) -> list[str]:
    return [l.strip() for l in _lines(out) if l.strip().startswith("* Label:")]


def _count_winget(out: str) -> list[str]:
    ls = _lines(out)
    try:
        start = next(i for i, l in enumerate(ls) if set(l.strip()) == {"-"}) + 1
    except StopIteration:
        return []
    pkgs = []
    for l in ls[start:]:
        if re.search(r"\d+ upgrades? available|require explicit targeting", l, re.I):
            break
        pkgs.append(l)
    return pkgs


def _count_choco(out: str) -> list[str]:
    return [l for l in _lines(out) if l.count("|") >= 3]


@dataclass
class Manager:
    id: str
    label: str
    check: list[str]
    upgrade: list[str]
    parse: Callable[[str], list[str]]
    note: str = ""


def _elevate(argv: list[str]) -> list[str]:
    if which("pkexec"):
        return ["pkexec", *argv]
    return ["sudo", "-n", *argv]  # works only with cached/NOPASSWD sudo – otherwise the job reports how to run it


def detect_managers() -> list[Manager]:
    m: list[Manager] = []
    if IS_WINDOWS:
        if which("winget"):
            m.append(Manager("winget", "winget", ["winget", "upgrade", "--accept-source-agreements", "--disable-interactivity"],
                             ["winget", "upgrade", "--all", "--silent", "--accept-source-agreements",
                              "--accept-package-agreements", "--disable-interactivity"], _count_winget,
                             "Some installers may show a UAC prompt."))
        if which("choco"):
            m.append(Manager("choco", "Chocolatey", ["choco", "outdated", "-r"],
                             ["powershell", "-NoProfile", "-Command",
                              "Start-Process choco -ArgumentList 'upgrade all -y' -Verb RunAs -Wait"], _count_choco,
                             "Runs elevated (UAC prompt)."))
    elif IS_MAC:
        if which("brew"):
            m.append(Manager("brew", "Homebrew", ["brew", "outdated"], ["brew", "upgrade"], _count_plain))
        m.append(Manager("softwareupdate", "macOS Software Update", ["softwareupdate", "-l"],
                         ["osascript", "-e", 'do shell script "softwareupdate -ia" with administrator privileges'],
                         _count_softwareupdate, "Asks for your admin password; may require a restart."))
    elif IS_LINUX:
        if which("apt-get"):
            m.append(Manager("apt", "APT", ["apt", "list", "--upgradable"],
                             _elevate(["env", "DEBIAN_FRONTEND=noninteractive", "sh", "-c", "apt-get update && apt-get -y upgrade"]),
                             _count_apt, "List is based on the last 'apt update'."))
        elif which("dnf"):
            m.append(Manager("dnf", "DNF", ["dnf", "check-update", "-q"], _elevate(["dnf", "-y", "upgrade", "--refresh"]), _count_dnf))
        elif which("pacman"):
            check = ["checkupdates"] if which("checkupdates") else ["pacman", "-Qu"]
            m.append(Manager("pacman", "pacman", check, _elevate(["pacman", "-Syu", "--noconfirm"]), _count_plain))
        elif which("zypper"):
            m.append(Manager("zypper", "zypper", ["zypper", "--non-interactive", "--quiet", "list-updates"],
                             _elevate(["zypper", "--non-interactive", "update"]), _count_zypper))
        if which("flatpak"):
            m.append(Manager("flatpak", "Flatpak", ["flatpak", "remote-ls", "--updates"],
                             ["flatpak", "update", "-y", "--noninteractive"], _count_plain))
        if which("snap"):
            m.append(Manager("snap", "Snap", ["snap", "refresh", "--list"], _elevate(["snap", "refresh"]), _count_snap))
    return m


def _check_one(mgr: Manager) -> tuple[Manager, Optional[list[str]], str]:
    try:
        proc = run(mgr.check, timeout=240)
    except Exception as exc:
        return mgr, None, str(exc)
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    # dnf returns 100 when updates exist; others 0
    if proc.returncode not in (0, 100) and not mgr.parse(out):
        return mgr, None, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
    return mgr, mgr.parse(out), ""


@tool(
    "check_updates",
    "Check which OS / package updates are available (read-only).",
    group="system",
    timeout_s=300,
)
def check_updates(ctx: ToolContext) -> str:
    managers = detect_managers()
    if not managers:
        raise ToolError("No supported package manager found.")
    parts = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(managers)) as pool:
        for mgr, pkgs, err in pool.map(_check_one, managers):
            if pkgs is None:
                parts.append(f"{mgr.label}: check failed ({err})")
            elif not pkgs:
                parts.append(f"{mgr.label}: up to date")
            else:
                listing = "\n  ".join(p[:120] for p in pkgs[:15])
                more = f"\n  … and {len(pkgs) - 15} more" if len(pkgs) > 15 else ""
                parts.append(f"{mgr.label}: {len(pkgs)} update(s)\n  {listing}{more}")
            if mgr.note:
                parts[-1] += f"  ({mgr.note})"
    return "\n".join(parts)


def _selected(manager: str) -> list[Manager]:
    managers = detect_managers()
    if manager and manager != "all":
        managers = [m for m in managers if m.id == manager]
        if not managers:
            raise ToolError(f"Package manager '{manager}' is not available. Available: "
                            + ", ".join(m.id for m in detect_managers()))
    if not managers:
        raise ToolError("No supported package manager found.")
    return managers


def _confirm_updates(args: dict, ctx: ToolContext) -> ConfirmSpec:
    managers = _selected(args.get("manager", "all"))
    details = "\n".join(f"• {m.label}: {' '.join(m.upgrade)}" + (f"\n  {m.note}" if m.note else "") for m in managers)
    return ConfirmSpec(
        title="Install system updates now?",
        details=details + "\n\nUpdates run in the background; you may be asked for your admin password by the OS.",
        voice_prompt="This will install system updates using " + ", ".join(m.label for m in managers) + ".",
        risk=Risk.DANGEROUS,
    )


@tool(
    "run_updates",
    "Install available OS/package updates in the background. Requires explicit user confirmation.",
    params({"manager": {"type": "string", "description": "Package manager id, or 'all' (default)"}}),
    risk=Risk.DANGEROUS,
    confirm=_confirm_updates,
    group="system",
)
def run_updates(ctx: ToolContext, manager: str = "all") -> str:
    managers = _selected(manager)
    job = ctx.services.jobs.start("System updates", [(m.label, m.upgrade) for m in managers])
    return (f"Started updating with {', '.join(m.label for m in managers)} in the background (job {job.id}). "
            "Tell the user you will let them know when it is finished.")
