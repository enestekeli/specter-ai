# 🤖 Specter.ai V2.0 — RPA Mühendisi Teknik Analiz ve Kaynak Bazlı Uygulama Rehberi

> Bu doküman, Specter.ai'ın hedeflediği tüm veri kaynaklarının bir RPA mühendisi
> gözüyle teknik incelemesini içerir. Her kaynak için: hangi araç kullanılacak,
> hangi tuzaklar var, gerçek zorluk seviyesi nedir ve kaynak bazlı uygulama
> notları yer alır.
>
> **Diğer dokümanlarla ilişki:**
> - Kaynak listesi için bkz. `docs/hukuk_veri_mimarisi.md`
> - Karar kaynakları için bkz. `docs/emsal_karar_kaynaklari.md`
> - Genel mimari için bkz. `specter_ai_masterplan_v2.md`

---

## 0. Araç Seçim Rehberi (Karar Ağacı)

Her kaynağa başlamadan önce şu soruları sor:

```
1. Sayfa JavaScript render gerektiriyor mu?
   ├─ Hayır → requests/httpx yeterli
   └─ Evet  → XHR trafiği yakıtıp direkt API var mı?
              ├─ Evet → httpx ile direkt API çağrısı
              └─ Hayır → Playwright gerekli

2. Cloudflare var mı?
   ├─ Hayır → normal httpx
   └─ Evet  → curl_cffi (chrome impersonation)

3. CAPTCHA var mı?
   ├─ Yok         → otomatik geç
   ├─ reCaptcha v3 → playwright-stealth + insan simülasyonu
   ├─ hCaptcha    → 2captcha/CapSolver API
   └─ Görsel CAPTCHA → 2captcha image solving

4. Oturum (login) zorunlu mu?
   ├─ Hayır → devam
   └─ Evet  → UYAP/kurumsal protokol gerekli, teknik değil
```

---

## 1. Genel Zorluk Matrisi

```
Kaynak                | Yapı              | Gerçek Zorluk | Ana Engel
----------------------|-------------------|---------------|---------------------
Resmî Gazete          | Statik HTML       | ⭐            | Yok
TBMM Açık Veri        | REST API          | ⭐            | Yok
KAYSİS/KMS            | JSON API          | ⭐            | ✅ Tamamlandı
AYM                   | XHR/JSON          | ⭐⭐           | Pagination mantığı
KVKK                  | HTML Tablo + XHR  | ⭐⭐           | JS render
Sayıştay              | PDF arşivi        | ⭐⭐           | OCR kalitesi
Uyuşmazlık Mhk.       | Statik HTML+PDF   | ⭐⭐           | Yok
DETSİS                | Karma (HTML+API?) | ⭐⭐⭐         | Auth + Veri yapısı
mevzuat.gov.tr        | Dinamik HTML      | ⭐⭐⭐         | Rate limit + WAF
KİK                   | ASP.NET Form POST | ⭐⭐⭐         | __VIEWSTATE state
Bakanlık siteleri     | Çeşitli           | ⭐⭐           | Standart yok
Danıştay              | Dinamik + reCap   | ⭐⭐⭐⭐       | reCaptcha v3
Yargıtay              | CF + hCaptcha     | ⭐⭐⭐⭐⭐     | Cloudflare + hCaptcha
UYAP Emsal            | Oturum zorunlu    | ⭐⭐⭐⭐⭐     | Auth — dokunma
```

---

## 2. GRUP A — Şimdi Yaz, Bugün Çalışır

### 2.1 Resmî Gazete (`resmigazete.gov.tr`)

**Yapı:** Tamamen statik HTML. Tahmin edilebilir URL şeması.

**URL Şeması:**
```
https://www.resmigazete.gov.tr/eskiler/YYYY/MM/YYYYMMDD.htm   ← günlük dizin
https://www.resmigazete.gov.tr/eskiler/YYYY/MM/YYYYMMDD-1.htm ← 1. ek
https://www.resmigazete.gov.tr/eskiler/YYYY/MM/YYYYMMDD-2.htm ← 2. ek
```

**Araç:** `httpx` (async) + `lxml`

**Çekme stratejisi:**
```python
from datetime import date, timedelta
import httpx, asyncio
from lxml import html

BASE = "https://www.resmigazete.gov.tr/eskiler/{y}/{m:02d}/{y}{m:02d}{d:02d}.htm"

async def fetch_day(client, target_date):
    url = BASE.format(y=target_date.year, m=target_date.month, d=target_date.day)
    r = await client.get(url)
    if r.status_code == 404:
        return None  # tatil günü — hata değil
    tree = html.fromstring(r.text)
    # PDF ve HTML döküman linklerini topla
    links = tree.xpath('//a[contains(@href, ".pdf") or contains(@href, ".htm")]/@href')
    return links
```

