"""Voice-activity detection and utterance endpointing.

``EnergyVAD`` adapts to the room's noise floor and needs no extra dependency.
If ``webrtcvad`` is installed it is combined with the energy gate for better
robustness against keyboard clicks and fans.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from typing import Iterable, Optional, Protocol

import numpy as np

from .audio_io import FRAME_SAMPLES, FRAME_SECONDS, SAMPLE_RATE

log = logging.getLogger(__name__)


class VAD(Protocol):
    def is_speech(self, frame: np.ndarray) -> bool: ...
    def reset(self) -> None: ...


def frame_dbfs(frame: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) / 32768.0
    return 20.0 * np.log10(rms + 1e-9)


class EnergyVAD:
    ABS_FLOOR_DB = -52.0

    def __init__(self, sensitivity: float = 0.5) -> None:
        # higher sensitivity → smaller margin above the noise floor
        self.margin_db = 14.0 - 8.0 * float(np.clip(sensitivity, 0.0, 1.0))
        self.noise_db: Optional[float] = None

    def reset(self) -> None:
        pass  # keep the learned noise floor across utterances

    def is_speech(self, frame: np.ndarray) -> bool:
        db = frame_dbfs(frame)
        if self.noise_db is None:
            self.noise_db = min(db, -45.0)
        speech = db > max(self.noise_db + self.margin_db, self.ABS_FLOOR_DB)
        if speech:
            self.noise_db += 0.002 * (db - self.noise_db)  # creep up very slowly in loud rooms
        else:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        return speech


class WebRtcVAD:
    def __init__(self, sensitivity: float = 0.5) -> None:
        import webrtcvad  # optional

        self.vad = webrtcvad.Vad(2 if sensitivity >= 0.4 else 3)
        self.energy = EnergyVAD(sensitivity)

    def reset(self) -> None:
        self.energy.reset()

    def is_speech(self, frame: np.ndarray) -> bool:
        loud = self.energy.is_speech(frame)
        sub = 320  # 20 ms
        voiced = sum(self.vad.is_speech(frame[i:i + sub].tobytes(), SAMPLE_RATE) for i in range(0, FRAME_SAMPLES, sub))
        return loud and voiced >= 2


def make_vad(sensitivity: float = 0.5) -> VAD:
    try:
        return WebRtcVAD(sensitivity)
    except Exception:
        return EnergyVAD(sensitivity)


class FrameSource(Protocol):
    def read(self, timeout: float = 0.5) -> Optional[np.ndarray]: ...


def record_utterance(
    mic: FrameSource,
    vad: VAD,
    *,
    start_timeout: float = 5.0,
    max_seconds: float = 12.0,
    end_silence: float = 0.8,
    min_speech: float = 0.24,
    preroll_frames: int = 4,
    cancel: Optional[threading.Event] = None,
    initial_frames: Iterable[np.ndarray] = (),
) -> Optional[np.ndarray]:
    """Record one utterance: wait for speech, stop after trailing silence.

    Returns int16 audio at 16 kHz, or None if nobody spoke / cancelled.
    """
    preroll: collections.deque = collections.deque(maxlen=preroll_frames)
    frames: list[np.ndarray] = []
    started = False
    speech_run = 0
    speech_frames = 0
    silence = 0
    waited_frames = 0
    t0 = time.monotonic()
    pending = list(initial_frames)

    while True:
        if cancel is not None and cancel.is_set():
            return None
        frame = pending.pop(0) if pending else mic.read(timeout=0.3)
        if frame is None:
            if not started and time.monotonic() - t0 > start_timeout + 1.0:
                return None
            continue
        speech = vad.is_speech(frame)
        if not started:
            preroll.append(frame)
            waited_frames += 1
            speech_run = speech_run + 1 if speech else 0
            if speech_run >= 2:
                started = True
                frames.extend(preroll)
                speech_frames = speech_run
            elif waited_frames * FRAME_SECONDS > start_timeout:
                return None
            continue
        frames.append(frame)
        if speech:
            speech_frames += 1
            silence = 0
        else:
            silence += 1
        if silence * FRAME_SECONDS >= end_silence or len(frames) * FRAME_SECONDS >= max_seconds:
            break

    if speech_frames * FRAME_SECONDS < min_speech:
        return None
    return np.concatenate(frames)
