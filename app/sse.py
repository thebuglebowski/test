"""Server-Sent Events helper: turns job event queues into a SSE stream."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Iterator

from app import jobs as jobmod


def stream_events(job_id: int, timeout: float = 3600.0) -> Iterator[str]:
    """Yield SSE lines. Ends when the job finishes and events drain, or on timeout."""
    yield _sse({"kind": "hello", "job_id": job_id, "ts": time.time()})
    seen = 0
    deadline = time.time() + timeout
    finished_at: float | None = None
    while time.time() < deadline:
        events = jobmod.get_events(job_id)
        for ev in events[seen:]:
            yield _sse(ev)
            if ev.get("kind") == "job_end":
                finished_at = time.time()
        seen = len(events)
        if finished_at is not None and time.time() - finished_at > 1.0:
            break
        time.sleep(0.75)
    yield _sse({"kind": "bye"})


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"


async def stream_events_async(job_id: int, timeout: float = 3600.0):
    """Async generator for FastAPI StreamingResponse."""
    for line in stream_events(job_id, timeout=timeout):
        yield line
        await asyncio.sleep(0)
