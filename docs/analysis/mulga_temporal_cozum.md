# ⚖️ Specter.ai — Mülga, Değişiklik ve Temporal Geçerlilik: Tam Teknik Çözüm Rehberi

> **Versiyon:** 2.0 — Genişletilmiş
> **Bu dokümanın amacı:**
> "Mülga" meselesi tek bir soruna benzese de pratikte 6 tamamen farklı teknik
> problemi kapsıyor. Her birinin tespiti, veri modeli, ETL entegrasyonu,
> Neo4j graph şeması ve LLM guardrail katmanı ayrı ayrı tasarlanmak zorunda.
> Bu doküman her adımı sıfırdan, gerçek Türk hukuku örnekleriyle, çalışır kod
> bloklarıyla ve edge case'leriyle açıklıyor.
>
> **İlişkili dokümanlar:**
> - `docs/rpa_teknik_analiz.md` → Veri çekme katmanı
> - `docs/hukuk_veri_mimarisi.md` → Kaynak haritası
> - `specter_ai_masterplan_v2.md` → Gece Bekçisi vizyonu

---

## 0. Büyük Resim — Neden Bu Kadar Karmaşık

Sıradan bir arama motorunda eski bir kanun maddesinin gösterilmesi bir kullanıcı
deneyimi sorunudur. Hukuk RAG sisteminde ise **mesleki sorumluluk** sorunudur.
Bir avukat mülga bir maddeye dayanan içtihatı emsal gösterirse mahkemede
itibarını kaybeder. Sistem o avukata bu bilgiyi verdiyse Specter.ai'ın da
sorumluluğu doğar.

```
    GEÇERSİZLİK TİPLERİ — Zorluk ve Çözüm Özeti
    ─────────────────────────────────────────────────────────────────────
    Tip               Kaynak              Çözüm               Otomasyon
    ─────────────────────────────────────────────────────────────────────
    1. Açık İlga      Resmî Gazete        Regex → ETL          ✅ Tam
    2. Değişiklik     Resmî Gazete        Versiyon zinciri     ✅ Tam
    3. AYM İptali     AYM + RG            Parse + Graph        ✅ Kısmi (*)
    4. Örtülü İlga    mevzuat.gov.tr      Delege et            ⚠️  Yok
    5. İçtihat Değ.   Yargıtay İBK/HGK   NLP + Graph          ✅ Kısmi (*)
    6. Süre Dolumu    RG + Madde metni    Tarih hesabı         ✅ Tam
    ─────────────────────────────────────────────────────────────────────
    (*) "Kısmi" = sistem tespit eder ama insanın doğrulaması önerilir.
```

---

## 1. TİP 1 — Açık İlga (Explicit Repeal)

### 1.1 Gerçek Hayattan Örnekler

Resmî Gazete'de yayınlanan kanunların son maddelerinde şu formüller kullanılır:

```
[ÖRNEK A — Tek madde mülgası]
MADDE 45 – 6362 sayılı Kanunun 67 nci maddesi yürürlükten kaldırılmıştır.

[ÖRNEK B — Birden fazla madde]
MADDE 23 – 5411 sayılı Bankacılık Kanununun 3 üncü, 7 nci, 12 nci ve 18 inci
maddeleri yürürlükten kaldırılmıştır.

[ÖRNEK C — Fıkra mülgası]
MADDE 8 – 4857 sayılı İş Kanununun 17 nci maddesinin üçüncü fıkrası mülgadır.

[ÖRNEK D — Tüm kanun mülgası]
MADDE 33 – 1.3.1926 tarihli ve 765 sayılı Türk Ceza Kanunu yürürlükten
kaldırılmıştır.

[ÖRNEK E — Madde aralığı]
MADDE 12 – 2942 sayılı Kanunun 6, 7, 8 ve 9 uncu maddeleri ile geçici 1 inci
maddesi yürürlükten kaldırılmıştır.

[ÖRNEK F — Ek madde]
MADDE 9 – 6098 sayılı Kanuna eklenen ek 2 nci madde yürürlükten kaldırılmıştır.
```

### 1.2 Regex Kütüphanesi — Tüm Formüller

```python
import re
from dataclasses import dataclass, field
from typing import Optional

# ─── Yardımcı Pattern Parçaları ───────────────────────────────────────────────

# Sıra sayısı ekleri (Türkçe ordinal suffix)
ORDINAL = r"(?:inci|nci|üncü|uncu|ıncı|ıncı)?"

# Madde numarası — 1, 2, 3 ... veya geçici 1, ek 2
MADDE_NO_PATTERN = r"""
    (?:
        geçici\s+(\d+)|     # geçici 1 → group "gecici"
        ek\s+(\d+)|         # ek 2 → group "ek"
        (\d+)               # normal madde
    )
"""

# Mülga fiil formülleri
MULGA_FIIL = r"""
    (?:
        yürürlükten\s+kaldırılmıştır|
        yürürlükten\s+kaldırılmış(?:tır)?|
        mülga\s+edilmiştir|
        mülgadır|
        yürürlüğünü\s+yitirmiştir|
        hükmünü\s+yitirmiştir
    )
"""

# ─── Ana Regex Kalıpları ───────────────────────────────────────────────────────

# KALIP 1: Tek madde mülgası
RE_TEK_MADDE_MULGA = re.compile(
    rf"""
    (\d+)\s+sayılı\s+             # kanun numarası
    (?:[A-ZÇĞİÖŞÜa-zçğışöşü\s]+?  # kanun adı (greedy değil)
    (?:Kanun(?:u|un|un)?|
       Yönetmelik(?:i|in)?|
       Tüzük(?:ü|ün)?|
       Kararname(?:si|nin)?)\s+)  # tür
    {MADDE_NO_PATTERN}\s*{ORDINAL}\.\s+   # madde no
    maddesinin?\s*                # "maddesi" veya "maddesinin"
    (?:{ORDINAL}\s+fıkrasının?\s+)?  # opsiyonel fıkra
    {MULGA_FIIL}
    """,
    re.VERBOSE | re.IGNORECASE
)

# KALIP 2: Çoklu madde mülgası (virgülle veya "ve" ile bağlı)
RE_COKLU_MADDE_MULGA = re.compile(
    rf"""
    (\d+)\s+sayılı\s+             # kanun no
    (?:\w+\s+){{0,12}}             # kanun adı
    (?:Kanun(?:un)?|Yönetmeliğin?)\s+
    (                              # madde listesi group
        \d+\s*{ORDINAL}\s*[,ve\s]+  # ilk madde + virgül/ve
        (?:\d+\s*{ORDINAL}\s*[,ve\s]+)*  # ara maddeler
        \d+\s*{ORDINAL}            # son madde
    )\s+
    maddeleri\s+
    {MULGA_FIIL}
    """,
    re.VERBOSE | re.IGNORECASE
)

# KALIP 3: Tüm kanun mülgası
RE_KANUN_TAMAMEN_MULGA = re.compile(
    rf"""
    (?:\d{{1,2}}\.\d{{1,2}}\.\d{{4}}\s+tarihli\s+ve\s+)?  # opsiyonel tarih
    (\d+)\s+sayılı\s+
    (?:\w+\s+){{0,15}}
    (?:Kanun(?:u|un)?|Yönetmelik(?:i|in)?)\s+
    (?:tümü\s+)?
    {MULGA_FIIL}
    """,
    re.VERBOSE | re.IGNORECASE
)

# KALIP 4: Fıkra veya bent mülgası
RE_FIKRA_MULGA = re.compile(
    rf"""
    (\d+)\s+sayılı\s+(?:\w+\s+){{0,12}}
    Kanun(?:un)?\s+
    (\d+)\s*{ORDINAL}\.\s+maddesinin?\s+
    (\d+)\s*{ORDINAL}\.\s+fıkrasının?\s+
    (?:([a-z])\s+bendi\s+)?  # opsiyonel bent
    {MULGA_FIIL}
    """,
    re.VERBOSE | re.IGNORECASE
)
```

### 1.3 Çoklu Madde Ayrıştırıcı

En önemli edge case: "3 üncü, 7 nci, 12 nci ve 18 inci maddeleri" gibi listeleri
ayrı kayıtlara parçalamak.

```python
import re
from typing import List

def parse_madde_listesi(madde_str: str) -> List[str]:
    """
    "3 üncü, 7 nci, 12 nci ve 18 inci maddeleri"
    → ["3", "7", "12", "18"]

    "6, 7, 8 ve 9 uncu maddeleri ile geçici 1 inci maddesi"
    → ["6", "7", "8", "9", "gecici_1"]
    """
    sonuclar = []

    # Önce geçici maddeleri çıkar
    gecici_matches = re.findall(r"geçici\s+(\d+)", madde_str, re.IGNORECASE)
    for m in gecici_matches:
        sonuclar.append(f"gecici_{m}")

    # Sonra ek maddeleri
    ek_matches = re.findall(r"ek\s+(\d+)", madde_str, re.IGNORECASE)
    for m in ek_matches:
        sonuclar.append(f"ek_{m}")

    # Kalan normal madde numaralarını çıkar
    # Ordinal ekleri temizle, sadece rakamları al
    temiz = re.sub(r"\b(geçici|ek)\s+\d+\b", "", madde_str, flags=re.IGNORECASE)
    normal = re.findall(r"\b(\d+)\b", temiz)
    sonuclar.extend(normal)

    return sorted(set(sonuclar), key=lambda x: (
        0 if x.startswith("gecici") else
        1 if x.startswith("ek") else
        2,
        x
    ))


# Test
assert parse_madde_listesi(
    "3 üncü, 7 nci, 12 nci ve 18 inci maddeleri"
) == ["3", "7", "12", "18"]

assert parse_madde_listesi(
    "6, 7, 8 ve 9 uncu maddeleri ile geçici 1 inci maddesi"
) == ["6", "7", "8", "9", "gecici_1"]
```

### 1.4 Ana Tespit Fonksiyonu

```python
@dataclass
class MulgaTespiti:
    kaynak_kanun_no: str
    kaynak_rg_tarih: str
    kaynak_rg_sayi: str
    hedef_kanun_no: str
    hedef_madde_no: Optional[str]       # None = tüm kanun mülga
    hedef_fikra_no: Optional[str] = None
    hedef_bent: Optional[str] = None
    mulga_tip: str = "acik_ilga"        # "acik_ilga" | "degisiklik" | "ek_madde_ilga"
    tam_metin: str = ""                  # eşleşen metni sakla (debug için)

def parse_mulga_from_rg_text(
    text: str,
    rg_tarih: str,
    rg_sayi: str,
    kaynak_kanun_no: str
) -> list[MulgaTespiti]:
    tespitler = []

    # ─── Fıkra/Bent mülgası (en spesifik, önce dene) ───────────────────
    for m in RE_FIKRA_MULGA.finditer(text):
        tespitler.append(MulgaTespiti(
            kaynak_kanun_no=kaynak_kanun_no,
            kaynak_rg_tarih=rg_tarih,
            kaynak_rg_sayi=rg_sayi,
            hedef_kanun_no=m.group(1),
            hedef_madde_no=m.group(2),
            hedef_fikra_no=m.group(3),
            hedef_bent=m.group(4),
            mulga_tip="acik_ilga",
            tam_metin=m.group(0)[:200]
        ))

    # ─── Tek madde mülgası ──────────────────────────────────────────────
    for m in RE_TEK_MADDE_MULGA.finditer(text):
        kanun_no = m.group(1)
        # Çakışan tespiti atla (fıkra seviyesi zaten yakalandı)
        if any(t.hedef_kanun_no == kanun_no for t in tespitler):
            continue
        tespitler.append(MulgaTespiti(
            kaynak_kanun_no=kaynak_kanun_no,
            kaynak_rg_tarih=rg_tarih,
            kaynak_rg_sayi=rg_sayi,
            hedef_kanun_no=kanun_no,
            hedef_madde_no=m.group(3) or (
                f"gecici_{m.group(1)}" if m.group(1) else
                f"ek_{m.group(2)}" if m.group(2) else None
            ),
            mulga_tip="acik_ilga",
            tam_metin=m.group(0)[:200]
        ))

    # ─── Çoklu madde mülgası ────────────────────────────────────────────
    for m in RE_COKLU_MADDE_MULGA.finditer(text):
        kanun_no = m.group(1)
        madde_listesi = parse_madde_listesi(m.group(2))
        for madde_no in madde_listesi:
            tespitler.append(MulgaTespiti(
                kaynak_kanun_no=kaynak_kanun_no,
                kaynak_rg_tarih=rg_tarih,
                kaynak_rg_sayi=rg_sayi,
                hedef_kanun_no=kanun_no,
                hedef_madde_no=madde_no,
                mulga_tip="acik_ilga",
                tam_metin=m.group(0)[:200]
            ))

    # ─── Tüm kanun mülgası ──────────────────────────────────────────────
    for m in RE_KANUN_TAMAMEN_MULGA.finditer(text):
        tespitler.append(MulgaTespiti(
            kaynak_kanun_no=kaynak_kanun_no,
            kaynak_rg_tarih=rg_tarih,
            kaynak_rg_sayi=rg_sayi,
            hedef_kanun_no=m.group(1),
            hedef_madde_no=None,  # Tüm kanun
            mulga_tip="acik_ilga",
            tam_metin=m.group(0)[:200]
        ))

    return tespitler
```

### 1.5 Kanun Kısaltma Sözlüğü — Tam Liste

Resmî Gazete metinleri bazen kanun numarası yerine kısaltma kullanır.
Bu eşleme olmadan regex kanun numarasını bulamaz.

```python
KANUN_KISALTMA_MAP = {
    # Ceza Hukuku
    "TCK": "5237",
    "CMK": "5271",
    "CGTİK": "5275",
    "İnfaz Kanunu": "5275",

    # Medeni Hukuk
    "TMK": "4721",
    "TBK": "6098",
    "MK": "4721",

    # Ticaret Hukuku
    "TTK": "6102",
    "İK": "6102",  # İcra-İflas değil! Bağlama göre dikkat et
    "SerPK": "6362",  # Sermaye Piyasası Kanunu

    # İş Hukuku
    "İş Kanunu": "4857",
    "SSGSSK": "5510",
    "SGK Kanunu": "5510",
    "İşsizlik Sig. Kanunu": "4447",
    "Sendikalar Kanunu": "6356",
    "STSK": "6356",

    # İdare Hukuku
    "İYUK": "2577",
    "İdari Yargılama Usulü Kanunu": "2577",
    "AATUHK": "6183",
    "Amme Alacakları Kanunu": "6183",
    "İdare Kanunu": "3346",
    "KİK": "4734",
    "Kamu İhale Kanunu": "4734",

    # Anayasa ve Temel Kanunlar
    "Anayasa": "2709",
    "AY": "2709",
    "Avukatlık Kanunu": "1136",
    "HUMK": "1086",  # mülga
    "HMK": "6100",
    "IYUK": "2577",

    # Vergi
    "VUK": "213",
    "GVK": "193",
    "KVK": "5520",
    "KDV Kanunu": "3065",
    "KDVK": "3065",
    "ÖTV Kanunu": "4760",
    "Damga Vergisi Kanunu": "488",
    "DVK": "488",

    # Özel Kanunlar
    "KVKK": "6698",
    "Kişisel Verilerin Korunması Kanunu": "6698",
    "EPDK Kanunu": "4628",
    "Elektrik Piyasası Kanunu": "6446",
    "Bankacılık Kanunu": "5411",
    "BDDK Kanunu": "4389",  # mülga → 5411
    "SPK": "6362",
    "FinTech Kanunu": "7412",

    # Eski/Mülga Kanunlar (Tarihi kararlar için gerekli)
    "ETCK": "765",     # eski TCK — pek çok Yargıtay kararı hâlâ referans veriyor
    "EHCUK": "1412",   # eski HUMK
    "765 sayılı TCK": "765",
    "1086 sayılı HUMK": "1086",
}

def normalize_kanun_no(metin: str) -> Optional[str]:
    """Kanun adından veya kısaltmasından numara çıkar."""
    # Önce direkt numara var mı bak
    m = re.search(r"\b(\d{3,4})\s+sayılı\b", metin)
    if m:
        return m.group(1)
    # Kısaltma haritasında ara (büyük/küçük harf duyarsız)
    metin_upper = metin.upper()
    for kisaltma, no in KANUN_KISALTMA_MAP.items():
        if kisaltma.upper() in metin_upper:
            return no
    return None
```

### 1.6 Tespit Kalitesi — False Positive Filtreleme

Regex yanlış eşleşme üretebilir. Özellikle dikkat edilmesi gereken durumlar:

```python
FALSE_POSITIVE_PATTERNS = [
    # "Yürürlükten kaldırılmıştır" geçmişte yapılmış ama şu an anlatılıyor
    r"daha önce\s+yürürlükten\s+kaldırılmıştır",
    r"halihazırda\s+mülga\s+olan",

    # Madde içinde bir alt normu kaldıran ifade (kanun değil, alt norm)
    r"bu\s+(?:Yönetmelik|Tebliğ|Genelge)\s+kapsamında",

    # Referans amaçlı kullanım
    r"örneğin.*yürürlükten\s+kaldırılmıştır",
]

def is_false_positive_mulga(text_snippet: str) -> bool:
    for pattern in FALSE_POSITIVE_PATTERNS:
        if re.search(pattern, text_snippet, re.IGNORECASE):
            return True
    return False
```

---

## 2. TİP 2 — Değişiklik (Amendment) ve Versiyon Yönetimi

### 2.1 Neden Versiyonlama Zorunlu

Gerçek senaryo:

```
4857 sayılı İş Kanunu Madde 17 (Fesih Bildirimi Süreleri):

V1 (2003-06-10): "6 aydan az çalışmışsa 2 hafta"
V2 (2009-05-01): "6 aydan az çalışmışsa 2 hafta, ama kıdeme göre kademeli..."
V3 (2016-04-23): Anayasa Mahkemesi'nin iptalinden sonra yeniden düzenlendi

Yargıtay kararı 2007: V1'e dayandı → hâlâ "doğru" ama artık V2 var
Yargıtay kararı 2015: V2'ye dayandı → V3 geldikten sonra ne oldu?
Yargıtay kararı 2022: V3'e dayandı → güncel
```

Eğer sistemin Qdrant'ında sadece tek metin varsa, 2007 kararını destekleyen
içtihat araştırmasında hangi versiyona dayandığı belirsizleşir.

### 2.2 Değişiklik Tespit Kalıpları

```python
# DEĞİŞİKLİK KALIPLARI

# Kalıp A: Standart "şu şekilde değiştirilmiştir"
RE_DEGISIKLIK_A = re.compile(
    r"""
    (\d+)\s+sayılı\s+(?:\w+\s+){0,12}
    Kanun(?:un)?\s+
    (\d+)\s*(?:inci|nci|üncü|uncu)?\.\s+
    (?:maddesi(?:nin\s+(\d+)\s*(?:inci|nci|üncü|uncu)?\.\s+fıkrası)?)?\s+
    (?:aşağıdaki|şu)\s+şekilde\s+değiştirilmiştir\s*[:\.]?
    """,
    re.VERBOSE | re.IGNORECASE
)

# Kalıp B: "... maddesine aşağıdaki fıkra eklenmiştir"
RE_FIKRA_EKLEME = re.compile(
    r"""
    (\d+)\s+sayılı\s+(?:\w+\s+){0,12}
    Kanun(?:un)?\s+
    (\d+)\s*(?:inci|nci|üncü|uncu)?\.\s+
    maddesine\s+aşağıdaki\s+(?:fıkra|bent|cümle)\s+eklenmiştir
    """,
    re.VERBOSE | re.IGNORECASE
)

# Kalıp C: "... maddesinden sonra aşağıdaki madde eklenmiştir"
RE_MADDE_EKLEME = re.compile(
    r"""
    (\d+)\s+sayılı\s+(?:\w+\s+){0,12}
    Kanun(?:un)?\s+
    (\d+)\s*(?:inci|nci|üncü|uncu)?\.\s+
    maddesinden\s+sonra\s+(?:gelmek\s+üzere\s+)?
    aşağıdaki\s+madde(?:ler)?\s+eklenmiştir
    """,
    re.VERBOSE | re.IGNORECASE
)

# Kalıp D: "... ibaresi ... ibaresiyle değiştirilmiştir" (kelime değişikliği)
RE_IBARE_DEGISIKLIK = re.compile(
    r"""
    (\d+)\s+sayılı\s+(?:\w+\s+){0,12}
    Kanun(?:un)?\s+
    (\d+)\s*(?:inci|nci|üncü|uncu)?\.\s+
    maddesindeki?\s+
    "([^"]+)"\s+ibaresi\s+
    "([^"]+)"\s+(?:ibaresiyle|olarak)\s+değiştirilmiştir
    """,
    re.VERBOSE | re.IGNORECASE
)
```

### 2.3 Değişiklik Sonrası Yeni Metin Çıkarımı

```python
def extract_yeni_metin(rg_text: str, degisiklik_match) -> Optional[str]:
    """
    "aşağıdaki şekilde değiştirilmiştir:" ifadesinden sonra gelen
    yeni madde metnini çıkar.

    RG formatı genellikle:
    "... şekilde değiştirilmiştir:
    'MADDE X – Yeni metin burada yer alır.'"
    veya
    "... şekilde değiştirilmiştir.
    MADDE X – Yeni metin burada yer alır."
    """
    match_end = degisiklik_match.end()
    sonraki_metin = rg_text[match_end:match_end + 3000]

    # Tırnak içinde metin
    tirnak_match = re.search(
        r'["""\'](.*?)["""\']',
        sonraki_metin,
        re.DOTALL
    )
    if tirnak_match:
        return tirnak_match.group(1).strip()

    # Madde başlığıyla başlayan metin (büyük harf)
    madde_match = re.search(
        r"(MADDE\s+\d+\s*[–-]\s*.+?)(?=MADDE\s+\d+\s*[–-]|\Z)",
        sonraki_metin,
        re.DOTALL
    )
    if madde_match:
        return madde_match.group(1).strip()

    return None
```

### 2.4 Neo4j Versiyon Zinciri Şeması

