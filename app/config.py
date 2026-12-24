"""Central configuration. All paths are env-overridable for Docker."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # repo / image root

DATA_DIR = Path(os.environ.get("MEDDATA_DATA_DIR", BASE_DIR / "data")).resolve()
OUTPUT_DIR = Path(os.environ.get("MEDDATA_OUTPUT_DIR", BASE_DIR / "output")).resolve()
HOST = os.environ.get("MEDDATA_HOST", "0.0.0.0")
PORT = int(os.environ.get("MEDDATA_PORT", "8000"))

KVNO_DATA_DIR = DATA_DIR / "kvno"
KVNO_STATE_DB = KVNO_DATA_DIR / "state.sqlite"
APP_DB = DATA_DIR / "app.sqlite"


def ensure_dirs() -> None:
    for d in [
        DATA_DIR, OUTPUT_DIR, KVNO_DATA_DIR,
        KVNO_DATA_DIR / "raw", KVNO_DATA_DIR / "raw" / "profiles",
        KVNO_DATA_DIR / "logs", KVNO_DATA_DIR / "backups",
        DATA_DIR / "uploads", DATA_DIR / "processed", DATA_DIR / "exports",
        DATA_DIR / "logs",
    ]:
        d.mkdir(parents=True, exist_ok=True)


# Default collector settings (editable in UI -> Settings page, stored in app DB)
DEFAULT_SETTINGS: dict[str, object] = {
    "kvno.mode": "auto",
    "kvno.max_records": 1000,
    "kvno.allow_bulk": False,
    "kvno.pilot_ceiling": 1000,
    "kvno.address": "Düsseldorf",
    "kvno.lat": 51.2230411,
    "kvno.lng": 6.7824545,
    "kvno.near_km": 1000,
    "kvno.page_size": 10,
    "kvno.sleep_seconds": 3.0,
    "kvno.max_retries": 2,
    "kvno.backoff_seconds": 10.0,
    "kvno.second_pass": True,
    "kvno.cooldown_seconds": 60,
    "kvno.profile_max_age_days": 30,
    "kvno.backups_keep": 5,
    "app.job_workers": 1,
}
