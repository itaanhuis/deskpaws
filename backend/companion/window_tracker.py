"""Active-window tracking so the pet can hop onto and walk along title bars.

Uses the optional ``pywinctl`` package (Windows / macOS / X11). Geometry is sent
to the overlay as ``active_window`` events. On Wayland or without the package
this silently stays disabled and the pet walks on the taskbar/dock edge only.

Coordinates: on Windows the process is made per-monitor DPI aware so rectangles are
physical pixels (like X11); macOS reports points. The overlay converts both to DIP
(divide by the display scale factor on Windows/Linux).
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from .platform_utils import IS_WINDOWS, is_wayland

log = logging.getLogger(__name__)

OWN_TITLES = ("deskpaws",)


def _make_dpi_aware() -> None:
    """Per-monitor DPI awareness → GetWindowRect returns real (physical) pixels."""
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception as exc:  # pragma: no cover - Windows only
        log.debug("Could not set DPI awareness: %s", exc)


class WindowTracker:
    def __init__(self, hub, interval: float = 0.7) -> None:
        self.hub = hub
        self.interval = interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last: Optional[dict] = None
        self.available = False
        self.error = ""

    def start(self) -> None:
        if is_wayland():
            self.error = "Wayland does not expose other windows' positions"
            return
        try:
            import pywinctl  # noqa: F401
        except Exception as exc:
            self.error = f"pywinctl not installed ({exc.__class__.__name__})"
            return
        if IS_WINDOWS:
            _make_dpi_aware()
        self.available = True
        self._thread = threading.Thread(target=self._run, name="window-tracker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def current(self) -> Optional[dict]:
        return self._last

    def _run(self) -> None:
        import pywinctl

        failures = 0
        while not self._stop.wait(self.interval):
            try:
                win = pywinctl.getActiveWindow()
                rect = None
                if win is not None:
                    title = (win.title or "").lower()
                    if not any(t in title for t in OWN_TITLES) and not getattr(win, "isMinimized", False):
                        rect = {"x": int(win.left), "y": int(win.top), "w": int(win.width), "h": int(win.height),
                                "maximized": bool(getattr(win, "isMaximized", False))}
                if rect != self._last:
                    self._last = rect
                    self.hub.emit("active_window", rect=rect)
                failures = 0
            except Exception as exc:
                failures += 1
                if failures == 5:
                    log.warning("Active-window tracking failing (%s); backing off", exc)
                if failures > 5:
                    self._stop.wait(5)
