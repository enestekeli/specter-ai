# 🏛️ Specter.ai V2.0 - Kapsamlı Türkiye Hukuk Veri Mimarisi ve Ekstraksiyon Stratejisi

> [!IMPORTANT]
> Bu doküman, Specter.ai RAG (Retrieval-Augmented Generation) altyapısında kullanılacak tüm Türkiye hukuku açık kaynaklarının en ince detayına kadar haritalandırılmış nihai versiyonudur. Tüm Bakanlıklar, E-Devlet altyapısı, detaylı yargı alt-domain'leri, sicil otoriteleri, otonom idareler ve akademi merkezleri analiz edilerek sistem topolojisi çizilmiştir.

> [!NOTE]
> **[MİMAR NOTU — Bu Dökümanı Okumadan Önce]**
> Buradaki kaynaklar iki tamamen farklı amaç için kullanılıyor:
> - **Mevzuat kaynakları** (Tablo 1, 3): Kanun madde metinleri → Neo4j KanunMaddesi node'larını doldurur.
> - **Emsal karar kaynakları** (Tablo 2): Karar metinleri → Neo4j Karar node'larını + Qdrant vektörlerini doldurur.
>
> Bu iki tip veri **farklı ETL pipeline'larından** geçmeli. Mevzuat chunk'ı genellikle
> 1 madde = 1 node. Karar chunk'ı parent-child hiyerarşisi gerektirir.
> Her iki tip için aynı `etl_pipeline_script.py`'yi kullanmak mümkün ama
> chunk stratejisi, metadata şeması ve graph bağlantısı ayrı konfigüre edilmeli.

---

## 1. Ana Statüko ve Merkezi İdare Mevzuatı (Kanun, KHK, Yönetmelik)

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi ve Zorluk Seviyesi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **Resmî Gazete** | `resmigazete.gov.tr` | Kanun, Yönetmelik, Tebliğ, Emsal Kararlar | **[Kolay]** HTML DOM Parsing. Güçlü HTML yapısı vardır. | Günlük |
| **Mevzuat Bilgi Sistemi** | `mevzuat.gov.tr` | Konsolide / Değişiklik İşlenmiş Mevzuat | **[Orta-Zor]** WAF & Rate Limiting. Targeted HTML Scraping. | Hedefli Delta Sync |
| **TBMM Kanunlar & Açık Veri** | `tbmm.gov.tr/kanunlar` <br> `acikveri.tbmm.gov.tr` | Kanun tasarıları, Tutanaklar, Gerekçeler | **[Kolay]** Resmî JSON/XML API'leri mevcuttur. | Haftalık |
| **Adalet Bak. Mevzuat** | `mevzuat.adalet.gov.tr`| Adalet Bakanlığı kanun ve yönetmelik arşivi| **[Kolay]** Statik metin ve HTML dokümanlar. | Aylık |
| **CB Kararları & Genelgeler**| `tccb.gov.tr` <br> `cbiko.gov.tr` | Cumhurbaşkanlığı Genelgeleri, Atamalar | **[Kolay]** Basit web crawler, PDF indirme. | Haftalık |

> [!NOTE]
> **[MİMAR NOTU — Tablo 1 Öncelik ve Uygulama Sırası]**
>
> **Resmî Gazete — İlk Başlangıç Noktası (Bu Hafta):**
> Bot koruması yok, günlük yayın, sitemap düzenli. Gece Bekçisi'nin ham girdisi.
> Ek olarak: Her yayınlanan mevzuatın Graph'taki `(:Kanun)-[:YAYIMLANDI]->(ResmiGazete)`
> ilişkisini kuracak `rg_sayi` ve `rg_tarih` metadata'sı her chunk'a eklenmeli.
>
> **mevzuat.gov.tr — Dikkat: Konsolide Metin Farkı Kritik:**
> Bu site Resmî Gazete'den farklı. Buradaki metin, tüm değişiklikler işlenmiş
> güncel hâl. Örneğin: Bir kanun 10 kez değiştirildiyse Resmî Gazete'de 11 ayrı
> metin var, `mevzuat.gov.tr`'de tek güncel metin var.
> Graph'ta iki node tipi ayrı tutulmalı:
> - `(:KanunVersiyon {tarih, rg_sayi})` — tarihi versiyon
> - `(:KanunGuncel {son_guncelleme})` — konsolide metin
> Rate limiting için: `time.sleep(5)` yetersiz; `tenacity` + exponential backoff
> + günlük istek limiti (max 500 istek/gün) kurgulanmalı.
>
> **TBMM Açık Veri API'si — Gizli Hazine:**
> `acikveri.tbmm.gov.tr` çoğu zaman gözden kaçıyor. Kanun gerekçeleri
> (neden çıkarıldı?) RAG sistemi için son derece değerli; LLM kanun yorumunu
> gerekçeyle birlikte okursa yanıtları çok daha isabetli olur.

---

