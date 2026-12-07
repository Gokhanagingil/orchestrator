# ADR-0011: Platform ayarlarının dört gözle değiştirilmesi

- Durum: Kabul edildi (06.12.2026)
- İlgili: ADR-0006 (onay politikası), ADR-0009 (öneri eşikleri), ADR-0012 (belirteç süresi), CLAUDE.md kural 6

## Bağlam

CLAUDE.md kural 6: "onay politikası panelden değişir ama gevşetilmesi de dört gözlüdür". Önceki sürümde politika yalnız
okunuyordu; öneri eşikleri koda gömülüydü. Proje sahibi ayarların DBA ya da geliştirici olmadan panelden değişmesini,
ama tek kişinin denetimi sessizce zayıflatamamasını istiyor.

Bu hangi uygulamanın işi? Onay politikası ve öneri eşikleri orkestratörün kendi kurallarıdır; başka uygulamaya ait değildir.

## Karar

1. **Ayar doğrudan değişmez; önerilir.** Platform yöneticisi yeni değeri ve gerekçeyi (10–500 karakter) yazar. Öneri
   `orc.setting_change` tablosuna düşer ve onay kutusunda karar verebilecek kişilere görünür.
2. **Karar başka birinindir.**
   - Sıkılaştırmaya başka bir yönetici ya da güvenlik onaylayıcısı karar verir.
   - **Gevşetmeye yalnız güvenlik onaylayıcısı** karar verir. Gevşetme: bir onay bayrağının kapanması, eşiğin büyümesi,
     belirteç süresinin uzaması. Gevşetme alan bazında hesaplanır; tek bir gevşeyen alan bütün öneriyi gevşetme yapar.
   - Öneren karar veremez; bu, kodun yanında veritabanı kısıtıyla da korunur (`setting_change_four_eyes`). Öneren
     yalnız geri çekebilir.
   - Ret gerekçe ister. Demo onaycının kararı denetim izinde `demo` olarak işaretlenir.
3. **Sessiz üzerine yazma yok.** Önerinin eski değeri saklanır. Onay anında ayar o değerden farklıysa öneri "eskidi"
   olur ve uygulanmaz; yeniden önerilmesi gerekir. Bir ayar için aynı anda tek açık öneri olur (kısmi benzersiz dizin).
4. **Kapsam: üç ayar.** Onay politikası bayrakları, öneri eşikleri (parola yaşı, ajan çevrimdışı süresi, kullanılmayan
   sözleşme) ve ajan belirteci süresi. Değerler tip ve aralıkla doğrulanır; bilinmeyen ya da eksik alan reddedilir.
5. **Kapatılamaz kurallar ayar değildir.** Ortamların karışmaması ve talep edenin onaylayamaması kodda kalır; panelde
   gösterilir ama değiştirilemez.
6. **Her adım denetim izinde:** öneri, uygulama, ret, geri çekme, eskime. Her kayıt alan bazında farkı taşır.

## Seçilmeyen yollar

- **Ayarı ortam değişkeniyle vermek.** Değişiklik sunucu erişimi ve yeniden başlatma isterdi, denetim izine düşmezdi.
- **Değişikliği bir talep türü yapmak.** Talep modeli bağlantı içindir (üretici, tüketici, plan). Ayarı ona sokmak modeli
  bulandırırdı; ayrı, küçük bir tablo daha anlaşılır.

## Sonuçlar

- Yönetim ekranında "Ayarlar (dört göz)" bölümü vardır. Öneri bekleyen ayarın formu kapanır ve neden kapalı olduğu yazar.
  Onay kutusunda "Ayar değişiklikleri" başlığı çıkar.
- Testler: `tests/test_governance.py` (sıkılaştırma, gevşetme, doğrulama, eskime, geri çekme, veritabanı kısıtı) ve
  tarayıcı testinde öneri → başka kişinin onayı.
- Sınır: üç ayar dışındaki işletim ayarları (oturum süreleri, kilit eşiği) hâlâ ortam değişkenidir; güvenlik için
  sunucu erişimi gerektirmeleri bilinçli bir tercihtir.
