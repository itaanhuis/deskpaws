"""Service container: builds and wires every backend subsystem."""

from __future__ import annotations

import asyncio
import logging
import platform
import sys
from typing import Any

from . import __version__
from .agent import Agent
from .config import Paths, Settings, SettingsStore, changed_sections
from .hub import ActivityTracker, Hub
from .jobs import Job, JobManager
from .model_manager import ModelManager
from .ollama_client import OllamaClient
from .platform_utils import is_wayland, os_display_name, os_family
from .safety import AuditLog, ConfirmationBroker
from .secret_store import SecretStore
from .tools import load_builtin_tools
from .vision.capture import CaptureService
from .voice.assets import AssetManager
from .voice.pipeline import VoicePipeline
from .window_tracker import WindowTracker

log = logging.getLogger(__name__)


class Services:
    def __init__(self, paths: Paths, token: str, enable_voice: bool = True, ollama_transport: Any = None) -> None:
        self.paths = paths.ensure()
        self.token = token
        self.enable_voice = enable_voice
        self.store = SettingsStore(paths.settings_file)
        self.secrets = SecretStore(paths.secrets_fallback_file)
        self.hub = Hub()
        self.activity = ActivityTracker(self._on_state)
        self.ollama = OllamaClient(self.store.get().models.ollama_url, transport=ollama_transport)
        self.models = ModelManager(self.ollama, self.store, self.hub)
        self.window_tracker = WindowTracker(self.hub)
        self.capture = CaptureService(self.hub, lambda: self.window_tracker.current)
        self.jobs = JobManager(self.hub, self._on_job_finished)
        self.assets = AssetManager(paths, self.store, self.hub)
        self.voice = VoicePipeline(self)
        self.safety = ConfirmationBroker(self.hub, self.store, lambda: self.voice)
        self.registry = load_builtin_tools()
        self.registry.broker = self.safety
        self.registry.audit = AuditLog(paths.audit_log)
        self.agent = Agent(self)
        self._bg: set[asyncio.Task] = set()
        self.store.subscribe(self._on_settings_changed)

    # -- background task helper -------------------------------------------------- #
    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        task.add_done_callback(self._log_task_error)
        return task

    @staticmethod
    def _log_task_error(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.error("Background task failed: %s", task.exception(), exc_info=task.exception())

    # -- callbacks ---------------------------------------------------------------- #
    def _on_state(self, state: str, detail: str) -> None:
        self.hub.emit("state", state=state, detail=detail)

    def _on_job_finished(self, job: Job) -> None:
        nl = self.store.get().language == "nl"
        if job.status == "success":
            text = f"{job.name} zijn klaar." if nl else f"{job.name} finished successfully."
            level = "info"
        else:
            failed = ", ".join(job.failed_steps) or job.status
            text = (f"{job.name} zijn niet gelukt ({failed})." if nl else f"{job.name} did not finish cleanly ({failed}).")
            level = "error"
        self.hub.notify(text, level=level)
        self.voice.speak(text)

    def _on_settings_changed(self, old: Settings, new: Settings) -> None:
        self.hub.emit("settings", settings=new.model_dump())
        changed = changed_sections(old, new)
        loop = self.hub.loop
        if old.models.ollama_url != new.models.ollama_url and loop is not None:
            async def _switch() -> None:
                await self.ollama.set_base_url(new.models.ollama_url)
                await self.models.refresh()
            asyncio.run_coroutine_threadsafe(_switch(), loop)
        if self.enable_voice and ({"voice", "language"} & changed):
            self.voice.restart_async()
        if {"voice", "language"} & changed:
            self.hub.emit("assets_status", **self.assets.status())

    # -- lifecycle ---------------------------------------------------------------- #
    async def startup(self) -> None:
        self.hub.bind_loop(asyncio.get_running_loop())
        await self.models.refresh()
        self.window_tracker.start()
        if self.enable_voice:
            await asyncio.to_thread(self.voice.start)
        self.spawn(self._periodic_model_refresh())
        log.info("DeskPaws backend %s ready", __version__)

    async def _periodic_model_refresh(self) -> None:
        """Re-check Ollama periodically so the UI notices when it is started/stopped."""
        while True:
            await asyncio.sleep(20)
            was_running = self.models.status()["ollama_running"]
            version = await self.ollama.version()
            if (version is not None) != was_running:
                await self.models.refresh()

    async def shutdown(self) -> None:
        self.window_tracker.stop()
        await asyncio.to_thread(self.voice.stop)
        for task in list(self._bg):
            task.cancel()
        await self.ollama.close()

    # -- snapshot for newly connected UIs ---------------------------------------- #
    def snapshot(self) -> dict[str, Any]:
        state, detail = self.activity.state
        return {
            "version": __version__,
            "platform": {"family": os_family(), "name": os_display_name(), "python": sys.version.split()[0],
                         "machine": platform.machine(), "wayland": is_wayland()},
            "settings": self.store.get().model_dump(),
            "state": state,
            "state_detail": detail,
            "models": self.models.status(),
            "voice": dict(self.voice.status),
            "assets": self.assets.status(),
            "secrets": self.secrets.status(),
            "secrets_backend": self.secrets.backend_name,
            "history": self.agent.ui_history(),
            "jobs": self.jobs.list(),
            "active_window": self.window_tracker.current,
            "window_tracking": {"available": self.window_tracker.available, "error": self.window_tracker.error},
            "tools": [{"name": t.name, "group": t.group, "risk": t.risk.name.lower(), "online": t.requires_online}
                      for t in self.registry.enabled(self.store.get())],
            "busy": self.agent.busy(),
        }
