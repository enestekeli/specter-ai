# Specter.ai — Türk Hukuku Veri Kaynakları Master Belgesi

Bu belge, Specter.ai'nin ihtiyaç duyduğu tüm Türk hukuku veri kaynaklarını kapsar.
Her kaynak için **kapsam**, **teknik zorluk**, **scraper durumu** ve **öncelik** bilgisi verilmiştir.

**Son güncelleme:** 2026-04-07

---

## Kısa Özet

| Kategori | Kaynak Sayısı | Scraper Durumu |
|---|---|---|
| Mevzuat (KAYSİS/KMS) | 201 kurum | ✅ Scraper var, indirme devam ediyor |
| Mevzuat (mevzuat.gov.tr) | Tüm konsolide metinler | ✅ Scraper var, indirme devam ediyor |
| Yüksek Yargı Kararları | 5 kaynak | ⚠️ AYM ✅, diğerleri ❌ |
| Bağımsız Kurul Kararları | 9 kaynak | ⚠️ Rekabet ✅, diğerleri ❌ |
| ADR / Tahkim Kararları | 3 kaynak | ❌ Tümü yazılmadı |
| Diğer Özel Kaynaklar | 3 kaynak | ❌ Tümü yazılmadı |

---

## Bölüm 1 — Mevzuat Kaynakları

### 1.1 KAYSİS / KMS (kms.kaysis.gov.tr)

**Scraper:** `sources/kms/mevzuat_downloader.py` ✅
**Orkestratör:** `run_all.py --sources kms`

Türkiye'deki tüm kamu kurumlarının yürürlükteki ve mülga mevzuatını barındıran resmi arşiv.
DETSİS'e kayıtlı **1.952 kurum** içinden mevzuatı olan **~201 kurum** hedeflenmektedir.

| Alan | Değer |
|---|---|
| Hedef kurum sayısı | 201 |
| Tahmini doküman | ~26.865 |
| Format | PDF, HTML (Word export) |
| Bot koruması | Yok |
| Durum | 🔴 0 kurum tamamlandı — indirme başlatılmadı |

**DETSİS kategori dağılımı (1.952 kurum):**

| Kategori | Kurum Sayısı |
|---|---|
| Belediye | 1.407 |
| Yükseköğretim Kurumu | 211 |
| Bağlı Kuruluş | 75 |
| Koordine Kuruluş | 59 |
| İl Özel İdaresi | 51 |
| İlgili Kuruluş | 42 |
| Mahalli İdarelere Bağlı | 33 |
| Mülki İdareye Bağlı | 30 |
| Bakanlık | 17 |
| İlişkili Kuruluş | 11 |
| Yüksek Yargı Kuruluşu | 6 |
| Bağımsız/Düzenleyici/Denetleyici | 4 |
| TBMM Başkanlığı | 1 |
| Cumhurbaşkanlığı | 1 |

> **Not:** KAYSİS mevzuat kapsamıyla, aşağıdaki bölümlerde listelenen kurumların
> **mevzuat** ayağı (kanun, yönetmelik, tebliğ, genelge) büyük ölçüde karşılanmaktadır.
> Ancak bu kurumların **karar/içtihat arşivleri** KAYSİS'te yer almaz — ayrı scraper gerektirir.

---

### 1.2 mevzuat.gov.tr Konsolide Metinler

**Scraper:** `sources/mevzuatgov/mevzuatgov.py` ✅
**Orkestratör:** `run_all.py --sources mevzuatgov`

Resmî Gazete'de yayımlanan tüm mevzuatın değişiklik işlenmiş (konsolide) hallerini sunar.
KAYSİS'ten farkı: son değişiklikler işlenmiş tek metin (KAYSİS'te ayrı değişiklik belgeleri ayrı ayrı bulunur).

| Alan | Değer |
|---|---|
| Format | PDF, HTML, DOC |
| Mevcut indirilen | 18.712 JSON + 7.426 PDF + 9.112 HTML + 2.159 DOC |
| Bot koruması | Yok |
| Durum | ⚠️ Devam ediyor — run_summary eksik |

---

