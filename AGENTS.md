# AGENTS.md — Specter.ai

Türk hukuku için RAG tabanlı veri toplama ve ETL altyapısı. Faz 0 (veri toplama) devam ediyor.

## Setup

```bash
pip install -e ".[dev]"    # pytest, pytest-cov, ruff + base deps
pip install -e ".[etl]"    # tiktoken, nltk, pymupdf, tesseract, pdf2image, python-docx
```

Requires Python >=3.11.

## Dev commands

```bash
pytest tests/ -v                    # all tests (testpaths = ["tests"])
pytest tests/unit/test_hash_registry.py -v  # single test file
ruff check .                        # lint (line-length = 120, target-version = py311)
ruff format .                       # format
```

No CI workflows exist. No pre-commit hooks configured.

## Architecture

```
sources/<source>/                 # production source adapters — one downloader script per source
specter/                          # shared library
  core/                           # HashRegistry, Checkpoint, CoverageReport, Manifest, atomic I/O, HTTP session, etc.
  monitoring.py, source_registry.py
scrapers/                         # LEGACY ONLY — do NOT add new production code here (see scrapers/README.md)
config/                           # reference JSONs (institution lists, KMS indices)
data/raw/kararlar/                # court & board decisions (AIHM, AYM, Danistay, Rekabet, etc.)
data/raw/mevzuatlar/              # legislation & regulations (KMS, mevzuatgov, Resmi Gazete, etc.)
data/processed/, data/registry/   # gitignored output/data dirs
tests/unit/, tests/fixtures/, tests/snapshots/, tests/integration/
```

**Data taxonomy:** Every source is classified as `doc_type="karar"` or `doc_type="mevzuat"` in `specter/source_registry.py`. Output directories follow `data/raw/<doc_type>/<source_key>/`.

## Critical rules

1. **All scripts run from project root.** Path resolution uses `Path(__file__).resolve().parents[2]` or similar.
2. **Every production source must be registered** in `specter/source_registry.py`. The test `test_source_registry_covers_all_source_entrypoints` asserts that every `sources/**/*.py` (except `__init__.py` and `aym_common.py`) has a matching `SourceConfig`.
3. **`scrapers/` is off-limits** for new production code. Use `sources/` with the standard pattern.
4. **KMS prerequisite**: `config/kurumlar_mevzuatli.json` must exist before running `mevzuat_downloader.py`. If missing, it falls back to `config/detsis_master_kurumlar.json` + `config/detsis_mevzuat_durumu.json` to generate it. If both are absent, the source hard-fails.
5. **Atomic writes**: all outputs use `.part`/`.tmp` → rename pattern via `specter.core.atomic_io`.
6. **HashRegistry** uses SHA-256 (v3 format) with lazy v1/v2 migration.
7. **Monitoring**: first-ever run writes a baseline state; coverage-drop alerts only trigger on subsequent runs. Default error rate threshold = 0.05, coverage drop threshold = 0.05.

## Orchestrator

```bash
python run_source.py --source <key> [--dry-run] [--limit N] [--workers N] [--print-command]
python run_all.py --sources <key1> <key2> [--parallel N] [--retry-failed N] [--notify stdout|file|webhook]
python run_all.py --source-status implemented  # run all sources with readiness="implemented"
```

Source capabilities (dry-run, limit) are defined per-source in `source_registry.py`.
`run_source.py` passes through unknown args to the underlying script. `run_all.py` runs sources in parallel via `ThreadPoolExecutor` and evaluates monitoring alerts post-run.

## Snapshot tests

Snapshot tests use `tests/snapshots/*.json` sample files. Fixture data lives in `tests/fixtures/<source>/`. Test files follow pattern `test_*_snapshot.py`. These test parser logic against canned HTTP responses, not live endpoints.

## Turkcell conventions

- Turkish variable names and log messages throughout.
- Terminal output uses `TerminalReporter` from `specter.core`.
- JSON files are written with `ensure_ascii=False` and `encoding="utf-8"`.