**Tuzaklar:**
- Hafta sonu ve resmi tatil = 404. Try/except değil, status_code kontrolü yap.
- 2000-2010 arası PDF'ler taranmış görüntü — OCR pipeline zorunlu.
- Bazı günler çok sayıda Ek yayımlanır (Ek-1, Ek-2 ... Ek-8). Hepsini yakala.
- Her PDF sonunda "Başbakanlık Mevzuatı Geliştirme ve Yayın Genel Müdürlüğü"
  watermark sayfası var — son sayfa genellikle atılabilir.

**PDF kalite tespiti:**
```python
import pymupdf

def detect_pdf_type(pdf_path):
    doc = pymupdf.open(pdf_path)
    sample_text = doc[0].get_text()
    if len(sample_text.strip()) < 50:
        return "scanned"  # OCR gerekli
    if "þ" in sample_text or "ð" in sample_text:
        return "encoding_broken"  # encoding düzeltme gerekli
    return "searchable"
```

**Rate limiting:** Yok. Ama礼kibarlık için istek aralarına `0.5s` koy.
**Güncelleme frekansı:** Günlük. Gece Bekçisi bu kaynaktan tetiklenir.

---

### 2.2 TBMM Açık Veri (`acikveri.tbmm.gov.tr`)

**Yapı:** Gerçek REST API, JSON döner, dokümante.

**Endpoint'ler:**
```
GET /api/kanunlar                  ← tüm kanun listesi
GET /api/kanun/{id}                ← kanun detay + tam metin
GET /api/kanun/{id}/maddeler       ← madde listesi
GET /api/kanun/{id}/gerekce        ← kanun gerekçesi (kritik!)
GET /api/tutanaklar                ← meclis tutanakları
```

**Araç:** `httpx` async, `requests` bile yeterli.

**Neden kritik:** Kanun gerekçeleri — "bu kanun neden çıkarıldı, neyi amaçlıyor?" sorusuna yanıt. LLM bu gerekçeyle kanunu çok daha doğru yorumlar. Hiçbir rakip bu veriyi kullanmıyor.

**Tuzak:** Rate limit yok/çok gevşek ama paralel istekleri 10'da tut. API arada bakıma giriyor — retry mekanizması şart.

---

### 2.3 KAYSİS/KMS (`kms.kaysis.gov.tr`)

✅ **Faz 1'de tamamlandı.** Bkz. `kaysis_kurum_scraper.py`

Hatırlatma: Çekilen veri şu an JSONL formatında. Faz 2'nin ilk işi bu JSONL'yi Neo4j'a taşımak.

---

## 3. GRUP B — Birkaç Gün Çalışma, Gerçek Tuzaklar Var

### 3.1 AYM — Anayasa Mahkemesi

**İki ayrı sistem, ayrı crawler:**

#### 3.1.A Norm Kararları (`normkararlarbilgibankasi.anayasa.gov.tr`)

**Yapı:** JavaScript SPA. Ama arka planda XHR/JSON API.

**Gerçek endpoint (DevTools ile tespit edildi):**
```
POST /api/AnaPageSearch/AnaPageSearchNormKarar
Content-Type: application/json

{
  "baslangicTarihi": "",
  "bitisTarihi": "",
  "pageSize": 100,
  "pageNumber": 1,
  "esasNo": "",
  "kararNo": ""
}
```

**Araç:** `httpx` (async) — Playwright gerekmez.

```python
import httpx, asyncio

API = "https://normkararlarbilgibankasi.anayasa.gov.tr/api/AnaPageSearch/AnaPageSearchNormKarar"

async def fetch_all_norm_kararlar():
    all_kararlar = []
    page = 1
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            payload = {"pageSize": 100, "pageNumber": page,
                       "baslangicTarihi": "", "bitisTarihi": ""}
            r = await client.post(API, json=payload)
            data = r.json()

            if not data.get("items"):
                break  # son sayfa

            all_kararlar.extend(data["items"])
            print(f"Sayfa {page}: {len(data['items'])} karar")
            page += 1
            await asyncio.sleep(1)

    return all_kararlar
```

**Toplam hacim:** ~4.000 norm kararı. 1 saatte biter.

**Dikkat:** Her kararın tam metni ayrı bir PDF linki olarak dönüyor.
PDF linklerini toplu indir, `pymupdf` ile parse et.

#### 3.1.B Bireysel Başvuru (`bireyselbasvuru.anayasa.gov.tr`)

Benzer XHR mantığı ama endpoint farklı:
```
POST /api/BB/BBSearch
{
  "pageSize": 50,
  "pageNumber": 1,
  "basvuruNo": "",
  "kararTuru": ""   // "kabul_edilemezlik", "esas", "ihlal_yok", "ihlal"
}
```