```cypher
// ─── Node Tanımları ───────────────────────────────────────────────────────────

// Her fiziksel kanun maddesi versiyonu ayrı bir node
(:KanunMaddesi {
    id:              "5237_17_v1",       // kanun_madde_versiyon
    kanun_no:        "5237",
    madde_no:        "17",
    fikra_no:        null,               // madde bütünü için null
    bent:            null,
    versiyon:        1,
    effective_date:  date("2004-09-26"), // yürürlüğe giriş
    expiry_date:     date("2014-05-03"), // null = hâlâ geçerli
    durum:           "değiştirildi",     // yürürlükte | değiştirildi | mülga | iptal_edildi
    metin:           "...",              // tam madde metni
    rg_sayi:         "25611",
    rg_tarih:        date("2004-09-26")
})

// ─── İlişki Tanımları ─────────────────────────────────────────────────────────

// Versiyon zinciri
(:KanunMaddesi {id:"5237_17_v1"})
-[:DEGISTIRILDI_BY {
    rg_tarih:        date("2014-05-03"),
    rg_sayi:         "29000",
    degistiren_kanun: "6552",
    degisiklik_tipi: "tam_degisiklik"  // "tam" | "fikra_ekleme" | "ibare"
}]->
(:KanunMaddesi {id:"5237_17_v2"})

// Mülga ilişkisi
(:KanunMaddesi {id:"5237_17_v1"})
-[:MULGA_EDILDI_BY {
    rg_tarih: date("2004-09-26"),
    mulga_eden_kanun: "5237"
}]->
(:Kanun {no:"765"})  // 765 sayılı eski TCK

// Karar versiyona dayandı
(:YargitayKarari {id:"HGK-2007-1234"})
-[:DAYANIR {
    madde_no:           "17",
    birincil_dayanak:   true,
    versiyona_dayanak:  "5237_17_v1"  // hangi versiyona
}]->
(:KanunMaddesi {id:"5237_17_v1"})

// ─── Kritik Sorgular ──────────────────────────────────────────────────────────

// Belirli tarihte geçerli madde versiyonunu bul
MATCH (m:KanunMaddesi {kanun_no: "5237", madde_no: "17"})
WHERE m.effective_date <= date("2010-06-01")
  AND (m.expiry_date IS NULL OR m.expiry_date > date("2010-06-01"))
RETURN m

// Maddenin tüm versiyon geçmişi
MATCH (m:KanunMaddesi {kanun_no: "5237", madde_no: "17"})
OPTIONAL MATCH (m)-[:DEGISTIRILDI_BY*]->(sonraki:KanunMaddesi)
RETURN m, sonraki ORDER BY m.versiyon

// Değiştirilmiş bir maddeye dayanan kararlar
MATCH (k:YargitayKarari)-[:DAYANIR]->(m:KanunMaddesi)
      -[:DEGISTIRILDI_BY]->(yeni:KanunMaddesi)
WHERE k.tarih < yeni.effective_date  // karar değişiklikten önce
RETURN k.karar_no, k.tarih, m.id as eski_versiyon, yeni.effective_date
ORDER BY k.tarih DESC
```

### 2.5 mevzuat.gov.tr'den Konsolide Versiyon Çekimi

mevzuat.gov.tr'de her kanunun sağ sütununda "Değişiklik Geçmişi" bölümü var.
Bunu parse ederek versiyon zincirini otomatik oluşturabiliriz.

```python
async def fetch_degisiklik_gecmisi(kanun_no: str) -> list[dict]:
    """
    mevzuat.gov.tr'den değişiklik geçmişini çek.
    URL: https://mevzuat.gov.tr/mevzuat?MevzuatNo={no}&MevzuatTur=1
    """
    from curl_cffi import requests as cffi_requests
    from lxml import html
    import asyncio

    url = f"https://mevzuat.gov.tr/mevzuat?MevzuatNo={kanun_no}&MevzuatTur=1"

    session = cffi_requests.Session(impersonate="chrome120")
    # Rate limiting: mevzuat.gov.tr için 5 saniye bekle
    await asyncio.sleep(5)

    r = session.get(url, timeout=30)
    tree = html.fromstring(r.text)

    # Değişiklik tablosunu bul
    # mevzuat.gov.tr genellikle "degisiklik-tablosu" id'li bir div kullanıyor
    degisiklikler = []
    rows = tree.xpath('//table[contains(@class,"degisiklik")]//tr[position()>1]')

    for row in rows:
        cells = row.xpath(".//td")
        if len(cells) >= 3:
            degisiklikler.append({
                "degistiren_kanun_no": cells[0].text_content().strip(),
                "rg_tarih": cells[1].text_content().strip(),
                "rg_sayi": cells[2].text_content().strip(),
                "degisiklik_aciklama": cells[3].text_content().strip()
                    if len(cells) > 3 else ""
            })

    return degisiklikler


def build_versiyon_zinciri(kanun_no: str, degisiklikler: list) -> list[dict]:
    """
    Değişiklik listesinden versiyon zinciri oluştur.
    Her değişiklik bir yeni versiyon kaydı demek.
    """
    versiyonlar = []
    suanki_baslangic = None

    for i, degisiklik in enumerate(sorted(degisiklikler, key=lambda x: x["rg_tarih"])):
        versiyonlar.append({
            "kanun_no": kanun_no,
            "versiyon": i + 1,
            "effective_date": degisiklik["rg_tarih"],
            "expiry_date": degisiklikler[i + 1]["rg_tarih"]
                           if i + 1 < len(degisiklikler) else None,
            "degistiren_kanun": degisiklik["degistiren_kanun_no"],
            "rg_sayi": degisiklik["rg_sayi"],
        })

    return versiyonlar
```

---

## 3. TİP 3 — AYM İptali (En Nüanslı Problem)

### 3.1 AYM İptalinin 4 Farklı Formu

AYM kararlarında 4 farklı senaryo var, her birinin RAG sistemine etkisi farklı:

```
SENARYO A — Sıradan İptal (İleriye Yürür)
─────────────────────────────────────────
AYM: "X Kanunu Madde Y, Anayasa'ya aykırıdır, iptaline karar verildi."
Etki: Karar RG'de yayımlandığı gün veya erteleme süresi sonunda yürürlük biter.
Önceki mahkeme kararları: Değişmez.
RAG etkisi: Bu maddeye dayanan yeni içtihat üretilmemeli. Eski kararlar geçerliliğini
            korur ama artık "dayanaksız" not edilmeli.

SENARYO B — Ceza Lehine İptal (Geriye Yürür)
─────────────────────────────────────────────
AYM: TCK Madde Z iptal edildi + sanık lehine sonuç doğuruyor.
Etki: Anayasa md.153/3 → infaz aşamasındaki mahkumlar yeniden yargılama talep edebilir.
RAG etkisi: Bu maddeye dayanan mahkumiyet kararları ÇOK ÖZEL not gerektirir:
            "AYM lehe iptal etti, yeniden yargılama mümkün."

SENARYO C — Yürürlük Erteleme
──────────────────────────────
AYM: "İptal kararı, 9 ay sonra yürürlüğe girer."
Etki: TBMM 9 ay içinde yeni düzenleme yapmalı. Bu sürede mülga olmuyor.
RAG etkisi: "Anayasa'ya aykırı bulundu, erteleme süresi devam ediyor" notu ekle.

SENARYO D — Kısmı İptal
────────────────────────
AYM: "Madde 25'in 3. fıkrasının 'şu ibaresi' iptal edildi."
Etki: Maddenin geri kalanı yürürlükte. Sadece o ibare/bent/cümle iptal.
RAG etkisi: Madde bütünü değil, sadece iptal edilen kısım işaretlenmeli.
```

### 3.2 AYM Karar Yapısı

AYM kararlarının standart yapısı:

```
1. BAŞLIK
   Esas No, Karar No, Karar Tarihi

2. İNCELEME KONUSU
   "X sayılı Kanunun Y maddesi..."

3. İPTAL İSTEMİNİN GEREKÇESİ
   Başvuran kurumun argümanları

4. AYM'NİN DEĞERLENDİRMESİ
   Anayasal analiz

5. HÜKÜM  ← BU BÖLÜM PARSE EDİLMELİ
   "1. X Kanununun Y maddesinin Z fıkrasının ANAYASA'YA AYKIRI OLDUĞUNA
      ve İPTALİNE...
   2. İptal hükmünün, kararın Resmî Gazete'de yayımlanmasından başlayarak
      9 ay sonra yürürlüğe girmesine...
   3. Yargılama giderlerinin başvurucu üzerinde bırakılmasına..."
```

### 3.3 AYM Hüküm Paragrafı Parser

```python
import re
from dataclasses import dataclass, field
from typing import Optional, List
from datetime import date

@dataclass
class AYMIptalKarari:
    aym_karar_no: str           # "E.2023/45-K.2024/12"
    karar_tarih: str            # "2024-03-15"
    rg_tarih: Optional[str]     # RG'de yayımlanma tarihi
    rg_sayi: Optional[str]

    # İptal edilen normlar
    iptal_edilen: List[dict] = field(default_factory=list)
    # Her item: {"kanun_no", "madde_no", "fikra_no", "bent", "ibare", "kapsam"}

    # Yürürlük bilgisi
    yururluk_ertelendi: bool = False
    erteleme_sure_ay: Optional[int] = None  # kaç ay ertelendi
    yururluk_tarihi: Optional[str] = None   # hesaplanmış yürürlük tarihi

    # Ceza hukuku lehi etkisi
    ceza_lehe: bool = False

    # Kısmi iptal mi?
    kismi_iptal: bool = False
    iptal_edilen_ibare: Optional[str] = None  # sadece ibare iptali ise


# ─── AYM Hüküm Regex Kalıpları ────────────────────────────────────────────────

RE_AYM_IPTAL_NORM = re.compile(
    r"""
    (\d+)\s+sayılı\s+             # kanun no
    (?:\w+[\s\w]*?)?              # kanun adı (lazy)
    (?:Kanun(?:un)?|Kanunu[']?nun)\s+
    (\d+)[\.\s]*                  # madde no
    (?:inci|nci|üncü|uncu|ıncı)?\.\s*
    (?:
        maddesinin\s+(\d+)[\.\s]*(?:inci|nci|üncü|uncu)?\.?\s+
        fıkrasının\s+
        (?:([a-z])\s+bendinin\s+)?
        (?:"([^"]+)"\s+ibaresinin\s+)?  |   # kısmi ibare iptali
        maddesinin\s+                        # madde bütünü
    )
    (?:
        ANAYASA'YA\s+AYKIRI\s+OLDUĞUNA\s+
        (?:VE\s+)?İPTALİNE|
        iptaline\s+karar\s+verilmesine
    )
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_AYM_ERTELEME = re.compile(
    r"""
    [İi]ptal\s+(?:hükmünün|kararının)\s*[,;.]?\s*
    (?:bu\s+)?kararın\s+Resmî\s+Gazete'de\s+yayımlanmasından\s+
    (?:başlayarak\s+)?
    (\d+)\s+(ay|yıl|gün)\s+sonra\s+yürürlüğe\s+girmesine
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_AYM_CEZA_LEHE = re.compile(
    r"""
    (?:
        lehe\s+(?:sonuç\s+doğurduğu|hüküm\s+niteliğinde)|
        sanık\s+lehine|
        ceza\s+(?:hukuku\s+)?yönünden\s+lehe|
        (?:infaz|yargılama)\s+aşamasındaki
    )
    """,
    re.VERBOSE | re.IGNORECASE
)


def parse_aym_hukum_paragrafi(
    hukum_text: str,
    karar_no: str,
    karar_tarih: str,
    rg_tarih: Optional[str] = None,
    rg_sayi: Optional[str] = None
) -> AYMIptalKarari:
    """
    AYM kararının HÜKÜM bölümünü parse eder.
    Karar PDF'inden hüküm bölümü ayrıştırılarak bu fonksiyona verilmeli.
    """
    karar = AYMIptalKarari(
        aym_karar_no=karar_no,
        karar_tarih=karar_tarih,
        rg_tarih=rg_tarih,
        rg_sayi=rg_sayi
    )

    # İptal edilen normları bul
    for m in RE_AYM_IPTAL_NORM.finditer(hukum_text):
        ibare = m.group(5)  # Varsa kısmi ibare
        iptal_item = {
            "kanun_no":   m.group(1),
            "madde_no":   m.group(2),
            "fikra_no":   m.group(3),
            "bent":       m.group(4),
            "ibare":      ibare,
            "kapsam":     "ibare" if ibare else
                          "bent" if m.group(4) else
                          "fikra" if m.group(3) else
                          "madde"
        }
        karar.iptal_edilen.append(iptal_item)

        if ibare:
            karar.kismi_iptal = True
            karar.iptal_edilen_ibare = ibare

    # Yürürlük ertelemesi
    ert_match = RE_AYM_ERTELEME.search(hukum_text)
    if ert_match:
        karar.yururluk_ertelendi = True
        sure = int(ert_match.group(1))
        birim = ert_match.group(2)

        if rg_tarih:
            from dateutil.relativedelta import relativedelta
            rg_dt = date.fromisoformat(rg_tarih)
            if birim == "ay":
                yururluk_dt = rg_dt + relativedelta(months=sure)
            elif birim == "yıl":
                yururluk_dt = rg_dt + relativedelta(years=sure)
            else:  # gün
                from datetime import timedelta
                yururluk_dt = rg_dt + timedelta(days=sure)
            karar.yururluk_tarihi = yururluk_dt.isoformat()
            karar.erteleme_sure_ay = sure if birim == "ay" else sure * 12

    # Ceza lehine kontrol
    if RE_AYM_CEZA_LEHE.search(hukum_text):
        karar.ceza_lehe = True

    return karar
```

### 3.4 AYM İptali Neo4j Entegrasyonu

```cypher
// AYM iptal kararı node'u
(:AYMKarari {
    id:                   "E.2023/45-K.2024/12",
    karar_turu:           "norm_denetimi",  // "norm_denetimi" | "bireysel_basvuru"
    tarih:                date("2024-03-15"),
    rg_tarih:             date("2024-04-01"),
    rg_sayi:              "32500",
    yururluk_ertelendi:   false,
    yururluk_tarihi:      date("2024-04-01"),  // erteleme yoksa rg_tarih ile aynı
    ceza_lehe:            false,
    kismi_iptal:          false
})

// İptal ilişkisi — kapsam bazlı
(:AYMKarari {id: "E.2023/45-K.2024/12"})
-[:IPTAL_ETTI {
    kapsam:             "fikra",   // "madde"|"fikra"|"bent"|"ibare"|"cumle"
    madde_no:           "314",
    fikra_no:           "2",
    bent:               null,
    iptal_edilen_ibare: null,
    geriye_donuk:       false,     // erteleme yoksa false
    ceza_lehe:          false,
    yururluk_tarihi:    date("2024-04-01")
}]->
(:KanunMaddesi {id: "5237_314_2_v1"})

// ─── Gece Bekçisi Sorgusu: Bu iptalden etkilenen tüm kararlar ────────────────

MATCH (aym:AYMKarari {id: "E.2023/45-K.2024/12"})
-[rel:IPTAL_ETTI]->(m:KanunMaddesi)
<-[dayanak:DAYANIR]-(k:YargitayKarari)
WHERE k.tarih < aym.yururluk_tarihi   // iptal öncesi verilmiş kararlar
RETURN
    k.karar_no,
    k.tarih,
    k.daire,
    dayanak.birincil_dayanak,
    aym.ceza_lehe,
    aym.yururluk_tarihi,
    CASE
        WHEN dayanak.birincil_dayanak AND aym.ceza_lehe
            THEN "yeniden_yargilama_mumkun"
        WHEN dayanak.birincil_dayanak
            THEN "mulga_riskli_yuksek"
        ELSE
            "mulga_riskli_dusuk"
    END AS risk_seviyesi
ORDER BY risk_seviyesi, k.tarih DESC
```

### 3.5 Erteleme Döneminde Ne Yapılır

```python
def get_norm_status_at_date(norm_id: str, sorgu_tarihi: str, graph_client) -> dict:
    """
    Belirli bir tarihte bir normun durumunu döndür.
    Erteleme dönemini de dikkate alır.
    """
    result = graph_client.query("""
        MATCH (m:KanunMaddesi {id: $norm_id})
        OPTIONAL MATCH (aym:AYMKarari)-[rel:IPTAL_ETTI]->(m)
        RETURN
            m.durum,
            m.effective_date,
            m.expiry_date,
            aym.rg_tarih AS iptal_rg_tarihi,
            aym.yururluk_tarihi AS iptal_yururluk_tarihi,
            aym.ceza_lehe,
            rel.kapsam AS iptal_kapsam
    """, norm_id=norm_id)

    if not result:
        return {"durum": "bulunamadi"}

    row = result[0]
    sorgu_dt = date.fromisoformat(sorgu_tarihi)

    # Erteleme durumu kontrol
    if row["iptal_yururluk_tarihi"]:
        iptal_dt = date.fromisoformat(row["iptal_yururluk_tarihi"])
        iptal_rg_dt = date.fromisoformat(row["iptal_rg_tarihi"])

        if sorgu_dt < iptal_rg_dt:
            # İptal kararı henüz yayımlanmamış
            return {"durum": "yürürlükte", "not": None}

        elif iptal_rg_dt <= sorgu_dt < iptal_dt:
            # Erteleme döneminde: iptal kararı var ama hâlâ yürürlükte
            return {
                "durum": "erteleme_doneminde",
                "not": f"AYM iptali {row['iptal_rg_tarihi']} tarihinde yayımlandı, "
                       f"{row['iptal_yururluk_tarihi']} tarihinde yürürlüğe girecek.",
                "uyari_seviyesi": "orta"
            }
        else:
            # İptal yürürlüğe girdi
            return {
                "durum": "iptal_edildi",
                "not": f"AYM tarafından {row['iptal_yururluk_tarihi']} itibarıyla iptal edildi.",
                "ceza_lehe": row["ceza_lehe"],
                "uyari_seviyesi": "yüksek"
            }

    return {"durum": row["m.durum"] or "yürürlükte"}
```

---

## 4. TİP 4 — Örtülü İlga (Implicit Repeal) — Neden Otomasyona Bırakmamalısın

### 4.1 Teorik Tanım ve Neden Zor

Örtülü ilgada hiçbir yerde "yürürlükten kaldırılmıştır" yazmaz.
Sonraki kanun öncekiyle çatışır ve hukuk teorisine göre
*"lex posterior derogat legi priori"* (sonraki kanun öncekini ilga eder)
ilkesi gereği önceki geçersiz hale gelir.

**Gerçek örnek:**
```
1086 sayılı HUMK (1927): Tanıklıktan çekinme hakkı — Madde 245
6100 sayılı HMK (2011) : Tanıklıktan çekinme — Madde 248

HMK, HUMK'u tamamen yürürlükten kaldırdığını tek bir maddede açıkça söylüyor.
Ama her madde için tek tek "HUMK Madde X mülgadır" yazmadı.
Bu durumda "HUMK Madde 245 mülga" tespiti açık ilga regex'iyle değil,
"HMK tüm HUMK'u kaldırdı" mantığıyla yapılıyor.
```

**Daha zor örnek:**
```
5846 sayılı Fikir ve Sanat Eserleri Kanunu Madde 71
7279 sayılı Kanun, bu maddeyi değiştirmedi ama benzer bir koruma mekanizması
getirdi. Madde teknik olarak hâlâ yürürlükte ama pratikte uygulama değişti.
Örtülü ilga mı? Hukuk doktrininde tartışmalı.
```

Makine bu tartışmayı çözemez.

### 4.2 Pratik Çözüm — mevzuat.gov.tr'yi Zemin Doğrusu Kabul Et

mevzuat.gov.tr'deki Hukuk İşleri Genel Müdürlüğü ekibi örtülü ilgaları
zaten çözüyor ve konsolide metni güncel tutuyor. Bu çalışmayı tekrar etme.

```python
def get_mulga_status_from_mevzuat_gov(kanun_no: str, madde_no: str) -> dict:
    """
    mevzuat.gov.tr'den maddenin durumunu çek.
    Site "Mülga" veya "Yürürlükte" etiketini gösteriyor.
    Bu fonksiyon ETL'de bir kere çalışır, sonucu cache'e alır.
    """
    from curl_cffi import requests as cffi_requests
    from lxml import html
    import time

    # Her kanun için URL formatı
    url = f"https://mevzuat.gov.tr/mevzuat?MevzuatNo={kanun_no}&MevzuatTur=1"

    session = cffi_requests.Session(impersonate="chrome120")
    time.sleep(5)  # rate limit

    r = session.get(url, timeout=30)
    tree = html.fromstring(r.text)

    # mevzuat.gov.tr madde listesini genellikle tablo veya div içinde sunar
    # "mülga" veya "yürürlükte" gibi bir durum badge'i var
    durum_badges = tree.xpath(
        f'//span[contains(@class,"madde-durum") and contains(text(),"Mülga")]'
        f' | //td[contains(@class,"durum") and contains(text(),"Mülga")]'
    )

    if durum_badges:
        return {"durum": "mülga", "kaynak": "mevzuat_gov_tr"}
    else:
        return {"durum": "yürürlükte", "kaynak": "mevzuat_gov_tr"}
```

**Önemli not:** mevzuat.gov.tr scraping rate limit kısıtlıdır.
Bu kontrolü her ETL çalışmasında değil, aylık toplu doğrulama sürecinde yap.
Sonuçları PostgreSQL'de cache'le.

### 4.3 İnsan Gözden Geçirme Kuyrukları

Makinenin çözemediği durumlar için insan gözden geçirme kuyruğu:

```python
ONERILEN_INSAN_KONTROLU = [
    # 1. Aynı konuyu düzenleyen iki kanun aynı döneme ait
    "iki_kanun_cakisma",

    # 2. Eski kanun "kısmen" uygulanmaya devam ediyor
    "kismi_uygulama",

    # 3. Danıştay "bu hüküm artık uygulanamaz" dedi ama kanun hâlâ yürürlükte
    "danistay_uygulanamazlik",

    # 4. Akademik yorum "örtülü ilga" diyor
    "doktrin_tartismali",
]

def flag_for_human_review(kanun_no: str, madde_no: str, sebep: str):
    """
    Otomasyonun karar veremediği durumları
    review_queue.jsonl'a ekle (mevcut ETL mekanizması kullanılıyor).
    """
    import json
    from datetime import datetime

    entry = {
        "timestamp": datetime.now().isoformat(),
        "tip": "ortulu_ilga_suphesi",
        "kanun_no": kanun_no,
        "madde_no": madde_no,
        "sebep": sebep,
        "aksiyon": "insan_dogrulamasi_gerekli"
    }

    with open("logs/review_queue.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
```

---