## 2. Yüksek Yargı, Seçim ve Emsal İçtihat Ağları

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi ve Zorluk Seviyesi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **Yargıtay Sistemleri** | `karararama.yargitay.gov.tr`<br>`ictihatmerkezi.yargitay.gov.tr` | Genel / Daire Kurul Kararları, Emsal Kararlar | **[Çok Zor]** hCaptcha, Cloudflare. _Puppeteer + Proxy_ zorunlu. | Haftalık |
| **Danıştay** | `karararama.danistay.gov.tr`| İdari Yargı Emsalleri | **[Zor]** reCaptcha. Headless Browser + DOM Wait. | Haftalık |
| **Anayasa Mahkemesi (AYM)** | `normkararlarbilgibankasi.anayasa.gov.tr`<br>`bireyselbasvuru.anayasa.gov.tr` | İptal (Norm Denetimi) ve Bireysel Başvuru | **[Orta]** JS XHR intercepting ile JSON veriler yakalanabilir. | Günlük / Haftalık |
| **Sayıştay** | `sayistay.gov.tr` | Temyiz ve Daire Kararları (ayrı bölüm) | **[Orta-Zor]** Tesseract/PyMuPDF OCR pipeline gerekir. | Aylık / Yıllık |
| **UYAP Emsal Karar** | `emsal.uyap.gov.tr` | Adalet Bk. tüm emsal kararları (Yargıtay/Danıştay/BAM) | **[Çok Zor]** Sisteme entegre gateway'leri Bypass etme veya UI otomasyonu. İstinaf kararları için nadir açık noktadır. | Haftalık |
| **Uyuşmazlık Mahkemesi** | `uyusmazlik.gov.tr` | Görev ve Hüküm uyuşmazlığı | **[Orta]** Statik HTML linklerinden toplu PDF madenciliği. | Aylık |
| **HSK & YSK** | `hsk.gov.tr`, `ysk.gov.tr` | İlke kararları, Seçim emsalleri | **[Orta]** Düz HTML ve doküman kazıma. | Dönemsel / Aylık |

> [!WARNING]
> **[MİMAR UYARISI — Tablo 2 Teknik Detay ve Risk Analizi]**
>
> **AYM — İkinci Başlangıç Noktası (Hemen Başla):**
> "JS XHR intercepting ile JSON veriler yakalanabilir" ifadesi doğru.
> Tarayıcı Network tab'ından `normkararlarbilgibankasi.anayasa.gov.tr/api/`
> endpoint'leri tespit edilebilir. `requests` veya `httpx` ile direkt JSON çekilir,
> Playwright gerekmez. Bu kararlar Graph'taki en kritik node'lar:
> `(:Karar {kurum:"AYM"})-[:IPTAL_ETTI]->(:KanunMaddesi)` ilişkisini kuruyor.
> **Bu ilişki olmadan Gece Bekçisi çalışamaz.**
>
> **Yargıtay — Faz 2 Sonuna Bırak, Ama Şimdiden Hazırlan:**
> hCaptcha + Cloudflare kombinasyonu için teknik strateji:
>
> YANLIŞ yaklaşım: `requests` veya standart `httpx` ile deneme.
> Cloudflare JA3 TLS parmak izinden anında tanır ve banlar.
>
> DOĞRU yaklaşım katmanları:
> ```
> Katman 1: curl_cffi (chrome120 impersonation) + Türkiye ISP proxy
>           → Statik listeleme sayfaları için yeterli
> Katman 2: Playwright-stealth + residential proxy
>           → Karar tam metin sayfaları için
> Katman 3: 2captcha/CapSolver API (~$1-3/1000 CAPTCHA)
>           → Yalnızca hCaptcha zorunlu sayfalarda
> ```
> Toplam maliyet tahmini (ilk tam çekim, ~3M karar):
> - ISP Proxy: ~$500-800/ay × 3 ay = $1500-2400
> - CAPTCHA solver: ~$300-500 (tek seferlik)
> - Sunucu maliyeti: değişken
>
> **Yasal çerçeve notu:** Yargıtay kararları kamu verisi ve erişim yasal.
> Ancak yoğun otomatik erişim sistem stresine yol açarsa TCK 243 (izinsiz
> sistem erişimi) kapsamında değerlendirilebilir. Politeness delay şart.
> Alternatif: Yargıtay Bilişim Dairesi ile veri paylaşım protokolü araştırılmalı —
> bazı akademik kurumlar bu yolu kullanıyor.
>
> **UYAP Emsal — En Riskli, En Değerli:**
> `emsal.uyap.gov.tr` istinaf (BAM/BİM) kararlarını içeriyor ve başka yerde yok.
> Ancak "gateway bypass veya UI otomasyonu" ifadesi teknik olarak doğruysa da
> riskli. UYAP sistemi devlet altyapısı — agresif scraping
> Bakanlık ile sürdürülmek istenen API protokol sürecini zehirleyebilir.
> Bu kaynak, Bakanlık protokolü sonrasına bırakılmalı.

---

## 3. Tüm Bakanlıklar ve Bağlı Kurumların Yasal Kaynakları

