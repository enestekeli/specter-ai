# Specter.ai - Turk Hukuku Veri Kaynaklari Master Belgesi

Bu belge Specter.ai icin hedeflenen Turk hukuku veri kaynaklarini, bunlarin is degerini, teknik zorlugunu ve uygulama durumunu tek yerden izlemek icin tutulur.

Amac:
- kaynak envanterini netlestirmek
- repo'daki gercek implementasyon durumuyla belgeyi hizalamak
- onceliklendirme ve bagimliliklari gorunur kilmak

Bu belge teknik exploit playbook'u degildir. Captcha/WAF gibi ayrintili erisim stratejileri gerekirse ayri analiz belgelerinde tutulur.

Son guncelleme: 2026-04-09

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
| `aym_bireysel_emsal` | `sources/aym/aym_bireysel_emsal_downloader.py` | `data/raw/aym_bireysel_emsal_kararlari` | `validated` | Kabul edilebilirlik emsal kategorileri ve karar JSON artifact'lari dry-run ile dogrulandi |
| `detsis` | `sources/detsis/detsis_kaysis_pipeline.py` | `data/raw/detsis_kaysis` | `validated` | Kaynak kesfi ve KMS evreni icin destekleyici ana pipeline |
| `rekabet` | `sources/rekabet/rekabet_kararlari_downloader.py` | `data/raw/rekabet_kurumu_kararlari` | `implemented` | Ilk kapsamli run ve coverage baseline bekleniyor |
| `kvkk` | `sources/kvkk/kvkk_karar_ozetleri_downloader.py` | `data/raw/kvkk_kurul_karar_ozetleri` | `implemented` | Ilk dry-run gecti; ilk kapsamli baseline sonraki adim |
| `mevzuatgov` | `sources/mevzuatgov/mevzuatgov.py` | `data/raw/mevzuatgov` | `validated` | Indirme aktif; operasyonel ozetlerin duzenli takibi gerekli |
| `kik` | `sources/kik/kik_kurul_kararlari_downloader.py` | `data/raw/kik_kurul_kararlari` | `implemented` | ASP.NET postback akisi calisiyor; ilk baseline run ve popup-detail sertlestirmesi sonraki adim |
| `spk` | `sources/spk/spk_bulten_downloader.py` | `data/raw/spk_bultenleri` | `validated` | Bulten akisi ve snapshot testleri var; ilk coverage baseline sonraki adim |
| `tihek` | `sources/tihek/tihek_kurul_kararlari_downloader.py` | `data/raw/tihek_kurul_kararlari` | `implemented` | Karar akisi registry ile hizali; snapshot/regression testi sonraki iterasyonda genisletilebilir |
| `ombudsman` | `sources/ombudsman/ombudsman_kararlari_downloader.py` | `data/raw/ombudsman_kararlari` | `validated` | DataTables akisi ve run summary kapsam sozlesmesi dogrulandi |
| `epdk` | `sources/epdk/epdk_kurul_kararlari_downloader.py` | `data/raw/epdk_kurul_kararlari` | `validated` | Kurul karar akisi ve snapshot testleri mevcut |
| `bddk` | `sources/bddk/bddk_mevzuat_downloader.py` | `data/raw/bddk_mevzuat` | `implemented` | Mevzuat hattinda event sozlesmesi duzeltildi; parser testleri genisletilmeli |
| `hsk` | `sources/hsk/hsk_kararlari_downloader.py` | `data/raw/hsk_kararlari` | `validated` | Ilke kararlari ve yargi etigi kararlarinda lifecycle uyumu dogrulandi |
| `masak` | `sources/masak/masak_duyuru_downloader.py` | `data/raw/masak_duyurulari` | `validated` | Posts ve pages API birlikte taraniyor; HTML/PDF artifact akisi testli |
| `rtuk` | `sources/rtuk/rtuk_kararlari_downloader.py` | `data/raw/rtuk_kararlari` | `implemented` | Ilke kararlari ile arsiv PDF hatti yeni eklendi; ilk canli baseline bekleniyor |
| `uyusmazlik` | `sources/uyusmazlik/uyusmazlik_kararlari_downloader.py` | `data/raw/uyusmazlik_mahkemesi_kararlari` | `validated` | ASP.NET GridView pagination ve PDF indirme hatti dry-run ile dogrulandi |
| `ysk` | `sources/ysk/ysk_kararlari_downloader.py` | `data/raw/ysk_kararlari` | `validated` | Resmi `kararlar.txt` ve `ilkeKararlar.txt` exportlari uzerinden karar ve ilke kararlari dry-run ile dogrulandi |
| `sayistay` | `sources/sayistay/sayistay_kararlari_downloader.py` | `data/raw/sayistay_kararlari` | `validated` | Daire ve Temyiz kararlari DataTables hatlari dry-run ile dogrulandi; Genel Kurul endpointi WAF nedeniyle bu fazda disarida |
| `sigorta_tahkim` | `sources/sigorta_tahkim/sigorta_tahkim_kararlari_downloader.py` | `data/raw/sigorta_tahkim_kararlari` | `validated` | Hakem Karar Dergisi ana corpus'u ile bulten ve faaliyet raporu PDF hatlari dry-run ile dogrulandi |
| `tbb_hakem_heyeti` | `sources/tbb_hakem_heyeti/tbb_hakem_heyeti_downloader.py` | `data/raw/tbb_hakem_heyeti` | `validated` | Yillik raporlar, teblig, basvuru formu ve bilgi brosuru acik PDF hatlari dry-run ile dogrulandi |
| `resmi_gazete` | `sources/resmi_gazete/resmi_gazete_arsiv_downloader.py` | `data/raw/resmi_gazete_arsivi` | `validated` | `eskiler/YYYY/MM/YYYYMMDD.htm` arsiv hattindan gunluk PDF ve belge linkleri dry-run ile dogrulandi |
| `tbmm_acik_veri` | `sources/tbmm_acik_veri/tbmm_acik_veri_downloader.py` | `data/raw/tbmm_acik_veri` | `validated` | `Son Tutanak`, `Kanun Teklifleri`, `Komisyon Raporlari`, `Kanunlar`, `Kararlar`, `Kanun Hukmunde Kararnameler`, `Cumhurbaskanligi Kararnameleri`, `Komisyon Tutanaklari`, `Genel Kurul Gundemi`, `Donemin Tutanak Metinleri/Ozetleri` ve `Gelen Kagitlar` public hatlari dogrulandi |
| `istac` | `sources/istac/istac_hakem_kararlari_downloader.py` | `data/raw/istac_hakem_kararlari` | `validated` | `tahkim.istac.org.tr/core/hakem-kararlari` listesi ve detail sayfalarindaki page-image yuzeyi dry-run ile dogrulandi |
| `tff_tahkim` | `sources/tff_tahkim/tff_tahkim_kararlari_downloader.py` | `data/raw/tff_tahkim_kararlari` | `validated` | `tff.org/default.aspx?pageID=445` liste sayfasi ve `pageID=247&ftxtID=` detail HTML kararlari dry-run ile dogrulandi |
| `danistay` | `sources/danistay/danistay_kararlari_downloader.py` | `data/raw/danistay_kararlari` | `validated` | `karararama.danistay.gov.tr` public karar arama yuzeyinde daire/kurul bazli `DANISTAYKARAR` corpus'u JSON liste + JSON artifact olarak dry-run ile dogrulandi |

