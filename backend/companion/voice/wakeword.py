"""Offline wake-word engines for "Adam" and "Eva".

* ``VoskWakeEngine`` (default) — a grammar-restricted Kaldi recogniser that only
  knows ``["adam", "eva", "[unk]"]``. Works out of the box with the 40 MB small
  model, no training. An energy gate means the recogniser only runs while
  someone is talking, so idle CPU use is close to zero.
* ``OpenWakeWordEngine`` — neural detector; drop custom ``adam.onnx`` /
  ``eva.onnx`` models (trained with openWakeWord's notebook) into the
  ``wakeword`` model folder.
* ``PorcupineEngine`` — Picovoice Porcupine with ``adam.ppn`` / ``eva.ppn``
  keyword files from the Picovoice console + a free AccessKey.

Every engine consumes 80 ms / 16 kHz int16 frames and returns ``"adam"``,
``"eva"`` or ``None``.
"""

from __future__ import annotations

import collections
import json
import logging
from pathlib import Path
from typing import Optional, Protocol

import numpy as np

from ..config import Paths, Settings
from .assets import vosk_model_path, wakeword_dir
from .vad import EnergyVAD

log = logging.getLogger(__name__)

PERSONAS = ("adam", "eva")


class WakeEngine(Protocol):
    name: str
    def process(self, frame: np.ndarray) -> Optional[str]: ...
    def reset(self) -> None: ...


def required_partial_hits(sensitivity: float) -> int:
    if sensitivity >= 0.7:
        return 1
    if sensitivity >= 0.35:
        return 2
    return 3


def match_wake_word(text: str, max_position: int = 1) -> Optional[str]:
    """Return the persona if a wake word appears at the start of ``text``.

    Requiring the word near the start ("Eva, …" / "hey Eva …") avoids triggering
    on sentences that merely mention the name ("I told Adam that…").
    """
    tokens = [t for t in text.lower().split() if t]
    for i, tok in enumerate(tokens[: max_position + 1]):
        if tok in PERSONAS:
            return tok
    return None


class VoskWakeEngine:
    name = "vosk"
    SILENCE_RESET_FRAMES = 12  # ~1 s of silence ends a speech segment

    def __init__(self, model_path: Path, sensitivity: float = 0.5) -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        if not model_path.exists():
            raise FileNotFoundError(f"Vosk model not found at {model_path}")
        self._model = Model(str(model_path))
        self._rec = KaldiRecognizer(self._model, 16000, json.dumps([*PERSONAS, "[unk]"]))
        self._gate = EnergyVAD(min(1.0, sensitivity + 0.2))
        self._needed = required_partial_hits(sensitivity)
        self._preroll: collections.deque = collections.deque(maxlen=4)
        self._active = False
        self._silence = 0
        self._hits = 0
        self._last_word: Optional[str] = None

    def reset(self) -> None:
        self._rec.Reset()
        self._preroll.clear()
        self._active = False
        self._silence = 0
        self._hits = 0
        self._last_word = None

    def process(self, frame: np.ndarray) -> Optional[str]:
        speech = self._gate.is_speech(frame)
        if not self._active:
            self._preroll.append(frame)
            if not speech:
                return None
            self._active = True
            self._silence = 0
            frames = list(self._preroll)
            self._preroll.clear()
        else:
            frames = [frame]
            self._silence = 0 if speech else self._silence + 1
            if self._silence > self.SILENCE_RESET_FRAMES:
                hit = self._feed_final()
                self.reset()
                return hit
        for f in frames:
            hit = self._feed(f)
            if hit:
                self.reset()
                return hit
        return None

    def _feed(self, frame: np.ndarray) -> Optional[str]:
        if self._rec.AcceptWaveform(frame.tobytes()):
            text = json.loads(self._rec.Result()).get("text", "")
            self._hits, self._last_word = 0, None
            return match_wake_word(text)
        partial = json.loads(self._rec.PartialResult()).get("partial", "")
        word = match_wake_word(partial)
        if word is None:
            self._hits, self._last_word = 0, None
            return None
        self._hits = self._hits + 1 if word == self._last_word else 1
        self._last_word = word
        return word if self._hits >= self._needed else None

    def _feed_final(self) -> Optional[str]:
        return match_wake_word(json.loads(self._rec.FinalResult()).get("text", ""))