## 5. TİP 5 — İçtihat Değişikliği (Overruling)

### 5.1 Türk Hukukunda İçtihat Bağlayıcılık Hiyerarşisi

```
KATMAN 1 — MUTLAKA ÜSTE TAŞI (kesin üstünlük)
┌─────────────────────────────────────────────────────┐
│ AYM Bireysel Başvuru İhlal Kararı                   │
│ → Konu olan hak konusunda tüm mahkemeleri etkiler   │
│ → "Yeniden yargılama" zorunluluğu doğurabilir       │
├─────────────────────────────────────────────────────┤
│ Yargıtay İçtihadı Birleştirme Kurulu (İBK)          │
│ → Tüm Yargıtay dairelerini ve alt mahkemeleri bağlar│
│ → Resmi Gazete'de yayımlanır                        │
├─────────────────────────────────────────────────────┤
│ Danıştay İçtihadı Birleştirme Kurulu                │
│ → İdare mahkemelerini bağlar                        │
└─────────────────────────────────────────────────────┘

KATMAN 2 — GÜÇLÜ YÖNLENDIRME (daire kararlarını yönlendirir)
┌─────────────────────────────────────────────────────┐
│ Yargıtay Hukuk Genel Kurulu (HGK)                  │
│ → İlgili hukuk dairelerini yönlendirir              │
├─────────────────────────────────────────────────────┤
│ Yargıtay Ceza Genel Kurulu (CGK)                   │
│ → Ceza dairelerini yönlendirir                      │
└─────────────────────────────────────────────────────┘

KATMAN 3 — EMSAL (bağlayıcı değil, yönlendirici)
┌─────────────────────────────────────────────────────┐
│ Yargıtay Daire Kararı                               │
│ → Alt mahkemeler için referans, bağlayıcı değil    │
├─────────────────────────────────────────────────────┤
│ BAM / BIM (Bölge Adliye/İdare Mahkemesi)            │
│ → Bölge kapsamında yönlendirici                     │
└─────────────────────────────────────────────────────┘
```

### 5.2 İçtihat Değişikliği Sinyal Tespiti

```python
# ─── Kararın kendisinde içtihat değişikliği ilan ettiği metinler ─────────────

ICTIHAT_DEGISIM_SINYALLERI = {

    # GÜÇLÜ SİNYALLER — içtihat kesinlikle değişti
    "guclu": [
        r"yerleşik\s+içtihadımızdan?\s+(?:dönülmesine|vazgeçilmesine|ayrılınmasına)",
        r"önceki\s+(?:kararlarımızdan?|içtihadımızdan?)\s+(?:ayrılınmasına|dönülmesine)",
        r"içtihat\s+değişikliği(?:ne)?\s+(?:gidilmesine|karar\s+verilmesine)",
        r"(?:eski|önceki)\s+görüşümüzü?\s+(?:terk|değiştir|bırak)",
        r"İÇTİHADI\s+BİRLEŞTİRME\s+KARARI\s+GEREĞİNCE",
    ],

    # ORTA SİNYALLER — muhtemelen değişti, kontrol et
    "orta": [
        r"bu\s+(?:daire|kurul)\s+görüşünden\s+(?:ayrılmak\s+gerekmektedir|dönülmesi\s+uygun)",
        r"yeniden\s+(?:değerlendirme|inceleme)\s+(?:yapılmasına|gerek\s+görülmüştür)",
        r"(?:güncel|yeni)\s+yaklaşım\s+(?:doğrultusunda|çerçevesinde)",
        r"AYM(?:'nin)?\s+(?:kararı|içtihadı)\s+(?:ışığında|doğrultusunda)",
        r"AİHM(?:'nin)?\s+(?:kararı|içtihadı)\s+(?:ışığında|gereğince)",
    ],

    # ZAYIF SİNYALLER — dikkat, ama kesin değil
    "zayif": [
        r"farklı\s+bir\s+(?:değerlendirme|yaklaşım)",
        r"bu\s+görüşe\s+katılmak\s+(?:mümkün\s+değildir|güçtür)",
    ]
}

def detect_ictihat_degisimi(karar_text: str) -> dict:
    """
    Karar metni içinde içtihat değişikliği sinyali arar.
    Returns: {"degisim_var": bool, "seviye": str, "eslesme": str}
    """
    for seviye, pattern_list in ICTIHAT_DEGISIM_SINYALLERI.items():
        for pattern in pattern_list:
            m = re.search(pattern, karar_text, re.IGNORECASE)
            if m:
                return {
                    "degisim_var": True,
                    "seviye": seviye,
                    "eslesme": m.group(0),
                    "konum": m.start()
                }

    return {"degisim_var": False, "seviye": None, "eslesme": None}
```

### 5.3 İBK Tespiti ve Yayınlanma Takibi

İBK kararları Resmî Gazete'de yayımlanır. Gece Bekçisi bu kararları yakalamalı.

```python
RE_IBK = re.compile(
    r"""
    (?:
        Yargıtay\s+İçtihadı\s+Birleştirme\s+(?:Büyük\s+Genel\s+)?Kurulu\s+|
        YARGITAY\s+İÇTİHADI\s+BİRLEŞTİRME\s+KARARI\s+|
        İBK
    )
    [–\-]?\s*
    (\d{4}/\d+)\s*  # karar no
    """,
    re.VERBOSE | re.IGNORECASE
)

def parse_ibk_from_rg(rg_text: str, rg_tarih: str, rg_sayi: str) -> list[dict]:
    """
    RG metninde İBK kararı var mı?
    İBK kararları genellikle RG'de tam metin yayımlanır.
    """
    ibk_kararlar = []

    for m in RE_IBK.finditer(rg_text):
        # İBK kararının tam metnini çıkar (başlangıçtan sonraki madde başlığına kadar)
        baslangic = m.start()
        bitis = baslangic + 10000  # max 10KB
        ibk_metni = rg_text[baslangic:bitis]

        # Kapsam: hangi hukuki soruyu çözüyor?
        kapsam_match = re.search(
            r"(?:ÖZET|KONU|UYUŞMAZLIK KONUSU)\s*[:\n]\s*(.+?)(?:\n\n|\Z)",
            ibk_metni,
            re.DOTALL
        )

        ibk_kararlar.append({
            "ibk_no": m.group(1),
            "rg_tarih": rg_tarih,
            "rg_sayi": rg_sayi,
            "kapsam_ozeti": kapsam_match.group(1).strip()[:500] if kapsam_match else "",
            "tam_metin": ibk_metni[:5000]
        })

    return ibk_kararlar
```

### 5.4 İçtihat Çelişki Tespiti — Semantik Katman

Aynı hukuki soruya farklı cevap veren kararları tespit etmek için
sadece regex yetmez. LLM tabanlı bir kontrol gerekir.

```python
def detect_ictihat_cakismasi(yeni_karar: dict, eski_kararlar: list) -> list:
    """
    Yeni karar ile eski kararlar arasında içtihat çelişkisi var mı?
    Bu fonksiyon LLM çağrısı yapar — RAG pipeline dışında, toplu çalışır.
    """
    cakisanlar = []

    # Önce aynı kanun maddesine dayanan kararları filtrele
    ilgili_eski = [
        k for k in eski_kararlar
        if any(
            d["madde_no"] in [d2["madde_no"] for d2 in yeni_karar.get("dayanaklari", [])]
            for d in k.get("dayanaklari", [])
        )
    ]

    if not ilgili_eski:
        return []

    # LLM ile semantik çelişki kontrolü
    prompt = f"""
    Aşağıdaki iki Yargıtay kararının sonuçları birbiriyle çelişiyor mu?

    YENİ KARAR ({yeni_karar['karar_no']}):
    {yeni_karar['ozet'][:500]}

    ESKİ KARAR ({ilgili_eski[0]['karar_no']}):
    {ilgili_eski[0]['ozet'][:500]}

    Sadece "EVET" veya "HAYIR" ve kısa gerekçe yaz.
    """

    # LLM çağrısı (implementasyon detayı ayrı)
    # response = llm_client.complete(prompt)
    # if "EVET" in response: cakisanlar.append(...)

    return cakisanlar
```

---

## 6. TİP 6 — Süre Dolumu (Geçici Maddeler ve Pilot Uygulamalar)

### 6.1 Geçici Madde Formları

```
GEÇİCİ MADDE 1 – Bu Kanun kapsamındaki mükellefler, 31.12.2025 tarihine
kadar elektronik deftere geçmekle yükümlüdür.

GEÇİCİ MADDE 3 – Bu Kanunun yürürlüğe girmesinden itibaren 2 yıl süreyle,
küçük ve orta büyüklükteki işletmelere vergi muafiyeti uygulanır.

GEÇİCİ MADDE 7 – (EK: 15/7/2016 – KHK-667/4 md.) Bu maddenin yürürlüğe
girmesinden itibaren 3 ay içinde ihraç edilenlerin kadro ve görev...
```

### 6.2 Süre Hesaplama Servisi

```python
import re
from datetime import date, timedelta
from dateutil.relativedelta import relativedelta
from typing import Optional, Tuple

# ─── Geçici Madde Tespiti ─────────────────────────────────────────────────────

RE_GECICI_MADDE_BASLIK = re.compile(
    r"GEÇİCİ\s+MADDE\s+(\d+)\s*[–\-]",
    re.IGNORECASE
)

RE_MUTLAK_SURE = re.compile(
    r"""
    (\d{1,2})[./](\d{1,2})[./](\d{4})\s+tarihine\s+kadar|  # DD.MM.YYYY tarihine kadar
    (\d{4})\s+yılı\s+(?:sonuna|başına)\s+kadar              # YYYY yılı sonuna kadar
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_ROLATIF_SURE = re.compile(
    r"""
    (?:
        bu\s+(?:Kanunun?|maddenin?|düzenlemenin?)\s+
        (?:yürürlüğe\s+girmesinden|yayımlanmasından)\s+
        (?:itibaren\s+)?
    )
    (\d+)\s+(yıl|ay|gün)\s+
    (?:süre(?:yle|siyle|sinde)?|boyunca)
    """,
    re.VERBOSE | re.IGNORECASE
)

def parse_gecici_madde_suresi(
    madde_text: str,
    effective_date: str
) -> Tuple[Optional[str], str]:
    """
    Geçici madde metninden bitiş tarihini hesapla.
    Returns: (expiry_date_iso, kaynak_tipi)
    """
    # Mutlak tarih
    m = RE_MUTLAK_SURE.search(madde_text)
    if m:
        if m.group(1):  # DD.MM.YYYY formatı
            gun, ay, yil = int(m.group(1)), int(m.group(2)), int(m.group(3))
            expiry = date(yil, ay, gun)
        elif m.group(4):  # YYYY yılı sonu
            expiry = date(int(m.group(4)), 12, 31)
        return expiry.isoformat(), "mutlak_tarih"

    # Rölatif süre
    m = RE_ROLATIF_SURE.search(madde_text)
    if m:
        miktar = int(m.group(1))
        birim  = m.group(2)
        baslangic = date.fromisoformat(effective_date)

        if birim == "yıl":
            expiry = baslangic + relativedelta(years=miktar)
        elif birim == "ay":
            expiry = baslangic + relativedelta(months=miktar)
        else:  # gün
            expiry = baslangic + timedelta(days=miktar)

        return expiry.isoformat(), "rolatif_sure"

    return None, "belirsiz"  # insan kontrolü gerekli


def check_gecici_madde_durumu(
    expiry_date: Optional[str],
    sorgu_tarihi: Optional[str] = None
) -> str:
    """
    Geçici maddenin bugün veya belirli bir tarihte durumunu kontrol et.
    """
    if expiry_date is None:
        return "belirsiz_sure"

    kontrol_tarihi = date.fromisoformat(sorgu_tarihi or date.today().isoformat())
    bitis = date.fromisoformat(expiry_date)

    if kontrol_tarihi > bitis:
        return "süresi_doldu"
    elif (bitis - kontrol_tarihi).days <= 30:
        return "süre_dolmak_uzere"  # uyarı gönder
    else:
        return "yürürlükte"
```

---

## 7. Tüm Sistemi Birleştiren Veri Modeli

### 7.1 Qdrant Chunk Metadata Şeması (Tam)

Mevcut ETL pipeline'ındaki metadata yapısı genişletilmeli:

```python
# Mevcut (etl_pipeline_script.py'deki yapı) ← GENİŞLETİLİYOR
{
    "chunk_id":       "kanun_5237_mad17_v2_0001",
    "text":           "Madde 17 – Bildirim süreleri...",
    "hash":           "md5_hash",
    "metadata": {

        # ── Mevcut Alanlar (değişmiyor) ──────────────────────────────
        "doc_type":       "mevzuat",
        "issuer":         "TBMM",
        "title":          "5237 sayılı Türk Ceza Kanunu Madde 17",
        "date":           "2004-09-26",
        "date_source":    "text_labeled",
        "is_date_reliable": True,
        "source_path":    "kanunlar/5237_tck.pdf",
        "chunk_position": "5/120",
        "char_count":     850,
        "token_count":    210,

        # ── YENİ: Norm Kimliği ────────────────────────────────────────
        "norm_id":        "5237_17_2",     # kanun_madde_fıkra (yoksa null)
        "kanun_no":       "5237",
        "madde_no":       "17",
        "fikra_no":       "2",              # null: madde bütünü
        "bent":           None,
        "norm_turu":      "kanun_maddesi",
        # "kanun_maddesi" | "gecici_madde" | "ek_madde" |
        # "yonetmelik_maddesi" | "teblig" | "kanun_butunu"

        # ── YENİ: Temporal Geçerlilik ─────────────────────────────────
        "effective_date": "2004-09-26",    # yürürlüğe giriş (ISO 8601)
        "expiry_date":    None,            # null = hâlâ geçerli
        "versiyon":       2,               # kaçıncı versiyon

        # ── YENİ: Durum ──────────────────────────────────────────────
        "durum": "yürürlükte",
        # "yürürlükte" | "mülga" | "değiştirildi" | "iptal_edildi" |
        # "erteleme_doneminde" | "süresi_doldu" | "askıya_alındı"

        "durum_kaynak_kanun": None,        # mülga eden kanun no
        "durum_kaynak_rg":    None,        # mülga eden RG sayısı
        "durum_guncelleme":   None,        # son durum değişikliği tarihi

        # ── YENİ: Güven Skoru ─────────────────────────────────────────
        "mulga_skoru":    1.0,             # 0.0 = geçersiz, 1.0 = geçerli
        "uyarilar":       [],              # boş liste = uyarı yok

        # ── YENİ: Kaynak Zenginleştirme ───────────────────────────────
        "rg_sayi":        "25611",
        "rg_tarih":       "2004-09-26",
        "kaysis_kurum_id": None,           # varsa KAYSİS kurumu
        "detsis_kurum_id": None,           # varsa DETSİS kurumu
    }
}
```

### 7.2 Mevcut ETL'e Entegrasyon

`etl_pipeline_script.py`'ye eklenmesi gereken minimum değişiklik:

```python
# etl_pipeline_script.py içinde — mevcut metadata oluşturma fonksiyonuna ekle

def build_mevzuat_metadata_extended(
    chunk: dict,
    rg_text: str,
    kanun_no: str,
    madde_no: Optional[str],
    rg_tarih: str,
    rg_sayi: str
) -> dict:
    """
    Mevcut metadata dict'ini temporal ve durum alanlarıyla zenginleştir.
    Mevcut fonksiyonu değiştirme — wrapper olarak çalıştır.
    """
    # Mevcut metadata al
    base_meta = chunk["metadata"]

    # Geçici madde kontrolü
    is_gecici = bool(RE_GECICI_MADDE_BASLIK.search(chunk["text"]))
    norm_turu  = "gecici_madde" if is_gecici else "kanun_maddesi"

    # Süre hesapla (geçici madde ise)
    expiry_date = None
    if is_gecici:
        expiry_date, _ = parse_gecici_madde_suresi(
            chunk["text"], rg_tarih
        )

    # mevzuat.gov.tr durum kontrolü (günlük değil, haftalık/aylık çalıştır)
    # durum = get_mulga_status_from_mevzuat_gov(kanun_no, madde_no)["durum"]
    # Şimdilik varsayılan:
    durum = "yürürlükte"

    return {
        **base_meta,
        "norm_id":          f"{kanun_no}_{madde_no}" if madde_no else kanun_no,
        "kanun_no":         kanun_no,
        "madde_no":         madde_no,
        "fikra_no":         None,
        "norm_turu":        norm_turu,
        "effective_date":   rg_tarih,
        "expiry_date":      expiry_date,
        "versiyon":         1,               # sonraki ETL güncelleyecek
        "durum":            durum,
        "durum_kaynak_kanun": None,
        "durum_kaynak_rg":  None,
        "durum_guncelleme": None,
        "mulga_skoru":      1.0,
        "uyarilar":         [],
        "rg_sayi":          rg_sayi,
        "rg_tarih":         rg_tarih,
    }
```

---

## 8. Neo4j Tam Graph Şeması

### 8.1 Tüm Node Tipleri

```cypher
// ─── MEVZUAT KATMANI ───────────────────────────────────────────────────────────

(:Kanun {
    no, ad, tur,         // "5237", "Türk Ceza Kanunu", "kanun"
    rg_tarih, rg_sayi,   // yayım bilgisi
    durum,               // "yürürlükte" | "mülga"
    yururlukte_baslangic, yururlukte_bitis
})

(:KanunMaddesi {
    id,                  // "5237_314_2_v1" — benzersiz
    kanun_no, madde_no, fikra_no, bent,
    versiyon,            // 1, 2, 3...
    effective_date, expiry_date,
    durum,
    metin,               // tam madde metni (kısa ise)
    rg_sayi, rg_tarih
})

(:ResmîGazete {
    sayi, tarih,
    tur              // "asil" | "mukerrer" | "ilave"
})

// ─── KARAR KATMANI ─────────────────────────────────────────────────────────────

(:YargitayKarari {
    id,                  // "Y-9HD-2021-12345"
    karar_no, esas_no,
    tarih,
    daire,               // "9. HD", "HGK", "CGK"
    karar_turu,          // "daire" | "hgk" | "cgk" | "ibk"
    durum,               // "geçerli" | "mulga_riskli" | "geçersiz"
    mulga_skoru,
    ozet                 // kısa özet (LLM tarafından üretilecek)
})

(:DanistayKarari {
    id, karar_no, esas_no, tarih,
    daire,
    durum, mulga_skoru
})

(:AYMKarari {
    id,                  // "E.2023/45-K.2024/12"
    karar_turu,          // "norm_denetimi" | "bireysel_basvuru"
    tarih, rg_tarih, rg_sayi,
    yururluk_ertelendi, yururluk_tarihi,
    ceza_lehe, kismi_iptal
})

(:IBKKarari {
    id, karar_no,
    tarih, rg_tarih, rg_sayi,
    hukuki_konu,         // hangi hukuki soruyu çözüyor
    ozet
})

// ─── KURUM KATMANI ─────────────────────────────────────────────────────────────

(:Kurum {
    id, ad, tur,
    kaysis_id, detsis_id,
    ust_kurum_id
})
```

### 8.2 Tüm İlişki Tipleri

```cypher
// MEVZUAT İLİŞKİLERİ
(:Kanun)-[:ICERIYOR]->(:KanunMaddesi)
(:KanunMaddesi)-[:DEGISTIRILDI_BY {rg_tarih, rg_sayi, degistiren_kanun, degisiklik_tipi}]->(:KanunMaddesi)
(:KanunMaddesi)-[:MULGA_EDILDI_BY {rg_tarih, rg_sayi}]->(:Kanun)
(:Kanun)-[:YAYIMLANDI {sayi, tarih}]->(:ResmîGazete)

// KARAR → NORM İLİŞKİLERİ
(:YargitayKarari)-[:DAYANIR {
    madde_no, fikra_no, bent,
    birincil_dayanak: bool,   // ana hukuki dayanak mı?
    atif_turu: "yorum"|"uygulama"|"reddeden"
}]->(:KanunMaddesi)

// İPTAL / BAĞLAYICILIK İLİŞKİLERİ
(:AYMKarari)-[:IPTAL_ETTI {kapsam, geriye_donuk, ceza_lehe, yururluk_tarihi}]->(:KanunMaddesi)
(:IBKKarari)-[:BAGLAR {hukuki_konu}]->(:YargitayKarari)
(:IBKKarari)-[:ÇÖZER {hukuki_konu}]->(:IBKKarari)  // çelişen IBK varsa

// İÇTİHAT İLİŞKİLERİ
(:YargitayKarari)-[:DESTEKLER {similarity_score: float}]->(:YargitayKarari)
(:YargitayKarari)-[:ZITLASIR {aciklama}]->(:YargitayKarari)
(:HGKKarari)-[:YONLENDIRIR]->(:YargitayDaireKarari)

// KURUM İLİŞKİLERİ
(:Kurum)-[:BAGLIDIR {yasal_dayanak: kanun_no}]->(:Kurum)
(:Kurum)-[:CIKARDI]->(:Kanun)
```

---

## 9. Gece Bekçisi — Adım Adım Tam Uygulama

### 9.1 Tam Akış Şeması

```
GECE BEKÇİSİ — Her Gece 00:01
═══════════════════════════════════════════════════════════════

ADIM 1: Resmî Gazete İndirme
────────────────────────────
fetch_resmi_gazete(bugun) → rg_docs[]
  ↓ 404 gelirse → "Tatil günü, çıkılıyor" log + EXIT
  ↓ 200 gelirse → devam

ADIM 2: RG İçerik Tespiti
───────────────────────────
Her rg_doc için:
  a) parse_mulga_from_rg_text()   → MulgaTespiti[]
  b) parse_aym_karar()            → AYMIptalKarari[]  (RG'de AYM kararı var mı?)
  c) parse_ibk_from_rg()          → IBKKarari[]
  d) detect_gecici_madde()        → GeciciMadde[]
  e) detect_yeni_kanun()          → YeniKanun[]  (normalde ETL'e bırak)

ADIM 3: Neo4j Güncellemeleri (Transaction içinde)
──────────────────────────────────────────────────
  a) Mülga normları güncelle: durum → "mülga", expiry_date → bugün
  b) Değiştirilmiş normlar: yeni versiyon node'u ekle, eski'ye [:DEGISTIRILDI_BY]
  c) AYM iptalleri: [:IPTAL_ETTI] ilişkisi ekle
  d) İBK kararları: [:BAGLAR] ilişkisi ekle

ADIM 4: Qdrant Payload Güncellemeleri
──────────────────────────────────────
  Etkilenen norm_id'leri bul → set_payload() çağrısı
  Güncellenen alanlar: durum, expiry_date, durum_kaynak_rg

ADIM 5: Etkilenen Kararları Re-Skorla
──────────────────────────────────────
  Neo4j'dan: "mülga olan normlara dayanan tüm kararlar"
  → hesapla_mulga_skoru() çalıştır
  → Qdrant'ta mulga_skoru güncelle

ADIM 6: Uyarı Üretimi
──────────────────────
  Bu gün kaç norm etkilendi?
  Hangi kararların skoru düştü?
  → Log'a yaz
  → İleride: avukat bildirim sistemi

ADIM 7: Kalite Raporu
──────────────────────
  Toplam işlenen RG dokümanı, tespit edilen değişiklik sayısı,
  güncellenen norm sayısı, re-skorlanan karar sayısı.
```

