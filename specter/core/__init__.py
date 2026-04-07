"""Core utilities for Specter."""

from . import atomic_io, http
from .atomic_io import atomic_append_jsonl, atomic_write_bytes, atomic_write_json
from .checkpoint import Checkpoint
from .coverage import CoverageEntry, CoverageReport, classify_coverage
from .file_types import detect_download_extension
from .hash_registry import HashRegistry
from .http import build_session, get_thread_session, request_with_retry
from .logging_utils import setup_logger
from .lifecycle import build_manifest_index, ensure_jsonl_artifact, write_json_artifact, write_run_summary
from .manifest import Manifest, ManifestDiff
from .paths import SourcePaths, build_source_paths, metadata_json_path
from .removed_registry import RemovedEvent, RemovedRegistry
from .terminal_reporter import TerminalReporter

__all__ = [
    "atomic_io",
    "atomic_append_jsonl",
    "atomic_write_bytes",
    "atomic_write_json",
    "build_session",
    "build_manifest_index",
    "build_source_paths",
    "Checkpoint",
    "classify_coverage",
    "CoverageEntry",
    "CoverageReport",
    "detect_download_extension",
    "ensure_jsonl_artifact",
    "get_thread_session",
    "HashRegistry",
    "http",
    "Manifest",
    "ManifestDiff",
    "metadata_json_path",
    "RemovedEvent",
    "RemovedRegistry",
    "request_with_retry",
    "setup_logger",
    "SourcePaths",
    "TerminalReporter",
    "write_json_artifact",
    "write_run_summary",
]
