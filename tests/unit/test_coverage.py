"""
Unit tests - coverage (specter/core/coverage.py)
Calistir: pytest tests/unit/test_coverage.py -v
"""

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.coverage import CoverageEntry, CoverageReport, classify_coverage


class TestClassification:
    def test_tam(self):
        assert classify_coverage(4, 4) == "tam"

    def test_eksik(self):
        assert classify_coverage(5, 3) == "eksik"

    def test_fazla(self):
        assert classify_coverage(2, 5) == "fazla"

    def test_bos_parse(self):
        assert classify_coverage(3, 0) == "bos_parse"

    def test_hata_overrides_other_statuses(self):
        assert classify_coverage(5, 5, has_failures=True) == "hata"


class TestCoverageEntry:
    def test_entry_infers_status(self):
        entry = CoverageEntry(
            source_key="kurum-1",
            source_label="Kurum 1",
            expected_count=10,
            parsed_count=7,
        )
        assert entry.coverage_status == "eksik"

    def test_entry_preserves_extra_fields(self):
        entry = CoverageEntry.from_dict(
            {
                "source_key": "kurum-1",
                "source_label": "Kurum 1",
                "expected_count": 5,
                "parsed_count": 5,
                "ok": 4,
                "extra_note": "sample",
            }
        )
        assert entry.extra == {"extra_note": "sample"}
        assert entry.to_dict()["extra_note"] == "sample"


class TestCoverageReport:
    def test_report_summary_counts_all_statuses(self, tmp_path):
        report = CoverageReport(tmp_path / "coverage.json", label="institutions")
        report.add(
            {
                "source_key": "k1",
                "source_label": "Kurum 1",
                "expected_count": 3,
                "parsed_count": 3,
                "ok": 2,
            }
        )
        report.add(
            {
                "source_key": "k2",
                "source_label": "Kurum 2",
                "expected_count": 5,
                "parsed_count": 2,
                "skip": 1,
            }
        )
        report.add(
            {
                "source_key": "k3",
                "source_label": "Kurum 3",
                "expected_count": 0,
                "parsed_count": 1,
                "duplicate": 1,
            }
        )
        report.add(
            {
                "source_key": "k4",
                "source_label": "Kurum 4",
                "expected_count": 7,
                "parsed_count": 0,
                "fail": 1,
                "has_failures": True,
            }
        )

        summary = report.summary()

        assert summary == {
            "institutions_count": 4,
            "tam_institutions": 1,
            "eksik_institutions": 1,
            "fazla_institutions": 1,
            "bos_parse_institutions": 0,
            "hata_institutions": 1,
            "expected_total": 15,
            "parsed_total": 6,
            "ok_total": 2,
            "skip_total": 1,
            "duplicate_total": 1,
            "fail_total": 1,
            "unknown_type_total": 0,
        }

    def test_save_and_load_roundtrip(self, tmp_path):
        path = tmp_path / "coverage.json"
        report = CoverageReport(path, label="per_type")
        report.add(
            CoverageEntry(
                source_key="kanun",
                source_label="Kanun",
                expected_count=12,
                parsed_count=12,
                ok=10,
                skip=2,
            )
        )

        payload = report.save()
        loaded = CoverageReport.load(path, label="per_type")

        assert path.exists() is True
        assert payload["summary"]["per_type_count"] == 1
        assert len(loaded.entries()) == 1
        assert loaded.entries()[0].source_key == "kanun"
        assert loaded.entries()[0].coverage_status == "tam"

    def test_save_is_atomic_and_preserves_original_on_crash(self, tmp_path, monkeypatch):
        path = tmp_path / "coverage.json"
        original = {
            "generated_at": "2026-04-05T00:00:00",
            "summary": {"institutions_count": 1},
            "institutions": [{"source_key": "stable"}],
        }
        path.write_text(json.dumps(original), encoding="utf-8")
        report = CoverageReport(path, label="institutions")
        report.add(
            {
                "source_key": "k1",
                "source_label": "Kurum 1",
                "expected_count": 1,
                "parsed_count": 1,
            }
        )

        def crash_replace(self, target):
            raise RuntimeError("simulated replace crash")

        monkeypatch.setattr(Path, "replace", crash_replace)

        with pytest.raises(RuntimeError, match="simulated replace crash"):
            report.save()

        assert json.loads(path.read_text(encoding="utf-8")) == original
        assert Path(str(path) + ".tmp").exists() is True
