# Specter.ai — Scraper Platform Mimarisi

> Bu belge yaşayan bir yol haritasıdır.
> Yeni kaynaklar ve refactor kararları geldikçe güncellenecektir.

---

## Amaç

Specter.ai scraper yapısını iyi çalışan bağımsız scriptlerden, ortak standartları olan bir scraping platformuna taşımak.

Bu yol haritası iki ayrı değerlendirmenin birleşimidir:
- Mevcut scraper'ların güçlü taraflarını koruma
- Ortak core, veri modeli ve orchestration katmanını kademeli olarak çıkarma

Temel ilke:
- Çalışan scraper'ları çöpe atma
- Büyük rewrite yapma
- Kademeli extraction refactor uygula

---

## Mevcut Durum

### Olgun scraper'lar

- `sources/aihm/aihm_downloader.py`
- `sources/aym/aym_norm_downloader.py`
- `sources/aym/aym_siyasi_parti_downloader.py`

Bu dosyalarda artık şu operasyonel yapı oturmuş durumda:
- thread-local session
- retry/backoff
- checkpoint
- hash registry
- remote change detection
- missing report / coverage kontrolü
- rotating log
- env/config override

### Yarı framework olmuş parçalar

- `sources/aym/aym_common.py`
- `scrapers/kaysis_kurum_scraper.py`
- `tools/kaysis_mevzuat_filter.py`

Burada ortaklaştırma başlamış ama kaynak-özel sınırı aşılmamış.

### Mimari referans adayları

- `sources/kms/mevzuat_downloader.py`
- `sources/mevzuatgov/mevzuatgov.py`

Bu iki dosyada lifecycle seviyesi daha yüksek:
- manifest
- removed/restored mantığı
- coverage report
- atomic write
- validation
- tür/status bazlı sonuç yönetimi

---

## Ana Teşhis

Sorun artık scraper kalitesinden çok sistem seviyesinde standardizasyon eksikliği.

Bugünkü resim:
- İyi scraper'lar var
- Ortak core yok
- Ortak veri modeli net değil
- Discovery / downloader / audit araçları aynı katmanda duruyor
- Orchestration eksik

Hedef:
- iyi scriptler değil
- iyi bir scraping operating system

---

## Kritik Mimari Gerilim: Async vs Sync

Bu belgenin ilk versiyonunda ele alınmamış en önemli teknik soru.

### Mevcut durum

| Scraper | Çalışma modeli |
|---|---|
| `mevzuatgov.py` | `aiohttp` + `aiofiles` (async) |
| `mevzuat_downloader.py` | `requests` (sync + ThreadPoolExecutor) |
| `aym_downloader.py` | `requests` (sync + ThreadPoolExecutor) |
| `aihm_downloader.py` | `requests` (sync + ThreadPoolExecutor) |
| `aym_siyasi_parti_downloader.py` | `requests` (sync + ThreadPoolExecutor) |

### Karar

`core/http.py` çift model desteklemeyecek. Tek model seçilecek.

**Seçim: Sync (requests + ThreadPoolExecutor)**

Gerekçe:
- 4 scraper sync, 1 scraper async — çoğunluk sync
- `mevzuatgov.py` async'e geçişin getirisi yüksek olmuş ama migration maliyeti de yüksekti
- `core/http.py` async olursa tüm sync scraper'lar rewrite gerektirir — büyük rewrite yapma prensibine aykırı
- ThreadPoolExecutor ile yeterli eşzamanlılık sağlanıyor

`mevzuatgov.py` şimdilik async olarak kalır. Core extraction sırasında sync wrapper ile hizalanır veya Faz 5 sonrasında ayrı değerlendirilir.

---

## Kararlar

### 1. Hiçbir çalışan scraper çöpe atılmayacak

Korunacak referans scraper'lar:
- `sources/aihm/aihm_downloader.py`
- `sources/aym/aym_norm_downloader.py`
- `sources/aym/aym_siyasi_parti_downloader.py`
- `sources/kms/mevzuat_downloader.py`
- `sources/mevzuatgov/mevzuatgov.py`

