"""Background job engine.

Runs scans/exports/processing in worker threads, tracks status in the app DB,
streams progress events to the UI over SSE, supports cancellation, and
dispatches enabled schedules.
"""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app import db as appdb
from app.db import Job, get_setting, utcnow

_CANCEL_EVENTS: dict[int, threading.Event] = {}
_EVENT_QUEUES: dict[int, list[dict[str, Any]]] = {}
_LOCK = threading.Lock()
_ACTIVE_JOBS: set[int] = set()
_SCHEDULER_STARTED = False


def push_event(job_id: int, event: dict[str, Any]) -> None:
    with _LOCK:
        q = _EVENT_QUEUES.get(job_id)
        if q is not None:
            q.append(event)
            if len(q) > 2000:
                del q[:1000]


def get_events(job_id: int) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_EVENT_QUEUES.get(job_id, []))


def register_job_events(job_id: int) -> list[dict[str, Any]]:
    with _LOCK:
        _EVENT_QUEUES.setdefault(job_id, [])
        return _EVENT_QUEUES[job_id]


def is_running(job_id: int) -> bool:
    return job_id in _ACTIVE_JOBS


def _update(job: Job, **kw) -> None:
    for k, v in kw.items():
        setattr(job, k, v)


def submit(
    job_type: str,
    source: str,
    params: dict[str, Any],
    fn: Callable[[int, Callable[[dict], None], threading.Event], dict[str, Any]],
) -> int:
    """Create a Job row and run `fn(on_event, cancel_event)` in a thread."""
    with appdb.SessionLocal() as s:
        job = Job(type=job_type, source=source, status="queued", params_json=params or {})
        s.add(job)
        s.commit()
        job_id = job.id

    def runner():
        cancel_event = threading.Event()
        with _LOCK:
            _CANCEL_EVENTS[job_id] = cancel_event
            _ACTIVE_JOBS.add(job_id)
            _EVENT_QUEUES.setdefault(job_id, [])

        def on_event(ev: dict) -> None:
            push_event(job_id, ev)
            # mirror useful progress fields into the job row
            if "progress" in ev or "message" in ev:
                with appdb.SessionLocal() as s2:
                    j = s2.get(Job, job_id)
                    if j:
                        if "progress" in ev:
                            try:
                                j.progress = float(ev["progress"])
                            except (TypeError, ValueError):
                                pass
                        if "message" in ev:
                            j.message = str(ev["message"])[:500]
                        s2.commit()

        started = False
        try:
            with appdb.SessionLocal() as s2:
                j = s2.get(Job, job_id)
                _update(j, status="running", started_at=utcnow())
                s2.commit()
            started = True
            result = fn(job_id, on_event, cancel_event)
            with appdb.SessionLocal() as s2:
                j = s2.get(Job, job_id)
                if j:
                    cancelled = cancel_event.is_set()
                    _update(j,
                            status="cancelled" if cancelled else "done",
                            progress=100.0 if not cancelled else j.progress,
                            result_json=result or {},
                            message=(result or {}).get("message", j.message),
                            finished_at=utcnow())
                    s2.commit()
            push_event(job_id, {"kind": "job_end", "status": "cancelled" if cancel_event.is_set() else "done"})
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            with appdb.SessionLocal() as s2:
                j = s2.get(Job, job_id)
                if j:
                    _update(j, status="failed", error=f"{err}\n{traceback.format_exc()}"[-4000:],
                            finished_at=utcnow())
                    s2.commit()
            push_event(job_id, {"kind": "job_end", "status": "failed", "error": err})
        finally:
            if not started:
                with appdb.SessionLocal() as s2:
                    j = s2.get(Job, job_id)
                    if j and j.status == "queued":
                        j.status = "failed"
                        j.error = "runner did not start"
                        s2.commit()
            with _LOCK:
                _CANCEL_EVENTS.pop(job_id, None)
                _ACTIVE_JOBS.discard(job_id)
                _EVENT_QUEUES.pop(job_id, None)

    threading.Thread(target=runner, name=f"job-{job_id}", daemon=True).start()
    return job_id


def cancel(job_id: int) -> bool:
    with _LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
    if ev:
        ev.set()
        appdb.audit("job.cancel", f"job={job_id}")
        return True
    return False


def delete_job(job_id: int) -> None:
    with appdb.SessionLocal() as s:
        j = s.get(Job, job_id)
        if j:
            if job_id in _ACTIVE_JOBS:
                raise ValueError("Cannot delete a running job; cancel it first")
            s.delete(j)
            s.commit()


def cleanup_stale_jobs() -> None:
    """Jobs left 'running' by a crashed/restarted process are marked failed."""
    with appdb.SessionLocal() as s:
        for j in s.query(Job).filter(Job.status == "running").all():
            if j.id not in _ACTIVE_JOBS:
                j.status = "failed"
                j.error = (j.error or "") + "\n[marked failed after restart]"
                j.finished_at = utcnow()
        for j in s.query(Job).filter(Job.status == "queued").all():
            if j.id not in _ACTIVE_JOBS:
                j.status = "failed"
                j.error = "job lost during restart"
        s.commit()


# ── scheduler ──────────────────────────────────────────────────────
def tick_schedules() -> None:
    from app.api_routes import build_scan_job  # local import: avoid cycles at load time

    with appdb.SessionLocal() as s:
        scheds = s.query(appdb.Schedule).filter(appdb.Schedule.enabled == 1).all()
        for sch in scheds:
            if sch.next_run and sch.next_run <= datetime.now(timezone.utc):
                appdb.audit("schedule.fire", f"{sch.name} (id={sch.id})")
                try:
                    submit("scan", sch.source, sch.params_json or {},
                           build_scan_job(sch.params_json or {}))
                except Exception as exc:
                    push_event(-1, {"kind": "schedule_error", "error": str(exc)})
                sch.last_run = utcnow()
                sch.next_run = datetime.now(timezone.utc) + timedelta(hours=sch.interval_hours or 24)
                s.commit()


def start_scheduler(interval: float = 30.0) -> None:
    global _SCHEDULER_STARTED
    if _SCHEDULER_STARTED:
        return
    _SCHEDULER_STARTED = True
    cleanup_stale_jobs()

    def loop():
        while True:
            try:
                tick_schedules()
            except Exception:
                pass
            time.sleep(interval)

    threading.Thread(target=loop, name="scheduler", daemon=True).start()
