# ADR-0014: Bildirimler (panel kutusu, giden kutusu, e-posta ve webhook)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0006 (dört göz), ADR-0009 (öneri motoru), ADR-0011 (ayar önerileri), ADR-0012 (ajan belirteci),
  ADR-0001 (kapsam süzgeci)

## Bağlam

Onay kutusu ve öneriler panelde vardı, ama kimse paneli açmazsa talep bekliyor, ajan belirtecinin süresi doluyordu.
Proje sahibi kararını bekleyen işlerin ve kritik durumların kişiye anında ulaşmasını istiyor. Kurumlarda bunun yolu
e-posta ve ekip kanalıdır (çoğunlukla Microsoft Teams).

Bu hangi uygulamanın işi? Bildirimin **konusu** orkestratörün kendi verisidir: onay kutusu, ayar önerisi, öneri motoru.
Uygulamaların iş olaylarını (GRC'de risk açıldı, ITSM'de olay kapandı) bildirmek orkestratörün işi değildir; onlar kendi
uygulamalarının bildirimidir. Kanalın kendisi (SMTP sunucusu, Teams) kurumun altyapısıdır; orkestratör yalnız istemcidir.

## Karar

1. **Bildirim türetilir, ayrı bir kaynak değildir.** İşçi her turda kimin neyi beklediğini hesaplar (`notify.derive`):
   - kararını bekleyen talep (onay kutusuyla aynı kural; talep eden kendine bildirim almaz),
   - karar verebileceği ayar değişikliği (öneren almaz; gevşetmeyi yalnız güvenlik onaylayıcısı alır),
   - açık kritik öneri (çalışmayan bağlantı dahil), başarısız talep ve ajan belirteci önerisi: platform yöneticilerine
     ve ilgili uygulamanın sahiplerine,
   - imza anahtarı yenilemesinde (ADR-0013) bekleme bitti, sıradaki adım yapılabilir: platform yöneticilerine.

   Yeni konu bildirim olur. Konu kapanınca (karar, çözüm) bildirim kendiliğinden kapanır. Aynı konu için ikinci bildirim
   üretilmez (`(kişi, konu)` benzersiz). Yeniden açılan konu panelde yeniden görünür ama ikinci e-posta gitmez.
2. **Bildirim yalnız başlık ve panel bağlantısı taşır.** Başlık sabit kalıptan üretilir: tür, talep numarası, uygulama
   ve ortam adı. Talep gerekçesi, şema ya da sütun adı, öneri metni, sır ve iş verisi bildirime girmez; öneri başlığı
   bile kullanılmaz (sütun adı taşıyabilir). Ayrıntı oturum açınca panelde, yetki denetimiyle görünür. Bağlantı yalnız
   `#/…` biçimindedir (veritabanı kısıtı); tam adres sunucunun `ORC_PUBLIC_URL` ayarıyla kurulur.
3. **Giden kutusu (outbox).** E-posta ve webhook iletisi aynı işlemde `orc.notification_outbox`'a yazılır ve ayrıca
   gönderilir:
   - Satır kısa süre kiralanır (`FOR UPDATE SKIP LOCKED`); ağ işlemi sırasında açık işlem ve kilit yoktur. Birden çok
     sunucu aynı iletiyi göndermez. Türetme danışma kilidiyle tek sunucuda yapılır.
   - Başarısızlıkta 1, 2, 4 … 64 dakika arayla en çok 8 deneme, sonra "gönderilemedi".
   - Konusu kapanan bekleyen ileti gönderilmez ("kararınızı bekliyor" iletisi karardan sonra gitmez).
   - Alıcı adresi giden kutusunda tutulmaz; gönderimde kullanıcı kaydından okunur (kişi adresi değişirse yenisine gider,
     kişi kapatıldıysa gitmez).
   - Hata kaydı yalnız durum kodudur ("SMTP 535", "HTTP 403"); sunucu yanıtı, adres ve webhook adresi kayda girmez.
   - Gönderilen ileti 30 gün, kapanan bildirim 90 gün saklanır. Denetim izi ayrıdır; ondan silinmez.
