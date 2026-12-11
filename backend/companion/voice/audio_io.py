"""Microphone input and speaker output (PortAudio via ``sounddevice``).

* ``MicStream`` delivers 16 kHz mono int16 frames of 80 ms (1280 samples — the
  frame size openWakeWord expects) through a thread-safe queue, resampling if the
  device does not support 16 kHz natively. It can be muted while the companion is
  talking (half-duplex) so it never wakes itself up.
* ``Speaker`` plays float32 audio, can be interrupted, and reports a loudness
  envelope used by the UI for lip-sync.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Callable, Optional

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


def _sd():
    import sounddevice as sd  # raises OSError when the PortAudio library is missing

    return sd


def resample(x: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Linear-interpolation resampler (good enough for speech, no SciPy needed)."""
    if src_rate == dst_rate or len(x) == 0:
        return x.astype(np.float32, copy=False)
    n_out = max(1, int(round(len(x) * dst_rate / src_rate)))
    t_out = np.linspace(0, len(x) - 1, n_out, dtype=np.float64)
    return np.interp(t_out, np.arange(len(x)), x.astype(np.float32)).astype(np.float32)


def int16_to_float(x: np.ndarray) -> np.ndarray:
    return x.astype(np.float32) / 32768.0


def float_to_int16(x: np.ndarray) -> np.ndarray:
    return (np.clip(x, -1.0, 1.0) * 32767).astype(np.int16)


def _device_arg(name: Optional[str], kind: str):
    """Resolve a device name (from settings) to an index; None → system default."""
    if not name:
        return None
    sd = _sd()
    for idx, dev in enumerate(sd.query_devices()):
        if dev["name"] == name and dev[f"max_{kind}_channels"] > 0:
            return idx
    log.warning("Audio %s device '%s' not found; using default", kind, name)
    return None


def list_devices() -> dict:
    try:
        sd = _sd()
        devices = sd.query_devices()
    except Exception as exc:
        return {"inputs": [], "outputs": [], "error": str(exc)}
    return {
        "inputs": sorted({d["name"] for d in devices if d["max_input_channels"] > 0}),
        "outputs": sorted({d["name"] for d in devices if d["max_output_channels"] > 0}),
    }


class MicStream:
    def __init__(self, device: Optional[str] = None, max_queue_frames: int = 250) -> None:
        self.device_name = device
        self.q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=max_queue_frames)  # ~20 s
        self.muted = threading.Event()
        self._stream = None
        self._rate = SAMPLE_RATE
        self._pending = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()

    def start(self) -> None:
        sd = _sd()
        device = _device_arg(self.device_name, "input")
        try:
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                          blocksize=FRAME_SAMPLES, device=device, callback=self._callback)
            self._rate = SAMPLE_RATE
        except Exception as exc:
            info = sd.query_devices(device, "input")
            self._rate = int(info["default_samplerate"])
            log.info("Mic does not support 16 kHz (%s); capturing at %d Hz and resampling", exc, self._rate)
            self._stream = sd.InputStream(samplerate=self._rate, channels=1, dtype="int16",
                                          blocksize=int(self._rate * FRAME_SECONDS), device=device, callback=self._callback)
        self._stream.start()

    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        if status:
            log.debug("Mic status: %s", status)
        if self.muted.is_set():
            return
        mono = indata[:, 0].copy()
        if self._rate != SAMPLE_RATE:
            mono = float_to_int16(resample(int16_to_float(mono), self._rate, SAMPLE_RATE))
        with self._lock:
            buf = np.concatenate([self._pending, mono])
            while len(buf) >= FRAME_SAMPLES:
                frame, buf = buf[:FRAME_SAMPLES], buf[FRAME_SAMPLES:]
                try:
                    self.q.put_nowait(frame)
                except queue.Full:
                    try:
                        self.q.get_nowait()  # drop oldest
                    except queue.Empty:
                        pass
                    self.q.put_nowait(frame)
            self._pending = buf

    def read(self, timeout: float = 0.5) -> Optional[np.ndarray]:
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def clear(self) -> None:
        with self._lock:
            self._pending = np.zeros(0, dtype=np.int16)
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None


def compute_envelope(audio: np.ndarray, sample_rate: int, frame_ms: int = 40) -> list[float]:
    """Per-frame loudness 0..1 for mouth animation."""
    n = max(1, int(sample_rate * frame_ms / 1000))
    if len(audio) == 0:
        return []
    pad = (-len(audio)) % n
    frames = np.pad(audio.astype(np.float32), (0, pad)).reshape(-1, n)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    ref = float(np.percentile(rms, 95)) or 1.0
    env = np.clip(rms / ref, 0.0, 1.0) ** 0.6
    env[rms < 0.01] = 0.0
    return [round(float(v), 3) for v in env]


def make_chime(sample_rate: int = 22050) -> np.ndarray:
    """Soft two-note 'I'm listening' chime."""
    out = []
    for freq, dur in ((880.0, 0.07), (1318.5, 0.11)):
        t = np.arange(int(sample_rate * dur)) / sample_rate
        env = np.minimum(1.0, t / 0.01) * np.exp(-t * 18)
        out.append(0.18 * np.sin(2 * np.pi * freq * t) * env)
    return np.concatenate(out).astype(np.float32)


class Speaker:
    def __init__(self, device: Optional[str] = None) -> None:
        self.device_name = device
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def play(self, audio: np.ndarray, sample_rate: int, on_start: Optional[Callable[[], None]] = None) -> bool:
        """Blocking playback. Returns False if interrupted by ``stop()``."""
        sd = _sd()
        self._stop.clear()
        audio = audio.astype(np.float32, copy=False)
        device = _device_arg(self.device_name, "output")
        rate = sample_rate
        try:
            sd.check_output_settings(device=device, samplerate=rate, channels=1, dtype="float32")
        except Exception:
            rate = int(sd.query_devices(device, "output")["default_samplerate"])
            audio = resample(audio, sample_rate, rate)
        pos = 0
        finished = threading.Event()

        def callback(outdata, frames, time_info, status):
            nonlocal pos
            if self._stop.is_set():
                outdata.fill(0)
                raise sd.CallbackStop
            chunk = audio[pos:pos + frames]
            outdata[:len(chunk), 0] = chunk
            if len(chunk) < frames:
                outdata[len(chunk):, 0] = 0
                raise sd.CallbackStop
            pos += frames

        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device,
                             callback=callback, finished_callback=finished.set):
            if on_start:
                on_start()
            # generous timeout in case the device stalls
            finished.wait(timeout=len(audio) / rate + 5.0)
        return not self._stop.is_set()
