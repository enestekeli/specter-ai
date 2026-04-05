# HTTP / Retry Audit

Bu belge `TASK-005` kapsaminda mevcut HTTP session ve retry implementasyonlarini
karsilastirir ve `specter/core/http.py` icin canonical API onerir.

Incelenen kaynaklar:

- `scrapers/mevzuat_downloader.py`
- `scrapers/aihm_downloader.py`
- `scrapers/aym_downloader.py`
- `scrapers/detsis_kaysis_pipeline.py`

Not:

- roadmap'te gecen `scrapers/kaysis_common.py` bu worktree'de bulunmuyor
- buna en yakin fiili referans, `mevzuat_downloader.py` icindeki
  `shared_build_session` / `shared_safe_get` kullanimidir

## Kisa Sonuc

Iki ana aile var:

- AIHM / AYM / DETSIS:
  - sync `requests`
  - local retry loop
  - exponential backoff + jitter
  - 429 / 5xx retry
- Mevzuat KMS:
  - `shared_safe_get` wrapper
  - built-in rate limiting
  - warmup cookie/session davranisi
  - retry + callback tabanli loglama

Canonical `core/http.py` bu iki ailenin ortak cekirdegini birlestirmeli:

- `build_session(headers, base_url, warmup=False)` benzeri session factory
- thread-local reuse
- `request_with_retry(...)`
- exponential backoff + jitter
- `Retry-After` destegi
- 4xx fast-fail, 429 istisnasi

## Thread-local Session Pattern Karsilastirmasi

### `scrapers/aihm_downloader.py`

Pattern:

- `_thread_local = threading.local()`
- `make_session()` yeni `requests.Session()` olusturur
- `get_thread_session()` thread-local session reuse eder

Ozellikler:

- basit
- stateless
- warmup yok
- `Accept` JSON agirlikli; HUDOC API icin uygun

### `scrapers/aym_downloader.py`

Pattern:

- AIHM ile ayni thread-local model
- `make_session()` farkli `Accept` ve `Accept-Language` header'lari kullanir

Ozellikler:

- HTML agirlikli sayfa parse akisi icin optimize
- warmup yok

### `scrapers/detsis_kaysis_pipeline.py`

Pattern:

- `_thread_local = threading.local()`
- `get_session()` thread-local session reuse eder
- session icinde header set edilir

Ozellikler:

- ayrica `make_session()` yok; builder inline
- KAYSIS tarafi icin kalici session reuse ediyor
- warmup yok

### `scrapers/mevzuat_downloader.py`

Pattern:

- `_session_local = thread_local()`
- `build_session(warmup=True|False)` paylasilan builder wrapper'i
- `get_thread_session()` inner worker icin `warmup=False` session reuse eder

Ozellikler:

- digerlerinden daha gelismis
- cookie/warmup semantigi acik
- connection pool sizing parametreleri var
- sync `requests` dunyasinda reuse + warmup ayrimini en net tanimlayan varyant

## Retry / Backoff Parametre Karsilastirmasi

| Ozellik | AIHM | AYM | DETSIS | Mevzuat KMS |
|---|---:|---:|---:|---:|
| HTTP istemci | `requests.Session` | `requests.Session` | `requests` / `Session` | shared wrapper |
| Retry loop | Inline | Inline | Inline | shared wrapper |
| Max retry | `MAX_RETRIES` | `MAX_RETRIES` | `HTTP_MAX_RETRIES=5` | `MAX_RETRY` |
| Backoff base | `RETRY_DELAY` | `RETRY_DELAY` | `HTTP_BACKOFF_BASE=1.0` | `retry_wait_base=5` |
| Jitter | `JITTER_RATIO` | `JITTER_RATIO` | `random.uniform(0, 0.5)` | wrapper icinde |
| `Retry-After` | Evet | Evet | Hayir | bilinmiyor / wrapper icinde |
| Timeout default | 30s | 30s | caller-specified | `REQUEST_TIMEOUT` |
| 404 handling | retry disi | retry disi | retry disi | `return_none_statuses=(404,)` |

## 429 / 5xx Handling Farklari

### AIHM / AYM

Davranis:

- `acceptable_statuses` icindeyse direkt don
- `429` veya `500 <= status < 600` ise retry
- son denemede response'u oldugu gibi dondur
- diger 4xx status'lerde `raise_for_status()`
- request exception olursa retry, son denemede raise

Guclu yanlar:

- `Retry-After` header destekli
- status bazli karar mantigi net

Eksikler:

- logic iki dosyada neredeyse duplicate
- non-retryable status listesi ad olarak tanimli degil

### DETSIS

Davranis:

- retry status seti acik:
  - `{429, 500, 502, 503, 504}`
- response bu set icindeyse `raise_for_status()` ile exception yoluna sokuyor
- exception'dan status code cekip retry karari veriyor
- set disi status ise son denemeyi beklemeden raise
- `Retry-After` yok

Guclu yanlar:

- retryable status listesi explicit
- logger message semantigi daha okunur

Eksikler:

- response bazli degil exception bazli branching
- `Retry-After` destegi yok

### Mevzuat KMS

Davranis:

- `shared_safe_get()` arkasinda soyutlanmis
- rate limiting ve retry birlikte ele aliniyor
- `retry_other_statuses=True`
- `return_none_statuses=(404,)`
- callback ile rate limit / HTTP error / request error ayrimi yapiliyor

