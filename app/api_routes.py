"""FastAPI application: REST API + SSE + static UI."""
from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import config as appconfig
from app import db as appdb
from app import jobs as jobmod
from app import process as procmgr
from app import __version__
from app.collectors import registry
from app.db import AuditLog, Dataset, Job, ProcessingRun, Schedule, Setting
from app.sse import stream_events_async

STATIC_DIR = Path(__file__).resolve().parent / "static"
app = FastAPI(title="MedData Collector", version=__version__,
              description="Medical data collection & processing platform")


# ── lifecycle ──────────────────────────────────────────────────────
@app.on_event("startup")
def _startup() -> None:
    appconfig.ensure_dirs()
    appdb.init_db()
    jobmod.start_scheduler()
    appdb.audit("app.start", "API server started")


# ── helpers ────────────────────────────────────────────────────────
def _json(data, status: int = 200):
    return JSONResponse(status_code=status, content=json.loads(json.dumps(data, default=str)))


def _job_dict(j: Job) -> dict[str, Any]:
    return {
        "id": j.id, "type": j.type, "source": j.source, "status": j.status,
        "progress": round(float(j.progress or 0), 1), "message": j.message or "",
        "params": j.params_json or {}, "result": j.result_json or {},
        "error": j.error or "", "created_at": j.created_at, "started_at": j.started_at,
        "finished_at": j.finished_at, "running": jobmod.is_running(j.id),
        "paused": jobmod.is_paused(j.id),
    }


def _safe_path(raw: str) -> Path:
    """Resolve a path and confine it to the app data/output roots."""
    p = Path(raw).resolve()
    roots = [appconfig.DATA_DIR.resolve(), appconfig.OUTPUT_DIR.resolve()]
    for r in roots:
        if p == r or r in p.parents:
            return p
    raise HTTPException(403, "Path outside of data/output directories")


def _collectors_dict() -> list[dict[str, Any]]:
    out = []
    for c in registry.list_collectors():
        st = c.get_status()
        out.append({"name": c.name, "title": c.title, "description": c.description,
                    "version": c.version, "base_url": c.base_url,
                    "status": st, "ok": bool(st.get("ok"))})
    return out


# ── stage-1 job builders ───────────────────────────────────────────
def build_scan_job(params: dict[str, Any]):
    """Returns fn(job_id, on_event, control) -> result, bound to params."""
    source = params.get("source", "kvno")
    mode = params.get("mode", "auto")

    def fn(job_id: int, on_event, control) -> dict[str, Any]:
        on_event({"kind": "message", "message": f"Starting {source} scan ({mode})..."})
        collector = registry.get_collector(source)
        result = collector.start_scan(params, on_event=on_event, cancel_event=control)
        # register finished scan as a dataset so stage 2 can use it
        _register_raw_dataset(result, source)
        return result

    return fn


def build_export_job(params: dict[str, Any]):
    source = params.get("source", "kvno")
    scan_id = params["scan_id"]

    def fn(job_id: int, on_event, control) -> dict[str, Any]:
        on_event({"kind": "message", "message": f"Exporting {scan_id}..."})
        collector = registry.get_collector(source)
        result = collector.export_scan(scan_id)
        on_event({"kind": "message", "message": f"Exported to {result.get('output')}"})
        return result

    return fn


def build_process_job(params: dict[str, Any]):
    def fn(job_id: int, on_event, control) -> dict[str, Any]:
        with appdb.SessionLocal() as s:
            run = ProcessingRun(
                dataset_id=int(params["dataset_id"]),
                status="running",
                options_json=(params.get("options") or {}),
            )
            s.add(run)
            s.commit()
            run_id = run.id
        try:
            result = procmgr.process_dataset(
                int(params["dataset_id"]), on_event=on_event,
                cancel_event=control, params=params, run_id=run_id)
            on_event({"kind": "progress", "progress": 100.0})
            return result
        except InterruptedError:
            with appdb.SessionLocal() as s:
                run = s.get(ProcessingRun, run_id)
                if run:
                    run.status = "cancelled"
                    s.commit()
            raise
        except Exception as exc:
            with appdb.SessionLocal() as s:
                run = s.get(ProcessingRun, run_id)
                if run:
                    run.status = "failed"
                    run.error = str(exc)
                    s.commit()
            raise

    return fn


def build_raw_export_job(params: dict[str, Any]):
    scan_id = params["scan_id"]

    def fn(job_id: int, on_event, control) -> dict[str, Any]:
        on_event({"kind": "message", "message": f"Raw export for {scan_id}..."})
        result = procmgr.export_raw_from_kvno(scan_id, on_event=on_event)
        on_event({"kind": "progress", "progress": 100.0})
        return result

    return fn