### 2. Yeni scraper yazımı yavaşlatılacak

Yeni kaynak eklemek tamamen durdurulmayacak, ama bundan sonra öncelik:
- source adapter mantığı
- ortak core extraction

### 3. Büyük rewrite yapılmayacak

Doğru yöntem:
- önce ortak contract
- sonra pilot migration
- sonra diğer scraper'lara yayılım

---

## Hedef Mimari

### Kaynak aileleri

#### Grup A — API scraper

- `aihm_downloader.py`
- `mevzuatgov.py`

#### Grup B — HTML index scraper

- `aym_downloader.py`
- `aym_siyasi_parti_downloader.py`
- `kaysis_kurum_scraper.py`
- `mevzuat_downloader.py`

#### Grup C — Discovery / pre-processing / audit

- `kaysis_mevzuat_filter.py`

Bu ayrım yeni kaynaklarda karar vermeyi kolaylaştıracak.

---

## Ortak Core Tasarımı

### Hedef klasör yapısı

```text
specter/
  core/
    http.py           # session builder, retry, backoff (sync/requests)
    atomic_io.py      # crash-safe .part → .replace() yazım
    file_types.py     # içerik/content-type/url bazlı uzantı tespiti
    hash_registry.py  # SHA-256, dual-index, duplicate + değişiklik tespiti
    checkpoint.py     # process state (hangi sayfa, hangi run)
    removed_registry.py  # JSONL event log
    coverage.py       # expected vs parsed count, status sınıflandırma
    manifest.py       # kaynakta görülen gerçek liste
    paths.py          # standart çıktı yolları
    logging_utils.py  # rotating log, stream handler
```

### Core'a taşınacak kavramlar

- session builder
- safe request / retry / backoff
- atomic JSON/JSONL write
- dosya uzantısı / format tespiti
- hash registry
- checkpoint
- coverage report
- removed docs registry
- ortak path üretimi
- log setup

### Canonical seçim prensibi

Canonical seçim dosya bazında değil, modül bazında yapılacak.

Başlangıç önerisi:
- `http.py`: `kaysis_common.py` + AİHM/AYM retry mantığının birleşimi
- `hash_registry.py`: `mevzuat_downloader.py` / AİHM / AYM ortak familyasından temizlenmiş sürüm
- `file_types.py`: DETSIS belge tespit mantığından genellenmiş sürüm
- `coverage.py`: `mevzuat_downloader.py` referans alınarak
- `removed_registry.py`: `mevzuat_downloader.py` + `mevzuatgov.py`
- `atomic_io.py`: mevzuat tarafındaki crash-safe yazım mantığı

**Guncel durum (2026-04-07):** `specter/core/file_types.py` aktif.
Bu helper şu source’larda kullanılıyor:
- `sources/aihm/aihm_downloader.py`
- `sources/aym/aym_norm_downloader.py`
- `sources/aym/aym_siyasi_parti_downloader.py`
- `sources/detsis/detsis_kaysis_pipeline.py`
- `sources/rekabet/rekabet_kararlari_downloader.py`
- `sources/mevzuatgov/mevzuatgov.py`

Ortak format matrisi:
- `.pdf`
- `.doc`
- `.docx`
- `.json`
- `.html`
- fallback `.bin`

---

## Ortak Veri Modeli

Her scraper source-specific alanlarını koruyacak, ama minimum ortak metadata şeması zorunlu olacak.

### Zorunlu ortak alanlar

- `source_system`
- `source_type`
- `document_uid`
- `title`
- `source_url`
- `download_url`
- `file_format`
- `published_at`
- `institution`
- `category`
- `status`
- `content_hash`
- `local_path`
- `fetched_at`

### Source-specific alan örnekleri

- AİHM:
  - `appno`
  - `article`
  - `conclusion`
- AYM norm:
  - `normlar`
  - `iptal_var`
- AYM siyasi parti:
  - `kind`
  - `dokuman_turu`
