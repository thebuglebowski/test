"""KVNO Arztsuche collector - adapted from the original standalone module.

Dependencies: requests, pandas (optional: pyarrow -> Parquet, XlsxWriter -> Excel)

Changes vs. the original script:
  * Config accepts explicit data/output dirs (used by the web app / Docker).
  * Collector emits progress events via on_event callback (for the UI / SSE).
  * Cancellation support via threading.Event.
  * Wrapped in the BaseCollector plugin interface.

Folders (all automatic):
  data/kvno/state.sqlite        state + profile cache (shared by all scans)
  data/kvno/raw/<scan_id>/      raw search pages
  data/kvno/raw/profiles/       raw profiles
  data/kvno/logs/  backups/
  output/<scan_id>/             deliverables (refreshed on every run)
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Optional

import pandas as pd
import requests

from app import config as app_config
from app.collectors.base import BaseCollector


# ═══════════════════════ 1. SETTINGS ═══════════════════════
@dataclass
class Config:
    mode: str = "auto"
    scan_id: str | None = None
    max_records: int | None = 1000
    allow_bulk: bool = False
    pilot_ceiling: int = 1000

    # search
    address: str = "Düsseldorf"
    lat: float = 51.2230411
    lng: float = 6.7824545
    near_km: int = 1000
    page_size: int = 10
    base_url: str = "https://arztsuche.kvno.de"

    # network
    sleep_seconds: float = 3.0
    timeout: tuple = (15, 60)
    max_retries: int = 2
    backoff_seconds: float = 10.0
    max_retry_after: float = 300
    max_consecutive_failures: int = 15
    second_pass: bool = True
    cooldown_seconds: float = 60

    # reuse cached profiles younger than N days (None = always reuse)
    profile_max_age_days: int | None = 30
    backups_keep: int = 5
    project_dir: Path = Path(os.environ.get("KVNO_PROJECT_DIR", Path.cwd())).resolve()
    data_dir_override: Path | None = None
    output_dir_override: Path | None = None

    @property
    def data_dir(self) -> Path:
        return self.data_dir_override or (self.project_dir / "data" / "kvno")

    @property
    def output_dir(self) -> Path:
        return self.output_dir_override or (self.project_dir / "output")

    def payload(self, page: int) -> dict:
        filters = ("fremdsprachen", "geschlecht", "fachgebiete", "schwerpunkte", "zusatzbezeichnung",
                   "behandlungsprogramm", "psychotherapieVerfahren", "barrierefreiheit",
                   "erreichbarkeitTag", "erreichbarkeitZeit")
        return {"searchText": "", "near": self.near_km, "address": self.address, "page": page,
                "pageSize": self.page_size, "UserLocation": {"Lat": self.lat, "Lng": self.lng},
                "filterModel": {f"{f}Filter": [] for f in filters}}

    @property
    def search_hash(self) -> str:
        p = self.payload(0)
        p.pop("page")
        return digest({"url": self.base_url, "search": p})[:16]

    def validate(self):
        if self.mode not in ("auto", "new", "resume", "retry", "export"):
            raise ValueError("mode must be auto | new | resume | retry | export")
        if self.max_records is not None and self.max_records < 1:
            raise ValueError("max_records must be >= 1 or None")
        if self.mode != "export" and not self.allow_bulk and (
                self.max_records is None or self.max_records > self.pilot_ceiling):
            raise ValueError(f"Pilot mode: max_records <= {self.pilot_ceiling}, or set allow_bulk=True")
        if self.sleep_seconds < 1:
            raise ValueError("sleep_seconds must be >= 1")


# ═══════════════════════ 2. HELPERS ═══════════════════════
RETRYABLE_STATUS = {429, 502, 503, 504}
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
BASE_COLUMNS = ["person_id", "first_name", "last_name", "location_id", "city", "match_status"]


class StopRun(Exception):
    """Stops collection; the report and export still happen."""


class TransientHTTP(Exception):
    def __init__(self, status, retry_after=None):
        super().__init__(f"HTTP {status}")
        self.retry_after = retry_after


def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def stamp(): return datetime.now().strftime("%Y%m%d_%H%M%S")
def dumps(v): return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
def digest(v): return hashlib.sha256(dumps(v).encode("utf-8")).hexdigest()


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def parse_retry_after(value):
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def make_logger(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("kvno")
    log.setLevel(logging.INFO)
    log.propagate = False
    for h in list(log.handlers):
        h.close(); log.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    for h in (logging.FileHandler(log_dir / f"run_{stamp()}.log", encoding="utf-8"),
              logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt); log.addHandler(h)
    return log


# ═══════════════════════ 3. DOMAIN LOGIC ═══════════════════════
def has_id(v): return v is not None and str(v).strip() not in ("", "0")
def norm(v): return " ".join(str(v if v is not None else "").casefold().split())


def address_key(o):
    street = f"{o.get('strasse') or ''} {o.get('hausnummer') or ''}"
    return (norm(street), norm(o.get("plz")), norm(o.get("ort")))


def relationship_key(s):
    loc = s.get("leistungsortId")
    if has_id(loc):
        return f"person:{s['id']}|location:{loc}"
    return f"person:{s['id']}|address:{digest(address_key(s))[:16]}"


def validate_search(data):
    if not isinstance(data, dict) or not isinstance(data.get("personList"), list):
        raise ValueError("Search response without personList")
    if type(data.get("totalCount")) is not int or data["totalCount"] < 0:
        raise ValueError("Invalid totalCount")
    if any(not isinstance(p, dict) or not has_id(p.get("id")) for p in data["personList"]):
        raise ValueError("Record without a valid id")
    return data


def validate_profile(data, pid):
    if not isinstance(data, dict) or str(data.get("personId")) != str(pid):
        raise ValueError(f"Profile mismatch for {pid}")
    if not isinstance(data.get("taetigkeiten") or [], list):
        raise ValueError("taetigkeiten is not a list")
    return data


def build_record(summary, profile, scan_id):
    pairs = [{"activity": {k: v for k, v in act.items() if k != "taetigkeitAnLeistungsorten"},
              "location": loc}
             for act in profile.get("taetigkeiten") or []
             for loc in act.get("taetigkeitAnLeistungsorten") or []]
    loc_id = summary.get("leistungsortId")
    if has_id(loc_id):
        matched = [p for p in pairs if str(p["location"].get("leistungsortId")) == str(loc_id)]
        how = "location_id"
    else:
        key = address_key(summary)
        matched = [p for p in pairs if all(key) and address_key(p["location"]) == key]
        how = "address"
    return {
        "person_id": str(summary["id"]),
        "first_name": summary.get("vorname") or profile.get("vorname"),
        "last_name": summary.get("nachname") or profile.get("nachname"),
        "location_id": str(loc_id) if has_id(loc_id) else None,
        "city": summary.get("ort"),
        "match_status": f"matched_by_{how}" if matched else f"no_{how}_match",
        "summary": summary, "matched_locations": matched, "profile": profile,
        "scan_id": scan_id, "processed_at": now(),
    }


# ═══════════════════════ 4. TABLE EXPORT ═══════════════════════
def flatten(value, prefix):
    out = {}
    def walk(v, path):
        if isinstance(v, dict) and v:
            for k, c in v.items(): walk(c, f"{path}.{k}")
        elif isinstance(v, list) and v:
            for i, c in enumerate(v): walk(c, f"{path}.{i}")
        else:
            out[path] = None if isinstance(v, (dict, list)) else v
    walk(value, prefix)
    return out


def table_row(record, **extra):
    row = {c: record.get(c) for c in BASE_COLUMNS} | extra
    row |= flatten(record["summary"], "summary")
    row |= flatten(record["matched_locations"], "matched")
    row["profile_json"] = dumps(record["profile"])
    return row


def write_tables(df: pd.DataFrame, folder: Path, name: str, log: logging.Logger):
    df.to_csv(folder / f"{name}.csv", index=False, sep=";", encoding="utf-8-sig")
    try:
        df.astype("string").to_parquet(folder / f"{name}.parquet", index=False)
    except Exception as exc:
        log.warning("Parquet skipped for %s (%s)", name, exc)
    try:
        xl = df.copy()
        for c in xl.columns:
            xl[c] = xl[c].map(lambda v: CONTROL_CHARS.sub("", v)[:32767] if isinstance(v, str) else v)
        xl.to_excel(folder / f"{name}.xlsx", index=False, engine="xlsxwriter",
                    engine_kwargs={"options": {"strings_to_formulas": False,
                                               "strings_to_urls": False,
                                               "strings_to_numbers": False}})
    except Exception as exc:
        log.warning("XLSX skipped for %s (%s)", name, exc)
    try:
        if len(df.columns):
            conn = sqlite3.connect(":memory:")
            try:
                df.to_sql(name, conn, if_exists="replace", index=False)
                dump = "\n".join(conn.iterdump())
            finally:
                conn.close()
            (folder / f"{name}.sql").write_text(dump + "\n", encoding="utf-8")
    except Exception as exc:
        log.warning("SQL skipped for %s (%s)", name, exc)
    log.info("EXPORT | %s | rows=%s | columns=%s", name, len(df), len(df.columns))


# ═══════════════════════ 5. HTTP ═══════════════════════
class Http:
    def __init__(self, cfg: Config, log: logging.Logger, control=None):
        self.cfg, self.log = cfg, log
        self.control = control          # JobControl | threading.Event | None
        self.session = requests.Session()
        self.session.headers["Accept"] = "application/json"
        self.last_finished = 0.0
        self.count = 0

    def _sleep(self, seconds: float) -> None:
        """Interruptible sleep: honours pause and cancellation immediately."""
        control = self.control
        end = time.monotonic() + max(0.0, seconds)
        while True:
            if control is not None:
                wait = getattr(control, "wait_if_paused", None)
                if wait:
                    wait()
                if control.is_set():
                    raise StopRun("Cancelled by user")
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.25, remaining))

    def fetch(self, method, endpoint, payload=None):
        cfg = self.cfg
        for attempt in range(1, cfg.max_retries + 2):
            self._sleep(max(0.0, cfg.sleep_seconds - (time.monotonic() - self.last_finished)))
            self.count += 1
            try:
                try:
                    r = self.session.request(method, cfg.base_url + endpoint,
                                             json=payload, timeout=cfg.timeout)
                finally:
                    self.last_finished = time.monotonic()
                if r.status_code in RETRYABLE_STATUS:
                    raise TransientHTTP(r.status_code, parse_retry_after(r.headers.get("Retry-After")))
                r.raise_for_status()
                return r.json()
            except (requests.ConnectionError, requests.Timeout, TransientHTTP) as exc:
                retry_after = getattr(exc, "retry_after", None)
                if retry_after and retry_after > cfg.max_retry_after:
                    raise StopRun(f"Server asks to wait {retry_after:.0f}s") from exc
                if attempt > cfg.max_retries:
                    raise
                delay = max(cfg.backoff_seconds * 2 ** (attempt - 1), retry_after or 0)
                self.log.warning("RETRY | %s %s | %s | waiting %.0fs", method, endpoint, exc, delay)
                self._sleep(delay)


# ═══════════════════════ 6. DATABASE ═══════════════════════
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    scan_id TEXT PRIMARY KEY, search_hash TEXT NOT NULL, created_at TEXT NOT NULL,
    state TEXT NOT NULL, total_first INTEGER, total_last INTEGER,
    total_changed INTEGER DEFAULT 0, target_pages INTEGER, report_json TEXT);
CREATE TABLE IF NOT EXISTS pages (
    scan_id TEXT, page INTEGER, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
    error TEXT, fetched_at TEXT, PRIMARY KEY (scan_id, page));
CREATE TABLE IF NOT EXISTS entries (
    scan_id TEXT, page INTEGER, idx INTEGER, rel_key TEXT NOT NULL, person_id TEXT NOT NULL,
    summary_json TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
    error TEXT, record_json TEXT, PRIMARY KEY (scan_id, page, idx));
CREATE INDEX IF NOT EXISTS ix_entries_key ON entries(scan_id, rel_key);
CREATE TABLE IF NOT EXISTS profiles (
    person_id TEXT PRIMARY KEY, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS master (
    search_hash TEXT, rel_key TEXT, person_id TEXT, is_active INTEGER, first_seen TEXT,
    last_seen TEXT, last_scan TEXT, record_json TEXT, PRIMARY KEY (search_hash, rel_key));
"""


