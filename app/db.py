"""Application database (jobs, settings, audit, schedules, datasets).

The KVNO collector keeps its own state DB (data/kvno/state.sqlite) for
backwards compatibility with the original module. This DB holds everything
the web app needs on top: background jobs, editable settings, audit trail,
scheduled scans and processing datasets.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(128), primary_key=True)
    value = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    type = Column(String(32), nullable=False)          # scan | processing | export
    source = Column(String(64), nullable=False)        # kvno | pipeline
    status = Column(String(16), default="queued")      # queued|running|done|failed|cancelled
    progress = Column(Float, default=0.0)
    message = Column(Text, default="")
    params_json = Column(JSON, default=dict)
    result_json = Column(JSON, default=dict)
    error = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    action = Column(String(128), nullable=False)
    detail = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)


class Schedule(Base):
    __tablename__ = "schedules"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), nullable=False)
    source = Column(String(64), default="kvno")
    mode = Column(String(16), default="auto")
    interval_hours = Column(Float, default=24.0)
    enabled = Column(Integer, default=1)
    params_json = Column(JSON, default=dict)
    last_run = Column(DateTime, nullable=True)
    next_run = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class Dataset(Base):
    __tablename__ = "datasets"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(256), nullable=False)
    filename = Column(String(512), default="")
    file_path = Column(String(1024), default="")
    file_format = Column(String(16), default="")
    rows = Column(Integer, default=0)
    columns = Column(Integer, default=0)
    columns_json = Column(JSON, default=list)
    status = Column(String(16), default="uploaded")    # uploaded|processed|failed
    created_at = Column(DateTime, default=utcnow)


class ProcessingRun(Base):
    __tablename__ = "processing_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_id = Column(Integer, nullable=False)
    status = Column(String(16), default="queued")
    options_json = Column(JSON, default=dict)
    stats_json = Column(JSON, default=dict)
    output_dir = Column(String(1024), default="")
    error = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


engine = create_engine(f"sqlite:///{config.APP_DB}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    config.ensure_dirs()
    Base.metadata.create_all(bind=engine)
    # seed default settings
    with SessionLocal() as s:
        for k, v in config.DEFAULT_SETTINGS.items():
            if not s.get(Setting, k):
                s.add(Setting(key=k, value=str(v)))
        s.commit()


def get_session() -> Session:
    return SessionLocal()


def get_setting(key: str, default=None):
    with SessionLocal() as s:
        row = s.get(Setting, key)
        if row is None:
            return default
        v = row.value
        # light type coercion
        if v in ("True", "False"):
            return v == "True"
        try:
            if "." in v:
                return float(v)
            return int(v)
        except ValueError:
            return v


def set_setting(key: str, value) -> None:
    with SessionLocal() as s:
        row = s.get(Setting, key)
        if row is None:
            s.add(Setting(key=key, value=str(value)))
        else:
            row.value = str(value)
        s.commit()


def audit(action: str, detail: str = "") -> None:
    try:
        with SessionLocal() as s:
            s.add(AuditLog(action=action, detail=detail[:2000]))
            s.commit()
    except Exception:
        pass