## Bölüm 2 — Yüksek Yargı Kararları

Sistemin "emsal içtihat" omurgası. Bir avukatın en çok ihtiyaç duyduğu kaynak grubudur.

---

### 2.1 Anayasa Mahkemesi (AYM) — Norm Denetimi

**Scraper:** `sources/aym/aym_norm_downloader.py` ✅
**Orkestratör:** `run_all.py --sources aym_norm`
**URL:** `normkararlarbilgibankasi.anayasa.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | İptal, itiraz, iptal+itiraz kararları |
| Format | JSON (API) + PDF (sadece Ara 2025+) |
| Bot koruması | Yok |
| Mevcut indirilen | 253 / ~5.514 (%5) |
| Durum | 🔴 Devam lazım |

**Graph önemi:** AYM iptal kararları `(:KanunMaddesi)<-[:IPTAL_ETTI]-(:AYMKarar)` ilişkisini kurar.
Bu ilişki olmadan "mülga filtresi" ve "Gece Bekçisi" çalışamaz. **Tüm diğer kaynaklar bu olmadan eksik kalır.**

---

### 2.2 Anayasa Mahkemesi (AYM) — Siyasi Parti Kararları

**Scraper:** `sources/aym/aym_siyasi_parti_downloader.py` ✅
**Orkestratör:** `run_all.py --sources aym_siyasi_parti`

| Alan | Değer |
|---|---|
| Veri türü | Siyasi parti kapatma, mali denetim kararları |
| Mevcut indirilen | 1.838 karar |
| Durum | ⚠️ run_summary eksik — kontrol lazım |

---

### 2.3 Yargıtay

**Scraper:** ❌ Yazılmadı
**URL:** `karararama.yargitay.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Hukuk/Ceza Genel Kurul ve Daire kararları |
| Tahmini hacim | Milyonlarca karar |
| Bot koruması | 🔴 hCaptcha + Cloudflare WAF |
| Teknik araç | `curl_cffi` (TLS impersonation) + 2captcha |
| Öncelik | Faz 2 sonu — Danıştay altyapısı kanıtlandıktan sonra |

**Teknik not:**
```python
# YANLIŞ — Cloudflare 403 döner
import requests
r = requests.get("https://karararama.yargitay.gov.tr/...")

# DOĞRU — TLS parmak izi Chrome gibi görünür
from curl_cffi import requests as cffi_requests
session = cffi_requests.Session(impersonate="chrome120")
r = session.get("https://karararama.yargitay.gov.tr/...")

# hCaptcha çözümü
from twocaptcha import TwoCaptcha
solver = TwoCaptcha(API_KEY)
result = solver.hcaptcha(sitekey="SITE_KEY", url="https://karararama.yargitay.gov.tr")
captcha_token = result["code"]
```

**DETSİS:** ✅ "Yargıtay Başkanlığı" kayıtlı — mevzuat KAYSİS'ten geliyor

---

### 2.4 Danıştay

**Scraper:** ❌ Yazılmadı
**URL:** `karararama.danistay.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | İdari yargı emsalleri (devlete/belediyeye karşı davalar) |
| Bot koruması | 🟠 Google reCaptcha + dinamik form |
| Teknik araç | Playwright + 2captcha |
| Öncelik | Faz 2 ortası |

**Önemli not:** Bazı Danıştay kararları Resmî Gazete'de tam metin yayımlanır.
mevzuatgov scraper tamamlandıktan sonra çakışan kararlar zaten sistemde olacak.

**DETSİS:** ✅ "Danıştay Başkanlığı" kayıtlı

---

### 2.5 Sayıştay

**Scraper:** ❌ Yazılmadı
**URL:** `sayistay.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Kamu zararı, ihale fesat, belediye zimmet/harcama kararları |
| Format | PDF (periyodik yayımlanan raporlar) |
| Bot koruması | 🟢 Yok |
| Teknik araç | requests + PDF indirme (pymupdf/OCR) |
| Öncelik | Faz 2 başı — düşük asılı meyve |

**DETSİS:** ✅ "Sayıştay Başkanlığı" kayıtlı — mevzuat KAYSİS'ten geliyor

