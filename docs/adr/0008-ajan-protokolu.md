# ADR-0008: Ajan protokolü ve işin yürütülmesi

- Durum: Kabul edildi (2026-12-06)
- İlgili: ADR-0002 (yetki modeli ve ajan), ADR-0003 (FDW kimlik doğrulama)

## Bağlam

ADR-0002 orkestratörün uygulama veritabanına bağlanmadığını, işi uygulamanın yanında çalışan ajanın yaptığını söyler.
Bu ADR, ajanla orkestratör arasındaki protokolü ve bir talebin uygulanma biçimini sabitler. Uçtan uca testler
(`tests/test_e2e.py`) bu kararları gerçek `postgres_fdw` üzerinde, süper kullanıcı olmayan ajan rolleriyle sınar.

## Karar

1. **Çekme modeli.** Ajan orkestratöre HTTPS ile bağlanır (`/agent/v1`); orkestratör ajana bağlanmaz. Uygulama ağına
   gelen bağlantı açılmaz. Uç noktalar: `hello`, `jobs`, `jobs/{id}/result`, `catalog`, `public-key`.
2. **Kimlik.** Ajan kaydında bir kez gösterilen taşıyıcı belirteç (`esmag_…`, orkestratörde yalnız SHA-256 özeti).
   Yeniden kayıt eski ajanı iptal eder; bir örnekte tek canlı ajan (veritabanı dizini). İptal edilen ajan kayıtta kalır
   (denetim için).
3. **Orkestratörün açık anahtarı ajanda sabitlenir** (kayıt yanıtı ve parmak izi; `esm-agent check` gösterir). İlk
   bağlantıda anahtara güvenilmez.
4. **İş = imzalı zarf.** Onaylanan talep aşama başına bir işe bölünür; yalnız sıradaki aşama hazırdır. Zarf ajan çektiği
   anda doldurulur (önceki aşamanın SCRAM doğrulayıcısı) ve **o anda** Ed25519 ile imzalanır (15 dakika geçerli). Böylece
   ajan uzun süre kapalı kalsa da onaylı iş eskimez; süresi geçmiş zarf uygulanmaz. Orkestratör geçersiz işlemi
   imzalamaz.
5. **Ajanın denetimleri** (sırayla): imza, sürüm, hedef ajan, süre; uygulama ve ortam ajanın kendi ayarıyla aynı mı;
   işlem sözlüğü; görev (tüketici/üretici, bağdaştırıcı); her işlem uygulanmadan hemen önce yerel değişmezler (ADR-0002).
   İmzalı bir plan bile yerel kuralı aşamaz.
6. **Tek işlem, yinelenebilirlik.** Bir aşamanın bütün SQL'i tek veritabanı işleminde uygulanır. Var olan nesnede yalnız
   fark uygulanır; kullanıcı eşlemesi aynı işlemde kaldırılıp yeniden açılır (eşleme seçeneklerini sunucu sahibi ajan da
   göremez — bu doğru davranış). Başarısız aşama **yeni iş numarasıyla** yeniden verilir.
7. **Tekrar koruması.** Ajan uyguladığı iş numaralarını yerel durumunda (SQLite, 0600) tutar. Aynı iş yeniden gelirse
   (sonuç bildirilememişse) uygulanmaz, ilk sonuç yinelenir.
8. **Kimlik yenilemede bekletilen parola** yalnız ajanın yerel durumunda durur; tamamlama aşamasında silinir.
9. **Sonuç ve hata.** Sonuçtan yalnız beklenen alanlar alınır (doğrulayıcı, yoklama süresi, ifade sayısı). Hata kodları
   sabit bir listedir (`auth`, `pg_hba`, `tls`, `network`, `permission`, `contract`, `timeout`, `dependent_objects`,
   `invariant`, `signature`, `replay`, `adapter`, `plan_invalid`, `internal`); iletiler kısaltılır, parola çağrıştıran
   değerler maskelenir.
10. **Evren bağdaştırıcısı** Evren'in rollerine dokunmaz: orkestratörün tüketicilerini kendine ait ayrı dosyaya yazar ve
    Evren aracını çalıştırır; araç hata verirse dosya eski hâline döner (E-F7).
11. **Kurulum betikleri** ajanın komut satırındadır (`esm-agent bootstrap-sql consumer|producer`). Testler bu betiklerle
    kurulan rollerle çalışır; betik ile gerçek yetki ihtiyacı ayrışamaz.

## Sonuçlar

- Ajan kapalıyken onaylanan talep "onaylandı (ajan bekleniyor)" durumunda kalır; ajan bağlandığında kendiliğinden başlar.
- Kesme, üretici aşamasında yetkiyi kaldırdığı için açık FDW bağlantısı bile bir sonraki sorguda okuyamaz (testte sınandı).
- PostgreSQL 16 bulgusu: süper kullanıcı olmayan rol `ALTER ROLE … NOSUPERUSER` bile yazamaz; var olan role yalnız giriş,
  `NOINHERIT` ve bağlantı sınırı yazılır, ayrıcalıksız olduğu önceden denetlenir.
- Gerçek bir ağ ayrımı (ajan → orkestratör yalnız 443) kurulum belgesinde tarif edilir.
