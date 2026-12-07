# ADR-0016: Paylaşımlı deneme sınırı (PostgreSQL)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0007 (kimlik ve oturum; madde 2'nin IP sınırını bu karar değiştirir), ADR-0010 (kurulum paketi)

## Bağlam

ADR-0007'deki IP başına giriş sınırı süreç belleğindeydi. Orkestratör birden çok örnekle (yük dengeleyici arkasında ya
da kesintisiz güncellemede iki sürüm yan yana) çalıştığında her örnek ayrı sayıyordu: iki örnekte sınır iki katına,
yeniden başlatmada sıfıra iniyordu. ASVS 2.2.1 otomatik denemeye karşı etkili bir sınır ister. Hesap kilidi (art arda
hatalı girişte 15 dakika) zaten veritabanındaydı ve örnekler arasında ortaktı.

Ayrıca oturum açmış biri **şu anki parolayı** parola değiştirme ucunda sınırsız deneyebiliyordu. Çalınmış bir oturumla
parolayı bulup değiştirmek, oturumun süresi bitse de hesabı kalıcı olarak ele geçirmek demektir.

## Karar

1. **Sayaç PostgreSQL'de, anahtar başına tek satır** (`orc.rate_limit`). Kova (token bucket) mantığı tek zaman
   damgasıyla (GCRA) uygulanır: başta `limit` hak vardır; her `pencere / limit` saniyede bir hak geri gelir. Uzun
   dönemde pencere başına en çok `limit` deneme geçer.
2. **Karar tek SQL deyimindedir** (`INSERT … ON CONFLICT DO UPDATE … WHERE`). Satır kilidi aynı anahtardaki eşzamanlı
   istekleri sıraya koyar. İki örnek aynı hakkı iki kez kullanamaz. Reddedilen deneme hak tüketmez, beklemeyi uzatmaz.
   Yanıt 429 ve `Retry-After` başlığıdır.
3. **Kapsamlar:**
   - **Giriş:** istemci ağı başına (`ORC_LOGIN_ATTEMPTS_PER_IP`, `ORC_LOGIN_WINDOW_SECONDS`; öntanımlı 5 dakikada 20).
     IPv4'te adres, IPv6'da /64 ağı tek istemci sayılır (bir saldırgan bütün /64'ü kullanabilir). Sınır kimlik
     doğrulamadan önce uygulanır; reddedilen istek parola özetine ve hesap kilidine ulaşmaz.
   - **Parola değiştirme:** kullanıcı başına, hesap kilidinin eşiği ve süresiyle (öntanımlı 15 dakikada 5). Hatalı
     "şu anki parola" denetim izine yazılır (`password_change_failed`) ve sayılır: istek hata yanıtı döndürür ama
     işlem kaydedilir.
4. **Hesap kilidi değişmedi.** Art arda hatalı girişte hesap kilitlenir; bu da veritabanındadır ve örnekler arasında
   ortaktır.
5. **Temizlik.** Hakkı dolmuş satır (`tat < now()`) yeni anahtarla aynı durumdadır ve arka plan işçisi her turda
   siler. İstemci adresi tabloda en çok sınır penceresi kadar kalır. İşçi kapalıysa `esm-orchestrator notify run`
   zamanlayıcısı aynı işi yapar.
6. **Ayar yok, yeni bağımlılık yok.** Eşikler bugünkü ortam değişkenleridir; Redis gibi yeni bir altyapı gerekmez.

## Seçilmeyen yollar

- **Kullanıcı + istemci adresi anahtarıyla giriş sınırı.** Adım 12 planında vardı. Hesap kilidi aynı eşikle zaten bu
  işi görüyor ve daha geniş: bir hesaba her yerden yapılan denemeyi sayıyor. Ayrı bir anahtar yalnız karmaşıklık
  eklerdi.
- **Hesap kilidini kaynak başına yapmak** (bkz. Sonuçlar: kilitleme saldırısı). Hesap kilidini gevşetmek demektir;
  proje sahibinin ve güvenliğin kararı olmalı.
- **Bellek içi sayaç + yapışkan oturum (sticky session).** Yük dengeleyiciye bağımlı; yeniden başlatmada sıfırlanır.
- **Kayan pencere (deneme kayıtları tablosu).** Deneme başına satır; saldırı altında tablo büyür. Tek satırlı kova aynı
  uzun dönem sınırını verir.
- **Redis.** Yeni altyapı ve bağımlılık; PostgreSQL zaten ortak ve yeterli.

## Sonuçlar

- Sınır bütün örneklerde ortaktır ve yeniden başlatmada sıfırlanmaz. Giriş isteği bir satır yazar; aynı ağdan eşzamanlı
  girişler kısa süre sıraya girer.
- Çalınmış oturumla parola tahmini kullanıcı başına sınırlıdır ve denetim izinde görünür.
- **Sınır (dürüst not): kilitleme saldırısı.** Kullanıcı adını bilen biri az sayıda hatalı denemeyle hesabı 15 dakika
  kilitleyebilir ve bunu tekrarlayabilir (hizmet engelleme). ADR-0007'den beri böyledir; bu karar değiştirmez. Asıl
  çözüm OIDC ve çok etkenli doğrulamadır; yerel hesaplar o zaman acil durum hesabına iner. Kilitlenme denetim izinde
  görünür.
- Testler: `tests/test_ratelimit.py`:
  - aynı veritabanına bağlı iki ayrı uygulama örneğinde ortak sınır ve `Retry-After`,
  - iki havuzdan eşzamanlı 40 denemede tam `limit` kadar geçiş,
  - hakkın zamanla geri gelmesi ve temizlik,
  - parola değiştirmede sınır ve denetim izi.

  Anahtar biçimi (IPv6 /64, IPv4 eşlemeli adres) `tests/test_security_unit.py`'de sınanır.
