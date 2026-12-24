"""Server-Sent Events helper: async, non-blocking SSE streams.

IMPORTANT: this module must never block the event loop — the stream uses
`await asyncio.sleep()` between polls. A blocking sleep here freezes the
whole API (that was the original "cancel hangs the program" bug).
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator, Optional

from app import db as appdb
from app import jobs as jobmod

TERMINAL_STATUSES = {"done", "failed", "cancelled"}


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"


def _job_status(job_id: int) -> Optional[str]:
    try:
        with appdb.SessionLocal() as s:
            j = s.get(appdb.Job, job_id)
            return j.status if j else None
    except Exception:
        return None


async def stream_events_async(job_id: int, timeout: float = 3600.0) -> AsyncIterator[str]:
    """Yield SSE lines for a job. Ends shortly after the job finishes.

    Guarantees a terminal `job_end` event even when the client (re)connects
    after the job already finished.
    """
    yield _sse({"kind": "hello", "job_id": job_id, "ts": time.time()})
    jobmod.register_job_events(job_id)

    seen = 0
    deadline = time.time() + timeout
    finished_at: Optional[float] = None
    yielded_job_end = False
    ticks = 0

    while time.time() < deadline:
        events = jobmod.get_events(job_id)
        for ev in events[seen:]:
            yield _sse(ev)
            if ev.get("kind") == "job_end":
                yielded_job_end = True
                finished_at = time.time()
        seen = len(events)

        if not yielded_job_end:
            status = _job_status(job_id)
            if status in TERMINAL_STATUSES:
                # job already finished (e.g. reconnect) -> synthesize the end
                yield _sse({"kind": "job_end", "status": status})
                yielded_job_end = True
                finished_at = time.time()

        if finished_at is not None and time.time() - finished_at > 0.5:
            break

        ticks += 1
        if ticks % 30 == 0:
            yield ": ping\n\n"  # SSE comment: keep-alive, ignored by clients
        await asyncio.sleep(0.5)

    yield _sse({"kind": "bye"})