4. **Kanallar** (standart kitaplık, yeni bağımlılık yok):
   - **Panel kutusu** her zaman çalışır ve kapatılamaz (onay kutusunun özeti).
   - **E-posta (SMTP):** düz metin; `STARTTLS` (öntanımlı) ya da örtük TLS. Sunucu STARTTLS sunmazsa düz metne
     düşülmez. Şifresiz bağlantı yalnız aynı makinedeki aktarıcıya, kimlik doğrulamasız. Parola dosyadan. Başlık
     enjeksiyonuna karşı adres biçimi ve başlık denetlenir. `Auto-Submitted: auto-generated`.
   - **Webhook:** `teams` (Teams iş akışına Adaptive Card) ya da `generic` (JSON, isteğe bağlı HMAC-SHA256 imza ve
     zaman damgası). Adres belirteç taşıdığı için sırdır, dosyadan okunur; panelde yalnız ana makine görünür. Yalnız
     HTTPS işleyicisi, yönlendirme izlenmez, kurum CA'sı ve vekil desteklenir. Kartta bağlantı sözdizimi etkisizleştirilir.
5. **Kişi tercihi.** Kişi e-postayı kapatabilir (denetim izinde). Adresi yalnız platform yöneticisi değiştirir; kişinin
   kendi adresini değiştirip bildirimi başka yere yönlendirmesi engellenir. Denetim izine adres değil, "değişti/silindi"
   yazılır (iz silinemez; kişisel veri girmemeli).
6. **İşçi.** Sunucunun içinde arka plan görevi (öntanımlı 30 sn); öneri motorunu da yeniler, böylece kimse paneli
   açmasa da belirteç ve ajan uyarıları üretilir. `ORC_NOTIFY_INTERVAL_SECONDS=0` ile kapatılıp
   `esm-orchestrator notify run` zamanlayıcıyla çalıştırılabilir.
7. **Yönetim.** **Yönetim → Bildirim kanalları** kanal ayarını (sırsız), giden kutusu sayılarını, son hataları gösterir;
   deneme bildirimi her kanalın sonucunu hemen döndürür. `check` kanalları ve işçiyi denetler.

## Seçilmeyen yollar

- **Olay anında (talep açılır açılmaz) senkron gönderim.** İstek, SMTP/Teams yavaşladığında beklerdi; başarısızlık
  isteği bozar ya da bildirim kaybolurdu. Giden kutusu en geç bir işçi turunda gönderir ve kaybetmez.
- **Kuyruk sunucusu (RabbitMQ, Redis).** Yeni altyapı ve bağımlılık; mevcut PostgreSQL `SKIP LOCKED` ile yeterli.
- **HTML e-posta ve zengin içerik.** Enjeksiyon yüzeyi ve veri sızıntısı riski; düz metin ve bağlantı yeterli.
- **Kişinin kendi adresini değiştirmesi.** Doğrulama (onay bağlantısı) gerektirir; şimdilik yönetici. OIDC gelince adres
  kimlik sağlayıcısından gelir.
- **Slack, SMS, anlık ileti uygulamaları.** `generic` webhook kurumun kendi aktarıcısına bağlanabilir; ayrı
  bağdaştırıcılar ihtiyaç doğunca.

## Sonuçlar

- Kararını bekleyen kişi paneli açmadan haberdar olur; ekip kanalı kritik durumları görür.
- Dışarıya giden yeni bağlantılar vardır (SMTP, webhook); güvenlik duvarında yalnız bunlar açılır (KURULUM.md §7).
  Tehdit modeli: `docs/02-guvenlik.md`.
- Testler:
  - `tests/test_channels.py`: ayar doğrulaması, içerik, gerçek yerel HTTPS sunucusuna gönderim, yönlendirme, TLS
    doğrulaması, STARTTLS'siz sunucuya düz metne düşmeme, sırsız hata.
  - `tests/test_notify.py` (PostgreSQL): kime gider, konu kapanınca kapanma, tekrar yok, gönderilmeden kapanan konu,
    tercih, yeniden deneme ve ölü ileti, öneriler, uç yetkileri, deneme bildirimi, arka plan işçisi.
  - Tarayıcı testi: demo onaycı bildirimi görür, bağlantı talebi açar.
- Sınır: e-posta kişiye özel değil, kanal bildirimi ekibe gider; kanal yetkisi kurumun Teams ayarıdır. Bildirim tercihi
  tür bazında değil, kanal bazındadır.
