"""Collector plugin registry. Add new sources here."""
from __future__ import annotations

from app.collectors.base import BaseCollector
from app.collectors.kvno import KvnoCollector

_REGISTRY: dict[str, type[BaseCollector]] = {
    KvnoCollector.name: KvnoCollector,
}


def list_collectors() -> list[BaseCollector]:
    return [cls() for cls in _REGISTRY.values()]


def get_collector(name: str) -> BaseCollector:
    cls = _REGISTRY.get(name)
    if cls is None:
        raise ValueError(f"Unknown collector: {name}")
    return cls()
