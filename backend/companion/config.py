"""Persistent, validated user settings.

Settings live in a JSON file in the OS-specific config directory
(``%APPDATA%\\DeskPaws``, ``~/Library/Application Support/DeskPaws``,
``~/.config/DeskPaws``). Updates are partial ("patches"), deep-merged, validated
with pydantic and written atomically. Listeners are notified with the old and new
settings so subsystems (voice, Ollama URL, ...) can react.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from platformdirs import user_config_dir, user_data_dir, user_log_dir
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import APP_NAME

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
class Paths:
    """All filesystem locations used by the backend (overridable via env vars)."""

    def __init__(self, base: Optional[Path] = None) -> None:
        if base is not None:
            config_dir = data_dir = log_dir = Path(base)
        else:
            config_dir = Path(os.environ.get("DESKPAWS_CONFIG_DIR") or user_config_dir(APP_NAME, appauthor=False))
            data_dir = Path(os.environ.get("DESKPAWS_DATA_DIR") or user_data_dir(APP_NAME, appauthor=False))
            log_dir = Path(os.environ.get("DESKPAWS_LOG_DIR") or user_log_dir(APP_NAME, appauthor=False))
        self.config_dir = config_dir
        self.data_dir = data_dir
        self.log_dir = log_dir
        self.models_dir = data_dir / "models"
        self.settings_file = config_dir / "settings.json"
        self.secrets_fallback_file = config_dir / "secrets.json"
        self.calendar_file = data_dir / "calendar.ics"
        self.audit_log = log_dir / "audit.log"
        self.backend_log = log_dir / "backend.log"
        self.tmp_dir = data_dir / "tmp"

    def ensure(self) -> "Paths":
        for d in (self.config_dir, self.data_dir, self.log_dir, self.models_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self


# --------------------------------------------------------------------------- #
# Settings schema
# --------------------------------------------------------------------------- #
class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class PetSettings(_Model):
    walk_speed: float = Field(55.0, ge=10, le=300, description="Walking speed in px/s")
    scale: float = Field(1.0, ge=0.5, le=2.0)
    sleep_after_idle_min: float = Field(5.0, ge=0.5, le=240)
    roam: bool = True
    walk_on_windows: bool = True


class VoiceSettings(_Model):
    enabled: bool = True
    wake_word_enabled: bool = True
    wake_engine: Literal["vosk", "openwakeword", "porcupine"] = "vosk"
    wake_sensitivity: float = Field(0.5, ge=0.0, le=1.0)
    stt_model: Literal["tiny", "base", "small"] = "base"
    stt_device: Literal["auto", "cpu", "cuda"] = "auto"
    tts_engine: Literal["piper", "kokoro"] = "piper"
    # Optional overrides of the Piper voice per persona (e.g. "en_US-lessac-medium").
    piper_voice_adam: str = ""
    piper_voice_eva: str = ""
    speech_rate: float = Field(1.0, ge=0.5, le=2.0)
    input_device: Optional[str] = None
    output_device: Optional[str] = None
    follow_up_seconds: float = Field(4.0, ge=0.0, le=15.0)
    speak_typed_replies: bool = False
    chime: bool = True


class EmailSettings(_Model):
    imap_host: str = ""
    imap_port: int = Field(993, ge=1, le=65535)
    imap_security: Literal["ssl", "starttls"] = "ssl"
    smtp_host: str = ""
    smtp_port: int = Field(465, ge=1, le=65535)
    smtp_security: Literal["ssl", "starttls"] = "ssl"
    username: str = ""
    from_address: str = ""
    display_name: str = ""
    drafts_folder: str = ""  # empty → auto-detect via IMAP SPECIAL-USE

    @property
    def imap_configured(self) -> bool:
        return bool(self.imap_host and self.username)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.username)


class CalendarSettings(_Model):
    backend: Literal["local", "caldav"] = "local"
    caldav_url: str = ""
    username: str = ""
    calendar_name: str = ""
    open_in_native_app: bool = False  # also hand new events to the OS calendar app (.ics import)


class ModelSettings(_Model):
    ollama_url: str = "http://127.0.0.1:11434"
    chat_model: str = ""      # resolved by the model manager on first launch
    vision_model: str = ""
    num_ctx: int = Field(8192, ge=2048, le=32768)
    temperature: float = Field(0.4, ge=0.0, le=1.5)
    reasoning: bool = False   # allow "thinking" on qwen3-style models (slower)
    vision_max_side: int = Field(1024, ge=448, le=2048)
    low_memory_mode: Optional[bool] = None  # None → auto (RAM < 12 GB)


class AgentSettings(_Model):
    online_enabled: bool = False
    allow_shell: bool = False
    confirm_timeout_s: int = Field(60, ge=10, le=300)
    search_engine: Literal["duckduckgo", "startpage", "google", "bing"] = "duckduckgo"
    searxng_url: str = ""   # optional self-hosted SearXNG for agent web search
    max_tool_steps: int = Field(6, ge=1, le=12)


class Settings(_Model):
    version: int = 1
    language: Literal["en", "nl"] = "en"
    animal: Literal["dog", "cat"] = "dog"
    persona: Literal["adam", "eva"] = "eva"
    wake_switches_avatar: bool = True
    user_name: str = ""
    first_run_done: bool = False
    autostart: bool = False
    pet: PetSettings = Field(default_factory=PetSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    calendar: CalendarSettings = Field(default_factory=CalendarSettings)
    models: ModelSettings = Field(default_factory=ModelSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)


SettingsListener = Callable[[Settings, Settings], None]


def deep_merge(base: dict, patch: dict) -> dict:
    """Return a new dict where ``patch`` is recursively merged into ``base``."""
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def changed_sections(old: Settings, new: Settings) -> set[str]:
    """Top-level keys whose value differs between two settings objects."""
    a, b = old.model_dump(), new.model_dump()
    return {k for k in b if a.get(k) != b.get(k)}


class SettingsStore:
    """Thread-safe settings holder with atomic JSON persistence."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._listeners: list[SettingsListener] = []
        self._settings = self._load()

    # -- persistence ------------------------------------------------------- #
    def _load(self) -> Settings:
        if not self._path.exists():
            return Settings()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return Settings.model_validate(data)
        except (OSError, ValueError, ValidationError) as exc:
            backup = self._path.with_suffix(".corrupt.json")
            log.error("Settings file unreadable (%s); backing up to %s and using defaults", exc, backup)
            try:
                self._path.replace(backup)
            except OSError:
                pass
            return Settings()

    def _save(self, settings: Settings) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(settings.model_dump(), indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    # -- API --------------------------------------------------------------- #
    def get(self) -> Settings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def update(self, patch: dict[str, Any]) -> Settings:
        """Deep-merge ``patch`` into the settings, validate, persist and notify."""
        with self._lock:
            old = self._settings
            merged = deep_merge(old.model_dump(), patch)
            new = Settings.model_validate(merged)  # raises ValidationError on bad input
            self._settings = new
            self._save(new)
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(old, new)
            except Exception:  # a broken listener must never break settings updates
                log.exception("Settings listener failed")
        return new.model_copy(deep=True)

    def save(self) -> None:
        with self._lock:
            self._save(self._settings)

    def subscribe(self, listener: SettingsListener) -> None:
        self._listeners.append(listener)
