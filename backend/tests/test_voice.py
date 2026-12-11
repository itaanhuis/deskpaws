import threading
import time

import numpy as np
import pytest

from companion.config import Paths, Settings
from companion.hub import ActivityTracker
from companion.voice.assets import AssetManager, piper_voice_key, piper_voice_urls
from companion.voice.audio_io import FRAME_SAMPLES, compute_envelope, make_chime, resample
from companion.voice.stt import is_meaningful, is_stop_command, strip_wake_word
from companion.voice.tts import TTSWorker, clean_for_speech
from companion.voice.vad import EnergyVAD, record_utterance
from companion.voice.wakeword import match_wake_word, required_partial_hits

SR = 16000


def _noise(seconds, level, seed=0):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(SR * seconds)) * level * 32767).astype(np.int16)


def _speechlike(seconds, level=0.3):
    t = np.arange(int(SR * seconds)) / SR
    sig = np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    return (sig * level * 32767).astype(np.int16)


class FakeMic:
    def __init__(self, audio):
        self.frames = [audio[i:i + FRAME_SAMPLES] for i in range(0, len(audio) - FRAME_SAMPLES + 1, FRAME_SAMPLES)]

    def read(self, timeout=0.5):
        return self.frames.pop(0) if self.frames else None


def test_record_utterance_endpointing():
    audio = np.concatenate([_noise(1.0, 0.002), _speechlike(1.5), _noise(1.5, 0.002), _speechlike(1.0)])
    utt = record_utterance(FakeMic(audio), EnergyVAD(0.5), start_timeout=3, end_silence=0.8)
    assert utt is not None
    secs = len(utt) / SR
    assert 1.5 <= secs <= 2.8  # speech + trailing silence, second phrase not included


def test_record_utterance_timeout_on_silence():
    assert record_utterance(FakeMic(_noise(3.0, 0.002)), EnergyVAD(0.5), start_timeout=1.0) is None


def test_record_utterance_cancel():
    ev = threading.Event()
    ev.set()
    assert record_utterance(FakeMic(_speechlike(2)), EnergyVAD(), cancel=ev) is None


@pytest.mark.parametrize("text,expected", [
    ("Eva, what time is it?", "what time is it?"),
    ("hey Adam open firefox", "open firefox"),
    ("Hoi Eva, hoe laat is het", "hoe laat is het"),
    ("Evaluate this", "Evaluate this"),
    ("Eva.", ""),
])
def test_strip_wake_word(text, expected):
    assert strip_wake_word(text) == expected


def test_stop_and_meaningful():
    assert is_stop_command("Never mind.") and is_stop_command("laat maar")
    assert not is_stop_command("stop the music in spotify")
    assert not is_meaningful("a.") and is_meaningful("hi")


def test_match_wake_word_position():
    assert match_wake_word("eva") == "eva"
    assert match_wake_word("[unk] adam") == "adam"          # "hey adam"
    assert match_wake_word("[unk] [unk] adam") is None       # name mentioned mid-sentence
    assert required_partial_hits(0.9) == 1 and required_partial_hits(0.1) == 3


def test_clean_for_speech():
    text = "**Sure!** Here's the [docs](https://x.y) 😀\n```bash\nrm x\n```\n- item one\nSee https://example.com"
    out = clean_for_speech(text)
    assert "**" not in out and "😀" not in out and "rm x" not in out and "https" not in out
    assert out.startswith("Sure! Here's the docs")


def test_audio_helpers():
    x = np.sin(np.linspace(0, 100, 22050)).astype(np.float32)
    assert len(resample(x, 22050, 16000)) == 16000
    env = compute_envelope(np.concatenate([np.zeros(2205), x]), 22050, 40)
    assert env[0] == 0.0 and max(env) == pytest.approx(1.0, abs=0.05)
    assert 0.1 < len(make_chime()) / 22050 < 0.3


def test_piper_voice_catalog():
    s = Settings()
    assert piper_voice_key(s, "adam") == "en_US-ryan-medium"
    s.language = "nl"
    assert piper_voice_key(s, "eva") == "nl_BE-nathalie-medium"
    onnx, cfg = piper_voice_urls("en_US-amy-medium")
    assert onnx.endswith("/en/en_US/amy/medium/en_US-amy-medium.onnx") and cfg.endswith(".onnx.json")


