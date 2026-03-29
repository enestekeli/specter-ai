# ADR 002 — Graph DB: Neo4j

**Tarih:** 2026-03-27
**Durum:** Kabul edildi

## Bağlam

Mevzuat değişiklikleri (mulga, tadil, ek madde) ve AYM iptal ilişkileri için temporal graph gerekiyor.

## Karar

**Neo4j** seçildi.

## Gerekçe

- Mulga/değişiklik takibi için zorunlu: `(Madde)-[:IPTAL_EDILDI_BY]->(AYMKarar)`
- Cypher sorguları: "Bu maddenin aktif hali nedir?" → graph traversal
- Detaylı şema: `docs/analysis/mulga_temporal_cozum.md` Bölüm 8

## AYM → Neo4j Akışı

```
meta_*.json → normlar[].kanun_no + madde_no + sonuc
           → IPTAL_ETTI ilişkisi direkt oluşturulabilir
```

## Sonuçlar

- Neo4j Docker ile kurulacak (Faz 1)
- `bootstrap_graph_edges.py` ile AYM meta JSON'larından otomatik yükleme
