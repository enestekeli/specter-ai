# ⚖️ Specter.ai V2.0 - Emsal Karar ve İçtihat Kaynakları Master Planı

Bu döküman, Specter.ai RAG (Retrieval-Augmented Generation) sisteminin "İçtihat ve Karar" bacağını oluşturacak kaynakların stratejik haritasıdır. Mevzuatın (Kanun, Yönetmelik) aksine kararlar yapılandırılmamış (unstructured) metinler veya PDF belgeleri olarak yayımlanır ve kurumdan kuruma farklı web mimarilerine sahiptir. Toplam **~20 ana odak noktası** bulunmaktadır.

> [!IMPORTANT]
> **[MİMAR NOTU — Bu Dökümanı Kullanmadan Önce: Graph Şeması Önce Geliyor]**
>
> Bu 20 kaynaktan gelen kararlar ETL pipeline'a girmeden önce şu soru
> yanıtlanmış olmalı: "Her kararın Neo4j'da nasıl modelleneceği?"
>
> Minimum graph node şeması kararlar için:
> ```cypher
> (:Karar {
>   id: "uuid",
>   kurum: "YARGITAY",
>   daire: "9. HD",
>   karar_no: "2023/1234",
>   tarih: date("2023-05-15"),
>   ozet: "...",
>   qdrant_chunk_ids: ["uuid1", "uuid2", ...],
>   durum: "yururlukte"  // veya "mulga_riskli"
> })
> ```
>
> Bu şema kararlar ETL'e girmeden önce onaylanmış ve koda yansıtılmış olmalı.
> Sonradan şema değişikliği = tüm veri migrasyonu demek.

Aşağıdaki liste, içtihat türüne ve veri çekme (scraping) zorluğuna göre 3 ana kategoriye ayrılmıştır.

---

## 🏛️ Kategori 1: Yüksek Yargı ve Mahkemeler (7 Ana Kaynak)
Sistemin "Emsal İçtihat" omurgasıdır. Genellikle bot koruması (Cloudflare, hCaptcha, WAF) içerir.

| Kurum | Açıklama / Veri Türü | Zorluk / Koruma | Çözüm Stratejisi |
|:---|:---|:---|:---|
| **Anayasa Mahkemesi (AYM)** | Norm denetimi (iptal) ve Bireysel Başvuru kararları. | 🟡 **Orta** | JSON / XHR request intercepting ile proxy destekli kazıma. |
| **Yargıtay** | Hukuk/Ceza Genel Kurul ve Daire kararları. Asıl büyük içtihat havuzu. | 🔴 **Çok Zor** | hCaptcha ve Cloudflare mevcut. Playwright + Proxy rotasyonu + Captcha solver. |
| **Danıştay** | İdari yargı (devlete/belediyeye karşı açılan davalar) emsalleri. | 🟠 **Zor** | Google reCaptcha ve dinamik form yapısı. Playwright gerekir. |
| **UYAP Emsal Kararlar** | Adalet Bakanlığı İlk Derece ve İstinaf (BAM/BİM) kararları. | 🔴 **Çok Zor** | WAF ve API rate-limit. Oturum maskeleme / Playwright. |
| **Sayıştay** | Kamu zararı, ihale fesat, belediye zimmet/harcama kararları. | 🟡 **Orta** | Düzenli yayımlanan PDF raporlarının indirilip OCR/parse edilmesi. |
| **Uyuşmazlık Mahkemesi** | Adli ve İdari yargı arasındaki görev alanını belirleyen kararlar. | 🟢 **Kolay/Orta** | HTML yapılı listelerden ve kısmen PDF belgelerden metin çekimi. |
| **YSK ve HSK** | Hakim/Savcı kuralları, seçim itiraz kararları ve ilke kararları. | 🟡 **Orta** | Statik karar listelerinden HTML/PDF indirme. |

