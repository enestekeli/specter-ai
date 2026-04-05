from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .atomic_io import atomic_append_jsonl


VALID_REMOVED_EVENTS = {"removed", "restored", "confirmed_gone"}


@dataclass(slots=True)
class RemovedEvent:
    event: str
    doc_id: str
    source: str
    unit_key: str
    unit_label: str
    title: str = ""
    timestamp: str | None = None
    extra: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.event not in VALID_REMOVED_EVENTS:
            raise ValueError(f"Invalid removed-registry event: {self.event}")
        if not self.doc_id:
            raise ValueError("doc_id is required")
        if not self.source:
            raise ValueError("source is required")
        if not self.unit_key:
            raise ValueError("unit_key is required")
        if not self.unit_label:
            raise ValueError("unit_label is required")
        if self.timestamp is None:
            self.timestamp = datetime.now().isoformat()
        if self.extra is None:
            self.extra = {}

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "timestamp": self.timestamp,
            "event": self.event,
            "source": self.source,
            "doc_id": self.doc_id,
            "unit_key": self.unit_key,
            "unit_label": self.unit_label,
            "title": self.title,
        }
        payload.update(self.extra or {})
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RemovedEvent":
        known_keys = {"timestamp", "event", "source", "doc_id", "unit_key", "unit_label", "title"}
        extra = {key: value for key, value in payload.items() if key not in known_keys}
        return cls(
            event=str(payload["event"]),
            doc_id=str(payload["doc_id"]),
            source=str(payload.get("source", "")),
            unit_key=str(payload.get("unit_key", "")),
            unit_label=str(payload.get("unit_label", "")),
            title=str(payload.get("title", "")),
            timestamp=payload.get("timestamp"),
            extra=extra,
        )


class RemovedRegistry:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._state: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            with self.path.open(encoding="utf-8") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                        event = RemovedEvent.from_dict(payload)
                    except Exception:
                        continue
                    self._state[event.doc_id] = event.event
        except Exception:
            return

    def state(self) -> dict[str, str]:
        with self._lock:
            return dict(self._state)

    def get_status(self, doc_id: str) -> str | None:
        with self._lock:
            return self._state.get(doc_id)

    def counts(self) -> dict[str, int]:
        with self._lock:
            values = list(self._state.values())
        return {
            "removed": sum(1 for value in values if value == "removed"),
            "restored": sum(1 for value in values if value == "restored"),
            "confirmed_gone": sum(1 for value in values if value == "confirmed_gone"),
        }

    @property
    def removed_count(self) -> int:
        return self.counts()["removed"]

    @property
    def restored_count(self) -> int:
        return self.counts()["restored"]

    @property
    def confirmed_gone_count(self) -> int:
        return self.counts()["confirmed_gone"]

    def append(self, event: RemovedEvent | dict[str, Any]) -> RemovedEvent:
        normalized = event if isinstance(event, RemovedEvent) else RemovedEvent.from_dict(event)
        with self._lock:
            atomic_append_jsonl(self.path, normalized.to_dict())
            self._state[normalized.doc_id] = normalized.event
        return normalized

    def record_removed(
        self,
        doc_id: str,
        *,
        source: str,
        unit_key: str,
        unit_label: str,
        title: str = "",
        timestamp: str | None = None,
        **extra: Any,
    ) -> RemovedEvent | None:
        with self._lock:
            if self._state.get(doc_id) == "removed":
                return None
            event = RemovedEvent(
                event="removed",
                doc_id=doc_id,
                source=source,
                unit_key=unit_key,
                unit_label=unit_label,
                title=title,
                timestamp=timestamp,
                extra=extra,
            )
            atomic_append_jsonl(self.path, event.to_dict())
            self._state[doc_id] = event.event
            return event

    def record_restored(
        self,
        doc_id: str,
        *,
        source: str,
        unit_key: str,
        unit_label: str,
        title: str = "",
        timestamp: str | None = None,
        **extra: Any,
    ) -> RemovedEvent | None:
        with self._lock:
            if self._state.get(doc_id) != "removed":
                return None
            event = RemovedEvent(
                event="restored",
                doc_id=doc_id,
                source=source,
                unit_key=unit_key,
                unit_label=unit_label,
                title=title,
                timestamp=timestamp,
                extra=extra,
            )
            atomic_append_jsonl(self.path, event.to_dict())
            self._state[doc_id] = event.event
            return event

    def record_confirmed_gone(
        self,
        doc_id: str,
        *,
        source: str,
        unit_key: str,
        unit_label: str,
        title: str = "",
        timestamp: str | None = None,
        **extra: Any,
    ) -> RemovedEvent | None:
        with self._lock:
            if self._state.get(doc_id) == "confirmed_gone":
                return None
            event = RemovedEvent(
                event="confirmed_gone",
                doc_id=doc_id,
                source=source,
                unit_key=unit_key,
                unit_label=unit_label,
                title=title,
                timestamp=timestamp,
                extra=extra,
            )
            atomic_append_jsonl(self.path, event.to_dict())
            self._state[doc_id] = event.event
            return event
