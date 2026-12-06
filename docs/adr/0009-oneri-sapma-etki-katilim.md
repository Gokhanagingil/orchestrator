# ADR-0009: Öneri motoru, sapma, etki analizi ve katılım analizi

- Durum: Kabul edildi (06.12.2026)
- İlgili: ADR-0001 (kapsam), ADR-0002 (orkestratör veritabanına bağlanmaz), ADR-0004 (sözleşme), ADR-0008 (ajan)

## Bağlam

Proje sahibi "DBA gerekmesin", "diğer uygulamalardaki değişikliklere göre öneri gelsin", "yeni uygulamanın katılım
gereksinimi analiz edilsin" ve "ben olsam" önerileri istedi. Orkestratör iş verisi görmez ve uygulama veritabanına
bağlanmaz; elindeki bilgi şunlardır: ajanların gönderdiği katalog (şema meta verisi), tüketici ajanının yoklama sonucu,
onaylı bağlantı tanımları, talepler, ajan görülme zamanları.

## Karar

1. **Kural tabanlı, belirlenimci öneri motoru** (`services/insights.py`). Her kural bir bulgu üretir; bulgunun parmak izi
   (tür + anahtar) vardır. Aynı parmak izi tekrar üretilirse aynı öneri güncellenir; koşul ortadan kalkarsa öneri
   "kendiliğinden çözüldü" olur; kapatılan (gerekçeyle, en az 5 karakter) öneri bir daha gösterilmez, koşul değişirse
   (yeni parmak izi) yeni öneri doğar. Yapay zekâ/dil modeli kullanılmaz: sonuç denetlenebilir, tekrarlanabilir ve iş
   verisine ihtiyaç duymaz.
2. **Öneri hiçbir şeyi kendisi değiştirmez.** Eylemi olan öneri (sütun ekle, kimlik yenile, kes) bağlantı sihirbazını
   doldurur; değişiklik her zaman dört gözlü talepten geçer (CLAUDE.md kural 6).
3. **Kurallar**: kullanılan görünüme yeni sütun/görünüm (kişisel veri uyarısıyla), kırıcı sözleşme değişikliği,
   sahipsiz bağlantı (sözleşme emekli), sapma (tüketici: sunucu/tablo/sütun/tip; genel üretici: rol, giriş, sütun
   yetkisi), parola yaşı (öntanımlı 180 gün), sağlık, ajan yok/çevrimdışı/süper kullanıcı, TLS `verify-full` değil,
   başarısız ya da ajan bekleyen talep, veri sınıfı tahmini, kullanılmayan sözleşme, demo onaylayıcı. Eşikler
   `orc.setting` (`insights`) ile değişir.
4. **Sapma yalnız taze görüntüyle ölçülür.** Bağlantının son değişikliğinden önce alınmış katalog görüntüsü sapma için
   kullanılmaz (yanlış "rol yok" alarmı verir); bunun yerine "sapma denetimi bir sonraki katalogda" bilgisi gösterilir.
   Ajan bir iş uyguladıktan sonra katalogu hemen gönderir. **Sözleşme kırılması** (kullanılan sütun sözleşmeden kalktı)
   tüketici görüntüsünden bağımsız, her zaman denetlenir.
5. **Düzenli sağlık yoklaması tüketici ajanındadır**: yönetilen her yabancı sunucu için okuyucu rolle
   `SELECT 1 … LIMIT 1`; orkestratöre yalnız başarı, süre ve hata sınıfı gider (okunan satır gitmez, kural 8). Sağlık
   değişimi denetim izine düşer.
6. **Etki analizi** ("bu sütunu kaldırırsam ne olur?"): sözleşmenin her sütununu kullanan bağlantılar ve güvenli sıra
   (önce tüketiciden çıkar, sonra üreticide kaldır; daha güvenlisi yeni sürüm şeması).
7. **Katılım analizi**: yeni uygulamanın sahibi soruları yanıtlar (rol, PostgreSQL sürümü, uygulama rolü süper kullanıcı
   mı, okuyucu roller, paylaşım şemaları, ağ, TLS). Her madde "kimin işi" (veritabanı yöneticisi bir kez, uygulama ekibi,
   ağ, güvenlik, platform yöneticisi) ve "ne yapılmalı" taşır; engel/yapılacak/bilinmiyor/hazır; hazırlık yüzdesi.
   Uygulama kayıtlıysa ve ajanı katalog gönderdiyse gerçek durum (sürüm, ajan rolü, eklenti, paylaşım şeması, ham tablo,
   açıklamasız sütun, kişisel olabilecek sütun) yanıtların önüne geçer. Çıktılar: tüketici/üretici kurulum betiği (en az
   yetki), ajan ayarı, `pg_hba` satırı, güvenlik duvarı kuralları. Betikler sır içermez (parola `\password` ile yerinde).
8. **"Ben olsam"** önerileri öneri metinlerinde ve katılım raporunda açıkça bu başlıkla yazılır; kural değil tavsiyedir.

## Sonuçlar

- DBA'nın tek işi kurulum betiğini bir kez çalıştırmaktır; sonrası panel + ajan.
- Öneriler genel bakışta (önce kritik) ve sayaçla menüde görünür; uygulama sahibi kendi uygulamasının önerisini
  kapatabilir, platform önerilerini yalnız yönetici.
- Sınır: öneriler katalog ve yoklama sıklığı kadar tazedir (öntanımlı katalog 15 dk). Anlık uyarı (e-posta/sohbet)
  ve eşiklerin panelden ayarı yol haritasındadır.
- Sınır: üreticinin satır kapsamı (Evren'in sınıf/müşteri kapsamı) sapması Evren'in kendi aracıyla denetlenir; orkestratör
  Evren'in kaydını görmez.
