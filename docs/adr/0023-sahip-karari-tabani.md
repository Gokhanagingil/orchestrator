# ADR-0023: Sahip kararının tabanı

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0004 (veri sınıfı), ADR-0022 (sınıf düşürmenin dört gözü), `docs/DIS-DEGISIKLIKLER.md` E-F6 ve G-F9

## Bağlam

Üretici sahibinin panelden verdiği sınıf (`orc.column_class`) kaynağın yerine geçer. Kaynak, üreticinin paylaşım
şemasındaki beyanı (E-F6) ya da beyan yoksa orkestratörün tahminidir. Adım 16'ya kadar sahip kararı her durumda
kazanıyordu. ADR-0022 bunu sınır olarak yazdı: sahip bir sütunu "iç" yaptıktan sonra üretici aynı sütunu "kişisel" ya
da "kısıtlı" beyan ederse beyan yok sayılır.

Örnek: Evren'de `owned_by_name` bir dönem takma ad taşıyor. Sahip, güvenlik onayıyla sütunu "iç" yapıyor. Sonra Evren
sütuna yeniden gerçek ad koyuyor ve E-F6 ile "kişisel" beyan ediyor. Sahip kararı kazandığı için sütun "iç" kalıyor.
Kişisel veri güvenlik onayı ve amaç olmadan paylaşılıyor, KVKK envanterine de girmiyor.

**Bu hangi uygulamanın işi?** Sınıfın kaynağı üretici uygulamadır. Ama kararların hangisinin geçerli olduğu orkestratörde
belirlenir; bu iş orkestratörün işidir. Evren ve GRC'de ek bir şey gerekmez.

### İtiraz: iki basit çözüm de yanlış

1. **"Sahip kararı ile kaynaktan sıkı olanı geçerli."** Onaylı düşürmeler boşa çıkar. Örneğin tutucu bir tahmin
   (`phone_model` kişisel) güvenlik onayıyla "iç" yapılmış olsun. Her katalogda tahmin yine "kişisel" der ve sütun yeniden
   sıkılaşır.
2. **Ayrı bir "kaynağa dön" düğmesi.** Ekranı zorlaştırır ve asıl açığı kapatmaz: sahip düğmeye basmazsa beyan yine yok
   sayılır.

Doğru soru şu: **kaynak, sahibin karar verirken gördüğünden farklı ve daha sıkı bir şey mi söylüyor?**

## Karar

1. **Taban.** Sahip kararı, verildiği anda kaynağın bildirdiği sınıfı `basis` olarak saklar (`0011` göçü).
   - Panelden sıkılaştırmada ve hemen uygulanan değişiklikte taban o anki kaynaktır.
   - Onaylanan düşürmede (ADR-0022) taban onay anındaki kaynaktır.
   - İçerikte de her sütun için kaynağın bildirdiği sınıf durur (`source_class`, `source_from`).
2. **Katalog alımında çözüm** (`core/catalog.resolve_overrides`):

   | Kaynak şimdi | Sonuç |
   | --- | --- |
   | Tabanla aynı | Sahip kararı geçerli; karar kaynaktan düşük olsa da (sahip bunu bilerek verdi) |
   | Tabandan farklı, karardan sıkı değil | Sahip kararı geçerli |
   | Tabandan farklı ve karardan sıkı | **Sıkılaştırma hemen uygulanır**, sahip kararı silinir. Denetim izine `classification_override_superseded` düşer; sütunun açıklamasında yazar |
   | Taban yok (bu göçten önceki karar) | Bugünkü kaynak taban olur; davranış değişmez |
   | Sütun bu katalogda yok | Karar olduğu gibi kalır |

   Karar kalktıktan sonra kaynak yeniden düşerse bu, kişisel ya da kısıtlı sınıftan düşüştür. ADR-0022 mandalına
   takılır ve güvenlik onayı bekler.
3. **Kaynağa dönüş ayrı düğme değildir.**
   - Sözleşme ekranındaki listede, sahip kararı olan sütunda kaynağın sınıfı "(kaynak)" diye işaretlidir. Sınıfın
     altında "kaynak … bildiriyor" yazar.
   - Sahip kaynağın sınıfını seçerse sahip kararı silinir ve sütun kaynağa döner.
   - Bu seçim kişisel ya da kısıtlı sınıftan düşüşse önce güvenlik onayı gerekir (ADR-0022); onaylanınca karar silinir.
4. **Katalogdaki sınıf beyanı doğrulanır.** `public`, `internal`, `personal` ve `restricted` dışındaki bir değer katalogu
   reddeder. Adım 17'ye kadar bilinmeyen bir değer sözleşmeye olduğu gibi giriyordu (bulgu).

## Seçilmeyen yollar

- **Sıkı olanı her zaman uygulamak:** yukarıdaki itiraz 1.
- **Sahip kararını süreli yapmak** (ör. 180 gün sonra kaynağa dönmek): kaynak değişmediği hâlde kararı düşürür. Süre
  dolunca düşüş yine onaya takılır ve onaylayıcıya anlamsız iş çıkar.
- **Kaynak sıkılaşınca sahip kararını silmeyip "gölgede" tutmak:** iki geçerli sınıf ve ikinci bir durum makinesi
  demektir. Silinen karar denetim izinde kalır. Sahip yeniden karar vermek isterse düşürme akışı zaten vardır.

## Sonuçlar

- Sahip kararı artık "kaynağın şu bildirimine karşı verilmiş karar"dır. Kaynak değişip daha sıkı bir şey söylerse
  sıkılaşma kazanır. Bu, ADR-0022'deki "sıkılaştırma hemen" ilkesinin sahip kararına uygulanmasıdır.
- Evren E-F6'yı yayımladığında, beyan sahip kararından sıkıysa kararlar kendiliğinden kalkar. Bu bilinçli bir
  davranıştır: ilk beyan, kaynağın ilk kez konuşmasıdır.
- **Sınırlar:**
  - Kaynak, tabanla aynı sınıfa dönüp yeniden sıkılaşırsa her sıkılaşma ayrı değerlendirilir. Sorun değildir: karar
    ancak kaynak karardan sıkıysa kalkar.
  - Sahip kararı kalkınca sahibe ayrı bildirim gitmez. Değişiklik denetim izinde ve sözleşme ekranında görünür.
    Bildirimler durumdan türetilir (ADR-0014); "kalkan karar" bir durum değil, olaydır.
- **Testler:**
  - `tests/test_core.py`: çözüm tablosunun her satırı ve `source_classes`.
  - `tests/test_class_change.py` (PostgreSQL):
    - onaylı düşürmenin kaynak aynıyken ve kaynak düşerken korunması;
    - kaynak sıkılaşınca kararın kalkması ve denetim izi;
    - kaynak geri düşünce mandal;
    - kaynağa dönüş (hemen ve onaylı);
    - tabansız eski kararın doldurulması;
    - geçersiz sınıf beyanının reddi.
  - `tests/ui/smoke.mjs`: sahip kararı olan sütunda "kaynak … bildiriyor".
