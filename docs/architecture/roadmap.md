# Specter.ai — Scraper Platform Roadmap

> Bu belge `platform.md` mimarisinin uygulama planıdır.
> Her görev bağımsız çalışabilecek şekilde tanımlanmıştır (subagent-ready).
> Bağımlılık zinciri açıkça belirtilmiştir.
> **Durum: TÜM FAZLAR TAMAMLANDI ✅ — 29/29 task**

---

## Görev Anatomisi

Her görev aşağıdaki yapıyı izler:

```
TASK-XXX | İsim
Faz       : Hangi faza ait
Tip       : implement / audit / test / refactor / migrate / decide / organize
Bağımlı   : Hangi tasklar bitmeden başlanamaz
Girdi     : Hangi dosyalar/modüller gerekli
Çıktı     : Ne üretilecek
Başarı    : Tamamlandı sayılma kriteri
Paralellik: Aynı anda çalışabildiği tasklar
Efor      : S / M / L / XL (story point değil, karmaşıklık)
```

---

## FAZ 1 ✅ — Freeze

**Amaç:** Çalışan scraper'ları referans noktası olarak sabitle. Hiç büyük refactor yok.

**Durum:** BITTI.

**Guncel durum (2026-04-05):** TASK-001'den TASK-027'ye kadar roadmap kapsamindaki extraction, migration, orchestrator ve monitoring isleri tamamlandi. Kalan isler operasyonel hardening ve belge bakimidir.

### TASK-001 ✅ | Regression snapshot'ları oluştur

```
Faz       : 1
Tip       : test
Bağımlı   : —
Girdi     : sources/aihm/aihm_downloader.py
            sources/aym/aym_norm_downloader.py
            sources/aym/aym_siyasi_parti_downloader.py
            sources/kms/mevzuat_downloader.py
            sources/mevzuatgov/mevzuatgov.py
Çıktı     : tests/snapshots/{scraper}_output_sample.json (her scraper için)
            tests/unit/test_{scraper}_snapshot.py (her scraper için)
Başarı    : Her scraper için en az 3 çıktı snapshot'ı var.
            Snapshot testler green.
            CI'da çalışıyor.
Paralellik: Tüm snapshot'lar birbirinden bağımsız — 5 task paralel çalışır.
Efor      : M (scraper başına)
```

**Not:** Bu testler Faz 3 migration'larında davranış koruma güvencesi sağlayacak.
Migration öncesi bu task tamamlanmadan hiçbir scraper core'a taşınamaz.

---

### TASK-001B ✅ | detsis_kaysis_pipeline.py regression snapshot'ları

```
Faz       : 1
Tip       : test
Durum     : BITTI — kod donduruldu, production-ready
Bağımlı   : —
Girdi     : sources/detsis/detsis_kaysis_pipeline.py
            config/detsis_master_kurumlar.json  (collect-master çıktısı)
            config/detsis_mevzuat_durumu.json   (summarize-mevzuat çıktısı)
Çıktı     : tests/snapshots/detsis_pipeline_collect_sample.json
            tests/snapshots/detsis_pipeline_mevzuat_sample.json
            tests/unit/test_detsis_pipeline_snapshot.py
Başarı    : Snapshot testler green. CI'da çalışıyor.
Paralellik: TASK-001 ile tam paralel.
Efor      : M
```

`detsis_kaysis_pipeline.py` diğer production scraper'larla aynı statüde: freeze altında,
dondurulmuş, production çalışır durumda. Faz 3'te core migration'a girer, Faz 4'te lifecycle
standardını alır — aihm, aym, mevzuat_downloader ile aynı süreç.

---

## FAZ 2 ✅ — Core Extraction

**Amaç:** Ortak core modüllerini çıkar. Registry ölçek kararı ver.

**Sıra kısıtı:** `hash_registry` → `checkpoint` → `atomic_io` → `http` → `coverage`

Ama audit taskları hepsi paralel çalışabilir.

---

### TASK-002 ✅ | HashRegistry audit

