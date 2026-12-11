"""Voice pipeline orchestration (runs in its own thread).

    idle ─(wake word "Adam"/"Eva" or push-to-talk)─► chime + switch persona
      ▲                                                  │
      │                                         listening (VAD endpointing)
      │                                                  │
      │                                        faster-whisper transcription
      │                                                  │
      │                         agent.handle(...) on the asyncio loop; sentences
      │                         stream into the TTS worker while the LLM is
      │                         still generating (low latency)
      │                                                  │
      └──── follow-up window (no wake word needed) ◄─────┘

Half-duplex by design: the mic is muted while the companion speaks, so it can
never wake itself up. Confirmations ("Shall I send the e-mail?") are asked by
voice too when the request came in by voice.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from typing import Any, Optional

from ..safety import ConfirmSpec, Risk, parse_yes_no
from .assets import whisper_model_path
from .audio_io import MicStream, Speaker, list_devices
from .stt import SpeechToText, is_meaningful, is_stop_command, strip_wake_word
from .tts import TTSRouter, TTSWorker
from .vad import make_vad, record_utterance
from .wakeword import create_wake_engine

log = logging.getLogger(__name__)

_PHRASES = {
    "en": {"yes_no": " Yes or no?", "confirm": " Say 'confirm' to go ahead, or 'no' to cancel.",
           "again": "Sorry, I didn't catch that. Please say yes or no.", "no_mic": "I can't hear you – no microphone was found."},
    "nl": {"yes_no": " Ja of nee?", "confirm": " Zeg 'bevestig' om door te gaan, of 'nee' om te annuleren.",
           "again": "Sorry, dat verstond ik niet. Zeg ja of nee.", "no_mic": "Ik kan je niet horen – er is geen microfoon gevonden."},
}


class VoicePipeline:
    def __init__(self, services: Any) -> None:
        self.s = services
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ptt = threading.Event()
        self._ptt_persona: Optional[str] = None
        self._in_conversation = threading.Event()
        self._restart_lock = threading.Lock()
        self.router = TTSRouter(services.paths)
        self.mic: Optional[MicStream] = None
        self.tts: Optional[TTSWorker] = None
        self.stt: Optional[SpeechToText] = None
        self.wake = None
        self.vad = None
        self.status: dict = {"enabled": False, "running": False, "mic": None, "wake": None, "stt": None, "error": None}

    # -- lifecycle -------------------------------------------------------------- #
    def _set_status(self, **kw: Any) -> None:
        self.status.update(kw)
        self.s.hub.emit("voice_status", **self.status)

    def start(self) -> None:
        settings = self.s.store.get()
        if not settings.voice.enabled:
            self._set_status(enabled=False, running=False, error=None)
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        speaker = Speaker(settings.voice.output_device)
        self.tts = TTSWorker(self.router, speaker, self.s.store.get, self.s.hub, self.s.activity)
        self._thread = threading.Thread(target=self._run, name="voice-pipeline", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self._thread = None
        if self.tts:
            self.tts.shutdown()
            self.tts = None
        if self.mic:
            self.mic.stop()
            self.mic = None
        self.wake = None
        self._set_status(running=False)

    def restart(self) -> None:
        with self._restart_lock:
            self.stop()
            self.start()

    def restart_async(self) -> None:
        threading.Thread(target=self.restart, name="voice-restart", daemon=True).start()

    # -- public API ------------------------------------------------------------- #
    def push_to_talk(self, persona: Optional[str] = None) -> bool:
        """Start listening now (hotkey / mic button). Raises ValueError with a user-facing reason."""
        if not (self._thread and self._thread.is_alive()):
            raise ValueError("Voice is disabled (turn it on in Settings → Voice)")
        if self.mic is None:
            raise ValueError("No microphone available: " + str(self.status.get("mic") or "check your audio devices"))
        if self._in_conversation.is_set():
            raise ValueError("Already listening")
        if self.tts:
            self.tts.stop_all()
        self._ptt_persona = persona
        self._ptt.set()
        return True

    def speak(self, text: str, persona: Optional[str] = None, wait: bool = False) -> None:
        if self.tts:
            self.tts.say(text, persona, wait=wait, timeout=60 if wait else None)

    def stop_speaking(self) -> None:
        if self.tts:
            self.tts.stop_all()

    def devices(self) -> dict:
        return list_devices()

    # -- VoiceConfirmer protocol -------------------------------------------------- #
    def can_ask(self) -> bool:
        return self.mic is not None and self.stt is not None and self.tts is not None and self._in_conversation.is_set()

    def ask_yes_no(self, spec: ConfirmSpec, cancel: threading.Event) -> Optional[bool]:
        lang = self.s.store.get().language
        phrases = _PHRASES.get(lang, _PHRASES["en"])
        dangerous = spec.risk >= Risk.DANGEROUS
        prompt = (spec.voice_prompt or spec.title) + (phrases["confirm"] if dangerous else phrases["yes_no"])
        assert self.tts and self.mic and self.stt
        self.tts.say(prompt, wait=True, timeout=60)
        for attempt in range(2):
            if cancel.is_set():
                return None
            with self.s.activity.activity("listening", "confirmation"):
                audio = record_utterance(self.mic, self.vad, start_timeout=8.0, max_seconds=5.0, end_silence=0.7, cancel=cancel)
            if audio is None:
                return None
            text = self.stt.transcribe(audio)
            self.s.hub.emit("transcript", text=text, final=True, kind="confirm")
            answer = parse_yes_no(text, require_strong=dangerous)
            if answer is not None:
                return answer
            if attempt == 0 and not cancel.is_set():
                self.tts.say(phrases["again"], wait=True, timeout=30)
        return None

    # -- thread -------------------------------------------------------------- #
    def _run(self) -> None:
        settings = self.s.store.get()
        v = settings.voice
        self._set_status(enabled=True, running=True, error=None)
        try:
            self.mic = MicStream(v.input_device)
            self.mic.start()
            self.tts.mic = self.mic
            self._set_status(mic="ok")
        except Exception as exc:
            log.warning("Microphone unavailable: %s", exc)
            self.mic = None
            self._set_status(mic=f"unavailable: {exc}")

        self.vad = make_vad(v.wake_sensitivity)
        whisper_dir = whisper_model_path(self.s.paths, v.stt_model)
        self.stt = SpeechToText(whisper_dir, v.stt_model, v.stt_device, settings.language)
        if (whisper_dir / "model.bin").exists():
            threading.Thread(target=self._preload_stt, daemon=True).start()
        else:
            self._set_status(stt="not downloaded")

        if self.mic is not None and v.wake_word_enabled:
            self.wake, wake_status = create_wake_engine(settings, self.s.paths, self.s.secrets)
            self._set_status(wake=wake_status)
        else:
            self.wake = None
            self._set_status(wake="disabled" if not v.wake_word_enabled else "no microphone")

        while not self._stop.is_set():
            try:
                if self._ptt.is_set():
                    self._ptt.clear()
                    self._conversation(self._ptt_persona, from_wake=False)
                    continue
                if self.mic is None:
                    self._stop.wait(0.2)
                    continue
                frame = self.mic.read(timeout=0.25)
                if frame is None or self.wake is None:
                    continue
                hit = self.wake.process(frame)
                if hit:
                    log.info("Wake word detected: %s", hit)
                    self._conversation(hit, from_wake=True)
            except Exception as exc:  # keep the pipeline alive whatever happens
                log.exception("Voice pipeline error")
                self._set_status(error=str(exc))
                self._stop.wait(1.0)
        self._set_status(running=False)

    def _preload_stt(self) -> None:
        try:
            self.stt.load()
            self._set_status(stt="ready")
        except Exception as exc:
            self._set_status(stt=f"error: {exc}")

    def _listen(self, start_timeout: float) -> Optional[str]:
        with self.s.activity.activity("listening"):
            audio = record_utterance(self.mic, self.vad, start_timeout=start_timeout, max_seconds=15.0,
                                     end_silence=0.8, cancel=self._stop)
        if audio is None:
            return None
        with self.s.activity.activity("thinking", "transcribing"):
            return self.stt.transcribe(audio)

    def _await_agent(self, text: str, persona: str):
        loop = self.s.hub.loop
        tts = self.tts
        fut = asyncio.run_coroutine_threadsafe(
            self.s.agent.handle(text, source="voice", on_sentence=lambda sentence: tts.say(sentence, persona)), loop)
        while True:
            try:
                return fut.result(timeout=0.5)
            except concurrent.futures.TimeoutError:
                if self._stop.is_set():
                    asyncio.run_coroutine_threadsafe(self.s.agent.cancel(), loop)
                    return None

    def _conversation(self, persona: Optional[str], from_wake: bool) -> None:
        self._in_conversation.set()
        try:
            settings = self.s.store.get()
            persona = persona or settings.persona
            if from_wake and settings.wake_switches_avatar and persona != settings.persona:
                self.s.store.update({"persona": persona})
            self.s.hub.emit("wake", persona=persona, source="wake" if from_wake else "ptt")
            if settings.voice.chime and self.tts:
                self.tts.chime()
            if self.mic is None:
                self.speak(_PHRASES.get(settings.language, _PHRASES["en"])["no_mic"], persona)
                return
            if not from_wake:
                self.mic.clear()
            turn = 0
            while not self._stop.is_set():
                timeout = 6.0 if turn == 0 else settings.voice.follow_up_seconds
                if timeout <= 0:
                    break
                text = self._listen(timeout)
                if text is None:
                    break
                text = strip_wake_word(text)
                if turn == 0 and from_wake and not is_meaningful(text):
                    # user paused after the wake word: listen for the actual request
                    text = self._listen(6.0)
                    text = strip_wake_word(text) if text else None
                if not text or not is_meaningful(text):
                    break
                if is_stop_command(text):
                    self.stop_speaking()
                    break
                self.s.hub.emit("transcript", text=text, final=True, kind="request")
                result = self._await_agent(text, persona)
                if self.tts:
                    self.tts.wait_idle(timeout=180)
                if result is None or result.cancelled or result.error:
                    break
                turn += 1
        finally:
            self._in_conversation.clear()
            if self.mic:
                self.mic.clear()
            if self.wake:
                self.wake.reset()