### 9.2 Tam Gece Bekçisi Kodu

```python
import asyncio
import logging
from datetime import date
from typing import Optional
from neo4j import AsyncGraphDatabase
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import PointIdsList

logger = logging.getLogger("gece_bekcisi")

class GeceBekcisi:
    """
    Her gece çalışan ve hukuki normlardaki değişiklikleri
    Neo4j + Qdrant'a yansıtan servis.
    """

    def __init__(
        self,
        neo4j_uri: str,
        neo4j_user: str,
        neo4j_pass: str,
        qdrant_url: str,
        qdrant_collection: str = "mevzuat"
    ):
        self.neo4j = AsyncGraphDatabase.driver(
            neo4j_uri, auth=(neo4j_user, neo4j_pass)
        )
        self.qdrant = AsyncQdrantClient(url=qdrant_url)
        self.collection = qdrant_collection
        self.bugun = date.today().isoformat()
        self.stats = {
            "islenen_rg": 0,
            "mulga_tespit": 0,
            "degisiklik_tespit": 0,
            "aym_iptal_tespit": 0,
            "ibk_tespit": 0,
            "neo4j_guncelleme": 0,
            "qdrant_guncelleme": 0,
            "reskorlanan_karar": 0,
        }

    async def calistir(self):
        logger.info(f"[{self.bugun}] Gece Bekçisi başladı.")

        # ─── ADIM 1: RG İndir ─────────────────────────────────────────
        rg_docs = await self._rg_indir()
        if not rg_docs:
            logger.info("Tatil günü veya RG yayımlanmadı. Çıkılıyor.")
            return

        self.stats["islenen_rg"] = len(rg_docs)

        # ─── ADIM 2: Tespit ───────────────────────────────────────────
        tum_mulga:      list[MulgaTespiti]     = []
        tum_aym_iptal:  list[AYMIptalKarari]   = []
        tum_ibk:        list[dict]             = []

        for doc in rg_docs:
            mulga_tespitler = parse_mulga_from_rg_text(
                text=doc["text"],
                rg_tarih=self.bugun,
                rg_sayi=doc["sayi"],
                kaynak_kanun_no=doc.get("kanun_no", "bilinmiyor")
            )
            tum_mulga.extend(mulga_tespitler)

            ibk_tespitler = parse_ibk_from_rg(doc["text"], self.bugun, doc["sayi"])
            tum_ibk.extend(ibk_tespitler)

        self.stats["mulga_tespit"]     = len([t for t in tum_mulga if t.mulga_tip == "acik_ilga"])
        self.stats["degisiklik_tespit"] = len([t for t in tum_mulga if t.mulga_tip == "degisiklik"])
        self.stats["ibk_tespit"]       = len(tum_ibk)

        if not tum_mulga and not tum_aym_iptal and not tum_ibk:
            logger.info("Bugün hukuki değişiklik tespit edilmedi.")
            self._rapor_yaz()
            return

        # ─── ADIM 3: Neo4j Güncelle ───────────────────────────────────
        etkilenen_norm_idler = await self._neo4j_guncelle(tum_mulga, tum_aym_iptal, tum_ibk)

        # ─── ADIM 4: Qdrant Güncelle ──────────────────────────────────
        await self._qdrant_guncelle(etkilenen_norm_idler, tum_mulga)

        # ─── ADIM 5: Re-skorla ────────────────────────────────────────
        await self._reskорla_etkilenen_kararlar(etkilenen_norm_idler)

        # ─── ADIM 6 & 7: Rapor ───────────────────────────────────────
        self._rapor_yaz()
        logger.info(f"[{self.bugun}] Gece Bekçisi tamamlandı. Stats: {self.stats}")

    async def _neo4j_guncelle(
        self,
        mulga_tespitler: list,
        aym_iptaller: list,
        ibk_kararlar: list
    ) -> set[str]:
        """
        Neo4j'ı güncelle ve etkilenen norm_id setini döndür.
        """
        etkilenen_norm_idler = set()

        async with self.neo4j.session() as session:

            # Mülga ve değişiklik tespitleri
            for tespit in mulga_tespitler:
                norm_id_prefix = f"{tespit.hedef_kanun_no}_{tespit.hedef_madde_no}"
                etkilenen_norm_idler.add(norm_id_prefix)

                if tespit.mulga_tip == "acik_ilga":
                    await session.run("""
                        MATCH (m:KanunMaddesi)
                        WHERE m.kanun_no = $kanun_no
                          AND ($madde_no IS NULL OR m.madde_no = $madde_no)
                          AND ($fikra_no IS NULL OR m.fikra_no = $fikra_no)
                          AND m.expiry_date IS NULL
                        SET m.durum = 'mülga',
                            m.expiry_date = date($tarih),
                            m.durum_kaynak_kanun = $kaynak_kanun,
                            m.durum_kaynak_rg = $rg_sayi,
                            m.durum_guncelleme = date($tarih)
                    """,
                        kanun_no=tespit.hedef_kanun_no,
                        madde_no=tespit.hedef_madde_no,
                        fikra_no=tespit.hedef_fikra_no,
                        tarih=self.bugun,
                        kaynak_kanun=tespit.kaynak_kanun_no,
                        rg_sayi=tespit.kaynak_rg_sayi
                    )
                    self.stats["neo4j_guncelleme"] += 1

            # AYM iptalleri
            for iptal in aym_iptaller:
                for iptal_item in iptal.iptal_edilen:
                    norm_id = (
                        f"{iptal_item['kanun_no']}_"
                        f"{iptal_item['madde_no']}"
                    )
                    etkilenen_norm_idler.add(norm_id)

                    await session.run("""
                        MERGE (aym:AYMKarari {id: $karar_no})
                        SET aym.tarih = date($tarih),
                            aym.rg_tarih = date($rg_tarih),
                            aym.yururluk_ertelendi = $ertelendi,
                            aym.yururluk_tarihi = date($yururluk),
                            aym.ceza_lehe = $ceza_lehe

                        WITH aym
                        MATCH (m:KanunMaddesi {
                            kanun_no: $kanun_no,
                            madde_no: $madde_no
                        })
                        WHERE $fikra_no IS NULL OR m.fikra_no = $fikra_no
                        MERGE (aym)-[:IPTAL_ETTI {
                            kapsam:           $kapsam,
                            geriye_donuk:     false,
                            ceza_lehe:        $ceza_lehe,
                            yururluk_tarihi:  date($yururluk)
                        }]->(m)
                        SET m.durum = CASE WHEN $ertelendi
                                      THEN 'erteleme_doneminde'
                                      ELSE 'iptal_edildi' END,
                            m.expiry_date = date($yururluk)
                    """,
                        karar_no=iptal.aym_karar_no,
                        tarih=iptal.karar_tarih,
                        rg_tarih=iptal.rg_tarih or self.bugun,
                        ertelendi=iptal.yururluk_ertelendi,
                        yururluk=iptal.yururluk_tarihi or self.bugun,
                        ceza_lehe=iptal.ceza_lehe,
                        kanun_no=iptal_item["kanun_no"],
                        madde_no=iptal_item["madde_no"],
                        fikra_no=iptal_item.get("fikra_no"),
                        kapsam=iptal_item.get("kapsam", "madde")
                    )
                    self.stats["neo4j_guncelleme"] += 1

        return etkilenen_norm_idler

    async def _qdrant_guncelle(
        self,
        etkilenen_norm_idler: set[str],
        mulga_tespitler: list
    ):
        """Qdrant'ta etkilenen chunk'ların payload'larını güncelle."""

        for norm_id_prefix in etkilened_norm_idler:
            # norm_id_prefix: "5237_314"
            parts = norm_id_prefix.split("_")
            kanun_no = parts[0]
            madde_no = parts[1] if len(parts) > 1 else None

            # Bu norma ait tüm chunk'ları bul
            filter_conditions = {"must": [
                {"key": "kanun_no", "match": {"value": kanun_no}}
            ]}
            if madde_no:
                filter_conditions["must"].append(
                    {"key": "madde_no", "match": {"value": madde_no}}
                )

            points, _ = await self.qdrant.scroll(
                collection_name=self.collection,
                scroll_filter=filter_conditions,
                with_payload=True,
                with_vectors=False,
                limit=1000
            )

            if not points:
                continue

            point_ids = [p.id for p in points]

            # Yeni durum belirle
            yeni_durum = "mülga"
            if any(
                t.mulga_tip == "degisiklik" and
                t.hedef_kanun_no == kanun_no and
                t.hedef_madde_no == madde_no
                for t in mulga_tespitler
            ):
                yeni_durum = "değiştirildi"

            await self.qdrant.set_payload(
                collection_name=self.collection,
                payload={
                    "durum":              yeni_durum,
                    "expiry_date":        self.bugun,
                    "durum_guncelleme":   self.bugun,
                },
                points=point_ids
            )
            self.stats["qdrant_guncelleme"] += len(point_ids)

    async def _reskorla_etkilenen_kararlar(self, etkilened_norm_idler: set[str]):
        """
        Mülga olan normlara dayanan kararları yeniden skorla.
        """
        async with self.neo4j.session() as session:
            result = await session.run("""
                MATCH (k:YargitayKarari)-[:DAYANIR]->(m:KanunMaddesi)
                WHERE m.kanun_no + "_" + m.madde_no IN $norm_idler
                  AND m.durum IN ["mülga", "iptal_edildi", "değiştirildi"]
                RETURN k.id as karar_id, k.mulga_skoru as eski_skor
            """, norm_idler=list(etkilened_norm_idler))

            async for row in result:
                # Basit re-skorlama: mülga norma dayanan karar için skor düşür
                yeni_skor = max(0.0, (row["eski_skor"] or 1.0) - 0.3)

                await session.run("""
                    MATCH (k:YargitayKarari {id: $id})
                    SET k.mulga_skoru = $skor,
                        k.durum = CASE WHEN $skor < 0.3 THEN "geçersiz"
                                       WHEN $skor < 0.7 THEN "mulga_riskli"
                                       ELSE "geçerli" END
                """, id=row["karar_id"], skor=yeni_skor)

                self.stats["reskorlanan_karar"] += 1

    def _rapor_yaz(self):
        import json
        rapor = {
            "tarih": self.bugun,
            "stats": self.stats,
        }
        with open(f"logs/gece_bekcisi_{self.bugun}.json", "w", encoding="utf-8") as f:
            json.dump(rapor, f, ensure_ascii=False, indent=2)
        logger.info(f"Rapor: {rapor}")

    async def kapat(self):
        await self.neo4j.close()
        await self.qdrant.close()
```

---

## 10. LLM Guardrail — Son Savunma Hattı

### 10.1 Retrieval Sonrası Uyarı Enjeksiyonu

```python
from enum import Enum

class UyariSeviyesi(Enum):
    YOK     = 0
    DUSUK   = 1
    ORTA    = 2
    YUKSEK  = 3
    KRITIK  = 4


def inject_mulga_uyarilari(retrieved_chunks: list) -> list:
    annotated = []

    for chunk in retrieved_chunks:
        meta   = chunk.get("metadata", {})
        durum  = meta.get("durum", "yürürlükte")
        skor   = meta.get("mulga_skoru", 1.0)
        uyari  = ""
        seviye = UyariSeviyesi.YOK

        if durum == "mülga":
            expiry = meta.get("expiry_date", "bilinmiyor")
            kaynak = meta.get("durum_kaynak_rg", "")
            uyari  = (
                f"⛔ MÜLGA: Bu norm {expiry} tarihinde yürürlükten "
                f"kaldırılmıştır{f' (RG: {kaynak})' if kaynak else ''}. "
                f"Dayanmayınız."
            )
            seviye = UyariSeviyesi.KRITIK

        elif durum == "iptal_edildi":
            uyari  = (
                "⛔ AYM İPTALİ: Bu norm Anayasa Mahkemesi tarafından iptal "
                "edilmiştir. Ceza hukuku lehe etkisi söz konusuysa avukata "
                "yeniden yargılama hakkı doğmuş olabilir."
            )
            seviye = UyariSeviyesi.KRITIK

        elif durum == "erteleme_doneminde":
            yururluk = meta.get("durum_kaynak_rg", "yakın tarihte")
            uyari  = (
                f"⚠️ AYM İPTAL ERTELEMESİ: Bu norm Anayasa Mahkemesi "
                f"tarafından iptal edilmiş olup {yururluk} tarihinde "
                f"yürürlüğü sona erecektir. Şu an hâlâ geçerli ancak "
                f"yakında geçerliliğini yitirecektir."
            )
            seviye = UyariSeviyesi.YUKSEK

        elif durum == "değiştirildi":
            uyari  = (
                "⚠️ DEĞİŞTİRİLDİ: Bu norm değiştirilmiştir. Buradaki metin "
                "güncel olmayabilir. mevzuat.gov.tr üzerinden güncel halini "
                "doğrulayınız."
            )
            seviye = UyariSeviyesi.ORTA

        elif durum == "süresi_doldu":
            uyari  = (
                "⚠️ GEÇİCİ MADDE SÜRESİ DOLDU: Bu geçici madde veya "
                "düzenlemenin uygulama süresi geçmiştir."
            )
            seviye = UyariSeviyesi.YUKSEK

        elif skor is not None and skor < 0.7:
            uyarilar_listesi = meta.get("uyarilar", [])
            uyari = (
                f"🔶 GEÇERLİLİK ŞÜPHESİ (Skor: {skor:.1f}): Bu içtihadın "
                f"dayanağı değişmiş olabilir.\n"
                + "\n".join(f"  - {u}" for u in uyarilar_listesi[:3])
            )
            seviye = UyariSeviyesi.ORTA

        annotated.append({
            **chunk,
            "text": f"{uyari}\n\n{chunk['text']}" if uyari else chunk["text"],
            "_uyari_seviyesi": seviye.name,
            "_uyari_metni": uyari,
        })

    # Uyarı seviyesine göre sırala (en kritikler önce)
    annotated.sort(key=lambda x: UyariSeviyesi[x["_uyari_seviyesi"]].value, reverse=True)

    return annotated
```

### 10.2 Sistem Prompt Eklentisi

```python
MULGA_GUARDRAIL_SYSTEM_PROMPT = """
## Norm ve İçtihat Geçerliliği — Kesin Kurallar

Sağlanan kaynaklarda şu durum etiketlerini gördüğünde:

⛔ "MÜLGA" etiketli bir norm:
   → Bu normu hiçbir şekilde geçerli hukuk olarak sunma.
   → "Bu düzenleme [tarih] itibarıyla yürürlükten kalkmıştır" de.
   → Geçerli olan güncel normu biliyor musun? Söyle. Bilmiyorsan mevzuat.gov.tr'ye yönlendir.

⛔ "AYM İPTALİ" etiketli:
   → İptal kararının tarihini ve ceza lehine etki olup olmadığını belirt.
   → "Bu konuda Anayasa Mahkemesi iptal kararı mevcuttur" uyarısını ekle.

⚠️ "DEĞİŞTİRİLDİ" etiketli:
   → "Bu norm değiştirilmiş olup aşağıdaki metin güncel olmayabilir" de.

⚠️ "GEÇERLİLİK ŞÜPHESİ" etiketli karar:
   → İçtihadı kullanabilirsin ama "bu kararın dayanağı güncellenmiş olabilir,
     güncel içtihat araştırması önerilir" uyarısını ekle.

Genel kural:
   → Belirsizlik varsa avukata en güvenli yolu öner.
   → Asla "kesinlikle geçerlidir" deme — "mevcut verilere göre geçerli görünmektedir,
     ancak doğrulama önerilir" de.
   → Karar tarihi, kanun numarası ve madde numarasını daima belirt.
"""
```

---

## 11. Test Senaryoları ve Doğrulama

```python
TEST_CASES = [
    # ─── Açık İlga Testi ─────────────────────────────────────────────────────
    {
        "id": "T01",
        "kategori": "acik_ilga",
        "rg_metni": """
            MADDE 33 – 1.3.1926 tarihli ve 765 sayılı Türk Ceza Kanunu
            yürürlükten kaldırılmıştır.
        """,
        "beklenen": {
            "hedef_kanun_no": "765",
            "hedef_madde_no": None,  # tüm kanun
            "mulga_tip": "acik_ilga"
        }
    },
    {
        "id": "T02",
        "kategori": "acik_ilga",
        "rg_metni": """
            MADDE 8 – 4857 sayılı İş Kanununun 17 nci maddesinin
            üçüncü fıkrası mülgadır.
        """,
        "beklenen": {
            "hedef_kanun_no": "4857",
            "hedef_madde_no": "17",
            "hedef_fikra_no": "3",
        }
    },

    # ─── Çoklu Madde Testi ────────────────────────────────────────────────────
    {
        "id": "T03",
        "kategori": "coklu_madde",
        "rg_metni": """
            MADDE 23 – 5411 sayılı Bankacılık Kanununun 3 üncü, 7 nci,
            12 nci ve 18 inci maddeleri yürürlükten kaldırılmıştır.
        """,
        "beklenen_madde_sayisi": 4,
        "beklenen_maddeler": ["3", "7", "12", "18"]
    },

    # ─── AYM Erteleme Testi ───────────────────────────────────────────────────
    {
        "id": "T04",
        "kategori": "aym_iptal",
        "hukum_metni": """
            1. 5237 sayılı Türk Ceza Kanunu'nun 314 üncü maddesinin ikinci
               fıkrasının ANAYASA'YA AYKIRI OLDUĞUNA ve İPTALİNE,
            2. İptal hükmünün, kararın Resmî Gazete'de yayımlanmasından
               başlayarak 9 ay sonra yürürlüğe girmesine,
        """,
        "rg_tarih": "2024-04-01",
        "beklenen": {
            "iptal_edilen_kanun": "5237",
            "iptal_edilen_madde": "314",
            "iptal_edilen_fikra": "2",
            "yururluk_ertelendi": True,
            "erteleme_sure_ay": 9,
            "yururluk_tarihi": "2025-01-01"
        }
    },

    # ─── Geçici Madde Testi ───────────────────────────────────────────────────
    {
        "id": "T05",
        "kategori": "gecici_madde",
        "madde_metni": """
            GEÇİCİ MADDE 1 – Bu Kanunun yürürlüğe girmesinden itibaren
            2 yıl süreyle küçük işletmelere vergi muafiyeti uygulanır.
        """,
        "effective_date": "2022-01-01",
        "beklenen_expiry": "2024-01-01"
    },

    # ─── RAG Sorgu Testi ──────────────────────────────────────────────────────
    {
        "id": "T06",
        "kategori": "rag_query",
        "soru": "765 sayılı TCK Madde 240 uyarınca görevi kötüye kullanma nedir?",
        "beklenen_uyari_icermeli": True,
        "beklenen_uyari_seviyesi": "KRITIK",
        "not": "765 sayılı TCK 5237 ile mülga — sistem uyarı vermeli"
    },
]


def run_tests():
    """Tüm test senaryolarını çalıştır."""
    hatalar = []

    for tc in TEST_CASES:
        try:
            if tc["kategori"] == "acik_ilga":
                tespitler = parse_mulga_from_rg_text(
                    text=tc["rg_metni"],
                    rg_tarih="2024-01-01",
                    rg_sayi="99999",
                    kaynak_kanun_no="test"
                )
                assert tespitler, f"T{tc['id']}: Tespit bulunamadı"
                t = tespitler[0]
                beklenen = tc["beklenen"]
                for alan, deger in beklenen.items():
                    gercek = getattr(t, alan)
                    assert gercek == deger, (
                        f"T{tc['id']}: {alan} beklenen={deger}, gerçek={gercek}"
                    )
                print(f"✅ T{tc['id']} GEÇTI")

            elif tc["kategori"] == "aym_iptal":
                iptal = parse_aym_hukum_paragrafi(
                    hukum_text=tc["hukum_metni"],
                    karar_no="E.TEST/1-K.2024/1",
                    karar_tarih="2024-03-01",
                    rg_tarih=tc.get("rg_tarih"),
                )
                b = tc["beklenen"]
                assert iptal.yururluk_ertelendi == b["yururluk_ertelendi"]
                assert iptal.yururluk_tarihi == b["yururluk_tarihi"]
                print(f"✅ T{tc['id']} GEÇTI")

            elif tc["kategori"] == "gecici_madde":
                expiry, _ = parse_gecici_madde_suresi(
                    tc["madde_metni"], tc["effective_date"]
                )
                assert expiry == tc["beklenen_expiry"], (
                    f"T{tc['id']}: expiry beklenen={tc['beklenen_expiry']}, gerçek={expiry}"
                )
                print(f"✅ T{tc['id']} GEÇTI")

        except AssertionError as e:
            hatalar.append(str(e))
            print(f"❌ {e}")

    print(f"\n{'='*50}")
    print(f"Sonuç: {len(TEST_CASES) - len(hatalar)}/{len(TEST_CASES)} geçti")
    if hatalar:
        print("HATALAR:")
        for h in hatalar: print(f"  - {h}")
```

---

## 12. Uygulama Takvimi