---

### 2.6 Uyuşmazlık Mahkemesi

**Scraper:** ❌ Yazılmadı
**URL:** `uyusmazlik.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Adli/idari yargı görev uyuşmazlığı kararları |
| Format | HTML liste + PDF |
| Bot koruması | 🟢 Yok |
| Teknik araç | requests + BeautifulSoup |
| Öncelik | Faz 2 başı (Sayıştay ile paralel) |

**DETSİS:** ✅ "Uyuşmazlık Mahkemesi Başkanlığı" kayıtlı

---

### 2.7 UYAP Emsal Kararlar

**Scraper:** ⛔ Bakanlık protokolü sonrasına ertelendi
**URL:** `emsal.uyap.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | İlk Derece + İstinaf (BAM/BİM) kararları — tüm yargı |
| Bot koruması | 🔴 WAF + API rate-limit |
| Özel durum | Agresif scraping, Adalet Bakanlığı API protokol sürecini riske atar |
| Karar | **Bakanlık resmi API protokolü imzalanana kadar bekle** |

---

## Bölüm 3 — Bağımsız Kurul ve İdari Otorite Kararları

Şirket hukuku, ticaret ve bilişim avukatları için en değerli karar arşivleri.

---

### 3.1 Rekabet Kurumu

**Scraper:** `sources/rekabet/rekabet_kararlari_downloader.py` ✅
**Orkestratör:** `run_all.py --sources rekabet`
**URL:** `rekabet.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Tekel/kartel soruşturma, birleşme-devralma, muafiyet kararları |
| Format | PDF (kısmen gizleme içerir) |
| Bot koruması | 🟢 Yok |
| Mevcut indirilen | 0 (scraper yeni, test edilmedi) |
| Durum | 🔴 İlk çalıştırma bekleniyor |

**Gizleme (Masked OCR) notu:**
```python
# PDF içinde beyaz dikdörtgen üzerine beyaz metin → boş string döner
has_redaction = "[GİZLİ]" in text or len([b for b in blocks if b[4] == ""]) > 3
# Chunk metadata'sına ekle: LLM'e "Bu belgede X adet gizlenen alan mevcuttur" notu ver
```

**DETSİS:** ✅ Rekabet Kurumu Başkanlığı kayıtlı

---

### 3.2 KVKK (Kişisel Verileri Koruma Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `kvkk.gov.tr/karar-arama`

| Alan | Değer |
|---|---|
| Veri türü | Veri ihlali cezaları, ilke kararları |
| Format | HTML tablo (tam metin, yapılandırılmış) |
| Bot koruması | 🟢 Yok |
| Teknik araç | requests + BeautifulSoup |
| Öncelik | **Hemen — Faz 1 (en düşük asılı meyve)** |
| Tahmini geliştirme | ~2 saat |

**Özellik:** Karar no, tarih, ihlal konusu, ceza miktarı → structured metadata.
Enterprise segment (KVKK danışmanlığı) için anında değer.

**DETSİS:** ✅ "Kişisel Verileri Koruma Kurumu Başkanlığı" kayıtlı

---

### 3.3 KİK (Kamu İhale Kurumu)

**Scraper:** ❌ Yazılmadı
**URL:** `kik.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | İhale uyuşmazlık, fesat iptal, itiraz kararları |
| Format | HTML (sayfalı liste) |
| Bot koruması | 🟠 Form POST pagination |
| Teknik araç | `httpx` + `asyncio` (Playwright gerekmez) |
| Öncelik | Faz 2 başı |

**Pagination tekniği:**
```python
# Chrome DevTools → Network → XHR ile POST body yakala
body = {"pageIndex": 0, "pageSize": 10, "karar_tipi": "itirazkararı"}
# httpx.post() ile pageIndex artırarak tüm sayfalara eriş
```

**DETSİS:** ✅ "Kamu İhale Kurumu Başkanlığı" kayıtlı

---

### 3.4 SPK (Sermaye Piyasası Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `spk.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Haftalık bülten kararları, manipülasyon cezaları, şirket izinleri |
| Format | Dinamik HTML tablo + PDF |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + BeautifulSoup |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Sermaye Piyasası Kurulu Başkanlığı" kayıtlı

