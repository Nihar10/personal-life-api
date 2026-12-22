"""Base protocol for life data stream connectors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SyncResult:
    source: str
    status: str  # "success" | "partial" | "error"
    items: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class BaseConnector(ABC):
    """Implement this class to add a new personal data stream (reading, workouts, sleep, etc.)."""

    name: str
    description: str
    supports_live_sync: bool = True

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        """Return metadata about this connector for /api/v1/connectors."""

    @abstractmethod
    def fetch(self, **kwargs: Any) -> SyncResult:
        """Fetch normalized events ready to upsert into LifeDB."""
