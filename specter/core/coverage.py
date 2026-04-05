from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import threading
from pathlib import Path
from typing import Any


VALID_COVERAGE_STATUSES = {"tam", "eksik", "fazla", "bos_parse", "hata"}


def classify_coverage(expected_count: int, parsed_count: int, *, has_failures: bool = False) -> str:
    if has_failures:
        return "hata"
    if parsed_count == 0:
        return "bos_parse"
    if parsed_count < expected_count:
        return "eksik"
    if parsed_count > expected_count:
        return "fazla"
    return "tam"


@dataclass(slots=True)
class CoverageEntry:
    source_key: str
    source_label: str
    expected_count: int
    parsed_count: int
    ok: int = 0
    skip: int = 0
    duplicate: int = 0
    fail: int = 0
    unknown_type: int = 0
    has_failures: bool = False
    coverage_status: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.expected_count < 0 or self.parsed_count < 0:
            raise ValueError("Counts cannot be negative")
        if self.coverage_status is None:
            self.coverage_status = classify_coverage(
                self.expected_count,
                self.parsed_count,
                has_failures=self.has_failures,
            )
        if self.coverage_status not in VALID_COVERAGE_STATUSES:
            raise ValueError(f"Invalid coverage status: {self.coverage_status}")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        extra = payload.pop("extra", {})
        payload.update(extra)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CoverageEntry":
        known_keys = {
            "source_key",
            "source_label",
            "expected_count",
            "parsed_count",
            "ok",
            "skip",
            "duplicate",
            "fail",
            "unknown_type",
            "has_failures",
            "coverage_status",
        }
        extra = {key: value for key, value in payload.items() if key not in known_keys}
        return cls(
            source_key=str(payload["source_key"]),
            source_label=str(payload["source_label"]),
            expected_count=int(payload["expected_count"]),
            parsed_count=int(payload["parsed_count"]),
            ok=int(payload.get("ok", 0)),
            skip=int(payload.get("skip", 0)),
            duplicate=int(payload.get("duplicate", 0)),
            fail=int(payload.get("fail", 0)),
            unknown_type=int(payload.get("unknown_type", 0)),
            has_failures=bool(payload.get("has_failures", False)),
            coverage_status=payload.get("coverage_status"),
            extra=extra,
        )


@dataclass(slots=True)
class CoverageReport:
    path: Path
    label: str = "sources"
    _lock: threading.Lock = field(init=False, repr=False)
    _entries: list[CoverageEntry] = field(init=False, repr=False, default_factory=list)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self._lock = threading.Lock()
        self._entries = []

    def add(self, entry: CoverageEntry | dict[str, Any]) -> None:
        normalized = entry if isinstance(entry, CoverageEntry) else CoverageEntry.from_dict(entry)
        with self._lock:
            self._entries.append(normalized)

    def entries(self) -> list[CoverageEntry]:
        with self._lock:
            return list(self._entries)

    def summary(self) -> dict[str, int]:
        with self._lock:
            entries = list(self._entries)
        label = self.label
        return {
            f"{label}_count": len(entries),
            f"tam_{label}": sum(1 for item in entries if item.coverage_status == "tam"),
            f"eksik_{label}": sum(1 for item in entries if item.coverage_status == "eksik"),
            f"fazla_{label}": sum(1 for item in entries if item.coverage_status == "fazla"),
            f"bos_parse_{label}": sum(1 for item in entries if item.coverage_status == "bos_parse"),
            f"hata_{label}": sum(1 for item in entries if item.coverage_status == "hata"),
            "expected_total": sum(item.expected_count for item in entries),
            "parsed_total": sum(item.parsed_count for item in entries),
            "ok_total": sum(item.ok for item in entries),
            "skip_total": sum(item.skip for item in entries),
            "duplicate_total": sum(item.duplicate for item in entries),
            "fail_total": sum(item.fail for item in entries),
            "unknown_type_total": sum(item.unknown_type for item in entries),
        }

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            items = [entry.to_dict() for entry in self._entries]
        return {
            "generated_at": datetime.now().isoformat(),
            "summary": self.summary(),
            self.label: items,
        }

    def save(self) -> dict[str, Any]:
        payload = self.to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = Path(str(self.path) + ".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)
        return payload

    @classmethod
    def load(cls, path: Path, *, label: str = "sources") -> "CoverageReport":
        report = cls(path=Path(path), label=label)
        if not report.path.exists():
            return report
        raw = json.loads(report.path.read_text(encoding="utf-8"))
        for item in raw.get(label, []):
            report.add(item)
        return report