```
Faz       : 2
Tip       : audit
Bağımlı   : —
Girdi     : sources/kms/mevzuat_downloader.py  (HashRegistry referansı)
            sources/aihm/aihm_downloader.py
            sources/aym/aym_norm_downloader.py
            sources/aym/aym_siyasi_parti_downloader.py
Çıktı     : docs/analysis/hash_registry_audit.md
              - Her scraper'daki HashRegistry implementasyonu özeti
              - Farklar ve ortak payda tespiti
              - Canonical sürüm için önerilen API surface
Başarı    : Belge yazıldı. Canonical API surface netleşti (metod isimleri, imzalar).
Paralellik: TASK-003, TASK-004, TASK-005 ile paralel çalışabilir.
Efor      : M
```

---

### TASK-003 ✅ | Checkpoint audit

```
Faz       : 2
Tip       : audit
Bağımlı   : —
Girdi     : sources/kms/mevzuat_downloader.py
            sources/aihm/aihm_downloader.py
            sources/aym/aym_norm_downloader.py
Çıktı     : docs/analysis/checkpoint_audit.md
              - mark/is_done/flush/reset mantıklarının karşılaştırması
              - dirty_ops pattern'in nerelerde kullanıldığı
              - Canonical API önerisi
Başarı    : Canonical checkpoint API surface netleşti.
Paralellik: TASK-002, TASK-004, TASK-005 ile paralel.
Efor      : S
```

**Guncel not (2026-04-07):** `specter/core/file_types.py` ile belge uzantisi
tespiti core seviyesine alindi. Bu helper su an `aihm`, `aym_norm`,
`aym_siyasi_parti`, `detsis`, `rekabet` ve `mevzuatgov` tarafinda aktif.
Ortak destek matrisi: `.pdf`, `.doc`, `.docx`, `.json`, `.html`,
fallback `.bin`.

---

### TASK-004 ✅ | Atomic I/O audit

```
Faz       : 2
Tip       : audit
Bağımlı   : —
Girdi     : sources/kms/mevzuat_downloader.py
            sources/detsis/detsis_kaysis_pipeline.py  (atomic_write_bytes referansı)
Çıktı     : docs/analysis/atomic_io_audit.md
              - .part → .replace pattern'in mevcut varyasyonları
              - JSON / bytes / JSONL yazım farklılıkları
              - Canonical API önerisi
Başarı    : Canonical atomic_io API surface netleşti.
Paralellik: TASK-002, TASK-003, TASK-005 ile paralel.
Efor      : S
```

---

### TASK-005 ✅ | HTTP / retry audit

```
Faz       : 2
Tip       : audit
Bağımlı   : —
Girdi     : sources/kms/mevzuat_downloader.py
            sources/aihm/aihm_downloader.py
            sources/aym/aym_norm_downloader.py
            sources/detsis/detsis_kaysis_pipeline.py  (request_with_retry referansı)
Çıktı     : docs/analysis/http_audit.md
              - thread-local session pattern'in her scraper'daki varyasyonu
              - retry/backoff parametreleri karşılaştırması
              - 429 / 5xx handling farkları
              - Canonical API önerisi
Başarı    : Canonical http API surface netleşti.
Paralellik: TASK-002, TASK-003, TASK-004 ile paralel.
Efor      : S
```

---

### TASK-006 ✅ | Registry ölçek kararı

```
Faz       : 2
Tip       : decide
Bağımlı   : TASK-002 (HashRegistry audit tamamlanmalı)
Girdi     : docs/analysis/hash_registry_audit.md
            Mevcut registry dosya boyutları (data/registry/*.json)
            36.000+ KMS belgesi + AYM + AİHM büyüme projeksiyonu
Çıktı     : docs/adr/003-registry-storage.md
              - JSON kalıyor mu, SQLite'a mı geçiliyor?
              - Karar gerekçesi ve trade-off analizi
              - Seçim: JSON → Faz 4'e kadar kilitlenir
                       SQLite → hash_registry.py SQLite üzerine inşa edilir
Başarı    : ADR belgesi yazıldı. Karar net. Ekip bilgilendirildi.
Paralellik: Diğer audit taskları bitince başlanabilir.
Efor      : S
```

---

### TASK-007 ✅ | core/hash_registry.py implementasyonu

