# Specter.ai - Turk Hukuku Veri Kaynaklari Master Belgesi

Bu belge Specter.ai icin hedeflenen Turk hukuku veri kaynaklarini, bunlarin is degerini, teknik zorlugunu ve uygulama durumunu tek yerden izlemek icin tutulur.

Amac:
- kaynak envanterini netlestirmek
- repo'daki gercek implementasyon durumuyla belgeyi hizalamak
- onceliklendirme ve bagimliliklari gorunur kilmak

Bu belge teknik exploit playbook'u degildir. Captcha/WAF gibi ayrintili erisim stratejileri gerekirse ayri analiz belgelerinde tutulur.

Son guncelleme: 2026-04-07

---

## Durum Modeli

Bu belge boyunca tek durum modeli kullanilir:

| Durum | Anlam |
|---|---|
| `planned` | Kaynak tanimli ama scraper yok |
| `implemented` | Scraper yazildi, fakat yeterince dogrulanmadi |
| `validated` | Scraper lokal/test seviyesinde dogrulandi |
| `production_running` | Orkestrator icinde duzenli kosuyor |
| `blocked` | Teknik/hukuki nedenle bilerek bekletiliyor |

Not:
- `implemented` ve `validated` kod varligini anlatir.
- `production_running` operasyonel durumu anlatir.
- Kapsam yuzdesi ve veri hacmi ayri alanlarda tutulur; durum yerine gecmez.

---

## Repo Ile Hizali Aktif Source Envanteri

Asagidaki tablo repo'daki aktif source registry ile birebir hizalidir.

| Source Key | Script | Cikti Dizini | Durum | Not |
|---|---|---|---|---|
| `kms` | `sources/kms/mevzuat_downloader.py` | `data/raw/mevzuat` | `implemented` | Buyuk ana mevzuat kaynagi; tam kapsam run henuz baseline asamasinda |
| `aihm` | `sources/aihm/aihm_downloader.py` | `data/raw/aihm_turkiye_kararlari` | `validated` | Teknik olarak oturmus; kapsam buyutme ayri konu |
| `aym_norm` | `sources/aym/aym_norm_downloader.py` | `data/raw/aym_norm_kararlar` | `validated` | Sistemsel onceligi yuksek |
| `aym_siyasi_parti` | `sources/aym/aym_siyasi_parti_downloader.py` | `data/raw/aym_siyasi_parti_kararlari` | `validated` | run summary ve kapsam takibi duzenli izlenmeli |
| `detsis` | `sources/detsis/detsis_kaysis_pipeline.py` | `data/raw/detsis_kaysis` | `validated` | Kaynak kesfi ve KMS evreni icin destekleyici ana pipeline |
| `rekabet` | `sources/rekabet/rekabet_kararlari_downloader.py` | `data/raw/rekabet_kurumu_kararlari` | `implemented` | Ilk kapsamli run ve coverage baseline bekleniyor |
| `kvkk` | `sources/kvkk/kvkk_karar_ozetleri_downloader.py` | `data/raw/kvkk_kurul_karar_ozetleri` | `implemented` | Ilk dry-run gecti; ilk kapsamli baseline sonraki adim |
| `mevzuatgov` | `sources/mevzuatgov/mevzuatgov.py` | `data/raw/mevzuatgov` | `validated` | Indirme aktif; operasyonel ozetlerin duzenli takibi gerekli |

Bu tablo `specter/source_registry.py` ile uyumlu tutulmalidir.

---

## Kisa Ozet

| Kategori | Kaynak Sayisi | Uygulama Durumu |
|---|---|---|
| Mevzuat | 2 ana kaynak + DETSIS destek katmani | `kms`, `mevzuatgov`, `detsis` mevcut |
| Yuksek Yargi Kararlari | 7 | AYM mevcut, digerleri planli veya blocked |
| Bagimsiz Kurul / Idari Otorite Kararlari | 9 | Rekabet ve KVKK mevcut, digerleri planli |
| Yargi Kurullari | 2 | Planli |
| ADR / Tahkim | 3 | Planli |
| Diger Ozel Kaynaklar | 3 | Planli |