# ═══════════════════════ 7. COLLECTOR ═══════════════════════
class Collector:
    def __init__(self, cfg: Config,
                 on_event: Optional[Callable[[dict], None]] = None,
                 cancel_event: Optional[threading.Event] = None):
        cfg.validate()
        self.cfg = cfg
        self.on_event = on_event
        self.cancel_event = cancel_event or threading.Event()
        self.log = make_logger(cfg.data_dir / "logs")
        self.db = sqlite3.connect(cfg.data_dir / "state.sqlite", timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.http = Http(cfg, self.log, control=cancel_event)
        self.search_hash = cfg.search_hash
        self.scan_id = None
        self.fail_streak = 0
        self.done_this_run = 0
        self.stop_reason = None

    def emit(self, etype: str, **kw):
        if self.on_event:
            try:
                self.on_event({**kw, "kind": etype})
            except Exception:
                pass

    def check_cancel(self):
        # pause first (blocks here while paused), then cancellation
        wait = getattr(self.cancel_event, "wait_if_paused", None)
        if wait:
            wait()
        if self.cancel_event.is_set():
            raise StopRun("Cancelled by user")

    def close(self):
        self.http.session.close()
        self.db.close()
        for h in list(self.log.handlers):
            h.close(); self.log.removeHandler(h)

    # ---- small DB helpers ----
    def one(self, sql, *args): return self.db.execute(sql, args).fetchone()
    def rows(self, sql, *args): return self.db.execute(sql, args).fetchall()
    def scan(self): return self.one("SELECT * FROM scans WHERE scan_id=?", self.scan_id)

    # ---- profile cache ----
    def import_legacy_profiles(self):
        if self.one("SELECT 1 FROM profiles LIMIT 1"):
            return
        count = 0
        with self.db:
            for meta_file in self.cfg.project_dir.glob("data/*/scans/*/raw/person_*/metadata.json"):
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    if meta.get("status_code") != 200:
                        continue
                    pid = str(meta["url"]).rstrip("/").rsplit("/", 1)[-1]
                    data = json.loads((meta_file.parent / "data.json").read_text(encoding="utf-8"))
                    validate_profile(data, pid)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                self.db.execute(
                    "INSERT INTO profiles VALUES (?,?,?) ON CONFLICT(person_id) DO UPDATE SET "
                    "data_json=excluded.data_json, fetched_at=excluded.fetched_at "
                    "WHERE excluded.fetched_at > profiles.fetched_at",
                    (pid, dumps(data), meta.get("requested_at") or ""))
                count += 1
        if count:
            self.log.info("IMPORTED %s profiles from old raw folders", count)

    def is_fresh(self, fetched_at):
        if self.cfg.profile_max_age_days is None:
            return True
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(fetched_at)
        except (TypeError, ValueError):
            return False
        return age < timedelta(days=self.cfg.profile_max_age_days)

    def get_profile(self, pid):
        row = self.one("SELECT * FROM profiles WHERE person_id=?", pid)
        if row and self.is_fresh(row["fetched_at"]):
            return json.loads(row["data_json"])
        data = validate_profile(self.http.fetch("GET", f"/api/api/person/{pid}"), pid)
        write_json(self.cfg.data_dir / "raw" / "profiles" / f"person_{pid}.json", data)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?,?)", (pid, dumps(data), now()))
        return data

    # ---- scan selection ----
    def pick_scan(self):
        cfg = self.cfg
        if cfg.scan_id:
            if not self.one("SELECT 1 FROM scans WHERE scan_id=?", cfg.scan_id):
                raise ValueError(f"Scan {cfg.scan_id} not found")
            return cfg.scan_id
        latest = self.one("SELECT * FROM scans WHERE search_hash=? ORDER BY created_at DESC LIMIT 1",
                          self.search_hash)
        if cfg.mode == "new" or (cfg.mode == "auto" and (latest is None or latest["state"] == "done")):
            sid = f"scan_{stamp()}"
            with self.db:
                self.db.execute("INSERT INTO scans (scan_id,search_hash,created_at,state) VALUES (?,?,?,'new')",
                                (sid, self.search_hash, now()))
            self.log.info("NEW SCAN | %s", sid)
            return sid
        if latest is None:
            raise ValueError(f"mode='{cfg.mode}' needs an existing scan for these search settings")
        self.log.info("CONTINUE SCAN | %s | state=%s", latest["scan_id"], latest["state"])
        return latest["scan_id"]

    # ---- unit of work with error capture ----
    def guard(self, kind, page, idx, fn):
        try:
            fn()
            self.fail_streak = 0
            return True
        except (StopRun, sqlite3.DatabaseError):
            raise
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.log.error("FAILED %s | page=%s idx=%s | %s", kind, page, idx, err)
            self.emit("error", unit=kind, page=page, idx=idx, error=err)
            self.db.rollback()
            with self.db:
                if kind == "page":
                    self.db.execute(
                        "INSERT INTO pages (scan_id,page,status,attempts,error) VALUES (?,?,'failed',1,?) "
                        "ON CONFLICT(scan_id,page) DO UPDATE SET status='failed', "
                        "attempts=attempts+1, error=excluded.error", (self.scan_id, page, err))
                else:
                    self.db.execute(
                        "UPDATE entries SET status='failed', attempts=attempts+1, error=? "
                        "WHERE scan_id=? AND page=? AND idx=?", (err, self.scan_id, page, idx))
            self.fail_streak += 1
            if self.fail_streak >= self.cfg.max_consecutive_failures:
                raise StopRun(f"{self.fail_streak} consecutive failures; server may be down")
            return False

    # ---- pages and records ----
    def fetch_page(self, n):
        data = validate_search(self.http.fetch("POST", "/api/api/places", self.cfg.payload(n)))
        write_json(self.cfg.data_dir / "raw" / self.scan_id / f"page_{n:04d}.json", data)
        total, s = data["totalCount"], self.scan()
        with self.db:
            if s["total_first"] is None:
                self.db.execute("UPDATE scans SET total_first=?, total_last=? WHERE scan_id=?",
                                (total, total, self.scan_id))
            elif total != s["total_last"]:
                self.log.warning("TOTAL CHANGED | %s -> %s", s["total_last"], total)
                self.db.execute("UPDATE scans SET total_last=?, total_changed=1 WHERE scan_id=?",
                                (total, self.scan_id))
            self.db.execute(
                "INSERT INTO pages (scan_id,page,status,attempts,fetched_at) VALUES (?,?,'ok',1,?) "
                "ON CONFLICT(scan_id,page) DO UPDATE SET status='ok', attempts=attempts+1, "
                "error=NULL, fetched_at=excluded.fetched_at", (self.scan_id, n, now()))
            for idx, item in enumerate(data["personList"]):
                key = relationship_key(item)
                seen = self.one("SELECT 1 FROM entries WHERE scan_id=? AND rel_key=? AND status<>'duplicate'",
                                self.scan_id, key)
                self.db.execute(
                    "INSERT OR IGNORE INTO entries (scan_id,page,idx,rel_key,person_id,summary_json,status) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (self.scan_id, n, idx, key, str(item["id"]), dumps(item),
                     "duplicate" if seen else "pending"))
        self.log.info("PAGE OK | %s | records=%s | total=%s", n, len(data["personList"]), total)
        self.emit("page", page=n, records=len(data["personList"]), total=total,
                  page_size=self.cfg.page_size, http_requests=self.http.count)

    def process_entry(self, e):
        profile = self.get_profile(e["person_id"])
        record = build_record(json.loads(e["summary_json"]), profile, self.scan_id)
        with self.db:
            self.db.execute(
                "UPDATE entries SET status='done', record_json=?, error=NULL, attempts=attempts+1 "
                "WHERE scan_id=? AND page=? AND idx=?", (dumps(record), self.scan_id, e["page"], e["idx"]))

    def wanted_pages(self, total):
        ps = self.cfg.page_size
        pages = math.ceil(total / ps)
        return pages if self.cfg.max_records is None else min(pages, math.ceil(self.cfg.max_records / ps))

    def collect(self, retry_failed=False):
        if self.scan()["total_last"] is None and not self.guard("page", 1, None, lambda: self.fetch_page(1)):
            raise StopRun("Page 1 failed; total unknown. Try again later.")
        s = self.scan()
        target = max(self.wanted_pages(s["total_last"]), s["target_pages"] or 0)
        with self.db:
            self.db.execute("UPDATE scans SET target_pages=? WHERE scan_id=?", (target, self.scan_id))
        self.log.info("PASS %s | total=%s | target_pages=%s",
                      "retry" if retry_failed else "forward", s["total_last"], target)
        self.emit("pass", retry=retry_failed, total=s["total_last"], target_pages=target)

        todo = ("pending", "failed") if retry_failed else ("pending",)
        marks = ",".join("?" * len(todo))
        for n in range(1, target + 1):
            self.check_cancel()
            page = self.one("SELECT status FROM pages WHERE scan_id=? AND page=?", self.scan_id, n)
            if page is None or (retry_failed and page["status"] == "failed"):
                if not self.guard("page", n, None, lambda: self.fetch_page(n)):
                    continue
            elif page["status"] == "failed":
                continue
            for e in self.rows(f"SELECT * FROM entries WHERE scan_id=? AND page=? "
                               f"AND status IN ({marks}) ORDER BY idx", self.scan_id, n, *todo):
                self.check_cancel()
                if self.guard("entry", n, e["idx"], lambda e=e: self.process_entry(e)):
                    self.done_this_run += 1
                    self.log.info("RECORD OK | page=%s idx=%s | person=%s | new=%s | http=%s",
                                  n, e["idx"], e["person_id"], self.done_this_run, self.http.count)
                    self.emit("record", page=n, idx=e["idx"], person_id=e["person_id"],
                              new_records=self.done_this_run, http_requests=self.http.count,
                              progress=(n / target if target else 0))

    def has_failures(self):
        return self.one("SELECT (SELECT COUNT(*) FROM pages WHERE scan_id=?1 AND status='failed') + "
                        "(SELECT COUNT(*) FROM entries WHERE scan_id=?1 AND status='failed')",
                        self.scan_id)[0] > 0

    # ---- report ----
    def finalize(self):
        sid, s, ps = self.scan_id, self.scan(), self.cfg.page_size
        total, target = s["total_last"], s["target_pages"] or 0
        pages = {r["page"]: r["status"] for r in self.rows("SELECT page,status FROM pages WHERE scan_id=?", sid)}
        failed_pages = sorted(p for p, st in pages.items() if st == "failed")
        missing_pages = [n for n in range(1, target + 1) if n not in pages]
        records = {r["status"]: r["n"] for r in
                   self.rows("SELECT status, COUNT(*) n FROM entries WHERE scan_id=? GROUP BY status", sid)}
        unique = sum(n for st, n in records.items() if st != "duplicate")
        all_pages = math.ceil(total / ps) if total is not None else None
        expected = min(total, target * ps) if total is not None else None
        work_left = total is None or bool(failed_pages or missing_pages
                                          or records.get("pending") or records.get("failed"))
        reasons = []
        if total is None: reasons.append("total unknown (page 1 never fetched)")
        if failed_pages: reasons.append(f"{len(failed_pages)} pages failed")
        if missing_pages: reasons.append(f"{len(missing_pages)} pages not attempted")
        for st in ("failed", "pending"):
            if records.get(st): reasons.append(f"{records[st]} records {st}")
        if all_pages is not None and target < all_pages:
            reasons.append(f"limited to {target} of {all_pages} pages (max_records)")
        if s["total_changed"]:
            reasons.append(f"totalCount changed during scan ({s['total_first']} -> {total})")
        if expected is not None and unique != expected:
            reasons.append(f"unique records {unique} != expected {expected}")

        report = {
            "scan_id": sid, "generated_at": now(), "scope": "PARTIAL" if reasons else "FULL",
            "reasons_not_full": reasons, "stop_reason": self.stop_reason,
            "total_first": s["total_first"], "total_last": total,
            "pages_all": all_pages, "pages_target": target,
            "pages_ok": sum(st == "ok" for st in pages.values()),
            "failed_pages": failed_pages, "missing_pages": missing_pages,
            "records_by_status": records, "unique_records": unique, "expected_records": expected,
            "this_run": {"http_requests": self.http.count, "new_records": self.done_this_run},
            "next_step": "Run again (mode='auto' or 'retry')." if work_left else "Nothing left to do.",
        }
        with self.db:
            self.db.execute("UPDATE scans SET state=?, report_json=? WHERE scan_id=?",
                            ("incomplete" if work_left else "done", dumps(report), sid))
        self.update_master(report["scope"] == "FULL")

        self.log.info("=" * 60)
        self.log.info("REPORT | scope=%s | unique=%s/%s | records=%s",
                      report["scope"], unique, expected, records)
        for r in reasons: self.log.warning("NOT FULL | %s", r)
        self.log.info("=" * 60)
        self.emit("report", report=report)
        return report

    def update_master(self, full):
        t = now()
        with self.db:
            for r in self.rows("SELECT rel_key, person_id, record_json FROM entries "
                               "WHERE scan_id=? AND status='done'", self.scan_id):
                self.db.execute(
                    "INSERT INTO master VALUES (?,?,?,1,?,?,?,?) ON CONFLICT(search_hash, rel_key) DO UPDATE SET "
                    "person_id=excluded.person_id, is_active=1, last_seen=excluded.last_seen, "
                    "last_scan=excluded.last_scan, record_json=excluded.record_json",
                    (self.search_hash, r["rel_key"], r["person_id"], t, t, self.scan_id, r["record_json"]))
            if full:
                self.db.execute("UPDATE master SET is_active=0 WHERE search_hash=? AND last_scan<>?",
                                (self.search_hash, self.scan_id))

    # ---- export ----
    def export(self, report):
        sid = self.scan_id
        out = self.cfg.output_dir / sid
        out.mkdir(parents=True, exist_ok=True)

        done = self.rows("SELECT * FROM entries WHERE scan_id=? AND status='done' ORDER BY page, idx", sid)
        write_tables(pd.DataFrame([table_row(json.loads(e["record_json"]), rel_key=e["rel_key"],
                                             page=e["page"], idx=e["idx"]) for e in done]),
                     out, "records", self.log)
        (out / "records.jsonl").write_text("".join(e["record_json"] + "\n" for e in done), encoding="utf-8")

        unresolved = [dict(item="page", page=p, status="not_attempted") for p in report["missing_pages"]]
        unresolved += [dict(item="page", page=r["page"], status="failed", attempts=r["attempts"], error=r["error"])
                       for r in self.rows("SELECT * FROM pages WHERE scan_id=? AND status='failed'", sid)]
        unresolved += [dict(item="record", page=r["page"], idx=r["idx"], person_id=r["person_id"],
                            status=r["status"], attempts=r["attempts"], error=r["error"])
                       for r in self.rows("SELECT * FROM entries WHERE scan_id=? "
                                          "AND status IN ('pending','failed') ORDER BY page, idx", sid)]
        write_tables(pd.DataFrame(unresolved, columns=["item", "page", "idx", "person_id",
                                                       "status", "attempts", "error"]),
                     out, "unresolved", self.log)

        master = [table_row(json.loads(m["record_json"]), rel_key=m["rel_key"], is_active=m["is_active"],
                            first_seen=m["first_seen"], last_seen=m["last_seen"], last_scan=m["last_scan"])
                  for m in self.rows("SELECT * FROM master WHERE search_hash=? ORDER BY rel_key", self.search_hash)]
        write_tables(pd.DataFrame(master), out, "master", self.log)

        write_json(out / "report.json", report)
        for old in out.glob("SCOPE_*.txt"):
            old.unlink()
        (out / f"SCOPE_{report['scope']}.txt").write_text(
            "\n".join(report["reasons_not_full"]) or "Complete scan.", encoding="utf-8")
        return out

    def backup(self):
        d = self.cfg.data_dir / "backups"
        d.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(d / f"state_{stamp()}.sqlite")
        try:
            self.db.backup(target)
        finally:
            target.close()
        for old in sorted(d.glob("state_*.sqlite"))[:-self.cfg.backups_keep]:
            old.unlink()

    # ---- run ----
    def run(self):
        cfg = self.cfg
        self.import_legacy_profiles()
        self.scan_id = self.pick_scan()
        self.emit("scan", scan_id=self.scan_id)
        self.log.info("SETTINGS | mode=%s | max_records=%s | sleep=%ss | scan=%s",
                      cfg.mode, cfg.max_records, cfg.sleep_seconds, self.scan_id)
        if cfg.mode != "export":
            try:
                with self.db:
                    self.db.execute("UPDATE scans SET state='running' WHERE scan_id=?", (self.scan_id,))
                retry = cfg.mode == "retry"
                self.collect(retry_failed=retry)
                if not retry and cfg.second_pass and self.has_failures():
                    self.log.info("SECOND PASS in %ss", cfg.cooldown_seconds)
                    self.emit("second_pass", cooldown=cfg.cooldown_seconds)
                    end = time.monotonic() + cfg.cooldown_seconds
                    while time.monotonic() < end:      # interruptible cooldown
                        self.check_cancel()
                        time.sleep(min(0.5, end - time.monotonic()))
                    self.fail_streak = 0
                    self.collect(retry_failed=True)
            except StopRun as exc:
                self.stop_reason = str(exc)
                self.log.error("STOPPED | %s", exc)
                self.emit("stopped", reason=str(exc))
            except KeyboardInterrupt:
                self.stop_reason = "Interrupted by user"
                self.log.error("INTERRUPTED BY USER | creating report")
            except Exception as exc:
                self.stop_reason = f"Unexpected {type(exc).__name__}: {exc}"
                self.log.exception("UNEXPECTED ERROR | creating report with saved data")
        report = self.finalize()
        out = self.export(report)
        self.backup()
        self.log.info("DONE | scope=%s | output=%s", report["scope"], out)
        self.emit("done", scope=report["scope"], output=str(out))
        return out