Bu tablo `specter/source_registry.py` ile uyumlu tutulmalidir.

---

## Kisa Ozet

| Kategori | Kaynak Sayisi | Uygulama Durumu |
|---|---|---|
| Mevzuat | 2 ana kaynak + DETSIS destek katmani | `kms`, `mevzuatgov`, `detsis` mevcut |
| Yuksek Yargi Kararlari | 7 | AYM, Danistay, Sayistay, Uyusmazlik mevcut; Yargitay planli, UYAP Emsal blocked |
| Bagimsiz Kurul / Idari Otorite Kararlari | 9 | Rekabet, KVKK, KIK, SPK, BDDK, MASAK, EPDK, TIHEK, Ombudsman mevcut; RTUK yeni eklendi |
| Yargi Kurullari | 2 | HSK ve YSK mevcut |
| ADR / Tahkim | 4 | TBB, Sigorta Tahkim, ISTAC ve TFF Tahkim mevcut |
| Diger Ozel Kaynaklar | 3 | Resmi Gazete ve TBMM mevcut; e-Devlet degerlendirme asamasinda |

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
| Bekletme nedeni | Cloudflare/hCaptcha/WAF riski; once public batch ve KMS baseline stabil olmali |

Not:
- Bu belge erisim bypass ayrintilarini tutmaz.
- Gerekirse ayri acquisition risk belgesinde tutulur.
- Kenar backlog icin `docs/operations/acquisition_backlog.md` dosyasina bak.

