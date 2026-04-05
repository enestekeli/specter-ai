# ADR-005: Mevzuatgov Async vs Sync Strategy

- Status: Accepted
- Date: 2026-04-05
- Deciders: Specter.ai platform roadmap implementation
- Related:
  - [Run Surface ADR](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/adr/004-run-surface.md)
  - [Platform Architecture](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/architecture/platform.md)
  - [Roadmap](/c:/Users/Windows/Desktop/Projeler/Specter.ai/docs/architecture/roadmap.md)

## Implementation Status

Bu karar uygulanmistir.

- `sources/mevzuatgov/mevzuatgov.py` async olarak korunmustur.
- Lifecycle ve orchestrator entegrasyonu sync rewrite yapilmadan tamamlanmistir.

## Context

`sources/mevzuatgov/mevzuatgov.py` su anda repo icindeki tek buyuk async production scraper'dir.
Faz 2'de canonical HTTP primitive'i `specter/core/http.py` icinde sync (`requests`) olarak
tanimlandi. Faz 5'te karar verilmesi gereken soru:

- `mevzuatgov.py` sync modele tasinmali mi?
- Yoksa async olarak izole kalip lifecycle/core entegrasyonu sinirli mi tutulmali?

Bu karar sadece HTTP client degisikligi degildir; scraper'in butun concurrency modelini etkiler.

## Inputs

### 1. Mevcut `mevzuatgov.py` mimarisi

Kod taramasi sonucu:

- `aiohttp.ClientSession` ile tek session uzerinden tum run ilerliyor
- `asyncio.Semaphore(FILE_CONC)` ile belge indirme concurrency'si kontrol ediliyor
- `asyncio.gather()` ile tum belge gorevleri ayni event loop icinde yurutuluyor
- `aiofiles` ile async file write kullaniliyor
- `asyncio.to_thread()` sadece bazi blocking save/replace operasyonlari icin kullaniliyor
- `RemovedDocsRegistry`, `HashRegistry`, `Checkpoint`, `CoverageReport` siniflarinin bu dosyadaki
  async varyantlari event loop semantigine gore yazilmis

Bu nedenle `mevzuatgov.py` sadece "async HTTP kullanan" bir script degildir; async runtime modeline
gore organize edilmis tum bir pipeline'dir.

### 2. `specter/core/http.py` karakteri

Canonical HTTP primitive'i:

- `requests.Session`
- thread-local session reuse
- retry/backoff
- `Retry-After` handling
- sync/blocking API surface

Bu primitive AYM / AIHM / KMS ailesine iyi oturur, cunku bu scraper'lar zaten
`ThreadPoolExecutor + requests` modeli uzerindedir.

### 3. Async -> sync migration kapsami

`mevzuatgov.py` sync'e alinacaksa asagidaki alanlarin degismesi gerekir:

- `aiohttp` request akisi -> `requests` request akisi
- `asyncio.Semaphore` -> `ThreadPoolExecutor` veya benzeri worker modeli
- `asyncio.gather` -> future orchestration
- `aiofiles` write path'leri -> sync file IO / core atomic helpers
- async `RemovedDocsRegistry`, `HashRegistry`, `Checkpoint`, `CoverageReport` uyum katmanlari
- `download_doc`, `fetch_all_doc_list`, `request_with_retry`, `_write_meta` ve ana run orchestration

Pratikte bu bir "HTTP adapter degisimi" degil, ikinci bir pilot migration boyutundadir.

## Decision

`mevzuatgov.py` bu asamada **sync modele gecirilmeyecek**.

Karar:

- `sources/mevzuatgov/mevzuatgov.py` async olarak izole kalir
- `specter/core/http.py` sync kalmaya devam eder
- `mevzuatgov` icin ortaklasma lifecycle artifact'lari ve veri contract'i seviyesinde surdurulur
- async -> sync yeniden yazim Faz 5 kapsaminda yapilmaz

## Rationale

### 1. Maliyet, getiriden yuksek

Mevcut dosya event-loop merkezli tasarlanmis. Sync'e gecis:

- genis yuzeyli kod degisimi gerektirir
- riskli regresyon alani acar
- snapshot testlerinin kapsamadigi run-time concurrency davranislarini etkiler

Buna karsin bugun elde edilecek fayda esasen "tek HTTP primitive" kullanmakla sinirlidir.

### 2. `ThreadPoolExecutor` ile benzer throughput mumkun, ama bedava degil

Teorik olarak:

- `requests + ThreadPoolExecutor`
- yeterli pool boyutu
- streaming download

ile benzer throughput elde edilebilir.

Ancak bu yalnizca kaba performans esdegerligidir. `mevzuatgov.py` tarafinda bugun zaten:

- tek session
- sinirli concurrency
- merkezi orchestration

kurulu oldugu icin, sync'e gecis otomatik performans kazanci getirmez. Hatta yanlis pool ayarlariyla
gerileme ihtimali vardir.

Bu nedenle "esdeger performans saglanabilir mi?" sorusunun cevabi:

- **muhtemelen evet**
- ama **bunu kanitlamak icin ayri benchmark ve rewrite gerekir**

Faz 5 icin bu yatirim gerekli degildir.

### 3. Core standardizasyon hedefi zaten saglandi

Faz 4 sonrasi kritik hedefler:

- run surface standardizasyonu
- manifest / removed / coverage contract'lari
- output lokasyonu uyumu

Bu hedefler async model korunarak da saglanabildi. Dolayisiyla `mevzuatgov`un sync olmamasi,
mevcut platformlasma hedefini bloklamiyor.

### 4. Riskli kisim network degil, davranis uyumu

`mevzuatgov` kaynak-ozel olarak su davranislari tasiyor:

- tur bazli manifest diff
- browse fallback zinciri
- GeneratePdf zinciri
- streaming hash/validation
- async removed/restored event akisi

Bu katmanlarin tumu sync rewrite sirasinda yanlislikla degisebilir. Faz 5'te beklenen kazanca gore
bu risk gereksiz buyuk.

## Alternatives Considered

### Option A: Simdi sync'e gec

Avantajlari:

- tek HTTP primitive
- tum scraper'larda ayni execution modeli
- uzun vadede daha sade zihinsel model

Dezavantajlari:

- buyuk refactor
- davranis regresyon riski
- benchmark ve tuning ihtiyaci
- Faz 5 kapsam genislemesi

Karar:

- reddedildi

### Option B: Async olarak izole kal, contract seviyesinde ortaklas

Avantajlari:

- mevcut production davranisi korunur
- Faz 4-5 hedefleri bozulmaz
- rewrite riski ertelenir
- yalnizca gerekli olan standardizasyon korunur

Dezavantajlari:

- execution modeli aileler arasi farkli kalir
- `specter/core/http.py` ile tam birlestirme olmaz

Karar:

- kabul edildi

## Consequences

### Positive

- `mevzuatgov.py` production davranisi korunur
- Faz 5 scope'u kontrol altinda kalir
- tasima ve organizasyon isleri rewrite'a donusmez
- ileride sync benchmark'i icin temiz bir karar noktasi korunur

### Negative

- platformda bir async istisna kalmaya devam eder
- `specter/core/http.py` bu kaynak tarafinda kullanilmaz
- ileride unify etme istegi olursa ayri migration gerekecektir

## Guardrails

Asagidaki sinyaller gelirse ADR yeniden acilabilir:

- `mevzuatgov` throughput'unun belirgin sekilde yetersiz kalmasi
- async runtime kaynakli bakim maliyetinin artmasi
- ikinci bir buyuk async scraper ailesinin gelmesi
- sync benchmark prototipinin ayni davranisi daha dusuk karmasiklikla gostermesi

Bu yeniden degerlendirme benchmark temelli olmalidir; sezgisel rewrite karari verilmemelidir.

## Implementation Guidance

Kisa vadeli kural:

- `mevzuatgov.py` icindeki async orchestration korunur
- ortaklasma hedefi artifact contract, metadata schema ve path convention seviyesinde surer
- sync primitive'ler bu kaynaga zorla uygulanmaz

Uzun vadede sync prototip denenirse:

1. Once `fetch_all_doc_list` ve `download_doc` icin benchmark yazilmali
2. Sonra dar kapsamli sync proof-of-concept cikmali
3. Ancak bundan sonra full migration karari alinmali

## Final Decision

**`mevzuatgov.py` bu asamada async olarak izole kalacak.**

**Async -> sync gecis Faz 5 kapsaminda yapilmayacak.**

`ThreadPoolExecutor` ile benzer performans muhtemelen saglanabilir, ancak bunu dogrulamak icin
gerekli rewrite ve benchmark maliyeti bugunku faydayi asiyor. Bu nedenle karar ertelenmis degil;
kisa-orta vade icin bilincli olarak **async modelin korunmasi** secilmistir.
