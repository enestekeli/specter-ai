# Checkpoint Audit

Bu belge `TASK-003` kapsaminda `Checkpoint` implementasyonlarini karsilastirir ve
`specter/core/checkpoint.py` icin canonical API onerir.

Incelenen kaynaklar:

- `scrapers/mevzuat_downloader.py`
- `scrapers/aihm_downloader.py`
- `scrapers/aym_downloader.py`

## Kisa Sonuc

Iki ayri davranis ailesi var:

- `aihm_downloader.py` ve `aym_downloader.py`
  - gercek checkpoint/gating sinifi
  - `is_done`, `mark`, `flush`, `reset` semantigi net
  - `dirty_ops` ile batching kullaniyor
- `mevzuat_downloader.py`
  - artik checkpoint degil, run istatistik kaydi
  - kurum atlama/gating yapmiyor
  - daha cok run summary / progress log rolunde

Bu nedenle canonical `core/checkpoint.py` AIHM/AYM ailesi temel alinarak tasarlanmalı.
`mevzuat_downloader.py`deki sinif ise ayrica `run_stats` veya `run_summary` gibi baska bir
core primitive'e ayrilmayi hak ediyor.

## Implementasyon Ozeti

### `scrapers/aihm_downloader.py`

Veri modeli:

- `tamamlanan_kararlar: list[str]`
- `tamamlanan_sayfalar: list[int]`
- `toplam_karar: int`
- `toplam_pdf: int`

Runtime yapisi:

- `karar_set`
- `page_set`
- `_dirty_ops`

API:

- `is_karar_done(karar_id) -> bool`
- `mark_karar(karar_id, had_pdf)`
- `mark_page(page)`
- `flush()`
- `reset()`

Davranis:

- karar daha once isaretlendiyse tekrar sayilmaz
- page daha once isaretlendiyse tekrar sayilmaz
- `mark_karar()` `toplam_karar` ve gerekirse `toplam_pdf` arttirir
- `dirty_ops >= CHECKPOINT_SAVE_EVERY` oldugunda kaydeder
- `flush()` kalan dirty veriyi yazar

### `scrapers/aym_downloader.py`

AIHM varyantinin neredeyse birebir aynisi.

Tek fonksiyonel fark:

- `is_page_done(page)` ek bir helper olarak var

Bu helper mantikli ve canonical API'ye alinabilir.

### `scrapers/mevzuat_downloader.py`

Bu sinif isim olarak `Checkpoint` olsa da anlamsal olarak baska bir sey yapiyor.

Veri modeli:

- `tamamlanan_kurumlar`
- `atlanan_kurumlar`
- `toplam_dokuman`
- `toplam_byte`
- `baslangic`
- `son_guncelleme`

API:

- `kurum_tamamlandi_mi(kurum_id)`
- `kurum_tamamla(kurum_id, doc_sayisi, byte_toplam)`
- `kurum_atla(kurum_id, sebep)`
- `stats` property

Davranis:

- her mutasyonda hemen diske yazar
- `dirty_ops` yok
- `flush()` yok
- `reset()` yok
- karar/page bazli resume gating yapmiyor

Bu yapi canonical checkpoint degil; canonical run summary/progress helper icin girdi olabilir.

## Mark / Is Done / Flush / Reset Karsilastirmasi

| Davranis | Mevzuat | AIHM | AYM |
|---|---:|---:|---:|
| `is_done` semantigi | `kurum_tamamlandi_mi` | `is_karar_done` | `is_karar_done` + `is_page_done` |
| `mark(item)` | `kurum_tamamla` | `mark_karar` | `mark_karar` |
| `mark(page)` | Yok | `mark_page` | `mark_page` |
| `flush()` | Yok | Var | Var |
| `reset()` | Yok | Var | Var |
| duplicate-safe mark | Evet | Evet | Evet |
| `dirty_ops` batching | Hayir | Evet | Evet |
| her mutasyonda save | Evet | Hayir | Hayir |

## dirty_ops Pattern Analizi

### Nerede kullaniliyor

`_dirty_ops` yalnizca AIHM ve AYM checkpoint implementasyonlarinda var.

Pattern:

- mutasyon olunca `_dirty_ops += 1`
- threshold asilirsa `_save()`
- `_save()` sonunda `_dirty_ops = 0`
- run sonunda `flush()` ile elde kalan mutasyonlar yazilir

### Avantajlari

- her `mark_*` cagrisinda disk I/O yapmaz
- paralel is akisi icinde daha verimli
- page ve record bazli sik mutasyonlar icin uygun

### Riskleri

- process crash olursa son `N` operasyon kaybolabilir
- fakat bu kayip checkpoint semantigine uygun; re-run ile telafi edilir

### Mevzuat varyantinda neden yok

`mevzuat_downloader.py` checkpoint'i artik skip gate olarak kullanmiyor. Bu yüzden:

- anlik run istatistikleri daha onemli
- her mutasyonda save yapilmis
- bu da semantic olarak "progress log" davranisina daha yakin

