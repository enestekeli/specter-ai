# Specter.ai — ETL Pipeline (Faz 1)

> **Durum:** Planlandı — Faz 0 (veri toplama) tamamlandıktan sonra başlar.

---

## Planlanan Akış

```
data/raw/mevzuat/          → PDF/HTML/TXT
data/raw/aym_norm_kararlar/ → PDF + meta JSON
       ↓
   [ETL Pipeline]
       ↓
data/processed/chunks/     → JSONL (her satır bir chunk)
data/processed/embeddings/ → bge-m3 vektörler
       ↓
   Qdrant (self-hosted)    → semantic search
   Neo4j                   → graph (mulga/değişiklik)
```

## Chunk Spec (CLAUDE.md v5.1)

```json
{
  "chunk_id": "filename_0001",
  "text": "...",
  "hash": "sha256_of_chunk",
  "metadata": {
    "doc_type": "mevzuat|emsal",
    "issuer": "...",
    "title": "...",
    "date": "YYYY-MM-DD",
    "date_source": "text_labeled|text_rg|...",
    "is_date_reliable": true,
    "source_path": "...",
    "chunk_position": "1/25",
    "token_count": 300
  }
}
```

## Bekleyen Kararlar

- [ ] Chunk boyutu: 300 token (flat) vs parent-child (512/128)?
- [ ] Embedding modeli: bge-m3 vs text-embedding-3-small?
- [ ] İlk pilot alan: İş Hukuku (4857) mu, tüm veri mi?
