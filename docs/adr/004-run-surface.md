# ADR-004: Run Surface Contract

- Status: Accepted
- Date: 2026-04-05
- Deciders: Specter.ai platform roadmap implementation

## Implementation Status

Bu karar uygulanmistir.

- `run_summary.json`, `coverage_report.json`, `errors.jsonl`, `manifest.json`,
  `removed_docs.jsonl` artifact ailesi production source'lara baglandi.
- `run_source.py`, `run_all.py` ve `specter/monitoring.py` bu canonical surface uzerinden calisiyor.
- Related:
  - [Registry Storage ADR](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/adr/003-registry-storage.md)
  - [Roadmap](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/architecture/roadmap.md)

## Context

Faz 3 sonunda production scraper'lar ortak `specter/core` primitive'lerine baglandi, ancak
run sonu cikti yÃ¼zeyi halen kaynaklara gore degisiyor.

Mevcut durum:

- `mevzuat_downloader.py`
  - kurum bazli `manifest.json`
  - global `removed_docs.jsonl`
  - global `coverage_report.json`
  - konsol ozet bilgisi var ama standart `run_summary.json` yok
- `mevzuatgov.py`
  - tur bazli `manifest.json`
  - global `removed_docs.jsonl`
  - global `coverage_report.json`
  - konsol ozet bilgisi var ama standart `run_summary.json` yok
- AYM / AIHM / DETSIS pipeline
  - benzer ozet bilgileri var
  - ama dosya isimleri ve schema garantisi yok

Faz 4 hedefi, her scraper'i ayni operasyonel yuzeye getirmektir. Orchestrator, monitoring ve
alerting ancak ortak bir run contract uzerinden güvenilir sekilde kurulabilir.

## Decision

Her production scraper run sonunda asagidaki run surface'i hedeflemelidir:

- `{output_dir}/run_summary.json`
- `{output_dir}/coverage_report.json`
- `{output_dir}/errors.jsonl`
- `{output_dir}/manifest.json`
- `{output_dir}/removed_docs.jsonl`

Bu dosyalar iki sinifa ayrilir:

- Zorunlu:
  - `run_summary.json`
  - `coverage_report.json`
  - `errors.jsonl`
- Kosullu / asamali:
  - `manifest.json`
  - `removed_docs.jsonl`

Kosullu demek:

- Kaynak manifest semantigine sahipse zorunludur
- Kaynakta "removed/restored" mantigi anlamsizsa dosya uretilmeyebilir
- Ama schema yine standardize edilir; yoksa nedeni `run_summary.json` icinde aciklanir

## Output Location Rule

Canonical kural:

- Her scraper icin tek bir `output_dir` vardir
- Run surface dosyalari bu dizinin kokunde yer alir
- Kaynaga ozel alt dizinler veya shard mantigi olabilir, ama contract dosyalari sabit adlarla
  kokte bulunur

Ornek:

```text
data/raw/mevzuat/
  run_summary.json
  coverage_report.json
  errors.jsonl
  removed_docs.jsonl
  kurum_slug_a/manifest.json
  kurum_slug_b/manifest.json
```

veya:

```text
data/raw/mevzuatgov/
  run_summary.json
  coverage_report.json
  errors.jsonl
  removed_docs.jsonl
  kanun/manifest.json
  yonetmelik/manifest.json
```

Karar:

- `manifest.json` logical olarak run surface'in parcasi kabul edilir
- fakat fiziksel konumu kaynaga gore shard bazli olabilir
- `run_summary.json` icinde `manifest_scope` acikca belirtilir:
  - `global`
  - `per_source_unit`

## File Contracts

### 1. `run_summary.json`

AmaÃ§:

- Run'in operasyonel ozeti
- orchestrator ve monitoring icin tek giris noktasi

Canonical schema:

```json
{
  "source": "kms",
  "run_started_at": "2026-04-05T10:30:00",
  "run_finished_at": "2026-04-05T11:02:10",
  "status": "success",
  "duration_seconds": 1930.0,
  "mode": {
    "dry_run": false,
    "limit": null
  },
  "scope": {
    "unit_type": "institution",
    "units_total": 201,
    "units_processed": 201,
    "units_failed": 3
  },
  "documents": {
    "expected_total": 36000,
    "discovered_total": 35980,
    "downloaded_ok": 120,
    "skipped": 35500,
    "duplicates": 15,
    "failed": 9,
    "bytes_written": 123456789
  },
  "coverage": {
    "status_counts": {
      "tam": 150,
      "eksik": 20,
      "fazla": 3,
      "bos_parse": 25,
      "hata": 3
    }
  },
  "artifacts": {
    "coverage_report": "coverage_report.json",
    "errors": "errors.jsonl",
    "removed_docs": "removed_docs.jsonl",
    "manifest_scope": "per_source_unit"
  }
}
```

Zorunlu alanlar:

- `source`
- `run_started_at`
- `run_finished_at`
- `status`
- `duration_seconds`
- `scope`
- `documents`
- `coverage`
- `artifacts`

`status` degerleri:

- `success`
- `partial`
- `failed`

Kural:

- Her run sonunda her zaman yazilir
- fatal crash disinda son bilinen durumla yazilmasi hedeflenir

### 2. `coverage_report.json`

AmaÃ§:

- Beklenen / parse edilen / islenen kapsam farkini detayli vermek

Canonical top-level schema:

```json
{
  "generated_at": "2026-04-05T11:02:10",
  "summary": {
    "unit_count": 201,
    "tam": 150,
    "eksik": 20,
    "fazla": 3,
    "bos_parse": 25,
    "hata": 3,
    "expected_total": 36000,
    "parsed_total": 35980,
    "ok_total": 120,
    "skip_total": 35500,
    "duplicate_total": 15,
    "fail_total": 9,
    "unknown_type_total": 2
  },
  "items": []
}
```