| Bakanlık / Kurum | Spesifik Platform URL | İçerik Tipi | Zorluk Seviyesi |
|:---|:---|:---|:---|
| **Adalet Bakanlığı** | `adalet.gov.tr` | Ceza, hukuk mevzuatı, idari genelgeler | **[Kolay]** |
| **İçişleri Bakanlığı** | `icisleri.gov.tr` | Mülki İdare Mevzuatı | **[Orta]** |
| **Emniyet Genel M. (EGM)** | `egm.gov.tr/mevzuat` | Emniyet mevzuatı, Polis Disiplin mevzuatı | **[Kolay]** |
| **Jandarma Genel K.** | `jandarma.gov.tr` | Kolluk Kuvvetleri Mevzuat Bölümü | **[Kolay]** |
| **Hazine ve Maliye** | `hmb.gov.tr` | Mali Mevzuat, Hazine Kararları | **[Orta]** |
| **HMB Muhasebat GM** | `ms.hmb.gov.tr` | **[YENİ]** Kamu harcama, ihale ve muhasebat tebliğleri | **[Orta]** |
| **Gelir İdaresi (GİB)** | `gib.gov.tr/mevzuat` | **[KRİTİK]** Vergi kanunları, sirküler ve idari özelgeler | **[Zor]** |
| **Çalışma Bak. (ÇSGB)** | `csgb.gov.tr` | İş hukuku, İSG yönetmelikleri | **[Orta]** |
| **SGK** | `sgk.gov.tr/mevzuat` | SGK Yönetim Kurulu Kararları, Genelgeler | **[Zor]** |
| **Çevre, Şehircilik (ÇŞİDB)** | `csb.gov.tr` / `hukuk.csb.gov.tr`| İmar Hukuku, ÇED, Hukuk Birimi Görüşleri | **[Orta]** |
| **Sağlık Bakanlığı** | `saglik.gov.tr/mevzuat` | Tıp/Sağlık mevzuatı, Hastane yönetmelikleri | **[Kolay]** |
| **Milli Eğitim (MEB)** | `meb.gov.tr/mevzuat` | Devlet/Özel okul regülasyonları | **[Kolay]** |
| **Ticaret Bakanlığı** | `ticaret.gov.tr/mevzuat` | Ticaret Hukuku, Gümrük mevzuatı | **[Orta]** |
| **Dışişleri Bakanlığı** | `mfa.gov.tr` | Uluslararası antlaşmalar, Çifte Vergilendirme anlaşmaları | **[Kolay]** |
| **Diğer Bakanlıklar** | `uab.gov.tr`, `tarimorman.gov.tr`, `enerji.gov.tr`, `ktb.gov.tr`, `msb.gov.tr` | Sektörel mevzuatlar | **[Orta - Kolay]** |

> [!NOTE]
> **[MİMAR NOTU — Bakanlık Mevzuatında Birincil/İkincil Kaynak Çakışması]**
>
> 201 kurumun mevzuatı KAYSİS'ten zaten çekildi (Faz 1). Bu tablodaki
> bakanlık siteleri neden tekrar kazınacak?
>
> Fark şu: KAYSİS'teki mevzuat kurumun *kendi yayımladıkları* (genelge, yönerge).
> Bakanlık sitelerindeki mevzuat ise kanun + KHK + yönetmelik tam metinleri.
> Bunlar farklı şeyler ve ikisi de Graph'a gerekli.
>
> **GİB Özelgeler — Kritik Eksik Veri:**
> Özelgeler (önceki adı mukteza) bireysel vergi yorumlarıdır ve hukuki emsal
> değeri taşır. `gib.gov.tr/özelge-sistemi` ayrı bir crawler gerektirir.
> Vergi avukatlığı için bu veri olmadan sistem zayıf kalır. Zorluk seviyesi
> "Zor" olarak işaretlenmiş ancak önemi nedeniyle Faz 2'ye alınmalı.
>
> **SGK Genelgeleri — Gizli İş Hukuku Hazinesi:**
> İş hukuku pilotu için SGK genelgeleri şart. "Zor" seviyesi doğru ancak
> `sgk.gov.tr/mevzuat` dizini oldukça düzenli. Selenium olmadan
> `requests + bs4` ile çekilebilir, bot koruması zayıf.

---

## 4. Finans, Ticaret ve Sermaye Piyasası Regülatörleri (Enterprise Core) 📈

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **SPK Sistemi** | `spk.gov.tr`<br>`mevzuat.spk.gov.tr`| SPK kanun, tebliğ, yönetmelik tam metinleri | **[Zor]** Tablo Extract gerekir. | Haftalık |
| **KAP** | `kap.org.tr` | Şirket Finansal Bildirimleri, BİST İşlemleri | **[Kolay]** JSON API | Gerçek Zamanlı |
| **TCMB** | `tcmb.gov.tr` | MB İhracat Genelgeleri, Bankacılık Talimatları | **[Orta]** EVDS API'si mevcut. | Günlük |
| **BDDK** | `bddk.org.tr` | Bankacılık mevzuatı, Kurul Kararları | **[Orta]** PDF okuması. | Haftalık |
| **MASAK** | `masak.gov.tr` / `masak.hmb.gov.tr`| Mali Suçlar, Kara Para Mevzuatı | **[Orta]** PDF Chunking. | Aylık |
| **VDK (Vergi Denetim)** | `vdk.gov.tr`| Vergi İnceleme Rehberleri, Müfettiş Genelgeleri | **[Orta]** Vergi uyuşmazlığında temel rehber. | Yıllık |

> [!NOTE]
> **[MİMAR NOTU — TCMB EVDS API: Quantitative Law için Temel Bileşen]**
>
> TCMB'nin EVDS (Elektronik Veri Dağıtım Sistemi) API'si açık ve belgelenmiş:
> `evds2.tcmb.gov.tr/service/evds/`
> API key ile günlük reeskont faizi, kur, enflasyon verisi JSON olarak çekilebilir.
>
> Bu verinin RAG sistemine entegrasyonu projenin en güçlü differentiator'larından biri:
> ```python
> # Tazminat hesabı örneği
> # Sistem bu hesabı LLM + EVDS verisiyle otomatik yapabilir:
> # Anapar × (1 + reeskont_faizi)^süre × TÜFE_endeksi = güncel tazminat
> ```
> Rakip hiçbir Türk LegalTech sistemi bu hesabı otomatik yapmıyor.
> EVDS entegrasyonu Faz 2'ye alınmalı, Faz 4'e bırakılmamalı.
>
> **KAP JSON API — Şirket Hukuku için Anlık Veri:**
> `kap.org.tr` borsa bildirimleri için düzenli JSON API sunuyor.
> Ticaret/sermaye piyasası davaları için şirketin o tarihteki kamuya açık
> durumunu retrospektif sorgulamak mümkün olacak.

