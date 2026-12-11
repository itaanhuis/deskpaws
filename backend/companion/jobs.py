"""Background jobs (long-running commands such as system updates).

Each job runs its steps sequentially in a worker thread, streams output lines to
the UI (``job_update`` events) and reports completion through a callback so the
companion can announce "updates finished" by voice.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from .platform_utils import IS_WINDOWS

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    name: str
    steps: list[tuple[str, list[str]]]
    status: str = "running"            # running | success | failed | cancelled
    returncode: Optional[int] = None
    lines: deque = field(default_factory=lambda: deque(maxlen=400))
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    failed_steps: list[str] = field(default_factory=list)
    _proc: Optional[subprocess.Popen] = None
    _cancel: threading.Event = field(default_factory=threading.Event)

    def public(self, tail: int = 20) -> dict:
        return {
            "id": self.id, "name": self.name, "status": self.status, "returncode": self.returncode,
            "started": self.started, "finished": self.finished, "failed_steps": self.failed_steps,
            "tail": list(self.lines)[-tail:],
        }


def iter_output_lines(stream) -> "Sequence[str]":
    """Yield lines split on \\n *and* \\r (progress bars), decoded leniently."""
    buf = b""
    while True:
        chunk = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
        if not chunk:
            break
        buf += chunk
        while True:
            idx = min((i for i in (buf.find(b"\n"), buf.find(b"\r")) if i >= 0), default=-1)
            if idx < 0:
                break
            line, buf = buf[:idx], buf[idx + 1:]
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                yield text
    if buf.strip():
        yield buf.decode("utf-8", errors="replace").strip()


class JobManager:
    def __init__(self, hub, on_finished: Optional[Callable[[Job], None]] = None) -> None:
        self.hub = hub
        self.on_finished = on_finished
        self._jobs: dict[str, Job] = {}

    def start(self, name: str, steps: list[tuple[str, list[str]]]) -> Job:
        job = Job(id=uuid.uuid4().hex[:8], name=name, steps=steps)
        self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(job,), name=f"job-{job.id}", daemon=True).start()
        self.hub.emit("job_update", **job.public())
        return job

    def _emit_line(self, job: Job, line: str) -> None:
        job.lines.append(line)
        self.hub.emit("job_update", id=job.id, name=job.name, status=job.status, line=line)

    def _run(self, job: Job) -> None:
        worst = 0
        for label, argv in job.steps:
            if job._cancel.is_set():
                break
            self._emit_line(job, f"$ {' '.join(argv)}")
            try:
                job._proc = subprocess.Popen(
                    argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    creationflags=0x08000000 if IS_WINDOWS else 0,
                )
                assert job._proc.stdout is not None
                for line in iter_output_lines(job._proc.stdout):
                    self._emit_line(job, line)
                rc = job._proc.wait()
            except FileNotFoundError:
                rc = 127
                self._emit_line(job, f"{argv[0]}: command not found")
            except Exception as exc:
                rc = 1
                self._emit_line(job, f"error: {exc}")
            if rc != 0:
                job.failed_steps.append(label)
                worst = worst or rc
                self._emit_line(job, f"[{label}] exited with code {rc}")
        job.returncode = worst
        job.status = "cancelled" if job._cancel.is_set() else ("success" if worst == 0 else "failed")
        job.finished = time.time()
        self.hub.emit("job_update", **job.public())
        if self.on_finished:
            try:
                self.on_finished(job)
            except Exception:
                log.exception("Job finished-callback failed")

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.status != "running":
            return False
        job._cancel.set()
        if job._proc and job._proc.poll() is None:
            job._proc.terminate()
        return True

    def list(self) -> list[dict]:
        return [j.public(tail=5) for j in sorted(self._jobs.values(), key=lambda j: -j.started)[:20]]

    def running(self) -> list[Job]:
        return [j for j in self._jobs.values() if j.status == "running"]