- KMS:
  - `rg_tarih`
  - `rg_sayi`
  - `mevzuat_no`
- mevzuat.gov:
  - `tur_kodu`
  - `tertip`

---

## State Modeli

Üç ayrı kavram net ayrılacak.

### Checkpoint

Sadece process state tutar.

Örnek:
- hangi sayfa işlendi
- hangi run yarım kaldı
- hangi batch tamamlandı

### Manifest

Kaynakta görülen gerçek listeyi tutar.

Örnek:
- o anda kaynakta hangi belge var
- hangisi yeni
- hangisi kaybolmuş

### Registry

Sistemin hafızasını tutar.

Örnek:
- belge daha önce var mıydı
- hash'i neydi
- değişti mi
- removed/restored oldu mu

Kural:
- Skip kararı mümkün olduğunca `registry + manifest diff` üzerinden verilecek
- checkpoint yalnızca çalışma ilerlemesini izleyecek

Not:
- Her kaynakta bu ayrım aynı derinlikte uygulanmayabilir
- API kaynaklarında daha agresif manifest modeli uygundur
- bazı HTML kaynaklarında geçici olarak checkpoint tabanlı kısa devre korunabilir

---

## Test Stratejisi

Core extraction sırasında davranış kırılmalarını tespit edebilmek için test kapsamı şarttır.

### Mevcut test altyapısı

- `tests/unit/test_kaysis_parser_regression.py` — HTML snapshot fixture'ları
- `tests/unit/test_kaysis_discovery_reconciliation.py` — fuzzy matching
- `tests/unit/test_hash_registry.py`
- `tests/unit/test_removed_docs_registry.py`

### Her core modülü için gerekli testler

| Modül | Test kapsamı |
|---|---|
| `hash_registry.py` | v1/v2/v3 migration, duplicate tespiti, değişiklik tespiti |
| `checkpoint.py` | mark/is_done, flush, reset, dirty_ops |
| `atomic_io.py` | .part yazım, crash simülasyonu, replace |
| `http.py` | retry/backoff, 429 handling, timeout |
| `coverage.py` | tam/eksik/fazla/bos_parse sınıflandırması |

### Migration testi prensibi

Her scraper core'a bağlandığında:
1. Eski davranışı tanımlayan snapshot testi yazılır
2. Migration yapılır
3. Snapshot testi geçmeli — davranış değişmişse bilinçli karar verilmeli

---

## Kaynak Bazlı Yön

### `sources/aihm/aihm_downloader.py`

Rol:
- API kaynaklı scraper