---

## 5. Sektörel Düzenleyici Kurullar ve Otonom Siciller

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **KVKK** | `kvkk.gov.tr` | Kişisel Verileri Koruma Kurulu Mevzuatı | **[Kolay]** HTML to JSON | Günlük |
| **Rekabet Kurumu**| `rekabet.gov.tr` | Rekabet Hukuku, Muafiyet Kararları | **[Zor]** Mask-Aware OCR | Haftalık |
| **EPDK** | `epdk.gov.tr` | Enerji Piyasası mevzuatı | **[Orta]** Dinamik form. | Haftalık |
| **TEİAŞ (Elektrik İletim)** | `teias.gov.tr`<br>`webim.teias.gov.tr` | **[YENİ]** Elektrik İletim şebekesi ihaleleri, kapasite haritaları mevzuatı (Enerji RAG'ı) | **[Orta-Zor]** Doküman Kazıma | Aylık |
| **BTK** | `btk.gov.tr` / `btk.gov.tr/mevzuat` | Telekomünikasyon, İnternet Hukuku | **[Orta]** Crawler tabanlı. | Haftalık |
| **TİTCK** | `titck.gov.tr/mevzuat` | İlaç, Tıbbi Cihaz Kurumu Kararları | **[Orta]** HTML DOM. | Haftalık |
| **Kamu İhale (KİK)**| `kik.gov.tr` | İhale mevzuatı ve şikayet kararları | **[Orta-Zor]** XHR Manipülasyonu. | Haftalık |
| **RTÜK** | `rtuk.gov.tr` / `rtuk.gov.tr/mevzuat` | Yayın mevzuatı, Para Cezaları | **[Orta]** HTML/PDF Karar. | Haftalık |
| **Kamu Denetçiliği** | `ombudsman.gov.tr` | Ombudsman Tavsiye Kararları | **[Orta]** PDF Raporları. | Aylık |
| **TİHEK** | `tihek.gov.tr` | T. İnsan Hakları ve Eşitlik Kurumu İdari Yargı Kararları | **[Orta]** PDF formatı. Ayrımcılık cezaları idari davaları için. | Aylık |
| **Nükleer Düz. (NDK)**| `ndk.gov.tr` | Nükleer mevzuat ve tüzükler | **[Kolay]** Belge İndirme. | Aylık |

> [!NOTE]
> **[MİMAR NOTU — Tablo 5 Öncelik ve Teknik Detay]**
>
> **KVKK — Erken Kazan, Hemen Başla:**
> `kvkk.gov.tr/karar` sayfası düzenli HTML tablo. `requests + bs4` yeterli.
> Karar no, tarih, ihlal kategorisi, ceza miktarı — bunlar structured metadata
> olarak Graph node özelliklerine direkt girilebilir. Oyuncak bir crawler 2
> saatte yazılır. Ve KVKK kararları Enterprise segmenti için (veri işleyen
> şirketler) son derece değerli.
>
> **Rekabet Kurumu "Mask-Aware OCR" Nedir?**
> Rekabet kararları ticari sır içerdiği için kısmi sansürlü (maske) PDF yayımlanır.
> "Şirket X" yerine "████████" yazılır. Bu bölgeler OCR ile boş string döner.
> Bu durumun farkında olunmalı ve chunk metadata'sına `has_redaction: true` eklenmeli.
> LLM'e "bu belgede bazı bilgiler gizlenmiştir" notu otomatik geçilmeli.
>
> **KİK — Form POST Scraping Detayı:**
> `kik.gov.tr` karar arama formu dinamik POST. Chrome DevTools ile
> `Content-Type: application/x-www-form-urlencoded` body'si yakalanır.
> Bu body `httpx` ile tekrar edilebilir. Sayfalama için `sayfa=1,2,3...`
> parametresi döngüyle artırılır. Playwright gerekmez, `httpx` yeterli.

---

## 6. Sosyal, Otonom, Göç ve İnfaz Hukuku (EN UÇ VAKALAR) 🔥

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi ve Zorluk Seviyesi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **Göç İdaresi Başkanlığı** | `goc.gov.tr` | Yabancılar Hukuku, İltica ve Koruma Mevzuatı, Genelgeler | **[Orta]** Yabancı şirketler ve istihdam davaları için aslidir. | Aylık |
| **Nüfus ve Vatandaşlık İşleri** | `nvi.gov.tr` | Vatandaşlık Mevzuatı, Yabancı Yatırımcı İkameti | **[Kolay]** İdari Raporlar. | Aylık |
| **Ceza ve Tevkifevleri (CTE)**| `cte.adalet.gov.tr` | İnfaz Hukuku, Açık/Kapalı Cezaevi Genelgeleri | **[Orta]** Ağır Ceza sonrası hükmün infazı, yatar hesaplama vb. | Aylık |
| **İŞKUR & MYK** | `iskur.gov.tr` <br> `myk.gov.tr`| İş Sağlığı, Mesleki Yeterlilik Standartları | **[Kolay]** İş kazası rücu/tazminat davalarının gizli dayanağı. | Haftalık |
| **Vakıflar Gn.Md. (VGM)** | `vgm.gov.tr` | Mülhak ve Mazbut Vakıflar gayrimenkul / kiralama mevzuatı | **[Orta]** Eski dönem tapu/kira tahliye davaları için şarttır. | Aylık |
| **Diyanet İşleri Başk.** | `kurul.diyanet.gov.tr`| Kurul Fetvaları (Özellikle Faizsiz/Katılım Finans Hukuku RAG entegrasyonu) | **[Kolay]** Katılım bankacılığı sözleşme fıkhı için LLM kütüphanesidir. | Aylık |
| **AFAD** | `afad.gov.tr` | **[YENİ]** Afet ve Acil Durum Yönetimi Kararları, Risk Haritaları | **[Kolay]** Sigorta (DASK) ve İmar davalarının, deprem bölgesi mücbir sebep emsalleridir. | Dönemsel |

> [!NOTE]
> **[MİMAR NOTU — CTE İnfaz Genelgeleri: Hesaplama Motoru Bağlantısı]**
>
> CTE genelgeleri (infaz oranları, koşullu salıverilme hesabı) salt metin olarak
> RAG'a girmemeli. Bunlar hesaplama parametresi.
> Örnek: "TCK 314 kapsamında 12 yıl alan müvekkil ne zaman çıkar?"
> Bu soruyu cevaplamak için:
> - İnfaz kanunu (5275 sayılı) → düz metin RAG
> - CTE genelgesi (1/3, 2/3 oranları) → hesaplama parametresi
> - Tutukluluk süresi, karar tarihi → müvekkil verisi
>
> Sistem bu soruyu RAG + hesaplama motoru kombinasyonuyla cevaplamalı.
> Yalnızca RAG ile verilen yanıt "yaklaşık" kalır ve ağır ceza davalarında
> hatalı yönlendirme riski yüksek.

---

## 7. Gayrimenkul, Tahkim, Teknik Sicil & Hakem Birlikleri (EN UÇ VAKALAR) 🔥

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi ve Zorluk Seviyesi | Güncelleme Frekansı |
|:---|:---|:---|:---|:---|
| **Tapu Kadastro (TKGM)** | `tkgm.gov.tr` <br> `parselsorgu.tkgm.gov.tr` | **[YENİ]** Tapu sicili teşkilat kuralları, Genelgeler ve Parsel/Konum metadata sorguları | **[Zor]** Gayrimenkul RAG sistemi "Tapu Şerhleri" kararlarını buradan çeker. GIS tabanlıdır. | Aylık / Dinamik |
| **TOKİ** | `toki.gov.tr` | **[YENİ]** Toplu Konut, kentsel dönüşüm mevzuatı, kamulaştırma kararları | **[Orta]** Çok devasa mülkiyet / idare davaları üretir. | Aylık |
| **Türk Standartları (TSE)** | `tse.org.tr` | Ürün sorumluluğu zorunlu standartları kataloğu (Metadata) | **[Çok Zor]** Satın almalı belgelerdir, Metadata olarak kazınır. | Aylık |
| **T. Bankalar Birliği** | `bankalarbirligi.org.tr`| Bireysel/Kurumsal Müşteri Hakem Heyeti Emsal Kararları | **[Zor]** Bankacılık RAG modülünün müşteri hakemi veritabanıdır. | Aylık |
| **Sigorta Birliği / SBM** | `tsb.org.tr` <br> `sbm.org.tr`| Sigorta Poliçe Genel Şartları, Kaza/Rücu Tarife Emsalleri | **[Kolay]** Trafik kazası oranları/Tazminat hesaplama parametreleri | Aylık |
| **Tahkim Kurulları** | `istac.org.tr`<br>`tff.org` | ISTAC (Ticari Tahkim) emsalleri ve TFF UÇK Spor Hukuku Kararları | **[Orta-Zor]** Alternatif Uyuşmazlık (ADR) motoru. | Yıllık / Haftalık |

> [!WARNING]
> **[MİMAR UYARISI — TSE Standartları: Satın Almalı İçerik Tuzağı]**
> TSE belgelerinin büyük çoğunluğu telif hakkı korumalı ve satın alınması gerekiyor.
> "Metadata olarak kazınır" ifadesi doğru ama sınırı iyi çizilmeli:
> Standart başlığı, numarası, kapsamı → kazınabilir (ücretsiz metadata)
> Standart tam metni → satın alınmalı veya TSE ile data sharing anlaşması yapılmalı
> Full metin kazımak telif ihlali oluşturur.

---

## 8. E-Devlet, Noter, Meslek Birlikleri ve Akademik Doktrin (Reasoning)

| Kurum / Kaynak | Platform URL | İçerik Tipi | Erişim Yöntemi ve Zorluk |
|:---|:---|:---|:---|
| **E-Devlet Kapısı** | `turkiye.gov.tr/kurumlar`| RAG'ın Crawler'ı için kamu kurumu "Tohum (Seed)" listesi | **[Zor]** Sıkı WAF/IP Ban mevcuttur. Python PoC testinde istekler bloklandı. Headless Proxy zorunludur. *(Bkz: [Kurum Listesi PoC](file:///C:/Users/Windows/.gemini/antigravity/brain/5272facd-1e8b-48cd-87eb-85a542e3ee22/edevlet_tam_kurumlar_listesi.md))* |
| **CİMER (İletişim Mrk.)**| `cimer.gov.tr` | **[YENİ]** Bilgi edinme hakkı, idareye başvuru ve şikayet itiraz yolları | **[Zor]** Oturum gerektirir. Ancak dilekçe şablonları ve emsaller için LLM'i besler. |
| **DETSİS (Teşkilat Sicili)**| `detsis.gov.tr` | **[YENİ]** Devlet Teşkilatı Merkezi Kayıt Sistemi — *Ön Plan:* Kurumun hiyerarşisi ve kimin ne yapabileceği | **[Orta]** İdare Hukuku RAG'ı için, devletin tüm hiyerarşik organizasyon şemasını çeken kritik sicil sistemidir. İhale zincirlerini ve yetki itirazlarını analiz etmeyi sağlar. |
| **KAYSİS/KMS (Kurum Mevzuatı)**| `kms.kaysis.gov.tr` | **[KRİTİK-YENİ]** Kamu Mevzuat Sistemi — *Arka Plan:* DETSİS'i tamamlar; her kurumun **kendi yönetmelik, genelge, tebliğ, yönerge ve talimatname** arşivi. Neredeyse tüm Türk kamu kurumları kendi mevzuatını buraya yükler. | **[Düşük-Orta]** `requests` kütüphanesi yeterli; Playwright gerekmez. `GET /Home/Kurum/{kurumId}` → tek sayfada tüm mevzuat (pagination yok). `POST /Home/KurumJsonResult` ile kurum ID keşfi. *(Bkz: `kaysis_kurum_scraper.py`)* |
| **TÜBİTAK** | `tubitak.gov.tr` | **[YENİ]** Ar-Ge tebliğleri, teknokent mevzuatları ve Etik Kurul Bildirimleri | **[Kolay]** Start-up'lar ve Patent davaları için harika bir emsal havuzu. |
| **YÖK Ulusal Tez Merkezi** | `tez.yok.gov.tr` | Türkiye'deki tüm Hukuk (YL/Doktora) Tezleri | **[Çok Zor]** LLM'e "Hukuk Felsefesi/Yorumlama Mantığı" katar. Üst düzey Bot koruması mevcuttur. |
| **Türkiye Barolar Birliği**| `barobirlik.org.tr` | Avukatlık mevzuatı, Disiplin Kararları | **[Orta]** Dağınık PDF arşivi. |
| **Türkiye Noterler Birliği**| `tnb.org.tr` | Noterlik genelgeleri ve tasdik emsalleri | **[Zor]** Sınırlı portal. |
| **T. Adalet Akademisi** | `taa.gov.tr` | Uygulamalı hukuki yayınlar, eğitim şablonları | **[Kolay]** Hakimleri eğiten kurallar. |
| **Akademik DergiPark** | `dergipark.org.tr` | Hakemli hukuk dergilerindeki makalelerin tamamı | **[Kolay]** Hukukta teori+pratik köprüsü. |

> [!NOTE]
> **[MİMAR NOTU — KAYSİS Mevcut Başarının Üzerine İnşa Et]**
>
> Faz 1'de KAYSİS başarıyla tamamlandı. Bu tablodaki "KRİTİK-YENİ" etiketi
> artık geçersiz — bu görev bitti. Ancak şu ek adım yapılmamış:
> KAYSİS'ten çekilen mevzuat metinleri şu an JSONL formatında.
> Bunların Neo4j'a `(:KanunMaddesi)` node olarak taşınması Faz 2'nin ilk görevi.
>
> **YÖK Tez Merkezi — Erişim Alternatifi:**
> `tez.yok.gov.tr` doğrudan bot korumalı. Ancak akademisyenler tezlerini çoğu
> zaman kendi kurumlarının açık repolarına da yüklüyor.
> Alternatif: Google Scholar API değil, `Semantic Scholar API` (ücretsiz, Türkçe
> hukuk tezlerini indeksliyor) veya `OpenAlex API` — her ikisi de bot korumasız.
>
> **DergiPark — Düşük Asılan Meyve:**
> `dergipark.org.tr` açık erişim ve bot dostu.
> Hukuk dergileri (AÜHFD, GÜHFD, İÜHFM vb.) tam metin makaleler barındırıyor.
> Doktrin için şimdiye kadarki en kolay kaynak. Faz 2'de hemen alınmalı.

---

## 🚀 FAZ 2: KANTİTATİF VE ÖNGÖRÜSEL HUKUK (PREDICTIVE & QUANTITATIVE LAW)🔥

Sistemin sadece "hukuk bilen" değil, "hayatı, parayı ve hakimi bilen" bir üst akla (Superintelligence) dönüşmesi için gereken "Oyun Kazandıran" veri katmanlarıdır.

| Kategori / Kavram | Veri Kaynakları | Sisteme Katkısı (Neden Kritik?) |
|:---|:---|:---|
| **Ekonomik / Kantitatif Hukuk** | TÜİK (Enflasyon), TCMB (Faiz, Kur), Piyasa Verileri | Tazminat hesapları, işe iade, denkleştirme ve değer kaybı davaları için "Nicel (Quantitative)" zeka sağlar. |
| **Süreç ve Akış Yönetimi** | İcra Daireleri Metrikleri, UYAP işlem süreleri | Sisteme sadece hukuku değil, "Pratik Süreç Yönetimini" (Takip ekonomisini ve davanın ne kadar süreceğini) öğretir. |
| **Hakim/Mahkeme Davranış Analizi**| Hakim bazlı karar ve bozma oranları, Bölgesel mahkeme kabul yüzdeleri | "Aynı dava farklı mahkemede farklı sonuçlanır" gerçeğini kavrar; kullanıcısına Predictive Law (Öngörücü) istatistiksel dava stratejisi çizer. |

> [!WARNING]
> **[MİMAR UYARISI — "Hakim Davranış Analizi": Hem Güçlü Hem Tehlikeli]**
>
> Hakim bazlı bozma oranları ve karar eğilimlerini analiz etmek teknik olarak
> mümkün; UYAP sistemi bu veriyi barındırıyor. Ancak birkaç kritik risk:
>
> **Hukuki risk:** Bir sisteme "Hakim Ahmet Bey kira davalarında kiracı lehine
> karar veriyor, dosyayı ona sevk et" gibi bir çıktı ürettirilmesi
> yargıya müdahale girişimi olarak değerlendirilebilir.
>
> **Etik risk:** Hakim profilleme Türkiye Barolar Birliği etik kurallarıyla
> çelişebilir. Baro bu özelliği yasaklayabilir.
>
> **Önerilen çerçeve:** Hakim bazlı değil, **mahkeme/daire bazlı** istatistik.
> "İstanbul 3. Aile Mahkemesi'nin velayetle ilgili kararlarının %65'i ana lehine"
> → bireysel hakim profillemeden kaçınır, içtihat eğilimi bilgisi verir.

---

## 💎 FAZ 3: PRIVATE DATA & PRATİK ZEKA (DARK MATTER) 🔒

Resmi public API'si olmayan, ancak AI'ın doğruluğunu %90'dan %98'e çıkaran, sistemin teorik bir makineden "Usta Bir Avukat/Danışman" seviyesine çıkmasını sağlayan kapalı (Private) gerçek hayat verileridir.

| Kategori / Kavram | Veri Kaynakları / Yöntem | Sisteme Katkısı (Neden Kritik?) |
|:---|:---|:---|
| **Alt Mahkeme Kararları (En Kritik)**| UYAP'tan anonimleştirilerek çekilen/beslenen Yerel Mahkeme kararları | Yargıtay geçmişi söyler; asıl hukuk alt mahkemede yaşanır. Sistemin reflekslerini gerçek taban davalarına göre keskinleştirir. |
| **Avukat Dosya Stratejileri** | Kazanılmış/Kaybedilmiş Özel Dava Dilekçeleri (Rızalı Anonim Data) | Hukuk teorisinin ötesine geçip, "Teoriyi boşver, gerçek hayatta ve duruşma salonunda davayı ne kazandırır?" pratik zekasını (Tactics) öğretir. |
| **Sözleşme / Gerçek Hayat Dokümanları**| Kurumsal Kira, İş, M&A Ticari Sözleşme Örnekleri (Word/PDF) | Davaların doğduğu "kök" noktayı öğrenir. AI sadece dava çözmeyecek, sözleşme hazırlarken (Drafting) dava riskini "Zero-Day" (doğmadan) engelleyecektir. |

> [!CAUTION]
> **[MİMAR UYARISI — Faz 3 Private Data: KVKK Uyumu Şart]**
>
> "Avukat dilekçeleri (rızalı anonim)" ve "müvekkil sözleşmeleri" veri toplamak
> KVKK açısından son derece hassas. Dikkat edilmesi gerekenler:
>
> 1. "Rızalı anonim" yeterli değil: Veri anonim hâle getirilse de KVKK kapsamında
>    özel nitelikli kişisel veri işleme (sağlık, ceza sicili vb.) ek koşul gerektirir.
> 2. Avukat-müvekkil gizliliği (Avukatlık Kanunu m.36): Avukatın müvekkil bilgisini
>    —anonim de olsa— üçüncü bir sisteme aktarması meslek sırrı ihlali sayılabilir.
> 3. Veri toplama öncesi bir hukuk müşavirinden compliance görüşü alınmalı.
>
> Güvenli alternatif: Avukatların kendi verilerini sisteme "kilitli modda" yükleyip
> yalnızca kendi modellerini eğitmelerine izin veren federe öğrenme (federated
> learning) mimarisi. Bu veri merkezi sunucuya hiç çıkmaz.

---

## 🧠 FAZ 4: SUPERINTELLIGENCE & DOKTRİN (SÜPER ZEKA KATMANI) 🌌

Mevzuat ve yargı kararları salt kurallardır. RAG sisteminin bu kuralları **yorumlayabilmesi, felsefesini anlayabilmesi ve ekonomik/pratik matematiği çözebilmesi** için sisteme entegre edilecek nihai zeka kaynaklarıdır.

| Kategori / Kavram | Odak Kurum & Platform URL | Zaman / Erişim | Sisteme Katkısı (Neden Süper Zeka?) |
|:---|:---|:---|:---|
| **Uluslararası Üst Yargı** | **AİHM (HUDOC)** <br> `hudoc.echr.coe.int` (Türkçe Kararlar) | Aylık <br> **[Orta]** | Anayasa Mahkemesi'nin de üstündedir. Tazminat ve temel hak davalarında sistemin en üst perdeden (Avrupa Konseyi standartlarında) savunma veya itiraz yazmasını sağlar. |
| **Akademik Doktrin & Felsefe** | **YÖK Ulusal Tez Merkezi** (`tez.yok.gov.tr`) <br> **DergiPark** (`dergipark.org.tr`) | Yıllık <br> **[Çok Zor]** | İçtihadı olmayan (ilk kez karşılaşılan kripto, yapay zeka telifi vb.) yepyeni konularda kanun boşluğunu doldurur. LLM'e kanun maddesini *akademisyen gibi yorumlamayı* öğretir. |
| **Pratik Matematik & Faiz** | **TCMB EVDS** (`evds2.tcmb.gov.tr`) <br> **TÜİK API** (`tuik.gov.tr`) | Günlük <br> **[Kolay]** | Sisteme *hesap yapmayı* öğretir. Geçmiş kurlar, reeskont faizleri veya enflasyon endeksi çekilerek ticari davadaki tam faiz veya kira uyarlama hesaplamaları doğrudan metne gömülür. |
| **Karanlık Bürokratik Pratik** | **TNB (Türkiye Noterler Birliği)** <br> **TBB (Türkiye Barolar Birliği)** | Aylık <br> **[Orta]** | Kanunda yazmayan ancak Noterin "bunu tasdik etmem" dediği gizli bürokratik engelleri ve meslek etiği/disiplin cezası kurallarını öğretir. |
| **İnfaz & Ceza Matematiği** | **CTE İnfaz Genelgeleri** (`cte.adalet.gov.tr`) | Dönemsel <br> **[Orta]** | Teorik hapis cezasının *gerçek hayatta* kaç gün kapalı, kaç gün açık cezaevinde yatarı olduğunu milimetrik hesaplatır. |

> [!NOTE]
> **[MİMAR NOTU — AİHM HUDOC Erişimi Beklenenden Kolay]**
>
> HUDOC API resmi ve açık: `hudoc.echr.coe.int/app/query/results`
> Türkçe kararlar için `respondent=TUR` parametresi ile filtreleme yapılabilir.
> JSON döndürür, bot koruması yok. Türkiye aleyhine ~3500+ karar mevcut.
> Bu kararların Graph'ta `(:AİHMKarar)-[:IHLAL_TESPIT_ETTI {madde}]->(:SozlesmeHukmü)`
> şeklinde modellenmesi, uluslararası insan hakları argümanlarını
> otomatik sorgulayabilmeyi sağlar. Faz 4'e bırakmak yerine Faz 2'ye çekilebilir —
> erişimi çok kolay.

---

### 🧠 Veri Mimarı ve Sistem Yaklaşım Notları
Bu muazzam haritaya dayanarak RAG ekstraksiyon mimarimiz için şunları standartize ediyorum:
1. **Dinamik Kazıma:** `emsal.uyap.gov.tr`, Yargıtay ve KİK gibi üst düzey Rate-Limit barındıran yerlerde **Playwright/Puppeteer** tabanlı "Headless Browser" kurulacaktır.
2. **Kapsamlı URL Crawling:** Listelenen 30'dan fazla spesifik alt-domain RAG Crawler altyapısının "Seed URL" listesi (kaynak noktaları) olarak tanımlanmıştır. Sistem bu sitelerin sitemap'lerinden tetiklenmelidir.
3. **Graph-DB Destekli Vektörleştirme (Knowledge-Graph):** Metinler düz bir yığın olarak Pinecone'a itilmeyecek; Her içtihat, bağlandığı "Kanun Maddesine" referanslanarak indekslenecektir. LLM, Yargıtay kararını okurken *YÖK tezlerindeki doktriner tartışmaları* bile Graf üzerinde eşleştirecektir. Mükemmel bir hukuki bilince sahip olacaktır.

> [!IMPORTANT]
> **[MİMAR NOTU — "Playwright/Puppeteer" için Düzeltme]**
>
> Madde 1'de Playwright/Puppeteer seçimi doğru, ancak her kaynak için değil.
> Playwright overhead'i (bellek, hız) `requests/httpx`'e kıyasla 10-50x daha fazla.
> Kaynak başına doğru araç seçimi:
>
> | Araç | Ne Zaman Kullan |
> |:---|:---|
> | `httpx` (async) | Bot koruması yok, statik HTML, JSON API |
> | `curl_cffi` | Cloudflare TLS parmak izi sorunu var |
> | `Playwright` | JavaScript render şart veya CAPTCHA var |
> | `Playwright + stealth` | Sadece Yargıtay/UYAP seviyesi koruma için |
>
> Madde 2'de "sitemap'lerden tetiklenme" stratejisi doğru ama Türk kamu siteleri
> çoğunlukla güncel sitemap bulundurmuyor. Alternatif: RSS feed veya
> periyodik ana sayfa diff kontrolü (`hashlib.md5` ile önceki HTML karşılaştırma).
>
> Madde 3'teki "Kanun Maddesine referanslama" ancak şu çözümlendikten sonra
> otomatik yapılabilir: Karar metnindeki "5237 sayılı TCK m.314" gibi referanslar
> NER/regex ile tespit edilmeli ve Graph'taki ilgili `(:KanunMaddesi)` node'una
> bağlanmalı. Bu bağlantı otomatik değil, bir pipeline adımı gerektiriyor.

---
*Son güncelleme: 2026-03-27 — Mimari inceleme notları eklendi.*
