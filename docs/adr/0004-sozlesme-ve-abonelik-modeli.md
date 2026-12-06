# ADR-0004: Sözleşme ve abonelik modeli — sütun düzeyinde abonelik, katalogdan açık yabancı tablo

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Mimari

## Bağlam

Evren, sözleşmeyi sürümlü bir paylaşım şeması olarak yayınlıyor (`share_v1`: yalnız görünümler, yerleşik tipler, her sütun
açıklamalı, kırıcı değişiklik `share_v2`). Bu desen bütün üreticiler için doğru temeldir. Orkestratörün bunun üstüne
koyacağı model şu soruları cevaplamalı: tüketici tam olarak neyi okuyor, bir sütun kaldırılırsa kim etkilenir, yeni bir sütun
eklendiğinde kime önerilmeli, v1 ne zaman kaldırılabilir.

`IMPORT FOREIGN SCHEMA` kolaydır ama bütün sütunları alır, içe aktaran rol için uzak bağlantı ister ve sonradan eklenen sütunu
görmez. Yerelde sınandı: yabancı tablo uzak görünümün sütunlarının bir alt kümesiyle açılabilir ve uzak sorgu yalnız o
sütunları seçer; üreticide sütun düzeyinde `GRANT SELECT (sütunlar)` görünümlerde çalışır ve izin verilmeyen sütun
istenince sorgu reddedilir.

## Karar

1. **Sözleşme** = üretici uygulamanın bir ortamdaki paylaşım şeması ve sürümü (`share_v1` → sürüm 1). İçeriği ajanın katalog
   anlık görüntüsünden keşfedilir: görünüm ve tablolar, sütunlar, tipler, sıra, açıklamalar. Şema adı `<ad>_v<n>` biçimindeyse
   sürüm adından okunur.
2. **Sütun veri sınıfı**: `genel`, `iç`, `kişisel`, `kısıtlı`. Öntanımlı `iç`; ad ve açıklamadan kurallı tahmin edilir
   (e-posta, telefon, TC kimlik, IBAN… → `kişisel`) ve üretici sahibi panelden düzeltir. `kısıtlı` sütun aboneliğe eklenemez;
   `kişisel` sütun güvenlik onayı ve amaç açıklaması ister.
3. **Abonelik** = tüketici uygulama × sözleşme × ortam; seçilen görünümler ve **sütunlar**, tüketicideki yerel şema adı,
   tüketicideki okuyucu rol(ler), bağlantı sınırı, kimlik doğrulama yöntemi, amaç ve üreticiye özgü kapsam (Evren için
   sınıf, müşteri, emekli CI, sağlayıcı).
4. **Üretici tarafı**: tüketici başına giriş rolü; paylaşım şemasında `USAGE`, seçilen sütunlarda sütun düzeyinde `SELECT`.
   Kendi tüketici aracı olan üreticide (Evren) ajan o aracı çağırır (üretici bağdaştırıcısı); satır kapsamı üreticinin işidir.
5. **Tüketici tarafı**: yabancı tablo katalogdaki tiplerle, yalnız seçilen sütunlarla açıkça tanımlanır
   (`CREATE FOREIGN TABLE … OPTIONS (schema_name, table_name)`); `IMPORT FOREIGN SCHEMA` kullanılmaz.
6. **Sürüm kuralları** (orkestratör denetler, üreticinin kendi testinin yerine geçmez):
   - vN içinde sütun ve görünüm **eklenebilir**; kaldırma, ad ya da tip değişikliği **kırıcıdır**.
   - Kırıcı değişiklik algılanınca etkilenen her abonelik "kırık" olur ve üretici sahibine öneri açılır.
   - vN+1 yayınlanınca vN'deki her aboneliğe geçiş önerisi açılır; vN'nin tüketicisi sıfıra inmeden "kaldırılabilir"
     denmez.
7. **Sapma (drift)**: istenen durum (onaylı abonelik) ile ajanın raporladığı gerçek durum (rol, yetki, yabancı tablo
   sütunları) karşılaştırılır; fark öneri ya da uyarı olur.

## Sonuçlar

- Etki analizi sütun düzeyinde yapılır: "Evren `ci.ip_address` sütununu kaldırırsa GRC ve ITSM etkilenir".
- Üreticiye yeni bir sütun eklendiğinde orkestratör, aynı görünümü okuyan tüketicilere "bu sütunu da alın" önerisi verir;
  kabul edilirse talep sihirbazı hazır dolu açılır.
- Evren'in okuyucu grubu (`evren_share_reader`) bütün görünümü okur; Evren için sütun kısıtı tüketici tarafındadır.
  Evren'de sütun düzeyinde yetki istenirse bu Evren'in kararıdır.
