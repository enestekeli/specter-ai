# Scraper Roadmap

## Amaç

Specter.ai scraper yapısını iyi çalışan bağımsız scriptlerden, ortak standartları olan bir scraping platformuna taşımak.

Bu yol haritası iki ayrı değerlendirmenin birleşimidir:
- Mevcut scraper’ların güçlü taraflarını koruma
- Ortak core, veri modeli ve orchestration katmanını kademeli olarak çıkarma

Temel ilke:
- Çalışan scraper’ları çöpe atma
- Büyük rewrite yapma
- Kademeli extraction refactor uygula

---

## Mevcut Durum

### Olgun scraper’lar

- `scrapers/aihm_downloader.py`
- `scrapers/aym_downloader.py`
- `scrapers/aym_siyasi_parti_downloader.py`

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

- `scrapers/kaysis_common.py`
- `scrapers/kaysis_kurum_scraper.py`
- `scrapers/kaysis_mevzuat_filter.py`

Burada ortaklaştırma başlamış ama kaynak-özel sınırı aşılmamış.

### Mimari referans adayları

- `scrapers/mevzuat_downloader.py`
- `scrapers/mevzuatgov.py`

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
- İyi scraper’lar var
- Ortak core yok
- Ortak veri modeli net değil
- Discovery / downloader / audit araçları aynı katmanda duruyor
- Orchestration eksik

Hedef:
- iyi scriptler değil
- iyi bir scraping operating system

---

## Kararlar

### 1. Hiçbir çalışan scraper çöpe atılmayacak

Korunacak referans scraper’lar:
- `scrapers/aihm_downloader.py`
- `scrapers/aym_downloader.py`
- `scrapers/aym_siyasi_parti_downloader.py`
- `scrapers/mevzuat_downloader.py`
- `scrapers/mevzuatgov.py`

### 2. Yeni scraper yazımı yavaşlatılacak

Yeni kaynak eklemek tamamen durdurulmayacak, ama bundan sonra öncelik:
- source adapter mantığı
- ortak core extraction

### 3. Büyük rewrite yapılmayacak

Doğru yöntem:
- önce ortak contract
- sonra pilot migration
- sonra diğer scraper’lara yayılım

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
    http.py
    atomic_io.py
    hash_registry.py
    checkpoint.py
    removed_registry.py
    coverage.py
    manifest.py
    paths.py
    logging_utils.py
```

### Core’a taşınacak kavramlar

- session builder
- safe request / retry / backoff
- atomic JSON/JSONL write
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
- `coverage.py`: `mevzuat_downloader.py` referans alınarak
- `removed_registry.py`: `mevzuat_downloader.py` + `mevzuatgov.py`
- `atomic_io.py`: mevzuat tarafındaki crash-safe yazım mantığı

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
- hash’i neydi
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

## Kaynak Bazlı Yön

### `scrapers/aihm_downloader.py`

Rol:
- API kaynaklı pilot scraper

Karar:
- reference scraper olarak korunacak
- ilk core migration adayı olacak

Neden:
- parse karmaşıklığı düşük
- API tabanlı
- refactor riski kontrollü

Taşınacaklar:
- `HashRegistry`
- `Checkpoint`
- request/retry
- logging setup

Yerinde kalacaklar:
- HUDOC query
- field mapping
- AİHM source-specific metadata

### `scrapers/aym_downloader.py`

Rol:
- HTML + detail parse + zengin metadata adapter

Karar:
- korunacak
- ikinci pilot migration hedefi olacak

Yerinde kalacaklar:
- `parse_list_page`
- `parse_detail_page`
- `normlar[]`
- `iptal_var`

Core’a taşınacaklar:
- http
- checkpoint
- hash registry
- coverage
- logging

### `scrapers/aym_siyasi_parti_downloader.py`

Rol:
- AYM familyasının ikinci adapter’ı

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

### `scrapers/kaysis_common.py`

Karar:
- isim olarak bırakılmayacak
- genel utility katmanına taşınacak

Hedef:
- `specter/core/http.py`
- `specter/core/io.py`

### `scrapers/kaysis_kurum_scraper.py`

Rol:
- downloader değil
- source registry / discovery builder

Karar:
- indirme pipeline’ından kavramsal olarak ayrılacak

### `scrapers/kaysis_mevzuat_filter.py`

Rol:
- audit / filter tool

Karar:
- production downloader katmanından ayrılacak
- `tools/` veya `ops/` altında konumlandırılacak

### `scrapers/mevzuat_downloader.py`

Rol:
- lifecycle referansı

Karar:
- mimari referans dosyalardan biri olacak

Özellikle referans alınacak:
- manifest TTL
- removed/restored
- atomic write
- coverage report
- validation

### `scrapers/mevzuatgov.py`

Rol:
- async / type-based büyük kaynak referansı

Karar:
- korunacak
- sadece core ile hizalanacak

Özellikle referans alınacak:
- async pattern
- removed/restored
- validation
- streaming hash

---

## Yol Haritası

### Faz 1 — Freeze

Amaç:
- çalışan scraper’ları stabil referans olarak dondurmak

Yapılacak:
- mevcut scraper’larda yalnızca bugfix ve küçük bakım
- büyük refactor yok
- yeni kaynak ekleme minimumda tutulur

### Faz 2 — Core Extraction

Amaç:
- tekrar eden altyapıyı ortak modüllere çıkarmak

İlk çıkarılacak modüller:
- `http.py`
- `checkpoint.py`
- `hash_registry.py`
- `coverage.py`
- `atomic_io.py`

### Faz 3 — Pilot Migration

Sıra:
1. `aihm_downloader.py`
2. `aym_downloader.py`
3. `aym_siyasi_parti_downloader.py`

Kural:
- her adım sonrası çalışan sistem korunacak
- büyük taşıma yerine küçük PR/refactor adımları yapılacak

### Faz 4 — Lifecycle Standardization

Amaç:
- tüm scraper çıktılarının aynı run yüzeyine sahip olması

Her run sonunda hedef dosyalar:
- `run_summary.json`
- `coverage_report.json`
- `errors.jsonl`
- `manifest.json`
- `removed_docs.jsonl`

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
```