**Toplam hacim:** ~80.000+ başvuru kararı. Bunların hepsine gerek yok — yalnızca
"ihlal" ve "esas" kararları değerli (yaklaşık 15.000-20.000).

---

### 3.2 KVKK (`kvkk.gov.tr`)

**Yapı:** React/Angular SPA. Karar listesi XHR ile yükleniyor.

**DevTools adımı:** `kvkk.gov.tr/karar-arama` sayfasını aç →
Network → XHR filtresi → herhangi bir filtre uygula. Gözükecek:
```
GET /api/kararlar?page=1&pageSize=20&kategori=&yil=
```

**Araç:** `httpx` async.

**Dikkat:** Bazı KVKK kararlarının tam metni sayfada HTML olarak yok, sadece PDF linki var.
Karma durum — her karar için kontrol et:
```python
def extract_kvkk_karar(item):
    if item.get("pdfUrl"):
        # PDF'i indir, pymupdf ile parse et
        return fetch_pdf_text(item["pdfUrl"])
    else:
        # HTML tam metin sayfasını çek
        return fetch_html_text(item["detayUrl"])
```

**Toplam hacim:** ~2.000 karar. 2-3 saatte biter.

---

### 3.3 Sayıştay (`sayistay.gov.tr`)

**Yapı:** İki ayrı bölüm — Temyiz Kurulu ve Daire Kararları. İkisi de PDF arşivi.

**Çekme stratejisi:** Yıllık arşiv sayfaları → PDF listesi → toplu indir.

```
sayistay.gov.tr/kararlar/temyiz-kurulu-kararlari/YYYY/
sayistay.gov.tr/kararlar/daire-kararlari/YYYY/
```

**PDF kalite durumu:**
- 2015+ : aranabilir metin, `pymupdf` direkt çalışır
- 2010-2015: karışık
- 2010 öncesi: çoğunlukla taranmış, OCR şart

**Parola korumalı PDF kontrolü:**
```python
doc = pymupdf.open("karar.pdf")
if doc.is_encrypted and not doc.authenticate(""):
    log_review(pdf_path, "encrypted_pdf")
    continue
```

**İki sütunlu layout sorunu (Sayıştay kararlarında sık):**
```python
def extract_columnar_pdf(page):
    blocks = page.get_text("blocks")
    mid_x = page.rect.width / 2
    left  = sorted([b for b in blocks if b[0] < mid_x],  key=lambda b: b[1])
    right = sorted([b for b in blocks if b[0] >= mid_x], key=lambda b: b[1])
    return " ".join(b[4] for b in left) + " " + " ".join(b[4] for b in right)
```

---

### 3.4 Uyuşmazlık Mahkemesi (`uyusmazlik.gov.tr`)

**Yapı:** Eski, statik HTML. Karar listesi yıl/tür bazlı sayfalarda.

**Araç:** `requests` + `lxml` (async bile gereksiz, hacim küçük)

Dizin yapısı:
```
uyusmazlik.gov.tr/kararlar/gorev-uyusmazligi/YYYY/
uyusmazlik.gov.tr/kararlar/huküm-uyusmazligi/YYYY/
```

Toplam hacim: ~5.000 karar. Yarım günde biter.

---

### 3.5 Bakanlık Siteleri (Genel Not)

201 kurumun büyük çoğunluğu benzer yapıda:
- `/mevzuat` dizini
- PDF linkleri `<a href>` içinde görünür
- Bot koruması yok

Bunlar için tek bir **generic crawler** yaz, site bazlı config ile yönet:

```python
SITE_CONFIGS = {
    "adalet.gov.tr": {
        "mevzuat_url": "https://mevzuat.adalet.gov.tr/",
        "pdf_xpath": '//a[contains(@href, ".pdf")]/@href',
        "encoding": "utf-8",
        "delay": 1.0
    },
    "sgk.gov.tr": {
        "mevzuat_url": "https://www.sgk.gov.tr/mevzuat/",
        "pdf_xpath": '//div[@class="mevzuat"]//a/@href',
        "encoding": "utf-8",
        "delay": 2.0
    },
    # ...
}
```

Her site için ayrı script değil — config driven generic crawler.
Birinin yapısı değişirse sadece config güncellenir, kod dokunulmaz.

**SGK özel uyarı:** Bazı PDF'ler `Content-Disposition: attachment` döndürüyor.
`follow_redirects=True` yetmez, response headers kontrol et:
```python
r = client.get(url)
content_type = r.headers.get("content-type", "")
if "application/pdf" in content_type or url.endswith(".pdf"):
    save_pdf(r.content, filename)
```