---

### 3.5 BDDK (Bankacılık Düzenleme ve Denetleme Kurumu)

**Scraper:** ❌ Yazılmadı
**URL:** `bddk.org.tr`

| Alan | Değer |
|---|---|
| Veri türü | Banka iptalleri, faaliyet izinleri, idari para cezaları, kurul kararları |
| Format | PDF (aranabilir metin — pymupdf direkt çalışır) |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + pymupdf |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Bankacılık Düzenleme ve Denetleme Kurumu Başkanlığı" kayıtlı

---

### 3.6 MASAK (Mali Suçları Araştırma Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `masak.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Kara para aklama risk bültenleri, uygulama kararları, rehberler |
| Format | PDF (taranmış — OCR gerektirir) |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + pytesseract (OCR fallback) |
| Öncelik | Faz 2 |

> ⚠️ **DETSİS'te YOK** — Hazine ve Maliye Bakanlığı bünyesinde ama bağımsız DETSİS kaydı yok.
> Mevzuat için de ayrı scraper veya KAYSİS'te Hazine Bakanlığı altında arama gerekebilir.

**OCR notu:** BDDK PDF'leri aranabilir metin içerir, MASAK raporları taranmıştır.
Aynı parser kullanmak kaliteyi düşürür. Strateji: önce pymupdf dene, boş dönerse OCR'a geç
(mevcut ETL fallback chain mantığıyla uyumlu).

---

### 3.7 RTÜK (Radyo ve Televizyon Üst Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `rtuk.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | TV/Radyo/İnternet yayın cezaları, kapatma kararları, ilke kararları |
| Format | HTML + PDF |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + BeautifulSoup |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Radyo ve Televizyon Üst Kurulu Başkanlığı" kayıtlı

---

### 3.8 EPDK (Enerji Piyasası Düzenleme Kurumu)

**Scraper:** ❌ Yazılmadı
**URL:** `epdk.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Elektrik/Doğalgaz/Petrol şirket ceza ve lisans kararları |
| Format | Dinamik HTML karar listesi + PDF |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + BeautifulSoup |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Enerji Piyasası Düzenleme Kurumu Başkanlığı" kayıtlı

---

### 3.9 TİHEK (Türkiye İnsan Hakları ve Eşitlik Kurumu) + Kamu Denetçiliği (Ombudsman)

**Scraper:** ❌ Yazılmadı

| Alan | Değer |
|---|---|
| Veri türü | Ayrımcılık cezaları, eşitlik ihlal kararları, Ombudsman tavsiye kararları |
| Format | PDF rapor dizinleri |
| Bot koruması | 🟢 Yok |
| Teknik araç | requests + pymupdf |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Türkiye İnsan Hakları ve Eşitlik Kurumu Başkanlığı" kayıtlı

---

## Bölüm 4 — Yargı Kurulları

### 4.1 YSK (Yüksek Seçim Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `ysk.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Seçim itiraz kararları, siyasi parti kararları, ilke kararları |
| Format | HTML + PDF |
| Bot koruması | 🟡 Orta |
| Öncelik | Faz 2 |

**DETSİS:** ✅ "Yüksek Seçim Kurulu" kayıtlı

---

### 4.2 HSK (Hâkimler ve Savcılar Kurulu)