Guclu yanlar:

- operational olarak en olgun varyant
- rate limiting core concern olarak ele alinmis
- 404'te exception yerine `None` semantigi var

Eksikler:

- davranis bu repo icinde tam gozlemlenemiyor; helper modulu yok
- canonical API icin kara kutu semantik riski var

## Ortak Payda

Tum varyantlarda degismeyen cekirdek ihtiyaclar:

- `requests.Session` uzerinden reusable connection
- scraper-ozel header seti
- timeout destegi
- 429 / 5xx retry
- exponential backoff
- warning/error loglama

Bu, canonical API icin minimum cekirdektir.

## Sorunlar ve Uyum Riskleri

### 1. Session builder daginik

- AIHM/AYM: `make_session()`
- DETSIS: `get_session()` icinde inline build
- Mevzuat: `build_session(warmup=...)`

Oneri:

- canonical isim `build_session(...)` olmali

### 2. Warmup semantigi yalnizca KMS tarafinda var

Bu ozellik tum kaynaklarda zorunlu degil.

Oneri:

- `warmup` optional bir arguman olsun
- default `False`
- gerekli scraper bunu aktif kullansin

### 3. Retry response-vs-exception mantigi tutarsiz

- AIHM/AYM response odakli
- DETSIS exception odakli

Oneri:

- canonical implementasyon response-first olsun
- retryable status seti explicit olsun

### 4. `Retry-After` destegi standardize degil

AIHM/AYM var, DETSIS yok.

Oneri:

- canonical `request_with_retry()` her zaman `Retry-After` okuyabilmeli

### 5. 404 semantigi farkli

- AIHM/AYM cagrilarda `acceptable_statuses` ile bazen response donuyor
- Mevzuat tarafinda wrapper `None` donebiliyor

Oneri:

- core HTTP primitive response dondurmeli
- `None` donus higher-level wrapper karari olmali

## Canonical API Onerisi

`specter/core/http.py` public surface:

```python
def build_session(
    *,
    headers: dict[str, str],
    base_url: str | None = None,
    warmup: bool = False,
    warmup_timeout: int = 15,
    pool_connections: int = 10,
    pool_maxsize: int = 20,
) -> requests.Session: ...

def get_thread_session(
    key: str,
    *,
    builder: callable,
) -> requests.Session: ...

def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: int = 30,
    max_retries: int = 3,
    backoff_base: float = 1.0,
    jitter_ratio: float = 0.25,
    retry_statuses: set[int] | None = None,
    acceptable_statuses: set[int] | None = None,
    retry_message: str | None = None,
    **kwargs,
) -> requests.Response: ...
```

Opsiyonel higher-level helper:

```python
def get_json(
    session: requests.Session,
    url: str,
    *,
    params: dict | None = None,
    **kwargs,
) -> dict: ...
```

## Canonical Semantik

### `build_session(...)`

- `requests.Session()` olusturur
- caller header'larini set eder
- isterse base URL warmup GET yapar
- adapter pool ayarlarini uygular

### `get_thread_session(key, builder=...)`

- thread-local storage uzerinden session reuse eder
- farkli scraper'lar farkli `key` ile ayni utility'yi kullanabilir

### `request_with_retry(...)`

- `acceptable_statuses` icindeyse direkt doner
- `retry_statuses` varsayilan:
  - `{429, 500, 502, 503, 504}`
- bu status'lerde retry yapar
- `Retry-After` varsa backoff yerine onu tercih eder
- diger 4xx status'lerde fast-fail (`raise_for_status`)
- request exception icin de retry uygular
- son denemede:
  - retryable status response ise response dondurebilir
  - request exception ise raise eder

## Onerilen Varsayilanlar

Pragmatik default set:

```python
retry_statuses = {429, 500, 502, 503, 504}
timeout = 30
max_retries = 3
backoff_base = 1.0
jitter_ratio = 0.25
```

Not:

- scraper'lar env var veya caller-level config ile bunlari override edebilir

## Migration Rehberi

AIHM / AYM:

- `make_session()` -> `core.http.build_session()`
- `get_thread_session()` ya local wrapper ya da `core.http.get_thread_session()`
- `_compute_backoff()` silinir
- `request_with_retry()` core'a tasinir

DETSIS:

- `get_session()` -> `build_session() + thread-local wrapper`
- inline retry loop -> core `request_with_retry()`
- `HTTP_RETRY_STATUSES` caller config olarak korunur

Mevzuat KMS:

- mevcut `shared_build_session/shared_safe_get` davranisi korunmali
- eger `kaysis_common.py` yeniden repo'ya alinacaksa canonical API ile uyumlu hale getirilmeli
- aksi halde `core.http` session/retry primitive'i ile bu wrapper yeniden kurulabilir

## Son Karar

Canonical HTTP API, AIHM/AYM'nin sade response-first retry mantigini temel alip
Mevzuat KMS'ten warmup/pool/session builder fikrini ve DETSIS'ten explicit retryable
status setini almalidir.

Kisa formda:

- base retry flow: AIHM / AYM
- explicit retry status seti: DETSIS
- session builder warmup/pool ozellikleri: Mevzuat KMS
- standardize:
  - `build_session`
  - `get_thread_session`
  - `request_with_retry`