### 2.4 Danistay

**Source key:** `danistay`
**Scraper:** `sources/danistay/danistay_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources danistay`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Idari yargi emsal kararlari |
| Format | JSON liste + karar metni JSON artifact |
| Teknik zorluk | Yuksek |
| Oncelik | Faz 2-3 |
| Operasyonel not | 9 Nisan 2026 itibariyla `karararama.danistay.gov.tr/?dokumanTuruAdi=DANISTAYKARAR` public yuzeyi toplam `383.173` dokuman gostermektedir; scraper daire/kurul segmentasyonu ile bu corpus'u sayfali tarar ve `getDokuman` detail karar metnini JSON artifact olarak yazar |

### 2.5 Sayistay

**Source key:** `sayistay`
**Scraper:** `sources/sayistay/sayistay_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources sayistay`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Kamu zarari, ihale, zimmet, rapor ve kararlar |
| Format | HTML detail sayfasi agirlikli |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 basi |
| Operasyonel not | `KararlarDaire` ve `KararlarTemyiz` DataTables endpointleri kapsaniyor; `KararlarGenelKurul` 8 Nisan 2026 tarihinde WAF/418 nedeniyle bu fazda disarida |

### 2.6 Uyusmazlik Mahkemesi

**Source key:** `uyusmazlik`
**Scraper:** `sources/uyusmazlik/uyusmazlik_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources uyusmazlik`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Adli / idari gorev uyusmazligi kararlari |
| Format | HTML liste + PDF |
| Teknik zorluk | Dusuk / orta |
| Oncelik | Faz 2 basi |
| Operasyonel not | ASP.NET WebForms `GridView` paging cozumu ile tum karar listesi ve `Uploads/*.pdf` artifact hatti dry-run seviyesinde dogrulandi |

### 2.7 UYAP Emsal Kararlar

**Scraper:** Yok
**Durum:** `blocked`

| Alan | Deger |
|---|---|
| Veri turu | Ilk derece + istinaf emsal kararlari |
| Teknik zorluk | Cok yuksek |
| Block nedeni | Bakanlik protokolu / kurumsal erisim sureci |
| Karar | Resmi erisim modeli netlesmeden beklet |
| Kenar backlog | `docs/operations/acquisition_backlog.md` |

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

### 3.1.1 Rekabet Yargi Kararlari

**Source key:** `rekabet_yargi`
**Scraper:** `sources/rekabet/rekabet_yargi_kararlari_downloader.py`
**Orkestrator:** `python run_source.py --source rekabet_yargi`

| Alan | Deger |
|---|---|
| Veri turu | Dava detaylari ve mahkeme safahat kararlari |
| Format | Dava detaylari JSON, safahat belgeleri PDF |
| Bot korumasi | Dusuk / yok |
| Durum | `validated` |
| Operasyonel not | `Davalar` ve `Safahatlar` public yuzeyleri ayri corpus olarak toplanir |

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

**Source key:** `kik`
**Scraper:** `sources/kik/kik_kurul_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources kik`
**Durum:** `implemented`

| Alan | Deger |
|---|---|
| Veri turu | Ihale uyusmazlik ve itiraz kararlari |
| Format | HTML / POST pagination |
| Teknik zorluk | Orta-yuksek |
| Oncelik | Hemen sonraki baseline |
| Operasyonel not | ASP.NET form + pagination akisi cozuldu; modal detay/popup katmani ayri sertlestirme konusu |

