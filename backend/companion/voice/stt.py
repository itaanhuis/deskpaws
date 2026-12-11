"""Offline speech-to-text with faster-whisper (CTranslate2, int8 on CPU)."""

from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Optional

import numpy as np

from .audio_io import int16_to_float

log = logging.getLogger(__name__)

# Whisper's classic hallucinations on silence / noise.
_HALLUCINATIONS = re.compile(
    r"^(thanks? (you )?for watching|thank you\.?|subtitles? by.*|ondertiteld door.*|ondertiteling.*|"
    r"bedankt voor het kijken.*|you|bye\.?|\.+|amara\.org.*)$",
    re.IGNORECASE,
)

_WAKE_PREFIX = re.compile(
    r"^\s*(?:(?:hey|hi|hallo|hoi|ok(?:ay)?|oké)[\s,]+)?(?:adam|adem|aden|edam|eva|ava|eve|evah|iva|eefa)\b[\s,.!?:;-]*",
    re.IGNORECASE,
)

STOP_PHRASES = re.compile(
    r"^\s*(stop|cancel|never ?mind|be quiet|shut up|nothing|that's all|thanks?,? that'?s all|"
    r"laat maar|stop maar|niks|niets|dat was het|hou op)\s*[.!]*\s*$",
    re.IGNORECASE,
)


def strip_wake_word(text: str) -> str:
    return _WAKE_PREFIX.sub("", text or "", count=1).strip()


def is_meaningful(text: str) -> bool:
    t = re.sub(r"[^\w]", "", text or "")
    return len(t) >= 2


def is_stop_command(text: str) -> bool:
    return bool(STOP_PHRASES.match(text or ""))


def resolve_device(pref: str) -> tuple[str, str]:
    if pref in ("auto", "cuda"):
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                return "cuda", "float16"
        except Exception:
            pass
        if pref == "cuda":
            log.warning("CUDA requested for Whisper but unavailable; using CPU")
    return "cpu", "int8"


class SpeechToText:
    def __init__(self, model_dir: Path, model_size: str, device_pref: str = "auto", language: Optional[str] = None) -> None:
        self.model_dir = model_dir
        self.model_size = model_size
        self.device_pref = device_pref
        self.language = language
        self._model = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            from faster_whisper import WhisperModel

            device, compute_type = resolve_device(self.device_pref)
            if not (self.model_dir / "model.bin").exists():
                # one-time download into our own models folder (offline afterwards)
                from faster_whisper.utils import download_model

                log.info("Whisper %s not found locally – downloading once", self.model_size)
                download_model(self.model_size, output_dir=str(self.model_dir))
            log.info("Loading Whisper %s on %s (%s)", self.model_size, device, compute_type)
            self._model = WhisperModel(
                str(self.model_dir),
                device=device,
                compute_type=compute_type,
                cpu_threads=max(1, min(4, (os.cpu_count() or 2) - 1)),
            )

    def transcribe(self, audio: np.ndarray) -> str:
        """int16 16 kHz mono → text ('' when nothing intelligible was said)."""
        self.load()
        samples = int16_to_float(audio) if audio.dtype == np.int16 else audio.astype(np.float32)
        with self._lock:
            segments, _info = self._model.transcribe(
                samples,
                language=self.language,
                beam_size=1,
                best_of=1,
                temperature=0.0,
                condition_on_previous_text=False,
                vad_filter=False,
                without_timestamps=True,
                initial_prompt="Adam, Eva.",
            )
            parts = []
            for seg in segments:
                if seg.no_speech_prob > 0.6 and seg.avg_logprob < -0.8:
                    continue
                parts.append(seg.text.strip())
        text = " ".join(p for p in parts if p).strip()
        if _HALLUCINATIONS.match(text):
            return ""
        return text
