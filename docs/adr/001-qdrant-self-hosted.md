# ADR 001 — Vektör DB: Qdrant Self-Hosted

**Tarih:** 2026-03-27
**Durum:** Kabul edildi

## Bağlam

RAG sistemi için hızlı semantic search gerekiyor. Seçenekler: Pinecone (SaaS), Weaviate, Qdrant, Milvus.

## Karar

**Qdrant self-hosted** seçildi.

## Gerekçe

| Kriter | Qdrant | Pinecone |
|---|---|---|
| Veri egemenliği | ✅ Kendi sunucu | ❌ ABD bulutu |
| Sparse+dense hybrid | ✅ Yerleşik | ❌ Ayrı ek |
| Payload filtering | ✅ Güçlü | ⚠️ Sınırlı |
| KVKK uyumu | ✅ Tam kontrol | ❌ Riskli |
| Maliyet | ✅ Self-hosted | 💰 Token başı |

## Sonuçlar

- Qdrant Docker ile kurulacak (Faz 1)
- Koleksiyon şeması: `doc_type`, `issuer`, `date`, `kanun_no` filtreleri
- bge-m3 ile sparse+dense hybrid index