Karar:
- reference scraper olarak korunacak
- **ikinci** core migration adayı (KMS'den sonra)

Neden ikinci:
- HUDOC API'si kendine özgü, bağımsız yapısı var
- KMS daha temsili bir pilot

Taşınacaklar:
- `HashRegistry`
- `Checkpoint`
- request/retry
- logging setup

Yerinde kalacaklar:
- HUDOC query
- field mapping
- AİHM source-specific metadata

### `sources/aym/aym_norm_downloader.py`

Rol:
- HTML + detail parse + zengin metadata adapter

Karar:
- korunacak
- **üçüncü** pilot migration hedefi

Yerinde kalacaklar:
- `parse_list_page`
- `parse_detail_page`
- `normlar[]`
- `iptal_var`

Core'a taşınacaklar:
- http
- checkpoint
- hash registry
- coverage
- logging

### `sources/aym/aym_siyasi_parti_downloader.py`

Rol:
- AYM familyasının ikinci adapter'ı

Karar:
- ayrı scraper olarak kalacak
- AYM ortak katmanı çıkarılacak

Önerilen ortak modül:

```text
sources/aym/aym_common.py
```

Buraya aday parçalar:
- session builder
- request_with_retry
- date helpers
- PDF link extraction fallback mantıkları

### `sources/aym/aym_common.py`

Karar:
- isim olarak bırakılmayacak
- genel utility katmanına taşınacak

Hedef:
- `specter/core/http.py`
- `specter/core/atomic_io.py`

### `scrapers/kaysis_kurum_scraper.py`

Rol:
- downloader değil
- source registry / discovery builder

Karar:
- indirme pipeline'ından kavramsal olarak ayrılacak

### `tools/kaysis_mevzuat_filter.py`

Rol:
- audit / filter tool

Karar:
- production downloader katmanından ayrılacak
- `tools/` altına taşınacak

**Taşıma kriteri:** `specter/core/` extraction tamamlandıktan sonra, Faz 4 içinde. Öncesinde mevcut konumda kalır.

### `sources/kms/mevzuat_downloader.py`

Rol:
- lifecycle referansı ve **birinci pilot migration hedefi**

Karar:
- mimari referans dosyalardan biri olacak
- ilk core extraction buradan başlayacak

Neden birinci pilot:
- En olgun lifecycle'a sahip (manifest, removed/restored, coverage, atomic write, validation)
- `kaysis_common.py` ile zaten ortak çekirdek yolunda
- Sync model — core/http.py ile doğrudan hizalanır
- Migration riski kontrollü

Özellikle referans alınacak:
- manifest TTL
- removed/restored
- atomic write
- coverage report
- validation

### `sources/mevzuatgov/mevzuatgov.py`

Rol:
- async / type-based büyük kaynak referansı

Karar:
- korunacak
- async modeli nedeniyle core migration en sona bırakılacak
- Faz 5 sonrasında ayrıca değerlendirilecek

Özellikle referans alınacak:
- async pattern
- removed/restored
- validation
- streaming hash

---

## Yol Haritası

### Faz 1 — Freeze

Amaç:
- çalışan scraper'ları stabil referans olarak dondurmak

Yapılacak:
- mevcut scraper'larda yalnızca bugfix ve küçük bakım
- büyük refactor yok
- yeni kaynak ekleme minimumda tutulur

### Faz 2 — Core Extraction + Registry Ölçek

İlk çıkarılacak modüller (öncelik sırasıyla):
1. `hash_registry.py` — en çok kopyalanan yapı
2. `checkpoint.py`
3. `atomic_io.py`
4. `http.py`
5. `coverage.py`

**Registry ölçek kararı bu fazda verilir:**
Mevcut JSON registry 36.000+ KMS belgesi + AYM + AİHM ile sınırda.
Bu faz içinde SQLite geçişi değerlendirmesi yapılır.
Karar: JSON kalırsa Faz 4'e kadar kilitlenir. SQLite seçilirse hash_registry.py'nin canonical sürümü SQLite üzerine inşa edilir.

### Faz 3 — Pilot Migration

Sıra:
1. `mevzuat_downloader.py` ← birinci pilot (KMS)
2. `aihm_downloader.py`
3. `aym_downloader.py`
4. `aym_siyasi_parti_downloader.py`

Kural:
- her adım sonrası çalışan sistem korunacak
- büyük taşıma yerine küçük PR/refactor adımları yapılacak
- her migration öncesi snapshot testi yazılır

### Faz 4 — Lifecycle Standardization

Amaç:
- tüm scraper çıktılarının aynı run yüzeyine sahip olması

Her run sonunda hedef dosyalar:
- `run_summary.json`
- `coverage_report.json`
- `errors.jsonl`
- `manifest.json`
- `removed_docs.jsonl`

`kaysis_mevzuat_filter.py` bu fazda `tools/` altına taşınır.

Not:
- bazı kaynaklarda `manifest` aşamalı olarak uygulanabilir

### Faz 5 — Source Reorganization

Önerilen yapı:

```text
sources/
  aihm/
    aihm_downloader.py
  aym/
    aym_norm_downloader.py
    aym_siyasi_parti_downloader.py
    aym_common.py
  kms/
    mevzuat_downloader.py
  mevzuatgov/
    mevzuatgov.py
tools/
  kaysis_mevzuat_filter.py
  kaysis_kurum_scraper.py
```

Bu taşıma, core extraction oturduktan sonra yapılacak.
`mevzuatgov.py` async → sync dönüşümü bu fazda değerlendirilir.

### Faz 6 — Orchestrator + Monitoring

Hedef komutlar:

```bash
python run_source.py --source kms
python run_source.py --source aihm
python run_source.py --source aym_norm
python run_source.py --source aym_siyasi_parti
python run_source.py --source detsis
python run_source.py --source mevzuatgov
python run_all.py
```

Monitoring:
- `run_all.py --notify` ile run sonucu bildirimi
- `errors.jsonl` eşik aşılırsa alert
- coverage düşüşü tespiti

Operasyonel not:
- ilk monitoring run'ında coverage drop alert üretilmez; o run baseline state'i yazar
- başlangıç eşikleri: `error_rate_threshold=0.05`, `coverage_drop_threshold=0.05`

`scrapers/` klasör politikası:
- production source dizini değildir
- sadece legacy, research ve temporary scriptler için ayrılır
- production entrypoint'ler `sources/` altında tutulur

---

## Gerçekçi Zaman Tahmini

Her faz için minimum süre tahmini:

| Faz | Süre |
|---|---|
| Faz 1 — Freeze | Devam ediyor |
| Faz 2 — Core Extraction | 1-2 hafta |
| Faz 3 — Pilot Migration (4 scraper) | 2-3 hafta |
| Faz 4 — Lifecycle Standardization | 1 hafta |
| Faz 5 — Source Reorganization | 2-3 gün |
| Faz 6 — Orchestrator | 1 hafta |
| **Toplam** | **~6-8 hafta** |

Not: Paralel geliştirme veya tam zamanlı odaklanmayla bu süreler kısalabilir.

---

## Riskler

### 1. JSON registry ölçek sorunu

**Kritiklik: Yüksek — Faz 2'de karara bağlanmalı.**

36.000+ KMS belgesi + büyüyen AYM/AİHM registryleri ile JSON modelinin sınırları zorlanıyor.

Seçenekler:
- JSON: basit, taşınabilir, debug kolay — ama yavaş ve memory-heavy
- SQLite: sorgulanabilir, ölçeklenebilir, Python stdlib — migration maliyeti var

Karar Faz 2'de verilmeli, daha sonraya ertelenmemeli.

### 2. Class duplication

En kritik risklerden biri.

Özellikle çoğaltılmaması gereken yapılar:
- `HashRegistry`
- `Checkpoint`
- retry/session mantığı

### 3. Async/sync gerilimi

`mevzuatgov.py` tek async scraper olarak kalıyor.
`core/http.py` sync olacak — `mevzuatgov.py` core'dan izole kalır.
Bu kabul edilebilir ama göz önünde tutulmalı.

### 4. Discovery ve downloader karışımı

`kaysis_kurum_scraper.py` ile `mevzuat_downloader.py` aynı katmanda düşünülmemeli.

### 5. Çok erken dizin taşıması

Önce core extraction, sonra fiziksel reorganizasyon.
Tersi gereksiz kırılma riski üretir.

### 6. Test kapsamı olmadan migration

Core'a her modül taşındığında snapshot testi yazılmadan migration yapılmamalı.
Test yoksa kırılma sessizce geçer.

---

## Sonuç

Bugünkü scraper seti zayıf değil.
Tam tersine, birkaç dosya ciddi anlamda olgunlaşmış durumda.

Ama bundan sonraki verim alanı yeni scraper yazmak değil, ortak platformu çıkarmak.

Net strateji:
- scraper yazmayı yavaşlat
- framework çıkarmayı hızlandır
- çalışan scraper'ları referans adapter olarak koru
- extraction refactor ile ortak Specter core'u oluştur

**İlk pilot refactor adayı: `sources/kms/mevzuat_downloader.py`** (KMS)
**İkinci aşama: `sources/aihm/aihm_downloader.py`**
**Üçüncü aşama: `sources/aym/aym_norm_downloader.py`**