Bu taşıma, core extraction oturduktan sonra yapılacak.

### Faz 6 — Orchestrator

Hedef komutlar:

```bash
python run_source.py --source aihm
python run_source.py --source aym_norm
python run_source.py --source aym_siyasi_parti
python run_source.py --source kms
python run_source.py --source mevzuatgov
python run_all.py
```

---

## 7 Günlük Uygulama Planı

### Gün 1

- klasör ve hedef mimariyi netleştir
- source / core / tools ayrımını yazılı hale getir

### Gün 2

- `kaysis_common.py` içinden genel HTTP/IO parçalarını ayıkla
- `specter/core/http.py` ve `specter/core/io.py` oluştur

### Gün 3

- ortak `HashRegistry`
- ortak `Checkpoint`
- ortak `CoverageReport`
- ortak `atomic_io`

### Gün 4

- `mevzuat_downloader.py` ile core contract’ı hizala

### Gün 5

- `aihm_downloader.py` core’a bağlanır
- ardından `aym_downloader.py`

### Gün 6

- `aym_siyasi_parti_downloader.py`
- `kaysis_kurum_scraper.py` discovery rolüne ayrıştırılır

### Gün 7

- `run_source.py`
- `run_all.py`
- standart run output yüzeyi

---

## Riskler

### 1. JSON registry ölçek sorunu

Bugün için kabul edilebilir.
Ama orta vadede roadmap’e eklenecek:
- registry layer -> SQLite

### 2. Class duplication

En kritik risklerden biri.

Özellikle çoğaltılmaması gereken yapılar:
- `HashRegistry`
- `Checkpoint`
- retry/session mantığı

### 3. Discovery ve downloader karışımı

`kaysis_kurum_scraper.py` ile `mevzuat_downloader.py` aynı katmanda düşünülmemeli.

### 4. Çok erken dizin taşıması

Önce core extraction, sonra fiziksel reorganizasyon.
Tersi gereksiz kırılma riski üretir.

---

## Sonuç

Bugünkü scraper seti zayıf değil.
Tam tersine, birkaç dosya ciddi anlamda olgunlaşmış durumda.

Ama bundan sonraki verim alanı yeni scraper yazmak değil, ortak platformu çıkarmak.

Net strateji:
- scraper yazmayı yavaşlat
- framework çıkarmayı hızlandır
- çalışan scraper’ları referans adapter olarak koru
- extraction refactor ile ortak Specter core’u oluştur

İlk pilot refactor adayı:
- `scrapers/aihm_downloader.py`

İkinci aşama:
- `scrapers/aym_downloader.py`

Bu dosya yaşayan bir yol haritasıdır.
Yeni kaynaklar ve refactor kararları geldikçe güncellenecektir.
