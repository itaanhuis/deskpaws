"""Safety guardrails: risk levels, confirmation broker, command denylist, audit log.

Every tool declares a :class:`Risk`. Anything above ``SAFE`` must be confirmed
by the user *outside* the LLM — via a UI dialog (drawer / speech bubble) or a
spoken "yes"/"confirm" — before it runs. Destructive shell patterns are refused
outright even when confirmed. Every tool call is appended to an audit log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from .config import SettingsStore
from .hub import Hub

log = logging.getLogger(__name__)


class Risk(IntEnum):
    SAFE = 0        # read-only or harmless & visible (open app, read calendar)
    CONFIRM = 1     # changes/sends something (send mail, create event, close app)
    DANGEROUS = 2   # system-wide or irreversible (updates, shell commands)


@dataclass
class ConfirmSpec:
    title: str
    details: str = ""
    voice_prompt: str = ""
    risk: Risk = Risk.CONFIRM
    tool: str = ""
    args: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Yes / no parsing for voice confirmations (EN + NL)
# --------------------------------------------------------------------------- #
_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "do it", "go ahead",
    "please do", "affirmative", "correct", "ja", "jawel", "zeker", "doe maar", "prima", "akkoord",
    "bevestig", "bevestigd", "bevestigen", "graag",
}
_NO = {
    "no", "nope", "nah", "cancel", "stop", "don't", "do not", "abort", "never mind", "negative",
    "nee", "niet", "annuleer", "annuleren", "laat maar", "niet doen",
}
_STRONG = {"confirm", "confirmed", "i confirm", "bevestig", "bevestigd", "bevestigen", "ik bevestig"}


def _contains_phrase(text: str, phrases: set[str]) -> bool:
    return any(re.search(rf"(?<![\w']){re.escape(p)}(?![\w'])", text) for p in phrases)


def parse_yes_no(text: str, require_strong: bool = False) -> Optional[bool]:
    """Return True/False for a clear answer, None if unclear.

    Negations win over affirmations ("no, don't do it" → False). For dangerous
    actions an explicit "confirm" is required; a plain "yes" is not enough.
    """
    t = re.sub(r"[^\w\s']", " ", (text or "").lower()).strip()
    if not t:
        return None
    if _contains_phrase(t, _NO):
        return False
    if require_strong:
        return True if _contains_phrase(t, _STRONG) else None
    return True if _contains_phrase(t, _YES) else None


# --------------------------------------------------------------------------- #
# Hard denylist for shell commands (refused even when confirmed)
# --------------------------------------------------------------------------- #
_DENY_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|--recursive\s+--force|--force\s+--recursive)[a-z]*\s+(/|~|\$home|/\*|\*)(\s|$)", "recursive delete of root/home"),
    (r"\brm\s+-[a-z]*r[a-z]*\s+--no-preserve-root", "rm --no-preserve-root"),
    (r"\bmkfs(\.\w+)?\b", "filesystem formatting"),
    (r"\bdd\b[^|;&]*\bof=/dev/(sd|nvme|hd|vd|mmcblk|disk)", "raw disk write"),
    (r">\s*/dev/(sd|nvme|hd|vd|mmcblk|disk)\w*", "raw disk write"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork bomb"),
    (r"\bchmod\s+(-[a-z]*r[a-z]*\s+)?[0-7]*777\s+/(\s|$)", "chmod 777 on /"),
    (r"\bchown\s+-[a-z]*r[a-z]*\s+\S+\s+/(\s|$)", "recursive chown of /"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "power state change"),
    (r"\bformat(\.com)?\s+[a-z]:", "drive formatting"),
    (r"\bdiskpart\b", "disk partitioning"),
    (r"\bbcdedit\b", "boot configuration change"),
    (r"\bcipher\s+/w", "free-space wipe"),
    (r"\bdel\s+(/[a-z]\s+)*[a-z]:\\\*?(\s|$)", "drive-wide delete"),
    (r"\brd\s+/s\s+(/q\s+)?[a-z]:\\(\s|$)", "drive-wide delete"),
    (r"remove-item\b[^|;]*-recurse[^|;]*\b[a-z]:\\(\s|\*|$)", "drive-wide delete"),
    (r"\breg\s+delete\s+hklm", "machine registry deletion"),
    (r"\bvssadmin\s+delete\s+shadows", "shadow copy deletion"),
    (r"\bwmic\s+shadowcopy\s+delete", "shadow copy deletion"),
    (r"\bcurl\b[^|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipe remote script into shell"),
    (r"\bwget\b[^|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipe remote script into shell"),
    (r"\biex\s*\(\s*(new-object|iwr|invoke-webrequest)", "download-and-execute"),
]
_DENY_RE = [(re.compile(p, re.IGNORECASE), why) for p, why in _DENY_PATTERNS]


def check_command_allowed(command: str) -> Optional[str]:
    """Return a reason string if the command is blocked, else None."""
    normalized = " ".join((command or "").split())
    for rx, why in _DENY_RE:
        if rx.search(normalized):
            return why
    return None


# --------------------------------------------------------------------------- #
# Audit log
# --------------------------------------------------------------------------- #
_SECRET_KEYS = re.compile(r"pass|secret|token|key|auth", re.IGNORECASE)


class AuditLog:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    @staticmethod
    def _redact(args: dict) -> dict:
        out = {}
        for k, v in (args or {}).items():
            if _SECRET_KEYS.search(k):
                out[k] = "***"
            elif isinstance(v, str) and len(v) > 500:
                out[k] = v[:500] + "…"
            else:
                out[k] = v
        return out

    def write(self, tool: str, args: dict, risk: Risk, decision: str, ok: Optional[bool], source: str, note: str = "") -> None:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "tool": tool,
            "args": self._redact(args),
            "risk": risk.name,
            "decision": decision,
            "ok": ok,
            "source": source,
        }
        if note:
            record["note"] = note[:300]
        line = json.dumps(record, default=str)
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:
                log.warning("Audit log write failed: %s", exc)


# --------------------------------------------------------------------------- #
# Confirmation broker: races UI dialog vs. spoken answer
# --------------------------------------------------------------------------- #
class VoiceConfirmer(Protocol):
    def can_ask(self) -> bool: ...
    def ask_yes_no(self, spec: ConfirmSpec, cancel: threading.Event) -> Optional[bool]: ...


class ConfirmationBroker:
    def __init__(self, hub: Hub, store: SettingsStore, voice_getter: Callable[[], Optional[VoiceConfirmer]]) -> None:
        self.hub = hub
        self.store = store
        self._voice_getter = voice_getter

    async def confirm(self, spec: ConfirmSpec, source: str) -> bool:
        timeout = float(self.store.get().agent.confirm_timeout_s)
        request_id = uuid.uuid4().hex
        cancel_voice = threading.Event()
        tasks: list[asyncio.Task] = []

        if self.hub.client_count:
            params = {
                "title": spec.title,
                "details": spec.details,
                "risk": spec.risk.name.lower(),
                "tool": spec.tool,
                "voice": source == "voice",
            }
            tasks.append(asyncio.create_task(self.hub.request_ui("confirm", params, timeout, request_id=request_id)))

        voice = self._voice_getter()
        if source == "voice" and voice is not None and voice.can_ask():
            tasks.append(asyncio.create_task(asyncio.to_thread(voice.ask_yes_no, spec, cancel_voice)))

        if not tasks:
            log.warning("No UI or voice channel available to confirm '%s' → denied", spec.title)
            return False

        decision: Optional[bool] = None
        deadline = asyncio.get_running_loop().time() + timeout
        pending = set(tasks)
        try:
            while pending and decision is None:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                done, pending = await asyncio.wait(pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    try:
                        result = task.result()
                    except Exception as exc:
                        log.debug("Confirmation channel failed: %s", exc)
                        continue
                    if isinstance(result, dict):
                        result = result.get("approved")
                    if isinstance(result, bool):
                        decision = result
                        break
        finally:
            cancel_voice.set()
            for task in pending:
                task.cancel()
            # Dismiss any dialog still showing in the UI.
            self.hub.resolve_ui(request_id, None)
        return bool(decision)