### 3.4 SPK

**Source key:** `spk`
**Scraper:** `sources/spk/spk_bulten_downloader.py`
**Orkestrator:** `python run_all.py --sources spk`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Bulten kararlar, manipulasyon cezalari, izinler |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Bulten tabanli akista parser/regression testleri mevcut; ilk kapsamli baseline sonraki adim |

### 3.5 BDDK

**Source key:** `bddk`
**Scraper:** `sources/bddk/bddk_mevzuat_downloader.py`
**Orkestrator:** `python run_all.py --sources bddk`
**Durum:** `implemented`

| Alan | Deger |
|---|---|
| Veri turu | Faaliyet izinleri, para cezasi, kurul kararlari |
| Format | PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Core event sozlesmesi hizalandi; snapshot/regression testleri genisletilmeli |

### 3.6 MASAK

**Source key:** `masak`
**Scraper:** `sources/masak/masak_duyuru_downloader.py`
**Orkestrator:** `python run_all.py --sources masak`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Risk bultenleri, rehberler, uygulama kararlar |
| Format | PDF, kismen OCR ihtiyacli |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Public `posts` ve `pages` API birlikte taraniyor; tekil dosya varsa indirme, yoksa HTML artifact uretiliyor |
| DETSIS notu | Bagimsiz kaydi net degil; kurum eslesmesi ayrica dogrulanmali |

### 3.7 RTUK

**Source key:** `rtuk`
**Scraper:** `sources/rtuk/rtuk_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources rtuk`
**Durum:** `implemented`

| Alan | Deger |
|---|---|
| Veri turu | Yayin cezalari, ilke kararlari |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Ilke karar detail sayfalari ile yillik arsiv PDF linkleri ayni source icinde toplanir |

### 3.8 EPDK

**Source key:** `epdk`
**Scraper:** `sources/epdk/epdk_kurul_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources epdk`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Lisans, ceza ve piyasa kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Kurul karar akisi ve snapshot testleri dogrulandi |

### 3.9 TIHEK ve Kamu Denetciligi

**Source keyleri:** `tihek`, `ombudsman`
**Scraperlar:** `sources/tihek/tihek_kurul_kararlari_downloader.py`, `sources/ombudsman/ombudsman_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources tihek,ombudsman`
**Durum:** `implemented`

| Alan | Deger |
|---|---|
| Veri turu | Ayrimcilik, esitsizlik, tavsiye ve ihlal kararlari |
| Format | PDF agirlikli |
| Teknik zorluk | Dusuk / orta |
| Oncelik | Faz 2 |
| Operasyonel not | Ombudsman DataTables akisi validated; TIHEK registry uyumu tamam, snapshot kapsami zamanla genisletilmeli |

---

## Bolum 4 - Yargi Kurullari

### 4.1 YSK

**Source key:** `ysk`
**Scraper:** `sources/ysk/ysk_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources ysk`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Secim itiraz, siyasi parti ve ilke kararlari |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2 |
| Operasyonel not | Resmi `kararlar.txt` ve `ilkeKararlar.txt` JSON exportlari uzerinden karar PDF ve ilke karari HTML artifact hatti dogrulandi |

### 4.2 HSK

**Source key:** `hsk`
**Scraper:** `sources/hsk/hsk_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources hsk`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Disiplin, ilke ve atama baglamli kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Orta |
| Oncelik | Faz 2-3 |
| Operasyonel not | Ilke kararlari, mulga ilke kararlari ve yargi etigi kararlarinda standard lifecycle artifactlari uretiliyor |

---

## Bolum 5 - ADR / Tahkim Kararlari

Tahkim kaynaklari graph'ta ayri tip olarak modellenmelidir. Genel emsal agirligi yuksek yargi kararlarindan dusuktur.

### 5.1 TBB Musteri Hakem Heyeti

