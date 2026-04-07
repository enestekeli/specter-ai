from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class SourcePaths:
    source_name: str
    raw_dir: Path
    metadata_dir: Path
    registry_dir: Path
    log_dir: Path
    checkpoint_file: Path
    hash_registry_file: Path
    removed_docs_file: Path
    coverage_report_file: Path
    manifest_file: Path
    run_summary_file: Path
    errors_file: Path
    log_file: Path


def build_source_paths(
    source_name: str,
    *,
    raw_subdir: str | None = None,
    root_dir: Path | str = ".",
) -> SourcePaths:
    root = Path(root_dir)
    raw_name = raw_subdir or source_name
    raw_dir = root / "data" / "raw" / raw_name
    metadata_dir = raw_dir / "metadata"
    registry_dir = root / "data" / "registry"
    log_dir = root / "logs" / "scrapers"

    return SourcePaths(
        source_name=source_name,
        raw_dir=raw_dir,
        metadata_dir=metadata_dir,
        registry_dir=registry_dir,
        log_dir=log_dir,
        checkpoint_file=registry_dir / f".checkpoint_{source_name}.json",
        hash_registry_file=registry_dir / f".hash_registry_{source_name}.json",
        removed_docs_file=registry_dir / f"removed_docs_{source_name}.jsonl",
        coverage_report_file=registry_dir / f"{source_name}_coverage_report.json",
        manifest_file=registry_dir / f"{source_name}_manifest.json",
        run_summary_file=registry_dir / f"{source_name}_run_summary.json",
        errors_file=registry_dir / f"{source_name}_errors.jsonl",
        log_file=log_dir / f"{source_name}.log",
    )


def metadata_json_path(raw_dir: Path | str, item_id: str) -> Path:
    return Path(raw_dir) / "metadata" / f"meta_{item_id}.json"