> [!WARNING]
> **[MİMAR UYARISI — Kategori 1 Kaynakları İçin Doğru Başlangıç Sırası]**
>
> Bu 7 kaynağa aynı anda saldırmak hem teknik hem operasyonel olarak başarısızlıkla
> sonuçlanır. Önerilen çalışma sırası ve gerekçeleri:
>
> **1. AYM (Hemen Başla):**
> Zorluk "Orta" olarak işaretlenmiş ama gerçekte Kolay'a yakın.
> `normkararlarbilgibankasi.anayasa.gov.tr` XHR trafiği incelendiğinde API
> endpoint'leri görünür. `requests` ile direkt JSON çekilebilir.
> Neden öncelikli: AYM iptal kararları Graph'taki
> `(:KanunMaddesi)<-[:IPTAL_ETTI]-(:Karar)` ilişkisini kuruyor.
> Bu ilişki olmadan "Gece Bekçisi" ve "mülga filtresi" çalışamaz.
> **AYM olmadan diğer tüm kaynaklar eksik kalır.**
>
> **2. Sayıştay ve Uyuşmazlık Mahkemesi (Faz 2 Başı):**
> PDF tabanlı, bot koruması yok, crawler 1-2 günde yazılır.
> Volüm Yargıtay'a kıyasla çok küçük. "Düşük asılı meyve."
>
> **3. Danıştay (Faz 2 Ortası):**
> reCaptcha mevcut. `playwright` + `2captcha` kombinasyonu gerekiyor.
> Ancak Danıştay arama sayfasının alternatifi: bazı Danıştay kararları
> Resmî Gazete'de de yayımlanıyor (tam metin). Resmî Gazete crawler
> tamamlandıktan sonra çakışan kararlar zaten sistemde olacak.
>
> **4. Yargıtay (Faz 2 Sonu — Altyapı Hazır Olduktan Sonra):**
> Cloudflare + hCaptcha = en karmaşık teknik senaryo.
> Proxy altyapısı (`curl_cffi` + ISP proxy) Danıştay'da test edilmeden
> Yargıtay'a uygulanmamalı. Her banlanan IP/subnet zaman kaybı.
>
> **5. UYAP Emsal (Bakanlık Protokolü Sonrası):**
> Bu kaynağa agresif scraping Adalet Bakanlığı ile
> sürdürülmek istenen resmi API protokol sürecini zehirleme riski taşır.
> Protokol imzalanana kadar beklemek, uzun vadede daha değerli.
>
> **[Teknik Detay — Yargıtay için Doğru Araç Seçimi]**
> ```
> # YANLIŞ: requests veya httpx ile direkt istek
> import requests
> r = requests.get("https://karararama.yargitay.gov.tr/...")
> # → Cloudflare 403 döner
>
> # DOĞRU: curl_cffi ile TLS impersonation
> from curl_cffi import requests as cffi_requests
> session = cffi_requests.Session(impersonate="chrome120")
> r = session.get("https://karararama.yargitay.gov.tr/...")
> # → TLS parmak izi Chrome gibi görünür
> ```
>
> hCaptcha için:
> ```python
> # 2captcha API entegrasyonu
> from twocaptcha import TwoCaptcha
> solver = TwoCaptcha(API_KEY)
> result = solver.hcaptcha(
>     sitekey='SITE_KEY',
>     url='https://karararama.yargitay.gov.tr'
> )
> captcha_token = result['code']
> # Bu token form POST'a eklenir
> ```

---

## 📋 Kategori 2: Bağımsız Kurullar ve İdari Otoriteler (10+ Kaynak)
Şirket hukuku (Corporate Law), bilişim ve ticaret avukatları için en değerli "İdari Ceza ve Kurul" kararları buradadır.

