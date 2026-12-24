"""Background job engine.

Runs scans/exports/processing in worker threads, tracks status in the app DB,
streams progress events to the UI over SSE, supports cancellation AND pause,
and dispatches enabled schedules.

JobControl is shared between the API and the worker thread:
  * control.cancel  -> cooperative cancellation (checked at every safe point)
  * control.pause   -> cooperative pause; workers block in wait_if_paused()
"""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app import db as appdb
from app.db import Job, utcnow


class JobControl:
    """Cancellation + pause flags for one running job."""

    def __init__(self) -> None:
        self.cancel = threading.Event()
        self.pause = threading.Event()

    # -- compatibility with threading.Event consumers (is_set) --
    def is_set(self) -> bool:
        return self.cancel.is_set()

    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def wait_if_paused(self, poll: float = 0.3) -> None:
        """Block while the job is paused (returns immediately when cancelled)."""
        while self.pause.is_set() and not self.cancel.is_set():
            time.sleep(poll)


_JOB_CONTROLS: dict[int, JobControl] = {}
_EVENT_QUEUES: dict[int, list[dict[str, Any]]] = {}
_LOCK = threading.Lock()
_ACTIVE_JOBS: set[int] = set()
_SCHEDULER_STARTED = False


def push_event(job_id: int, event: dict[str, Any]) -> None:
    with _LOCK:
        q = _EVENT_QUEUES.get(job_id)
        if q is None:
            q = _EVENT_QUEUES[job_id] = []
        q.append(event)
        if len(q) > 2000:
            del q[:1000]


def get_events(job_id: int) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_EVENT_QUEUES.get(job_id, []))


def register_job_events(job_id: int) -> list[dict[str, Any]]:
    with _LOCK:
        return _EVENT_QUEUES.setdefault(job_id, [])


def is_running(job_id: int) -> bool:
    return job_id in _ACTIVE_JOBS


def control_for(job_id: int) -> Optional[JobControl]:
    with _LOCK:
        return _JOB_CONTROLS.get(job_id)


def is_paused(job_id: int) -> bool:
    c = control_for(job_id)
    return bool(c and c.pause.is_set())


def _update(job: Job, **kw) -> None:
    for k, v in kw.items():
        setattr(job, k, v)


def submit(
    job_type: str,
    source: str,
    params: dict[str, Any],
    fn: Callable[[int, Callable[[dict], None], JobControl], dict[str, Any]],
) -> int:
    """Create a Job row and run `fn(on_event, control)` in a thread."""
    with appdb.SessionLocal() as s:
        job = Job(type=job_type, source=source, status="queued", params_json=params or {})
        s.add(job)
        s.commit()
        job_id = job.id

    def runner():
        control = JobControl()
        with _LOCK:
            _JOB_CONTROLS[job_id] = control
            _ACTIVE_JOBS.add(job_id)
            _EVENT_QUEUES.setdefault(job_id, [])

        def on_event(ev: dict) -> None:
            push_event(job_id, ev)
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
            result = fn(job_id, on_event, control)
            cancelled = control.cancel.is_set()
            with appdb.SessionLocal() as s2:
                j = s2.get(Job, job_id)
                if j:
                    _update(j,
                            status="cancelled" if cancelled else "done",
                            progress=100.0 if not cancelled else j.progress,
                            result_json=result or {},
                            message=(result or {}).get("message", j.message),
                            finished_at=utcnow())
                    s2.commit()
            push_event(job_id, {"kind": "job_end",
                                "status": "cancelled" if cancelled else "done"})
        except Exception as exc:
            cancelled = control.cancel.is_set()
            if cancelled:
                # cancellation surfaced as an exception (e.g. StopRun /
                # InterruptedError bubbling out) -> it is a cancel, not a failure
                with appdb.SessionLocal() as s2:
                    j = s2.get(Job, job_id)
                    if j:
                        _update(j, status="cancelled", finished_at=utcnow())
                        s2.commit()
                push_event(job_id, {"kind": "job_end", "status": "cancelled"})
            else:
                err = f"{type(exc).__name__}: {exc}"
                with appdb.SessionLocal() as s2:
                    j = s2.get(Job, job_id)
                    if j:
                        _update(j, status="failed",
                                error=f"{err}\n{traceback.format_exc()}"[-4000:],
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
                        j.finished_at = utcnow()
                        s2.commit()
            with _LOCK:
                _JOB_CONTROLS.pop(job_id, None)
                _ACTIVE_JOBS.discard(job_id)
                # NOTE: the event queue is kept so (re)connecting SSE clients
                # still receive the terminal job_end event.

    threading.Thread(target=runner, name=f"job-{job_id}", daemon=True).start()
    return job_id


def cancel(job_id: int) -> bool:
    c = control_for(job_id)
    if not c:
        return False
    c.pause.clear()  # a paused job must still be cancellable
    c.cancel.set()
    push_event(job_id, {"kind": "cancel_requested"})
    appdb.audit("job.cancel", f"job={job_id}")
    return True


def pause(job_id: int) -> bool:
    c = control_for(job_id)
    if not c or c.cancel.is_set():
        return False
    c.pause.set()
    push_event(job_id, {"kind": "paused"})
    appdb.audit("job.pause", f"job={job_id}")
    return True


def resume(job_id: int) -> bool:
    c = control_for(job_id)
    if not c:
        return False
    c.pause.clear()
    push_event(job_id, {"kind": "resumed"})
    appdb.audit("job.resume", f"job={job_id}")
    return True


def delete_job(job_id: int) -> None:
    with appdb.SessionLocal() as s:
        j = s.get(Job, job_id)
        if j:
            if job_id in _ACTIVE_JOBS:
                raise ValueError("Cannot delete a running job; cancel it first")
            s.delete(j)
            s.commit()
    with _LOCK:
        _EVENT_QUEUES.pop(job_id, None)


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
