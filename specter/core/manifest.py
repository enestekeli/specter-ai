from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .atomic_io import atomic_write_json


@dataclass(slots=True)
class ManifestDiff:
    new: list[dict[str, Any]]
    removed: list[dict[str, Any]]
    unchanged: list[dict[str, Any]]


class Manifest:
    def __init__(
        self,
        path: Path,
        *,
        source: str,
        unit_key: str,
        unit_label: str,
        manifest_version: int = 1,
    ) -> None:
        self.path = Path(path)
        self.source = source
        self.unit_key = unit_key
        self.unit_label = unit_label
        self.manifest_version = manifest_version

    def load(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        try:
            import json

            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        if "documents" in raw:
            return raw
        # legacy support for current scrapers
        return {
            "manifest_version": raw.get("manifest_version", self.manifest_version),
            "source": raw.get("source", self.source),
            "unit_key": raw.get("unit_key", raw.get("kurum_id", self.unit_key)),
            "unit_label": raw.get("unit_label", raw.get("kurum_adi", self.unit_label)),
            "fetched_at": raw.get("fetched_at", raw.get("cekme_tarihi")),
            "documents": raw.get("documents", raw.get("docs", [])),
        }

    def get_documents(self) -> list[dict[str, Any]]:
        payload = self.load()
        if not payload:
            return []
        return list(payload.get("documents", []))

    def is_fresh(self, ttl_days: int, *, now: datetime | None = None) -> bool:
        if ttl_days <= 0:
            return False
        payload = self.load()
        if not payload:
            return False
        fetched_at_raw = payload.get("fetched_at")
        if not fetched_at_raw:
            return False
        try:
            fetched_at = datetime.fromisoformat(fetched_at_raw)
        except Exception:
            return False
        current = now or datetime.now()
        return (current - fetched_at) <= timedelta(days=ttl_days)

    @staticmethod
    def diff_documents(
        old_documents: list[dict[str, Any]],
        new_documents: list[dict[str, Any]],
    ) -> ManifestDiff:
        old_map = {str(doc["doc_id"]): doc for doc in old_documents if "doc_id" in doc}
        new_map = {str(doc["doc_id"]): doc for doc in new_documents if "doc_id" in doc}

        new_ids = set(new_map)
        old_ids = set(old_map)

        new_items = [new_map[doc_id] for doc_id in sorted(new_ids - old_ids)]
        removed_items = [old_map[doc_id] for doc_id in sorted(old_ids - new_ids)]
        unchanged_items = [new_map[doc_id] for doc_id in sorted(new_ids & old_ids)]

        return ManifestDiff(
            new=new_items,
            removed=removed_items,
            unchanged=unchanged_items,
        )

    def diff(self, fresh_documents: list[dict[str, Any]]) -> ManifestDiff:
        return self.diff_documents(self.get_documents(), fresh_documents)

    def build_payload(
        self,
        documents: list[dict[str, Any]],
        *,
        fetched_at: str | None = None,
    ) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "source": self.source,
            "unit_key": self.unit_key,
            "unit_label": self.unit_label,
            "fetched_at": fetched_at or datetime.now().isoformat(),
            "documents": documents,
        }

    def save(
        self,
        documents: list[dict[str, Any]],
        *,
        fetched_at: str | None = None,
    ) -> dict[str, Any]:
        payload = self.build_payload(documents, fetched_at=fetched_at)
        atomic_write_json(self.path, payload)
        return payload