## Ortak Payda

AIHM ve AYM checkpoint ailesinin degismeyen cekirdegi:

- JSON-backed persistence
- startup'ta diskten yukleme
- `set` ile hizli `is_done` kontrolu
- `mark_*` operasyonlari duplicate-safe
- `dirty_ops` ile write batching
- `flush()` ile explicit persist
- `reset()` ile temiz baslangic

Canonical core checkpoint bu aileden cikmalidir.

## Sorunlar ve Uyum Riskleri

### 1. Domain-specific method isimleri

- `is_karar_done`
- `mark_karar`
- `mark_page`

Core icin fazla domain-spesifik.

Oneri:

- `is_done(key)`
- `mark(key)`
- page tracking ayrica `is_page_done(page)` / `mark_page(page)` olarak korunabilir

Alternatif:

- tek generic API: `mark(namespace, key)` gibi

Pragmatik secim:

- record ve page icin iki ayri helper yeterli

### 2. Mevzuat sinifi ayni soyutlamaya girmiyor

Bu sinifi zorla canonical checkpoint'e katmak API'yi bozar.

Oneri:

- Faz 2 checkpoint core yalnizca resume/gating checkpoint'i olsun
- mevzuat run stats ayri bir future task veya `run_summary` primitive'e tasinsin

### 3. `flush()` eksikligi migration riski yaratir

Canonical core'da `flush()` zorunlu olmali; aksi halde:

- scraper sonunda explicit persist unutulabilir
- testler deterministik olmaz

### 4. Crash-safety seviyesi sinirli

AIHM/AYM `_save()` su anda dogrudan hedef dosyaya yazar.

Bu auditin sonucu:

- canonical checkpoint crash-safe olmali
- yazim `.tmp -> replace` ile atomik hale getirilmeli

## Canonical API Onerisi

`specter/core/checkpoint.py` public surface:

```python
class Checkpoint:
    def __init__(
        self,
        path: Path,
        *,
        save_every: int = 25,
    ) -> None: ...

    def is_done(self, key: str) -> bool: ...
    def mark(self, key: str, *, had_artifact: bool | None = None) -> None: ...

    def is_page_done(self, page: int) -> bool: ...
    def mark_page(self, page: int) -> None: ...

    def flush(self) -> None: ...
    def reset(self) -> None: ...

    def snapshot(self) -> dict: ...
```

## Canonical Storage Modeli

Onerilen JSON formati:

```json
{
  "version": 1,
  "completed_keys": [],
  "completed_pages": [],
  "stats": {
    "completed_count": 0,
    "artifact_count": 0
  }
}
```

Notlar:

- `completed_keys` canonical isim olmali
- `completed_pages` opsiyonel ama ayni dosyada tutulabilir
- `stats.completed_count` AIHM/AYM'deki `toplam_karar` karsiligi
- `stats.artifact_count` AIHM/AYM'deki `toplam_pdf` karsiligi

## Canonical Semantik

`mark(key, had_artifact=...)`:

- key ilk kez goruluyorsa `completed_keys`e ekler
- `completed_count += 1`
- `had_artifact=True` ise `artifact_count += 1`
- key zaten varsa no-op

`mark_page(page)`:

- page ilk kez goruluyorsa `completed_pages`e ekler
- tekrar mark edilirse no-op

`flush()`:

- dirty veri varsa atomik yaz

`reset()`:

- tum state'i temizle
- temiz hali hemen atomik yaz

## dirty_ops Icin Karar

Canonical implementasyon acik `dirty_ops` batching kullanmali.

Oneri:

- `_dirty_ops` internal counter olsun
- `mark()` ve `mark_page()` mutasyonlarinda artsin
- `save_every` configurable olsun
- `flush()` threshold beklemeden yazsin

Bu karar AIHM/AYM ailesiyle uyumlu ve production'da daha verimli.

## Migration Rehberi

AIHM/AYM migration:

- `is_karar_done()` -> `is_done()`
- `mark_karar()` -> `mark(..., had_artifact=...)`
- `mark_page()` oldugu gibi korunur
- `toplam_karar` / `toplam_pdf` -> `stats`

Mevzuat migration:

- bu sinif `core/checkpoint.py`ye dogrudan tasinmamali
- `kurum_tamamlandi_mi`, `kurum_tamamla`, `kurum_atla`, `stats`
  davranislari ayri bir `run_stats` veya `progress_log` modulune ayrilmali

## Son Karar

Canonical checkpoint API, AIHM/AYM ailesinden alinmali.

Kisa formda:

- base: `aihm_downloader.py` / `aym_downloader.py`
- prefer: AYM varyanti, cunku `is_page_done()` helper'i var
- add:
  - domain-neutral method names
  - atomik `.tmp -> replace`
  - explicit `snapshot()`
- exclude:
  - `mevzuat_downloader.py` kurum-istatistik checkpoint'i
