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
├── sources/                   # Production source adapter'ları
│   ├── aihm/
│   ├── aym/
│   ├── detsis/
│   ├── kms/
│   └── mevzuatgov/
├── scrapers/                  # Legacy / research / temporary script alanı
│   └── README.md              # Politika + tarihsel notlar
├── tools/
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

# KMS mevzuat indir
python sources/kms/mevzuat_downloader.py --workers 2

# AYM norm kararları indir
python sources/aym/aym_norm_downloader.py --workers 3

# Orchestrator üzerinden tek source çalıştır
python run_source.py --source aihm --limit 1 --workers 1

# Testleri çalıştır
pytest tests/ -v
```

> Tüm scriptler **proje kökünden** çalıştırılır.
> Detaylı argümanlar: `scrapers/README.md`

## Operasyonel Notlar

- `scrapers/` artık production source dizini değildir; legacy, araştırma ve geçici scriptler için ayrılmıştır.
- KMS tarafında `config/kurumlar_mevzuatli.json` yoksa source önce `config/detsis_master_kurumlar.json` ve `config/detsis_mevzuat_durumu.json` üzerinden fallback liste üretmeyi dener.
- Monitoring ilk çalıştırmada coverage drop alert üretmez; önce baseline state yazılır, sonraki run'lar kıyaslanır.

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
