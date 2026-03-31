# Specter.ai — Scrapers (Faz 0)

Tüm scriptler **proje kökünden** çalıştırılır.

---

## Çalıştırma Sırası

```
1. kaysis_kurum_scraper.py        → config/kaysis_kurumlar.json
2. kaysis_mevzuat_filter.py       → config/kurumlar_mevzuatli.json
3. mevzuat_downloader.py          → data/raw/mevzuat/           (KMS — kurum bazlı)
4. aym_downloader.py              → data/raw/aym_norm_kararlar/ (AYM — norm kararları)
5. mevzuatgovtr_downloader.py     → data/raw/mevzuatgovtr/      (mevzuat.gov.tr — konsolide)
```

---

## KMS Mevzuat İndirici

```bash
# Standart çalıştırma
python scrapers/mevzuat_downloader.py --workers 2

# Hızlı mod (KMS'in kaldırıp kaldırmadığını test et)
python scrapers/mevzuat_downloader.py --workers 3 --doc-workers 6

# Gecikme ayarı
python scrapers/mevzuat_downloader.py --workers 2 --delay-factor 0.7

# Tek kurum test
python scrapers/mevzuat_downloader.py --kurum 24301050 --limit 1

# Manifest yenile
python scrapers/mevzuat_downloader.py --manifest-ttl-days 0
```

| Arg | Varsayılan | Açıklama |
|---|---|---|
| `--workers` | 2 | Kurum bazlı paralel thread |
| `--doc-workers` | 4 | Kurum içi doküman thread'i |
| `--delay-factor` | 1.0 | Gecikme çarpanı (0.5 = 2× hızlı) |
| `--manifest-ttl-days` | 7 | Manifest önbellek süresi |
| `--kurum` | — | Tek kurum ID (test için) |
| `--limit` | — | İlk N kurum (test için) |
| `--dry-run` | — | İndirmeden listele |
| `--reset` | — | Checkpoint sıfırla |
| `--retest-head` | — | HEAD desteği testini yenile |

**Çıktı:**
```
data/raw/mevzuat/{kurum_slug}/{doc_id}.pdf
data/raw/mevzuat/{kurum_slug}/{doc_id}.html
data/raw/mevzuat/{kurum_slug}/{doc_id}.txt
data/raw/mevzuat/{kurum_slug}/meta_{doc_id}.json
data/raw/mevzuat/{kurum_slug}/manifest.json
data/registry/.checkpoint_kms.json
data/registry/.hash_registry_kms.json
data/registry/removed_docs.jsonl
```

---

## AYM Norm Kararları İndirici

```bash
python scrapers/aym_downloader.py --workers 3
```

**Çıktı:**
```
data/raw/aym_norm_kararlar/meta_YYYY_NNN.json
data/raw/aym_norm_kararlar/K.YYYY-NNN.nrm.pdf   (sadece Ara 2025+)
data/registry/.checkpoint_aym.json
data/registry/.hash_registry_aym.json
```

> **Not:** PDF yalnızca ~Aralık 2025 sonrası kararlar için mevcut (karar no ≥ 149/2025).
> Öncesi 404 döner. Neo4j için meta JSON yeterli.

---

---

## mevzuat.gov.tr Konsolide İndirici

```bash
# Tümünü indir (14 tür: Kanun, Yönetmelik, KHK, Tebliğ vb.)
python scrapers/mevzuatgovtr_downloader.py --workers 2

# Tek tür
python scrapers/mevzuatgovtr_downloader.py --tur kanun
python scrapers/mevzuatgovtr_downloader.py --tur kanun,khk,cbk

# Test — 3 tür, listele ama indirme
python scrapers/mevzuatgovtr_downloader.py --limit 3 --dry-run
```

| Arg | Varsayılan | Açıklama |
|---|---|---|
| `--tur` | (tümü) | Slug ile tür seçimi, virgülle ayrılmış |
| `--workers` | 2 | Tür bazlı paralel thread |
| `--doc-workers` | 4 | Tür içi PDF thread'i |
| `--delay-factor` | 1.0 | Gecikme çarpanı |
| `--manifest-ttl-days` | 7 | Manifest önbellek süresi |
| `--limit` | — | İlk N tür (test) |
| `--dry-run` | — | İndirmeden listele |
| `--resume` | — | Checkpoint'te tamamlanan türleri atla (büyük indirmeye devam için) |
| `--reset` | — | Checkpoint sıfırla |

> **Mod seçimi:**
> - **İlk indirme / resume:** `--resume` ile tamamlanan türler tamamen atlanır (hızlı).
> - **Incremental refresh:** `--resume` olmadan çalıştır — her tür işlenir, manifest TTL dolmuşsa liste yenilenir, dosya bazında hash dedup yeni/değişen belgeleri yakalar.

**Geçerli `--tur` değerleri:**
`kanun`, `tuzuk`, `yonetmelik`, `khk`, `mulga_kanun`, `kurum_yonetmeligi`,
`universite_yonetmeligi`, `teblig`, `bkk_yonetmeligi`, `ic_tuzuk`,
`bkk`, `cbk`, `cb_karari`, `cby`

**Çıktı:**
```
data/raw/mevzuatgovtr/{tur_slug}/{tur}.{tertip}.{no}.pdf
data/raw/mevzuatgovtr/{tur_slug}/meta_{tur}.{tertip}.{no}.json
data/raw/mevzuatgovtr/{tur_slug}/manifest.json
data/registry/.checkpoint_mevzuatgovtr.json
data/registry/.hash_registry_mevzuatgovtr.json
data/registry/removed_docs_mevzuatgovtr.jsonl
```

**Teknik notlar:**
- Kaynak: `www.mevzuat.gov.tr` — DataTables POST API, bot koruması yok
- Anti-forgery token: her tür session başında otomatik alınır; 400/403'te yenilenir
- PDF + DOC fallback: PDF 404 ise `.doc` (Word) formatı denenir
- `validate_pdf()`: `%PDF` magic byte kontrolü — HTML hata sayfasını filtreler
- SHA-256 hash dedup, mtime+size pre-filter, manifest diff (removed/restored)

---

## Kurum Keşif Scriptleri (Faz 0 — Tamamlandı)

```bash
# Yeniden çalıştırma gerekmez — çıktılar config/ altında mevcut
python scrapers/kaysis_kurum_scraper.py
python scrapers/kaysis_mevzuat_filter.py
```

---

## Dosya / Registry Yapısı

```
data/
├── raw/                      # Ham indirilmiş veriler (.gitignore)
│   ├── mevzuat/
│   └── aym_norm_kararlar/
├── processed/                # ETL çıktısı — Faz 1 (.gitignore)
│   ├── chunks/
│   └── embeddings/
└── registry/                 # Sistem state (.gitignore)
    ├── .checkpoint_kms.json
    ├── .checkpoint_aym.json
    ├── .hash_registry_kms.json
    ├── .hash_registry_aym.json
    ├── .head_support
    ├── removed_docs.jsonl
    ├── .checkpoint_mevzuatgovtr.json
    ├── .hash_registry_mevzuatgovtr.json
    └── removed_docs_mevzuatgovtr.jsonl
```