```
Faz       : 2
Tip       : implement
Bağımlı   : TASK-002 (audit)
            TASK-006 (storage kararı)
Girdi     : docs/analysis/hash_registry_audit.md
            docs/adr/003-registry-storage.md
Çıktı     : specter/core/hash_registry.py
              - v1/v2/v3 migration desteği
              - duplicate tespiti
              - içerik değişiklik tespiti
              - thread-safe yazım
            tests/unit/test_hash_registry.py  (kapsamı genişlet)
Başarı    : Mevcut tests/unit/test_hash_registry.py yeşil.
            v1/v2/v3 migration testleri geçiyor.
            duplicate + değişiklik tespiti testleri geçiyor.
Paralellik: TASK-008 ile paralel (checkpoint bağımsız).
Efor      : M
```

---

### TASK-008 ✅ | core/checkpoint.py implementasyonu

```
Faz       : 2
Tip       : implement
Bağımlı   : TASK-003 (audit)
Girdi     : docs/analysis/checkpoint_audit.md
Çıktı     : specter/core/checkpoint.py
              - mark(key) / is_done(key) / flush() / reset()
              - dirty_ops batching desteği
              - JSON-backed, crash-safe
            tests/unit/test_checkpoint.py
Başarı    : mark/is_done/flush/reset testleri geçiyor.
            Crash simülasyonu testleri geçiyor.
Paralellik: TASK-007 ile paralel.
Efor      : S
```

---

### TASK-009 ✅ | core/atomic_io.py implementasyonu

```
Faz       : 2
Tip       : implement
Bağımlı   : TASK-004 (audit)
Girdi     : docs/analysis/atomic_io_audit.md
Çıktı     : specter/core/atomic_io.py
              - atomic_write_json(path, payload)
              - atomic_write_bytes(path, content)
              - atomic_append_jsonl(path, record)
            tests/unit/test_atomic_io.py
Başarı    : .part yazım testi geçiyor.
            Crash simülasyonu testi geçiyor (yarım .part kalıyor, orijinal korunuyor).
            JSONL append testi geçiyor.
Paralellik: TASK-007, TASK-008 ile paralel.
Efor      : S
```

---

### TASK-010 ✅ | core/http.py implementasyonu

```
Faz       : 2
Tip       : implement
Bağımlı   : TASK-005 (audit)
Girdi     : docs/analysis/http_audit.md
Çıktı     : specter/core/http.py
              - build_session(headers, base_url) → requests.Session (thread-local)
              - request_with_retry(session, method, url, *, max_retries, backoff_base,
                                   retry_statuses, **kwargs) → requests.Response
              - Exponential backoff + jitter
              - 429 Retry-After header desteği
              - Non-retryable status (4xx except 429) fast-fail
            tests/unit/test_http.py
              - retry/backoff davranışı (mock server veya responses library)
              - 429 handling
              - timeout
Başarı    : Tüm testler yeşil.
            Hem scraper hem de detsis_kaysis_pipeline.py'nin retry parametreleriyle uyumlu.
Paralellik: TASK-007, TASK-008, TASK-009 ile paralel (bağımsız).
Efor      : M
```

---

### TASK-011 ✅ | core/coverage.py implementasyonu

```
Faz       : 2
Tip       : implement
Bağımlı   : —  (HTTP veya diğer core modüllerine teknik bağımlılık yok)
Girdi     : sources/kms/mevzuat_downloader.py  (coverage referansı)
Çıktı     : specter/core/coverage.py
              - CoverageReport dataclass
              - sınıflandırma: tam / eksik / fazla / bos_parse / hata
              - expected vs parsed count karşılaştırma
              - JSON serialize/deserialize
            tests/unit/test_coverage.py
Başarı    : Tüm sınıflandırma senaryoları test edildi. Yeşil.
Paralellik: TASK-007, TASK-008, TASK-009, TASK-010 ile tam paralel — bağımsız modül.
Efor      : S
```

**Not:** Önceki versiyonda "TASK-010 bitmeli" yazıyordu; bu yanlıştı.
`coverage.py` HTTP katmanını kullanmaz — sadece sayım ve sınıflandırma yapar.
TASK-010 ile aynı anda başlanabilir, TASK-012 beklenebilir.

---

### TASK-012 ✅ | core/ __init__.py ve public API

