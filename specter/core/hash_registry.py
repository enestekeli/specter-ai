from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any


class HashRegistry:
    """JSON-backed hash registry with duplicate and change detection."""

    def __init__(
        self,
        path: Path,
        *,
        save_every: int = 25,
        algo: str = "sha256",
    ) -> None:
        if algo != "sha256":
            raise ValueError("Only sha256 is supported")
        self.path = Path(path)
        self.save_every = max(1, save_every)
        self.algo = algo
        self._data_lock = threading.Lock()
        self._file_lock = threading.Lock()
        self._dirty_ops = 0
        self.by_hash: dict[str, dict[str, Any]] = {}
        self.by_item_id: dict[str, str] = {}
        self._load()

    @property
    def data(self) -> dict[str, dict[str, Any]]:
        return self.by_hash

    @property
    def doc_index(self) -> dict[str, str]:
        return self.by_item_id

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return

        if isinstance(raw, dict) and "by_hash" in raw:
            loaded_by_hash = raw.get("by_hash", {}) or {}
            loaded_by_item_id = (
                raw.get("by_item_id")
                or raw.get("by_doc_id")
                or raw.get("by_karar_id")
                or {}
            )
            self.by_hash = {
                str(digest): self._normalize_entry(meta, default_item_id=None)
                for digest, meta in loaded_by_hash.items()
            }
            self.by_item_id = {str(item_id): str(digest) for item_id, digest in loaded_by_item_id.items()}
            self._repair_indexes()
            return

        if isinstance(raw, dict):
            self.by_hash = {}
            self.by_item_id = {}
            for digest, meta in raw.items():
                if not isinstance(meta, dict):
                    continue
                entry = self._normalize_entry(meta, default_item_id=None)
                item_id = entry.get("item_id")
                if not item_id:
                    continue
                self.by_hash[str(digest)] = entry
                self.by_item_id[str(item_id)] = str(digest)
            self._repair_indexes()

    def _normalize_entry(self, meta: dict[str, Any], *, default_item_id: str | None) -> dict[str, Any]:
        item_id = (
            meta.get("item_id")
            or meta.get("doc_id")
            or meta.get("karar_id")
            or default_item_id
        )
        source_key = meta.get("source_key")
        if source_key is None:
            source_key = meta.get("kurum")
        return {
            "item_id": item_id,
            "path": meta.get("path", ""),
            "source_key": source_key or "",
            "size": meta.get("size"),
            "mtime": meta.get("mtime"),
            "etag": meta.get("etag", ""),
            "last_modified": meta.get("last_modified", ""),
        }

    def _repair_indexes(self) -> None:
        repaired_hash = {}
        repaired_index = {}
        for digest, entry in self.by_hash.items():
            item_id = entry.get("item_id")
            if not item_id:
                continue
            repaired_hash[digest] = entry
            repaired_index[str(item_id)] = digest
        self.by_hash = repaired_hash
        self.by_item_id = repaired_index

    def _serialize(self) -> dict[str, Any]:
        return {
            "version": 4,
            "algo": self.algo,
            "by_hash": self.by_hash,
            "by_item_id": self.by_item_id,
        }

    def _write_snapshot(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = Path(str(self.path) + ".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(self.path)

    def _save_locked(self) -> None:
        payload = self._serialize()
        with self._file_lock:
            self._write_snapshot(payload)
        self._dirty_ops = 0

    def _mark_dirty(self) -> None:
        self._dirty_ops += 1
        if self._dirty_ops >= self.save_every:
            self._save_locked()

    @staticmethod
    def compute(file_path: Path) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def flush(self) -> None:
        with self._data_lock:
            self._save_locked()

    def reset(self) -> None:
        with self._data_lock:
            self.by_hash = {}
            self.by_item_id = {}
            self._save_locked()

    def get_known_hash(self, item_id: str) -> str | None:
        return self.by_item_id.get(item_id)

    def get_entry(self, item_id: str) -> dict[str, Any] | None:
        digest = self.by_item_id.get(item_id)
        if not digest:
            return None
        entry = self.by_hash.get(digest)
        if entry is None:
            return None
        return dict(entry)

    def get_remote_meta(self, item_id: str) -> dict[str, str]:
        entry = self.get_entry(item_id)
        if not entry:
            return {}
        return {
            "etag": entry.get("etag", ""),
            "last_modified": entry.get("last_modified", ""),
        }

    def update_remote_meta(
        self,
        item_id: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None:
        if not etag and not last_modified:
            return
        with self._data_lock:
            digest = self.by_item_id.get(item_id)
            if not digest or digest not in self.by_hash:
                return
            entry = self.by_hash[digest]
            changed = False
            if etag and entry.get("etag") != etag:
                entry["etag"] = etag
                changed = True
            if last_modified and entry.get("last_modified") != last_modified:
                entry["last_modified"] = last_modified
                changed = True
            if changed:
                self._mark_dirty()

    def _migrate_md5_locked(self, file_path: Path, item_id: str, old_digest: str) -> None:
        new_digest = self.compute(file_path)
        try:
            stat = file_path.stat()
        except OSError:
            stat = None
        old_entry = self.by_hash.pop(old_digest, {"item_id": item_id, "path": str(file_path), "source_key": ""})
        entry = self._normalize_entry(old_entry, default_item_id=item_id)
        entry["item_id"] = item_id
        if stat is not None:
            entry["size"] = stat.st_size
            entry["mtime"] = stat.st_mtime
        self.by_hash[new_digest] = entry
        self.by_item_id[item_id] = new_digest
        self._save_locked()

    def has_changed(self, file_path: Path, item_id: str) -> bool:
        known_hash = self.by_item_id.get(item_id)
        if not known_hash:
            return True

        if len(known_hash) == 32:
            with self._data_lock:
                current = self.by_item_id.get(item_id)
                if current and len(current) == 32:
                    self._migrate_md5_locked(file_path, item_id, current)
            return False

        entry = self.by_hash.get(known_hash, {})
        size = entry.get("size")
        mtime = entry.get("mtime")
        if size is not None and mtime is not None:
            try:
                stat = file_path.stat()
                if stat.st_size == size and abs(stat.st_mtime - float(mtime)) < 1.0:
                    return False
            except OSError:
                pass

        actual_hash = self.compute(file_path)
        if actual_hash == known_hash:
            try:
                stat = file_path.stat()
            except OSError:
                stat = None
            if stat is not None:
                with self._data_lock:
                    if known_hash in self.by_hash:
                        self.by_hash[known_hash]["size"] = stat.st_size
                        self.by_hash[known_hash]["mtime"] = stat.st_mtime
                        self._mark_dirty()
            return False
        return True

    def check_and_register(
        self,
        file_path: Path,
        item_id: str,
        source_key: str | None = None,
        *,
        path_hint: str | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> dict[str, Any]:
        digest = self.compute(file_path)
        try:
            stat = file_path.stat()
        except OSError:
            stat = None

        with self._data_lock:
            existing = self.by_hash.get(digest)
            if existing and existing.get("item_id") != item_id:
                return {
                    "status": "duplicate",
                    "digest": digest,
                    "existing_item_id": existing.get("item_id"),
                    "existing_path": existing.get("path", ""),
                }

            old_digest = self.by_item_id.get(item_id)
            if old_digest and old_digest != digest and old_digest in self.by_hash:
                del self.by_hash[old_digest]

            previous = self.by_hash.get(digest, {})
            entry = {
                "item_id": item_id,
                "path": path_hint or str(file_path),
                "source_key": source_key or previous.get("source_key", ""),
                "size": stat.st_size if stat is not None else previous.get("size"),
                "mtime": stat.st_mtime if stat is not None else previous.get("mtime"),
                "etag": etag or previous.get("etag", ""),
                "last_modified": last_modified or previous.get("last_modified", ""),
            }
            self.by_hash[digest] = entry
            self.by_item_id[item_id] = digest
            self._mark_dirty()
            return {"status": "registered", "digest": digest}
