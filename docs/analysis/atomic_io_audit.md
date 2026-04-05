# Atomic I/O Audit

Bu belge `TASK-004` kapsaminda mevcut atomik yazim kaliplarini karsilastirir ve
`specter/core/atomic_io.py` icin canonical API onerir.

Incelenen kaynaklar:

- `scrapers/mevzuat_downloader.py`
- `scrapers/detsis_kaysis_pipeline.py`

## Kisa Sonuc

Iki ana pattern var:

- JSON yazimlari: `.tmp -> replace`
- binary / dokuman yazimlari: `.part -> replace`

Ayrica `mevzuat_downloader.py` icinde JSONL event log append modeli var:

- append-only
- satir bazli
- crash olursa son satir bozulabilir
- loader bozuk satiri ignore ederek self-healing davranisi saglar

Canonical `atomic_io` modulu uc ayri primitive saglamali:

- `atomic_write_json(path, payload)`
- `atomic_write_bytes(path, content)`
- `atomic_append_jsonl(path, record)`

## Implementasyon Ozeti

### `scrapers/detsis_kaysis_pipeline.py`

JSON yazimi:

```python
def save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)
```

Ozellikler:

- parent dizini garanti ediyor
- atomik `replace()`
- UTF-8 ve `ensure_ascii=False`
- indent=2

Bytes yazimi:

```python
def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".part")
    tmp_path.write_bytes(content)
    tmp_path.replace(path)
```

Ozellikler:

- binary dosya yaziminda `.part` kullaniyor
- content tek adimda yaziliyor
- sonra hedef dosyaya atomik replace yapiyor

### `scrapers/mevzuat_downloader.py`

Bu dosyada atomik yazim birden fazla noktaya dagilmis durumda.

#### 1. PDF / binary download

Akis:

- once `*.part` dosyasina yaz
- hash/validation tamamlanir
- gerekirse uzanti degistirilir
- en sonda `part_path.replace(out_path)`

Bu varyant sadece yazim degil, "staging area" mantigi da iceriyor.

#### 2. TXT yazimi

Akis:

- `*.txt.part` olarak yaz
- sonra `replace(out_path)`

#### 3. Meta JSON yazimi

Akis:

- `meta_path + ".part"` ile yaziliyor
- sonra `replace(meta_path)`

Bu nokta naming olarak JSON icin `.tmp` yerine `.part` kullaniyor.

#### 4. Manifest JSON yazimi

Akis:

- `manifest_tmp = Path(str(manifest_path) + ".tmp")`
- write_text
- replace

#### 5. Coverage / registry / checkpoint JSON yazimlari

Bu aile de genelde `.tmp -> replace` kullaniyor.

#### 6. JSONL append

`RemovedDocsRegistry._append()`:

```python
with open(self.path, "a", encoding="utf-8") as f:
    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
```

Bu atomik rename kullanmiyor. Bunun yerine:

- append-only log
- bozuk son satiri parser ignore ediyor
- event tekrar yazilinca state self-heal oluyor

Bu JSONL icin kabul edilebilir ve pratik bir model.

## `.part -> replace` Pattern Varyasyonlari

| Kullanim | Dosya | Gecici uzanti | Not |
|---|---|---|---|
| Binary save | detsis pipeline | `.part` | en sade bytes primitive |
| Binary save | mevzuat downloader | `.part` | staging + validation ile birlikte |
| TXT save | mevzuat downloader | `.part` | text icin de `.part` kullaniyor |
| Meta JSON | mevzuat downloader | `.part` | JSON oldugu halde `.part` |
| Manifest JSON | mevzuat downloader | `.tmp` | daha semantik |
| Generic JSON | detsis pipeline | `.tmp` | canonical JSON davranisina daha yakin |

Sonuc:

- `.tmp` daha cok "JSON / metadata / structured payload"
- `.part` daha cok "content / payload / indirme sirasinda eksik olabilir"

Canonical API bu anlamsal ayrimi korumali.

## JSON / Bytes / JSONL Yazim Farklari

### JSON

Beklenen ozellikler:

- parent dizin olusturma
- UTF-8
- `ensure_ascii=False`
- `indent=2`
- tam dosya atomik replace

En dogru referans:

- `detsis_kaysis_pipeline.save_json`
- `mevzuat_downloader.py` manifest/coverage/registry save patternleri

### Bytes

Beklenen ozellikler:

- parent dizin olusturma
- binary content staging
- `*.part`
- atomik replace

En dogru referans:

- `detsis_kaysis_pipeline.atomic_write_bytes`

### JSONL

Beklenen ozellikler:

- append-only
- satir sonu `\n`
- tek kayit yazimi
- bozuk son satira tolerans

Burada tam atomik rename modeline gecmek pratik degil; cunku append semantigi kaybolur.
Bu yuzden canonical JSONL primitive:

- append-write
- flush
- opsiyonel `fsync`

sekline tasarlanabilir.

## Sorunlar ve Uyum Riskleri

### 1. JSON icin `.tmp` / `.part` karisik kullaniliyor

Bu tutarsizlik migration sirasinda kafa karistirir.

Oneri:

- canonical JSON yazimi daima `.tmp`
- canonical bytes yazimi daima `.part`

### 2. Meta JSON yaziminda helper reuse yok

`mevzuat_downloader.py` meta yazimini inline yapiyor.

Sonuc:

- hata temizligi farkli noktalarda tekrar ediyor

Oneri:

- `atomic_write_json()` tek helper olsun
- meta/manifest/checkpoint/coverage/registry hepsi bunu kullansin

### 3. JSONL append tam atomik degil

Bu bilinen ve kabul edilmis trade-off.

Oneri:

- canonical API bunu acikca "append-only, crash-tolerant" olarak tanimlamali
- JSON dosyasi ile ayni garanti seviyesini vaat etmemeli

### 4. Crash sonrasi stale `.part` dosyalari

`mevzuat_downloader.py` startup'ta eski `.part` dosyalarini temizliyor.

Bu, core primitive degil ama operasyonel olarak onemli bir not.

Oneri:

- `atomic_io` cleanup helper'i opsiyonel olabilir:
  - `cleanup_stale_parts(root_dir)`

Bu helper zorunlu degil; ilk fazda utility olarak ertelenebilir.

## Canonical API Onerisi

`specter/core/atomic_io.py` public surface:

```python
def atomic_write_json(path: Path, payload: dict | list, *, indent: int = 2) -> None: ...

def atomic_write_bytes(path: Path, content: bytes) -> None: ...

def atomic_append_jsonl(path: Path, record: dict) -> None: ...
```

Opsiyonel ama faydali ekler:

```python
def atomic_write_text(path: Path, content: str) -> None: ...

def cleanup_stale_parts(root: Path) -> int: ...
```

## Canonical Semantik

### `atomic_write_json(path, payload)`

- gecici dosya: `path + ".tmp"`
- `json.dumps(..., ensure_ascii=False, indent=2)`
- UTF-8 write
- `replace(path)`

### `atomic_write_bytes(path, content)`

- gecici dosya: `path + ".part"`
- `write_bytes(content)`
- `replace(path)`

### `atomic_append_jsonl(path, record)`

- parent dizin garanti edilir
- `json.dumps(record, ensure_ascii=False) + "\n"` append edilir
- API dokumantasyonunda su acik olmali:
  - append-only
  - crash aninda son satir bozulabilir
  - reader bozuk satirlari tolere etmelidir

## Onerilen Reader Tarafi Kurali

JSONL append semantigi canonical olacaksa, reader kurali da standardize edilmelidir:

- her satir `json.loads()`
- parse edilemeyen son satir ignore
- diger satirlar yuklenir

Bu, `RemovedDocsRegistry`deki mevcut self-healing davranisini korur.

## Migration Rehberi

`detsis_kaysis_pipeline.py`:

- `save_json()` -> `atomic_write_json()`
- `atomic_write_bytes()` -> `core.atomic_write_bytes()`

`mevzuat_downloader.py`:

- manifest/meta/coverage/registry/checkpoint JSON yazimlari -> `atomic_write_json()`
- txt icin istenirse `atomic_write_text()` veya bytes uzerinden devam
- binary indirme staging akisi `atomic_write_bytes()` ile tamamen kapanmaz;
  cunku indirme once `.part`a stream edilip sonra validate ediliyor
  Bu yuzden download akisi helper degil, ama final save semantigi ayni kalabilir.
- `RemovedDocsRegistry._append()` -> `atomic_append_jsonl()`

## Son Karar

Canonical `atomic_io` modulu su kurallari benimsemeli:

- structured JSON icin `.tmp`
- binary payload icin `.part`
- JSONL icin append-only, crash-tolerant model
- ortak UTF-8 / `ensure_ascii=False` davranisi
- parent dizin olusturma helper icinde yapilmali

Kisa formda:

- base JSON pattern: `detsis_kaysis_pipeline.py`
- base bytes pattern: `detsis_kaysis_pipeline.py`
- base JSONL pattern: `mevzuat_downloader.py`
- standardize: suffix secimi ve helper isimleri