Not:
- Yuksek yargi grubunda AYM Norm, AYM Siyasi Parti, Yargitay, Danistay, Sayistay, Uyusmazlik Mahkemesi ve UYAP Emsal birlikte sayilir.
- DETSIS bu belgede bagimsiz mevzuat corpus'u degil, KMS kapsam kesfi ve hedef evrenin dayanak katmani olarak ele alinir.

---

## Stratejik Bagimliliklar

Bu bagimliliklar oncelik tablosundan daha kritiktir:

| Kaynak | Bagimlilik Tipi | Neden |
|---|---|---|
| `aym_norm` | Graph / temporal dependency | Iptal edilen normlar ve yururluk etkisi icin temel kaynak |
| `kms` | Ana corpus dependency | Kurumsal mevzuat omurgasi |
| `mevzuatgov` | Konsolidasyon dependency | Guncel tek metin ihtiyacini karsilar |
| Resmi Gazete Arsivi | Temporal verification dependency | Yururluk tarihi, yayim tarihi ve tam metin dogrulamasi |
| `detsis` | Discovery dependency | KMS hedef kurum evrenini netlestirir |
| UYAP Emsal | Kurumsal dependency | Bakanlik protokolu olmadan agresif scraping uygun degil |

Operasyonel karar:
- `aym_norm` ve `kms` eksikse sistemin hukuki grafi eksik kalir.
- `mevzuatgov` olmadan konsolide metin kalitesi duser ama sistem tamamen durmaz.
- Resmi Gazete, Faz 2 sonrasinda temporal kaliteyi sertlestirir.

---

## Bolum 1 - Mevzuat Kaynaklari

### 1.1 KAYSIS / KMS

**Source key:** `kms`  
**Scraper:** `sources/kms/mevzuat_downloader.py`  
**Orkestrator:** `python run_all.py --sources kms`

Turkiye'deki kamu kurumlarinin yururlukteki ve mulga mevzuatini tasiyan ana kurumsal corpus.

| Alan | Deger |
|---|---|
| Kapsam | Kurum bazli mevzuat |
| Hedef kurum sayisi | ~201 |
| Tahmini dokuman | ~26.865 |
| Format | PDF, HTML, Word export benzeri ciktilar |
| Bot korumasi | Dusuk / yok |
| Durum | `implemented` |
| Operasyonel not | Buyuk olcekli run ve kapsam baseline'i duzenli izlenmeli |

DETSIS iliskisi:
- DETSIS, KMS hedef evrenini cikarmak icin discovery katmani olarak kullanilir.
- Karar arsivleri KMS icinde yer almaz; onlar ayri scraper gerektirir.

### 1.2 mevzuat.gov.tr Konsolide Metinler

**Source key:** `mevzuatgov`  
**Scraper:** `sources/mevzuatgov/mevzuatgov.py`  
**Orkestrator:** `python run_all.py --sources mevzuatgov`

Konsolide metin ihtiyacini karsilar. KMS'teki daginik degisiklik belgelerine gore kullaniciya daha dogrudan deger uretir.

| Alan | Deger |
|---|---|
| Kapsam | Konsolide mevzuat metinleri |
| Format | PDF, HTML, DOC, JSON |
| Bot korumasi | Dusuk / yok |
| Durum | `validated` |
| Operasyonel not | run summary, coverage ve format dagilimi duzenli izlenmeli |

### 1.3 DETSIS / KAYSIS Discovery Katmani

**Source key:** `detsis`  
**Scraper:** `sources/detsis/detsis_kaysis_pipeline.py`  
**Orkestrator:** `python run_all.py --sources detsis`

Bu katman dogrudan karar corpusu degil; KMS hedef kurum evrenini, kurumsal baglantilari ve kapsama analizini saglar.

| Alan | Deger |
|---|---|
| Kapsam | Kurum envanteri ve KMS discovery |
| Rol | Destekleyici ana pipeline |
| Durum | `validated` |
| Operasyonel not | KMS hedef listesi ile birlikte surdurulmeli |

