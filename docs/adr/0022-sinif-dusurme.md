# ADR-0022: Veri sınıfı düşürmenin dört gözü (sınıf mandalı)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0004 (sözleşme ve veri sınıfı), ADR-0011 (ayarlar panelden dört gözle), ADR-0014 (bildirimler),
  ADR-0017 (KVKK envanteri), ADR-0018 (sürüm geçişi), `docs/DIS-DEGISIKLIKLER.md` E-F6

## Bağlam

Veri sınıfı bağlantı kurallarının girdisidir (ADR-0004):

- kısıtlı sütun aboneliğe giremez;
- kişisel veri güvenlik onayı ve amaç ister;
- KVKK envanteri (ADR-0017) kişisel sütunları listeler.

Bu yüzden sınıfı düşürmek, kişisel veriyi dört gözden geçirmeden açmanın en kısa yoludur. Adım 15'e kadar sınıfı
düşürmek üretici sahibinin tek kararıydı (02-guvenlik "Bilinen sınırlar").

**Bu hangi uygulamanın işi?**

- Sınıfın kaynağı üretici uygulamadır: Evren'de E-F6. Paylaşım şeması sütun sınıfını beyan eder. GRC'nin paylaşımı
  (G-F6) için de aynısı önerildi (G-F9).
- Orkestratör sınıfı üretmez. Beyan yoksa tahmin eder; sahip düzeltir.
- Orkestratörün işi yalnız **gevşetmenin dört gözü**dür: sıkı sınıftan aşağı inen her değişiklik, öneren dışında bir
  güvenlik onaylayıcısının kararını bekler.

### İtiraz: istenen kapsam dardı

İstek "panelden düşürme onay beklesin" idi. Yalnız paneli kapatmak açığı kapatmaz: sınıf dört yoldan düşebilir.

| Yol | Örnek | Bugüne kadar |
| --- | --- | --- |
| Panel (sahip kararı) | Sahip `owned_by_name`'i iç yapar | Hemen uygulanırdı |
| Üreticinin beyanı (E-F6) | Evren bir sürümde sütunu `internal` beyan eder | Sonraki katalogda sessizce düşerdi |
| Tahmin | Sütun açıklaması "e-posta" sözünü yitirir | Sonraki katalogda sessizce düşerdi |
| Yeni sürüm şeması | `share_v2` aynı sütunu daha düşük sınıfla getirir | Yeni sözleşme sıfırdan tahminle başlardı |

Panel kapanıp öbür üç yol açık kalırsa, sahip panel yerine paylaşım şemasında beyanı değiştirerek aynı sonuca ulaşır.
Bu yüzden karar, düşüşün kaynağına bakmadan **sınıf mandalı** olarak verildi.

Tersine, iç → genel düşüşü onaya bağlanmadı. İki sınıf arasında bugün hiçbir kural farkı yok: ikisi de onaysız
paylaşılır ve envantere girmez. Onaya bağlamak, güvenlik onaylayıcısına anlamsız iş yükü olurdu.

## Karar

1. **Mandal.**
   - Kişisel ya da kısıtlı sınıftan aşağı her düşüş uygulanmaz. Sözleşmede eski (sıkı) sınıf kalır ve bir düşürme
     önerisi açılır (`orc.class_change`).
   - Taban şudur:
     - aynı sözleşmenin yürürlükteki içeriği;
     - yeni sürüm şemasında (`share_v2`), aynı adlı paylaşımın bir önceki sürümündeki sınıf.
   - Sıkılaştırma (iç → kişisel, kişisel → kısıtlı) ve yeni sütun hemen uygulanır.
   - Kod: `core/classify.needs_approval`, `core/catalog.hold_downgrades`, `services/catalog.ingest_snapshot`.
2. **Bekleyen düşürme varken eski sınıf geçerlidir.** Kuralların hepsi sözleşme içeriğinden okunur, içerik de eski
   sınıfı taşır. Ayrı bir "bekleyen var mı" denetimine gerek yoktur. Bu yüzden:
   - etkilenen bağlantıların denetimi, yeni talepler, öneriler ve KVKK envanteri eski sınıfla çalışır;
   - envanterde öneri ayrıca görünür: "Kişisel veri — düşürme önerisi: → İç (güvenlik onayı bekliyor)".
3. **Karar.**
   - Kararı yalnız `security_approver` rolü verir. Öneren karar veremez; yalnız geri çekebilir.
   - Kural veritabanında da kısıttır (`class_change_four_eyes`). Yükseltme "düşürme" diye kaydedilemez
     (`class_change_lowers`).
   - Ret gerekçe ister; onayda not isteğe bağlıdır.
   - Panelden düşürme en az 10 karakterlik gerekçe ister. Gerekçe onaylayıcıya gösterilir.
   - Onaylanan sahip kararı `orc.column_class`'a yazılır ve sonraki katalogda kalır.
   - Onaylanan üretici beyanı ya da tahmin içerikte uygulanır. Kaynak aynı sınıfı bildirdikçe öyle kalır.
