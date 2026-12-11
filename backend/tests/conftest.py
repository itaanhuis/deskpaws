import asyncio
import json
import sys
from pathlib import Path
from typing import Callable, Union

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from companion.config import Paths  # noqa: E402
from companion.services import Services  # noqa: E402

ChatScript = Union[list[dict], Callable[[dict], list[dict]]]


class FakeOllama:
    """In-memory stand-in for the Ollama REST API (streamed NDJSON)."""

    def __init__(self) -> None:
        self.models = {
            "qwen2.5:3b": {"parameter_size": "3.1B", "capabilities": ["completion", "tools"]},
            "qwen3-vl:2b": {"parameter_size": "2.1B", "capabilities": ["completion", "vision"]},
            "tinyllama:latest": {"parameter_size": "1.1B", "capabilities": ["completion"]},
            "big:70b": {"parameter_size": "70.6B", "capabilities": ["completion", "tools"]},
        }
        self.chat_script: list[ChatScript] = []
        self.chat_requests: list[dict] = []
        self.running = True
        self.delay = 0.0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.running:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.13.0"})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": n, "size": 2_000_000_000, "details": {"parameter_size": m["parameter_size"]}}
                for n, m in self.models.items()
            ]})
        body = json.loads(request.content or b"{}")
        if path == "/api/show":
            m = self.models.get(body["model"])
            if not m:
                return httpx.Response(404, json={"error": f"model '{body['model']}' not found"})
            return httpx.Response(200, json={"details": {"parameter_size": m["parameter_size"]}, "capabilities": m["capabilities"]})
        if path == "/api/chat":
            self.chat_requests.append(body)
            script = self.chat_script.pop(0) if self.chat_script else [{"message": {"role": "assistant", "content": "ok"}, "done": True}]
            chunks = script(body) if callable(script) else script
            return httpx.Response(200, content="\n".join(json.dumps(c) for c in chunks).encode())
        if path == "/api/generate":
            return httpx.Response(200, json={"done": True})
        return httpx.Response(404, json={"error": "not found"})


def stream_text(text: str, pieces: int = 3) -> list[dict]:
    size = max(1, len(text) // pieces)
    parts = [text[i:i + size] for i in range(0, len(text), size)]
    chunks = [{"message": {"role": "assistant", "content": p}, "done": False} for p in parts]
    chunks.append({"message": {"role": "assistant", "content": ""}, "done": True})
    return chunks


def tool_call(name: str, args: dict) -> list[dict]:
    return [
        {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}, "done": False},
        {"message": {"role": "assistant", "content": ""}, "done": True},
    ]


@pytest.fixture
def fake_ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def services(tmp_path: Path, fake_ollama: FakeOllama) -> Services:
    svc = Services(Paths(tmp_path), token="test-token", enable_voice=False, ollama_transport=fake_ollama.transport())
    return svc


class RecordingHub:
    """Collects events published through Services.hub for assertions."""

    def __init__(self, hub) -> None:
        self.events: list[dict] = []
        original = hub.publish

        def publish(event_type, **data):
            self.events.append({"type": event_type, **data})
            original(event_type, **data)

        hub.publish = publish

    def types(self) -> list[str]:
        return [e["type"] for e in self.events]
