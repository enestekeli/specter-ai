# 🕴️ Specter.ai V2.0: Otonom Hukuk Departmanı ve API-First Strateji Sistemi - Kapsamlı Masterplan

## 1. Yönetici Özeti ve Nihai Vizyon (Executive Summary)
Specter.ai, geleneksel "Hukuk Teknolojileri (LegalTech)" sınırlarını aşan, **doğrudan UYAP API'leri ile konuşabilen**, uçtan uca otonom bir **Yapay Zeka Hukuk Ekosistemidir**. Ekran kazıma (scraping) gibi kırılgan yöntemler yerine resmi Adalet Bakanlığı API'leri üzerinden entegre çalışır. Bir davanın veya hukuki sürecin başlangıcından sonuna kadar tüm yaşam döngüsünü **hafızasında tutan, optik karakter tanıma (OCR) ile en bozuk taranmış evrakları bile anlayan ve "Gece Bekçisi" botuyla mevzuatı her gece güncelleyen**, proaktif kararlar alan kusursuz bir "Yardımcı Ortak"tır. Amacı, avukatın operasyonel yükünü %90 azaltarak onu sadece strateji üreten bir hukukçu konumuna yükseltmektir.

> [!CAUTION]
> **[MİMAR UYARISI — Executive Summary'deki Kritik Varsayım Hatası]**
> "Scraping gibi kırılgan yöntemler yerine UYAP API" ifadesi projenin vizyonunu
> doğru tanımlıyor, ancak bu iki yöntem rakip değil; **farklı veri katmanlarına
> hitap ediyor.** UYAP API → avukatın kendi dava dosyaları. Kamu mevzuat/içtihat
> verisi → scraping/crawling. Biri diğerinin yerini tutmuyor.
> Vizyon belgesi bu ayrımı net yapmadan ilerlerse, ekip "UYAP API varsa neden
> scraping yapıyoruz?" sorusuyla zaman kaybeder.

---

## 2. Hedef Kitle ve İş Modelleri
*   **B2B SaaS (Hukuk Büroları - Birincil Pazar):** Avukatların araştırma, yazım ve UYAP takip yükünü hafifletir. Saatler süren içtihat araştırmalarını saniyelere indirir, karmaşık dava dilekçelerinin taslaklarını hazırlar ve büronun tüm dosyalarını UYAP API üzerinden sekteye uğramadan otonom olarak takip eder.
*   **Enterprise (Kurumsal Şirketler/İç Hukuk Müşavirlikleri):** Contract Lifecycle Management (Sözleşme Yaşam Döngüsü). Şirketlerin binlerce tedarikçi ve İK sözleşmesini sürekli tarar, bitiş sürelerini, riskli maddeleri tespit eder ve KEP (Kayıtlı Elektronik Posta) API'leri üzerinden otomatik ihtarname/yenileme metinleri oluşturur.
*   **B2C (Hukuki Okuryazarlık Asistanı):** Avukatlık Kanunu'na muhalefet etmemek (Barolarla yasal sorun yaşamamak) adına sistem doğrudan "hukuki tavsiye" vermez, davaya yönlendirmez. Vatandaşın derdini dinler, ilgili kanun maddesini ve emsal kararı önüne koyar. "Durumunuz yasal olarak bu çerçevededir, hak kaybı yaşamamak için bu verilerle uzman bir avukata başvurunuz" diyerek avukatlara müşteri/dosya yönlendiren bir *Lead Generation* aracı olarak çalışır.

> [!NOTE]
> **[MİMAR NOTU — B2C Modelin Gizli Hukuki Riski]**
> B2C modeli için "hukuki tavsiye vermiyoruz, sadece bilgi sunuyoruz" sınırı
> pratikte çok ince. Türkiye'de Avukatlık Kanunu Madde 35 uyarınca yalnızca
> avukatlar hukuki danışmanlık yapabilir. "İlgili kanun maddesini ve emsal
> kararı önüne koyar" eylemi, eğer sistematik ve kişiye özgü hâle gelirse
> (kullanıcının durumunu dinleyip o duruma uygun karar gösterme) Barolar
> tarafından "örtülü hukuki danışmanlık" olarak değerlendirilebilir.
> Ürün lansmanından önce bir baro hukuk müşavirliğinden yazılı görüş alınması önerilir.

---

## 3. Temel Sistem Mimarisi ve Dinamik Veri Ağı (The Core Engine)

### 3.1. Dinamik Mevzuat ve "Gece Bekçisi" (Night Watchman Pipeline)
*   **Vektörel Veritabanı ve Graph RAG:** Kanunlar, yönetmelikler ve milyonlarca emsal karar anlamsal (semantic) olarak vektör uzayına yerleştirilir ve bilgi çizgesiyle (Knowledge Graph) birbirine bağlanır.
*   **Gece Bekçisi (Otonom Güncelleyici):** Sistem her gece saat 00:01'de yayınlanan T.C. Resmî Gazete'yi otomatik okur. Yeni bir AYM iptal kararı veya kanun değişikliği varsa, Graph veritabanına girip ilgili eski Yargıtay kararlarının etiketini anında "Mülga" (Geçersiz) olarak günceller. Sistem asla eski kanuna dayanarak halüsinasyon görmez ve avukatı yanıltmaz.

> [!WARNING]
> **[MİMAR UYARISI — Gece Bekçisi'nin Gerçekleştirilemez Varsayımı]**
>
> "İlgili eski Yargıtay kararlarının etiketini anında 'Mülga' olarak günceller"
> cümlesi, sistemin hangi kararların etkilendiğini otomatik çıkarsayabileceğini
> varsayıyor. Bu çıkarsama son derece zor ve risklidir.
>
> Gerçek senaryo:
> AYM, TCK Madde 314 fıkra 2'yi iptal etti.
> → Hangi Yargıtay kararları bu maddeye dayanıyor? (Binlerce olabilir)
> → Sadece o fıkraya mı, yoksa maddenin bütününe mi dayanıyorlar?
> → İptal geriye dönük mü (lehe sonuç), yoksa sadece ileriye yönelik mi?
> → İptal edilen madde başka bir kanunla eş zamanlı yeniden düzenlendi mi?
>
> Bu soruları yanıtlamak için Neo4j graph'ta şu ilişkinin granüler düzeyde
> kurulmuş olması şart:
> `(Karar)-[:DAYANIR {madde_no, fikra, bend}]->(KanunMaddesi)`
> `(KanunMaddesi)<-[:IPTAL_ETTI {tarih, karar_no}]-(AYMKarari)`
>
> Bu ilişki kurulmadan Gece Bekçisi çalıştırılırsa iki tehlike var:
> - Geçerli kararlar yanlışlıkla "mülga" işaretlenir → avukat geçerli emsal kaybeder.
> - Gerçekten mülga olan kararlar tespit edilemez → avukat geçersiz hukuka dayanır.
> Her ikisi de malpractice riski taşır. Gece Bekçisi Faz 4'te planlanıyor,
> ancak bu ilişki şeması Faz 2'deki Graph tasarımında çözülmesi gerekiyor.

*   **Graph-DB Yapısı (Gerekli Ek Detay):**

```cypher
// Doğru Graph şeması — mülga takibi için zorunlu
(:KanunMaddesi {id, kanun_adi, madde_no, fikra, bend, durum})
(:Karar {id, kurum, karar_no, tarih, durum})

(:Karar)-[:DAYANIR {agirlik: float}]->(:KanunMaddesi)
(:KanunMaddesi)<-[:IPTAL_ETTI {tarih, aym_karar_no}]-(:Karar)
(:KanunMaddesi)-[:DEGISTIRILDI_BY {tarih}]->(:KanunMaddesi)

// Mülga sorgusu — Gece Bekçisi bu Cypher'ı çalıştırır:
MATCH (k:Karar)-[:DAYANIR]->(m:KanunMaddesi)<-[:IPTAL_ETTI]-(aym:Karar)
WHERE aym.tarih > k.tarih
SET k.durum = 'mulga_riskli', k.mulga_nedeni = aym.karar_no
```

### 3.2. Kusursuz Görüntü İşleme (OCR ve Doküman Algılama Katmanı)
*   **Kirli Veri Kurtarıcısı:** Türk hukuk sistemindeki evrakların %70'i taranmış, imza basılmış resim formatındaki PDF'lerdir (aranabilir metin değildir). Specter.ai, AWS Textract veya Multimodal LLM destekli güçlü bir **OCR (Optik Karakter Tanıma)** katmanına sahiptir. Sisteme yüklenen veya UYAP'tan API ile gelen bu eğik, mühürlü, zor okunan evrakları %99 doğrulukla metne döküp anında veri tabanına işler.

> [!NOTE]
> **[MİMAR NOTU — OCR Sonrası Eksik Katman: Türkçe NER]**
> OCR metni ham veri. Kullanılabilir hâle gelmesi için üzerine NER (Named Entity
> Recognition) katmanı oturmalı. Bu katman iki kritik görevi üstlenir:
>
> 1. **PII Maskeleme:** TC kimlik no, isim, adres tespiti için genel NLP yetmez.
>    Türkçe için `spaCy` + `tr_core_news_trf` modeli veya
>    `dbmdz/bert-base-turkish-cased` fine-tune gerekir.
>    Maskeleme olmadan müvekkil verisi dış LLM API'lerine sızmış olur.
>
> 2. **Metadata çıkarımı:** Karar tarihi, karar numarası, daire adı, kanun madde
>    referanslarının otomatik tespiti — bunlar Graph'taki node özelliklerini
>    dolduruyor. NER olmadan bu alanlar ya boş kalır ya da elle doldurulur.
>
> Mevcut ETL pipeline (CLAUDE.md) regex tabanlı metadata çıkarımı yapıyor.
> Bu kamu mevzuatı için çalışır; UYAP'tan gelen avukat evrakı için yetersiz kalır.

---

## 4. Çoklu Ajan Ekosistemi ve Token Ekonomisi (Multi-Agent Virtual Law Firm)
Maliyetleri (API faturalarını) minimize etmek ve optimum hız sağlamak için sistem "Semantic Router" (Akıllı Yönlendirici) mantığıyla LangGraph üzerinde 6 ajandan oluşur. Her soru için sistemin tüm ajanları uyanmaz, görev zorluğuna göre ajan atanır:

1.  **Orkestratör (Router):** Kullanıcıyla muhatap olan "ön büro"dur. Görevi anlar. Basit bir metin düzeltmesi ise ucuz modele (örn: Llama-3-8B) yönlendirir. Kritik bir davaysa uzman ajanları uyandırır.

> [!WARNING]
> **[MİMAR UYARISI — Semantic Router'ın Hukuki Kör Noktası]**
> "Basit soru → ucuz model, karmaşık dava → pahalı model" mantığı genel AI
> ürünleri için doğru. Hukukta bu sınır yanıltıcıdır.
>
> Örnek: "Kiradan ne zaman çıkarılabilirim?" sorusu basit görünür.
> Gerçekte bu soru; TBK 347-354 arası kiracı koruma hükümleri, güncel Yargıtay
> 6. HD içtihadı, kira tespit davası usulü ve yerel mahkeme uygulamalarını
> kapsıyor. Llama-3-8B bu soruya yanlış yanıt verirse avukat müvekkile hatalı
> tavsiyede bulunmuş olur.
>
> Önerilen düzeltme: Routing kararı "soru kelime uzunluğu" veya "genel karmaşıklık"
> üzerinden değil, **hukuk alanı tespiti** üzerinden yapılmalı. Her hukuk alanının
> (iş, ceza, idare, ticaret...) minimum model seviyesi önceden eşlenmelidir.
> Hiçbir hukuki soru "ucuz model" eşiğinin altına düşmemeli.

2.  **Araştırmacı (Researcher - RAG Agent):** Vektör DB'ye dalar. İlgili güncel kanunları, lehte ve aleyhte kararları bulur (yalnızca yürürlükteki mevzuattan).

> [!NOTE]
> **[MİMAR NOTU — "Yalnızca Yürürlükteki Mevzuat" Filtresi Nasıl Çalışacak?]**
> Bu filtre Qdrant'ta payload filtering ile sağlanacak:
> `filter: {durum: "yururlukte"}` — bu alan Gece Bekçisi tarafından güncellenir.
> Ancak Graph şeması kurulmadan ve Gece Bekçisi çalışmadan önce bu filtre
> hiçbir işe yaramaz — tüm kararlar varsayılan olarak "yürürlükte" görünür.
> Araştırmacı Ajan, veritabanının tamlığına güveniyor; veritabanı eksikken
> "güncel mevzuat" iddiası yanıltıcı olur. Faz 1 pilot testlerinde bu sınır
> kullanıcıya açıkça bildirilmeli ("Beta: yalnızca İş Hukuku veritabanı yüklü").

3.  **Yazar (Drafter):** Araştırmacının argümanlarını, resmi Hukuk Türkçesi ile kusursuz, formatlı dokümanlara (dilekçe, sözleşme, ihtarname) dönüştürür.

4.  **Denetçi (Reviewer - Anti-Hallucination):** Üretilen metindeki her "Kanun Madde X", "Yargıtay Kararı Y" referansının gerçekliğini veritabanından çapraz doğrular. En ufak uyumsuzlukta metni "Düzelt" diyerek Yazara geri fırlatır.

> [!CAUTION]
> **[MİMAR UYARISI — "Sıfır Halüsinasyon" İddiasının Mantık Hatası ve Sonsuz Döngü Riski]**
>
> **Problem 1 — Döngüsel Güvence:**
> Denetçi yalnızca kendi veritabanında var olan kararları doğrulayabilir.
> Veritabanı eksikse (başlangıçta garantili eksik olacak) iki senaryo:
> - Senaryo A: Denetçi "karar bulunamadı" → Yazar geçerli referansı siler → Yanıt bozulur.
> - Senaryo B: Denetçi sorgulamadan geçer → Halüsinasyon tespit edilemez.
> Gerçek güvence için sistem "bu karar veritabanımda yok, doğrulayamıyorum"
> diyebilmeli ve bu durumu kullanıcıya şeffaf bildirmeli.
>
> **Problem 2 — Exit Condition Eksikliği (Kritik):**
> Yazar → Denetçi → "Düzelt" → Yazar → Denetçi döngüsü için kırma koşulu yok.
> Hukuki metinlerde birbiriyle çelişen iki geçerli Yargıtay kararı sıklıkla
> karşılaşılan bir durum (içtihat ayrılığı). Bu durumda Denetçi Yazar'ı sonsuz
> döngüye sokabilir. Her iterasyon ayrı LLM çağrısı = kontrolsüz token maliyeti.
>
> LangGraph implementasyonunda zorunlu eklentiler:
> ```python
> # graph state'e eklenmeli
> state["revision_count"] = 0
> MAX_REVISIONS = 3
>
> # denetçi node'unda:
> if state["revision_count"] >= MAX_REVISIONS:
>     state["status"] = "ictihat_ayriligi_tespit_edildi"
>     state["avukat_notu"] = "Çelişen kaynaklar mevcut, manuel inceleme gerekli"
>     return END  # döngüyü kır
> ```

5.  **Şeytanın Avukatı (Devil's Advocate - Red Teaming - Premium Mod):** Çıkan dilekçeyi Karşı Tarafın avukatı gözüyle okuyup mantık zafiyetlerini acımasızca eleştirir. Açıkları bulur ve "Karşı taraf buna şu maddeyle itiraz edebilir, burayı güçlendir" der. Ağır ceza/yüksek tazminat gibi özel taleplerde (Premium Token) devreye girer.

6.  **Stratejist (Predictive Justice):** Emsal kararlara ve eldeki delillere bakarak kazanma ihtimali, süre ve maliyet analizi yapar.

> [!NOTE]
> **[MİMAR NOTU — Stateful Workflow için State Persistence Tasarımı Eksik]**
> "Dosyanın aylar öncesindeki aşamalarını hatırlar" özelliği için somut bir
> state persistence mekanizması tanımlanmamış. LangGraph'ın kendi checkpoint'leri
> in-memory veya SQLite tabanlı çalışır; production için yetmez.
>
> Zorunlu bileşenler:
> - LangGraph checkpoint store → PostgreSQL'e bağlanmalı
> - Her dava dosyası için UUID bazlı thread_id
> - Avukata ait dosyaların izolasyonu (multi-tenant)
>
> ```python
> from langgraph.checkpoint.postgres import PostgresSaver
> checkpointer = PostgresSaver.from_conn_string(DATABASE_URL)
> graph = workflow.compile(checkpointer=checkpointer)
> # Her dava için:
> config = {"configurable": {"thread_id": f"dava_{dava_id}_{avukat_id}"}}
> ```
> Bu yapı olmadan "dava hafızası" özelliği Faz 2'de implement edilemez.

---

## 5. API-First UYAP ve e-Devlet Tam Entegrasyonu (The Ultimate Moat)
Projenin en büyük rekabet avantajı, kırılgan "oyuncak" RPA (Playwright/Selenium) botlarının çöpe atılıp, **doğrudan Adalet Bakanlığı API'lerine (SOAP/REST)** bağlanılmasıdır:

*   **Toplu Dosya Çekimi (Bulk Ingestion):** Sisteme yeni bağlanan bir avukatın/büronun devam eden yüzlerce davası, taraf bilgileri ve geçmiş evrakları ekran kazımaya gerek kalmadan dakikalar içinde sisteme indekslenir.
*   **Gerçek Zamanlı Webhooks (Sürekli Bağlam):** UYAP'a yeni bir bilirkişi raporu, duruşma zaptı veya tebligat yüklendiği saniye API üzerinden Specter'a veri akar. Specter evrakı okur, risk analizi yapar ve avukata saniyeler içinde anlık bildirim atar: *"Dosya X'te aleyhe bilirkişi raporu geldi, itiraz dilekçesi taslağını hazırladım, incelemek ister misin?"*
*   **İnsan Onaylı Mobil İmza Tüneli (Human-in-the-Loop):** UYAP'a evrak sunmak için fiziksel USB e-imzaya gerek yoktur. Sistem bulutta dilekçeyi hazırlar, avukat "Onayla" tuşuna basar. Specter, e-devlet altyapısı üzerinden avukatın cep telefonuna "Mobil İmza Onayı" gönderir. Telefonda imzalanan dilekçe, API tüneliyle resmen mahkemeye sunulur.

> [!CAUTION]
> **[MİMAR UYARISI — Projenin En Büyük Varoluşsal Riski]**
>
> UYAP entegrasyonu bu dokümanın her yerinde sanki teknik bir görevmiş gibi
> anlatılıyor: "API'ye bağlan, webhook kur, mobil imza tüneli aç."
> Gerçekte bu, teknik değil **kurumsal ve hukuki bir engeldir.**
>
> UYAP API erişiminin gerçek koşulları:
> 1. Adalet Bakanlığı Bilgi İşlem Dairesi ile yazılı entegrasyon protokolü
> 2. Türkiye Barolar Birliği onaylı yazılım firması statüsü (zorunlu)
> 3. Her avukat kullanıcı için bireysel UYAP kimlik doğrulaması
> 4. Güvenlik denetimi ve penetrasyon testi raporu sunumu
> 5. Sürekli bakanlık denetimine açık olma koşulu
>
> Bu süreç en az 6-12 ay sürer ve ret edilebilir.
>
> Şu an yapılması gereken eylem:
> → Adalet Bakanlığı Bilgi İşlem Dairesi Başkanlığı ile **şimdiden resmi yazışma başlatılmalı.**
> → Varsa rakip sistemlerin (Lexpera, Uyap Entegrasyon vb.) izlediği yol araştırılmalı.
> → Faz 3'te bu kapı açılamamışsa sistemin B2B SaaS değer önerisi temelden sarsılır.
>
> Geçici strateji olarak: UYAP API beklenmeden, avukatların kendi UYAP ekranından
> aktardıkları evrakları OCR ile işleyen "yarı-otonom" bir modül geliştirilmeli.
> Bu, API olmadan da kullanılabilir bir ürün sunar ve ilk müşteri kazanımına izin verir.

---

## 6. Veri Gizliliği, Güvenlik ve Uyumluluk (Privacy Shield)
*   **PII Anonymization Layer (Anonimleştirici Katman):** Metindeki T.C. Kimlik Numaraları, İsimler ve Banka bilgileri anında maskelenir ("Davacı A", "Şirket X"). Dış API'lere asla gerçek Müşteri Verisi gönderilmez.
*   **Zero-Data Retention Policy:** OpenAI veya Anthropic bulut modelleri kullanıldığında, "Zero-day retention" antlaşmalarıyla hiçbir veri LLM eğitimine katılmaz.
*   **Güvenlik Standartları ve Audit Trail:** Adalet Bakanlığı UYAP API'sini limit aşımından (throttle) korumak için Rate Limiting algoritmaları kurgulanır. Yapılan her işlemin (kim onayladı, hangi IP'den işlem yapıldı) değişmez log kayıtları tutulur.

> [!WARNING]
> **[MİMAR UYARISI — PII Maskeleme Boru Hattı Eksik Tasarlanmış]**
>
> "Metindeki TC kimlik numaraları anında maskelenir" cümlesi, bu işlemin
> otomatik ve güvenilir şekilde gerçekleşeceğini varsayıyor.
> Ancak bir avukat evrakı sisteme yüklendiğinde işlem sırası şöyle olmalı:
>
> Ham PDF → OCR → Ham Metin → [PII TESPİT] → Maskeli Metin → LLM API
>
> Köşeli parantez içindeki adım için regex yeterli değil:
> - TC kimlik no: Regex ile yakalanabilir (11 haneli Luhn kontrolü)
> - İsimler: Türkçe NER modeli olmadan yakalanmaz
> - Banka IBAN: Regex ile kısmen yakalanabilir
> - "Avukat Ahmet Yılmaz'ın müvekkili": NER olmadan "Ahmet Yılmaz" çıkarılamaz
>
> Öneri: `spaCy` + `tr_core_news_trf` modeli ile NER pipeline.
> Bu model olmadan KVKK Madde 12 kapsamında veri ihlali riski mevcut.
> KVKK'nın bu tür sistemlere verdiği cezalar 1 milyon TL'ye kadar çıkıyor.

---

## 7. Güncellenmiş Teknoloji Yığını (Tech Stack)
*   **Frontend:** `Next.js` (React), `Tailwind CSS`, `Shadcn UI`. Minimalist, profesyonel, "Dark Mode" destekli premium tasarım. Anlık bildirimler için WebSockets entegrasyonu.
*   **Backend & Orkestrasyon:** `Python` (`FastAPI`). API performansı ve asenkron HTTPX yapısı. Ajan yönetimi için `LangGraph` ve görev dağılımı için `Semantic Router`.
*   **Yapay Zeka (LLM İstihbaratı):**
    *   *Ağır Akıl (Şeytanın Avukatı, Stratejist):* `GPT-4o` veya `Claude 3.5 Sonnet`.
    *   *Hızlı İşlemler/Ön Bürolar:* Fine-tune edilmiş yerel modeller (`Llama-3-8B-Instruct`).
    *   *Embedding RAG:* `text-embedding-3-small` (OpenAI) / `BAAI/bge-m3` (Yerel/Türkçe performansı yüksek).

> [!WARNING]
> **[MİMAR UYARISI — Embedding Modeli Seçimi: Türkçe Hukuk Terminolojisi Körlüğü]**
>
> `text-embedding-3-small` genel İngilizce ağırlıklı. Türkçe hukuk metinlerinde
> precision/recall düşük olacak.
>
> `BAAI/bge-m3` çok dilli ve çok daha iyi — ancak hukuki fine-tune yapılmamış.
> Sonuç: "Tasarrufun iptali" → tasarruf (saving) + iptal (cancel) olarak
> ayrı semantik bölgelere düşebilir, hukuki kurum olarak birleşik işlenmez.
> "İhtiyati haciz" → "ihtiyati" genel anlamda çözümlenir.
>
> Öneri — Aşamalı strateji:
> 1. V1.0: `bge-m3` ile başla, hızlı piyasaya çık.
> 2. V1.5: `mevzuat.gov.tr` + Yargıtay kararlarıyla `bge-m3` üzerine
>    domain-specific fine-tuning. Bunun için 10-20k (soru, paragraf) çifti yeterli.
>    Türkçe hukuk embedding modeli piyasada yok — bu başlı başına bir USP.
>
> Ayrıca: Hukuki metinlerde exact term matching (örn. "5237 sayılı TCK Madde 314")
> saf dense vector ile yakalanmaz. Qdrant'ın **sparse-dense hybrid search**
> özelliği aktif edilmeli: dense vector + BM25 sparse = %30-40 daha iyi recall.

*   **Veritabanı Mimarisi:**
    *   *İlişkisel:* `PostgreSQL` (Kullanıcılar, dava kayıtları).
    *   *Vektörel:* `Pinecone`, `Qdrant` veya `Milvus` (Emsal Kararlar).
    *   *Önbellek (Cache & Rate Limiting):* `Redis`.

> [!IMPORTANT]
> **[MİMAR NOTU — Veritabanı Mimarisi: Eksik Katman ve Seçim Rehberi]**
>
> **Kritik eksik: Knowledge Graph (Neo4j) listede yok.**
> Pinecone/Qdrant/Milvus yalnızca vektör arama yapabilir. "Bir kararın hem belli
> bir kanun maddesine hem de iptal edilen bir AYM normuna bağlı olduğu durum"
> sorusu — ki bu projenin temel problemi — salt vektör DB ile çözülemez.
> Graph olmadan Gece Bekçisi çalışamaz, mülga takibi yapılamaz, içtihat zinciri
> gösterilemez.
>
> **Pinecone vs. Qdrant kararı:**
> Pinecone → Managed cloud, kolay başlangıç, pahalı ölçek (vektör başına ücret).
> Qdrant → Self-hosted veya cloud, payload filtering native, sparse-dense hybrid
> native, Türkiye veri egemenliği için on-prem deploy edilebilir.
> Hukuk verisi hassasiyeti düşünüldüğünde **Qdrant self-hosted önerilir.**
>
> **Önerilen tam mimari:**
> ```
> PostgreSQL    → Kullanıcılar, dava kayıtları, avukat profilleri
> Neo4j         → Kanun-Madde-Karar ilişki ağı (Knowledge Graph)
> Qdrant        → Chunk vektörleri + Neo4j node ID payload
> Redis         → Cache + rate limiting + LangGraph session state
> ```
>
> **Chunk boyutu uyarısı:** Mevcut ETL pipeline 300 token kullanıyor.
> Hukuk metinleri için yetersiz. Bir Yargıtay kararında gerekçe ile sonuç
> arasındaki nedensellik zinciri 300 token'da kopar.
> Öneri: Parent-child chunk (512 token parent / 128 token child).
> Retrieval child üzerinden, LLM'e parent chunk gönderilir.

*   **Belge İşleme (Vision/OCR Katmanı):** `AWS Textract` veya `Azure Document Intelligence` (Taranmış el yazılı görsellerden yüksek başarı elde etmek için).

> [!NOTE]
> **[MİMAR NOTU — OCR Maliyet Tuzağı]**
> AWS Textract: ~$1.50/1000 sayfa (Forms/Tables). Milyonlarca Yargıtay kararı
> için ilk yükleme maliyeti on binlerce dolar olabilir.
> Alternatif: İlk geçiş için `pymupdf` + `pytesseract` (mevcut ETL'de zaten var).
> Yalnızca gerçekten bozuk/el yazılı belgeler için Textract'a yönlendir.
> Bu hibrit yaklaşım maliyeti %80+ düşürür.

---

## 8. Rekabet Avantajlarımız (Dejure, Sinerji v.b. Ekosistemlere Karşı USP'ler)
1.  **Doğrudan API Bağlantısı:** Rakipler "dışarıdan" arama motoruyken, Specter.ai UYAP'ın *içine* entegre yaşayan, e-imza tüneline sahip otonom bir sistemdir. Kesilmez ve arayüz değişimleriyle bozulmaz.

> [!WARNING]
> **[MİMAR UYARISI — Bu USP şu an gerçek değil, hedeftir]**
> UYAP entegrasyonu tamamlanana kadar bu madde pazar konumlandırmasında
> kullanılmamalı. Yatırımcılara veya müşterilere "UYAP'ın içindeyiz" demek
> için Bakanlık protokolü imzalanmış olması gerekir. Şu an rakiplerden farkı yok.

2.  **Stateful Workflow (Dava Hafızası):** Dosyanın aylar öncesindeki aşamalarını hatırlar, evrakları birbirine bağlar ve strateji üretir.
3.  **Şeytanın Avukatı:** "Acaba karşı taraf nasıl vurur?" simülasyonunu yapan, kendi belgelerini teste tabi tutan piyasadaki tek siber sistemdir.
4.  **Gece Bekçisi (Zero-Stale Data):** Resmi Gazeteyle kendi kendini günceller, yürürlükten kalkmış mülga kanunlarla avukatın davayı kaybetme riskini sıfıra indirir.

> [!NOTE]
> **[MİMAR NOTU — Gerçek USP Listesi]**
> Mevcut listede 2 eksik USP var:
>
> **USP Ek 1 — Türkçe Hukuk Embedding Modeli:**
> Piyasada Türkçe hukuk domain-specific embedding modeli yok.
> Specter bu modeli üretip open-source bırakırsa hem akademik itibar hem de
> talent acquisition için mıknatıs etkisi yapar.
>
> **USP Ek 2 — Quantitative Law (Sayısal Hukuk):**
> Tazminat hesabını TCMB reeskont faizi + TÜİK TÜFE ile gerçek zamanlı yapan
> tek sistem olmak. "Hesap yapan AI" Türkiye'de hiçbir rakipte yok.

5.  **Sıfır Halüsinasyon (Denetçi Ajan):** Kurulan sıkı RAG ve Reviewer yapısı asla olmayan bir Yargıtay kararını/Kanun maddesini uydurmaz.

> [!CAUTION]
> **[MİMAR UYARISI — "Sıfır Halüsinasyon" Pazarlama Metni Olarak Tehlikeli]**
> Bu ifade müşterilere verilmiş bir garanti gibi okunuyor.
> Hiçbir LLM sistemi "sıfır halüsinasyon" garantisi veremez.
> Eğer bir avukat bu garanti ile sistemi kullanır ve sistem hatalı referans
> üretirse, hukuki sorumluluk riski doğar.
> Önerilen dil: "Çapraz doğrulamalı referans sistemi" veya
> "Kaynak gösterimli yanıtlar — her referans veritabanından doğrulanmıştır."

---

## 9. Fazlandırma ve Yol Haritası (Milestones)
*   **👉 Faz 1: "Çekirdek & Gözler" (0-2 Ay):** Pinecone üzerinde RAG veritabanının inşası. OCR/Vision katmanının başarıyla test edilerek kirli formattaki pdf'lerin sisteme tanıtılması. Sadece bir pilot hukuk alanının (örn. İş Hukuku) yüklenmesi ve ihtarname üretimi testleri.

> [!NOTE]
> **[MİMAR NOTU — Faz 1 Düzeltmesi]**
> "Pinecone üzerinde RAG veritabanının inşası" demeden önce Neo4j şeması
> tasarlanmış olmalı. Şema olmadan yüklenen her veri sonradan Graph'a
> taşınamaz — ilişki bilgisi kaybolur.
> Doğru Faz 1 sırası:
> 1. Graph şeması kağıt üzerinde tasarla ve onayla
> 2. ETL pipeline'ı graph-aware hâle getir (chunk'lara node ID ekle)
> 3. Sadece sonra Qdrant'a veri yükle
> Pilot alan seçimi (İş Hukuku) doğru — dar kapsamlı başlangıç değerli.

*   **👉 Faz 2: "Beyin & UI" (2-4 Ay):** LangGraph ile Multi-Agent (Denetçi, Yazar vb.) yapısının ve Semantic Router (bütçe/token koruyucu) yönlendiricinin oluşturulması. Next.js ile SaaS arayüzünün (Frontend) ayağa kaldırılıp avukatlara test için açılması.

*   **👉 Faz 3: "Büyük UYAP Entegrasyonu" (4-7 Ay):** Adalet Bakanlığı API bağlantılarının (REST/SOAP) sağlanması. Bulk Ingestion (toplu davaların saniyeler içinde Specter'a senkronize edilmesi) ve Mobil İmza güvenlik tünelinin entegrasyonu ile uygulamanın dev dijital atılımı.

> [!CAUTION]
> **[MİMAR UYARISI — Faz 3 "4-7. Ay" Gerçekçi Değil]**
> Bakanlık API protokolü süreci en az 6-12 ay. Faz 3 başına denk gelen
> ay 4-5'te protokol hâlâ imzalanmamış olacak.
> Faz 3'ü iki parçaya bölmek daha sağlıklı:
> - Faz 3A: UYAP beklenmeden avukat evrakı upload → OCR → analiz modülü (ürünü çalıştırır)
> - Faz 3B: Bakanlık protokolü tamamlandığında tam API entegrasyonu
> Bu şekilde Faz 3A ürün satışını engellemez.

*   **👉 Faz 4: "Otonom Departman & Enterprise" (7-12 Ay):** Resmî Gazete'yi her gece okuyan "Gece Bekçisi" botunun tam kapasite devreye alınması. Kurumsal şirketler (Enterprise) için KEP Sözleşme takibi ve Otonom İhtarname API'lerinin bağlanıp, Specter'ın bağımsız bir Yapay Zeka Hukuk Departmanı olarak pazara sunulması.

---

> [!IMPORTANT]
> **[MİMAR ÖZET — Bu Masterplan'da Acil Güncellenmesi Gereken 3 Karar]**
>
> **1. UYAP API için hemen kurumsal süreç başlat.**
> Faz 3'e kadar beklememek gerekiyor. Bakanlık yazışması bu hafta başlamalı.
>
> **2. Neo4j Graph şemasını Faz 1'e al.**
> Graph şeması tasarlanmadan ETL pipeline'a tek satır kod yazılmamalı.
> Sonradan düzeltmek veri migrasyonu demek.
>
> **3. "Sıfır halüsinasyon" ve "UYAP içindeyiz" ifadelerini Faz 3 tamamlanana kadar
> pazarlama materyallerinden çıkar.** Hukuki sorumluluk ve güven riski taşıyor.

---
*Bu Masterplan v2.0 dokümanı; hukuk devleti standartlarına uygun, siber güvenliği uluslararası normlarda test edilmiş, %100 UYAP-API uyumlu ve tam otonomi sağlayan ölçeklenebilir Specter.ai projesinin kusursuz anayasasıdır.*

> [!NOTE]
> *Son dipnot güncelleme: 2026-03-27 — Mimari inceleme notları eklendi.*
