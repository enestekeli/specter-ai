# Changelog — Specter.ai

Tüm önemli değişiklikler bu dosyada kayıt altına alınır.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.0.0/)

---

## [0.3.0] — 2026-03-29

### Added
- `data/registry/` — checkpoint ve hash registry dosyaları `data/raw/` dışına taşındı
- `config/` — tüm referans JSON'lar merkezi dizine alındı
- `scrapers/` — veri toplama scriptleri ayrı dizine alındı
- `docs/architecture/`, `docs/analysis/`, `docs/adr/` — doküman hiyerarşisi
- `etl/`, `tests/`, `archive/` — gelecek katmanlar için iskelet
- `pyproject.toml` — bağımlılık yönetimi
- `.gitignore` — standart Python + veri projesi

### Changed — `scrapers/mevzuat_downloader.py`
- `HashRegistry`: MD5 → SHA-256 (v3 format, lazy v1/v2 migration)
- `RemovedDocsRegistry`: event log (removed/restored), dedup, startup state recovery
- Manifest diff bug fix: TTL expired senaryosunda eski docs bellekte tutulur
- `--doc-workers` arg: kurum içi paralellizm dışarıdan kontrol edilebilir
- `--delay-factor` arg: gecikme çarpanı (0.5 = 2× hızlı)
- `build_session(warmup=False)`: inner thread'ler gereksiz warmup GET yapmaz
- mtime+size pre-filter: 2.+ run'larda hash hesaplama atlanır
- `flush()` her 10 kurumda bir + sonda garantili (was: her kurum)
- `flush()` v3 format tutarlılığı düzeltildi
- Tüm yazımlar atomik (.part/.tmp → replace)

### Changed — `scrapers/aym_downloader.py`
- `HashRegistry`: MD5 → SHA-256 (v3 format, lazy migration)
- `_save()`: atomik yazım (.tmp → replace)

---

## [0.2.0] — 2026-03-28

### Added
- `aym_downloader.py`: AYM Norm Kararları indirici (pipeline, thread pool, checkpoint)
- `HashRegistry` v2: duplicate + değişiklik tespiti için çift index
- `anayasa_maddeleri` normalize: "60. ve 62. maddeler" → ["60", "62"]
- 97 eski meta JSON patch scripti ile güncellendi

### Changed — `mevzuat_downloader.py`
- Checkpoint mimari: kurum atlamaktan hash bazlı dosya atlamaya geçiş
- 7 kritik fix: atomik yazım, manifest TTL, eski hash temizlik, PDF header, connection pool, konsolide rapor, lock optimizasyon
- `RemovedDocsRegistry` (v1): fiziksel silme yok, arşiv semantiği
- `DOC_WORKERS=4`: kurum içi paralellizm
- `--manifest-ttl-days` arg

---

## [0.1.0] — 2026-03-27

### Added
- `kaysis_kurum_scraper.py`: 1.847 kurum keşfi
- `kaysis_mevzuat_filter.py`: 201 mevzuatlı kurum tespiti
- `mevzuat_downloader.py` v1: KMS 201 kurum, PDF+HTML, checkpoint/resume
- `kurumlar_mevzuatli.json`: 201 kurum listesi
- Mimari dokümanlar: masterplan, veri mimarisi, mulga/temporal çözüm
