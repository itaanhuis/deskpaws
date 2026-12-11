"""Offline text-to-speech for the two personas.

* Piper (default): fast on any CPU, English + Dutch voices.
* Kokoro (optional): higher-quality English — "am_adam" for Adam, "af_bella" for Eva.

``TTSWorker`` pipelines synthesis and playback (the next sentence is synthesised
while the current one plays), mutes the microphone while speaking and emits the
lip-sync envelope + "speaking" activity for the overlay.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from ..config import Paths, Settings
from .assets import KOKORO_VOICES, kokoro_paths, piper_voice_key, piper_voice_path
from .audio_io import Speaker, compute_envelope

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Text cleanup
# --------------------------------------------------------------------------- #
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF‍️]+")


def clean_for_speech(text: str) -> str:
    t = text or ""
    t = re.sub(r"```.*?```", " I've put the code in the chat. ", t, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", "the link", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)
    t = re.sub(r"(\*\*|__|\*|_|~~)(.+?)\1", r"\2", t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


# --------------------------------------------------------------------------- #
# Engines
# --------------------------------------------------------------------------- #
class PiperEngine:
    name = "piper"

    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self._voices: dict[str, object] = {}
        self._lock = threading.Lock()

    def _voice(self, key: str):
        with self._lock:
            if key not in self._voices:
                try:
                    from piper_tts import PiperVoice  # piper-tts >= 1.4
                except ImportError:
                    from piper import PiperVoice  # older releases
                path = piper_voice_path(self.paths, key)
                if not path.exists():
                    raise FileNotFoundError(f"Piper voice {key} not downloaded (Settings → Voice → Download)")
                self._voices[key] = PiperVoice.load(str(path))
            return self._voices[key]

    def synthesize(self, text: str, settings: Settings, persona: str) -> tuple[np.ndarray, int]:
        voice = self._voice(piper_voice_key(settings, persona))
        length_scale = 1.0 / settings.voice.speech_rate
        if hasattr(voice, "synthesize_stream_raw"):  # piper-tts 1.2 API
            raw = b"".join(voice.synthesize_stream_raw(text, length_scale=length_scale))
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            return audio, int(voice.config.sample_rate)
        try:
            from piper_tts import SynthesisConfig
        except ImportError:
            from piper import SynthesisConfig
        chunks = list(voice.synthesize(text, syn_config=SynthesisConfig(length_scale=length_scale)))
        if not chunks:
            return np.zeros(0, dtype=np.float32), 22050
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        return audio, int(chunks[0].sample_rate)


class KokoroEngine:
    name = "kokoro"

    def __init__(self, paths: Paths) -> None:
        from kokoro_onnx import Kokoro  # optional dependency

        model, voices = kokoro_paths(paths)
        if not (model.exists() and voices.exists()):
            raise FileNotFoundError("Kokoro model files not downloaded")
        self._kokoro = Kokoro(str(model), str(voices))

    def synthesize(self, text: str, settings: Settings, persona: str) -> tuple[np.ndarray, int]:
        lang = "en-us"
        samples, rate = self._kokoro.create(text, voice=KOKORO_VOICES[persona], speed=settings.voice.speech_rate, lang=lang)
        return np.asarray(samples, dtype=np.float32), int(rate)


class TTSRouter:
    """Chooses Kokoro or Piper per request (Kokoro is English-only)."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self.piper = PiperEngine(paths)
        self._kokoro: Optional[KokoroEngine] = None
        self._kokoro_error: Optional[str] = None

    def _get_kokoro(self) -> Optional[KokoroEngine]:
        if self._kokoro is None and self._kokoro_error is None:
            try:
                self._kokoro = KokoroEngine(self.paths)
            except Exception as exc:
                self._kokoro_error = str(exc)
                log.warning("Kokoro unavailable, using Piper: %s", exc)
        return self._kokoro

    def synthesize(self, text: str, settings: Settings, persona: str) -> tuple[np.ndarray, int]:
        if settings.voice.tts_engine == "kokoro" and settings.language == "en":
            engine = self._get_kokoro()
            if engine is not None:
                return engine.synthesize(text, settings, persona)
        return self.piper.synthesize(text, settings, persona)


# --------------------------------------------------------------------------- #
# Worker
# --------------------------------------------------------------------------- #
@dataclass
class _Item:
    text: str
    persona: Optional[str]
    done: Optional[threading.Event]
    is_chime: bool = False


