"""Screen & webcam capture with layered fallbacks.

Screen:  mss (Windows / macOS / X11) → native CLI tools (grim, gnome-screenshot,
         spectacle, scrot, ImageMagick, screencapture) → Electron
         ``desktopCapturer`` via UI RPC (works on Wayland through the portal).
Webcam:  OpenCV (optional dependency) → Electron ``getUserMedia`` via UI RPC.

The overlay window uses ``setContentProtection(true)`` so the pet itself does not
appear in screenshots on Windows/macOS.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import tempfile
import time
from pathlib import Path
from typing import Optional

from PIL import Image

from ..platform_utils import IS_LINUX, IS_MAC, is_wayland, run, which

log = logging.getLogger(__name__)


class CaptureError(RuntimeError):
    pass


def encode_image(img: Image.Image, max_side: int = 1024, quality: int = 85) -> str:
    """Downscale (keeps aspect) and JPEG-encode to base64 for Ollama."""
    img = img.convert("RGB")
    scale = max_side / max(img.size)
    if scale < 1:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def decode_data_url(data_url: str) -> Image.Image:
    if "," in data_url:
        data_url = data_url.split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(data_url))).convert("RGB")


def _is_blank(img: Image.Image) -> bool:
    extrema = img.convert("L").resize((64, 64)).getextrema()
    return extrema[1] - extrema[0] < 3  # uniformly black/white → capture was blocked


class CaptureService:
    def __init__(self, hub, window_rect_getter=None) -> None:
        self.hub = hub
        self._window_rect_getter = window_rect_getter

    encode = staticmethod(encode_image)

    # -- screen ---------------------------------------------------------------- #
    def _grab_mss(self) -> Image.Image:
        import mss

        with mss.mss() as sct:
            monitors = sct.monitors[1:] or sct.monitors
            mon = monitors[0]
            rect = self._window_rect_getter() if self._window_rect_getter else None
            if rect:
                cx, cy = rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2
                for m in monitors:
                    if m["left"] <= cx < m["left"] + m["width"] and m["top"] <= cy < m["top"] + m["height"]:
                        mon = m
                        break
            shot = sct.grab(mon)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def _grab_cli(self) -> Image.Image:
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "shot.png")
            candidates: list[list[str]] = []
            if IS_MAC:
                candidates.append(["screencapture", "-x", "-t", "png", path])
            if IS_LINUX:
                candidates += [
                    ["grim", path],
                    ["gnome-screenshot", "-f", path],
                    ["spectacle", "-b", "-n", "-f", "-o", path],
                    ["scrot", "-o", path],
                    ["import", "-window", "root", path],
                ]
            for argv in candidates:
                if not which(argv[0]):
                    continue
                try:
                    proc = run(argv, timeout=15)
                except Exception as exc:
                    log.debug("%s failed: %s", argv[0], exc)
                    continue
                if proc.returncode == 0 and Path(path).exists() and Path(path).stat().st_size > 0:
                    img = Image.open(path)
                    img.load()
                    return img.convert("RGB")
        raise CaptureError("No working screenshot tool")

    async def _grab_ui(self) -> Image.Image:
        result = await self.hub.request_ui("capture_screen", {}, timeout=30)
        if not result or not isinstance(result, dict) or not result.get("dataUrl"):
            raise CaptureError((result or {}).get("error") if isinstance(result, dict) else "UI capture failed")
        return decode_data_url(result["dataUrl"])

    async def screen(self) -> Image.Image:
        errors = []
        strategies = []
        if not is_wayland():
            strategies.append(("mss", lambda: asyncio.to_thread(self._grab_mss)))
        strategies.append(("cli", lambda: asyncio.to_thread(self._grab_cli)))
        strategies.append(("electron", self._grab_ui))
        for name, fn in strategies:
            try:
                started = time.monotonic()
                img = await fn()
                if _is_blank(img):
                    raise CaptureError("blank image (missing screen-recording permission?)")
                log.debug("Screen captured via %s in %.0f ms", name, (time.monotonic() - started) * 1000)
                return img
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        hint = " On macOS allow Screen Recording for DeskPaws in System Settings → Privacy & Security." if IS_MAC else ""
        raise CaptureError("Could not capture the screen (" + "; ".join(errors) + ")." + hint)

    # -- webcam ---------------------------------------------------------------- #
    @staticmethod
    def _grab_cv2(device: int = 0) -> Image.Image:
        import cv2  # optional dependency

        cap = cv2.VideoCapture(device)
        try:
            if not cap.isOpened():
                raise CaptureError("Webcam not available")
            frame = None
            for _ in range(8):  # let auto-exposure settle
                ok, frame = cap.read()
                if not ok:
                    frame = None
            if frame is None:
                raise CaptureError("Webcam returned no frame")
            return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        finally:
            cap.release()

    async def webcam(self, device: int = 0) -> Image.Image:
        errors = []
        try:
            return await asyncio.to_thread(self._grab_cv2, device)
        except ImportError:
            errors.append("opencv not installed")
        except Exception as exc:
            errors.append(f"opencv: {exc}")
        try:
            result = await self.hub.request_ui("capture_webcam", {}, timeout=30)
            if isinstance(result, dict) and result.get("dataUrl"):
                return decode_data_url(result["dataUrl"])
            errors.append(f"electron: {(result or {}).get('error', 'no image') if isinstance(result, dict) else 'no image'}")
        except Exception as exc:
            errors.append(f"electron: {exc}")
        raise CaptureError("Could not use the webcam (" + "; ".join(errors) + ").")