**Scraper:** ❌ Yazılmadı
**URL:** `hsk.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Hâkim/savcı disiplin kararları, atama ilkeleri |
| Format | HTML + PDF |
| Bot koruması | 🟡 Orta |
| Öncelik | Faz 2-3 |

**DETSİS:** ✅ "Hâkimler ve Savcılar Kurulu Başkanlığı" kayıtlı

---

## Bölüm 5 — ADR / Tahkim Kararları

Alternatif uyuşmazlık çözümü kararları. Graph'ta `(:TahkimKarari)` node tipi ile ayrı modellenir.

> **Emsal ağırlığı notu:** Tahkim kararları genellikle tarafları bağlar, Yargıtay kararları gibi
> genel emsal değeri taşımaz. RAG retrieval'da rank hesabına dahil edilmeli:
> `emsal_agirlik: "dusuk"` — Yargıtay kararı ile aynı rank'te dönemez.

---

### 5.1 TBB Müşteri Hakem Heyeti (Türkiye Bankalar Birliği)

**Scraper:** ❌ Yazılmadı
**URL:** `tbb.org.tr`

| Alan | Değer |
|---|---|
| Veri türü | Bireysel/kurumsal kredi itirazı, kart uyuşmazlığı kararları |
| Format | JavaScript ağırlıklı arama arayüzü |
| Bot koruması | 🟠 Zor — Headless browser gerekir |
| Teknik araç | Playwright |
| Öncelik | Faz 2-3 |

---

### 5.2 Sigorta Tahkim Komisyonu

**Scraper:** ❌ Yazılmadı
**URL:** `sigortatahkim.org`

| Alan | Değer |
|---|---|
| Veri türü | Trafik kazası kusur oranı, hasar/değer kaybı hakem kararları |
| Format | Yıllık karar arşivi HTML/PDF |
| Bot koruması | 🟡 Orta |
| Teknik araç | requests + BeautifulSoup + pymupdf |
| Öncelik | Faz 2 (Tazminat hesaplama veritabanı için değerli) |

**Quantitative Law notu:**
```cypher
(:TazminatKarar {
  tarih: date,
  kusur_orani: 0.75,
  maddi_tazminat: 150000,
  manevi_tazminat: 50000,
  arac_degeri: 420000
})
// → "Benzer kazalarda ortalama tazminat nedir?" sorusuna Graph aggregation ile cevap
// MATCH (k:TazminatKarar) WHERE k.tarih > date("2022-01-01") RETURN avg(k.maddi_tazminat)
```

---

### 5.3 ISTAC ve TFF Tahkim

**Scraper:** ❌ Yazılmadı

| Alan | Değer |
|---|---|
| Veri türü | Uluslararası ticari tahkim (ISTAC), spor hukuku UÇK kararları (TFF) |
| Format | Duyuru/bülten özetleri, PDF |
| Bot koruması | 🟢 Kolay/Orta |
| Öncelik | Faz 3 |

**ISTAC notu:** Uluslararası ticaret hukuku için güçlü emsal — `emsal_agirlik: "orta"` (TBB'den yüksek, Yargıtay'dan düşük).

---

## Bölüm 6 — Diğer Özel Kaynaklar

### 6.1 Resmî Gazete Arşivi

**Scraper:** ❌ Yazılmadı (tasarım: `docs/analysis/mulga_temporal_cozum.md` Bölüm 13)
**URL:** `resmigazete.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Tüm yayımlanan mevzuat + bazı Danıştay/AYM kararları tam metni |
| Format | HTML + PDF |
| Bot koruması | 🟢 Kolay |
| Öncelik | Faz 2 — KMS tamamlandıktan sonra |

**Not:** KMS zaten ikincil kaynak olarak Resmî Gazete referanslarını içeriyor.
Ana kullanım: AYM iptal kararlarının yürürlük tarihi ("Gece Bekçisi" için) ve Danıştay kararlarının tam metni.

---

### 6.2 TBMM Açık Veri / Kanun Arama

**Scraper:** ❌ Yazılmadı
**URL:** `acikveri.tbmm.gov.tr`

| Alan | Değer |
|---|---|
| Veri türü | Kanun tasarıları, kabul edilen kanunlar, meclis tutanakları |
| Format | API mevcut |
| Bot koruması | 🟢 Yok |
| Teknik araç | API doğrudan |
| Öncelik | Faz 2-3 |

**DETSİS:** ✅ "Türkiye Büyük Millet Meclisi Başkanlığı" kayıtlı

---

### 6.3 e-Devlet Hukuki Belgeler

| Alan | Değer |
|---|---|
| Kapsam | Bazı kurumların e-Devlet üzerinden sunduğu belgeler |
| Durum | Analiz yapılmadı — Faz 3 değerlendirmesi |

---

## Bölüm 7 — Öncelik Sırası