---

## 4. GRUP C — Gerçek Teknik Meydan Okuma

### 4.1 mevzuat.gov.tr

**Yapı:** Dinamik HTML. Cloudflare Free tier var, rate limit agresif.

**Araç:** `curl_cffi` (chrome120 impersonation)

**Rate limit davranışı:**
- İlk 50-100 istek: normal 200
- Sonra: ya 429, ya da "soft block" (200 döner ama boş sayfa gelir)
- Soft block tuzağı — en tehlikelisi:

```python
async def safe_fetch(client, url):
    r = await client.get(url)

    # Soft block tespiti
    if len(r.text) < 500 and r.status_code == 200:
        raise SoftBlockError(f"Soft block detected: {url}")

    # Rate limit
    if r.status_code == 429:
        retry_after = int(r.headers.get("Retry-After", 60))
        await asyncio.sleep(retry_after + 10)
        return await safe_fetch(client, url)  # tekrar dene

    return r
```

**Strateji:**
- Günlük max 500 istek
- İstek arası minimum 3-5 saniye
- Önce tüm URL'leri listele (ayrı bir "discovery" aşaması)
- Sonra gece boyunca yavaşça içerikleri çek

**mevzuat.gov.tr vs KAYSİS farkı:**
KAYSİS → kurumun kendi yönetmelik/genelgeleri
mevzuat.gov.tr → değişiklik işlenmiş konsolide kanun metinleri

İkisi farklı şeyler, ikisi de gerekli. KAYSİS bitti; mevzuat.gov.tr Faz 2'de.

---

### 4.2 KİK (`kik.gov.tr`)

**Yapı:** ASP.NET WebForms. `__VIEWSTATE` yönetimi kritik.

**Mekanizma:** ASP.NET her sayfa değişiminde `__VIEWSTATE` token'ı günceller.
Önceki sayfanın token'ını bir sonraki isteğe taşımazsan 500 alırsın.

```python
import httpx
from lxml import html as lxhtml

class KIKScraper:
    def __init__(self):
        self.client = httpx.Client(follow_redirects=True)
        self.session_cookies = {}

    def get_viewstate(self, page_html):
        tree = lxhtml.fromstring(page_html)
        return {
            "__VIEWSTATE": tree.xpath('//input[@name="__VIEWSTATE"]/@value')[0],
            "__VIEWSTATEGENERATOR": tree.xpath(
                '//input[@name="__VIEWSTATEGENERATOR"]/@value'
            )[0],
            "__EVENTVALIDATION": tree.xpath(
                '//input[@name="__EVENTVALIDATION"]/@value'
            )[0],
        }

    def search_kararlar(self, page_number=1):
        # Adım 1: Ana sayfayı çek, token'ları al
        r = self.client.get("https://www.kik.gov.tr/kik/karar-arama")
        tokens = self.get_viewstate(r.text)

        # Adım 2: POST ile arama yap (token'ları taşı)
        form_data = {
            **tokens,
            "__EVENTTARGET": "ctl00$ContentPlaceHolder1$GridView1",
            "__EVENTARGUMENT": f"Page${page_number}",
            "ctl00$ContentPlaceHolder1$ddlKararTuru": "0",
            "ctl00$ContentPlaceHolder1$btnAra": "Ara",
        }
        r2 = self.client.post(
            "https://www.kik.gov.tr/kik/karar-arama",
            data=form_data
        )
        return r2.text

    def scrape_all(self):
        page = 1
        while True:
            html_content = self.search_kararlar(page)
            kararlar = self.parse_kararlar(html_content)
            if not kararlar:
                break
            # işle...
            page += 1
```

**Tuzak 2:** Her karar için detay sayfasına gidince token yenileniyor.
Detay sayfaları için ayrı session state yönetimi gerekiyor.

**Tuzak 3:** Bazı kararlar sadece PDF — link `javascript:__doPostBack(...)` formatında.
Bu JavaScript click'ini Playwright ile tetiklemek gerekebilir.

---

### 4.3 Danıştay (`karararama.danistay.gov.tr`)

**Yapı:** Dinamik SPA + Google reCaptcha v3.

**reCaptcha v3 nasıl çalışır:**
v2'den farklı olarak kullanıcıya puzzle göstermez. Arka planda:
- Fare hareketlerini izler
- Klavye timing'ini ölçer
- Tarayıcı parmak izini analiz eder
- "İnsan skoru" üretir (0.0–1.0)
- Score < 0.5 ise form submit reddedilir

Headless browser varsayılan olarak düşük skor alır.

