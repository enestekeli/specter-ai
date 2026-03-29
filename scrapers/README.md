# Specter.ai — Scrapers (Faz 0)

Tüm scriptler **proje kökünden** çalıştırılır.

---

## Çalıştırma Sırası

```
1. kaysis_kurum_scraper.py    → config/kaysis_kurumlar.json
2. kaysis_mevzuat_filter.py   → config/kurumlar_mevzuatli.json
3. mevzuat_downloader.py      → data/raw/mevzuat/
4. aym_downloader.py          → data/raw/aym_norm_kararlar/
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
    └── removed_docs.jsonl
```
