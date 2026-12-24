"""Stage 2: processing pipeline for raw datasets.

Turns a raw dataset (CSV / Excel / Parquet / JSON) into clean, validated and
de-duplicated data and exports it as Parquet, SQL, CSV and Excel.

Options (all optional):
  drop_duplicates       remove duplicate rows (default on)
  drop_columns          comma-separated columns to drop
  rename_columns        JSON {"old": "new", ...}
  strip_strings         trim whitespace in string columns (default on)
  to_snake_case         lowercase snake_case column names (default off)
  numeric_columns       force these columns to numeric (coerce errors -> NaN)
  date_columns          try parsing these columns to datetimes
  fill_na               value used to fill remaining NaN (empty = leave as is)
  output_formats        CSV, PARQUET, SQL, EXCEL (all by default)
  sheet_name            Excel sheet name
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd

from app import config as appconfig
from app import db as appdb

ALL_FORMATS = ("CSV", "PARQUET", "SQL", "EXCEL")
VALID_EXTENSIONS = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".parquet", ".json"}


# ── loading ────────────────────────────────────────────────────────
def load_dataset(file_path: str) -> pd.DataFrame:
    p = Path(file_path)
    ext = p.suffix.lower()
    if ext in (".csv", ".tsv", ".txt"):
        # detect delimiter from the header line
        head = p.open(encoding="utf-8-sig", errors="replace", newline="").readline()
        delim = max((",", ";", "\t"), key=lambda d: head.count(d))
        return pd.read_csv(p, sep=delim, encoding="utf-8-sig")
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(p)
    if ext == ".parquet":
        return pd.read_parquet(p)
    if ext == ".json":
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, list):
                    data = v
                    break
            else:
                data = [data]
        return pd.DataFrame(data)
    raise ValueError(f"Unsupported file type: {ext}")


def load_dataset_any(path_or_id: str | int) -> pd.DataFrame:
    """Load by dataset id (app DB) or by direct file path."""
    if str(path_or_id).isdigit():
        with appdb.SessionLocal() as s:
            ds = s.get(appdb.Dataset, int(path_or_id))
        if ds is None:
            raise ValueError(f"Dataset {path_or_id} not found")
        return load_dataset(ds.file_path)
    return load_dataset(str(path_or_id))


# ── cleaning ───────────────────────────────────────────────────────
def snake_case(name: str) -> str:
    s = re.sub(r"[^\w\s\u00c0-\u024f]", " ", str(name))
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    s = re.sub(r"[\s]+", "_", s.strip().casefold())
    return re.sub(r"_{2,}", "_", s).strip("_")


def parse_options(options: dict[str, Any] | None) -> dict[str, Any]:
    o = dict(options or {})

    def _csv(v):
        if not v:
            return []
        if isinstance(v, (list, tuple)):
            return [str(x).strip() for x in v if str(x).strip()]
        return [c.strip() for c in str(v).replace("\n", ",").split(",") if c.strip()]

    fmts = [f.strip().upper() for f in _csv(o.get("output_formats", ",".join(ALL_FORMATS)))]
    return {
        "drop_duplicates": bool(o.get("drop_duplicates", True)),
        "dedupe_on": _csv(o.get("dedupe_on")),
        "drop_columns": _csv(o.get("drop_columns")),
        "rename_columns": o.get("rename_columns") if isinstance(o.get("rename_columns"), dict) else {},
        "strip_strings": bool(o.get("strip_strings", True)),
        "to_snake_case": bool(o.get("to_snake_case", False)),
        "numeric_columns": _csv(o.get("numeric_columns")),
        "date_columns": _csv(o.get("date_columns")),
        "fill_na": None if o.get("fill_na") in (None, "") else o.get("fill_na"),
        "output_formats": [f for f in ALL_FORMATS if f in fmts] or list(ALL_FORMATS),
        "sheet_name": str(o.get("sheet_name") or "processed"),
    }


def apply_cleaning(df: pd.DataFrame, opts: dict[str, Any],
                   on_stage: Optional[Callable[[dict], None]] = None) -> tuple[pd.DataFrame, dict]:
    stats: dict[str, Any] = {
        "rows_in": int(len(df)),
        "columns_in": int(df.shape[1]),
        "stages": [],
    }

    def stage(name: str, extra: dict | None = None):
        stats["stages"].append({"step": name, "rows": int(len(df)), **(extra or {})})
        if on_stage:
            on_stage({"kind": "stage", "step": name, "rows": int(len(df)), **(extra or {})})

    df = df.copy()

    if opts["strip_strings"]:
        for c in df.columns:
            if df[c].dtype == object:
                df[c] = df[c].map(lambda v: v.strip() if isinstance(v, str) else v)
        stage("strip_strings")

    if opts["to_snake_case"]:
        df.columns = [snake_case(c) for c in df.columns]
        stage("snake_case_columns")

    df = df.rename(columns={k: v for k, v in opts["rename_columns"].items() if k in df.columns})
    if opts["rename_columns"]:
        stage("rename_columns")

    drop_cols = [c for c in opts["drop_columns"] if c in df.columns]
    if drop_cols:
        df = df.drop(columns=drop_cols)
        stage("drop_columns", {"dropped": drop_cols})

    for c in opts["numeric_columns"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    parsed_dates = []
    for c in opts["date_columns"]:
        if c in df.columns:
            before = df[c].copy()
            df[c] = pd.to_datetime(df[c], errors="coerce", utc=False)
            parsed_dates.append({"column": c, "parsed": int(df[c].notna().sum()),
                                 "was_string": int(before.map(lambda v: isinstance(v, str)).sum())})
    if parsed_dates:
        stage("date_columns", {"parsed": parsed_dates})

    if opts["drop_duplicates"]:
        subset = [c for c in opts["dedupe_on"] if c in df.columns] or None
        before = len(df)
        df = df.drop_duplicates(subset=subset)
        stats["duplicates_removed"] = before - len(df)
        stage("drop_duplicates", {"removed": stats["duplicates_removed"]})

    if opts["fill_na"] is not None:
        df = df.fillna(opts["fill_na"])
        stage("fill_na", {"value": opts["fill_na"]})

    stats["rows_out"] = int(len(df))
    stats["columns_out"] = int(df.shape[1])
    stats["duplicate_columns"] = int(df.columns.duplicated().sum())
    return df, stats


# ── export ─────────────────────────────────────────────────────────
def export_dataframe(df: pd.DataFrame, out_dir: Path, name: str,
                     formats: list[str], sheet_name: str,
                     sql_target: Path | None = None) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Any] = {}

    if "CSV" in formats:
        p = out_dir / f"{name}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        written["csv"] = str(p)

    if "PARQUET" in formats:
        p = out_dir / f"{name}.parquet"
        df.astype("string").to_parquet(p, index=False)
        written["parquet"] = str(p)

    if "EXCEL" in formats:
        p = out_dir / f"{name}.xlsx"
        xl = df.copy()
        xl = xl.astype(object).where(pd.notna(xl), None)
        with pd.ExcelWriter(p, engine="xlsxwriter") as w:
            xl.to_excel(w, sheet_name=sheet_name, index=False)
            book = w.book
            fmt = book.add_format({"valign": "top", "text_wrap": True})
            ws = w.sheets[sheet_name]
            for i, col in enumerate(xl.columns):
                try:
                    data_w = int(df[col].astype(str).str.len().quantile(0.95, interpolation="nearest"))
                except Exception:
                    data_w = 10
                width = max(10, min(40, max(len(str(col)), data_w)))
                ws.set_column(i, i, width, fmt)
        written["excel"] = str(p)

    if "SQL" in formats:
        p = out_dir / f"{name}.sql"
        target = sql_target or (out_dir / f"{name}.sqlite")
        if target.exists():
            target.unlink()
        con = sqlite3.connect(str(target))
        try:
            rows_written = df.to_sql(name, con, index=False, if_exists="replace")
        finally:
            con.close()
        with open(p, "w", encoding="utf-8") as f:
            f.write(f"-- {name}: {len(df)} rows\n")
            f.write(f"-- loaded into sqlite table '{name}' of {target.name}\n")
        written["sql"] = {"script": str(p), "database": str(target), "rows": rows_written}

    return written


# ── run ────────────────────────────────────────────────────────────
def process_dataset(
    dataset_id: int,
    on_event: Optional[Callable[[dict], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    params: Optional[dict[str, Any]] = None,
    run_id: Optional[int] = None,
) -> dict[str, Any]:
    def emit(ev: dict):
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    def cancelled():
        return bool(cancel_event and cancel_event.is_set())

    def pause_point():
        """Block while the job is paused (no-op when not supported)."""
        wait = getattr(cancel_event, "wait_if_paused", None)
        if wait:
            wait()

    with appdb.SessionLocal() as s:
        ds = s.get(appdb.Dataset, dataset_id)
        if ds is None:
            raise ValueError(f"Dataset {dataset_id} not found")
        ds_name = ds.name
        ds_path = ds.file_path

    if cancelled():
        raise InterruptedError("cancelled")
    pause_point()

    emit({"kind": "message", "message": f"Loading {ds_name}..."})
    df = load_dataset(ds_path)
    emit({"kind": "loaded", "rows": int(len(df)), "columns": int(df.shape[1])})

    opts = parse_options((params or {}).get("options") or (params or {}))
    if cancelled():
        raise InterruptedError("cancelled")
    pause_point()

    emit({"kind": "message", "message": "Cleaning and validating..."})
    df, stats = apply_cleaning(df, opts, on_stage=emit)

    if cancelled():
        raise InterruptedError("cancelled")
    pause_point()

    ts = datetime_stamp()
    out_dir = appconfig.DATA_DIR / "processed" / f"dataset_{dataset_id}_{ts}"
    if cancelled():
        raise InterruptedError("cancelled")
    pause_point()
    emit({"kind": "message", "message": f"Exporting {', '.join(opts['output_formats'])}..."})
    written = export_dataframe(df, out_dir, name=snake_case(ds_name) or "processed",
                               formats=opts["output_formats"], sheet_name=opts["sheet_name"])

    # preview for the UI
    preview_cols = [str(c) for c in df.columns[:30]]
    preview = json.loads(df[preview_cols].head(50).to_json(orient="records", date_format="iso"))

    result = {
        "dataset_id": dataset_id,
        "dataset_name": ds_name,
        "stats": stats,
        "options": opts,
        "files": written,
        "output_dir": str(out_dir),
        "preview_columns": [str(c) for c in df.columns],
        "preview": preview,
        "row_count": int(len(df)),
        "column_count": int(df.shape[1]),
    }

    with appdb.SessionLocal() as s:
        if run_id is None:
            run = appdb.ProcessingRun(dataset_id=dataset_id, status="done",
                                      options_json=opts, stats_json=stats,
                                      output_dir=str(out_dir), finished_at=appdb.utcnow())
            s.add(run)
        else:
            run = s.get(appdb.ProcessingRun, run_id)
            run.status = "done"
            run.stats_json = stats
            run.output_dir = str(out_dir)
            run.finished_at = appdb.utcnow()
        ds.status = "processed"
        s.commit()

    emit({"kind": "message", "message": f"Done: {stats['rows_out']} rows, {stats['columns_out']} columns"})
    return result


def datetime_stamp() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# ── batch: export raw master data to all formats ───────────────────
def export_raw_from_kvno(scan_id: str, on_event=None) -> dict[str, Any]:
    """Raw export (stage 1 output) for a KVNO scan in all four formats."""
    from app.collectors import kvno as kvno_mod

    def emit(ev):
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    emit({"kind": "message", "message": f"Exporting scan {scan_id}..."})
    collector = kvno_mod.Collector(kvno_mod.build_config({"mode": "export", "scan_id": scan_id}))
    try:
        collector.scan_id = scan_id
        report = collector.finalize()
        out = collector.export(report)
        return {"scan_id": scan_id, "output": str(out), "scope": report["scope"],
                "unique_records": report.get("unique_records")}
    finally:
        collector.close()