---

## Bolum 2 - Yuksek Yargi Kararlari

Bu grup emsal ictihat omurgasidir.

### 2.1 Anayasa Mahkemesi - Norm Denetimi

**Source key:** `aym_norm`  
**Scraper:** `sources/aym/aym_norm_downloader.py`  
**Orkestrator:** `python run_all.py --sources aym_norm`

| Alan | Deger |
|---|---|
| Veri turu | Iptal, itiraz, iptal+itiraz kararlari |
| Format | JSON API + PDF |
| Bot korumasi | Dusuk / yok |
| Durum | `validated` |
| Stratejik onem | Cok yuksek |

Graph onemi:
- `(:KanunMaddesi)<-[:IPTAL_ETTI]-(:AYMKarar)` iliskisini kurar.
- Mulga filtresi ve temporal yururluk mantigi icin cekirdek kaynaktir.

### 2.2 Anayasa Mahkemesi - Siyasi Parti Kararlari

**Source key:** `aym_siyasi_parti`  
**Scraper:** `sources/aym/aym_siyasi_parti_downloader.py`  
**Orkestrator:** `python run_all.py --sources aym_siyasi_parti`

| Alan | Deger |
|---|---|
| Veri turu | Kapatma, mali denetim ve ilgili siyasi parti kararlari |
| Format | PDF, JSON, HTML varyantlari |
| Bot korumasi | Dusuk / yok |
| Durum | `validated` |
| Operasyonel not | run summary ve kapsama takibi iyilestirilmeli |

### 2.3 Yargitay

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Hukuk ve ceza daire / kurul kararlari |
| Tahmini hacim | Cok yuksek |
| Teknik zorluk | Cok yuksek |
| Oncelik | Danistay yaklasimi kanitlandiktan sonra |

Not:
- Bu belge erisim bypass ayrintilarini tutmaz.
- Gerekirse ayri acquisition risk belgesinde tutulur.

### 2.4 Danistay

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Idari yargi emsal kararlari |
| Teknik zorluk | Yuksek |
| Oncelik | Faz 2-3 |
| Not | Resmi Gazete ile kismi cakisma olabilir |

### 2.5 Sayistay

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Kamu zarari, ihale, zimmet, rapor ve kararlar |
| Format | PDF agirlikli |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 basi |

### 2.6 Uyusmazlik Mahkemesi

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Adli / idari gorev uyusmazligi kararlari |
| Format | HTML liste + PDF |
| Teknik zorluk | Dusuk / orta |
| Oncelik | Faz 2 basi |

### 2.7 UYAP Emsal Kararlar

**Scraper:** Yok  
**Durum:** `blocked`

| Alan | Deger |
|---|---|
| Veri turu | Ilk derece + istinaf emsal kararlari |
| Teknik zorluk | Cok yuksek |
| Block nedeni | Bakanlik protokolu / kurumsal erisim sureci |
| Karar | Resmi erisim modeli netlesmeden beklet |

---

## Bolum 3 - Bagimsiz Kurul ve Idari Otorite Kararlari

### 3.1 Rekabet Kurumu

**Source key:** `rekabet`  
**Scraper:** `sources/rekabet/rekabet_kararlari_downloader.py`  
**Orkestrator:** `python run_all.py --sources rekabet`

| Alan | Deger |
|---|---|
| Veri turu | Kartel, birlesme-devralma, muafiyet, ihlal kararlari |
| Format | PDF agirlikli; format helper ile coklu uzanti desteklenir |
| Bot korumasi | Dusuk / yok |
| Durum | `implemented` |
| Operasyonel not | Ilk kapsamli run, baseline ve coverage takibi gerekli |

### 3.2 KVKK

**Source key:** `kvkk`  
**Scraper:** `sources/kvkk/kvkk_karar_ozetleri_downloader.py`  
**Orkestrator:** `python run_all.py --sources kvkk`  
**Durum:** `implemented`