```
Faz       : 2
Tip       : organize
Bağımlı   : TASK-007, TASK-008, TASK-009, TASK-010, TASK-011
Girdi     : specter/core/ altındaki tüm modüller
Çıktı     : specter/__init__.py
            specter/core/__init__.py  (public exports)
            specter/core/paths.py     (standart çıktı yolları)
            specter/core/logging_utils.py  (rotating log, stream handler)
Başarı    : from specter.core import HashRegistry, Checkpoint, http, atomic_io çalışıyor.
            paths.py tüm scraper çıktı yollarını üretiyor.
            logging_utils.py rotating log + console handler kuruyor.
Paralellik: —
Efor      : S
```

---

## FAZ 3 ✅ — Pilot Migration

**Amaç:** Core modülleri gerçek scraper'lara bağla. Davranış bozulmasız.

**Kural:** Her migration öncesi o scraper'ın snapshot testi (TASK-001) tamamlanmış olmalı.

---

### TASK-013 ✅ | mevzuat_downloader.py → core migration

```
Faz       : 3
Tip       : migrate
Bağımlı   : TASK-001 (snapshot test — mevzuat_downloader)
            TASK-007 (hash_registry)
            TASK-008 (checkpoint)
            TASK-009 (atomic_io)
            TASK-010 (http)
            TASK-011 (coverage)
            TASK-012 (core public API)
Girdi     : sources/kms/mevzuat_downloader.py
            specter/core/
Çıktı     : sources/kms/mevzuat_downloader.py  (core bağlantılı, temizlenmiş)
              - Kendi HashRegistry kaldırıldı → specter.core.HashRegistry
              - Kendi Checkpoint kaldırıldı → specter.core.Checkpoint
              - Kendi retry/session kaldırıldı → specter.core.http
              - Kendi atomic write kaldırıldı → specter.core.atomic_io
              - Coverage → specter.core.CoverageReport
Başarı    : TASK-001'den gelen snapshot testleri hâlâ yeşil.
            Duplicate kod yok (kaysis_common.py, inline retry vb.).
            Production çalışır durumda.
Paralellik: TASK-014 ile paralel (farklı scraper).
Efor      : L
```

---

### TASK-014 ✅ | aihm_downloader.py → core migration

```
Faz       : 3
Tip       : migrate
Bağımlı   : TASK-001 (snapshot test — aihm)
            TASK-012 (core public API)
            TASK-013 tamamlandı (core API ilk production kullanımdan geçti — stabil)
Girdi     : sources/aihm/aihm_downloader.py
            specter/core/
Çıktı     : sources/aihm/aihm_downloader.py  (core bağlantılı)
              - HashRegistry, Checkpoint, http, atomic_io → core
              - HUDOC query ve AİHM-specific metadata yerinde
Başarı    : Snapshot testler yeşil. Production çalışıyor.
Paralellik: TASK-015 ile paralel — ikisi aynı anda başlanabilir.
            (Her ikisi de TASK-013 sonrasına bağımlı; TASK-013 bitince
             TASK-014 ve TASK-015 birbirini beklemez.)
Efor      : M
```

---

### TASK-015 ✅ | aym_downloader.py → core migration

```
Faz       : 3
Tip       : migrate
Bağımlı   : TASK-001 (snapshot test — aym)
            TASK-012 (core public API)
            TASK-013 tamamlandı (core API stabil)
Girdi     : sources/aym/aym_norm_downloader.py
            specter/core/
Çıktı     : sources/aym/aym_norm_downloader.py  (core bağlantılı)
              - parse_list_page, parse_detail_page, normlar[], iptal_var yerinde
              - Infrastructure → core
Başarı    : Snapshot testler yeşil.
Paralellik: TASK-014 ile paralel — her ikisi de TASK-013 sonrası bağımsız çalışır.
            (TASK-016 bu task'a bağımlı — TASK-014'e değil.)
Efor      : M
```

---

### TASK-016 ✅ | aym_siyasi_parti_downloader.py → core migration