def test_safe_extract_blocks_zip_slip(tmp_path):
    import zipfile

    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../escape.txt", "pwned")
    with pytest.raises(ValueError):
        AssetManager.safe_extract(z, tmp_path / "out")
    assert not (tmp_path.parent / "escape.txt").exists()


# --------------------------------------------------------------------------- #
# TTS worker with fake engine & speaker (no audio hardware needed)
# --------------------------------------------------------------------------- #
class FakeRouter:
    def __init__(self):
        self.texts = []

    def synthesize(self, text, settings, persona):
        self.texts.append((text, persona))
        return np.full(2205, 0.3, dtype=np.float32), 22050


class FakeSpeaker:
    def __init__(self):
        self.played = 0
        self._stop = threading.Event()

    def play(self, audio, rate, on_start=None):
        self._stop.clear()
        if on_start:
            on_start()
        deadline = time.monotonic() + len(audio) / rate
        while time.monotonic() < deadline and not self._stop.is_set():
            time.sleep(0.005)
        self.played += 1
        return not self._stop.is_set()

    def stop(self):
        self._stop.set()


class FakeHub:
    def __init__(self):
        self.events = []

    def emit(self, t, **d):
        self.events.append((t, d))


class MutableMic:
    def __init__(self):
        self.muted = threading.Event()
        self.cleared = 0

    def clear(self):
        self.cleared += 1


def test_tts_worker_pipeline_and_mic_muting():
    router, speaker, hub, mic = FakeRouter(), FakeSpeaker(), FakeHub(), MutableMic()
    states = []
    activity = ActivityTracker(lambda s, d: states.append(s))
    w = TTSWorker(router, speaker, Settings, hub, activity, mic)
    w.say("Hello there.", "adam")
    w.say("**Second** sentence.")
    time.sleep(0.02)
    assert mic.muted.is_set()
    assert w.wait_idle(timeout=5)
    time.sleep(0.4)
    assert not mic.muted.is_set() and mic.cleared >= 1
    assert router.texts == [("Hello there.", "adam"), ("Second sentence.", "eva")]
    assert speaker.played == 2
    assert "speaking" in states and states[-1] == "idle"
    lips = [d for t, d in hub.events if t == "lipsync" and d["envelope"]]
    assert len(lips) == 2 and lips[0]["duration_ms"] == 100
    w.shutdown()


def test_tts_worker_stop_all():
    router, speaker, hub = FakeRouter(), FakeSpeaker(), FakeHub()
    router.synthesize = lambda text, s, p: (np.full(22050 * 3, 0.2, dtype=np.float32), 22050)
    w = TTSWorker(router, speaker, Settings, hub, ActivityTracker(lambda s, d: None))
    for i in range(4):
        w.say(f"Sentence number {i}.")
    time.sleep(0.2)
    t0 = time.monotonic()
    w.stop_all()
    assert w.wait_idle(timeout=3)
    assert time.monotonic() - t0 < 2.0
    w.shutdown()


# --------------------------------------------------------------------------- #
# Real engines (run only when the offline models are present)
# --------------------------------------------------------------------------- #
def test_real_piper_and_vosk_if_available(tmp_path):
    paths = Paths()
    s = Settings()
    from companion.voice.assets import piper_voice_path, vosk_model_path

    voice = piper_voice_path(paths, piper_voice_key(s, "eva"))
    vosk_dir = vosk_model_path(paths, "en")
    if not (voice.exists() and vosk_dir.exists()):
        pytest.skip("offline voice models not downloaded (python -m companion.voice.assets --defaults)")
    from companion.voice.tts import PiperEngine
    from companion.voice.wakeword import VoskWakeEngine

    audio, rate = PiperEngine(paths).synthesize("Eva", s, "eva")
    pcm = (resample(audio, rate, SR) * 32767).astype(np.int16)
    pcm = np.concatenate([np.zeros(SR // 2, np.int16), pcm, np.zeros(SR, np.int16)])
    eng = VoskWakeEngine(vosk_dir, 0.6)
    hits = [eng.process(pcm[i:i + FRAME_SAMPLES]) for i in range(0, len(pcm) - FRAME_SAMPLES, FRAME_SAMPLES)]
    assert "eva" in hits