| Alan | Deger |
|---|---|
| Veri turu | Veri ihlali, ilke karari, idari para cezasi |
| Format | Yapilandirilmis HTML tablo |
| Teknik zorluk | Dusuk |
| Oncelik | Hemen |
| Operasyonel not | Ilk dry-run gecti; kapsamli run, manifest baseline ve coverage izleme sonraki adim |

### 3.3 KIK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Ihale uyusmazlik ve itiraz kararlari |
| Format | HTML / POST pagination |
| Teknik zorluk | Orta-yuksek |
| Oncelik | Faz 2 |

### 3.4 SPK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Bulten kararlar, manipulasyon cezalari, izinler |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 3.5 BDDK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Faaliyet izinleri, para cezasi, kurul kararlari |
| Format | PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 3.6 MASAK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Risk bultenleri, rehberler, uygulama kararlar |
| Format | PDF, kismen OCR ihtiyacli |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| DETSIS notu | Bagimsiz kaydi net degil; kurum eslesmesi ayrica dogrulanmali |

### 3.7 RTUK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Yayin cezalari, ilke kararlari |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 3.8 EPDK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Lisans, ceza ve piyasa kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 3.9 TIHEK ve Kamu Denetciligi

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Ayrimcilik, esitsizlik, tavsiye ve ihlal kararlari |
| Format | PDF agirlikli |
| Teknik zorluk | Dusuk / orta |
| Oncelik | Faz 2 |

---

## Bolum 4 - Yargi Kurullari

### 4.1 YSK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Secim itiraz, siyasi parti ve ilke kararlari |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 4.2 HSK

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Disiplin, ilke ve atama baglamli kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2-3 |

---

## Bolum 5 - ADR / Tahkim Kararlari

Tahkim kaynaklari graph'ta ayri tip olarak modellenmelidir. Genel emsal agirligi yuksek yargi kararlarindan dusuktur.

### 5.1 TBB Musteri Hakem Heyeti

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Kart, kredi ve bankacilik uyusmazlik kararlari |
| Teknik zorluk | Yuksek |
| Oncelik | Faz 2-3 |

### 5.2 Sigorta Tahkim Komisyonu

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Hasar, kusur, deger kaybi ve tazminat kararlari |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |

### 5.3 ISTAC ve TFF Tahkim

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Ticari tahkim ve spor hukuku tahkim kararlari |
| Teknik zorluk | Orta |
| Oncelik | Faz 3 |

---

## Bolum 6 - Diger Ozel Kaynaklar

### 6.1 Resmi Gazete Arsivi

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Yayimlanan mevzuat ve secili tam metin kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Dusuk / orta |
| Oncelik | KMS sonrasinda Faz 2 |

Ana deger:
- yururluk tarihi dogrulamasi
- AYM ve Danistay icin temporal destek

### 6.2 TBMM Acik Veri / Kanun Arama

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Kanun tasarilari, kabul edilen kanunlar, tutanaklar |
| Teknik zorluk | Dusuk |
| Oncelik | Faz 2-3 |

### 6.3 e-Devlet Hukuki Belgeler

**Scraper:** Yok  
**Durum:** `planned`

| Alan | Deger |
|---|---|
| Veri turu | Kurum bazli cesitli belgeler |
| Teknik zorluk | Bilinmiyor |
| Oncelik | Faz 3 degerlendirmesi |

---

## Oncelik Sirasi

Bu siralama sadece "hemen yaz" listesi degil, sistem etkisine gore duzenlenmistir.