```
Faz       : 3
Tip       : migrate
Bağımlı   : TASK-001 (snapshot test — aym_siyasi_parti)
            TASK-015 (aym_downloader migration bitmeli — ortak AYM pattern için)
Girdi     : sources/aym/aym_siyasi_parti_downloader.py
            sources/aym/aym_norm_downloader.py  (ortak AYM pattern referansı)
            specter/core/
Çıktı     : sources/aym/aym_siyasi_parti_downloader.py  (core bağlantılı)
            sources/aym/aym_common.py  (ilk taslak — iki AYM scraper'ın ortak kodu)
              - session builder
              - request_with_retry wrapper
              - date helpers
              - PDF link extraction fallback
Başarı    : Snapshot testler yeşil.
            aym_common.py iki scraper tarafından import ediliyor, duplicate yok.
Paralellik: —
Efor      : M
```

---

### TASK-016B ✅ | detsis_kaysis_pipeline.py → core migration

```
Faz       : 3
Tip       : migrate
Bağımlı   : TASK-001B (snapshot test — detsis pipeline)
            TASK-012 (core public API)
            TASK-013 tamamlandı (core API stabil)
Girdi     : sources/detsis/detsis_kaysis_pipeline.py
            specter/core/
Çıktı     : sources/detsis/detsis_kaysis_pipeline.py  (core bağlantılı)
              - Kendi request_with_retry → specter.core.http
              - Kendi atomic_write_bytes / save_json → specter.core.atomic_io
              - Kendi get_session() → specter.core.http.build_session()
              - PRESETS, subcommand mantığı, is_mevzuat_table() yerinde kalır
Başarı    : Snapshot testler yeşil. Pipeline production çalışıyor.
            Duplicate infrastructure kodu yok.
Paralellik: TASK-014, TASK-015 ile paralel — hepsi TASK-013 sonrası bağımsız.
Efor      : M
```

---

## FAZ 4 ✅ — Lifecycle Standardization

**Amaç:** Her scraper aynı run yüzeyine sahip olsun.

---

### TASK-017 ✅ | Run surface contract tanımla

```
Faz       : 4
Tip       : decide
Bağımlı   : Faz 3 tamamlandı (tüm scraper'lar core'a bağlı)
Girdi     : sources/kms/mevzuat_downloader.py  (manifest/removed referansı)
            sources/mevzuatgov/mevzuatgov.py           (removed/restored referansı)
Çıktı     : docs/adr/004-run-surface.md
              Her run sonunda garanti edilen dosyalar:
                - {output_dir}/run_summary.json
                - {output_dir}/coverage_report.json
                - {output_dir}/errors.jsonl
                - {output_dir}/manifest.json
                - {output_dir}/removed_docs.jsonl
              Her dosyanın şeması
              Zorunlu vs opsiyonel ayrımı (bazı kaynaklarda manifest aşamalı)
Başarı    : ADR belgesi onaylandı. Şema netleşti.
Paralellik: TASK-018 ile paralel (manifest impl bağımsız araştırılabilir).
Efor      : S
```

---

### TASK-018 ✅ | core/manifest.py implementasyonu

```
Faz       : 4
Tip       : implement
Bağımlı   : TASK-017 (run surface contract)
Girdi     : docs/adr/004-run-surface.md
            sources/kms/mevzuat_downloader.py  (manifest TTL referansı)
Çıktı     : specter/core/manifest.py
              - Manifest sınıfı: görülen liste yönetimi
              - TTL desteği (manifest ne zaman yenilenmeli)
              - new / removed / unchanged diff üretimi
            tests/unit/test_manifest.py
Başarı    : new/removed/unchanged diff testleri yeşil.
            TTL expiry testleri yeşil.
Paralellik: TASK-019 ile paralel.
Efor      : M
```

---

### TASK-019 ✅ | core/removed_registry.py implementasyonu

```
Faz       : 4
Tip       : implement
Bağımlı   : TASK-017 (run surface contract)
Girdi     : sources/kms/mevzuat_downloader.py
            sources/mevzuatgov/mevzuatgov.py  (removed/restored mantığı)
Çıktı     : specter/core/removed_registry.py
              - JSONL event log (removed / restored / confirmed_gone)
              - append-only yazım
              - son durum sorgulama
            tests/unit/test_removed_registry.py
Başarı    : Testler yeşil. Event log append-only korunuyor.
Paralellik: TASK-018 ile paralel.
Efor      : S
```

---

### TASK-020 ✅ | Lifecycle'ı tüm scraper'lara uygula

