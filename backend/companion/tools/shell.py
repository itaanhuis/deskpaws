"""Optional shell command tool (disabled by default).

Enabled only via Settings → Safety → "Allow shell commands". Every command is
``Risk.DANGEROUS`` (always confirmed, the exact command is shown) and checked
against a hard denylist (disk wipes, fork bombs, curl|sh, …) first.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..platform_utils import IS_WINDOWS, run
from ..safety import ConfirmSpec, Risk, check_command_allowed
from . import ToolContext, ToolError, params, tool


def shell_argv(command: str) -> list[str]:
    if IS_WINDOWS:
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    shell = shutil.which("bash") or "/bin/sh"
    return [shell, "-c", command]


def _confirm_shell(args: dict, ctx: ToolContext) -> ConfirmSpec:
    command = args["command"].strip()
    if not command:
        raise ToolError("Empty command")
    blocked = check_command_allowed(command)
    if blocked:
        raise ToolError(f"This command is blocked by DeskPaws safety rules ({blocked}).")
    return ConfirmSpec(
        title="Run this command?",
        details=command,
        voice_prompt="I want to run a terminal command. Please check it in the dialog.",
        risk=Risk.DANGEROUS,
    )


@tool(
    "run_command",
    "Run a terminal command and return its output. Always confirmed by the user; prefer dedicated tools.",
    params({
        "command": {"type": "string"},
        "timeout_s": {"type": "integer", "minimum": 5, "maximum": 300},
    }, ["command"]),
    risk=Risk.DANGEROUS,
    confirm=_confirm_shell,
    available=lambda s: s.agent.allow_shell,
    group="shell",
    timeout_s=320,
)
def run_command(ctx: ToolContext, command: str, timeout_s: int = 60) -> str:
    blocked = check_command_allowed(command)  # re-check (defence in depth)
    if blocked:
        raise ToolError(f"Blocked by safety rules ({blocked}).")
    try:
        proc = run(shell_argv(command), timeout=timeout_s, cwd=str(Path.home()))
    except Exception as exc:
        raise ToolError(f"Command failed to run: {exc}") from exc
    out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
    return f"exit code {proc.returncode}\n{out.strip() or '(no output)'}"
