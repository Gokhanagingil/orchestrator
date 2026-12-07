# ADR-0007: Kimlik, oturum ve istek güvenliği

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Mimari, Güvenlik

## Bağlam

Orkestratör paneline uygulama sahipleri, güvenlik onaylayıcıları, denetçiler ve platform yöneticileri girer. Kurumun
kimlik sağlayıcısı (Entra ID ya da başka bir OIDC sağlayıcısı) ile bağlantı ileride yapılacak; ilk sürüm kendi
hesaplarıyla çalışmalı ve OWASP ASVS Seviye 2'yi karşılamalı. Proje sahibi dört göz denemeleri için bir demo onaylayıcı
hesabı istedi (06.12.2026).

## Karar

1. **Yerel hesap, güçlü özet.** Parola scrypt ile özetlenir (N=2^17, r=8, p=1; OWASP önerisi). Standart kitaplık
   kullanılır, ek bağımlılık yok. En az 12 karakter, kullanıcı adını içeremez, kolay tahmin edilenler reddedilir. Maliyet
   yükselirse eski özetler girişte yeniden özetlenir.
2. **Hesap kilidi ve hız sınırı.** Art arda 5 hatalı girişte hesap 15 dakika kilitlenir (ayarlanabilir). IP başına
   5 dakikada 20 deneme. Hatalı giriş, bilinmeyen kullanıcı ve kilit için **aynı ileti** gösterilir (kullanıcı adı
   sızmaz); bilinmeyen kullanıcıda da aynı maliyette sahte doğrulama yapılır. Her deneme denetim izine yazılır.
   *(07.12.2026: IP sınırı artık PostgreSQL'de ve bütün örneklerde ortak; parola değiştirme de sınırlı — ADR-0016.)*
3. **Sunucu tarafı oturum.** Çerezde yalnız 256 bit rastgele belirteç vardır; veritabanında yalnız SHA-256 özeti.
   Çerez `__Host-` önekli, `Secure`, `HttpOnly`, `SameSite=Strict`. Boşta 30 dakika, toplam 12 saat. Girişte ve parola
   değişiminde yeni belirteç verilir (oturum sabitlemeye karşı). Parola değişince ya da hesap kapanınca bütün oturumlar
   düşer (`session_version`).
4. **CSRF, üç katman.** (a) `SameSite=Strict` çerez; (b) yazan her istekte `X-CSRF-Token` başlığı: oturum belirtecinden
   türetilir, HttpOnly çerezi okuyamayan başka köken hesaplayamaz; (c) `Origin` ve `Sec-Fetch-Site` denetimi.
5. **İlk girişte parola değişimi.** Yönetici eklediği ya da sıfırladığı hesaba tek kullanımlık parola verir (bir kez
   gösterilir). Kullanıcı parolasını değiştirene kadar başka işlem yapamaz.
6. **Sırlar dosyadan.** Veritabanı adresi `ORC_DATABASE_URL_FILE` ile okunur; dosya başkalarınca okunabiliyorsa üretim
   kipinde uygulama açılmaz. Ortam değişkeninden doğrudan okuma yalnız geliştirme kipinde kabul edilir. Komut satırı
   parola yazdırmaz: ya sorar ya da 0600 izinli dosyaya yazar.
7. **Demo hesabı.** `esm-orchestrator demo-account` dört göz denemeleri için `demo.onayci` hesabını açar: güvenlik
   onaylayıcısı ve o an kayıtlı bütün uygulamaların sahibi, `is_demo` işaretli. Üretim kipinde demo hesabı ancak
   `ORC_ALLOW_DEMO=1` ile girebilir; panel ve hazırlık denetimi (`esm-orchestrator check`) demo hesabı açıkken uyarır.
   Demo hesabın onayları talep ayrıntısında "demo" olarak görünür.
8. **Güvenlik başlıkları.** CSP `default-src 'none'; script-src 'self'` (satır içi betik ve stil yok), `frame-ancestors
   'none'`, `nosniff`, `Referrer-Policy: no-referrer`, HSTS (HTTPS'te), API yanıtlarında `Cache-Control: no-store`,
   sunucu sürüm başlığı yok, istek gövdesi 1 MB ile sınırlı, her yanıtta istek numarası; beklenmeyen hatada iç ayrıntı
   gösterilmez.
9. **OIDC sonra.** Kurumsal kimlik sağlayıcısı bağlandığında yerel hesaplar yalnız acil durum yöneticisi için kalır
   (YOL_HARITASI). Rol ve uygulama sahipliği orkestratörde kalır (sağlayıcının grup bilgisi eşlenebilir).

## Sonuçlar

- İlk kurulumda en az bir yönetici komut satırından açılır: `esm-orchestrator user create … --role admin`.
- Hız sınırı süreç içidir; birden çok örnekle çalışırken paylaşımlı sınır gerekir (YOL_HARITASI). Hesap kilidi
  veritabanında olduğundan örnek sayısından etkilenmez.