| Sira | Kaynak | Durum | Teknik Zorluk | Gerekce |
|---:|---|---|---|---|
| 1 | AYM Norm | `validated` | Dusuk | Graph ve temporal etki en yuksek |
| 2 | KMS | `implemented` | Dusuk-orta | Ana mevzuat corpus'u |
| 3 | mevzuatgov | `validated` | Dusuk-orta | Konsolide metin kalitesi |
| 4 | Rekabet | `implemented` | Dusuk | Ilk kapsamli run ile hizla deger uretir |
| 5 | KVKK | `implemented` | Dusuk | Dusuk asili meyve, yuksek ticari deger; ilk production baseline siradaki adim |
| 6 | Sayistay | `planned` | Orta | Kamu hukuku ve ihale acisindan degerli |
| 7 | Uyusmazlik Mahkemesi | `planned` | Dusuk-orta | Temiz hedef, hizli kazanim |
| 8 | KIK | `planned` | Orta-yuksek | Ihale hukuku acisindan kritik |
| 9 | Sigorta Tahkim | `planned` | Orta | Tazminat ve nicel hukuk kullanimi icin degerli |
| 10 | BDDK | `planned` | Orta | Finans regule alan kararlari |
| 11 | MASAK | `planned` | Orta | OCR ve kurum esleme riski var |
| 12 | RTUK | `planned` | Orta | Medya ve internet yayin hukuku |
| 13 | SPK | `planned` | Orta | Sermaye piyasasi hukuku degeri yuksek |
| 14 | EPDK | `planned` | Orta | Regule enerji sektoru icin degerli |
| 15 | TIHEK / Ombudsman | `planned` | Dusuk-orta | Ayrimcilik ve idare hukuku verisi |
| 16 | YSK | `planned` | Orta | Secim hukuku odagi |
| 17 | HSK | `planned` | Orta | Ikincil oncelik |
| 18 | Resmi Gazete | `planned` | Dusuk-orta | Temporal kaliteyi sertlestirir |
| 19 | TBMM Acik Veri | `planned` | Dusuk | Yasama sureci baglami |
| 20 | TBB Hakem Heyeti | `planned` | Yuksek | Javascript agirlikli erisim |
| 21 | ISTAC / TFF Tahkim | `planned` | Orta | Niche ama degerli |
| 22 | Danistay | `planned` | Yuksek | Teknik erisim zorlugu daha yuksek |
| 23 | Yargitay | `planned` | Cok yuksek | En zor acquisition katmani |
| - | UYAP Emsal | `blocked` | Cok yuksek | Kurumsal protokol sonrasi |

---

## DETSIS Kapsam Ozeti

Asagidaki kurumlarin mevzuati buyuk olcude KMS hattindan gelir. Karar arsivleri ise ayri source olarak ele alinmalidir.

| Kurum | DETSIS / Kurum Evreni | Mevzuat Hatti | Karar Hatti |
|---|---|---|---|
| Yargitay | Var | KMS | Ayrı scraper gerekli |
| Danistay | Var | KMS | Ayrı scraper gerekli |
| Sayistay | Var | KMS | Ayrı scraper gerekli |
| Uyusmazlik Mahkemesi | Var | KMS | Ayrı scraper gerekli |
| KVKK | Var | KMS | `kvkk` mevcut |
| KIK | Var | KMS | Ayrı scraper gerekli |
| SPK | Var | KMS | Ayrı scraper gerekli |
| BDDK | Var | KMS | Ayrı scraper gerekli |
| RTUK | Var | KMS | Ayrı scraper gerekli |
| EPDK | Var | KMS | Ayrı scraper gerekli |
| TIHEK | Var | KMS | Ayrı scraper gerekli |
| YSK | Var | KMS | Ayrı scraper gerekli |
| HSK | Var | KMS | Ayrı scraper gerekli |
| TBMM | Var | KMS | Ayrı scraper gerekli |
| Rekabet Kurumu | Var | KMS | `rekabet` mevcut |
| AYM | Var | KMS | `aym_norm` ve `aym_siyasi_parti` mevcut |
| MASAK | Esleme dogrulanmali | Ayrica ele alinmali | Ayrı scraper gerekli |

---

## Dokuman Kurallari

Bu belge guncellenirken:
- repo'daki aktif source seti `specter/source_registry.py` ile kontrol edilir
- durum alanlari yalnizca standart durum modelinden secilir
- kapsam, veri hacmi ve operasyonel notlar durum yerine yazilmaz
- teknik bypass ayrintilari master belgeye konmaz

---

## Ilgili Belgeler

- `docs/analysis/emsal_karar_kaynaklari.md`
- `docs/analysis/mulga_temporal_cozum.md`
- `docs/architecture/hukuk_veri_mimarisi.md`
- `docs/architecture/platform.md`