def _register_raw_dataset(result: dict[str, Any], source: str) -> None:
    """After a scan, make its master table importable for stage 2."""
    try:
        output = Path(result.get("output", ""))
        master = output / "master.csv"
        if not master.exists():
            return
        from app.process import load_dataset
        df = load_dataset(str(master))
        with appdb.SessionLocal() as s:
            existing = s.query(Dataset).filter(Dataset.file_path == str(master)).first()
            if existing:
                return
            s.add(Dataset(
                name=f"{source} master {result.get('scan_id', '')}",
                filename="master.csv", file_path=str(master), file_format="csv",
                rows=int(len(df)), columns=int(df.shape[1]),
                columns_json=[str(c) for c in df.columns], status="uploaded"))
            s.commit()
    except Exception:
        pass


# ══════════════════ UI ══════════════════
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(STATIC_DIR / "index.html")


# ══════════════════ SYSTEM ══════════════════
@app.get("/api/health")
def health():
    return {"ok": True, "service": "meddata", "version": __version__,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}


@app.get("/api/overview")
def overview():
    with appdb.SessionLocal() as s:
        jobs = s.query(Job).order_by(Job.id.desc()).limit(5).all()
        job_counts = {}
        for st in ("queued", "running", "done", "failed", "cancelled"):
            job_counts[st] = s.query(Job).filter(Job.status == st).count()
        n_datasets = s.query(Dataset).count()
        n_audit = s.query(AuditLog).count()
        n_schedules = s.query(Schedule).filter(Schedule.enabled == 1).count()
        datasets = s.query(Dataset).order_by(Dataset.id.desc()).limit(5).all()

    # stage-1 raw store stats
    raw_scans = 0
    raw_size = 0
    out_scans = 0
    out_size = 0
    if appconfig.KVNO_STATE_DB.exists():
        import sqlite3
        try:
            con = sqlite3.connect(f"file:{appconfig.KVNO_STATE_DB}?mode=ro", uri=True)
            raw_scans = con.execute("SELECT COUNT(*) FROM scans").fetchone()[0]
            con.close()
        except Exception:
            pass
    for d in (appconfig.KVNO_DATA_DIR, appconfig.OUTPUT_DIR):
        if d.exists():
            for p in d.rglob("*"):
                if p.is_file():
                    try:
                        raw_size += p.stat().st_size
                    except OSError:
                        pass
    if appconfig.OUTPUT_DIR.exists():
        out_scans = sum(1 for p in appconfig.OUTPUT_DIR.iterdir() if p.is_dir())

    return {
        "collectors": _collectors_dict(),
        "raw": {"scans": raw_scans, "output_dirs": out_scans,
                "size_mb": round(raw_size / 1e6, 2)},
        "jobs": job_counts,
        "recent_jobs": [_job_dict(j) for j in jobs],
        "datasets": n_datasets,
        "recent_datasets": [
            {"id": d.id, "name": d.name, "rows": d.rows, "columns": d.columns,
             "status": d.status, "created_at": d.created_at} for d in datasets],
        "audit_count": n_audit,
        "active_schedules": n_schedules,
    }


# ══════════════════ COLLECTORS (stage 1) ══════════════════
@app.get("/api/collectors")
def collectors():
    return _collectors_dict()