class OpenWakeWordEngine:
    name = "openwakeword"

    def __init__(self, model_files: dict[str, Path], sensitivity: float = 0.5) -> None:
        import openwakeword.utils
        from openwakeword.model import Model

        try:  # feature extractor models (melspectrogram / embedding) – one-time download
            openwakeword.utils.download_models(model_names=["__none__"])
        except Exception as exc:
            log.debug("openWakeWord feature model download skipped: %s", exc)
        framework = "onnx" if all(p.suffix == ".onnx" for p in model_files.values()) else "tflite"
        self._model = Model(wakeword_models=[str(p) for p in model_files.values()], inference_framework=framework)
        self._key_to_persona = {Path(p).stem: persona for persona, p in model_files.items()}
        self.threshold = 0.8 - 0.5 * sensitivity

    def reset(self) -> None:
        self._model.reset()

    def process(self, frame: np.ndarray) -> Optional[str]:
        scores = self._model.predict(frame)
        for key, score in scores.items():
            if score >= self.threshold:
                persona = self._key_to_persona.get(key) or next((p for p in PERSONAS if p in key.lower()), None)
                if persona:
                    self.reset()
                    return persona
        return None


class PorcupineEngine:
    name = "porcupine"

    def __init__(self, access_key: str, keyword_files: dict[str, Path], sensitivity: float = 0.5) -> None:
        import pvporcupine

        self._personas = list(keyword_files)
        self._porcupine = pvporcupine.create(
            access_key=access_key,
            keyword_paths=[str(p) for p in keyword_files.values()],
            sensitivities=[float(sensitivity)] * len(keyword_files),
        )
        self._frame_len = self._porcupine.frame_length
        self._buf = np.zeros(0, dtype=np.int16)

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.int16)

    def process(self, frame: np.ndarray) -> Optional[str]:
        self._buf = np.concatenate([self._buf, frame])
        hit = None
        while len(self._buf) >= self._frame_len:
            chunk, self._buf = self._buf[: self._frame_len], self._buf[self._frame_len:]
            idx = self._porcupine.process(chunk.tolist())
            if idx >= 0 and hit is None:
                hit = self._personas[idx]
        return hit


def _persona_files(directory: Path, suffixes: tuple[str, ...]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if directory.is_dir():
        for persona in PERSONAS:
            for p in sorted(directory.iterdir()):
                if p.suffix in suffixes and persona in p.stem.lower():
                    found[persona] = p
                    break
    return found


def create_wake_engine(settings: Settings, paths: Paths, secrets) -> tuple[Optional[WakeEngine], str]:
    """Build the configured engine, falling back to Vosk. Returns (engine, status)."""
    v = settings.voice
    errors: list[str] = []
    if v.wake_engine == "openwakeword":
        files = _persona_files(wakeword_dir(paths), (".onnx", ".tflite"))
        if files:
            try:
                return OpenWakeWordEngine(files, v.wake_sensitivity), f"openWakeWord ({', '.join(files)})"
            except Exception as exc:
                errors.append(f"openWakeWord: {exc}")
        else:
            errors.append(f"openWakeWord: no adam/eva models in {wakeword_dir(paths)}")
    elif v.wake_engine == "porcupine":
        files = _persona_files(wakeword_dir(paths), (".ppn",))
        key = secrets.get("porcupine_access_key") if secrets else None
        if files and key:
            try:
                return PorcupineEngine(key, files, v.wake_sensitivity), f"Porcupine ({', '.join(files)})"
            except Exception as exc:
                errors.append(f"Porcupine: {exc}")
        else:
            errors.append("Porcupine: AccessKey or .ppn keyword files missing")
    try:
        engine = VoskWakeEngine(vosk_model_path(paths, settings.language), v.wake_sensitivity)
        status = "Vosk keyword spotter"
        if errors:
            status += " (fallback: " + "; ".join(errors) + ")"
        return engine, status
    except Exception as exc:
        errors.append(f"Vosk: {exc}")
    return None, "Wake word unavailable – " + "; ".join(errors)