| Öncelik | Kaynak | Scraper | Zorluk | Hafta |
|:---:|---|:---:|---|---|
| 1 | AYM Norm Kararları | ✅ Var | 🟢 | Devam — %5 tamamlandı |
| 2 | KMS Mevzuat | ✅ Var | 🟢 | Devam — %0 tamamlandı |
| 3 | mevzuatgov | ✅ Var | 🟢 | Devam — kısmen indirildi |
| 4 | Rekabet Kurumu | ✅ Var | 🟢 | Test edilmedi — çalıştır |
| 5 | **KVKK** | ❌ Yaz | 🟢 Kolay | Hemen |
| 6 | **Sayıştay** | ❌ Yaz | 🟡 Orta | Faz 2 başı |
| 7 | **Uyuşmazlık Mahkemesi** | ❌ Yaz | 🟢 Kolay | Faz 2 başı |
| 8 | **KİK** | ❌ Yaz | 🟠 Zor | Faz 2 |
| 9 | **Sigorta Tahkim** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 10 | **BDDK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 11 | **MASAK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 12 | **RTÜK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 13 | **SPK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 14 | **EPDK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 15 | **TİHEK + Ombudsman** | ❌ Yaz | 🟢 Kolay | Faz 2 |
| 16 | **YSK** | ❌ Yaz | 🟡 Orta | Faz 2 |
| 17 | **HSK** | ❌ Yaz | 🟡 Orta | Faz 2-3 |
| 18 | **Resmî Gazete** | ❌ Yaz | 🟢 Kolay | Faz 2 (KMS sonrası) |
| 19 | **TBMM Açık Veri** | ❌ Yaz | 🟢 Kolay | Faz 2-3 |
| 20 | **TBB Hakem Heyeti** | ❌ Yaz | 🟠 Zor | Faz 2-3 |
| 21 | **ISTAC + TFF Tahkim** | ❌ Yaz | 🟡 Orta | Faz 3 |
| 22 | **Danıştay** | ❌ Yaz | 🟠 Zor | Faz 2-3 (reCaptcha) |
| 23 | **Yargıtay** | ❌ Yaz | 🔴 Çok Zor | Faz 3 (Danıştay sonrası) |
| — | **UYAP Emsal** | ⛔ Bekle | 🔴 Çok Zor | Bakanlık protokolü sonrası |

---

## Bölüm 8 — DETSİS Kapsam Özeti

Aşağıdaki kurumların **mevzuatı** KAYSİS/KMS scraper ile kapsanmaktadır.
**Kararları** için ayrı scraper gereklidir.

| Kurum | DETSİS Kaydı | Mevzuat | Karar Scraper |
|---|---|---|---|
| Yargıtay | ✅ | KMS ile gelir | ❌ Yazılmadı |
| Danıştay | ✅ | KMS ile gelir | ❌ Yazılmadı |
| Sayıştay | ✅ | KMS ile gelir | ❌ Yazılmadı |
| Uyuşmazlık Mahkemesi | ✅ | KMS ile gelir | ❌ Yazılmadı |
| KVKK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| KİK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| SPK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| BDDK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| RTÜK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| EPDK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| TİHEK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| YSK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| HSK | ✅ | KMS ile gelir | ❌ Yazılmadı |
| TBMM | ✅ | KMS ile gelir | ❌ Yazılmadı |
| Rekabet Kurumu | ✅ | KMS ile gelir | ✅ Var (test bekleniyor) |
| AYM | ✅ | KMS ile gelir | ✅ Var (norm + siyasi parti) |
| **MASAK** | ❌ **DETSİS'te yok** | Ayrı gerekir | ❌ Yazılmadı |

---

*İlgili belgeler:*
- `docs/analysis/emsal_karar_kaynaklari.md` — Karar kaynakları stratejik haritası
- `docs/analysis/mulga_temporal_cozum.md` — Mülga/yürürlük tespiti ve Resmî Gazete tasarımı
- `docs/architecture/hukuk_veri_mimarisi.md` — 71 kaynak detaylı tablo
- `docs/architecture/platform.md` — Sistem mimarisi ve faz planı