**Çözüm — playwright-stealth:**
```python
from playwright.async_api import async_playwright
from playwright_stealth import stealth_async
import random, asyncio

async def fetch_danistay_karar(karar_no):
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36",
            locale="tr-TR",
            timezone_id="Europe/Istanbul"
        )
        page = await context.new_page()
        await stealth_async(page)  # 40+ fingerprint tweak

        # İnsan gibi davran
        await page.goto("https://karararama.danistay.gov.tr")
        await asyncio.sleep(random.uniform(2, 4))
        await page.mouse.move(
            random.randint(200, 800),
            random.randint(200, 600)
        )
        await asyncio.sleep(random.uniform(1, 2))

        # Arama formunu doldur
        await page.fill("#kararNo", karar_no)
        await asyncio.sleep(random.uniform(0.5, 1.5))
        await page.click("#btnAra")
        await page.wait_for_load_state("networkidle")

        content = await page.content()
        await browser.close()
        return content
```

**Gerçekçi hız:** İstek başına 15-30 saniye bekle. Günde 500-800 karar üst limit.
Danıştay arşivi ~200.000 karar — bu hızda ~1 yıl.
→ Bakanlık veri paylaşım protokolü araştırılmalı.

---

### 4.4 Yargıtay (`karararama.yargitay.gov.tr`)

**Yapı:** Cloudflare Bot Management + hCaptcha. Piyasadaki en güçlü kombinasyon.

**Cloudflare'in Ne İzlediği:**
```
- TLS JA3 fingerprint      → requests/httpx anında yakalanır
- HTTP/2 header sırası     → tarayıcıya özgü sıralama bekleniyor
- Canvas fingerprint       → GPU tabanlı rendering parmak izi
- WebGL fingerprint
- Font rendering farkları
- navigator.webdriver flag → headless tespiti
- Mouse/keyboard timing    → bot davranış analizi
- IP reputation            → datacenter IP anında ban
```

**Araç yığını (doğru sırayla):**

```
Katman 1: curl_cffi (chrome120)
  → JA3 TLS parmak izini Chrome gibi gösterir
  → HTTP/2 header sırasını düzeltir

Katman 2: Türkiye ISP Residential Proxy
  → Datacenter IP = anında ban
  → Türkiye coğrafyası kritik (yabancı IP anomali tetikler)
  → Rotating proxy: her istek farklı IP

Katman 3: İstek zamanlama
  → İstek arası: random.uniform(5, 20) saniye
  → Burst yok: tek seferde max 10 istek, sonra 5 dakika bekle

Katman 4: hCaptcha çözümü (sadece zorunlu olduğunda)
  → 2captcha veya CapSolver
  → ~$1-3 / 1000 CAPTCHA
  → Her kararda değil, eşik aşılınca çıkıyor
```

```python
from curl_cffi import requests as cffi_requests
import time, random

session = cffi_requests.Session(impersonate="chrome120")

# Proxy ayarı
PROXY = {
    "http": "http://user:pass@tr-residential-proxy:port",
    "https": "http://user:pass@tr-residential-proxy:port"
}

def fetch_yargitay(url, max_retries=3):
    for attempt in range(max_retries):
        try:
            r = session.get(url, proxies=PROXY, timeout=30)

            # Soft block kontrolü
            if len(r.text) < 1000 and r.status_code == 200:
                wait = random.uniform(30, 90)
                time.sleep(wait)
                continue

            if r.status_code == 403:
                # Cloudflare challenge — daha uzun bekle
                time.sleep(random.uniform(60, 180))
                continue

            return r

        except Exception as e:
            time.sleep(random.uniform(10, 30))

    return None  # başarısız
```

**Gerçekçi hız:** Günde 200-500 karar. Yargıtay arşivi ~3.000.000+ karar.
Bu hızda onlarca yıl sürer.

**Pratik öneri — paralel strateji:**
1. **Teknik scraping:** Yeni (son 5 yıl) kararları çek — daha az, daha değerli.
2. **Veri lisansı görüşmesi:** Lexpera (Arıkan Hukuk) ve Kazancı Yayıncılık
   halihazırda bu veriyi lisanslı satıyor. Onlarla B2B veri paylaşım veya
   API anlaşması görüş.
3. **Yargıtay Bilişim Dairesi:** Bazı üniversiteler akademik veri protokolü
   imzalamış. Bu yol araştırılmalı.

---

## 5. DETSİS — Devlet Teşkilatı Merkezi Kayıt Sistemi

### 5.1 DETSİS Nedir, Neden Önemli

DETSİS (`detsis.gov.tr`), Türkiye'deki tüm kamu kurumlarının resmi hiyerarşik örgüt şemasını tutan merkezi kayıt sistemi. Bağlı olduğu sistem: Cumhurbaşkanlığı İnsan Kaynakları Ofisi.