| Kurum | Açıklama / Veri Türü | Zorluk / Koruma | Çözüm Stratejisi |
|:---|:---|:---|:---|
| **KVKK** | Kişisel Verileri Koruma Kurulu ihlal cezası ve ilke kararları. | 🟢 **Kolay** | Dinamik HTML tablo. `requests` veya basit `bs4` kazıması yeterli. |
| **Rekabet Kurumu** | Tekel/Kartel rekabet soruşturmaları ve muafiyet kararları. | 🟠 **Zor** | Mahremiyet içeren, sansürlü/taranmış PDF formatındadır. "Masked OCR" gerekir. |
| **SPK** | Sermaye Piyasası Kurulu haftalık bülten kararları, manipülasyon cezaları. | 🟡 **Orta** | Dinamik web tabloları. |
| **Kamu İhale Kurumu (KİK)** | Devlete ait ihalelerdeki itiraz ve ihaleye fesat iptal kararları. | 🟠 **Zor** | Sayfalama (Pagination) için form POST işlemi gerekir. HTML Parse. |
| **RTÜK** | TV, Radyo ve İnternet yayınlarına yönelik ceza ve ilke kararları. | 🟡 **Orta** | HTML web sayfaları veya doğrudan belge arşivi. |
| **BDDK ve MASAK** | Bankacılık iptalleri, Kara Para Aklama risk bültenleri, kurul kararları. | 🟡 **Orta** | Ağırlıklı olarak periyodik yayınlanan PDF formatlı belgeler. |
| **TİHEK & Ombudsman** | Eşitlik/ayrımcılık cezaları ve Ombdusman tavsiye kararları. | 🟢 **Kolay** | Rapor dizinlerinden liste halinde PDF'lerin indirilmesi ve metin çıkarımı. |
| **EPDK** | Enerji piyasası doğalgaz/elektrik/petrol ceza ve şirket kararları. | 🟡 **Orta** | Kurul Kararları listesinden dinamik scraping. |

> [!NOTE]
> **[MİMAR NOTU — Kategori 2 Öncelik ve Uygulama Rehberi]**
>
> **KVKK — Şimdi, Bu Hafta:**
> `kvkk.gov.tr/karar-arama` tam metin HTML tablo. Karar no, tarih, ihlal konusu,
> ceza miktarı → structured metadata. Graph'a `(:KVKKKarar)` node olarak giriyor.
> Enterprise segment (KVKK danışmanlığı yapan şirket hukuk müşavirleri) için
> anında değer. 2 saatte çalışan bir crawler yazılabilir.
>
> **Rekabet Kurumu "Masked OCR" Detayı:**
> PDF içinde maske `████` karakterlerle değil, aslında beyaz dikdörtgen üzerine
> beyaz metin veya boş alan olarak uygulanıyor. `pymupdf` ile `page.get_text()`
> bu alanları boş string olarak döndürür.
> Chunk metadata'sına eklenecek flag:
> ```python
> has_redaction = "[GİZLİ]" in text or len([b for b in blocks if b[4] == ""]) > 3
> ```
> LLM'e context olarak: "Bu belgede {X} adet gizlenen alan mevcuttur" notu.
>
> **KİK Pagination Detayı:**
> `kik.gov.tr` karar listesi form POST ile sayfalıyor. Chrome DevTools → Network →
> XHR filtresi ile POST body yakalanır. Tipik body:
> `{"pageIndex": 0, "pageSize": 10, "karar_tipi": "itirazkararı"}`
> Bu body `httpx.post()` ile tekrar edilir, `pageIndex` artırılarak tüm sayfalara erişilir.
> Playwright gerektirmez — `httpx` + `asyncio` yeterli.
>
> **BDDK ve MASAK PDF'leri — OCR Kalitesi Uyarısı:**
> BDDK PDF'leri genellikle aranabilir metin içerir (`pymupdf` direkt çalışır).
> MASAK raporları ise çoğunlukla taranmış (OCR gerekir). İki kaynak için
> aynı parser kullanmak extraction kalitesini düşürür.
> Öneri: Her PDF için önce `pymupdf` text extraction dene; boş dönerse OCR'a geç.
> Bu mevcut ETL pipeline'da zaten var (CLAUDE.md'deki fallback chain mantığı).

---

## 🤝 Kategori 3: Alternatif Uyuşmazlık Çözümü (ADR) ve Tahkim (3 Spesifik Kaynak)
Alternatif çözüm yollarına başvuran kurumların seri çıkan sigorta/ticaret hakem heyeti kararları.