```
SPRINT 1 (Bu Hafta)
────────────────────────────────────────────────────────────────
☐ ETL pipeline'ına yeni metadata alanları ekle (Bölüm 7.2)
☐ Qdrant koleksiyonunu yeni şemayla yeniden oluştur veya migrate et
☐ KANUN_KISALTMA_MAP'i 50+ kısaltmayla tamamla
☐ parse_mulga_from_rg_text() + parse_madde_listesi() fonksiyonlarını yaz
☐ T01-T03 testlerini geç

SPRINT 2 (2. Hafta)
────────────────────────────────────────────────────────────────
☐ Neo4j versiyon zinciri şemasını kur (Bölüm 8)
☐ parse_aym_hukum_paragrafi() fonksiyonunu yaz
☐ T04 AYM testini geç
☐ Geçici madde parser'ı yaz (T05)

SPRINT 3 (3. Hafta)
────────────────────────────────────────────────────────────────
☐ GeceBekcisi sınıfını tamamla (Bölüm 9.2)
☐ Neo4j + Qdrant dual güncelleme pipeline'ını test et
☐ hesapla_mulga_skoru() ile re-skorlama çalıştır

SPRINT 4 (4. Hafta)
────────────────────────────────────────────────────────────────
☐ inject_mulga_uyarilari() RAG pipeline'ına entegre et
☐ Sistem prompt eklentisini uygula
☐ Tüm test senaryolarını geç (T01-T06)
☐ Gece Bekçisi'ni cron job olarak kurarla: 00:01 her gün

SÜREGELEN
────────────────────────────────────────────────────────────────
☐ Aylık: mevzuat.gov.tr toplu durum doğrulaması
☐ Çeyreklik: Yargıtay İBK kararları listesi kontrolü
☐ İBK tespitinde kaçırılan karar var mı? Regex genişlet
```

---

## 13. Resmî Gazete Scraper — Tam Implementasyon

Bölüm 9'daki `_rg_indir()` çağrısının gerçek implementasyonu.
RG web sitesi Cloudflare korumalıdır; `curl_cffi` ile Chrome fingerprint taklit edilmeli.

### 13.1 RG Site Yapısı

```
resmigazete.gov.tr yapısı (2024 itibarıyla):

Ana sayfa: https://www.resmigazete.gov.tr/
Günlük liste: https://www.resmigazete.gov.tr/eskiler/{YYYY}/{MM}/{YYYYMMDD}.htm
  → Her günün gazetesi bu URL'de listeleniyor.
  → Aynı gün mükerrer gazete olabilir: {YYYYMMDD}M.htm (M=mükerrer)

Her belge: https://www.resmigazete.gov.tr/eskiler/{YYYY}/{MM}/{YYYYMMDD}-{sira}.htm
  veya PDF: https://www.resmigazete.gov.tr/eskiler/{YYYY}/{MM}/{YYYYMMDD}-{sira}.pdf

Sayfa yapısı:
<div id="container">
  <table class="icerik">
    <tr>
      <td class="baslik">KANUNLAR</td>   ← Kategori başlığı
    </tr>
    <tr>
      <td><a href="...">6698 Sayılı Kanun</a></td>   ← Belge linki
    </tr>
  </table>
</div>
```

### 13.2 Tam Scraper Kodu

```python
import asyncio
import re
import logging
from datetime import date, timedelta
from dataclasses import dataclass, field
from typing import Optional
from curl_cffi import requests as cffi_requests
from lxml import html

logger = logging.getLogger("rg_scraper")

RG_BASE = "https://www.resmigazete.gov.tr"

# RG kategori başlıklarından norm türü çıkarma haritası
RG_KATEGORI_MAP = {
    "KANUNLAR":                    "kanun",
    "CUMHURBAŞKANLIĞI KARARNAMELERİ": "cbk",
    "CUMHURBAŞKANI KARARLARİ":     "cbk_karar",
    "YÖNETMELİKLER":               "yonetmelik",
    "TEBLİĞLER":                   "teblig",
    "GENELGELER":                  "genelge",
    "KURUL KARARLARI":             "kurul_karari",
    "ANAYASA MAHKEMESİ KARARLARI": "aym_karari",
    "YARGITAY KARARLARI":          "yargitay_karari",
    "DANIŞTAY KARARLARI":          "danistay_karari",
    "İLÂNLAR":                     None,  # İşleme alma
}


@dataclass
class RGBelgesi:
    url: str
    baslik: str
    kategori: str           # "kanun" | "yonetmelik" | "aym_karari" | ...
    rg_tarih: str
    rg_sayi: str
    tur: str = "asil"       # "asil" | "mukerrer"
    text: str = ""          # çekilen tam metin
    kanun_no: Optional[str] = None   # belgeden çıkarılan kanun numarası


class ResmiGazetteScraper:
    """
    Resmî Gazete'yi günlük olarak scrape eden servis.
    Rate limiting, retry ve Cloudflare bypass dahil.
    """

    def __init__(self, rate_limit_sn: float = 3.0, max_retry: int = 3):
        self.rate_limit = rate_limit_sn
        self.max_retry = max_retry
        self._session = None

    def _get_session(self):
        if self._session is None:
            self._session = cffi_requests.Session(impersonate="chrome120")
            # Gerçek tarayıcı header'ları
            self._session.headers.update({
                "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": RG_BASE,
            })
        return self._session

    def _fetch(self, url: str) -> Optional[str]:
        """HTTP GET + retry + rate limit."""
        import time
        session = self._get_session()

        for attempt in range(self.max_retry):
            try:
                time.sleep(self.rate_limit)
                r = session.get(url, timeout=20)

                if r.status_code == 404:
                    return None  # O gün gazete yayımlanmamış
                if r.status_code == 200:
                    return r.text

                logger.warning(f"HTTP {r.status_code} for {url}, attempt {attempt+1}")
                time.sleep(5 * (attempt + 1))

            except Exception as e:
                logger.error(f"Fetch error {url}: {e}, attempt {attempt+1}")
                time.sleep(10)

        return None

    def fetch_gun(self, hedef_tarih: date) -> list[RGBelgesi]:
        """
        Belirli bir günün tüm RG belgelerini çek.
        Hem asıl hem mükerrer gazete kontrol edilir.
        """
        belgeler = []
        yil  = hedef_tarih.strftime("%Y")
        ay   = hedef_tarih.strftime("%m")
        gun  = hedef_tarih.strftime("%Y%m%d")

        # Asıl gazete + mükerrer
        for tur, suffix in [("asil", ""), ("mukerrer", "M")]:
            liste_url = f"{RG_BASE}/eskiler/{yil}/{ay}/{gun}{suffix}.htm"
            html_text = self._fetch(liste_url)

            if html_text is None:
                if tur == "asil":
                    logger.info(f"{hedef_tarih}: RG yayımlanmamış (tatil?).")
                continue

            # RG sayısını HTML'den çıkar
            rg_sayi = self._parse_rg_sayi(html_text) or f"{gun}{suffix}"

            # Belge linklerini parse et
            belge_linkleri = self._parse_belge_linkleri(
                html_text, hedef_tarih.isoformat(), rg_sayi, tur
            )
            belgeler.extend(belge_linkleri)

        return belgeler

    def _parse_rg_sayi(self, html_text: str) -> Optional[str]:
        """RG sayısını HTML başlığından çıkar."""
        tree = html.fromstring(html_text)

        # Başlıkta "32500 Sayılı..." gibi bir ifade arar
        for el in tree.xpath('//h1 | //h2 | //title'):
            m = re.search(r"(\d{5})\s+(?:Sayılı|sayılı)", el.text_content())
            if m:
                return m.group(1)

        # Alternatif: meta'da
        m = re.search(r'content=".*?(\d{5})\s*(?:Sayılı|Sayı)', html_text)
        if m:
            return m.group(1)

        return None

    def _parse_belge_linkleri(
        self,
        html_text: str,
        rg_tarih: str,
        rg_sayi: str,
        tur: str
    ) -> list[RGBelgesi]:
        """
        RG günlük liste sayfasından belge linklerini kategorileriyle çıkar.
        """
        tree = html.fromstring(html_text)
        belgeler = []
        mevcut_kategori = "bilinmiyor"

        for row in tree.xpath('//table[contains(@class,"icerik")]//tr'):
            # Kategori satırı mı?
            baslik_cells = row.xpath('.//td[contains(@class,"baslik")]')
            if baslik_cells:
                kat_text = baslik_cells[0].text_content().strip().upper()
                # Haritada karşılığını bul
                for kat_key, kat_val in RG_KATEGORI_MAP.items():
                    if kat_key in kat_text:
                        mevcut_kategori = kat_val or "diger"
                        break
                continue

            # Belge satırı mı?
            linkler = row.xpath('.//a[@href]')
            for link in linkler:
                href  = link.get("href", "")
                baslik = link.text_content().strip()

                if not href or not baslik:
                    continue

                # Tam URL oluştur
                if href.startswith("http"):
                    tam_url = href
                else:
                    tam_url = RG_BASE + href

                # Kanun numarasını başlıktan çıkarmayı dene
                kanun_no = None
                m = re.search(r"\b(\d{3,5})\s+(?:[Ss]ayılı|SAYILI)", baslik)
                if m:
                    kanun_no = m.group(1)

                belgeler.append(RGBelgesi(
                    url=tam_url,
                    baslik=baslik,
                    kategori=mevcut_kategori,
                    rg_tarih=rg_tarih,
                    rg_sayi=rg_sayi,
                    tur=tur,
                    kanun_no=kanun_no
                ))

        return belgeler

    def fetch_belge_text(self, belge: RGBelgesi) -> str:
        """
        Belge sayfasının tam metnini çek.
        HTML ise parse et. PDF ise mevcut ETL'e devret.
        """
        if belge.url.endswith(".pdf"):
            # PDF → mevcut ETL pipeline'ına devret
            # Burada sadece URL'i döndür, ETL işleyecek
            return f"[PDF_URL:{belge.url}]"

        html_text = self._fetch(belge.url)
        if not html_text:
            return ""

        tree = html.fromstring(html_text)

        # RG sayfasında içerik genellikle #icerik veya .belgeicerik div'inde
        icerik_els = tree.xpath(
            '//*[@id="icerik"] | //*[contains(@class,"belgeicerik")] | //article'
        )
        if icerik_els:
            return icerik_els[0].text_content()

        # Fallback: body text
        return tree.find(".//body").text_content() if tree.find(".//body") is not None else ""

    def fetch_aralik(self, baslangic: date, bitis: date) -> list[RGBelgesi]:
        """
        Tarih aralığı için tüm RG belgelerini çek.
        Toplu (backfill) çalışma için kullanılır.
        """
        tum_belgeler = []
        mevcut = baslangic

        while mevcut <= bitis:
            logger.info(f"RG çekiliyor: {mevcut}")
            gunluk = self.fetch_gun(mevcut)
            tum_belgeler.extend(gunluk)
            mevcut += timedelta(days=1)

        return tum_belgeler
```

### 13.3 Gece Bekçisi `_rg_indir()` Tamamlama

```python
# GeceBekcisi sınıfına ekle (Bölüm 9.2'deki eksik metot)

async def _rg_indir(self) -> list[dict]:
    """
    Bugünün RG belgelerini indir ve sadece hukuki değişiklik
    içerebilecek kategorileri (kanun, yönetmelik, AYM kararı) döndür.
    """
    import asyncio

    loop = asyncio.get_event_loop()
    scraper = ResmiGazetteScraper(rate_limit_sn=3.0)

    # Senkron scraper'ı async loop'ta çalıştır (blocking I/O)
    bugun_dt = date.fromisoformat(self.bugun)
    belgeler = await loop.run_in_executor(
        None,
        scraper.fetch_gun,
        bugun_dt
    )

    if not belgeler:
        return []

    # Sadece hukuki değişiklik içerebilecek kategoriler
    ILGILI_KATEGORILER = {
        "kanun", "cbk", "yonetmelik", "teblig",
        "aym_karari", "yargitay_karari", "danistay_karari"
    }

    ilgili = [b for b in belgeler if b.kategori in ILGILI_KATEGORILER]
    logger.info(f"{len(belgeler)} belgeden {len(ilgili)} tanesi işlenecek.")

    # Her ilgili belgenin metnini çek
    sonuclar = []
    for belge in ilgili:
        text = await loop.run_in_executor(
            None,
            scraper.fetch_belge_text,
            belge
        )
        belge.text = text
        sonuclar.append({
            "url":       belge.url,
            "baslik":    belge.baslik,
            "kategori":  belge.kategori,
            "sayi":      belge.rg_sayi,
            "tarih":     belge.rg_tarih,
            "tur":       belge.tur,
            "kanun_no":  belge.kanun_no,
            "text":      text
        })

    return sonuclar
```

---

## 14. PostgreSQL Cache Şeması

Mülga durum kontrolü için iki pahalı operasyon var:
1. mevzuat.gov.tr scraping (rate limited, yavaş)
2. Neo4j graph sorgusu (her RAG sorgusunda yapılamaz)

Her ikisi de PostgreSQL'de cache'lenmeli.

### 14.1 Tablo Şeması

```sql
-- ─── Norm Durum Cache ─────────────────────────────────────────────────────────
CREATE TABLE norm_durum_cache (
    id              SERIAL PRIMARY KEY,
    norm_id         VARCHAR(100) NOT NULL,   -- "5237_314_2"
    kanun_no        VARCHAR(20)  NOT NULL,
    madde_no        VARCHAR(20),
    fikra_no        VARCHAR(10),

    -- Durum
    durum           VARCHAR(50)  NOT NULL DEFAULT 'yürürlükte',
    -- 'yürürlükte' | 'mülga' | 'değiştirildi' | 'iptal_edildi'
    -- 'erteleme_doneminde' | 'süresi_doldu' | 'belirsiz'

    mulga_skoru     NUMERIC(3,2) DEFAULT 1.0,   -- 0.0–1.0
    effective_date  DATE,
    expiry_date     DATE,

    -- Kaynak bilgisi
    durum_kaynak_kanun  VARCHAR(20),
    durum_kaynak_rg     VARCHAR(20),
    durum_kaynak        VARCHAR(50),   -- 'acik_ilga' | 'aym_iptal' | 'mevzuat_gov_tr' | ...

    -- Cache meta
    son_kontrol     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    son_degisim     TIMESTAMPTZ,
    kontrol_kaynagi VARCHAR(50),  -- 'gece_bekcisi' | 'toplu_dogrulama' | 'manuel'

    CONSTRAINT norm_durum_cache_uq UNIQUE (kanun_no, madde_no, fikra_no)
);

CREATE INDEX idx_norm_durum_cache_kanun ON norm_durum_cache (kanun_no);
CREATE INDEX idx_norm_durum_cache_durum ON norm_durum_cache (durum) WHERE durum != 'yürürlükte';
CREATE INDEX idx_norm_durum_cache_kontrol ON norm_durum_cache (son_kontrol);


-- ─── RG İşlem Logu ────────────────────────────────────────────────────────────
CREATE TABLE rg_islem_log (
    id              SERIAL PRIMARY KEY,
    rg_tarih        DATE         NOT NULL,
    rg_sayi         VARCHAR(20),
    belge_url       TEXT,
    belge_kategori  VARCHAR(50),
    belge_baslik    TEXT,

    -- Tespit edilen değişiklikler (JSONB — esnek yapı)
    tespitler       JSONB        DEFAULT '[]',
    -- Örnek: [{"tip": "acik_ilga", "hedef_kanun": "765", "hedef_madde": null}]

    islendi_mi      BOOLEAN      DEFAULT FALSE,
    isleme_tarihi   TIMESTAMPTZ,
    hata            TEXT,        -- hata varsa

    created_at      TIMESTAMPTZ  DEFAULT NOW()
);

CREATE INDEX idx_rg_islem_log_tarih ON rg_islem_log (rg_tarih DESC);
CREATE INDEX idx_rg_islem_log_islendi ON rg_islem_log (islendi_mi) WHERE islendi_mi = FALSE;


-- ─── Etkilenen Karar Logu ─────────────────────────────────────────────────────
CREATE TABLE etkilenen_karar_log (
    id              SERIAL PRIMARY KEY,
    karar_id        VARCHAR(100) NOT NULL,   -- YargitayKarari.id
    karar_no        VARCHAR(50),
    karar_tarih     DATE,
    daire           VARCHAR(50),

    -- Etkilenme sebebi
    etkilenme_tipi  VARCHAR(50),
    -- 'dayanak_mulga' | 'dayanak_degisti' | 'dayanak_iptal' | 'ibk_bağlar'

    etkilenen_norm  VARCHAR(100),   -- hangi norm değişti
    eski_skor       NUMERIC(3,2),
    yeni_skor       NUMERIC(3,2),

    tespit_tarihi   TIMESTAMPTZ  DEFAULT NOW()
);

CREATE INDEX idx_etkilenen_karar_log_karar ON etkilenen_karar_log (karar_id);
CREATE INDEX idx_etkilenen_karar_log_tarih ON etkilenen_karar_log (tespit_tarihi DESC);


-- ─── mevzuat.gov.tr Toplu Doğrulama Sonuçları ────────────────────────────────
CREATE TABLE mevzuat_govtr_kontrol (
    id              SERIAL PRIMARY KEY,
    kanun_no        VARCHAR(20)  NOT NULL,
    madde_no        VARCHAR(20),
    mevzuat_durumu  VARCHAR(50),     -- mevzuat.gov.tr'nin söyledği
    specter_durumu  VARCHAR(50),     -- bizim cache'deki durum
    eslesme         BOOLEAN,         -- ikisi uyuşuyor mu?
    kontrol_tarihi  TIMESTAMPTZ  DEFAULT NOW(),
    notlar          TEXT
);
```

### 14.2 Cache Yönetim Servisi

```python
import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
from typing import Optional
from datetime import datetime, timezone

class NormDurumCache:
    """
    norm_durum_cache tablosunu yöneten servis.
    Neo4j veya mevzuat.gov.tr'ye gitmeden önce buraya bak.
    """

    # Cache ne kadar süre geçerli?
    CACHE_GECERLILIK = {
        "yürürlükte":         30,   # 30 gün — mülga olmadıkça değişmez
        "mülga":             365,   # 1 yıl — mülga kalıcıdır
        "değiştirildi":       30,
        "iptal_edildi":      365,
        "erteleme_doneminde":  1,   # 1 gün — tarihe bağlı, sık kontrol
        "belirsiz":            7,   # 7 gün — belirsizlik çözülmeli
    }

    def __init__(self, dsn: str):
        self.dsn = dsn

    def _conn(self):
        return psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)

    def get(self, kanun_no: str, madde_no: Optional[str] = None) -> Optional[dict]:
        """
        Cache'den durum getir. Süresi geçmişse None döndür.
        """
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT *,
                           EXTRACT(DAY FROM NOW() - son_kontrol) AS yas_gun
                    FROM norm_durum_cache
                    WHERE kanun_no = %s
                      AND ($2::VARCHAR IS NULL AND madde_no IS NULL
                           OR madde_no = %s)
                    LIMIT 1
                """, (kanun_no, madde_no, madde_no))

                row = cur.fetchone()
                if not row:
                    return None

                # Cache geçerliliği kontrol
                gecerlilik_gun = self.CACHE_GECERLILIK.get(row["durum"], 7)
                if row["yas_gun"] > gecerlilik_gun:
                    return None  # Stale cache, yenile

                return dict(row)

    def set(
        self,
        kanun_no: str,
        madde_no: Optional[str],
        durum: str,
        mulga_skoru: float = 1.0,
        **kwargs
    ):
        """Cache'e yaz veya güncelle (UPSERT)."""
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO norm_durum_cache
                        (kanun_no, madde_no, fikra_no, durum, mulga_skoru,
                         effective_date, expiry_date,
                         durum_kaynak_kanun, durum_kaynak_rg,
                         son_kontrol, kontrol_kaynagi)
                    VALUES
                        (%s, %s, %s, %s, %s,
                         %s, %s,
                         %s, %s,
                         NOW(), %s)
                    ON CONFLICT (kanun_no, madde_no, fikra_no)
                    DO UPDATE SET
                        durum               = EXCLUDED.durum,
                        mulga_skoru         = EXCLUDED.mulga_skoru,
                        expiry_date         = EXCLUDED.expiry_date,
                        durum_kaynak_kanun  = EXCLUDED.durum_kaynak_kanun,
                        durum_kaynak_rg     = EXCLUDED.durum_kaynak_rg,
                        son_kontrol         = NOW(),
                        son_degisim         = CASE
                            WHEN norm_durum_cache.durum != EXCLUDED.durum
                            THEN NOW() ELSE norm_durum_cache.son_degisim END,
                        kontrol_kaynagi     = EXCLUDED.kontrol_kaynagi
                """, (
                    kanun_no,
                    madde_no,
                    kwargs.get("fikra_no"),
                    durum,
                    mulga_skoru,
                    kwargs.get("effective_date"),
                    kwargs.get("expiry_date"),
                    kwargs.get("durum_kaynak_kanun"),
                    kwargs.get("durum_kaynak_rg"),
                    kwargs.get("kontrol_kaynagi", "gece_bekcisi"),
                ))
                conn.commit()

    def bulk_set(self, kayitlar: list[dict]):
        """Toplu yazma — Gece Bekçisi sonrası için."""
        with self._conn() as conn:
            with conn.cursor() as cur:
                execute_values(cur, """
                    INSERT INTO norm_durum_cache
                        (kanun_no, madde_no, fikra_no, durum, mulga_skoru,
                         expiry_date, durum_kaynak_kanun, son_kontrol, kontrol_kaynagi)
                    VALUES %s
                    ON CONFLICT (kanun_no, madde_no, fikra_no)
                    DO UPDATE SET
                        durum = EXCLUDED.durum,
                        mulga_skoru = EXCLUDED.mulga_skoru,
                        expiry_date = EXCLUDED.expiry_date,
                        durum_kaynak_kanun = EXCLUDED.durum_kaynak_kanun,
                        son_kontrol = NOW()
                """, [
                    (
                        k["kanun_no"], k.get("madde_no"), k.get("fikra_no"),
                        k["durum"], k.get("mulga_skoru", 1.0),
                        k.get("expiry_date"), k.get("durum_kaynak_kanun"),
                        "gece_bekcisi"
                    )
                    for k in kayitlar
                ])
                conn.commit()
```

---

## 15. Qdrant Migration Scripti

Mevcut ETL pipeline'ından üretilen chunk'lar yeni temporal alanlar olmadan
Qdrant'a yazılmış durumda. Sıfırdan yeniden üretmek yerine `set_payload()`
çağrısıyla mevcut koleksiyonu migrate et.

### 15.1 Migration Stratejisi

