"""Long-running operations (scans, routines) as cancellable background jobs.

The GUI and the MCP server start jobs, poll their progress and may cancel
them; only one hardware job runs at a time.
"""

from __future__ import annotations

import itertools
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from .errors import ChatTCTError


class Cancelled(ChatTCTError):
    """Raised inside a job when it has been cancelled."""


class Busy(ChatTCTError):
    """Another job is still running."""


@dataclass
class Job:
    id: int
    name: str
    state: str = "running"  # running, done, failed, cancelled
    progress: float = 0.0
    message: str = ""
    result: Any = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    # called from inside the job
    def update(self, progress: float | None = None, message: str | None = None) -> None:
        if self._cancel.is_set():
            raise Cancelled(f"job {self.id} cancelled")
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if message is not None:
            self.message = message

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "state": self.state,
                "progress": round(self.progress, 4), "message": self.message,
                "error": self.error, "started": self.started, "finished": self.finished,
                "result": self.result if self.state == "done" else None}

    def wait(self, timeout: float | None = None) -> "Job":
        if self._thread:
            self._thread.join(timeout)
        return self


class JobManager:
    def __init__(self):
        self._jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.on_cancel: Callable[[], None] | None = None  # e.g. stop stages, abort bias ramp
        self.on_event: Callable[[Job], None] | None = None  # called when a job starts and ends

    def current(self) -> Job | None:
        with self._lock:
            for j in self._jobs.values():
                if j.state == "running":
                    return j
        return None

    def start(self, name: str, fn: Callable[[Job], Any], background: bool = True) -> Job:
        with self._lock:
            for j in self._jobs.values():
                if j.state == "running":
                    raise Busy(f"job {j.id} ({j.name}) is still running; cancel it first")
            job = Job(next(self._ids), name)
            self._jobs[job.id] = job
        self._notify(job)

        def run():
            try:
                job.result = fn(job)
                job.state = "done"
                job.progress = 1.0
            except Cancelled:
                job.state = "cancelled"
            except Exception as exc:  # report, never crash the server
                job.state = "failed"
                job.error = f"{type(exc).__name__}: {exc}"
                job.message = traceback.format_exc(limit=3)
            finally:
                job.finished = time.time()
                self._notify(job)

        if background:
            job._thread = threading.Thread(target=run, name=f"job-{job.id}", daemon=True)
            job._thread.start()
        else:
            run()
        return job

    def _notify(self, job: Job) -> None:
        if self.on_event:
            try:
                self.on_event(job)
            except Exception:
                pass

    def get(self, job_id: int) -> Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise ChatTCTError(f"no job {job_id}") from None

    def cancel(self, job_id: int | None = None) -> Job | None:
        job = self.get(job_id) if job_id is not None else self.current()
        if job and job.state == "running":
            job._cancel.set()
            if self.on_cancel:
                self.on_cancel()
        return job

    def list(self) -> list[dict]:
        return [j.summary() for j in self._jobs.values()]
