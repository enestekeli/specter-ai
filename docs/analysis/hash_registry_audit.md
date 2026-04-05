# HashRegistry Audit

Bu belge `TASK-002` kapsaminda `HashRegistry` implementasyonlarini karsilastirir ve
`specter/core/hash_registry.py` icin canonical API onerir.

Incelenen kaynaklar:

- `scrapers/mevzuat_downloader.py`
- `scrapers/aihm_downloader.py`
- `scrapers/aym_downloader.py`
- `scrapers/aym_siyasi_parti_downloader.py`

## Kisa Sonuc

Canonical kaynak olarak `scrapers/mevzuat_downloader.py` alinmali. Sebepler:

- `v1 -> v2 -> v3` format gecisi en net burada tanimli.
- `mtime + size` pre-filter ile gereksiz yeniden hash hesaplamasini onluyor.
- `doc_id` degisince eski digest kaydini temizliyor; registry sismez.
- `dict lock` ve `file I/O lock` ayrimi mevcut; thread-safe yazim davranisi daha olgun.
- `flush()` her zaman tam snapshot yazar; `dirty_ops` threshold'una bagli degil.

AIHM/AYM varyantlari ayni ailenin daha sade bir kolu:

- duplicate tespiti var
- remote metadata (`etag`, `last_modified`) tutuyor
- lazy MD5 -> SHA-256 migration AYM ve siyasi parti varyantinda var
- ama `mtime + size` cache yok
- ama eski digest cleanup yok
- ama file lock ayrimi yok

## Implementasyon Ozeti

### `scrapers/mevzuat_downloader.py`

Amac:

- farkli `doc_id` ama ayni icerik ise duplicate tespiti
- ayni `doc_id` icin icerik degisimi tespiti
- eski MD5 registry formatlarindan SHA-256'ya lazy migration

Veri modeli:

- `self.data: dict[str, dict]`
  - key: `digest`
  - value: `{"doc_id", "path", "kurum", "size", "mtime"}`
- `self.doc_index: dict[str, str]`
  - key: `doc_id`
  - value: `digest`

Guclu yanlar:

- versioned storage: `version=3`, `algo=sha256`
- `check_and_register()` eski digest'i siler
- `has_changed()` içinde MD5 -> SHA-256 lazy migrate
- `has_changed()` önce `size + mtime` fast-path dener
- `_file_lock` ile atomik save serialize edilir

Zayif yanlar:

- remote metadata yok; HTTP katmaniyla incremental remote validation yapamaz
- save batching `len(self.data) % 10 == 0` ile dolayli; daha acik bir `dirty_ops` mantigi tercih edilebilir
- duplicate donus degeri `path`; diger scraper'larda `karar_id`

### `scrapers/aihm_downloader.py`

Amac:

- duplicate tespiti
- ayni `karar_id` icin local hash degisimi tespiti
- `etag` / `last_modified` ile remote degisiklik tespiti

Veri modeli:

- `self.data: dict`
  - key: `digest`
  - value: `{"karar_id", "path", "etag", "last_modified"}`
- `self.id_index: dict`
  - key: `karar_id`
  - value: `digest`

Guclu yanlar:

- API sade ve acik
- remote metadata ayri metotlarla yonetiliyor
- atomik `.tmp -> replace` kaydi var

Zayif yanlar:

- `has_changed()` her seferinde hash hesaplar
- eski digest cleanup yok
- MD5 -> SHA-256 migration yok
- `Lock` ve file I/O ayni lock altinda
- duplicate donus degeri `karar_id`

### `scrapers/aym_downloader.py`

AIHM varyantinin genislemis hali.

Ek guc:

- MD5 -> SHA-256 lazy migration var
- dokumantasyon en acik varyantlardan biri

Eksikler:

- `mtime + size` fast-path yok
- eski digest cleanup yok
- file lock ayrimi yok
- duplicate donus degeri yine `karar_id`

### `scrapers/aym_siyasi_parti_downloader.py`

Pratikte AIHM/AYM HashRegistry ailesinin neredeyse kopyasi.

Ozellikler:

- remote metadata var
- MD5 -> SHA-256 lazy migration var
- duplicate donus degeri `karar_id`

Eksikler:

- `mtime + size` cache yok
- eski digest cleanup yok
- ayri file lock yok
- API dokumantasyonu daha zayif

## Fark Matrisi

| Ozellik | Mevzuat | AIHM | AYM | AYM Siyasi Parti |
|---|---:|---:|---:|---:|
| Versioned registry format | Evet | Evet (`v3/v4`) | Evet (`v3/v4`) | Evet (`v3/v4`) |
| SHA-256 digest | Evet | Evet | Evet | Evet |
| v1 plain-dict load | Evet | Evet | Evet | Evet |
| v2 indexed load | Evet | Evet | Evet | Evet |
| Lazy MD5 -> SHA-256 migration | Evet | Hayir | Evet | Evet |
| Duplicate detection | Evet | Evet | Evet | Evet |
| Local content change detection | Evet | Evet | Evet | Evet |
| Remote metadata (`etag`, `last_modified`) | Hayir | Evet | Evet | Evet |
| `mtime + size` fast-path | Evet | Hayir | Hayir | Hayir |
| Old digest cleanup on re-register | Evet | Hayir | Hayir | Hayir |
| Dedicated file I/O lock | Evet | Hayir | Hayir | Hayir |
| Flush writes full snapshot | Evet | Threshold-based | Threshold-based | Threshold-based |
| Duplicate return value = original id | Hayir | Evet | Evet | Evet |
| Duplicate return value = original path | Evet | Hayir | Hayir | Hayir |

## Ortak Payda

Tum varyantlarda degismeden kalan cekirdek davranislar:

- registry dosyasi diskten yuklenir
- digest anahtari uzerinden duplicate tespiti yapilir
- ikincil bir index ile `id -> digest` eslemesi tutulur
- `compute(file_path)` SHA-256 hesaplar
- `has_changed(file_path, id)` bilinmeyen kayitta `True` doner
- `check_and_register(file_path, id, ...)` yeni kaydi ekler ve duplicate ise bilgi dondurur
- `flush()` registry'yi atomik olarak yazar

Bu ortak payda canonical API'nin minimum zorunlu yuzeyidir.

## Sorunlar ve Uyum Riskleri

### 1. Anahtar ismi daginik

Mevzuat varyantinda `doc_id`, digerlerinde `karar_id` kullaniliyor.

Sonuc:

- core API domain-agnostic olmali
- canonical isim `item_id` veya `record_id` olmali

Oneri:

- public API `item_id` kullansin
- scraper adaptorlari kendi alan adlarini `item_id`'ye map etsin

### 2. Duplicate donus semantigi tutarsiz

- `mevzuat_downloader.py` duplicate olunca orijinal `path` donduruyor
- AIHM/AYM varyantlari orijinal `karar_id` donduruyor

Sonuc:

- core API'de return type standardize edilmeden migration riski yuksek

Oneri:

- `check_and_register()` dogrudan string dondurmesin
- bunun yerine structured result dondursun:
  - `{"status": "registered"}`
  - `{"status": "duplicate", "existing_item_id": "...", "existing_path": "..."}`

### 3. Remote metadata sadece bazi scraper'larda var

Remote HTTP conditional request mantigi AIHM/AYM ailesinde kullaniliyor, KMS'de yok.

Sonuc:

- canonical registry HTTP katmanina zorunlu baglanmamali

Oneri:

- remote metadata optional olmali
- canonical metadata modeli:
  - `etag: str | None`
  - `last_modified: str | None`

### 4. Save batching davranisi tutarsiz

- mevzuat varyanti threshold tabanli ama `len(self.data) % 10` ile
- AIHM/AYM ailesi `_dirty_ops >= HASH_SAVE_EVERY` ile

Oneri:

- canonical implementasyon acik `dirty_ops` sayaci kullansin
- threshold parametrelesebilir olsun

### 5. Performans optimizasyonlari daginik

`mtime + size` fast-path yalnizca mevzuat varyantinda var.

Oneri:

- canonical core bunu standart ozellik olarak icersin
- ancak metadata yoksa hash fallback'i devam etsin

## Canonical API Onerisi

`specter/core/hash_registry.py` public surface:

```python
class HashRegistry:
    def __init__(
        self,
        path: Path,
        *,
        save_every: int = 25,
        algo: str = "sha256",
    ) -> None: ...

    def flush(self) -> None: ...
    def reset(self) -> None: ...

    @staticmethod
    def compute(file_path: Path) -> str: ...

    def has_changed(self, file_path: Path, item_id: str) -> bool: ...
    def get_known_hash(self, item_id: str) -> str | None: ...
    def get_entry(self, item_id: str) -> dict | None: ...

    def update_remote_meta(
        self,
        item_id: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None: ...

    def check_and_register(
        self,
        file_path: Path,
        item_id: str,
        *,
        path_hint: str | None = None,
        source_key: str | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> dict: ...
```

Beklenen `check_and_register()` donusu:

```python
{"status": "registered", "digest": "..."}
```

veya:

```python
{
    "status": "duplicate",
    "digest": "...",
    "existing_item_id": "...",
    "existing_path": "...",
}
```

## Canonical Storage Modeli

Onerilen disk formati:

```json
{
  "version": 4,
  "algo": "sha256",
  "by_hash": {
    "<digest>": {
      "item_id": "...",
      "path": "...",
      "source_key": "...",
      "size": 1234,
      "mtime": 1710000000.0,
      "etag": "...",
      "last_modified": "..."
    }
  },
  "by_item_id": {
    "<item_id>": "<digest>"
  }
}
```

Notlar:

- `version=4` secilmeli; cunku mevcut scraper'larda `v3` ve `v4` karisik kullaniliyor
- `by_item_id` canonical isim olmali; `by_doc_id` / `by_karar_id` core'a tasinmamali
- loader geriye donuk olarak su formatlari okuyabilmeli:
  - v1 flat dict
  - v2 indexed md5 dict
  - v3/v4 sha256 dict

## Uygulama Kararlari

Canonical implementasyon su kararlari benimsemeli:

- domain-neutral anahtar: `item_id`
- optional remote metadata
- lazy MD5 -> SHA-256 migration
- old digest cleanup
- `mtime + size` fast-path
- atomik `.tmp -> replace`
- ayri `data lock` ve `file lock`
- structured duplicate result
- explicit `dirty_ops` batching

## Migration Rehberi

Scraper migration sirasinda adapter kurallari:

- `karar_id` kullanan scraper'lar `item_id = karar_id` ile baglanir
- `doc_id` kullanan scraper'lar `item_id = doc_id` ile baglanir
- mevcut duplicate handling:
  - AIHM/AYM: `existing_item_id` kullanir
  - Mevzuat: `existing_path` kullanir
- remote HEAD/GET conditional check yapan scraper'lar `update_remote_meta()` kullanmaya devam eder
- remote metadata kullanmayan scraper'lar bu alani bos birakabilir

## Son Karar

Canonical API, `mevzuat_downloader.py` varyantini temel alip AIHM/AYM ailesinden
`remote metadata` destegini eklemelidir.

Kisa formda:

- base: `mevzuat_downloader.py`
- add-on: `get_remote_meta()` + `update_remote_meta()` davranisi
- standardize: `item_id`, `by_item_id`, structured duplicate result
- preserve: lazy migration, fast-path, old digest cleanup, atomic flush