# ═══════════════════════ 8. PLUGIN WRAPPER ═══════════════════════
def build_config(params: dict[str, Any] | None = None) -> Config:
    """Build a Config from UI params merged over app settings."""
    from app import db as appdb

    def s(key, default):
        v = appdb.get_setting(f"kvno.{key}", default)
        return default if v is None else v

    p = params or {}
    max_records = p.get("max_records", s("max_records", 1000))
    if max_records == "" or max_records == "null":
        max_records = None
    return Config(
        mode=p.get("mode", s("mode", "auto")),
        scan_id=p.get("scan_id") or None,
        max_records=max_records,
        allow_bulk=bool(p.get("allow_bulk", s("allow_bulk", False))),
        pilot_ceiling=int(p.get("pilot_ceiling", s("pilot_ceiling", 1000))),
        address=p.get("address", s("address", "Düsseldorf")),
        lat=float(p.get("lat", s("lat", 51.2230411))),
        lng=float(p.get("lng", s("lng", 6.7824545))),
        near_km=int(p.get("near_km", s("near_km", 1000))),
        page_size=int(p.get("page_size", s("page_size", 10))),
        sleep_seconds=float(p.get("sleep_seconds", s("sleep_seconds", 3.0))),
        max_retries=int(p.get("max_retries", s("max_retries", 2))),
        backoff_seconds=float(p.get("backoff_seconds", s("backoff_seconds", 10.0))),
        second_pass=bool(p.get("second_pass", s("second_pass", True))),
        cooldown_seconds=float(p.get("cooldown_seconds", s("cooldown_seconds", 60))),
        profile_max_age_days=p.get("profile_max_age_days", s("profile_max_age_days", 30)),
        backups_keep=int(p.get("backups_keep", s("backups_keep", 5))),
        base_url=str(p.get("base_url") or "https://arztsuche.kvno.de"),
        data_dir_override=app_config.KVNO_DATA_DIR,
        output_dir_override=app_config.OUTPUT_DIR,
    )


