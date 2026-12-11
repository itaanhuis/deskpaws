"""Offline voice assets: where they live, whether they are installed, and a
one-time downloader (with progress events and zip-slip-safe extraction).

After these downloads DeskPaws needs no network at all.

    python -m companion.voice.assets --defaults      # CLI usage
"""

from __future__ import annotations

import argparse
import logging
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx

from ..config import Paths, Settings

log = logging.getLogger(__name__)

# Default Piper voices per (language, persona). Override in Settings → Voice.
PIPER_DEFAULT_VOICES = {
    ("en", "adam"): "en_US-ryan-medium",
    ("en", "eva"): "en_US-amy-medium",
    ("nl", "adam"): "nl_BE-rdh-medium",
    ("nl", "eva"): "nl_BE-nathalie-medium",
}
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

VOSK_MODELS = {"en": ("vosk-model-small-en-us-0.15", 40), "nl": ("vosk-model-small-nl-0.22", 39)}
VOSK_BASE = "https://alphacephei.com/vosk/models"

KOKORO_FILES = {
    "kokoro-v1.0.int8.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
KOKORO_VOICES = {"adam": "am_adam", "eva": "af_bella"}

WHISPER_SIZES_MB = {"tiny": 75, "base": 145, "small": 485}


# --------------------------------------------------------------------------- #
# Locations
# --------------------------------------------------------------------------- #
def piper_voice_key(settings: Settings, persona: str) -> str:
    override = getattr(settings.voice, f"piper_voice_{persona}", "")
    return override or PIPER_DEFAULT_VOICES.get((settings.language, persona)) or PIPER_DEFAULT_VOICES[("en", persona)]


def piper_voice_urls(key: str) -> tuple[str, str]:
    """'en_US-ryan-medium' → URLs of the .onnx and .onnx.json files."""
    lang_code, name, quality = key.split("-", 2)
    family = lang_code.split("_")[0]
    base = f"{PIPER_BASE}/{family}/{lang_code}/{name}/{quality}/{key}.onnx"
    return base, base + ".json"


def piper_voice_path(paths: Paths, key: str) -> Path:
    return paths.models_dir / "piper" / f"{key}.onnx"


def vosk_model_path(paths: Paths, language: str) -> Path:
    name, _ = VOSK_MODELS.get(language, VOSK_MODELS["en"])
    return paths.models_dir / "vosk" / name


def whisper_model_path(paths: Paths, size: str) -> Path:
    return paths.models_dir / "whisper" / size


def kokoro_paths(paths: Paths) -> tuple[Path, Path]:
    d = paths.models_dir / "kokoro"
    return d / "kokoro-v1.0.int8.onnx", d / "voices-v1.0.bin"


def wakeword_dir(paths: Paths) -> Path:
    return paths.models_dir / "wakeword"


def _whisper_installed(p: Path) -> bool:
    return (p / "model.bin").exists() and (p / "config.json").exists()


@dataclass
class AssetInfo:
    id: str
    label: str
    size_mb: int
    installed: bool
    required: bool

    def public(self) -> dict:
        return self.__dict__.copy()


class AssetManager:
    def __init__(self, paths: Paths, store, hub) -> None:
        self.paths = paths
        self.store = store
        self.hub = hub
        self._lock = threading.Lock()
        self.downloading: Optional[str] = None

    # -- status ------------------------------------------------------------ #
    def assets(self) -> list[AssetInfo]:
        s: Settings = self.store.get()
        v = s.voice
        out = [
            AssetInfo(f"whisper:{v.stt_model}", f"Speech recognition (Whisper {v.stt_model})",
                      WHISPER_SIZES_MB[v.stt_model], _whisper_installed(whisper_model_path(self.paths, v.stt_model)), True),
            AssetInfo(f"vosk:{s.language}", f"Wake word 'Adam' / 'Eva' (Vosk {s.language})", VOSK_MODELS.get(s.language, VOSK_MODELS["en"])[1],
                      (vosk_model_path(self.paths, s.language) / "am").exists() or (vosk_model_path(self.paths, s.language) / "conf").exists(),
                      v.wake_engine == "vosk"),
        ]
        for persona in ("adam", "eva"):
            key = piper_voice_key(s, persona)
            out.append(AssetInfo(f"piper:{key}", f"{persona.title()} voice (Piper {key})", 63,
                                 piper_voice_path(self.paths, key).exists(), v.tts_engine == "piper" or s.language != "en"))
        k_model, k_voices = kokoro_paths(self.paths)
        out.append(AssetInfo("kokoro", "Kokoro HQ English voices (optional)", 115,
                             k_model.exists() and k_voices.exists(), v.tts_engine == "kokoro"))
        return out

    def status(self) -> dict:
        assets = [a.public() for a in self.assets()]
        return {
            "assets": assets,
            "missing_required": [a["id"] for a in assets if a["required"] and not a["installed"]],
            "downloading": self.downloading,
        }

    # -- downloading --------------------------------------------------------- #
    def _progress(self, asset_id: str, done: int, total: int, stage: str = "downloading") -> None:
        pct = round(100 * done / total, 1) if total else None
        self.hub.emit("asset_progress", id=asset_id, stage=stage, percent=pct, done=done, total=total)

    def _download_file(self, url: str, dest: Path, asset_id: str) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        last = 0.0
        with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30.0, read=120.0)) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length") or 0)
            done = 0
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes(1 << 16):
                    fh.write(chunk)
                    done += len(chunk)
                    if time.monotonic() - last > 0.4:
                        last = time.monotonic()
                        self._progress(asset_id, done, total)
        tmp.replace(dest)

    @staticmethod
    def safe_extract(zip_path: Path, dest: Path) -> None:
        """Extract a zip refusing absolute paths and '..' traversal (zip-slip)."""
        dest = dest.resolve()
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                target = (dest / member.filename).resolve()
                if dest != target and dest not in target.parents:
                    raise ValueError(f"Unsafe path in archive: {member.filename}")
            zf.extractall(dest)

    def _install(self, asset_id: str) -> None:
        kind, _, arg = asset_id.partition(":")
        if kind == "whisper":
            from faster_whisper.utils import download_model

            self._progress(asset_id, 0, 0, "downloading")
            download_model(arg, output_dir=str(whisper_model_path(self.paths, arg)))
        elif kind == "vosk":
            name, _ = VOSK_MODELS.get(arg, VOSK_MODELS["en"])
            root = self.paths.models_dir / "vosk"
            zip_path = root / f"{name}.zip"
            self._download_file(f"{VOSK_BASE}/{name}.zip", zip_path, asset_id)
            self._progress(asset_id, 1, 1, "extracting")
            self.safe_extract(zip_path, root)
            zip_path.unlink(missing_ok=True)
        elif kind == "piper":
            onnx_url, json_url = piper_voice_urls(arg)
            dest = piper_voice_path(self.paths, arg)
            self._download_file(json_url, dest.with_suffix(".onnx.json"), asset_id)
            self._download_file(onnx_url, dest, asset_id)
        elif kind == "kokoro":
            model, voices = kokoro_paths(self.paths)
            for name, url in KOKORO_FILES.items():
                target = model if name.endswith(".onnx") else voices
                if not target.exists():
                    self._download_file(url, target, asset_id)
        else:
            raise ValueError(f"Unknown asset {asset_id}")

    def download(self, ids: list[str], on_done: Optional[Callable[[], None]] = None) -> None:
        """Blocking download of the given asset ids (run it in a thread)."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("A download is already running")
        try:
            for asset_id in ids:
                self.downloading = asset_id
                try:
                    self._install(asset_id)
                    self._progress(asset_id, 1, 1, "done")
                except Exception as exc:
                    log.exception("Asset %s failed", asset_id)
                    self.hub.emit("asset_progress", id=asset_id, stage="error", error=str(exc))
                    self.hub.notify(f"Download of {asset_id} failed: {exc}", level="error")
        finally:
            self.downloading = None
            self._lock.release()
            self.hub.emit("assets_status", **self.status())
            if on_done:
                on_done()

    def remove(self, asset_id: str) -> None:
        kind, _, arg = asset_id.partition(":")
        target = {
            "whisper": lambda: whisper_model_path(self.paths, arg),
            "vosk": lambda: vosk_model_path(self.paths, arg),
            "piper": lambda: piper_voice_path(self.paths, arg),
            "kokoro": lambda: kokoro_paths(self.paths)[0].parent,
        }[kind]()
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)
            Path(str(target) + ".json").unlink(missing_ok=True)


def main() -> None:  # pragma: no cover - CLI helper
    from ..config import SettingsStore

    class _NullHub:
        def emit(self, event, **data):
            if data.get("stage") in ("done", "error", "extracting"):
                print(f"  {data.get('id')}: {data.get('stage')} {data.get('error', '')}")

        def notify(self, text, level="info"):
            print(f"[{level}] {text}")

    parser = argparse.ArgumentParser(description="Download DeskPaws offline voice assets")
    parser.add_argument("--defaults", action="store_true", help="download everything required by current settings")
    parser.add_argument("--all", action="store_true", help="also download optional assets (Kokoro)")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    paths = Paths().ensure()
    mgr = AssetManager(paths, SettingsStore(paths.settings_file), _NullHub())
    if args.list or not (args.defaults or args.all or args.ids):
        for a in mgr.assets():
            print(f"{'✔' if a.installed else '✘'} {a.id:32} {a.size_mb:4d} MB  {'required' if a.required else 'optional'}  {a.label}")
        return
    ids = args.ids or [a.id for a in mgr.assets() if not a.installed and (a.required or args.all)]
    print("Downloading:", ", ".join(ids) or "nothing (all installed)")
    mgr.download(ids)


if __name__ == "__main__":  # pragma: no cover
    main()