| Kurum | Açıklama / Veri Türü | Zorluk / Koruma | Çözüm Stratejisi |
|:---|:---|:---|:---|
| **T. Bankalar Birliği (TBB)** | Bireysel / Kurumsal müşteri kredi itirazları Müşteri Hakem Heyeti kararları. | 🟠 **Zor** | Arama arayüzü güçlü JavaScript formlarına dayanır. Headless browser. |
| **Sigorta Tahkim Komisyonu** | Trafik kazası kusur oranları, hasar/değer kaybı hakem kararları. | 🟡 **Orta** | Yıllık karar arşivi dizinlerinden toplu HTML/PDF indirme. |
| **TFF & ISTAC Tahkim** | TFF UÇK (Spor Hukuku) itirazları ve Ticari Tahkim duyuruları. | 🟢 **Kolay/Orta** | Duyurular ve bülten özetlerinden kazıma. |

> [!NOTE]
> **[MİMAR NOTU — ADR Kararlarının Graph'taki Özel Rolü]**
>
> Tahkim ve hakem heyeti kararları Yargıtay/Danıştay kararlarından farklı:
> Bunlar genellikle final (itiraz edilemeyen) ve yalnızca tarafları bağlıyor.
> Ancak emsal değeri açısından önemli fark var:
>
> - ISTAC kararları → Uluslararası ticaret hukuku için güçlü emsal
> - TBB Hakem Heyeti → Bankacılık tüketici hukuku için emsal
> - Sigorta Tahkim → Tazminat hesaplama rakamları için değerli
>
> Graph'ta bu kararlar için ayrı node tipi:
> ```cypher
> (:TahkimKarari {
>   id, kurum, tarih, karar_no,
>   baglayici: false,        // genellikle sadece tarafları bağlar
>   emsal_agirlik: "dusuk"  // Yargıtay kararına göre ağırlık
> })
> ```
> RAG retrieval'da emsal ağırlığı rank'e dahil edilmeli.
> Bir Yargıtay kararı ile TBB hakem kararı aynı rank'te dönemez.
>
> **Sigorta Tahkim — Quantitative Law için Kaynak:**
> Trafik kazası tazminat kararları rakam içeriyor. Bu rakamlar LLM'e
> salt metin olarak verilmemeli; structured olarak Graph'a girilmeli:
> ```cypher
> (:TazminatKarar {
>   tarih, kusur_orani: 0.75, maddi_tazminat: 150000,
>   manevi_tazminat: 50000, araç_degeri: 420000
> })
> ```
> Bu verilerle "benzer kazalarda ortalama tazminat nedir?" sorusuna
> Graph aggregation query ile cevap verilebilir.
> `MATCH (k:TazminatKarar) WHERE k.tarih > date("2022-01-01") RETURN avg(k.maddi_tazminat)`

---

## 🛠️ Teknik Entegrasyon ve Mimari Yaklaşım

- **Merkezi Olmayan Yapı (Decentralized Scraping):** E-Devlet listesindeki mevzuat gibi hepsi tek tipe uymadığı için, bu 20 kurum için tek bir `master_scraper` kullanılamaz.
- **Worker (İşçi) Scriptler:** Her hedef için, o hedefin özel güvenlik duvarını ve arayüz yapısını aşacak minyatür scraper scriptler yazılacaktır (Örn: `karar_scraper_kvkk.py`, `karar_scraper_aym.py`).
- **Veri Standardizasyonu:** Bu 20 farklı bacaktan gelen karar metinleri (PDF, HTML, JSON fark etmeksizin) parçalanıp standart bir RAG JSON formatına dönüştürülecektir. (Örn: `{"kurum": "KVKK", "karar_tarihi": "2023-05-12", "karar_no": "2023/15", "tam_metin": "..."}`)

> [!IMPORTANT]
> **[MİMAR NOTU — "Veri Standardizasyonu" Şemasına Eksik Alanlar]**
>
> Mevcut JSON formatı (`kurum`, `karar_tarihi`, `karar_no`, `tam_metin`)
> RAG için minimum. Graph + Vector hybrid mimari için bu şema yetersiz.
>
> **Genişletilmiş zorunlu şema:**
> ```json
> {
>   "kurum": "KVKK",
>   "karar_tarihi": "2023-05-12",
>   "karar_no": "2023/15",
>   "kaynak_url": "https://kvkk.gov.tr/karar/...",
>   "kaynak_tipi": "html",
>
>   "graph_node_id": null,        // Neo4j'a eklendikten sonra doldurulur
>   "kanun_referanslari": [       // NER ile otomatik çıkarılır
>     {"kanun": "KVKK", "madde": "12"},
>     {"kanun": "KVKK", "madde": "6"}
>   ],
>   "karar_tipi": "idari_para_cezasi",
>   "emsal_agirlik": "orta",      // kurum tipine göre önceden atanır
>   "has_redaction": false,
>   "ocr_kullanildi": false,
>
>   "chunks": [                   // ETL pipeline çıktısı
>     {
>       "chunk_id": "uuid",
>       "text": "...",
>       "token_count": 512,
>       "qdrant_id": null         // Qdrant'a yüklendikten sonra doldurulur
>     }
>   ]
> }
> ```
>
> **"Merkezi Olmayan Yapı" için Orkestrasyon Şart:**
> Her kaynak için ayrı worker script doğru yaklaşım, ancak 20 worker script'in
> koordinasyonu için bir orkestratöre ihtiyaç var.
> `APScheduler` (mevcut ETL'de kullanılabilir) basit senaryolar için yeterli.
> Üretimde: `Apache Airflow` veya `Prefect` önerilir.
> Her worker'ın çalışma süresi, hata sayısı ve çekilen döküman sayısı
> merkezi dashboard'dan izlenebilmeli.
>
> **Chunk Boyutu Uyarısı — Karar Metinleri İçin:**
> Mevcut ETL pipeline 300 token/chunk kullanıyor.
> Emsal kararlar için bu yetersiz: Bir Yargıtay kararının gerekçesi ile
> hükmü arasındaki mantıksal bağ 300 token'da kopar.
>
> Önerilen strateji (parent-child):
> ```
> Parent chunk: 1024 token  → LLM'e gönderilen context
> Child chunk:   256 token  → Qdrant'ta arama yapılan birim
>
> Retrieval: child üzerinden yapılır
> Context: parent chunk LLM'e verilir
> ```
> Bu LlamaIndex "Small-to-Big Retrieval" pattern'i.
> Mevcut `etl_pipeline_script.py`'de `MAX_TOKENS = 300` değiştirilmeli.

---

## 📊 Öncelik Matrisi: Hangi Kaynağa Ne Zaman Başlanmalı

| Öncelik | Kaynak | Hafta | Gerekçe |
|:---:|:---|:---:|:---|
| 1 | AYM Norm Kararları | 1-2 | Graph'ın "mülga" ilişkisinin tek kaynağı. |
| 2 | KVKK Kararları | 1-2 | Kolay, hızlı, Enterprise değeri yüksek. |
| 3 | Sayıştay PDF'leri | 2-3 | Bot koruması yok, kamu harcama davası emsali. |
| 4 | Uyuşmazlık Mahkemesi | 2-3 | Kolay HTML, görev itirazı davaları için şart. |
| 5 | KİK Kararları | 3-4 | form POST çözüldü, ihale hukuku için kritik. |
| 6 | Sigorta Tahkim | 3-4 | Tazminat hesaplama veritabanı. |
| 7 | BDDK / MASAK | 4-5 | PDF tabanlı, bankacılık hukuku için. |
| 8 | Danıştay | 5-7 | reCaptcha çözümü + altyapı testi gerekli. |
| 9 | Rekabet Kurumu | 6-8 | Masked OCR karmaşık, ama değeri yüksek. |
| 10 | Yargıtay | 8+ | En zor, en hacimli — altyapı kanıtlandıktan sonra. |
| — | UYAP Emsal | Bakanlık sonrası | Agresif scraping protokol sürecini riske atar. |

> [!NOTE]
> **[MİMAR NOTU — Bu Matris Sabit Değil]**
> Tablo bir başlangıç noktası. İlk 2-3 crawler çalıştırıldıktan sonra
> her kaynağın gerçek zorluk seviyesi netleşecek ve sıralama güncellenebilir.
> Başarı metriği: "çekilen döküman sayısı" değil "Graph'a başarıyla bağlanan
> karar + kanun madde ilişkisi sayısı."

---
*Son güncelleme: 2026-03-27 — Mimari inceleme notları eklendi.*