@app.get("/api/collectors/{name}/status")
def collector_status(name: str):
    try:
        c = registry.get_collector(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return c.get_status()


@app.post("/api/collectors/{name}/test")
def collector_test(name: str):
    try:
        c = registry.get_collector(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    res = c.test_connection()
    appdb.audit("collector.test", f"{name}: {res}")
    return res


@app.post("/api/collectors/{name}/scan")
def start_scan(name: str, payload: dict = Body(default={})):
    try:
        registry.get_collector(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    params = dict(payload or {})
    params["source"] = name
    job_id = jobmod.submit("scan", name, params, build_scan_job(params))
    appdb.audit("scan.start", f"{name} mode={params.get('mode', 'auto')} job={job_id}")
    return {"job_id": job_id}


@app.post("/api/scans/{source}/{scan_id}/export")
def export_scan(source: str, scan_id: str):
    try:
        registry.get_collector(source)
    except ValueError as e:
        raise HTTPException(404, str(e))
    params = {"source": source, "scan_id": scan_id}
    job_id = jobmod.submit("export", source, params, build_export_job(params))
    appdb.audit("scan.export", f"{source}/{scan_id} job={job_id}")
    return {"job_id": job_id}


@app.post("/api/scans/{source}/{scan_id}/raw-export")
def raw_export_scan(source: str, scan_id: str):
    params = {"source": source, "scan_id": scan_id}
    job_id = jobmod.submit("export", source, params, build_raw_export_job(params))
    appdb.audit("scan.raw_export", f"{source}/{scan_id} job={job_id}")
    return {"job_id": job_id}


@app.get("/api/scans/{source}")
def list_scans(source: str):
    try:
        c = registry.get_collector(source)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return c.list_scans()


@app.get("/api/scans/{source}/{scan_id}/report")
def scan_report(source: str, scan_id: str):
    path = appconfig.OUTPUT_DIR / scan_id / "report.json"
    if not path.exists():
        raise HTTPException(404, "Report not found (run an export first)")
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/scans/{source}/{scan_id}/preview")
def scan_preview(source: str, scan_id: str, table: str = "records",
                 limit: int = 50, offset: int = 0):
    if table not in ("records", "unresolved", "master"):
        raise HTTPException(400, "table must be records|unresolved|master")
    path = appconfig.OUTPUT_DIR / scan_id / f"{table}.csv"
    if not path.exists():
        raise HTTPException(404, f"{table}.csv not found (run an export first)")
    df = procmgr.load_dataset(str(path))
    offset = max(0, offset)
    page = df.iloc[offset:offset + limit]
    cols = [str(c) for c in df.columns]
    return {
        "columns": cols, "total": int(len(df)), "offset": offset, "limit": limit,
        "rows": json.loads(page.to_json(orient="records", date_format="iso")),
    }


# ══════════════════ FILES ══════════════════
@app.get("/api/files")
def list_files(dir: str = ""):
    base = appconfig.OUTPUT_DIR if not dir else _safe_path(dir)
    if not base.exists():
        return {"dir": str(base), "entries": []}
    entries = []
    for p in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        try:
            st = p.stat()
            entries.append({"name": p.name, "is_dir": p.is_dir(),
                            "size": st.st_size, "path": str(p),
                            "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc)
                            .isoformat(timespec="seconds")})
        except OSError:
            continue
    return {"dir": str(base), "entries": entries}


@app.get("/api/download")
def download(path: str = Query(...), inline: bool = False):
    p = _safe_path(path)
    if not p.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(p, filename=p.name,
                        media_type="application/octet-stream",
                        content_disposition_type="inline" if inline else "attachment")


# ══════════════════ JOBS ══════════════════
@app.get("/api/jobs")
def jobs_list(limit: int = 50):
    with appdb.SessionLocal() as s:
        rows = s.query(Job).order_by(Job.id.desc()).limit(min(limit, 200)).all()
        return [_job_dict(j) for j in rows]


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: int):
    with appdb.SessionLocal() as s:
        j = s.get(Job, job_id)
    if j is None:
        raise HTTPException(404, "Job not found")
    return _job_dict(j)


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: int):
    with appdb.SessionLocal() as s:
        if s.get(Job, job_id) is None:
            raise HTTPException(404, "Job not found")
    jobmod.register_job_events(job_id)
    return StreamingResponse(
        stream_events_async(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: int):
    if not jobmod.cancel(job_id):
        raise HTTPException(409, "Job is not running")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/pause")
def job_pause(job_id: int):
    if not jobmod.pause(job_id):
        raise HTTPException(409, "Job is not running or already cancelled")
    return {"ok": True, "paused": True}


@app.post("/api/jobs/{job_id}/resume")
def job_resume(job_id: int):
    if not jobmod.resume(job_id):
        raise HTTPException(409, "Job not found or already finished")
    return {"ok": True, "paused": False}


@app.delete("/api/jobs/{job_id}")
def job_delete(job_id: int):
    try:
        jobmod.delete_job(job_id)
    except ValueError as e:
        raise HTTPException(409, str(e))
    appdb.audit("job.delete", f"job={job_id}")
    return {"ok": True}


# ══════════════════ DATASETS / PROCESSING (stage 2) ══════════════════
@app.post("/api/datasets/upload")
def upload_dataset(file: UploadFile = File(...)):
    from app.process import load_dataset
    safe_name = Path(file.filename or "upload.csv").name
    if Path(safe_name).suffix.lower() not in procmgr.VALID_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type. Allowed: {sorted(procmgr.VALID_EXTENSIONS)}")
    dest = appconfig.DATA_DIR / "uploads" / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        df = load_dataset(str(dest))
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, f"Could not read file: {exc}")
    with appdb.SessionLocal() as s:
        ds = Dataset(name=safe_name, filename=safe_name, file_path=str(dest),
                     file_format=dest.suffix.lstrip(".").lower(),
                     rows=int(len(df)), columns=int(df.shape[1]),
                     columns_json=[str(c) for c in df.columns], status="uploaded")
        s.add(ds)
        s.commit()
        ds_id = ds.id
    appdb.audit("dataset.upload", f"{safe_name} rows={len(df)} cols={df.shape[1]}")
    return {"id": ds_id, "name": safe_name, "rows": int(len(df)),
            "columns": int(df.shape[1]), "column_names": [str(c) for c in df.columns]}


@app.get("/api/datasets")
def datasets_list():
    with appdb.SessionLocal() as s:
        rows = s.query(Dataset).order_by(Dataset.id.desc()).all()
        return [{"id": d.id, "name": d.name, "filename": d.filename,
                 "file_format": d.file_format, "rows": d.rows, "columns": d.columns,
                 "column_names": d.columns_json, "status": d.status,
                 "created_at": d.created_at} for d in rows]


@app.delete("/api/datasets/{ds_id}")
def dataset_delete(ds_id: int):
    with appdb.SessionLocal() as s:
        d = s.get(Dataset, ds_id)
        if d is None:
            raise HTTPException(404, "Dataset not found")
        path = Path(d.file_path)
        s.delete(d)
        s.commit()
    if path.exists() and appconfig.DATA_DIR.resolve() in path.resolve().parents:
        try:
            path.unlink()
        except OSError:
            pass
    appdb.audit("dataset.delete", f"id={ds_id}")
    return {"ok": True}


@app.post("/api/process")
def start_processing(payload: dict = Body(default={})):
    if not payload.get("dataset_id"):
        raise HTTPException(400, "dataset_id is required")
    with appdb.SessionLocal() as s:
        if s.get(Dataset, int(payload["dataset_id"])) is None:
            raise HTTPException(404, "Dataset not found")
    params = dict(payload)
    job_id = jobmod.submit("processing", "pipeline", params, build_process_job(params))
    appdb.audit("process.start", f"dataset={payload['dataset_id']} job={job_id}")
    return {"job_id": job_id}


@app.post("/api/process/file")
def start_processing_file(payload: dict = Body(default={})):
    """Process a raw output file directly (path confined to output/ or data/)."""
    if not payload.get("path"):
        raise HTTPException(400, "path is required")
    p = _safe_path(payload["path"])
    if not p.is_file():
        raise HTTPException(404, "File not found")
    params = dict(payload)
    params["dataset_id"] = 0
    # register as a transient dataset so the pipeline code stays uniform
    from app.process import load_dataset
    try:
        df = load_dataset(str(p))
    except Exception as exc:
        raise HTTPException(400, f"Could not read file: {exc}")
    with appdb.SessionLocal() as s:
        ds = Dataset(name=p.name, filename=p.name, file_path=str(p),
                     file_format=p.suffix.lstrip(".").lower(),
                     rows=int(len(df)), columns=int(df.shape[1]),
                     columns_json=[str(c) for c in df.columns], status="uploaded")
        s.add(ds)
        s.commit()
        params["dataset_id"] = ds.id
    job_id = jobmod.submit("processing", "pipeline", params, build_process_job(params))
    appdb.audit("process.start_file", f"{p.name} job={job_id}")
    return {"job_id": job_id}


@app.get("/api/process/preview")
def process_preview(path: str = "", limit: int = 50, offset: int = 0):
    """Preview any data file (csv/xlsx/parquet/json) under data/ or output/."""
    if not path:
        raise HTTPException(400, "path is required")
    p = _safe_path(path)
    if not p.is_file():
        raise HTTPException(404, "File not found")
    try:
        df = procmgr.load_dataset(str(p))
    except Exception as exc:
        raise HTTPException(400, f"Could not read file: {exc}")
    offset = max(0, offset)
    page = df.iloc[offset:offset + max(1, min(limit, 500))]
    return {
        "columns": [str(c) for c in df.columns],
        "total": int(len(df)), "offset": offset, "limit": limit,
        "rows": json.loads(page.to_json(orient="records", date_format="iso")),
    }


@app.get("/api/process/runs")
def processing_runs(limit: int = 20):
    with appdb.SessionLocal() as s:
        rows = s.query(ProcessingRun).order_by(ProcessingRun.id.desc()).limit(limit).all()
        return [{"id": r.id, "dataset_id": r.dataset_id, "status": r.status,
                 "stats": r.stats_json, "output_dir": r.output_dir, "error": r.error,
                 "created_at": r.created_at, "finished_at": r.finished_at} for r in rows]


# ══════════════════ SETTINGS ══════════════════
@app.get("/api/settings")
def get_settings():
    with appdb.SessionLocal() as s:
        rows = s.query(Setting).all()
        out: dict[str, Any] = {}
        for r in rows:
            v = r.value
            if v in ("True", "False"):
                out[r.key] = v == "True"
            else:
                try:
                    out[r.key] = float(v) if "." in v else int(v)
                except ValueError:
                    out[r.key] = v
        return out


@app.post("/api/settings")
def update_settings(payload: dict = Body(default={})):
    known = appconfig.DEFAULT_SETTINGS
    changed = {}
    for k, v in payload.items():
        if k not in known:
            continue
        # coerce to the default's type
        ref = known[k]
        try:
            if isinstance(ref, bool):
                v = bool(v)
            elif isinstance(ref, int) and not isinstance(ref, bool):
                v = int(v)
            elif isinstance(ref, float):
                v = float(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Invalid value for {k}: {v!r}")
        appdb.set_setting(k, v)
        changed[k] = v
    appdb.audit("settings.update", json.dumps(changed, default=str))
    return {"ok": True, "changed": changed}


# ══════════════════ SCHEDULES ══════════════════
@app.get("/api/schedules")
def schedules_list():
    with appdb.SessionLocal() as s:
        rows = s.query(Schedule).order_by(Schedule.id).all()
        return [{"id": r.id, "name": r.name, "source": r.source, "mode": r.mode,
                 "interval_hours": r.interval_hours, "enabled": bool(r.enabled),
                 "params": r.params_json, "last_run": r.last_run,
                 "next_run": r.next_run, "created_at": r.created_at} for r in rows]


@app.post("/api/schedules")
def schedule_create(payload: dict = Body(default={})):
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    interval = float(payload.get("interval_hours") or 24)
    if interval < 1:
        raise HTTPException(400, "interval_hours must be >= 1")
    with appdb.SessionLocal() as s:
        sch = Schedule(
            name=name, source=payload.get("source", "kvno"),
            mode=payload.get("mode", "auto"), interval_hours=interval,
            enabled=1 if payload.get("enabled", True) else 0,
            params_json=payload.get("params") or {},
            next_run=datetime.now(timezone.utc) + timedelta(hours=interval),
        )
        s.add(sch)
        s.commit()
        sid = sch.id
    appdb.audit("schedule.create", f"{name} every {interval}h")
    return {"id": sid}


@app.put("/api/schedules/{sid}")
def schedule_update(sid: int, payload: dict = Body(default={})):
    with appdb.SessionLocal() as s:
        sch = s.get(Schedule, sid)
        if sch is None:
            raise HTTPException(404, "Schedule not found")
        if "name" in payload:
            sch.name = str(payload["name"])
        if "interval_hours" in payload:
            iv = float(payload["interval_hours"])
            if iv < 1:
                raise HTTPException(400, "interval_hours must be >= 1")
            sch.interval_hours = iv
            sch.next_run = datetime.now(timezone.utc) + timedelta(hours=iv)
        if "enabled" in payload:
            sch.enabled = 1 if payload["enabled"] else 0
        if "mode" in payload:
            sch.mode = str(payload["mode"])
        if "params" in payload:
            sch.params_json = payload["params"]
        s.commit()
    appdb.audit("schedule.update", f"id={sid}")
    return {"ok": True}


@app.delete("/api/schedules/{sid}")
def schedule_delete(sid: int):
    with appdb.SessionLocal() as s:
        sch = s.get(Schedule, sid)
        if sch is None:
            raise HTTPException(404, "Schedule not found")
        s.delete(sch)
        s.commit()
    appdb.audit("schedule.delete", f"id={sid}")
    return {"ok": True}


@app.post("/api/schedules/{sid}/run")
def schedule_run_now(sid: int):
    with appdb.SessionLocal() as s:
        sch = s.get(Schedule, sid)
        if sch is None:
            raise HTTPException(404, "Schedule not found")
        params = dict(sch.params_json or {})
        params["source"] = sch.source
        params.setdefault("mode", sch.mode)
    job_id = jobmod.submit("scan", params.get("source", "kvno"), params,
                           build_scan_job(params))
    appdb.audit("schedule.run_now", f"id={sid} job={job_id}")
    return {"job_id": job_id}


# ══════════════════ AUDIT ══════════════════
@app.get("/api/audit")
def audit_list(limit: int = 100):
    with appdb.SessionLocal() as s:
        rows = s.query(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500)).all()
        return [{"id": r.id, "action": r.action, "detail": r.detail,
                 "created_at": r.created_at} for r in rows]


# ── static assets ──────────────────────────────────────────────────
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
