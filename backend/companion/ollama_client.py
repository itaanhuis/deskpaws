"""Minimal async client for the Ollama REST API (no SDK dependency).

Endpoints used: /api/version, /api/tags, /api/show, /api/pull (streaming),
/api/chat (streaming, tools, images, think), /api/generate (unload).
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Optional

import httpx

log = logging.getLogger(__name__)


class OllamaError(RuntimeError):
    """Raised for API errors (model missing, bad request, server error...)."""


class OllamaUnavailable(OllamaError):
    """Raised when the Ollama server cannot be reached."""


class OllamaClient:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self._transport = transport
        self.base_url = base_url.rstrip("/")
        self._client = self._make_client()

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            # Long read timeout: first token on a cold CPU model load can take a while.
            timeout=httpx.Timeout(connect=3.0, read=600.0, write=60.0, pool=10.0),
            transport=self._transport,
            trust_env=False,  # never send local model traffic through a system proxy
        )

    async def set_base_url(self, url: str) -> None:
        url = url.rstrip("/")
        if url == self.base_url:
            return
        await self._client.aclose()
        self.base_url = url
        self._client = self._make_client()

    async def close(self) -> None:
        await self._client.aclose()

    # -- helpers ------------------------------------------------------------- #
    @staticmethod
    def _error_from_body(status: int, body: bytes) -> OllamaError:
        try:
            msg = json.loads(body).get("error") or body.decode(errors="replace")
        except ValueError:
            msg = body.decode(errors="replace")
        return OllamaError(f"Ollama error {status}: {msg.strip()}")

    async def _post_json(self, path: str, payload: dict) -> dict:
        try:
            resp = await self._client.post(path, json=payload)
        except httpx.TransportError as exc:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise self._error_from_body(resp.status_code, resp.content)
        return resp.json()

    async def _stream(self, path: str, payload: dict) -> AsyncIterator[dict]:
        try:
            async with self._client.stream("POST", path, json=payload) as resp:
                if resp.status_code >= 400:
                    raise self._error_from_body(resp.status_code, await resp.aread())
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        log.debug("Skipping non-JSON line from Ollama: %r", line[:200])
                        continue
                    if obj.get("error"):
                        raise OllamaError(str(obj["error"]))
                    yield obj
        except httpx.TransportError as exc:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.base_url}: {exc}") from exc

    # -- API ----------------------------------------------------------------- #
    async def version(self) -> Optional[str]:
        try:
            resp = await self._client.get("/api/version", timeout=3.0)
            resp.raise_for_status()
            return resp.json().get("version", "unknown")
        except (httpx.HTTPError, ValueError):
            return None

    async def list_models(self) -> list[dict]:
        try:
            resp = await self._client.get("/api/tags", timeout=10.0)
        except httpx.TransportError as exc:
            raise OllamaUnavailable(str(exc)) from exc
        if resp.status_code >= 400:
            raise self._error_from_body(resp.status_code, resp.content)
        return resp.json().get("models", [])

    async def show(self, model: str) -> dict:
        # "name" is kept for compatibility with older Ollama versions.
        return await self._post_json("/api/show", {"model": model, "name": model})

    async def pull(self, model: str) -> AsyncIterator[dict]:
        async for obj in self._stream("/api/pull", {"model": model, "name": model, "stream": True}):
            yield obj

    async def chat(
        self,
        model: str,
        messages: list[dict],
        *,
        tools: Optional[list[dict]] = None,
        think: Optional[bool] = None,
        options: Optional[dict] = None,
        keep_alive: Optional[Any] = None,
        stream: bool = True,
    ) -> AsyncIterator[dict]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
        if tools:
            payload["tools"] = tools
        if think is not None:
            payload["think"] = think
        if options:
            payload["options"] = options
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        if stream:
            async for obj in self._stream("/api/chat", payload):
                yield obj
        else:
            yield await self._post_json("/api/chat", payload)

    async def unload(self, model: str) -> None:
        """Free a model's RAM/VRAM immediately."""
        try:
            await self._post_json("/api/generate", {"model": model, "keep_alive": 0})
        except OllamaError as exc:
            log.debug("Unload of %s failed: %s", model, exc)