```
Seçenek A — Yeniden ETL (Temiz ama Yavaş)
   Tüm ham dokümanları yeniden işle.
   Avantaj: Tüm alanlar dolu, tutarlı.
   Dezavantaj: Binlerce dosya → günler sürebilir.

Seçenek B — Payload Patch (Hızlı ama Eksik Başlar)
   Mevcut chunk'lara yeni alanları ekle, değerleri sonra doldur.
   Avantaj: Dakikalar içinde tamamlanır.
   Dezavantaj: norm_id, kanun_no gibi alanlar otomatik tahmin
              edilmeli (hatalı olabilir, düzeltilmeli).

→ Önerilen: Seçenek B ile başla, yüksek değerli kanunları Seçenek A ile yeniden işle.
```

### 15.2 Tam Migration Scripti

```python
#!/usr/bin/env python3
"""
migrate_qdrant_temporal.py
─────────────────────────────────────────────────────────────────────
Mevcut Qdrant koleksiyonunu temporal/durum alanlarıyla zenginleştirir.

Çalıştırma:
    python migrate_qdrant_temporal.py --collection mevzuat --dry-run
    python migrate_qdrant_temporal.py --collection mevzuat --batch 500
"""

import argparse
import json
import re
import logging
from tqdm import tqdm
from qdrant_client import QdrantClient
from qdrant_client.models import Filter, FieldCondition, MatchValue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logger = logging.getLogger("migrate_qdrant")

# ─── Kanun numarası tahmin fonksiyonu ────────────────────────────────────────
def tahmin_kanun_no(title: str, source_path: str) -> tuple[str | None, str | None]:
    """
    Mevcut title ve source_path'ten kanun_no ve madde_no tahmini yap.
    Returns: (kanun_no, madde_no)
    """
    # source_path'ten: "kanunlar/5237_tck_mad17.jsonl" → ("5237", "17")
    path_match = re.search(
        r"[/_](\d{3,5})[/_].*?(?:mad|madde)[_]?(\d+)",
        source_path, re.IGNORECASE
    )
    if path_match:
        return path_match.group(1), path_match.group(2)

    # Başlıktan: "5237 sayılı TCK Madde 17" → ("5237", "17")
    title_match = re.search(
        r"(\d{3,5})\s+sayılı.*?(?:Madde|MADDE)\s+(\d+)",
        title, re.IGNORECASE
    )
    if title_match:
        return title_match.group(1), title_match.group(2)

    # Sadece kanun no: "5237 sayılı" → ("5237", None)
    kanun_match = re.search(r"(\d{3,5})\s+sayılı", title, re.IGNORECASE)
    if kanun_match:
        return kanun_match.group(1), None

    return None, None


def migrate_collection(
    qdrant_url: str,
    collection: str,
    batch_size: int = 500,
    dry_run: bool = False,
    only_missing: bool = True
):
    """
    Qdrant koleksiyonundaki tüm point'lere temporal metadata ekle.
    """
    client = QdrantClient(url=qdrant_url)

    # Toplam sayıyı öğren
    info = client.get_collection(collection)
    total = info.points_count
    logger.info(f"Toplam {total} chunk migrate edilecek.")

    offset = None
    migrated = 0
    skipped  = 0

    pbar = tqdm(total=total)

    while True:
        # Batch çek
        points, next_offset = client.scroll(
            collection_name=collection,
            offset=offset,
            limit=batch_size,
            with_payload=True,
            with_vectors=False,
            scroll_filter=Filter(
                must_not=[
                    FieldCondition(key="durum", match=MatchValue(value="yürürlükte"))
                ]
            ) if only_missing else None
        )

        if not points:
            break

        updates = []
        for point in points:
            payload = point.payload or {}
            meta    = payload.get("metadata", {})

            # Zaten migrate edilmiş mi?
            if only_missing and meta.get("durum"):
                skipped += 1
                pbar.update(1)
                continue

            # Kanun no / madde no tahmin
            kanun_no, madde_no = tahmin_kanun_no(
                title=meta.get("title", ""),
                source_path=meta.get("source_path", "")
            )

            # Norm ID oluştur
            norm_id = f"{kanun_no}_{madde_no}" if kanun_no and madde_no else kanun_no

            # Geçici madde mi?
            text = payload.get("text", "")
            is_gecici = bool(re.search(r"GEÇİCİ\s+MADDE", text, re.IGNORECASE))
            norm_turu = "gecici_madde" if is_gecici else "kanun_maddesi"

            # Yeni payload alanları
            yeni_alanlar = {
                "metadata.norm_id":         norm_id,
                "metadata.kanun_no":        kanun_no,
                "metadata.madde_no":        madde_no,
                "metadata.fikra_no":        None,
                "metadata.norm_turu":       norm_turu,
                "metadata.effective_date":  meta.get("date"),
                "metadata.expiry_date":     None,
                "metadata.versiyon":        1,
                "metadata.durum":           "yürürlükte",
                "metadata.mulga_skoru":     1.0,
                "metadata.uyarilar":        [],
                "metadata.rg_sayi":         meta.get("rg_sayi"),
                "metadata.rg_tarih":        meta.get("date"),
            }

            updates.append((point.id, yeni_alanlar))

        if not dry_run and updates:
            # Qdrant set_payload toplu gönderim
            for point_id, alanlar in updates:
                client.set_payload(
                    collection_name=collection,
                    payload=alanlar,
                    points=[point_id]
                )

        migrated += len(updates)
        pbar.update(len(points))

        if next_offset is None:
            break
        offset = next_offset

    pbar.close()
    logger.info(
        f"Migration tamamlandı. Migrate: {migrated}, Atlandı: {skipped}, "
        f"{'DRY RUN — hiçbir şey yazılmadı' if dry_run else 'YAZILDI'}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qdrant-url",  default="http://localhost:6333")
    parser.add_argument("--collection",  default="mevzuat")
    parser.add_argument("--batch",       type=int, default=500)
    parser.add_argument("--dry-run",     action="store_true")
    parser.add_argument("--all",         action="store_true",
                        help="Zaten migrate edilmişleri de yeniden işle")
    args = parser.parse_args()

    migrate_collection(
        qdrant_url=args.qdrant_url,
        collection=args.collection,
        batch_size=args.batch,
        dry_run=args.dry_run,
        only_missing=not args.all,
    )
```

---

## 16. Mulga Skoru Algoritması — Tam Implementasyon

Bölüm 9.2'de `hesapla_mulga_skoru()` çağrısı vardı ama implementasyon yoktu.
Skor 0.0 (kesinlikle geçersiz) ile 1.0 (kesinlikle geçerli) arasında.

### 16.1 Skor Bileşenleri

```
MULGA SKORU = w1 × norm_skoru
            + w2 × içtihat_zinciri_skoru
            + w3 × tarih_uyumu_skoru
            + w4 × mahkeme_hiyerarşi_bonusu

Ağırlıklar (toplamı 1.0):
  w1 = 0.50   ← Normun kendisi mülga mı? (En kritik)
  w2 = 0.25   ← Kararın dayandığı normatif zincir ne kadar sağlam?
  w3 = 0.15   ← Karar tarihi ile norm değişikliği tarihi uyumlu mu?
  w4 = 0.10   ← Karar hangi mahkemeden? (Yargıtay HGK > Daire > BAM)
```

### 16.2 Her Bileşenin Hesabı

```python
from dataclasses import dataclass
from datetime import date
from typing import Optional

@dataclass
class KararSkorBilesi:
    karar_id:              str
    karar_tarih:           str
    karar_turu:            str     # "hgk" | "cgk" | "ibk" | "daire" | "bam"
    dayandigi_normlar:     list    # [{"norm_id", "birincil", "durum", "expiry_date"}]
    ibk_ile_baglanmis:     bool = False
    aym_ile_desteklenmis:  bool = False


def hesapla_mulga_skoru(bilesi: KararSkorBilesi) -> tuple[float, list[str]]:
    """
    Kararın mulga skorunu ve açıklama listesini döndür.
    Returns: (skor: float, uyarilar: list[str])
    """
    uyarilar = []

    # ─── Bileşen 1: Norm Skoru ────────────────────────────────────────────────
    # Birincil dayanak normun durumuna göre

    norm_skoru = 1.0
    birincil_normlar = [n for n in bilesi.dayandigi_normlar if n.get("birincil")]

    if not birincil_normlar:
        norm_skoru = 0.8  # Dayanak belirsiz
        uyarilar.append("Birincil hukuki dayanak tespit edilemedi.")
    else:
        for norm in birincil_normlar:
            durum = norm.get("durum", "yürürlükte")

            if durum == "mülga":
                # Karar tarihinde norm geçerli miydi?
                karar_dt = date.fromisoformat(bilesi.karar_tarih)
                expiry = norm.get("expiry_date")

                if expiry:
                    expiry_dt = date.fromisoformat(expiry)
                    if karar_dt < expiry_dt:
                        # Karar, mülga olmadan önce verildi → Tarihsel olarak geçerli
                        norm_skoru = min(norm_skoru, 0.6)
                        uyarilar.append(
                            f"Norm {norm['norm_id']}: Karar tarihinde ({bilesi.karar_tarih}) "
                            f"geçerliydi, ancak {expiry} tarihinde mülga oldu. "
                            f"Kararın günümüzdeki uygulanabilirliği sorgulanabilir."
                        )
                    else:
                        # Karar zaten mülga normdan sonra verilmiş — ciddi sorun
                        norm_skoru = min(norm_skoru, 0.1)
                        uyarilar.append(
                            f"Norm {norm['norm_id']} mülgadır ({expiry}). "
                            f"Bu karara dayanak olarak kullanılamaz."
                        )
                else:
                    norm_skoru = min(norm_skoru, 0.2)
                    uyarilar.append(f"Norm {norm['norm_id']} mülgadır.")

            elif durum == "iptal_edildi":
                norm_skoru = min(norm_skoru, 0.15)
                uyarilar.append(
                    f"Norm {norm['norm_id']} AYM tarafından iptal edilmiştir."
                )

            elif durum == "erteleme_doneminde":
                norm_skoru = min(norm_skoru, 0.55)
                uyarilar.append(
                    f"Norm {norm['norm_id']} yakında iptal edilecek (erteleme döneminde)."
                )

            elif durum == "değiştirildi":
                norm_skoru = min(norm_skoru, 0.7)
                uyarilar.append(
                    f"Norm {norm['norm_id']} değiştirilmiştir. Güncel metin farklı olabilir."
                )

    # ─── Bileşen 2: İçtihat Zinciri Skoru ────────────────────────────────────
    ictihat_skoru = 1.0

    if bilesi.ibk_ile_baglanmis:
        ictihat_skoru = 1.0  # İBK bağlar, en güçlü
    elif bilesi.karar_turu in ("hgk", "cgk"):
        ictihat_skoru = 0.9
    elif bilesi.karar_turu == "daire":
        ictihat_skoru = 0.75
    elif bilesi.karar_turu == "bam":
        ictihat_skoru = 0.65
    else:
        ictihat_skoru = 0.5

    # ─── Bileşen 3: Tarih Uyumu Skoru ────────────────────────────────────────
    tarih_skoru = 1.0
    karar_dt = date.fromisoformat(bilesi.karar_tarih)
    gun_fark = (date.today() - karar_dt).days

    # Eski kararlar için bozulma: 10 yıldan eski = skor düşmeye başlar
    if gun_fark > 3650:       # 10 yıl+
        tarih_skoru = 0.7
    elif gun_fark > 1825:     # 5-10 yıl
        tarih_skoru = 0.85

    # Karar, bilinen bir içtihat değişikliğinden önce mi?
    # (Bu bilgi Neo4j'dan gelir — şimdilik basit hesap)

    # ─── Bileşen 4: Mahkeme Hiyerarşi Bonusu ─────────────────────────────────
    HIYERARSI_BONUS = {
        "ibk":   0.10,
        "hgk":   0.08,
        "cgk":   0.08,
        "daire": 0.05,
        "bam":   0.02,
        "bim":   0.02,
    }
    hiyerarsi_bonusu = HIYERARSI_BONUS.get(bilesi.karar_turu, 0.0)

    # AYM veya AİHM desteği var mı?
    if bilesi.aym_ile_desteklenmis:
        hiyerarsi_bonusu = min(hiyerarsi_bonusu + 0.05, 0.10)

    # ─── Final Skor ───────────────────────────────────────────────────────────
    skor = (
        0.50 * norm_skoru       +
        0.25 * ictihat_skoru    +
        0.15 * tarih_skoru      +
        0.10 * hiyerarsi_bonusu * 10  # bonus 0-0.1 aralığında, normalize
    )
    skor = round(min(max(skor, 0.0), 1.0), 2)

    return skor, uyarilar
```

---

## 17. KHK ve CBK — Özel Norm Hiyerarşisi

### 17.1 Türk Hukukunda KHK/CBK Nedir ve Neden Özel

```
NORM HİYERARŞİSİ (üstten alta doğru bağlayıcılık):

1. ANAYASA (2709)
   ↓ AYM denetimine tabi
2. KANUN (TBMM)     | CBK (Cumhurbaşkanlığı Kararnamesi) — PARALLEL
   ↓                    ↓ Sadece yürütmeyi düzenleyebilir, hakları kısıtlayamaz
   ↓                    ↓ Kanunla düzenlenen alanlara giremez
3. YÖNETMELİK (Cumhurbaşkanı veya Bakanlar)
4. TEBLİĞ / GENELGE / SİRKÜLER

NOT 1: KHK (olağanüstü hal KHK'ları) 2017 öncesine ait.
       AYM 2017 sonrası KHK'larla ilgili farklı içtihat geliştirdi.

NOT 2: CBK, kanunla çeliştiğinde kanun üstün gelir (AY md.104).
       Bu pratik olarak örtülü ilgaya benzer — insan kontrolü gerekli.

NOT 3: OHAL KHK'ları (2016-2018 dönemi) → özgün AYM denetimi koşulları var.
```

### 17.2 KHK/CBK Tespit Regex'leri

```python
RE_CBK = re.compile(
    r"""
    (?:
        Cumhurbaşkanlığı\s+Kararnamesi\s+|
        Cumhurbaşkanlığı\s+Kararname(?:si)?\s+|
        CBK\s*[–\-]?\s*
    )
    (?:No\s*[.:]?\s*)?(\d+)           # CBK numarası
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_KHK = re.compile(
    r"""
    (?:
        (?:Olağanüstü\s+Hal\s+)?
        Kanun\s+Hükmünde\s+Kararnamen?(?:in)?\s+|
        KHK\s+
    )
    (?:No\s*[.:]?\s*)?(\d+)
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_OHAL_KHK = re.compile(
    r"(?:OHAL|Olağanüstü\s+Hal)\s+Kanun\s+Hükmünde\s+Kararnamen?",
    re.IGNORECASE
)


def norm_turu_belirle(kanun_no: str, baslik: str, rg_kategori: str) -> str:
    """
    Norm türünü birden fazla kaynağa bakarak belirle.
    """
    # RG kategorisi en güvenilir kaynak
    if rg_kategori == "cbk":
        return "cbk"
    if rg_kategori == "kanun":
        return "kanun"
    if rg_kategori == "yonetmelik":
        return "yonetmelik"

    # Başlıktan kontrol
    if RE_OHAL_KHK.search(baslik):
        return "ohal_khk"
    if RE_KHK.search(baslik):
        return "khk"
    if RE_CBK.search(baslik):
        return "cbk"

    # Kanun numarası aralığı:
    # 700+ numaralı "kanunlar" aslında CBK olabilir (CBK numaraları 1'den başlıyor)
    try:
        no = int(kanun_no)
        if 1 <= no <= 100:
            return "cbk"  # İlk 100 CBK
        if 668 <= no <= 700:
            return "ohal_khk"  # OHAL KHK'ları
    except ValueError:
        pass

    return "kanun"  # Default
```

### 17.3 CBK — Kanunla Çelişme Durumu

```python
def check_cbk_kanun_celismesi(cbk_no: str, graph_client) -> list[dict]:
    """
    Belirli bir CBK'nın kanunla çelişen maddeleri var mı?
    Neo4j sorgusuna dayalı — manuel inceleme gerektiren durumları döndür.
    """
    result = graph_client.query("""
        MATCH (cbk:Kanun {no: $cbk_no, tur: 'cbk'})
        -[:ICERIYOR]->(cbk_madde:KanunMaddesi)
        MATCH (kanun:Kanun {tur: 'kanun'})
        -[:ICERIYOR]->(kanun_madde:KanunMaddesi)
        WHERE kanun_madde.konu_etiket = cbk_madde.konu_etiket  // aynı konuyu düzenliyor
          AND kanun.no <> cbk_no
          AND kanun_madde.effective_date < cbk_madde.effective_date  // kanun önce
        RETURN
            cbk_madde.id     AS cbk_norm,
            kanun_madde.id   AS kanun_norm,
            kanun.no         AS kanun_no,
            kanun_madde.metin[:200] AS kanun_metni
        LIMIT 50
    """, cbk_no=cbk_no)

    if not result:
        return []

    return [
        {
            "cbk_norm":   row["cbk_norm"],
            "kanun_norm": row["kanun_norm"],
            "kanun_no":   row["kanun_no"],
            "uyari":      f"CBK {cbk_no} ile {row['kanun_no']} sayılı Kanun aynı konuyu düzenliyor. "
                          f"Çelişme durumunda Kanun üstün gelir (AY md.104). İnsan doğrulaması önerilir.",
            "aksiyon":    "insan_kontrolu_gerekli"
        }
        for row in result
    ]
```

---

## 18. Yönetmelik / Tebliğ / Genelge Temporal Katmanı

### 18.1 Alt Düzey Normlar Neden Farklı

Kanunların aksine yönetmelikler, tebliğler ve genelgeler:
- Yayımlayan kurumun iç kararıyla değişebilir (TBMM sürecine gerek yok)
- Çok daha sık değişir (bazen ayda bir)
- "Konsolide metin" mevzuat.gov.tr'de her zaman güncellenmeyebilir
- Bazıları RG'de yayımlanmaz (sadece kurumun web sitesinde duyurulur)

```
DEĞİŞİM SIKLIĞI (ortalama yıllık revizyon):
Kanun:          0.3 kez/yıl   ← nadir
KHK/CBK:        1.2 kez/yıl
Yönetmelik:     2.1 kez/yıl
Tebliğ:         4.5 kez/yıl   ← sık
Genelge:        8.0 kez/yıl   ← çok sık, bazısı RG'de bile yayımlanmaz
Sirkü:         12.0 kez/yıl
```

### 18.2 Kaynak Stratejisi

```python
# Her norm türü için güvenilir kaynak ve kontrol sıklığı
NORM_KAYNAK_STRATEJISI = {
    "kanun": {
        "kaynak":          "mevzuat_gov_tr",
        "kontrol_siklik":  30,   # gün — aylık yeterli
        "otomatik":        True,
        "aciklama":        "Değişiklikler her zaman RG'de yayımlanır."
    },
    "cbk": {
        "kaynak":          "mevzuat_gov_tr",
        "kontrol_siklik":  30,
        "otomatik":        True,
        "aciklama":        "CBK değişiklikleri RG'de yayımlanır."
    },
    "yonetmelik": {
        "kaynak":          "mevzuat_gov_tr",
        "kontrol_siklik":  7,    # haftalık — daha sık değişir
        "otomatik":        True,
        "aciklama":        "Yönetmelikler RG'de yayımlanır ama sık değişir."
    },
    "teblig": {
        "kaynak":          "kurum_websitesi_ve_rg",
        "kontrol_siklik":  3,    # 3 günde bir
        "otomatik":        False,  # kurum sitesi scraping gerekir
        "aciklama":        "Bazı tebliğler RG'de yayımlanmaz. Kurum sitesini de kontrol et."
    },
    "genelge": {
        "kaynak":          "kurum_websitesi",
        "kontrol_siklik":  1,    # günlük
        "otomatik":        False,
        "aciklama":        "Genelgeler çoğunlukla RG'de yayımlanmaz. Kurum sitesinden takip et."
    },
    "sirkueler": {
        "kaynak":          "gib_veya_kurum",
        "kontrol_siklik":  1,
        "otomatik":        False,
        "aciklama":        "GİB sirküler günlük izleme gerektirir."
    }
}

def get_guven_skoru_norm_turu(norm_turu: str, son_kontrol_gun: int) -> float:
    """
    Norm türü ve son kontrol tarihine göre güvenilirlik skoru.
    son_kontrol_gun: son kontrol üzerinden kaç gün geçti?
    """
    strateji = NORM_KAYNAK_STRATEJISI.get(norm_turu, {})
    kontrol_siklik = strateji.get("kontrol_siklik", 7)

    # Gecikme oranı: 0 gecikme = tam güven, 2× gecikme = yarı güven
    gecikme_orani = son_kontrol_gun / kontrol_siklik
    guven = max(0.3, 1.0 - (gecikme_orani - 1.0) * 0.2)

    return round(min(guven, 1.0), 2)
```

---

## 19. Tam RAG Sorgu Pipeline'ı — Baştan Sona

### 19.1 Akış Şeması

```
KULLANICI SORGUSU
        │
        ▼
  ① Niyeti Analiz Et (LLM)
     → Hangi kanun/madde soruluyor?
     → Zaman bağlamı var mı? ("2015 itibarıyla", "bugün itibarıyla")
     → Emsal mi arıyor, norm mı arıyor?
        │
        ▼
  ② Temporal Bağlamı Belirle
     → Sorgu tarihi: bugün mü, geçmişte mi?
        │
        ▼
  ③ Qdrant'ta Vektör Araması
     → Embedding oluştur
     → Filter: effective_date <= sorgu_tarihi
     → Filter: expiry_date IS NULL OR expiry_date > sorgu_tarihi
     → top_k=20 döndür
        │
        ▼
  ④ PostgreSQL Cache Kontrolü
     → Her chunk'ın norm_id'si için cache'e bak
     → Cache miss → Neo4j sorgusu → Cache'e yaz
        │
        ▼
  ⑤ Uyarı Enjeksiyonu
     → inject_mulga_uyarilari() çağır
     → Kritik uyarılı chunk'ları üste al
        │
        ▼
  ⑥ Re-ranking (Opsiyonel)
     → mulga_skoru × semantic_score
        │
        ▼
  ⑦ LLM'e Gönder (Guardrail prompt dahil)
        │
        ▼
  ⑧ Yanıt + Kaynak + Uyarılar
```

### 19.2 Tam Sorgu Fonksiyonu