4. **Eskime.** Öneri şu durumlarda "eskidi" olur ve yeniden önerilmesi gerekir:
   - Onay anında sütunun sınıfı öneriden sonra değişmişse onay uygulanmaz.
   - Sahip sütunu doğrudan sıkılaştırırsa bekleyen düşürme hemen eskir.
   - Katalog önerisi, kaynak yeniden eski sınıfı bildirirse ya da sütun kalkarsa eskir.
   - Kaynak başka bir düşük sınıf bildirirse eski öneri eskir ve yenisi açılır.
5. **Reddedilen yeniden açılmaz.** Aynı kaynak aynı düşük sınıfı bildirdikçe (eski, yeni, kaynak üçlüsü) yeni öneri
   açılmaz. Sütunun kaynağı şöyle görünür: "önceki sınıf korunuyor: … düşürme güvenlik onaylayıcısınca reddedildi".
   Kaynak başka bir sınıf bildirirse yeni öneridir.
6. **Görünürlük.**
   - Sözleşme ekranında sütunun altında bekleyen öneri görünür. Öneren için "Geri çek" vardır.
   - Onay kutusunda "Veri sınıfı düşürmeleri" bölümü vardır.
   - Bildirim, güvenlik onaylayıcılarına gider; önerene gitmez (`classification` türü). Başlıkta sütun adı yoktur;
     bildirim ayrıntı taşımaz (ADR-0014).
   - Denetim izine her adım yazılır: `class_change_proposed`, `_applied`, `_rejected`, `_withdrawn`, `_stale`.
7. **Kişinin bekleyen önerisi kişiye aittir.** Kişinin önerisi beklerken katalogdan gelen başka bir düşüş yeni öneri
   açmaz; karar zaten bekliyor. Aynı sütuna ikinci kişi önerisi açılamaz (409).

## Seçilmeyen yollar

- **Yalnız paneli onaya bağlamak.** Yukarıdaki tablo: beyan, tahmin ve yeni sürüm yolları açık kalırdı.
- **Düşürmeyi uygulayıp sonradan denetlemek.** Onay gelene kadar kişisel veri onaysız paylaşılabilirdi. Kural "önce
  onay" olmalı; eski sınıfı korumanın maliyeti yalnız beklemedir.
- **Üretici beyanını her zaman üstün saymak.** Beyan da sahibin elindedir; panel yerine şemada değişiklik aynı açığı
  doğururdu.
- **Ayar değişikliği altyapısını (ADR-0011) kullanmak.** O altyapı tek değerli ayarlar içindir. Sınıf ise sözleşme,
  görünüm ve sütun başınadır, katalogdan da gelir. Desen aynı tutuldu (öneri, karar, geri çekme, eskime, DB kısıtı),
  tablo ayrı tutuldu.

## Sonuçlar

- Bir üretici şemasında toplu sınıf düşürürse her sütun için ayrı öneri açılır. Güvenlik onaylayıcısı onay kutusunda
  hepsini görür; toplu onay bilinçli olarak yoktur.
- **Sınırlar:**
  - Sütun kaldırılıp yeniden eklenirse yeni sütun sayılır ve taban yoktur. Kaldırma kırıcı değişikliktir, denetim izine
    ve sözleşme geçmişine düşer; tüketici bağlantısı bozulur. Yeni sütun tahminle ya da beyanla başlar.
  - Sahip kararı (`orc.column_class`) üreticinin sonraki daha sıkı beyanını gölgeler. Bu, Adım 16'dan önceki
    davranıştır. Sahip kararını geri almak için bugün ayrı bir yol yoktur: sahip sütunu beyanla aynı sınıfa yükseltir.
  - Mandal, sınıfı yalnız orkestratörde tutar. Üreticinin veritabanındaki gerçek veri değişmez. Sınıfı düşük beyan
    eden üretici, verinin kendisinden sorumludur.
  - Güvenlik onaylayıcısı yoksa öneriler bekler. Kurulumda en az bir gerçek güvenlik onaylayıcısı gerekir. Demo hesap
    üretimde kapalıdır.
- **Testler:**
  - `tests/test_class_change.py` (PostgreSQL):
    - panelden düşürme; gerekçe, 409, öneren ve rolsüz kişi 403;
    - bekleyen düşürmede yeni talebin güvenlik onayı istemesi;
    - onay kutusu, bildirim, sahip kararının kalıcılığı;
    - DB dört göz ve "düşürme" kısıtları;
    - sıkılaştırmanın hemen uygulanması ve bekleyeni eskitmesi;
    - iç → genel;
    - geri çekme;
    - onayda eskime;
    - üretici beyanı mandalı: yinelenmeme, başka sınıf, kaynağın geri dönmesi, reddin yeniden açılmaması, onay sonrası
      kalıcılık;
    - açıklamadan tahmin düşüşü;
    - yeni sürüm tabanı;
    - servis korumaları.
  - `tests/test_core.py`: `needs_approval`, `hold_downgrades`.
  - `tests/test_export.py`: envanterde bekleyen öneri.
  - `tests/ui/smoke.mjs`: sahip düşürür, kısa gerekçe reddedilir, eski sınıf kalır, öneren karar bağlantısı görmez;
    demo onaycı onay kutusundan onaylar, sütun İç olur.
