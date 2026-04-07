"""
Unit tests - core public API
Calistir: pytest tests/unit/test_core_public_api.py -v
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter import core
from specter.core import Checkpoint, HashRegistry, TerminalReporter, atomic_io, build_source_paths, http, setup_logger


def test_core_module_exports_named_types():
    assert Checkpoint is core.Checkpoint
    assert HashRegistry is core.HashRegistry
    assert TerminalReporter is core.TerminalReporter
    assert atomic_io.atomic_write_json is core.atomic_write_json
    assert http.request_with_retry is core.request_with_retry


def test_build_source_paths_generates_standard_layout(tmp_path):
    paths = build_source_paths("aihm_turkiye", root_dir=tmp_path, raw_subdir="aihm_turkiye_kararlari")

    assert paths.raw_dir == tmp_path / "data" / "raw" / "aihm_turkiye_kararlari"
    assert paths.checkpoint_file == tmp_path / "data" / "registry" / ".checkpoint_aihm_turkiye.json"
    assert paths.hash_registry_file == tmp_path / "data" / "registry" / ".hash_registry_aihm_turkiye.json"
    assert paths.coverage_report_file == tmp_path / "data" / "registry" / "aihm_turkiye_coverage_report.json"
    assert paths.log_file == tmp_path / "logs" / "scrapers" / "aihm_turkiye.log"


def test_setup_logger_adds_rotating_file_and_stream_handler(tmp_path):
    logger = setup_logger(
        "specter.test.logger",
        log_file=tmp_path / "logs" / "scraper.log",
        max_bytes=1024,
        backup_count=2,
    )

    file_handlers = [handler for handler in logger.handlers if isinstance(handler, RotatingFileHandler)]
    stream_handlers = [handler for handler in logger.handlers if type(handler) is logging.StreamHandler]

    assert len(file_handlers) == 1
    assert len(stream_handlers) == 1
    assert Path(file_handlers[0].baseFilename) == (tmp_path / "logs" / "scraper.log").resolve()


def test_setup_logger_is_idempotent(tmp_path):
    name = "specter.test.logger.idempotent"
    first = setup_logger(name, log_file=tmp_path / "logs" / "same.log")
    second = setup_logger(name, log_file=tmp_path / "logs" / "same.log")

    assert first is second
    assert len(first.handlers) == 2