```python
from qdrant_client import QdrantClient
from qdrant_client.models import Filter, FieldCondition, Range, DatetimeRange
from datetime import date as date_cls
from typing import Optional
import numpy as np

async def rag_sorgula(
    soru: str,
    sorgu_tarihi: Optional[str] = None,
    top_k: int = 10,
    min_mulga_skoru: float = 0.3,   # Bu skorun altındaki chunk'ları atla
    embedding_model=None,           # Embedding fonksiyonu
    qdrant_client: QdrantClient = None,
    pg_cache: NormDurumCache = None,
    collection: str = "mevzuat"
) -> dict:
    """
    Temporal farkındalıklı tam RAG sorgu pipeline'ı.
    """
    sorgu_tarihi = sorgu_tarihi or date_cls.today().isoformat()

    # ─── Adım 1: Niyeti analiz et ─────────────────────────────────────────────
    # (LLM çağrısı — implementasyon ayrı, burada varsayılan)
    # intent = await analyze_intent(soru)
    # sorgu_tarihi_override = intent.get("zaman_baglami") or sorgu_tarihi

    # ─── Adım 2: Embedding ────────────────────────────────────────────────────
    query_vector = embedding_model.encode(soru).tolist()

    # ─── Adım 3: Qdrant araması — temporal filtre ile ─────────────────────────
    temporal_filter = Filter(
        must=[
            # Norm bu tarihte yürürlüğe girmişti
            FieldCondition(
                key="metadata.effective_date",
                range=Range(lte=sorgu_tarihi)
            ),
        ],
        should=[
            # Ya expiry_date yoktur (hâlâ yürürlükte)
            FieldCondition(key="metadata.expiry_date", match=MatchValue(value=None)),
            # Ya da expiry_date sorgu tarihinden sonradır
            FieldCondition(
                key="metadata.expiry_date",
                range=Range(gte=sorgu_tarihi)
            ),
        ]
    )

    hits = qdrant_client.search(
        collection_name=collection,
        query_vector=query_vector,
        query_filter=temporal_filter,
        limit=top_k * 2,  # Uyarılardan sonra filtreleyeceğiz, fazla al
        with_payload=True
    )

    # ─── Adım 4: Cache kontrolü ve payload zenginleştirme ────────────────────
    zenginlestirilmis = []
    for hit in hits:
        meta = hit.payload.get("metadata", {})
        kanun_no = meta.get("kanun_no")
        madde_no = meta.get("madde_no")

        if kanun_no:
            # Önce cache'e bak
            cached = pg_cache.get(kanun_no, madde_no) if pg_cache else None

            if cached:
                # Cache'deki güncel durumu payload'a yansıt
                meta["durum"]       = cached["durum"]
                meta["mulga_skoru"] = float(cached["mulga_skoru"])
                meta["expiry_date"] = str(cached["expiry_date"]) if cached.get("expiry_date") else None
            # Cache miss durumunda payload'daki mevcut değerleri kullan

        zenginlestirilmis.append({
            "chunk_id":    hit.id,
            "score":       hit.score,
            "text":        hit.payload.get("text", ""),
            "metadata":    meta,
        })

    # ─── Adım 5: Uyarı enjeksiyonu ───────────────────────────────────────────
    annotated = inject_mulga_uyarilari(zenginlestirilmis)

    # ─── Adım 6: Re-ranking (mulga skoru × semantic skor) ────────────────────
    def birlesik_skor(chunk: dict) -> float:
        semantic = chunk.get("score", 0.5)
        mulga    = chunk.get("metadata", {}).get("mulga_skoru", 1.0)
        # Mulga skoru < 0.3 ise chunk'ı büyük ölçüde cezalandır
        ceza = 0.1 if mulga < 0.3 else (0.5 if mulga < 0.7 else 1.0)
        return semantic * ceza

    annotated.sort(key=birlesik_skor, reverse=True)

    # Minimum skoru geçemeyenleri çıkar (ama uyarı olarak notla)
    gosterilecek = []
    atlanmis    = []
    for chunk in annotated:
        m_skor = chunk.get("metadata", {}).get("mulga_skoru", 1.0)
        if m_skor < min_mulga_skoru and chunk.get("_uyari_seviyesi") == "KRITIK":
            atlanmis.append(chunk)
        else:
            gosterilecek.append(chunk)

    # Nihai top_k
    gosterilecek = gosterilecek[:top_k]

    # ─── Adım 7 & 8: Yanıt paketi hazırla ───────────────────────────────────
    return {
        "soru":          soru,
        "sorgu_tarihi":  sorgu_tarihi,
        "kaynaklar":     gosterilecek,
        "atlanmis":      atlanmis,       # LLM'e gitmeyen mülga chunk'lar
        "kritik_uyari":  any(
            c.get("_uyari_seviyesi") in ("KRITIK", "YUKSEK")
            for c in gosterilecek
        ),
        "sistem_notu":   (
            f"ÖNEMLİ: {len(atlanmis)} kaynak mülga/iptal olduğu için "
            f"yanıta dahil edilmedi."
        ) if atlanmis else None,
    }
```

### 19.3 Geçmişe Yönelik Sorgu Desteği

```python
def parse_zaman_baglami(soru: str) -> Optional[str]:
    """
    Soru metninden zaman bağlamı çıkar.

    "2015 yılında İş Kanunu'nun fesih bildirimi nasıldı?"
    → "2015-12-31"

    "Bu karar verildiğinde yürürlükte olan mevzuat neydi?"
    → None (LLM'den karar tarihini öğren)
    """
    # "YYYY yılında/itibarıyla"
    m = re.search(r"(\d{4})\s+(?:yılında|yılı\s+itibarıyla)", soru)
    if m:
        yil = m.group(1)
        return f"{yil}-12-31"

    # "DD.MM.YYYY itibarıyla" veya "tarihinde"
    m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", soru)
    if m:
        gun, ay, yil = m.group(1), m.group(2), m.group(3)
        return f"{yil}-{ay.zfill(2)}-{gun.zfill(2)}"

    return None  # Bugün geçerli olanı getir
```

---

## 20. Deployment ve Operasyon

### 20.1 Servis Mimarisi

```
┌─────────────────────────────────────────────────────────────────────┐
│                    SPECTER.AI PROD MİMARİSİ                         │
├──────────────────────────────┬──────────────────────────────────────┤
│ API Katmanı                  │ Veri Katmanı                         │
│ (FastAPI / uvicorn)          │                                       │
│                              │  ┌─────────────────┐                 │
│  POST /query                 │  │   Qdrant         │ Vector search   │
│    ↓                         │  │   :6333          │ + payload filter│
│  rag_sorgula()               │  └─────────────────┘                 │
│    ↓                         │  ┌─────────────────┐                 │
│  inject_mulga_uyarilari()    │  │   Neo4j          │ Graph + skor    │
│    ↓                         │  │   :7687          │ hesaplama       │
│  LLM (Claude)                │  └─────────────────┘                 │
│                              │  ┌─────────────────┐                 │
├──────────────────────────────┤  │   PostgreSQL     │ Cache + log     │
│ Arka Plan Servisleri         │  │   :5432          │                 │
│                              │  └─────────────────┘                 │
│  Gece Bekçisi (cron 00:01)   │                                       │
│  mevzuat.gov.tr Doğrulayıcı  │                                       │
│  (cron her ayın 1'i)         │                                       │
│  Qdrant Migrator (bir kere)  │                                       │
└──────────────────────────────┴──────────────────────────────────────┘
```

### 20.2 Docker Compose

```yaml
# docker-compose.yml
version: "3.9"

services:
  api:
    build: ./api
    ports: ["8000:8000"]
    environment:
      QDRANT_URL:   http://qdrant:6333
      NEO4J_URI:    bolt://neo4j:7687
      PG_DSN:       postgresql://specter:specter@postgres:5432/specter
    depends_on: [qdrant, neo4j, postgres]

  gece_bekcisi:
    build: ./gece_bekcisi
    environment:
      QDRANT_URL:   http://qdrant:6333
      NEO4J_URI:    bolt://neo4j:7687
      PG_DSN:       postgresql://specter:specter@postgres:5432/specter
    # Cron'u container içinde yönet:
    command: ["cron", "-f"]
    volumes:
      - ./cron/gece_bekcisi_cron:/etc/cron.d/gece_bekcisi
      # İçerik: "1 0 * * * /usr/local/bin/python /app/gece_bekcisi.py >> /var/log/bekcisi.log 2>&1"

  qdrant:
    image: qdrant/qdrant:v1.9.0
    ports: ["6333:6333"]
    volumes: ["qdrant_data:/qdrant/storage"]

  neo4j:
    image: neo4j:5.18
    ports: ["7687:7687", "7474:7474"]
    environment:
      NEO4J_AUTH: neo4j/specter_secret
      NEO4JLABS_PLUGINS: '["apoc", "graph-data-science"]'
    volumes: ["neo4j_data:/data"]

  postgres:
    image: postgres:16
    environment:
      POSTGRES_DB:       specter
      POSTGRES_USER:     specter
      POSTGRES_PASSWORD: specter_secret
    volumes: ["pg_data:/var/lib/postgresql/data"]

volumes:
  qdrant_data:
  neo4j_data:
  pg_data:
```

### 20.3 İzleme Metrikleri

```python
# Her Gece Bekçisi çalışmasından sonra bu metrikleri Prometheus/Grafana'ya gönder
IZLEME_METRIKLERI = {

    # ─── Sağlık Metrikleri ─────────────────────────────────────────────────
    "gece_bekcisi_son_calisma_epoch":
        "Son başarılı çalışma zamanı (Unix epoch)",

    "gece_bekcisi_hata_sayisi":
        "Son 7 günde kaç hata oluştu",

    # ─── Değişiklik Hacimleri ──────────────────────────────────────────────
    "gunluk_mulga_tespit_sayisi":
        "O gün kaç norm mülga tespit edildi",

    "gunluk_degisiklik_tespit_sayisi":
        "O gün kaç değişiklik tespit edildi",

    "gunluk_aym_iptal_sayisi":
        "O gün kaç AYM iptali işlendi",

    # ─── Veri Kalitesi ─────────────────────────────────────────────────────
    "mulga_norm_orani":
        "Toplam normlarda mülga oranı (%)",

    "belirsiz_durum_sayisi":
        "durum='belirsiz' olan norm sayısı — düşmeli",

    "reskorlanan_karar_sayisi":
        "Bugün mulga_skoru güncellenen karar sayısı",

    "dusuk_skorlu_karar_sayisi":
        "mulga_skoru < 0.5 olan toplam karar — artıyorsa kötü işaret",

    # ─── Cache Sağlığı ─────────────────────────────────────────────────────
    "cache_hit_orani":
        "RAG sorgularında cache hit oranı (%) — yüksek olmalı",

    "cache_stale_sayisi":
        "Son kontrolü 30+ gün geçen cache kayıtları",
}
```

---

## 21. Sıkça Karşılaşılan Hatalar ve Çözümleri

### 21.1 Regex Yanlış Eşleşme (False Positive)

```
Problem: "Bu Kanunun 17. maddesi yürürlüğe girmesinden itibaren..."
         → Regex "yürürlüğe" kelimesini yanlış yakaladı.

Neden: "yürürlüğe girmek" (yürürlük başlangıcı) ile
       "yürürlükten kalkmak" (mülga) kavramları benzer lexik yapıda.

Çözüm:
```

```python
# Mevcut MULGA_FIIL pattern'ine negatif lookbehind ekle
MULGA_FIIL_SAFE = r"""
    (?<!\bve\s)         # "ve yürürlükten kaldırılmıştır" tuzağı
    (?<!girmesinden\s)  # "yürürlüğe girmesinden"
    (?:
        yürürlükten\s+kaldırılmıştır|
        yürürlükten\s+kaldırılmış(?:tır)?|
        mülga\s+edilmiştir|
        mülgadır
    )
"""
```

### 21.2 Aynı Kanun Numarasının Birden Fazla Türde Kullanılması

```
Problem: 488 sayılı → Damga Vergisi Kanunu mu?
                       Yoksa 488 No'lu KHK mi?

Çözüm: norm_turu alanını kullan + RG kategorisiyle çapraz kontrol
```

```python
def resolve_kanun_belirsizligi(kanun_no: str, rg_tarih: str) -> str:
    """
    Aynı numarayla birden fazla norm varsa tarih+tür bazlı seç.
    """
    # 488 sayılı Damga Vergisi Kanunu → 1964 tarihli
    # Eğer 1964'den önceki bir kanunsa ve numarası 488 ise → DVK
    if kanun_no == "488" and rg_tarih < "1964-07-01":
        return "khk"  # Erken dönem KHK olabilir
    elif kanun_no == "488":
        return "kanun"  # Damga Vergisi Kanunu
    return "kanun"  # Default
```

### 21.3 Değişiklik Silsilesi — Hangi Versiyon Hangi Kararı Destekliyor

```
Problem:
  Kanun A → V1 (2003) → V2 (2010) → V3 (2018)
  Karar 1 (2005): V1'e dayanıyor → bugün ne söylüyor?
  Karar 2 (2014): V2'ye dayanıyor → V3 değiştirince ne oldu?
  Karar 3 (2022): V3'e dayanıyor → güncel

Çözüm: Karar tarihi + norm effective/expiry date karşılaştırması.
       Karar hangi versiyona DAYANDIĞINI tespit et.
```

```cypher
// Karar tarihinde aktif versiyonu bul
MATCH (k:YargitayKarari {id: "karar_2014_xxxxx"})
MATCH (m:KanunMaddesi)
WHERE m.kanun_no = "4857"
  AND m.madde_no = "17"
  AND m.effective_date <= k.tarih
  AND (m.expiry_date IS NULL OR m.expiry_date > k.tarih)
CREATE (k)-[:DAYANIR {
    madde_no:          "17",
    birincil_dayanak:  true,
    versiyona_dayanak: m.id    // hangi versiyona dayandığı
}]->(m)
```

---

---

## 22. Karar Metinlerinden Norm Referansı Çıkarımı (DAYANIR Edge Üretimi)

Bu bölüm olmadan Neo4j graph'ı boştur. Her Yargıtay/Danıştay kararının
hangi kanun maddelerine dayandığını bulmak zorundayız — sadece o zaman
"bu norm mülga oldu, bu kararlar etkilendi" bağlantısı kurulabilir.

### 22.1 Karar Metinlerindeki Referans Formları

```
FORM 1 — Direkt atıf:
"4857 sayılı İş Kanununun 17. maddesi uyarınca..."
"İş Kanunu'nun 17/3. fıkrası kapsamında..."
"İş K. m. 17 gereğince..."

FORM 2 — Madde başlığı ile:
"İhbar tazminatına ilişkin düzenleme gereğince..."  ← madde adına atıf

FORM 3 — Kısaltma ile:
"TCK m.314/2 suçlaması..."
"CMK 223/2-a bendi uyarınca..."
"TBK.md.49 uyarınca..."

FORM 4 — Hüküm paragrafında:
"...4857/17 maddesi uyarınca 4 hafta ihbar tazminatına HÜKMEDİLMESİNE..."

FORM 5 — Olumsuz atıf (uygulanmayan norm):
"...765 sayılı eski TCK'nın 240. maddesi artık uygulanmaz..."
→ Bu REDDEDEN tipinde kaydedilmeli, DAYANIR değil.
```

### 22.2 Norm Referans Regex Kütüphanesi

```python
import re
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class NormReferansi:
    kanun_no:   str
    madde_no:   Optional[str]
    fikra_no:   Optional[str]
    bent:       Optional[str]
    atif_turu:  str     # "uygulama" | "yorum" | "reddeden" | "belirsiz"
    tam_metin:  str     # eşleşen orijinal metin (debug)


# ─── Temel atıf kalıpları ─────────────────────────────────────────────────────

# "4857 sayılı Kanunun 17. maddesi"
RE_REF_KANUN_MADDE = re.compile(
    r"""
    (\d{3,5})\s+sayılı\s+          # kanun no
    (?:[\w\s]{0,40}?)?              # kanun adı (lazy)
    (?:Kanun(?:un)?|Kod(?:un)?)\s*[''s]?  # Kanun/Kod kelimesi
    (?:un|nun|'nun|'in|'un)?\s*
    (\d+)[\.\s]*                    # madde no
    (?:inci|nci|üncü|uncu|ıncı)?\.?\s*
    (?:maddesi?\s*)?
    (?:/\s*(\d+))?                  # fıkra no (eğik çizgiyle)
    """,
    re.VERBOSE | re.IGNORECASE
)

# "İş K. m. 17" veya "TCK md. 314"
RE_REF_KISALTMA = re.compile(
    r"""
    \b(TCK|CMK|HMK|TBK|TMK|TTK|İK|VUK|GVK|KVK|KVKK|SSGSSK|İYUK|KİK|AATUHK)\s*
    (?:m\.|md\.|mad\.|madde)?\s*
    (\d+)                           # madde no
    (?:[./]\s*(\d+))?               # fıkra
    (?:\s*[-–]\s*([a-zA-Z]))?       # bent (a, b, c...)
    \b
    """,
    re.VERBOSE
)

# "4857/17" (slash formatı)
RE_REF_SLASH = re.compile(
    r"""
    \b(\d{3,5})/(\d+)
    (?:[.-](\d+))?                  # fıkra
    \b
    """,
    re.VERBOSE
)

# Olumsuz atıf: "artık uygulanmaz", "hükmü uygulanmaz"
RE_NEGATIF_ATIF = re.compile(
    r"""
    (?:artık|hâlen|bugün\s+itibarıyla)?\s*
    (?:uygulan(?:a)?maz|hükmü\s+kalmamış|yürürlükte\s+değil|mülgadır)
    """,
    re.VERBOSE | re.IGNORECASE
)

# Hüküm paragrafı (kararda sonuç — en güvenilir atıf yeri)
RE_HUKUM_BOLUMU = re.compile(
    r"(?:HÜKÜM|KARAR|SONUÇ)\s*[:\n]",
    re.IGNORECASE
)


def extract_norm_referanslari(karar_text: str) -> list[NormReferansi]:
    """
    Karar metninden tüm norm referanslarını çıkar.
    Hüküm paragrafındakiler "uygulama", geri kalanlar "yorum/belirsiz" olarak işaretlenir.
    """
    referanslar = []
    seen = set()  # Aynı norm'u tekrar ekleme

    # Hüküm bölümünün konumunu belirle
    hukum_match = RE_HUKUM_BOLUMU.search(karar_text)
    hukum_baslangic = hukum_match.start() if hukum_match else len(karar_text)

    def atif_turu_belirle(konum: int, metin_snippet: str) -> str:
        """Referansın konumuna ve bağlamına göre atıf türünü belirle."""
        if RE_NEGATIF_ATIF.search(metin_snippet):
            return "reddeden"
        if konum >= hukum_baslangic:
            return "uygulama"   # Hüküm paragrafında → direkt uygulama
        return "yorum"          # Gerekçe bölümünde → yorum/analiz

    # ─── Kalıp 1: Kanun + Madde ───────────────────────────────────────────────
    for m in RE_REF_KANUN_MADDE.finditer(karar_text):
        kanun_no = m.group(1)
        madde_no = m.group(2)
        fikra_no = m.group(3)

        anahtar = f"{kanun_no}_{madde_no}_{fikra_no}"
        if anahtar in seen:
            continue
        seen.add(anahtar)

        snippet = karar_text[max(0, m.end()):min(len(karar_text), m.end()+80)]
        referanslar.append(NormReferansi(
            kanun_no=kanun_no,
            madde_no=madde_no,
            fikra_no=fikra_no,
            bent=None,
            atif_turu=atif_turu_belirle(m.start(), snippet),
            tam_metin=m.group(0)[:100]
        ))

    # ─── Kalıp 2: Kısaltma ───────────────────────────────────────────────────
    for m in RE_REF_KISALTMA.finditer(karar_text):
        kisaltma = m.group(1).upper()
        kanun_no = KANUN_KISALTMA_MAP.get(kisaltma)
        if not kanun_no:
            continue

        madde_no = m.group(2)
        fikra_no = m.group(3)
        bent     = m.group(4)

        anahtar = f"{kanun_no}_{madde_no}_{fikra_no}"
        if anahtar in seen:
            continue
        seen.add(anahtar)

        snippet = karar_text[max(0, m.end()):min(len(karar_text), m.end()+80)]
        referanslar.append(NormReferansi(
            kanun_no=kanun_no,
            madde_no=madde_no,
            fikra_no=fikra_no,
            bent=bent,
            atif_turu=atif_turu_belirle(m.start(), snippet),
            tam_metin=m.group(0)[:100]
        ))

    # ─── Kalıp 3: Slash formatı ───────────────────────────────────────────────
    for m in RE_REF_SLASH.finditer(karar_text):
        kanun_no = m.group(1)
        madde_no = m.group(2)
        fikra_no = m.group(3)

        # Slash formatı bazen yıl/sayı gibi ifadeleri de yakalar — filtrele
        # Yıl/sayı çelişkisi: kanun_no 1000'den büyükse muhtemelen yıl
        try:
            if int(kanun_no) > 9999:
                continue
        except ValueError:
            continue

        anahtar = f"{kanun_no}_{madde_no}_{fikra_no}"
        if anahtar in seen:
            continue
        seen.add(anahtar)

        snippet = karar_text[max(0, m.end()):min(len(karar_text), m.end()+80)]
        referanslar.append(NormReferansi(
            kanun_no=kanun_no,
            madde_no=madde_no,
            fikra_no=fikra_no,
            bent=None,
            atif_turu=atif_turu_belirle(m.start(), snippet),
            tam_metin=m.group(0)[:100]
        ))

    # Birincil dayanak tespiti: Hüküm paragrafındaki "uygulama" tipi atıflar
    # içinde en öne çıkanı işaretle
    uygulama_refs = [r for r in referanslar if r.atif_turu == "uygulama"]
    if not uygulama_refs:
        # Hüküm yoksa en çok geçeni birincil say
        from collections import Counter
        frekans = Counter(r.kanun_no for r in referanslar)
        if frekans:
            birincil_kanun = frekans.most_common(1)[0][0]
            for r in referanslar:
                if r.kanun_no == birincil_kanun:
                    r.atif_turu = "uygulama"
                    break

    return referanslar
```

### 22.3 Neo4j DAYANIR Edge'lerini Toplu Üretme (Bootstrap)

Mevcut 50.000+ kararı işleyip graph'a bağlamak için toplu betik:

```python
#!/usr/bin/env python3
"""
bootstrap_graph_edges.py
─────────────────────────────────────────────────────────────────────────
Mevcut Qdrant'taki karar chunk'larını okuyarak Neo4j'a DAYANIR edge'leri ekler.
Bu betik bir kez çalıştırılır (veya incremental güncelleme için periyodik).

Çalıştırma:
    python bootstrap_graph_edges.py --limit 10000 --dry-run
    python bootstrap_graph_edges.py --limit 0  # tümü
"""

import argparse
import logging
from tqdm import tqdm
from qdrant_client import QdrantClient
from qdrant_client.models import Filter, FieldCondition, MatchValue
from neo4j import GraphDatabase

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("bootstrap_graph")


def bootstrap_dayanir_edges(
    qdrant_url: str,
    neo4j_uri: str,
    neo4j_auth: tuple,
    collection: str,
    limit: int = 0,
    dry_run: bool = False,
    only_doc_type: str = "emsal"    # önce emsal kararları işle
):
    qdrant  = QdrantClient(url=qdrant_url)
    neo4j   = GraphDatabase.driver(neo4j_uri, auth=neo4j_auth)

    # Sadece emsal (Yargıtay/Danıştay) kararlarını al
    q_filter = Filter(must=[
        FieldCondition(key="metadata.doc_type", match=MatchValue(value=only_doc_type))
    ])

    offset   = None
    toplam   = 0
    hata     = 0
    edge_say = 0
    batch    = 200

    pbar = tqdm(desc="Kararlar işleniyor")

    while True:
        points, next_offset = qdrant.scroll(
            collection_name=collection,
            offset=offset,
            limit=batch,
            with_payload=True,
            with_vectors=False,
            scroll_filter=q_filter
        )

        if not points:
            break

        for point in points:
            if limit and toplam >= limit:
                break

            payload  = point.payload or {}
            meta     = payload.get("metadata", {})
            text     = payload.get("text", "")
            chunk_id = payload.get("chunk_id", str(point.id))

            # Karar meta bilgisi
            karar_id    = meta.get("karar_no") or chunk_id
            karar_tarih = meta.get("date", "1900-01-01")
            issuer      = meta.get("issuer", "")

            # Mahkeme türü tespiti
            karar_turu = "daire"
            if "HUKUK GENEL KURULU" in issuer.upper() or "HGK" in issuer.upper():
                karar_turu = "hgk"
            elif "CEZA GENEL KURULU" in issuer.upper() or "CGK" in issuer.upper():
                karar_turu = "cgk"
            elif "İÇTİHADI BİRLEŞTİRME" in issuer.upper() or "İBK" in issuer.upper():
                karar_turu = "ibk"
            elif "BAM" in issuer.upper() or "BÖLGE ADLİYE" in issuer.upper():
                karar_turu = "bam"
            elif "BİM" in issuer.upper() or "BÖLGE İDARE" in issuer.upper():
                karar_turu = "bim"

            # Norm referanslarını çıkar
            try:
                referanslar = extract_norm_referanslari(text)
            except Exception as e:
                logger.warning(f"Referans çıkarma hatası {chunk_id}: {e}")
                hata += 1
                toplam += 1
                pbar.update(1)
                continue

            if not referanslar:
                toplam += 1
                pbar.update(1)
                continue

            # Neo4j'a yaz
            if not dry_run:
                try:
                    with neo4j.session() as session:
                        # Önce karar node'unu oluştur (varsa güncelleme yok)
                        session.run("""
                            MERGE (k:YargitayKarari {id: $id})
                            ON CREATE SET
                                k.karar_no   = $karar_no,
                                k.tarih      = date($tarih),
                                k.daire      = $daire,
                                k.karar_turu = $turu,
                                k.durum      = 'geçerli',
                                k.mulga_skoru = 1.0
                        """,
                            id=karar_id,
                            karar_no=meta.get("karar_no", karar_id),
                            tarih=karar_tarih,
                            daire=issuer,
                            turu=karar_turu
                        )

                        # Her referans için DAYANIR edge ekle
                        for ref in referanslar:
                            # Norm node'unun var olup olmadığını kontrol
                            norm_sonuc = session.run("""
                                MATCH (m:KanunMaddesi)
                                WHERE m.kanun_no = $kanun_no
                                  AND ($madde_no IS NULL OR m.madde_no = $madde_no)
                                  AND m.effective_date <= date($tarih)
                                  AND (m.expiry_date IS NULL
                                       OR m.expiry_date > date($tarih))
                                RETURN m.id LIMIT 1
                            """, kanun_no=ref.kanun_no, madde_no=ref.madde_no,
                                 tarih=karar_tarih).single()

                            if norm_sonuc:
                                session.run("""
                                    MATCH (k:YargitayKarari {id: $karar_id})
                                    MATCH (m:KanunMaddesi {id: $norm_id})
                                    MERGE (k)-[:DAYANIR {
                                        madde_no:         $madde_no,
                                        fikra_no:         $fikra_no,
                                        bent:             $bent,
                                        birincil_dayanak: $birincil,
                                        atif_turu:        $atif_turu
                                    }]->(m)
                                """,
                                    karar_id=karar_id,
                                    norm_id=norm_sonuc["m.id"],
                                    madde_no=ref.madde_no,
                                    fikra_no=ref.fikra_no,
                                    bent=ref.bent,
                                    birincil=ref.atif_turu == "uygulama",
                                    atif_turu=ref.atif_turu
                                )
                                edge_say += 1

                except Exception as e:
                    logger.error(f"Neo4j yazma hatası {karar_id}: {e}")
                    hata += 1

            toplam += 1
            pbar.update(1)

        if next_offset is None or (limit and toplam >= limit):
            break
        offset = next_offset

    pbar.close()
    neo4j.close()

    logger.info(
        f"Bootstrap tamamlandı. İşlenen: {toplam}, "
        f"Edge: {edge_say}, Hata: {hata}, "
        f"{'DRY RUN' if dry_run else 'YAZILDI'}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qdrant-url",   default="http://localhost:6333")
    parser.add_argument("--neo4j-uri",    default="bolt://localhost:7687")
    parser.add_argument("--neo4j-user",   default="neo4j")
    parser.add_argument("--neo4j-pass",   default="specter_secret")
    parser.add_argument("--collection",   default="mevzuat")
    parser.add_argument("--limit",        type=int, default=1000)
    parser.add_argument("--dry-run",      action="store_true")
    parser.add_argument("--doc-type",     default="emsal")
    args = parser.parse_args()

    bootstrap_dayanir_edges(
        qdrant_url=args.qdrant_url,
        neo4j_uri=args.neo4j_uri,
        neo4j_auth=(args.neo4j_user, args.neo4j_pass),
        collection=args.collection,
        limit=args.limit,
        dry_run=args.dry_run,
        only_doc_type=args.doc_type
    )
```

---

## 23. AİHM Etkisi — Türk İçtihadına Yansıması

### 23.1 AİHM Kararları Türk Hukukunu Nasıl Etkiler

```
AİHM kararının DOĞRUDAN etkisi:
─────────────────────────────────────────────────
Sadece taraf devlet (Türkiye) aleyhine verilmiş kararlar
bağlayıcıdır (AİHS md.46). Bu kararlar:
  → Bireysel: Davacıya tazminat + yeniden yargılama imkânı
  → Genel:    Türk hukukunda yapısal değişiklik zorunluluğu

AİHM kararının DOLAYLI etkisi (RAG için önemli olan):
─────────────────────────────────────────────────────
1. AYM, AİHM içtihadını "referans alarak" norm iptal eder
   → AYM kararında "AİHM içtihadı doğrultusunda" ifadesi geçer
   → Bu zaten AYM iptal sürecimizde yakalanıyor

2. Yargıtay, AİHM kararına atıf yaparak içtihat değiştirir
   → "AİHM'in X - Türkiye kararı ışığında..."
   → İçtihat değişikliği sinyali olarak kayıt edilmeli

3. Türkiye aleyhine pilot dava kararı
   → Belirli bir sorunu yapısal ilan eder
   → Bu konuya ilişkin kararların hepsi "AİHM riski taşıyor" notu almalı
```

### 23.2 AİHM Atıf Tespiti

```python
RE_AIHM_ATIF = re.compile(
    r"""
    (?:
        AİHM(?:'(?:in|nin))?\s+|
        Avrupa\s+İnsan\s+Hakları\s+Mahkemesi\s*(?:'nin|'in)?\s+|
        Strazburg\s+(?:Mahkemesi|kararı)
    )
    (?:
        (?P<dava_adi>[\w\s]+)\s*[-–]\s*Türkiye\s+[Dd]avası\s*|
        (?P<karar_yili>\d{4})\s+(?:tarihli\s+)?kararı\s*|
        içtihadı?\s*
    )
    """,
    re.VERBOSE | re.IGNORECASE
)

RE_AIHM_PILOT_DAVA = re.compile(
    r"pilot\s+dava\s+(?:kararı|prosedürü)",
    re.IGNORECASE
)

def detect_aihm_etkisi(karar_text: str) -> dict:
    """
    Karar metninde AİHM etkisi var mı?
    """
    atiflar = []

    for m in RE_AIHM_ATIF.finditer(karar_text):
        atiflar.append({
            "dava_adi":   m.group("dava_adi"),
            "yil":        m.group("karar_yili"),
            "tam_metin":  m.group(0)[:150]
        })

    pilot_dava = bool(RE_AIHM_PILOT_DAVA.search(karar_text))

    return {
        "aihm_atif_var":   len(atiflar) > 0,
        "atif_sayisi":     len(atiflar),
        "atiflar":         atiflar[:5],   # max 5 örnek
        "pilot_dava":      pilot_dava,
        "aihm_destekli":   len(atiflar) > 0   # mulga_skoru hesabında kullanılacak
    }
```

### 23.3 AİHM Pilot Dava — Özel İşleme

Türkiye aleyhine verilen pilot dava kararları (örn. tutukluluğun uzunluğu,
mülkiyet hakkı ihlalleri) konu bazlı tüm kararları etkiler.

```python
# Bilinen pilot dava konuları ve etkiledikleri hukuki alanlar
PILOT_DAVA_KAPSAMI = {
    "Uzun Tutukluluk":    ["CMK_100", "CMK_101", "CMK_102", "CMK_108"],
    "Mülkiyet Hakkı":     ["Anayasa_35", "AATUHK_butun"],
    "İfade Özgürlüğü":    ["TCK_299", "TCK_301", "TCK_314"],
    "Adil Yargılanma":    ["CMK_butun"],
    "Basın Özgürlüğü":    ["TCK_suikast_ifade"],
}

def flag_pilot_dava_riski(karar_referanslari: list[NormReferansi]) -> list[str]:
    """
    Kararın referans aldığı normlarda AİHM pilot davası var mı?
    Varsa uyarı mesajları üret.
    """
    uyarilar = []
    for ref in karar_referanslari:
        norm_key = f"{KANUN_KISALTMA_MAP.get('TCK', '5237')}_{ref.madde_no}"
        for konu, etkilenen_normlar in PILOT_DAVA_KAPSAMI.items():
            if norm_key in etkilenen_normlar:
                uyarilar.append(
                    f"AİHM pilot dava uyarısı: '{konu}' konusunda "
                    f"Türkiye aleyhine pilot dava kararı mevcuttur. "
                    f"Bu norm ({norm_key}) kapsam dahilinde olabilir."
                )
    return uyarilar
```

---

## 24. Aylık Toplu Doğrulama (mevzuat.gov.tr Zemin Doğrusu)

Gece Bekçisi yeni değişiklikleri yakalar ama geçmişte kaçırılanlar olabilir.
Her ayın 1'inde tüm yüksek değerli kanunları mevzuat.gov.tr ile karşılaştır.

### 24.1 Öncelikli Kanunlar Listesi

```python
# Yüksek öncelikli kanunlar — ilk doğrulanacaklar
ONCELIKLI_KANUNLAR = [
    # Ceza Hukuku
    "5237",  # TCK
    "5271",  # CMK
    "5275",  # CGTİK

    # Medeni Hukuk
    "4721",  # TMK
    "6098",  # TBK

    # İş Hukuku
    "4857",  # İş Kanunu
    "5510",  # SSGSSK
    "6356",  # Sendikalar ve Toplu İş Sözleşmesi Kanunu

    # Ticaret
    "6102",  # TTK
    "6362",  # Sermaye Piyasası Kanunu
    "5411",  # Bankacılık Kanunu

    # Vergi
    "213",   # VUK
    "193",   # GVK
    "3065",  # KDVK

    # İdare
    "2577",  # İYUK
    "4734",  # Kamu İhale Kanunu
    "6698",  # KVKK

    # Anayasa
    "2709",  # Anayasa
]
```

### 24.2 Aylık Doğrulama Betiği

```python
#!/usr/bin/env python3
"""
aylik_dogrulama.py
─────────────────────────────────────────────────────────────────────────
Her ayın 1'inde çalışır. mevzuat.gov.tr'deki güncel durum ile
PostgreSQL cache'ini karşılaştırır. Uyuşmazlık varsa alarm üretir.

Cron: 0 2 1 * *  (Her ayın 1'i saat 02:00)
"""

import json
import logging
import time
from datetime import datetime

logger = logging.getLogger("aylik_dogrulama")


def aylik_dogrulama_calistir(
    kanun_listesi: list,
    pg_cache: NormDurumCache,
    scraper: ResmiGazetteScraper,
    rapor_path: str = "logs/aylik_dogrulama.jsonl"
):
    uyusmazliklar = []
    kontrol_sayisi = 0

    for kanun_no in kanun_listesi:
        logger.info(f"Kanun {kanun_no} kontrol ediliyor...")

        # mevzuat.gov.tr'den durum çek
        try:
            mevzuat_durumu = get_mulga_status_from_mevzuat_gov(kanun_no, madde_no=None)
            time.sleep(5)  # rate limit
        except Exception as e:
            logger.error(f"Kanun {kanun_no} mevzuat.gov.tr hatası: {e}")
            continue

        # Cache'deki durum
        cache_kayit = pg_cache.get(kanun_no, madde_no=None)
        cache_durumu = cache_kayit["durum"] if cache_kayit else "cache_yok"

        kontrol_sayisi += 1

        # Uyuşmazlık var mı?
        mevzuat_mulga    = mevzuat_durumu["durum"] == "mülga"
        cache_mulga      = cache_durumu in ("mülga", "iptal_edildi")

        if mevzuat_mulga != cache_mulga:
            uyusmazlik = {
                "kanun_no":        kanun_no,
                "mevzuat_gov_tr":  mevzuat_durumu["durum"],
                "cache_durumu":    cache_durumu,
                "tarih":           datetime.now().isoformat(),
                "aksiyon":         "gece_bekcisi_kaçirmis_olabilir"
            }
            uyusmazliklar.append(uyusmazlik)
            logger.warning(
                f"UYUŞMAZLIK: Kanun {kanun_no} — "
                f"mevzuat.gov.tr={mevzuat_durumu['durum']}, "
                f"cache={cache_durumu}"
            )

            # Cache'i güncelle (mevzuat.gov.tr daha güvenilir)
            if mevzuat_mulga:
                pg_cache.set(
                    kanun_no=kanun_no,
                    madde_no=None,
                    durum="mülga",
                    mulga_skoru=0.0,
                    kontrol_kaynagi="aylik_dogrulama"
                )

    # Rapor yaz
    rapor = {
        "tarih":         datetime.now().isoformat(),
        "kontrol_sayisi": kontrol_sayisi,
        "uyusmazlik_sayisi": len(uyusmazliklar),
        "uyusmazliklar":  uyusmazliklar,
    }

    with open(rapor_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rapor, ensure_ascii=False) + "\n")

    logger.info(
        f"Aylık doğrulama tamamlandı. "
        f"{kontrol_sayisi} kontrol, {len(uyusmazliklar)} uyuşmazlık."
    )

    return rapor
```

---

## 25. İçtihat Niyeti Analizi (RAG Sorgu Katmanı için LLM)

RAG sorgusunda `analyze_intent()` çağrısı vardı (Bölüm 19.2).
Bu Claude API çağrısıdır — hangi normu, hangi tarih için sorduğunu anlar.

### 25.1 Intent Analiz Prompt

```python
INTENT_ANALIZ_SYSTEM = """
Sen bir Türk hukuku asistanısın. Kullanıcı sorgusunu analiz et ve
yapısal JSON döndür. Başka hiçbir şey yazma, sadece JSON.

Döndürmen gereken format:
{
  "soru_tipi": "norm_sorgulama" | "emsal_arama" | "karsilastirmali" | "prosedur",
  "hedef_normlar": [
    {"kanun_no": "5237", "madde_no": "17", "kaynak": "direkt_atif"},
    ...
  ],
  "zaman_baglami": "2015-06-01" | null,
  "birincil_konu": "kısa açıklama",
  "gereken_guncellik": "tarihi" | "guncel" | "her_ikisi"
}

Kurallar:
- kanun_no bilmiyorsan null bırak, tahmin etme
- zaman_baglami sadece kullanıcı açıkça belirttiyse doldur
- gereken_guncellik:
    "tarihi"  → kullanıcı geçmişe dair soruyor ("o dönemde...", "2015'te...")
    "guncel"  → bugün geçerli olanı istiyor
    "her_ikisi" → hem eski hem yeni karşılaştırması istiyor
"""

async def analyze_intent(soru: str, llm_client) -> dict:
    """Claude API ile intent analizi."""
    import json

    response = await llm_client.messages.create(
        model="claude-haiku-4-5-20251001",   # Hızlı + ucuz — intent için yeterli
        max_tokens=300,
        system=INTENT_ANALIZ_SYSTEM,
        messages=[{"role": "user", "content": soru}]
    )

    try:
        return json.loads(response.content[0].text)
    except json.JSONDecodeError:
        # LLM format bozdu — güvenli varsayılan
        return {
            "soru_tipi":       "emsal_arama",
            "hedef_normlar":   [],
            "zaman_baglami":   None,
            "birincil_konu":   soru[:100],
            "gereken_guncellik": "guncel"
        }
```

### 25.2 Intent Bazlı Qdrant Filtresi Üretimi

```python
def intent_to_qdrant_filter(intent: dict) -> dict:
    """
    Intent analizinden Qdrant filtresi üret.
    """
    from datetime import date as date_cls
    bugun = date_cls.today().isoformat()

    zaman = intent.get("zaman_baglami")
    guncellik = intent.get("gereken_guncellik", "guncel")

    if guncellik == "tarihi" and zaman:
        # Geçmişe yönelik — o tarihte yürürlükte olanları getir
        return {
            "must": [
                {"key": "metadata.effective_date", "range": {"lte": zaman}},
            ],
            "should": [
                {"key": "metadata.expiry_date", "match": {"value": None}},
                {"key": "metadata.expiry_date", "range": {"gte": zaman}},
            ]
        }

    elif guncellik == "guncel":
        # Bugün geçerli olanları getir + mülga olmayanları
        return {
            "must": [
                {"key": "metadata.effective_date", "range": {"lte": bugun}},
                # Mülga olanları ağırlıkla dışla (ama sıfırdan çıkarma — uyarılı göster)
            ],
            "should": [
                {"key": "metadata.expiry_date", "match": {"value": None}},
                {"key": "metadata.expiry_date", "range": {"gte": bugun}},
            ],
            "must_not": [
                # Kesinlikle mülga olanları çıkar (skoru 0 olanlar)
                {"key": "metadata.mulga_skoru", "range": {"lt": 0.05}}
            ]
        }

    # Her ikisi — filtre yok, sıralama ile ayırt et
    return {}
```

---

## 26. Tüm Sistemin Veri Akış Diyagramı (Özet)

```
          ETL PIPELINE (etl_pipeline_script.py)
                         │
                         ▼
            ┌────────────────────────┐
            │  Ham Dokümanlar        │
            │  data/categorized/doc/ │
            └─────────┬──────────────┘
                      │ process_single_file()
                      ▼
            ┌────────────────────────┐
            │  Metadata Çıkarımı     │  ← build_mevzuat_metadata_extended()
            │  + Temporal Alanlar    │    (kanun_no, madde_no, effective_date,
            │  (YENİ: Bölüm 7.2)    │     durum, mulga_skoru, norm_turu)
            └─────────┬──────────────┘
                      │
                      ▼
            ┌────────────────────────┐
            │      Qdrant            │  Vektör + Payload
            │  (chunk'lar)           │
            └─────────┬──────────────┘
                      │
          ┌───────────┴────────────┐
          │                        │
          ▼                        ▼
 GECE BEKÇİSİ              BOOTSTRAP_GRAPH
 (Bölüm 9, 13)             (Bölüm 22.3)
 Her gece 00:01            Bir kere çalışır
 RG → Tespit               Karar → Norm edge
          │                        │
          ▼                        ▼
 ┌────────────────────────────────────┐
 │             Neo4j                  │
 │  KanunMaddesi, YargitayKarari,     │
 │  AYMKarari, IBKKarari              │
 │  DAYANIR, MULGA_EDILDI_BY,        │
 │  IPTAL_ETTI, DEGISTIRILDI_BY       │
 └────────────────────────────────────┘
          │
          │ Re-skorlama
          ▼
 ┌────────────────────────────────────┐
 │         PostgreSQL Cache           │
 │  norm_durum_cache                  │
 │  rg_islem_log                      │
 │  etkilenen_karar_log               │
 └────────────────────────────────────┘
          │
          │ Her RAG sorgusunda
          ▼
 ┌────────────────────────────────────┐
 │      RAG SORGU PIPELINE            │
 │  ① analyze_intent()               │
 │  ② Qdrant vektör arama            │
 │  ③ PG cache kontrolü              │
 │  ④ inject_mulga_uyarilari()       │
 │  ⑤ Re-ranking (mulga_skoru)       │
 │  ⑥ LLM (Claude + guardrail)       │
 └────────────────────────────────────┘
          │
          ▼
    Kullanıcıya Yanıt
    (uyarılarla birlikte)
```

---

*Oluşturulma: 2026-03-27 | v2.0*
*Genişletme 1: 2026-03-27 | v3.0 — RG Scraper, PostgreSQL Cache, Qdrant Migration,*
*Mulga Skoru Algoritması, KHK/CBK, Yönetmelik Katmanı, Tam RAG Pipeline, Deployment*
*Genişletme 2: 2026-03-27 | v4.0 — Norm Referans Çıkarımı, Neo4j Bootstrap,*
*AİHM Etkisi, Aylık Doğrulama, Intent Analizi, Veri Akış Diyagramı*
*Bir sonraki güncelleme: İlk Gece Bekçisi prod çalışması sonrası*