İçerdiği veri:
- Her kurumun üst birimine bağlantısı (kim kimin altında)
- Kurumun yasal dayanağı (hangi kanunla kuruldu)
- Birimlerin görev tanımları
- Kadro yapısı (bazı bilgiler kamuya açık)
- Kurumun yetki sınırları

**Specter.ai için neden kritik:**
İdare hukuku davalarının büyük çoğunluğu "yetki" üzerine kurulu:
- "Bu kararı alan birim yetkili miydi?"
- "Üst kurum onayı gerekiyor muydu?"
- "Hangi kurum bu işlemi yapabilir?"

DETSİS bu soruları yanıtlamak için gerekli hiyerarşi haritasını tutuyor.
Örnek senaryo: Bir ihale iptal davası açıldığında sistem şunu yapabilmeli:
```
Karar → KİK kararı
  → Davalı: İl Özel İdaresi
  → DETSİS: İl Özel İdaresi → İçişleri Bakanlığı'na bağlı
  → Yetki itirazı için: hangi mahkeme görevli?
  → Danıştay içtihadı: İl Özel İdaresi'nin ihale kararları idare mahkemesinde
```

### 5.2 DETSİS Teknik Yapısı

**Erişim durumu:** Karma. Bazı bilgiler kamuya açık (`detsis.gov.tr`), bazıları kuruma özel giriş gerektiriyor.

Kamuya açık olan:
- Kurum arama arayüzü
- Temel hiyerarşi bilgisi (üst/alt kurum)
- Yasal dayanak (hangi kanun/KHK)
- İletişim bilgileri

Kamuya kapalı olan:
- Kadro detayları
- İç organizasyon şemaları
- Personel bilgileri

**Site yapısı:** Eski, form tabanlı ASP.NET veya Java. Muhtemelen `__VIEWSTATE` sorunu var (KİK ile benzer).

**Muhtemel endpoint tespiti:** DevTools ile `detsis.gov.tr/kurum-arama` sayfasını aç, arama yap, XHR trafiğini izle. Eğer JSON API varsa `httpx` yeterli. Yoksa `__VIEWSTATE` yönetimi gerekecek.

### 5.3 DETSİS Veri Çekme Stratejisi

**İki aşamalı yaklaşım:**

**Aşama 1 — Hiyerarşi haritası (öncelikli):**
Her kurumun üst kurum bağlantısını çek. Bunu yapmak için zaten elimizde `kurumlar_mevzuatli.json` var (201 kurum). Bu kurumların DETSİS ID'lerini eşle.

```python
# KAYSİS kurum adı → DETSİS kurum ID eşleme
# DETSİS arama formuna KAYSİS kurum adını gir, DETSİS ID'yi al

KURUM_ESLEME = {}

for kurum in mevzuatli_kurumlar:
    detsis_id = search_detsis(kurum["ad"])
    if detsis_id:
        hiyerarsi = get_detsis_hierarchy(detsis_id)
        KURUM_ESLEME[kurum["kaysis_id"]] = {
            "detsis_id": detsis_id,
            "ust_kurum": hiyerarsi["ust_kurum"],
            "yasal_dayanak": hiyerarsi["kanun_no"]
        }
```

**Aşama 2 — Neo4j'a Kurumsal Hiyerarşi Grafiği:**
```cypher
// DETSİS verisi Graph'ta bu şekilde modellenir
(:Kurum {id, ad, tur, kaysis_id, detsis_id})
(:Kurum)-[:BAGLIDIR {yasal_dayanak}]->(:Kurum)
(:Kurum)-[:KURULDU_ILE]->(:Kanun)

// Yetki sorgusu için:
MATCH (k:Kurum {ad: "İl Özel İdaresi"})-[:BAGLIDIR*1..5]->(ust:Kurum)
RETURN k, ust
// → Tüm üst kurumları bulur
```

### 5.4 DETSİS'in Gerçek Zorlukları

**Zorluk 1 — İsim uyuşmazlığı:**
KAYSİS'te "Enerji Piyasası Düzenleme Kurumu" diye geçen kurum DETSİS'te
"EPDK - Enerji Piyasası Düzenleme Kurulu" olabilir. Fuzzy matching şart:

```python
from rapidfuzz import fuzz

def find_detsis_match(kaysis_ad, detsis_kurumlar):
    scores = [
        (kurum, fuzz.token_sort_ratio(kaysis_ad, kurum["ad"]))
        for kurum in detsis_kurumlar
    ]
    best = max(scores, key=lambda x: x[1])
    if best[1] >= 85:  # %85 eşleşme eşiği
        return best[0]
    return None  # manuel eşleme gerekli
```