```
Faz       : 4
Tip       : migrate
Bağımlı   : TASK-018 (manifest)
            TASK-019 (removed_registry)
            TASK-001B (detsis_kaysis_pipeline — Faz 1 stabilizasyon)
Girdi     : specter/core/manifest.py
            specter/core/removed_registry.py
            Tüm production scraper'lar (5 legacy + detsis_kaysis_pipeline)
Çıktı     : Her scraper run sonunda standart dosyaları üretiyor:
              run_summary.json, coverage_report.json, errors.jsonl,
              manifest.json, removed_docs.jsonl
Başarı    : 6 scraper'ın tamamı standart çıktı üretiyor.
            Snapshot testler hâlâ yeşil (5 legacy + detsis).
Paralellik: Her scraper bağımsız migrate edilebilir.
Efor      : M (scraper başına)
```

---

### TASK-021 ✅ | kaysis_mevzuat_filter.py → tools/ taşıması

```
Faz       : 4
Tip       : organize
Bağımlı   : TASK-020 (lifecycle standardization tamamlandı)
Girdi     : tools/kaysis_mevzuat_filter.py
Çıktı     : tools/kaysis_mevzuat_filter.py
            tools/kaysis_mevzuat_filter.py kaldırıldı
            Import yolları güncellendi
Başarı    : tools/ altından çalışıyor. Eski path'den import eden yoksa temiz geçiş.
Paralellik: —
Efor      : S
```

---

## FAZ 5 ✅ — Source Reorganization

**Amaç:** Dizin yapısını scraper ailelerine göre düzenle.

**Ön koşul:** Core extraction (Faz 2) ve pilot migration (Faz 3) tamamlanmış olmalı.

---

### TASK-022 ✅ | Hedef dizin yapısını oluştur

```
Faz       : 5
Tip       : organize
Bağımlı   : Faz 4 tamamlandı
Çıktı     : sources/
              aihm/
              aym/
              kms/
              mevzuatgov/
            tools/
            specter/
              core/
Başarı    : Dizin yapısı oluşturuldu. __init__.py'ler mevcut.
Paralellik: —
Efor      : S
```

---

### TASK-023 ✅ | Scraper'ları sources/ altına taşı

```
Faz       : 5
Tip       : organize
Bağımlı   : TASK-022
Girdi     : scrapers/*.py (tüm production scraper'lar)
Çıktı     : sources/kms/mevzuat_downloader.py
            sources/aihm/aihm_downloader.py
            sources/aym/aym_norm_downloader.py
            sources/aym/aym_siyasi_parti_downloader.py
            sources/mevzuatgov/mevzuatgov.py
            sources/aym/aym_common.py
Başarı    : Tüm snapshot testler hâlâ yeşil.
            Import yolları güncellendi.
            scrapers/ dizininde artık sadece legacy/araştırma scriptleri kaldı.
Paralellik: Her kaynak ailesi paralel taşınabilir.
Efor      : S
```

---

### TASK-024 ✅ | mevzuatgov.py async→sync değerlendirmesi

```
Faz       : 5
Tip       : decide
Bağımlı   : TASK-023 (taşıma tamamlandı)
Girdi     : sources/mevzuatgov/mevzuatgov.py
            specter/core/http.py
Çıktı     : docs/adr/005-mevzuatgov-sync.md
              - async → sync geçişinin maliyeti
              - ThreadPoolExecutor ile eşdeğer performans sağlanabilir mi?
              - Karar: geçiş yapılıyor / async olarak izole kalıyor
Başarı    : ADR belgesi onaylandı.
Paralellik: —
Efor      : S
```

---

## FAZ 6 ✅ — Orchestrator + Monitoring

**Amaç:** Tüm kaynakları tek komutla çalıştır. Hata eşiği ve coverage düşüşünü izle.

---

### TASK-025 ✅ | run_source.py implementasyonu

```
Faz       : 6
Tip       : implement
Bağımlı   : Faz 5 tamamlandı (tüm scraper'lar sources/ altında)
Girdi     : sources/ altındaki tüm scraper'lar
            specter/core/
Çıktı     : run_source.py
              - python run_source.py --source kms
              - python run_source.py --source aihm
              - python run_source.py --source aym_norm
              - python run_source.py --source aym_siyasi_parti
              - python run_source.py --source detsis
              - python run_source.py --source mevzuatgov
              - --dry-run desteği
              - --limit desteği
Başarı    : Her kaynak ayrı ayrı çalışıyor.
            run_summary.json üretiliyor.
Paralellik: TASK-026 ile paralel (run_all bağımsız tasarlanabilir).
Efor      : M
```

