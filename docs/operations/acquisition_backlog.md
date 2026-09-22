# Acquisition Backlog

Bu dosya production batch'e girmeyen, ama proje kapsaminda kenarda tutulacak yuksek riskli veya protokol gerektiren veri kaynaklarini izler.

## Ozet

| Kaynak | Durum | Neden bekliyor | Sonraki karar |
|---|---|---|---|
| Yargitay Karar Arama / Ictihat Merkezi | `planned` | Cloudflare/hCaptcha/WAF riski ve cok yuksek hacim | KMS + public batch baseline stabil olduktan sonra dusuk riskli discovery analizi |
| UYAP Emsal Kararlar | `blocked` | Bakanlik protokolu / resmi erisim modeli gerektirir | Kurumsal erisim netlesmeden scraper yazilmaz |
| Sayistay Genel Kurul | `blocked_subsurface` | Canli endpoint WAF/418 donebiliyor | Daire + Temyiz source'u production'da kalir; Genel Kurul ayri risk analizi ister |
| TBB bireysel karar sorgusu | `blocked_subsurface` | Toplu public endpoint yok / sorgu bazli yuzey | Acik PDF corpus'u `tbb_hakem_heyeti` ile devam eder |
| Sigorta Tahkim bireysel karar sorgusu | `blocked_subsurface` | e-Devlet/auth-gated | Acik dergi, bulten ve faaliyet raporu corpus'u `sigorta_tahkim` ile devam eder |
| e-Devlet hukuki belgeler | `planned` | Kurum bazli belge yuzeyi netlesmedi | KMS ve mevzuatgov baseline sonrasi yeniden degerlendir |

## Yargitay

Hedef:
- Hukuk/Ceza daire kararlari
- Hukuk Genel Kurulu ve Ceza Genel Kurulu
- Ictihadi birlestirme kararlari

Mevcut karar:
- `source_registry` icine eklenmedi.
- Production batch'e alinmayacak.
- Agresif scraping veya bypass playbook'u yazilmayacak.

Baslama kosulu:
- KMS baseline tamamlanmis olmali.
- Danistay segmentli acquisition ve run-summary sozlesmesi production'da kanitlanmis olmali.
- Sadece public, hukuken sorunsuz ve dusuk riskli discovery ile baslanmali.

## UYAP Emsal

Hedef:
- Ilk derece, istinaf ve diger emsal karar yuzeyleri.

Mevcut karar:
- `blocked`.
- Kurumsal protokol veya resmi erisim modeli netlesmeden kod yazilmayacak.
- Kullanici/avukat auth alanina dokunan otomasyon production backlog'una alinmayacak.

Baslama kosulu:
- Adalet Bakanligi / yetkili resmi erisim sureci netlesmeli.
- Veri kullanimi, anonimlestirme ve audit trail kurallari yazili hale gelmeli.

## KMS Icindeki Dedike Source Olmayan Kurumlar

DETSIS/KAYSIS envanterinde 555 mevzuatli kurum var. Bunlarin 540 tanesi ayri karar/source adapter'i ile eslesmiyor. Bu tek basina sorun degil:

- Bu kurumlarin mevzuati `kms` ana corpus'u ile toplanacak.
- Ayri source yalnizca karar arsivi, bulten, kurul karari veya ozel belge yuzeyi olan kurumlar icin gerekir.
- Bu nedenle siradaki ana is hala KMS production baseline'dir.