**Zorluk 2 — Tarihi değişiklikler:**
Kurumlar birleşiyor, bölünüyor, yeniden yapılandırılıyor.
"Gıda Tarım ve Hayvancılık Bakanlığı" → "Tarım ve Orman Bakanlığı" dönüştü.
DETSİS bu tarihi değişimleri gösteriyor mu? Muhtemelen yalnızca güncel yapıyı gösteriyor.
Tarihi kararlar için tarihi kurum yapısı gerekiyor — bu veriyi `mevzuat.gov.tr`'daki
reorganizasyon KHK'larından çıkarmak gerekecek.

**Zorluk 3 — Derinlik sınırı:**
DETSİS arama arayüzü muhtemelen 1-2 kademe gösteriyor.
"İl Müdürlüğü → İl Özel İdaresi → İçişleri Bakanlığı → Cumhurbaşkanlığı"
zincirinin tamamını görmek için birden fazla sorgu atmak gerekebilir.

**Zorluk 4 — Oturum zorunluluğu (belirsiz):**
Derin/detaylı bilgiler için e-devlet girişi gerekip gerekmediği test edilmeli.
Eğer oturum gerektiriyorsa: e-devlet test hesabı açılmalı ve
`selenium-wire` veya Playwright ile oturum yönetimi yapılmalı.

### 5.5 DETSİS — Öneri

1. **İlk: Manuel keşif.** `detsis.gov.tr`'yi tarayıcıda aç, DevTools'u izle.
   JSON API var mı? `__VIEWSTATE` mi? Oturum zorunlu mu? 30 dakikada anlaşılır.

2. **Beklenti yönetimi:** DETSİS ham hiyerarşi verisi veriyor, hukuki yorum değil.
   "Bu kurum yetkili miydi?" sorusu, hiyerarşi + ilgili kanun maddeleri + Danıştay
   içtihadı kombinasyonuyla yanıtlanır. DETSİS tek başına yetersiz.

3. **Graph entegrasyonu öncelikli.** DETSİS verisinin en büyük değeri Neo4j'da.
   Düz RAG'a metin olarak vermek değil, kurumsal hiyerarşiyi Graph node'u olarak
   modellemek kritik. Bu olmadan "yetki itirazı" analizleri yapılamaz.

---

## 6. PDF Çekme: Evrensel Tuzaklar ve Çözümler

Tüm kaynaklarda tekrarlayan PDF sorunları:

### 6.1 Encoding Bozukluğu (Türkçe Karakter)

Eski PDF'lerde Türkçe karakterler cp1254 veya latin-5 encoding ile gömülü.
`pymupdf` yanlış unicode döndürür — `ş` yerine `þ`, `ğ` yerine `ð` gelir.

```python
BOZUK_CHAR_MAP = {
    "þ": "ş", "Þ": "Ş",
    "ð": "ğ", "Ð": "Ğ",
    "ý": "ı", "Ý": "İ",
    "ü": "ü", "Ü": "Ü",  # bazen doğru gelir
    "ö": "ö"
}

def fix_encoding(text):
    for bozuk, dogru in BOZUK_CHAR_MAP.items():
        text = text.replace(bozuk, dogru)
    return text
```

### 6.2 İki Sütunlu Layout

Yargıtay ve AYM kararlarının bir kısmı iki sütunlu.
`pymupdf` sütunları soldan sağa okur → cümle ortasında bölünmüş metin çıkar.

```python
def extract_columnar_text(page):
    blocks = page.get_text("blocks")
    # Block formatı: (x0, y0, x1, y1, text, block_no, block_type)
    mid_x = page.rect.width / 2

    left_col  = sorted(
        [b for b in blocks if b[0] < mid_x and b[6] == 0],  # 0 = text block
        key=lambda b: b[1]
    )
    right_col = sorted(
        [b for b in blocks if b[0] >= mid_x and b[6] == 0],
        key=lambda b: b[1]
    )

    text = " ".join(b[4].strip() for b in left_col)
    text += " " + " ".join(b[4].strip() for b in right_col)
    return text
```

### 6.3 Büyük PDF'lerde Bellek Yönetimi

```python
def extract_large_pdf(pdf_path, chunk_size=10):
    """Sayfa sayfa işle, tüm PDF'yi belleğe alma."""
    doc = pymupdf.open(pdf_path)
    all_text = []

    for page_num in range(len(doc)):
        page = doc.load_page(page_num)
        text = page.get_text()
        all_text.append(text)
        del page  # belleği serbest bırak

        if page_num % chunk_size == 0:
            import gc
            gc.collect()

    doc.close()
    return "\n".join(all_text)
```

### 6.4 Parola Korumalı PDF

