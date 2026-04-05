from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class Checkpoint:
    """JSON-backed checkpoint with batched, atomic persistence."""

    def __init__(self, path: Path, *, save_every: int = 25) -> None:
        self.path = Path(path)
        self.save_every = max(1, save_every)
        self._lock = threading.Lock()
        self._dirty_ops = 0
        self._completed_keys: set[str] = set()
        self._completed_pages: set[int] = set()
        self._stats = {
            "completed_count": 0,
            "artifact_count": 0,
        }
        self._load()

    def _default_payload(self) -> dict[str, Any]:
        return {
            "version": 1,
            "completed_keys": [],
            "completed_pages": [],
            "stats": {
                "completed_count": 0,
                "artifact_count": 0,
            },
        }

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return

        if not isinstance(raw, dict):
            return

        completed_keys = raw.get("completed_keys")
        if completed_keys is None:
            completed_keys = raw.get("tamamlanan_kararlar", [])
        completed_pages = raw.get("completed_pages")
        if completed_pages is None:
            completed_pages = raw.get("tamamlanan_sayfalar", [])

        stats = raw.get("stats")
        if not isinstance(stats, dict):
            stats = {
                "completed_count": raw.get("toplam_karar", 0),
                "artifact_count": raw.get("toplam_pdf", 0),
            }

        self._completed_keys = {str(key) for key in completed_keys or []}
        self._completed_pages = {int(page) for page in completed_pages or []}
        self._stats = {
            "completed_count": int(stats.get("completed_count", 0)),
            "artifact_count": int(stats.get("artifact_count", 0)),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "version": 1,
                "completed_keys": sorted(self._completed_keys),
                "completed_pages": sorted(self._completed_pages),
                "stats": dict(self._stats),
            }

    def _write_snapshot(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)

    def _save_locked(self) -> None:
        self._write_snapshot(
            {
                "version": 1,
                "completed_keys": sorted(self._completed_keys),
                "completed_pages": sorted(self._completed_pages),
                "stats": dict(self._stats),
            }
        )
        self._dirty_ops = 0

    def _mark_dirty_locked(self) -> None:
        self._dirty_ops += 1
        if self._dirty_ops >= self.save_every:
            self._save_locked()

    def is_done(self, key: str) -> bool:
        with self._lock:
            return key in self._completed_keys

    def mark(self, key: str, *, had_artifact: bool | None = None) -> None:
        with self._lock:
            if key in self._completed_keys:
                return
            self._completed_keys.add(key)
            self._stats["completed_count"] += 1
            if had_artifact:
                self._stats["artifact_count"] += 1
            self._mark_dirty_locked()

    def is_page_done(self, page: int) -> bool:
        with self._lock:
            return page in self._completed_pages

    def mark_page(self, page: int) -> None:
        with self._lock:
            if page in self._completed_pages:
                return
            self._completed_pages.add(page)
            self._mark_dirty_locked()

    def flush(self) -> None:
        with self._lock:
            if self._dirty_ops:
                self._save_locked()

    def reset(self) -> None:
        with self._lock:
            self._completed_keys = set()
            self._completed_pages = set()
            self._stats = {
                "completed_count": 0,
                "artifact_count": 0,
            }
            self._save_locked()