**Source key:** `tbb_hakem_heyeti`
**Scraper:** `sources/tbb_hakem_heyeti/tbb_hakem_heyeti_downloader.py`
**Orkestrator:** `python run_all.py --sources tbb_hakem_heyeti`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Yillik faaliyet raporlari, ilgili duzenleme, basvuru formu ve bilgi brosuru |
| Teknik zorluk | Yuksek |
| Oncelik | Faz 2-3 |
| Operasyonel not | 9 Nisan 2026 itibariyla resmi sitedeki acik PDF belgeler taraniyor; bireysel karar sorgusu acik ve toplu bir public endpoint vermediginden bu fazda kapsam disi |

### 5.2 Sigorta Tahkim Komisyonu

**Source key:** `sigorta_tahkim`
**Scraper:** `sources/sigorta_tahkim/sigorta_tahkim_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources sigorta_tahkim`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Hakem karar dergileri, e-bulten ve faaliyet raporu PDF'leri |
| Teknik zorluk | Dusuk / orta |
| Oncelik | Faz 2 |
| Operasyonel not | 8 Nisan 2026 itibariyla resmi `Hakem Karar Dergisi`, `Bultenler` ve `Faaliyet Raporlari` sayfalarindaki acik PDF linkleri taraniyor; bireysel karar sorgusu e-Devlet girisi gerektirdigi icin kapsam disi |

### 5.3 ISTAC ve TFF Tahkim

**Source keyleri:** `istac`, `tff_tahkim`
**Scraperlar:** `sources/istac/istac_hakem_kararlari_downloader.py`, `sources/tff_tahkim/tff_tahkim_kararlari_downloader.py`
**Orkestrator:** `python run_all.py --sources istac,tff_tahkim`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Ticari tahkim ve spor hukuku tahkim kararlari |
| Teknik zorluk | Orta |
| Oncelik | Faz 3 |
| Operasyonel not | ISTAC detail HTML ve page-image yuzeyi aktif; TFF Tahkim tarafinda `pageID=445` liste ve `ftxtID` detail HTML karar corpus'u aktif |

---

## Bolum 6 - Diger Ozel Kaynaklar

### 6.1 Resmi Gazete Arsivi

**Source key:** `resmi_gazete`
**Scraper:** `sources/resmi_gazete/resmi_gazete_arsiv_downloader.py`
**Orkestrator:** `python run_all.py --sources resmi_gazete`
**Durum:** `validated`

| Alan | Deger |
|---|---|
| Veri turu | Yayimlanan mevzuat ve secili tam metin kararlar |
| Format | HTML + PDF |
| Teknik zorluk | Dusuk / orta |
| Oncelik | KMS sonrasinda Faz 2 |
| Operasyonel not | 9 Nisan 2026 itibariyla arsiv `eskiler/YYYY/MM/YYYYMMDD.htm` gunluk issue sayfasi, ana PDF ve `-N` ek belge linkleri taraniyor; `main.aspx` ilan ekranlari bu ilk fazda kapsam disi |

Ana deger:
- yururluk tarihi dogrulamasi
- AYM ve Danistay icin temporal destek

### 6.2 TBMM Acik Veri / Kanun Arama

