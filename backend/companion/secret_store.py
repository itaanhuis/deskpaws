"""Credential storage backed by the OS keychain.

Uses ``keyring`` (Windows Credential Manager, macOS Keychain, Secret Service /
KWallet on Linux). On headless Linux systems without a keyring daemon we fall back
to a ``secrets.json`` file restricted to the current user (chmod 600) and log a
warning — the UI shows which backend is in use.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

from . import APP_NAME

log = logging.getLogger(__name__)

ALLOWED_KEYS = frozenset({"email_password", "caldav_password", "porcupine_access_key"})


class SecretStore:
    def __init__(self, fallback_file: Path) -> None:
        self._fallback_file = fallback_file
        self._lock = threading.Lock()
        self._keyring = self._probe_keyring()

    @staticmethod
    def _probe_keyring():
        try:
            import keyring
            from keyring.backends import fail

            backend = keyring.get_keyring()
            if isinstance(backend, fail.Keyring):
                return None
            # The "chainer" backend can be empty on minimal systems.
            if getattr(backend, "backends", None) == []:
                return None
            return keyring
        except Exception as exc:  # pragma: no cover - depends on host
            log.warning("OS keyring unavailable (%s); using restricted fallback file", exc)
            return None

    @property
    def backend_name(self) -> str:
        if self._keyring is None:
            return f"file ({self._fallback_file})"
        return type(self._keyring.get_keyring()).__name__

    # -- fallback file ------------------------------------------------------ #
    def _read_file(self) -> dict:
        try:
            return json.loads(self._fallback_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_file(self, data: dict) -> None:
        self._fallback_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._fallback_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self._fallback_file)
        try:
            os.chmod(self._fallback_file, 0o600)
        except OSError:
            pass

    # -- API ---------------------------------------------------------------- #
    def set(self, key: str, value: str) -> None:
        if key not in ALLOWED_KEYS:
            raise KeyError(f"Unknown secret key: {key}")
        with self._lock:
            if self._keyring is not None:
                try:
                    if value:
                        self._keyring.set_password(APP_NAME, key, value)
                    else:
                        try:
                            self._keyring.delete_password(APP_NAME, key)
                        except Exception:
                            pass
                    return
                except Exception as exc:
                    log.warning("Keyring write failed (%s); using fallback file", exc)
            data = self._read_file()
            if value:
                data[key] = value
            else:
                data.pop(key, None)
            self._write_file(data)

    def get(self, key: str) -> Optional[str]:
        if key not in ALLOWED_KEYS:
            raise KeyError(f"Unknown secret key: {key}")
        with self._lock:
            if self._keyring is not None:
                try:
                    value = self._keyring.get_password(APP_NAME, key)
                    if value:
                        return value
                except Exception as exc:
                    log.warning("Keyring read failed (%s)", exc)
            return self._read_file().get(key) or None

    def status(self) -> dict[str, bool]:
        return {k: bool(self.get(k)) for k in sorted(ALLOWED_KEYS)}
