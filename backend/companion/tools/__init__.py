"""Tool registry for the agent.

A tool is a Python function plus a JSON schema that is exported to Ollama's
``tools`` parameter. The registry centralises the guardrails so no individual tool
can forget them:

1. availability filtering (offline mode, shell disabled, mail not configured…)
2. argument validation / coercion (small models often send "5" for 5)
3. mandatory confirmation for ``Risk.CONFIRM`` / ``Risk.DANGEROUS`` tools
4. timeouts, error capture, output truncation and the audit log
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional, Union

from ..config import Settings
from ..platform_utils import truncate
from ..safety import AuditLog, ConfirmationBroker, ConfirmSpec, Risk

log = logging.getLogger(__name__)

MAX_RESULT_CHARS = 6000


class ToolError(Exception):
    """Expected, user-presentable tool failure."""


@dataclass
class ToolResult:
    ok: bool
    content: str
    direct: bool = False   # content was already streamed to the user as the final reply
    summary: str = ""


@dataclass
class ToolContext:
    settings: Settings
    services: Any                      # companion.services.Services (avoid import cycle)
    source: str = "text"               # "text" | "voice" | "ui"
    on_reply_delta: Optional[Callable[[str], None]] = None


ConfirmBuilder = Callable[[dict, ToolContext], Union[ConfirmSpec, Awaitable[ConfirmSpec]]]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., Any]
    risk: Risk = Risk.SAFE
    group: str = "general"
    requires_online: bool = False
    confirm: Optional[ConfirmBuilder] = None
    available: Optional[Callable[[Settings], bool]] = None
    timeout_s: float = 120.0
    direct: bool = False  # may stream its answer straight to the user (vision)

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


def params(properties: Optional[dict] = None, required: Optional[list[str]] = None) -> dict:
    return {"type": "object", "properties": properties or {}, "required": required or []}


# --------------------------------------------------------------------------- #
# Argument coercion
# --------------------------------------------------------------------------- #
def _coerce_value(value: Any, spec: dict, name: str) -> Any:
    typ = spec.get("type")
    if value is None:
        return None
    try:
        if typ == "integer":
            if isinstance(value, bool):
                raise ValueError
            value = int(float(value))
        elif typ == "number":
            value = float(value)
        elif typ == "boolean":
            if isinstance(value, str):
                value = value.strip().lower() in ("true", "1", "yes", "y", "on")
            else:
                value = bool(value)
        elif typ == "string":
            if not isinstance(value, str):
                value = str(value)
        elif typ == "array":
            if isinstance(value, str):
                value = [v.strip() for v in value.split(",") if v.strip()]
            elif not isinstance(value, list):
                value = [value]
    except (TypeError, ValueError):
        raise ToolError(f"Argument '{name}' must be of type {typ}") from None
    if "enum" in spec and value not in spec["enum"]:
        raise ToolError(f"Argument '{name}' must be one of {spec['enum']}")
    if typ in ("integer", "number"):
        if "minimum" in spec and value < spec["minimum"]:
            value = spec["minimum"]
        if "maximum" in spec and value > spec["maximum"]:
            value = spec["maximum"]
    return value


def coerce_args(schema: dict, args: dict) -> dict:
    props = schema.get("properties", {})
    out: dict = {}
    for key, value in (args or {}).items():
        if key not in props:
            continue  # silently drop hallucinated arguments
        coerced = _coerce_value(value, props[key], key)
        if coerced is not None and not (isinstance(coerced, str) and coerced == "" and key in schema.get("required", [])):
            out[key] = coerced
    missing = [r for r in schema.get("required", []) if r not in out]
    if missing:
        raise ToolError(f"Missing required argument(s): {', '.join(missing)}")
    return out


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.broker: Optional[ConfirmationBroker] = None
        self.audit: Optional[AuditLog] = None

    def add(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool {tool.name}")
        self._tools[tool.name] = tool
        return tool

    def tool(self, name: str, description: str, parameters: Optional[dict] = None, **kwargs: Any) -> Callable:
        def decorator(func: Callable) -> Callable:
            self.add(Tool(name=name, description=description, parameters=parameters or params(), func=func, **kwargs))
            return func
        return decorator

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def enabled(self, settings: Settings) -> list[Tool]:
        out = []
        for t in self._tools.values():
            if t.requires_online and not settings.agent.online_enabled:
                continue
            if t.available is not None and not t.available(settings):
                continue
            out.append(t)
        return out

    def schemas(self, settings: Settings) -> list[dict]:
        return [t.schema() for t in self.enabled(settings)]

    def names(self, settings: Settings) -> set[str]:
        return {t.name for t in self.enabled(settings)}

    async def execute(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        audit = self.audit
        if tool is None or tool not in self.enabled(ctx.settings):
            if tool is not None and tool.requires_online and not ctx.settings.agent.online_enabled:
                return ToolResult(False, "Online actions are disabled (offline mode). Tell the user they can enable 'Online mode' in settings.")
            return ToolResult(False, f"Error: unknown or unavailable tool '{name}'.")

        try:
            clean = coerce_args(tool.parameters, args if isinstance(args, dict) else {})
        except ToolError as exc:
            return ToolResult(False, f"Error: {exc}")

        decision = "auto"
        if tool.risk > Risk.SAFE:
            if tool.confirm is None or self.broker is None:
                return ToolResult(False, "Error: this action requires confirmation but no confirmation channel is configured.")
            try:
                spec = tool.confirm(clean, ctx)
                if inspect.isawaitable(spec):
                    spec = await spec
            except ToolError as exc:
                if audit:
                    audit.write(name, clean, tool.risk, "invalid", False, ctx.source, str(exc))
                return ToolResult(False, f"Error: {exc}")
            spec.risk = max(spec.risk, tool.risk)
            spec.tool, spec.args = name, clean
            approved = await self.broker.confirm(spec, ctx.source)
            decision = "approved" if approved else "declined"
            if not approved:
                if audit:
                    audit.write(name, clean, tool.risk, decision, None, ctx.source)
                return ToolResult(False, "The user declined this action (or did not answer). Do not retry it; acknowledge briefly.", summary="declined")

        try:
            if inspect.iscoroutinefunction(tool.func):
                raw = await asyncio.wait_for(tool.func(ctx, **clean), timeout=tool.timeout_s)
            else:
                raw = await asyncio.wait_for(asyncio.to_thread(tool.func, ctx, **clean), timeout=tool.timeout_s)
            result = raw if isinstance(raw, ToolResult) else ToolResult(True, str(raw))
        except ToolError as exc:
            result = ToolResult(False, f"Error: {exc}")
        except asyncio.TimeoutError:
            result = ToolResult(False, f"Error: '{name}' timed out after {tool.timeout_s:.0f}s.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # unexpected bug in a tool → report, keep the agent alive
            log.exception("Tool %s crashed", name)
            result = ToolResult(False, f"Error: {type(exc).__name__}: {exc}")

        result.content = truncate(result.content, MAX_RESULT_CHARS)
        if not result.summary:
            result.summary = result.content.splitlines()[0][:160] if result.content else ""
        if audit:
            audit.write(name, clean, tool.risk, decision, result.ok, ctx.source, "" if result.ok else result.content)
        return result


# Default, process-wide registry populated by the built-in tool modules.
REGISTRY = ToolRegistry()
tool = REGISTRY.tool


def load_builtin_tools() -> ToolRegistry:
    """Import all tool modules (they register themselves on import)."""
    from . import apps, browser, calendar_tool, email_tool, shell, system_info, system_updates, vision_tools, web  # noqa: F401
    return REGISTRY