`items[]` icin canonical alanlar:

- `source_key`
- `source_label`
- `expected_count`
- `parsed_count`
- `ok`
- `skip`
- `duplicate`
- `fail`
- `unknown_type`
- `coverage_status`
- `has_failures`

Opsiyonel alanlar:

- `delta`
- `write_error`
- `empty_html`
- kaynak-ozel baska alanlar

Kural:

- `coverage_status` su degerlerden biri olmali:
  - `tam`
  - `eksik`
  - `fazla`
  - `bos_parse`
  - `hata`

### 3. `errors.jsonl`

AmaÃ§:

- Run sirasinda kaydedilen recoverable ve non-recoverable hatalarin append-only logu

Canonical line schema:

```json
{
  "timestamp": "2026-04-05T10:45:00",
  "source": "kms",
  "level": "error",
  "code": "pdf_download_failed",
  "message": "PDF yok/indirilemedi",
  "context": {
    "unit_id": "24301050",
    "doc_id": "12345"
  }
}
```

Zorunlu alanlar:

- `timestamp`
- `source`
- `level`
- `code`
- `message`

Opsiyonel:

- `context`
- `exception`

Kural:

- JSONL append-only format kullanilir
- Dosya yoksa hata olmamis kabul edilir
- Dosya varsa her satir ayri event'tir

### 4. `manifest.json`

AmaÃ§:

- Bir source unit icin son gorulen belge listesini tutmak

Onemli karar:

- `manifest.json` canonical artifact'tir
- ama fiziksel olarak global tek dosya olmak zorunda degildir
- kaynak yapisina gore `per_source_unit` saklanabilir

Canonical schema:

```json
{
  "manifest_version": 1,
  "source": "kms",
  "unit_key": "24301050",
  "unit_label": "Ornek Kurum",
  "fetched_at": "2026-04-05T10:30:00",
  "documents": []
}
```

`documents[]` icin minimum alanlar:

- `doc_id`
- `title`
- `url`

Opsiyonel:

- `category`
- `pdf_url`
- `metadata`

Karar:

- KMS ve mevzuatgov gibi shard'li kaynaklarda `manifest.json` per unit tutulur
- AYM / AIHM gibi liste temelli kaynaklarda global manifest ileride opsiyoneldir

### 5. `removed_docs.jsonl`

AmaÃ§:

- Manifest diff sonucu kaybolan veya geri gelen belgeleri event log olarak tutmak

Canonical line schema:

```json
{
  "timestamp": "2026-04-05T10:55:00",
  "event": "removed",
  "source": "mevzuatgov",
  "doc_id": "12345",
  "unit_key": "kanun",
  "unit_label": "Kanun",
  "title": "Ornek Baslik"
}
```

`event` degerleri:

- `removed`
- `restored`
- `confirmed_gone`

Karar:

- Faz 4 ilk adiminda `removed` ve `restored` zorunlu
- `confirmed_gone` event'i desteklenebilir ama ilk rollout'ta opsiyoneldir

## Required vs Optional Matrix

| Artifact | Zorunlu | Not |
|---|---:|---|
| `run_summary.json` | Evet | Her run sonunda tek canonical ozet |
| `coverage_report.json` | Evet | Her source icin coverage gorunurlugu zorunlu |
| `errors.jsonl` | Evet | Bos olabilir veya hic yaratilmayabilir; semantik olarak contract parcasi |
| `manifest.json` | Kosullu | Manifest mantigi olan kaynaklarda zorunlu |
| `removed_docs.jsonl` | Kosullu | Manifest diff yapan kaynaklarda zorunlu |

`errors.jsonl` notu:

- Dosyanin fiziksel olarak yoklugu "0 error" anlamina gelebilir
- ama artifact tipi contract'in parcasidir

## Consequences

### Positive

- Faz 4 sonrasinda her scraper orchestrator tarafindan ayni sekilde okunabilir
- Monitoring ve alerting run-summary + errors + coverage uzerinden standardize olur
- Manifest/removed semantics kaynaklar arasi karsilastirilabilir hale gelir

### Negative

- Bazi scraper'larda mevcut cikti yerlesimi degisecek
- `manifest.json` icin global-vs-sharded yorumuna dikkat edilmezse implementasyon karisabilir
- `errors.jsonl` bugune kadar olmayan scraper'larda ek instrumentation gerekir

## Implementation Guidance

`TASK-018` ve `TASK-019` su kurallarla ilerlemelidir:

- `core/manifest.py`
  - global tek dosyayi zorunlu varsaymamalidir
  - shard/per-unit kullanimi desteklemelidir
- `core/removed_registry.py`
  - append-only JSONL olarak calismalidir
  - `removed` / `restored` event semantigini canonical hale getirmelidir
- lifecycle migration'lar
  - her scraper icin `run_summary.json` üretimini zorunlu kilmalidir
  - `coverage_report.json` top-level schema'sini standardize etmelidir

## Final Decision

Run surface canonical contract'i asagidaki artifact ailesidir:

- `run_summary.json`
- `coverage_report.json`
- `errors.jsonl`
- `manifest.json`
- `removed_docs.jsonl`

Bu aileden:

- `run_summary.json` ve `coverage_report.json` her source icin zorunludur
- `manifest.json` ve `removed_docs.jsonl` manifest diff mantigi olan kaynaklarda zorunludur
- `errors.jsonl` artifact tipi tum source'lar icin standarttir

Faz 4 implementasyonu bu contract'i hedef alacaktir.