class TTSWorker:
    """Two-stage pipeline: synth thread → audio queue → playback thread."""

    def __init__(self, router: TTSRouter, speaker: Speaker, settings_getter: Callable[[], Settings],
                 hub, activity, mic=None) -> None:
        self.router = router
        self.speaker = speaker
        self.settings = settings_getter
        self.hub = hub
        self.activity = activity
        self.mic = mic
        self._text_q: "queue.Queue[Optional[_Item]]" = queue.Queue()
        self._audio_q: "queue.Queue[Optional[tuple[_Item, np.ndarray, int]]]" = queue.Queue(maxsize=3)
        self._outstanding = 0
        self._cond = threading.Condition()
        self._generation = 0
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._synth_loop, name="tts-synth", daemon=True),
            threading.Thread(target=self._play_loop, name="tts-play", daemon=True),
        ]
        for t in self._threads:
            t.start()

    # -- public ---------------------------------------------------------------- #
    def say(self, text: str, persona: Optional[str] = None, wait: bool = False, timeout: Optional[float] = None) -> bool:
        cleaned = clean_for_speech(text)
        if not cleaned:
            return True
        done = threading.Event() if wait else None
        with self._cond:
            self._outstanding += 1
        self._text_q.put(_Item(cleaned, persona, done))
        if done is not None:
            return done.wait(timeout)
        return True

    def chime(self) -> None:
        with self._cond:
            self._outstanding += 1
        self._text_q.put(_Item("", None, None, is_chime=True))

    def busy(self) -> bool:
        with self._cond:
            return self._outstanding > 0

    def wait_idle(self, timeout: Optional[float] = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while self._outstanding > 0:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._cond.wait(remaining if remaining is not None else 0.5)
        return True

    def stop_all(self) -> None:
        """Interrupt speech and drop everything queued."""
        self._generation += 1
        for q in (self._text_q, self._audio_q):
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    it = item if isinstance(item, _Item) else item[0]
                    self._finish(it)
        self.speaker.stop()

    def shutdown(self) -> None:
        self._stop.set()
        self.stop_all()
        self._text_q.put(None)

    # -- internals ------------------------------------------------------------- #
    def _finish(self, item: _Item) -> None:
        if item.done is not None:
            item.done.set()
        with self._cond:
            self._outstanding = max(0, self._outstanding - 1)
            if self._outstanding == 0:
                self._cond.notify_all()
                idle = True
            else:
                idle = False
        if idle and self.mic is not None:
            # small tail so the room echo of our own voice is not recorded
            time.sleep(0.25)
            if not self.busy():
                self.mic.clear()
                self.mic.muted.clear()

    def _synth_loop(self) -> None:
        from .audio_io import make_chime

        while not self._stop.is_set():
            item = self._text_q.get()
            if item is None:
                break
            gen = self._generation
            try:
                if item.is_chime:
                    audio, rate = make_chime(), 22050
                else:
                    settings = self.settings()
                    persona = item.persona or settings.persona
                    audio, rate = self.router.synthesize(item.text, settings, persona)
            except Exception as exc:
                log.error("TTS failed: %s", exc)
                self.hub.emit("notify", level="error", text=f"Speech synthesis failed: {exc}")
                self._finish(item)
                continue
            if gen != self._generation:
                self._finish(item)
                continue
            self._audio_q.put((item, audio, rate))

    def _play_loop(self) -> None:
        while not self._stop.is_set():
            entry = self._audio_q.get()
            if entry is None:
                break
            item, audio, rate = entry
            if len(audio) == 0:
                self._finish(item)
                continue
            token = None
            try:
                if not item.is_chime:
                    if self.mic is not None:
                        self.mic.muted.set()
                    token = self.activity.begin("speaking", item.text[:80])
                    envelope = compute_envelope(audio, rate, 40)

                    def on_start(env=envelope, text=item.text, n=len(audio), r=rate):
                        self.hub.emit("lipsync", envelope=env, frame_ms=40, duration_ms=int(1000 * n / r), text=text)
                else:
                    on_start = None
                self.speaker.play(audio, rate, on_start=on_start)
            except Exception as exc:
                log.error("Audio playback failed: %s", exc)
                self.hub.emit("notify", level="error", text=f"Audio playback failed: {exc}")
            finally:
                if token is not None:
                    self.activity.end(token)
                    self.hub.emit("lipsync", envelope=[], frame_ms=40, duration_ms=0, text="")
                self._finish(item)