class KvnoCollector(BaseCollector):
    name = "kvno"
    title = "KVNO Arztsuche"
    description = "Kassenärztliche Vereinigung Nordrhein — doctor search API (arztsuche.kvno.de)"
    version = "1.0"
    base_url = "https://arztsuche.kvno.de"

    def _connect(self) -> sqlite3.Connection:
        app_config.ensure_dirs()
        db = sqlite3.connect(app_config.KVNO_STATE_DB, timeout=10)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        return db

    def get_status(self) -> dict[str, Any]:
        try:
            db = self._connect()
            try:
                scans = db.execute("SELECT COUNT(*) FROM scans").fetchone()[0]
                master = db.execute("SELECT COUNT(*), COALESCE(SUM(is_active),0) FROM master").fetchone()
                profiles = db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
                latest = db.execute(
                    "SELECT scan_id, state, total_last, created_at FROM scans ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
                return {
                    "ok": True, "scans": scans,
                    "master_total": master[0], "master_active": master[1],
                    "profiles_cached": profiles,
                    "latest_scan": dict(latest) if latest else None,
                    "db_size_mb": round(app_config.KVNO_STATE_DB.stat().st_size / 1e6, 2)
                    if app_config.KVNO_STATE_DB.exists() else 0,
                }
            finally:
                db.close()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def list_scans(self) -> list[dict[str, Any]]:
        try:
            db = self._connect()
            try:
                rows = db.execute(
                    "SELECT scan_id, search_hash, created_at, state, total_first, total_last, "
                    "target_pages, report_json FROM scans ORDER BY created_at DESC"
                ).fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    rep = json.loads(d.pop("report_json") or "{}")
                    d["scope"] = rep.get("scope")
                    d["unique_records"] = rep.get("unique_records")
                    d["records_by_status"] = rep.get("records_by_status", {})
                    out.append(d)
                return out
            finally:
                db.close()
        except Exception:
            return []

    def start_scan(self, params, on_event=None, cancel_event=None) -> dict[str, Any]:
        cfg = build_config(params)
        collector = Collector(cfg, on_event=on_event, cancel_event=cancel_event)
        try:
            out = collector.run()
            return {"scan_id": collector.scan_id, "output": str(out),
                    "stop_reason": collector.stop_reason}
        finally:
            collector.close()

    def export_scan(self, scan_id: str) -> dict[str, Any]:
        cfg = build_config({"mode": "export", "scan_id": scan_id})
        collector = Collector(cfg)
        try:
            collector.scan_id = scan_id
            report = collector.finalize()
            out = collector.export(report)
            return {"scan_id": scan_id, "output": str(out), "scope": report["scope"]}
        finally:
            collector.close()

    def test_connection(self) -> dict[str, Any]:
        try:
            r = requests.get(self.base_url, timeout=(5, 15), headers={"Accept": "text/html"})
            return {"ok": r.status_code < 500, "status_code": r.status_code,
                    "detail": f"HTTP {r.status_code} from {self.base_url}"}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}


def main(cfg: Config):
    collector = Collector(cfg)
    try:
        return collector.run()
    finally:
        collector.close()
