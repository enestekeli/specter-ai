# ADR-003: Registry Storage Strategy

- Status: Accepted
- Date: 2026-04-05
- Deciders: Specter.ai platform roadmap implementation
- Related:
  - [Hash Registry Audit](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/analysis/hash_registry_audit.md)
  - [Platform Architecture](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/architecture/platform.md)

## Implementation Status

Bu karar uygulanmistir.

- `specter/core/hash_registry.py` JSON-backed canonical registry olarak eklendi.
- Faz 2 core extraction ve Faz 3 migration'lar bu karar uzerinden tamamlandi.

## Context

Faz 2'de `specter/core/hash_registry.py` implement edilmeden once registry storage karari
netlesmelidir.

Karar sorusu:

- Hash registry JSON dosyalari olarak mi kalacak?
- Yoksa canonical registry storage SQLite uzerine mi tasinacak?

Bu karar `TASK-007 | core/hash_registry.py implementasyonu`nu dogrudan etkiler.

## Inputs

### 1. Mevcut registry boyutlari

`data/registry/*.json` anlik durum:

| Dosya | Boyut |
|---|---:|
| `.hash_registry_mevzuatgov.json` | 5.18 MB |
| `.hash_registry_aym_siyasi_parti.json` | 0.57 MB |
| `.hash_registry_aym.json` | 0.08 MB |
| `.hash_registry_aihm_turkiye.json` | ihmal edilebilir |

Bu worktree'de en buyuk aktif hash registry `mevzuatgov` tarafinda ve halen dusuk-orta
olcekte.

### 2. Buyume projeksiyonu

Repo icindeki mevcut sinyaller:

- README: KMS tarafi yaklasik `26.865` dokuman
- roadmap / platform belgeleri: `36.000+ KMS belgesi + AYM + AIHM` projeksiyonu
- AYM norm kararlari `5.514+`
- AIHM ve siyasi parti karar setleri daha kucuk ama artan kaynaklar

Pratikte Faz 2-4 kapsami icin beklenen toplam registry buyuklugu:

- tek tek scraper bazli ayrik registry'ler kullanilmaya devam ederse
- her registry dosyasi onlarca MB seviyesine ulasabilir
- ama mevcut snapshot, henüz bunun uzağinda oldugumuzu gosteriyor

### 3. Mevcut kodun karakteri

[hash_registry_audit.md](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/analysis/hash_registry_audit.md)
sonucu:

- mevcut familya JSON disk modeli etrafinda olgunlasmis
- lazy migration, fast-path, duplicate handling gibi davranislar JSON yapisina uygun
- SQLite'a gecis teknik olarak mumkun ama canonical implementasyonu buyuk oranda yeniden
  tasarlamayi gerektirir

### 4. Yol haritasi riski

Faz 2'de asagidaki hedefler var:

- hash_registry canonical API'yi cikarmak
- checkpoint / atomic_io / http / coverage modullerini tamamlamak
- Faz 3 migration'a gecmek

Bu noktada storage motorunu da degistirmek scope'u buyutur.

## Decision

Registry storage **JSON olarak kalacak**.

Bu karar **Faz 4 sonuna kadar kilitlidir**.

Yani:

- `specter/core/hash_registry.py` JSON-backed olacaktir
- SQLite'a gecis Faz 2'de yapilmayacaktir
- Faz 4'e kadar yeni registry storage deneyi acilmayacaktir

## Rationale

### 1. Su anki boyutlar SQLite zorunlulugu dogurmuyor

En buyuk mevcut hash registry:

- `~5.18 MB` (`.hash_registry_mevzuatgov.json`)

Bu seviye:

- JSON load/save icin hala kabul edilebilir
- basit backup ve inspection avantajini korur
- Faz 2'nin scope'una gore yeterince dusuktur

### 2. Mevcut implementasyonlar JSON modeline zaten optimize

Ozellikle `mevzuat_downloader.py` varyanti:

- dual-index JSON yapi
- lazy migration
- `mtime + size` fast-path
- atomik `.tmp -> replace`
- thread-safe flush

Bu yatırım JSON modelini once canonical hale getirmenin daha dogru oldugunu gosteriyor.

### 3. SQLite'a gecis sadece storage karari degil, semantic degisim olur

SQLite secilirse:

- lock modeli degisir
- migration testleri artar
- duplicate/result semantics tekrar gozden gecirilir
- debugging ve manuel inspection zorlasir
- Faz 2'deki implementasyon suresi uzar

Bu nedenle SQLite Faz 2 icin "yalin optimization" degil, mimari genisleme olur.

### 4. Faz 2'nin ana riski storage degil, API standardization

Su an daha kritik problemler:

- `doc_id` / `karar_id` daginikligi
- duplicate result semantigi
- remote metadata optional yapisi
- old digest cleanup
- dirty batching standardizasyonu

Bunlar JSON uzerinde de cozulebilir.

### 5. Operasyonel sadelik daha degerli

JSON modelinin kisa vadede avantajlari:

- dosya olarak inspect edilmesi kolay
- corruption / migration debugging kolay
- backup / copy / compare kolay
- test fixture uretimi basit

Faz 2-4 arasinda bu sadelik hiz kazandirir.

## Alternatives Considered

### Option A: Simdi SQLite'a gec

Avantajlari:

- buyuk registry'lerde incremental update daha iyi olabilir
- load/save tum dosya yerine query bazli olur
- daha iyi concurrent write modeli kurulabilir

Dezavantajlari:

- Faz 2 kapsamını gereksiz buyutur
- canonical API ile birlikte storage migration da ayni anda degisir
- mevcut JSON migration mantigi yeniden yazilir
- test matrisi buyur
- manuel inspection ve diff zorlasir

Karar:

- reddedildi

### Option B: JSON kalir, ileriye donuk escape hatch tanimlanir

Avantajlari:

- su anki teslimat hizini korur
- Faz 4 sonrasinda yeniden degerlendirme kapisi acik kalir

Dezavantajlari:

- buyume hizlanirsa daha sonra migration maliyeti dogar

Karar:

- kabul edildi

## Consequences

### Positive

- `TASK-007` dogrudan JSON-backed registry olarak ilerleyebilir
- mevcut scraper davranislarina daha yakin bir canonical implementasyon yazilir
- testler ve migration daha az riskle tamamlanir
- manuel debugging kolay kalir

### Negative

- cok buyuk registry'lerde full-file rewrite maliyeti devam eder
- concurrent write baskisi buyurse JSON modeli sinira gelebilir
- ileri fazlarda SQLite migration ihtimali tamamen kapanmis olmaz

## Guardrails

JSON karari Faz 4'e kadar kilitli olsa da asagidaki tetikleyiciler izlenecek:

- herhangi bir tek hash registry dosyasi `> 50 MB`
- load/save latency `> 2s`
- concurrent write kaynakli bozulma veya race belirtileri

Bu sinirlar Faz 4 sonrasi yeni ADR veya ADR revizyonu icin input olur; Faz 2 scope'u
icinde storage motoru degistirilmez.

## Implementation Guidance

`specter/core/hash_registry.py` su varsayimlarla yazilmali:

- storage backend: JSON
- canonical disk format:
  - `version`
  - `algo`
  - `by_hash`
  - `by_item_id`
- atomik yazim: `.tmp -> replace`
- thread-safe `flush()`
- future backend migration'i kolaylastirmak icin public API storage-agnostic kalmali

Yani:

- public API JSON detaylarini expose etmemeli
- ama implementasyon Faz 2'de JSON-backed olacaktir

## Final Decision

**Registry storage JSON olarak kalacak.**

**Bu karar Faz 4 sonuna kadar kilitlidir.**

`TASK-007 | core/hash_registry.py` JSON-backed canonical implementasyon olarak ilerleyecektir.