---

### TASK-026 ✅ | run_all.py implementasyonu

```
Faz       : 6
Tip       : implement
Bağımlı   : TASK-025
Girdi     : run_source.py
Çıktı     : run_all.py
              - Tüm kaynakları sırayla çalıştır
              - --parallel desteği (ThreadPoolExecutor ile kaynak bazlı)
              - Genel run özeti üret: global_run_summary.json
              - --notify flag: run sonucu bildirimi (webhook / stdout / dosya)
Başarı    : python run_all.py çalışıyor. global_run_summary.json üretiliyor.
Paralellik: —
Efor      : M
```

---

### TASK-027 ✅ | Monitoring ve alerting

```
Faz       : 6
Tip       : implement
Bağımlı   : TASK-026
Girdi     : run_all.py
            specter/core/coverage.py
Çıktı     : specter/monitoring.py
              - errors.jsonl eşik kontrolü (örn. hata_orani > %5 → alert)
              - coverage düşüş tespiti (önceki run'a göre)
              - Alert kanalı: stdout / dosya / webhook (konfigüre edilebilir)
Başarı    : Eşik aşımında alert üretiliyor.
            Coverage düşüşü loglanıyor.
Paralellik: —
Efor      : M
```

---

## Bağımlılık Grafiği

```
FAZ 1
├── TASK-001  (snapshot testler — 5 legacy scraper) ─────────────┐
└── TASK-001B (detsis pipeline stabilizasyon) ──────────────────┐│

FAZ 2 (paralel audit bloğu)                                       │
├── TASK-002 (HashRegistry audit) ──→ TASK-006 (storage kararı)  │
├── TASK-003 (Checkpoint audit)                                   │
├── TASK-004 (Atomic IO audit)                                    │
└── TASK-005 (HTTP audit)                                         │
                                                                  │
FAZ 2 (paralel implement bloğu)                                   │
├── TASK-007 (hash_registry.py) ◄── TASK-002 + TASK-006          │
├── TASK-008 (checkpoint.py) ◄── TASK-003                        │
├── TASK-009 (atomic_io.py) ◄── TASK-004                         │
├── TASK-010 (http.py) ◄── TASK-005                              │
└── TASK-011 (coverage.py)                                        │
         └──────────────────→ TASK-012 (core public API)          │
                                                                  │
FAZ 3                                                              │
├── TASK-013 (mevzuat_downloader) ◄── TASK-001 + TASK-012 ◄──────┘│
├── TASK-014 (aihm) ◄── TASK-001 + TASK-013                         │
├── TASK-015 (aym) ◄── TASK-001 + TASK-013                         │
├── TASK-016 (aym_siyasi_parti) ◄── TASK-001 + TASK-015            │
└── TASK-016B (detsis pipeline) ◄── TASK-001B + TASK-012 + TASK-013 │
     (TASK-014, TASK-015 ile paralel)                              │

FAZ 4                                                              │
├── TASK-017 (run surface contract) ◄── Faz 3 bitti                │
├── TASK-018 (manifest) ◄── TASK-017                               │
├── TASK-019 (removed_registry) ◄── TASK-017                       │
├── TASK-020 (lifecycle uygula — 6 scraper) ◄── TASK-018 + TASK-019│
└── TASK-021 (tools/ taşıma) ◄── TASK-020 ◄───────────────────────┘

FAZ 5
├── TASK-022 (dizin yapısı) ◄── Faz 4 bitti
├── TASK-023 (scraper taşıma) ◄── TASK-022
└── TASK-024 (mevzuatgov async karar) ◄── TASK-023

FAZ 6
├── TASK-025 (run_source.py) ◄── Faz 5 bitti
├── TASK-026 (run_all.py) ◄── TASK-025
└── TASK-027 (monitoring) ◄── TASK-026
```

---

## Paralel Çalışma Haritası

Hangi tasklar aynı anda çalışabilir:

