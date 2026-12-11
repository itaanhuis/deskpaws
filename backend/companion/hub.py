"""Event hub: fan-out of backend events to connected UI clients + UI RPC.

* ``broadcast``/``emit`` push JSON events to every connected WebSocket client
  (overlay + drawer). ``emit`` is safe to call from any thread.
* ``request_ui`` sends a ``ui_request`` (e.g. a confirmation dialog or a
  screen-capture request) and resolves with the first ``ui_response``.
* ``ActivityTracker`` derives the pet's visible state (listening / thinking /
  task / speaking / idle) from overlapping activities of several subsystems.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional

log = logging.getLogger(__name__)


class ClientConn:
    """A connected WebSocket client with its own outbound queue + writer task."""

    MAX_QUEUE = 500

    def __init__(self, ws: Any, kind: str = "unknown") -> None:
        self.ws = ws
        self.kind = kind
        self.id = uuid.uuid4().hex[:8]
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=self.MAX_QUEUE)
        self.writer: Optional[asyncio.Task] = None

    async def run_writer(self) -> None:
        try:
            while True:
                text = await self.queue.get()
                await self.ws.send_text(text)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # connection dropped
            log.debug("Writer for client %s stopped: %s", self.id, exc)

    def enqueue(self, text: str) -> bool:
        try:
            self.queue.put_nowait(text)
            return True
        except asyncio.QueueFull:
            log.warning("Client %s too slow; dropping event", self.id)
            return False


class Hub:
    def __init__(self) -> None:
        self._clients: dict[str, ClientConn] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending: dict[str, asyncio.Future] = {}

    # -- loop binding --------------------------------------------------------- #
    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def loop(self) -> Optional[asyncio.AbstractEventLoop]:
        return self._loop

    # -- clients -------------------------------------------------------------- #
    async def add_client(self, ws: Any, kind: str = "unknown") -> ClientConn:
        conn = ClientConn(ws, kind)
        conn.writer = asyncio.create_task(conn.run_writer())
        self._clients[conn.id] = conn
        log.info("UI client connected (%s, %s); %d total", conn.kind, conn.id, len(self._clients))
        return conn

    async def remove_client(self, conn: ClientConn) -> None:
        self._clients.pop(conn.id, None)
        if conn.writer:
            conn.writer.cancel()
        log.info("UI client disconnected (%s); %d left", conn.id, len(self._clients))

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def interactive_client_count(self) -> int:
        """Clients that can show dialogs (both overlay and drawer can)."""
        return len(self._clients)

    # -- events --------------------------------------------------------------- #
    @staticmethod
    def _encode(event_type: str, data: dict) -> str:
        return json.dumps({"type": event_type, **data}, default=str)

    def publish(self, event_type: str, **data: Any) -> None:
        """Synchronous broadcast; must be called on the event-loop thread."""
        text = self._encode(event_type, data)
        for conn in list(self._clients.values()):
            conn.enqueue(text)

    async def broadcast(self, event_type: str, **data: Any) -> None:
        self.publish(event_type, **data)

    async def send_to(self, conn: ClientConn, event_type: str, **data: Any) -> None:
        conn.enqueue(self._encode(event_type, data))

    def emit(self, event_type: str, **data: Any) -> None:
        """Thread-safe fire-and-forget broadcast."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self.publish(event_type, **data)  # preserves ordering with awaited broadcasts
        else:
            loop.call_soon_threadsafe(lambda: self.publish(event_type, **data))

    def notify(self, text: str, level: str = "info") -> None:
        self.emit("notify", level=level, text=text)

    # -- UI RPC --------------------------------------------------------------- #
    async def request_ui(self, method: str, params: dict, timeout: float, request_id: Optional[str] = None) -> Any:
        """Ask the UI to do something (confirm, capture...). Returns the first answer.

        Raises ``TimeoutError`` if nobody answers and ``RuntimeError`` if no UI
        client is connected.
        """
        if not self._clients:
            raise RuntimeError("No UI connected")
        rid = request_id or uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            await self.broadcast("ui_request", id=rid, method=method, params=params)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError as exc:
            raise TimeoutError(f"UI request '{method}' timed out") from exc
        finally:
            self._pending.pop(rid, None)
            await self.broadcast("ui_request_done", id=rid)

    def resolve_ui(self, request_id: str, result: Any) -> bool:
        fut = self._pending.get(request_id)
        if fut is None or fut.done():
            return False
        fut.set_result(result)
        return True


class ActivityTracker:
    """Combine overlapping activities into a single visible pet state."""

    PRIORITY = {"speaking": 4, "listening": 3, "task": 2, "thinking": 1}

    def __init__(self, on_change: Callable[[str, str], None]) -> None:
        self._on_change = on_change
        self._lock = threading.Lock()
        self._active: dict[int, tuple[str, str]] = {}
        self._counter = itertools.count(1)
        self._current: tuple[str, str] = ("idle", "")

    def _effective(self) -> tuple[str, str]:
        if not self._active:
            return ("idle", "")
        # Highest priority; among equals the most recently started one wins.
        token, (kind, detail) = max(self._active.items(), key=lambda kv: (self.PRIORITY.get(kv[1][0], 0), kv[0]))
        return (kind, detail)

    def _publish(self) -> None:
        state = self._effective()
        if state != self._current:
            self._current = state
            self._on_change(*state)

    def begin(self, kind: str, detail: str = "") -> int:
        with self._lock:
            token = next(self._counter)
            self._active[token] = (kind, detail)
            self._publish()
            return token

    def end(self, token: int) -> None:
        with self._lock:
            if self._active.pop(token, None) is not None:
                self._publish()

    @contextmanager
    def activity(self, kind: str, detail: str = "") -> Iterator[int]:
        token = self.begin(kind, detail)
        try:
            yield token
        finally:
            self.end(token)

    @property
    def state(self) -> tuple[str, str]:
        return self._current
