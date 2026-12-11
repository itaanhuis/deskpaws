"""Model policy & lifecycle on top of Ollama.

* Lightweight-first defaults so the companion never overloads a low/mid-spec PC:
  chat ``qwen2.5:3b`` (or ``qwen3:4b`` when it is *already* installed),
  vision ``qwen3-vl:2b``.
* Chat models are strictly capped between 3B and 10B parameters and must support
  tool calling; vision models must report the ``vision`` capability.
* One-click pulls with progress events, Ollama auto-start, low-memory mode
  (vision model is unloaded right after use).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import psutil

from .config import SettingsStore
from .hub import Hub
from .ollama_client import OllamaClient, OllamaError, OllamaUnavailable
from .platform_utils import IS_LINUX, IS_MAC, IS_WINDOWS, popen_detached, which

log = logging.getLogger(__name__)

CHAT_MIN_B = 3.0
CHAT_MAX_B = 10.0
VISION_MAX_B = 10.0

DEFAULT_CHAT = "qwen2.5:3b"
PREFERRED_CHAT_IF_INSTALLED = "qwen3:4b"
DEFAULT_VISION = "qwen3-vl:2b"

MODEL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._\-/]*(:[a-z0-9._\-]+)?$", re.IGNORECASE)


@dataclass(frozen=True)
class CatalogModel:
    name: str
    kind: str          # "chat" | "vision"
    params_b: float
    download_gb: float
    min_ram_gb: float
    note: str


CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel("qwen2.5:3b", "chat", 3.1, 1.9, 4, "Default – lightest model with reliable tool calling"),
    CatalogModel("qwen3:4b", "chat", 4.0, 2.5, 6, "Smarter reasoning; used automatically if already installed"),
    CatalogModel("qwen2.5:7b", "chat", 7.6, 4.7, 10, "Best quality; needs ~10 GB RAM"),
    CatalogModel("qwen3-vl:2b", "vision", 2.1, 1.9, 4, "Default vision model (screen + webcam)"),
    CatalogModel("qwen2.5vl:3b", "vision", 3.8, 3.2, 6, "More accurate vision, slower"),
)
CATALOG_BY_NAME = {m.name: m for m in CATALOG}


def normalize_name(name: str) -> str:
    name = name.strip()
    return name if ":" in name else f"{name}:latest"


def parse_param_size(value: Optional[str]) -> Optional[float]:
    """'3.1B' → 3.1, '494.03M' → 0.494, '7B' → 7.0; None if unknown."""
    if not value:
        return None
    m = re.match(r"^\s*([\d.]+)\s*([KMBT]?)\s*$", str(value).upper())
    if not m:
        return None
    number = float(m.group(1))
    scale = {"K": 1e-6, "M": 1e-3, "B": 1.0, "T": 1e3, "": 1e-9}[m.group(2)]
    return number * scale


def total_ram_gb() -> float:
    return psutil.virtual_memory().total / (1024 ** 3)


def choose_default_chat(installed: set[str], ram_gb: float) -> str:
    if PREFERRED_CHAT_IF_INSTALLED in installed and ram_gb >= CATALOG_BY_NAME[PREFERRED_CHAT_IF_INSTALLED].min_ram_gb:
        return PREFERRED_CHAT_IF_INSTALLED
    return DEFAULT_CHAT


def choose_default_vision(installed: set[str]) -> str:
    if DEFAULT_VISION in installed:
        return DEFAULT_VISION
    # Avoid a second download if the alternative is already there.
    if "qwen2.5vl:3b" in installed:
        return "qwen2.5vl:3b"
    return DEFAULT_VISION


class ModelManager:
    def __init__(self, ollama: OllamaClient, store: SettingsStore, hub: Hub) -> None:
        self.ollama = ollama
        self.store = store
        self.hub = hub
        self._installed: dict[str, dict] = {}
        self._show_cache: dict[str, dict] = {}
        self._pulls: dict[str, dict] = {}
        self._running = False
        self._version: Optional[str] = None
        self._lock = asyncio.Lock()

    # -- info ----------------------------------------------------------------- #
    @property
    def installed_names(self) -> set[str]:
        return set(self._installed)

    def is_installed(self, name: str) -> bool:
        return normalize_name(name) in self._installed

    def low_memory(self) -> bool:
        setting = self.store.get().models.low_memory_mode
        return setting if setting is not None else total_ram_gb() < 12

    def chat_model(self) -> str:
        return self.store.get().models.chat_model or DEFAULT_CHAT

    def vision_model(self) -> str:
        return self.store.get().models.vision_model or DEFAULT_VISION

    async def details(self, model: str) -> dict:
        key = normalize_name(model)
        if key not in self._show_cache:
            self._show_cache[key] = await self.ollama.show(model)
        return self._show_cache[key]

    async def capabilities(self, model: str) -> set[str]:
        try:
            return set((await self.details(model)).get("capabilities") or [])
        except OllamaError:
            return set()

    async def think_flag(self, model: str) -> Optional[bool]:
        """Value for the chat ``think`` parameter (None → don't send it)."""
        caps = await self.capabilities(model)
        if "thinking" not in caps:
            return None
        return bool(self.store.get().models.reasoning)

    # -- refresh -------------------------------------------------------------- #
    async def refresh(self) -> dict:
        async with self._lock:
            self._version = await self.ollama.version()
            self._running = self._version is not None
            if self._running:
                try:
                    models = await self.ollama.list_models()
                    self._installed = {normalize_name(m.get("name") or m.get("model", "")): m for m in models}
                except OllamaError as exc:
                    log.warning("Listing Ollama models failed: %s", exc)
            else:
                self._installed = {}
            await self._ensure_selection()
        status = self.status()
        await self.hub.broadcast("models_status", **status)
        return status

    async def _ensure_selection(self) -> None:
        """First launch: pick the lightest sensible models and persist them."""
        s = self.store.get().models
        patch: dict = {}
        if not s.chat_model:
            patch["chat_model"] = choose_default_chat(self.installed_names, total_ram_gb())
        if not s.vision_model:
            patch["vision_model"] = choose_default_vision(self.installed_names)
        # Only persist once Ollama answered, so already-installed models are seen.
        if patch and self._running:
            self.store.update({"models": patch})
            log.info("Selected default models: %s", patch)

    def status(self) -> dict:
        chat, vision = self.chat_model(), self.vision_model()
        missing = [m for m in (chat, vision) if not self.is_installed(m)]
        ram = round(total_ram_gb(), 1)
        catalog = []
        for m in CATALOG:
            entry = asdict(m)
            entry["installed"] = self.is_installed(m.name)
            entry["fits_ram"] = ram >= m.min_ram_gb
            catalog.append(entry)
        installed = []
        for name, meta in sorted(self._installed.items()):
            details = meta.get("details") or {}
            installed.append({
                "name": name,
                "size_gb": round((meta.get("size") or 0) / 1e9, 2),
                "parameter_size": details.get("parameter_size"),
                "family": details.get("family"),
            })
        return {
            "ollama_running": self._running,
            "ollama_version": self._version,
            "ollama_url": self.ollama.base_url,
            "chat_model": chat,
            "vision_model": vision,
            "missing": missing,
            "installed": installed,
            "catalog": catalog,
            "ram_gb": ram,
            "low_memory": self.low_memory(),
            "pulls": dict(self._pulls),
            "limits": {"chat_min_b": CHAT_MIN_B, "chat_max_b": CHAT_MAX_B, "vision_max_b": VISION_MAX_B},
        }

    # -- validation ------------------------------------------------------------ #
    async def validate(self, kind: str, model: str) -> tuple[bool, str]:
        if kind not in ("chat", "vision"):
            return False, "kind must be 'chat' or 'vision'"
        if not MODEL_NAME_RE.match(model):
            return False, "Invalid model name"
        cat = CATALOG_BY_NAME.get(model)
        if cat is not None:
            return (cat.kind == kind, "" if cat.kind == kind else f"{model} is a {cat.kind} model")
        if not self.is_installed(model):
            return False, "Model is not installed – pull it first (only catalog models can be pulled from the UI)"
        try:
            info = await self.details(model)
        except OllamaError as exc:
            return False, str(exc)
        params = parse_param_size((info.get("details") or {}).get("parameter_size"))
        caps = set(info.get("capabilities") or [])
        if kind == "chat":
            if params is None or not (CHAT_MIN_B <= params <= CHAT_MAX_B):
                return False, f"Chat models must be between {CHAT_MIN_B:g}B and {CHAT_MAX_B:g}B parameters (got {params or '?'}B)"
            if caps and "tools" not in caps:
                return False, "This model does not support tool calling"
        else:
            if params is not None and params > VISION_MAX_B:
                return False, f"Vision models are capped at {VISION_MAX_B:g}B parameters"
            if caps and "vision" not in caps:
                return False, "This model has no vision capability"
        return True, ""

    async def set_model(self, kind: str, model: str) -> dict:
        model = model.strip()
        ok, reason = await self.validate(kind, model)
        if not ok:
            raise ValueError(reason)
        self.store.update({"models": {f"{kind}_model": model}})
        return await self.refresh()

    # -- pulling ---------------------------------------------------------------- #
    def can_pull(self, model: str) -> bool:
        return model in CATALOG_BY_NAME

    async def pull(self, model: str) -> None:
        if not self.can_pull(model):
            raise ValueError("Only models from the curated catalog can be pulled from the app")
        if model in self._pulls and self._pulls[model].get("status") not in ("error", "success"):
            return  # already pulling
        self._pulls[model] = {"status": "starting", "percent": 0}
        last_pct = -1.0
        try:
            async for ev in self.ollama.pull(model):
                total, done = ev.get("total") or 0, ev.get("completed") or 0
                pct = round(100.0 * done / total, 1) if total else last_pct if last_pct >= 0 else 0
                status = ev.get("status", "")
                if pct != last_pct or status != self._pulls[model].get("status"):
                    last_pct = pct
                    self._pulls[model] = {"status": status, "percent": pct, "completed": done, "total": total}
                    await self.hub.broadcast("model_pull_progress", model=model, **self._pulls[model])
            self._pulls[model] = {"status": "success", "percent": 100}
            self._show_cache.pop(normalize_name(model), None)
            await self.hub.broadcast("model_pull_progress", model=model, **self._pulls[model])
            self.hub.notify(f"Model {model} is ready.")
        except OllamaError as exc:
            hint = " (your Ollama may be too old for this model – please update Ollama)" if "manifest" in str(exc).lower() or "412" in str(exc) else ""
            self._pulls[model] = {"status": "error", "percent": 0, "error": str(exc) + hint}
            await self.hub.broadcast("model_pull_progress", model=model, **self._pulls[model])
            self.hub.notify(f"Pulling {model} failed: {exc}{hint}", level="error")
        finally:
            await self.refresh()

    async def pull_missing(self) -> None:
        for model in self.status()["missing"]:
            if self.can_pull(model):
                await self.pull(model)

    # -- resource management ---------------------------------------------------- #
    def vision_keep_alive(self):
        return 0 if self.low_memory() else "5m"

    def chat_keep_alive(self):
        return "10m" if self.low_memory() else "30m"

    # -- Ollama process ---------------------------------------------------------- #
    @staticmethod
    def _find_ollama_binary() -> Optional[str]:
        found = which("ollama")
        if found:
            return found
        candidates: list[Path] = []
        if IS_WINDOWS:
            local = os.environ.get("LOCALAPPDATA", "")
            candidates += [Path(local) / "Programs" / "Ollama" / "ollama.exe"]
        elif IS_MAC:
            candidates += [Path("/Applications/Ollama.app/Contents/Resources/ollama"), Path("/usr/local/bin/ollama")]
        else:
            candidates += [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]
        return next((str(p) for p in candidates if p.exists()), None)

    async def try_start_ollama(self) -> dict:
        if await self.ollama.version():
            return await self.refresh()
        started = False
        try:
            if IS_MAC and Path("/Applications/Ollama.app").exists():
                popen_detached(["open", "-a", "Ollama"])
                started = True
            elif IS_WINDOWS:
                app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
                if app.exists():
                    popen_detached([str(app)])
                    started = True
            if not started:
                binary = self._find_ollama_binary()
                if binary:
                    popen_detached([binary, "serve"])
                    started = True
        except OSError as exc:
            log.warning("Starting Ollama failed: %s", exc)
        if not started:
            raise RuntimeError("Ollama is not installed. Get it from https://ollama.com/download")
        for _ in range(30):
            await asyncio.sleep(0.5)
            if await self.ollama.version():
                break
        return await self.refresh()

    @staticmethod
    def install_hint() -> str:
        if IS_WINDOWS:
            return "Install Ollama: winget install Ollama.Ollama  (or https://ollama.com/download)"
        if IS_MAC:
            return "Install Ollama: brew install ollama  (or download the app from https://ollama.com/download)"
        if IS_LINUX:
            return "Install Ollama: curl -fsSL https://ollama.com/install.sh | sh"
        return "Install Ollama from https://ollama.com/download"