**Source key:** `tbmm_acik_veri`
**Scraper:** `sources/tbmm_acik_veri/tbmm_acik_veri_downloader.py`
**Orkestrator:** `python run_all.py --sources tbmm_acik_veri`
**Durum:** `validated`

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
| 4 | Rekabet | `implemented` | Dusuk | Kurul karari corpus'u hizli baseline adayi |
| 5 | Rekabet Yargi | `validated` | Dusuk-orta | Dava ve safahat corpus'u ile yargi ayagi ayri source olarak dogrulandi |
| 6 | KVKK | `implemented` | Dusuk | Dusuk asili meyve, yuksek ticari deger; ilk production baseline siradaki adim |
| 7 | Sayistay | `validated` | Orta | Kamu hukuku ve ihale acisindan degerli; Daire ve Temyiz hatlari dogrulandi |
| 8 | Uyusmazlik Mahkemesi | `validated` | Dusuk-orta | ASP.NET paging ve PDF hattinda hizli kazanim dogrulandi |
| 9 | KIK | `implemented` | Orta-yuksek | Ihale hukuku acisindan kritik; ilk baseline run siradaki adim |
| 10 | Sigorta Tahkim | `validated` | Orta | Hakem karar dergileri acik PDF hatti uzerinden toplaniyor |
| 11 | BDDK | `implemented` | Orta | Finans regule alan mevzuati mevcut; parser kapsam testleri genisletilmeli |
| 12 | MASAK | `validated` | Orta | Posts ve pages API katmani dogrulandi |
| 13 | RTUK | `implemented` | Orta | Ilke karar + arsiv PDF hatti eklendi; ilk baseline run bekleniyor |
| 14 | SPK | `validated` | Orta | Sermaye piyasasi bulten akisi snapshot ile dogrulandi |
| 15 | EPDK | `validated` | Orta | Regule enerji sektoru karar akisi testli |
| 16 | TIHEK / Ombudsman | `implemented` | Dusuk-orta | Ayrimcilik ve idare hukuku verisi; Ombudsman validated, TIHEK implemented |
| 17 | YSK | `validated` | Orta | Secim hukuku odagi; resmi exportlar uzerinde karar hatti dogrulandi |
| 18 | HSK | `validated` | Orta | Ilke ve yargi etigi karar akisi testli |
| 19 | Resmi Gazete | `validated` | Dusuk-orta | Arsiv issue ve ek belge hatti temporal kalite icin kullanilabilir |
| 20 | TBMM Acik Veri | `validated` | Dusuk | Tutanak, teklif, komisyon, karar ve gundem public yuzeyleri baglandi |
| 21 | TBB Hakem Heyeti | `validated` | Yuksek | Acik PDF belge hatti toplaniyor; karar sorgu yuzeyi hala ayri problem |
| 22 | ISTAC / TFF Tahkim | `validated` | Orta | Niche ama degerli; her iki public HTML karar hatti de dogrulandi |
| 23 | Danistay | `validated` | Yuksek | Public karar arama corpus'u daire/kurul segmentasyonu ile alinabiliyor |
| 24 | Yargitay | `planned` | Cok yuksek | En zor acquisition katmani |
| - | UYAP Emsal | `blocked` | Cok yuksek | Kurumsal protokol sonrasi |

---

## DETSIS Kapsam Ozeti

Asagidaki kurumlarin mevzuati buyuk olcude KMS hattindan gelir. Karar arsivleri ise ayri source olarak ele alinmalidir.

| Kurum | DETSIS / Kurum Evreni | Mevzuat Hatti | Karar Hatti |
|---|---|---|---|
| Yargitay | Var | KMS | Ayrı scraper gerekli |
| Danistay | Var | KMS | `danistay` mevcut |
| Sayistay | Var | KMS | `sayistay` mevcut |
| Uyusmazlik Mahkemesi | Var | KMS | `uyusmazlik` mevcut |
| KVKK | Var | KMS | `kvkk` mevcut |
| KIK | Var | KMS | `kik` mevcut |
| SPK | Var | KMS | `spk` mevcut |
| BDDK | Var | KMS | `bddk` mevcut |
| RTUK | Var | KMS | `rtuk` mevcut |
| EPDK | Var | KMS | `epdk` mevcut |
| TIHEK | Var | KMS | `tihek` mevcut |
| YSK | Var | KMS | `ysk` mevcut |
| HSK | Var | KMS | `hsk` mevcut |
| Sigorta Tahkim Komisyonu | Esleme dogrulanmali | Ayrica ele alinmali | `sigorta_tahkim` mevcut |
| Turkiye Bankalar Birligi | Var | KMS | `tbb_hakem_heyeti` mevcut |
| TBMM | Var | KMS | `tbmm_acik_veri` mevcut |
| Rekabet Kurumu | Var | KMS | `rekabet` ve `rekabet_yargi` mevcut |
| AYM | Var | KMS | `aym_norm`, `aym_siyasi_parti` ve `aym_bireysel_emsal` mevcut |
| MASAK | Esleme dogrulanmali | Ayrica ele alinmali | `masak` mevcut |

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
