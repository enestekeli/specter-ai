# Specter.ai

Türk hukuku için RAG tabanlı yapay zeka hukuk asistanı.
Avukatların içtihat araştırma, dilekçe yazma ve UYAP takip yükünü azaltmak için tasarlandı.

---

## Proje Durumu

| Faz | Durum | Açıklama |
|---|---|---|
| **Faz 0** — Veri Toplama | 🔄 Devam ediyor | KMS 201 kurum + AYM 5.514 karar |
| **Faz 1** — ETL + Vektörleştirme | ⏳ Bekliyor | Faz 0 tamamlanınca |
| **Faz 2** — RAG API | ⏳ Bekliyor | Faz 1 tamamlanınca |

---

## Klasör Yapısı

```
Specter.ai/
├── config/                    # Referans veri (kurum listeleri, indeksler)
├── scrapers/                  # Veri toplama scriptleri (Faz 0)
│   ├── README.md              # Kullanım kılavuzu + arg listesi
│   ├── mevzuat_downloader.py  # KMS — 201 kurum, PDF+HTML
│   ├── aym_downloader.py      # AYM — 5.514 norm kararı
│   ├── kaysis_kurum_scraper.py
│   └── kaysis_mevzuat_filter.py
├── etl/                       # ETL pipeline — Faz 1 (planlandı)
│   └── README.md
├── data/
│   ├── raw/                   # Ham indirilmiş veriler (.gitignore)
│   │   ├── mevzuat/           # KMS PDF/HTML/meta
│   │   └── aym_norm_kararlar/ # AYM PDF + meta JSON
│   ├── processed/             # ETL çıktısı (.gitignore)
│   └── registry/              # Sistem state (.gitignore)
│       ├── .checkpoint_kms.json
│       ├── .checkpoint_aym.json
│       ├── .hash_registry_kms.json
│       └── .hash_registry_aym.json
├── docs/
│   ├── architecture/          # Masterplan, veri mimarisi
│   ├── analysis/              # RPA analizi, emsal kaynakları, mulga/temporal
│   └── adr/                   # Architecture Decision Records
├── tests/
│   ├── unit/                  # HashRegistry, RemovedDocsRegistry
│   └── integration/
├── logs/                      # Runtime logları (.gitignore)
│   ├── scrapers/
│   └── etl/
├── archive/                   # Eski/deprecated kod
├── pyproject.toml             # Bağımlılıklar
├── .gitignore
└── CHANGELOG.md
```

---

## Hızlı Başlangıç

```bash
# Bağımlılıkları kur
pip install -e ".[etl]"

# KMS mevzuat indir (201 kurum, ~26.865 doküman)
python scrapers/mevzuat_downloader.py --workers 2

# AYM norm kararları indir (5.514 karar)
python scrapers/aym_downloader.py --workers 3

# Testleri çalıştır
pytest tests/ -v
```

> Tüm scriptler **proje kökünden** çalıştırılır.
> Detaylı argümanlar: `scrapers/README.md`

---

## Mimari Kararlar

- **Vektör DB:** Qdrant self-hosted → `docs/adr/001-qdrant-self-hosted.md`
- **Graph DB:** Neo4j → `docs/adr/002-neo4j-graph-db.md`
- **Embedding:** bge-m3 (Türkçe güçlü, self-hosted) — test edilmedi
- **LLM:** Claude Sonnet (reasoning) + Haiku (intent routing)

---

## Veri Kaynakları

| Kaynak | Script | Bot Koruması |
|---|---|---|
| KMS (kms.kaysis.gov.tr) | `mevzuat_downloader.py` | Yok |
| AYM Norm Kararları | `aym_downloader.py` | Yok |
| Yargıtay | — | hCaptcha + CF (Faz 2) |
| Danıştay | — | Faz 2 |
