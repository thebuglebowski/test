"""Collector plugin interface.

Every website gets its own collector module implementing this interface.
New sources are added by dropping a new module in this package and
registering it in registry.py -- no changes to the UI or job engine needed.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any, Callable, Optional


class BaseCollector(ABC):
    name: str = "base"
    title: str = "Base collector"
    description: str = ""
    version: str = "1.0"
    base_url: str = ""

    @abstractmethod
    def get_status(self) -> dict[str, Any]:
        """Health / summary info for the dashboard (must never raise)."""

    @abstractmethod
    def list_scans(self) -> list[dict[str, Any]]:
        """All scans performed by this collector."""

    @abstractmethod
    def start_scan(
        self,
        params: dict[str, Any],
        on_event: Optional[Callable[[dict], None]] = None,
        cancel_event: Optional[Any] = None,
    ) -> dict[str, Any]:
        """Run a scan (blocking). Emit progress via on_event.

        cancel_event accepts a threading.Event or a JobControl (which adds
        pause support via wait_if_paused()); check it at safe points."""

    @abstractmethod
    def export_scan(self, scan_id: str) -> dict[str, Any]:
        """(Re-)export a finished scan's deliverables."""

    def test_connection(self) -> dict[str, Any]:
        return {"ok": True, "detail": "no test implemented"}