| Sprint | Paralel tasklar |
|---|---|
| Sprint 1 | TASK-001 (5 legacy scraper snapshot'ı paralel) + TASK-001B (detsis pipeline stabilizasyon) |
| Sprint 2 | TASK-002, TASK-003, TASK-004, TASK-005 (4 paralel audit) |
| Sprint 3 | TASK-006 (storage kararı sonrası) |
| Sprint 4 | TASK-007, TASK-008, TASK-009, TASK-010, TASK-011 (5 paralel implement) |
| Sprint 5 | TASK-012 (core API) |
| Sprint 6 | TASK-013 (birinci pilot — tek başına; core API'nin ilk production testi) |
| Sprint 7 | TASK-014 + TASK-015 + TASK-016B (3 paralel — hepsi TASK-013 sonrası bağımsız) |
| Sprint 8 | TASK-016 (TASK-015 bitmeli — aym_common.py için) |
| Sprint 9 | TASK-017, TASK-018, TASK-019 (3 paralel) |
| Sprint 10 | TASK-020 (her scraper paralel) + TASK-021 |
| Sprint 11 | TASK-022, TASK-023, TASK-024 |
| Sprint 12 | TASK-025, TASK-026 |
| Sprint 13 | TASK-027 |

---

## Efor Özeti

| Faz | Task sayısı | Toplam Efor |
|---|---|---|
| Faz 1 | 2 | M×5 (snapshots) + M (detsis) = L |
| Faz 2 | 11 | S×6 + M×4 + decide×1 = XL |
| Faz 3 | 5 | M×4 + L×1 = XL |
| Faz 4 | 5 | S×3 + M×2 = L |
| Faz 5 | 3 | S×2 + decide×1 = M |
| Faz 6 | 3 | M×3 = L |
| **Toplam** | **29** | **~8-12 hafta (gerçekçi)** |

**Süre tahmini notu:** ~6-8 hafta yalnızca audit + implement süresini kapsar.
Gerçekçi toplam için şu ek süreler hesaba katılmalı:
- Snapshot fixture üretimi: Her scraper için canlı çıktı üretmek + edge case'leri kapsamak
  zaman alır — özellikle `mevzuatgov.py` async yapısı nedeniyle.
- Kırılan migration debug süresi: Faz 3'te en az bir snapshot test ilk denemede kırmızıya
  dönecektir; bu standart — debug + fix süresi sprint'e dahil edilmeli.
- TASK-006 registry karar gecikmesi: SQLite kararı alınırsa `hash_registry.py` tasarımı
  baştan yapılır — TASK-007 yeniden başlar.
Gerçekçi toplam: **~8-12 hafta** (tam zamanlı odaklanmayla 8, paralel başka işler varsa 12).

---

## Kritik Riskler ve Tetikleyiciler

| Risk | Tetikleyici | Aksiyon |
|---|---|---|
| JSON registry ölçek sorunu | registry/.json > 50MB **veya** load/save latency > 2s **veya** concurrent write çakışması görüldü | TASK-006'yı öne çek — SQLite seçimi |
| Migration sırasında davranış kırılması | Snapshot test kırmızıya döndü | Migration durdur — audit yap |
| Snapshot fixture üretimi uzadı | canlı çıktı üretmek beklenenden uzun sürüyor | Faz 3 başlangıcını kaydır — TASK-001 tamamlanmadan TASK-013 başlamaz |
| Migration debug gecikmesi | TASK-013 ilk denemede yeşile geçmedi | Sprint buffer ekle — bu beklenen durum, plan kayması değil |
| Async/sync gerilimi | mevzuatgov.py core'a bağlanamıyor | TASK-024 öne çek — izolasyon kararı al |
| Class duplication tekrarı | Yeni scraper yazıldı, kendi HashRegistry'si var | Core extraction önceliğini artır |
| Faz sırası atlama | Faz 2 bitmeden Faz 5 denendi | Bağımlılık grafiğini zorla — sıra kısıtı geçerli |


## Kapanis Notlari

- `scrapers/` artik production source dizini degildir; legacy, research ve temporary scriptler icin ayrilir.
- KMS source, `config/kurumlar_mevzuatli.json` eksikse DETSIS tabanli fallback uretmeyi dener.
- Monitoring ilk run'da coverage drop alert vermez; once baseline state olusturur.