```python
def safe_open_pdf(pdf_path):
    doc = pymupdf.open(pdf_path)
    if doc.is_encrypted:
        # Boş parola ile dene (bazı PDF'ler böyle koruyor)
        if not doc.authenticate(""):
            log_review(pdf_path, reason="password_protected")
            doc.close()
            return None
    return doc
```

### 6.5 Hibrit OCR Kararı

```python
def should_use_ocr(page) -> bool:
    """Sayfanın OCR gerektirip gerektirmediğini tespit et."""
    text = page.get_text()

    # Çok az metin → taranmış görüntü
    if len(text.strip()) < 100:
        return True

    # Bozuk encoding işaretleri
    suspicious_chars = sum(1 for c in ["þ", "ð", "ý"] if c in text)
    if suspicious_chars > 5:
        return True  # encoding bozuk — OCR daha iyi sonuç verebilir

    # Görüntü içeren sayfa ama az metin
    image_list = page.get_images()
    if len(image_list) > 0 and len(text.strip()) < 200:
        return True

    return False
```

---

## 7. Genel Orkestrasyon Mimarisi

### 7.1 Worker + Queue Yapısı

```
┌─────────────────────────────────────────────┐
│              Redis Job Queue                │
│  "resmigazete:2024-03-15"                   │
│  "aym:norm:page_42"                         │
│  "kvkk:karar:2024/234"                      │
│  ...                                        │
└──────────────────┬──────────────────────────┘
                   │
       ┌───────────┼───────────┐
       ↓           ↓           ↓
  [Worker 1]  [Worker 2]  [Worker 3]
  resmigazete  aym/kvkk    kik/mevzuat
  (hızlı)      (orta)      (yavaş)
       │           │           │
       └───────────┼───────────┘
                   ↓
         [ETL Pipeline]
         parse → clean → chunk → embed → upsert
                   ↓
         [PostgreSQL Job Log]
         url | status | retry_count | error_msg | timestamp
```

### 7.2 Job Log Şeması

```sql
CREATE TABLE scrape_jobs (
    id          SERIAL PRIMARY KEY,
    source      VARCHAR(50),     -- 'resmigazete', 'aym', 'yargitay'...
    url         TEXT UNIQUE,
    status      VARCHAR(20),     -- 'pending', 'done', 'failed', 'skipped'
    retry_count INT DEFAULT 0,
    error_msg   TEXT,
    doc_type    VARCHAR(20),     -- 'pdf', 'html', 'json'
    created_at  TIMESTAMP,
    updated_at  TIMESTAMP
);

-- Dead letter: 3 kez başarısız
SELECT * FROM scrape_jobs WHERE retry_count >= 3 AND status = 'failed';
```

### 7.3 Öncelik Takvimi

```
Hafta 1 │ resmigazete.gov.tr     │ Kolay, Gece Bekçisi girdisi
        │ acikveri.tbmm.gov.tr  │ API var, 2 saatte biter
Hafta 2 │ AYM norm kararları    │ XHR, Graph omurgası
        │ KVKK kararları        │ Kolay, Enterprise değer
Hafta 3 │ Uyuşmazlık Mhk.       │ Statik, küçük hacim
        │ Sayıştay PDF'leri     │ OCR pipeline testi için iyi
Hafta 4 │ KİK (__VIEWSTATE)     │ ASP.NET state yönetimi
        │ DETSİS hiyerarşi      │ Manuel keşif + mapping
Hafta 5 │ mevzuat.gov.tr        │ Rate limit stratejisi
        │ Bakanlık siteleri     │ Generic crawler config
Hafta 6+│ Danıştay              │ playwright-stealth, yavaş
Hafta 8+│ Yargıtay              │ Altyapı kanıtlandıktan sonra
  —     │ UYAP Emsal            │ Bakanlık protokolü sonrası
```

---

## 8. Kütüphane Referansı

```python
# requirements.txt — RPA bileşenleri
httpx[http2]==0.27.*          # async HTTP, HTTP/2 desteği
curl_cffi==0.7.*              # Cloudflare bypass, TLS impersonation
playwright==1.44.*            # sadece CAPTCHA/JS zorunlu siteler için
playwright-stealth            # reCaptcha fingerprint maskeleme
lxml==5.*                     # hızlı HTML/XML parse
pymupdf==1.24.*               # PDF metin çıkarımı
pytesseract                   # OCR fallback
tenacity                      # retry logic (exponential backoff)
rapidfuzz                     # fuzzy string matching (DETSİS eşleme)
redis                         # job queue
twocaptcha-solver             # hCaptcha / reCaptcha çözümü

# Orkestrasyon (seçenekler)
# Basit başlangıç için:
apscheduler==3.*

# Üretim için:
# apache-airflow veya prefect
```

---
*Oluşturulma: 2026-03-27 | RPA Mühendisi Teknik Analiz v1.0*
