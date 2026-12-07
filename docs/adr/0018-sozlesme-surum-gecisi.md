# ADR-0018: Sözleşme sürüm geçişi (yan yana yeni bağlantı, kapanış tarihi, sürüm başına giriş rolü)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0004 (sözleşme ve sürüm kuralları), ADR-0009 (öneri motoru kendisi değiştirmez), ADR-0003 (FDW kimliği),
  ADR-0014 (bildirimler), `docs/DIS-DEGISIKLIKLER.md` E-F9 ve G-F8

## Bağlam

ADR-0004'e göre kırıcı değişiklik (sütun ya da görünüm kaldırma, tip değiştirme) var olan şemada yapılmaz; üretici yeni
sürüm şeması yayımlar (`grc_share_v1` → `grc_share_v2`). İki sürüm ayrı sözleşmedir; bağlantı (tüketici × sözleşme) de
ayrıdır. Bugüne kadar panel bunu yalnız "Ben olsam" metninde söylüyordu: tüketiciye yol, üreticiye takvim yoktu.

**Kod incelemesinde bulunan hata (itiraz).** Üreticideki giriş rolü yalnız tüketici başınaydı (`esm_share_itsm`,
Evren'de tek tüketici kaydı `grc`). Yani:

- v2 için "yeni bağlantı" planı aynı rolü `ALTER ROLE … PASSWORD` ile yeni doğrulayıcıya çevirirdi: v1'in kullanıcı
  eşlemesindeki parola geçersiz olur, **v1 o anda kopar**.
- v1'in kesilmesi rolü `NOLOGIN` yapardı (Evren'de kaydı silerdi): **v2 de kopar**.

Yani yan yana geçiş, ancak kesintiyle mümkündü. Henüz hiçbir yerde v2 olmadığı için canlı bir etkisi olmadı.

**Bu hangi uygulamanın işi?**

- Sorguları yeni şemaya **tüketici** taşır.
- Yeni şemayı yayımlayıp eskisini kaldıran **üreticidir**.
- Orkestratör yolu gösterir ve erişimi değiştiren iki adımı (yeni bağlantı, eskisinin kesilmesi) dört gözlü talep olarak
  yürütür.

## Karar

1. **Sürüm başına kimlik.**
   - v1'de adlar değişmez (geriye uyum): `esm_share_<tüketici>`, Evren kaydı `<tüketici>`.
   - v2 ve sonrasında sürüm eki gelir: `esm_share_<tüketici>_v<N>`; Evren kaydı `<tüketici>_v<N>` ve kayıtta `schema`
     alanı (E-F9).
   - Yabancı sunucu zaten sürüm taşıyordu (`esm_grc_v2`). Kullanıcı eşlemesi sunucu başınadır; parolalar ayrıdır.
   - Yerel şema da ayrıdır: `grc` → `grc_v2`.
   - Ajanın yerel değişmezleri değişmedi: önek ve paylaşım şeması denetimi sürüm ekli adları da kapsar.
2. **Geçiş sırası.**
   1. Üretici v2 şemasını açar. Genel üreticide DBA bir kez şema başına üç yetki satırı çalıştırır
      (`share_schema_sql`; panel gösterir). Ajan katalogu gönderince sözleşme oluşur.
   2. Üretici sahibi eski sürüme kapanış tarihi verir (madde 4).
   3. Her tüketici için yeni sürüme **yeni bağlantı talebi** açılır. Taslak yardımcıdandır; dört göz uygulanır; kişisel
      veri varsa güvenlik onayı gerekir. Eski bağlantı çalışmaya devam eder.
   4. Tüketici sorgularını yeni yerel şemaya taşır ve dener.
   5. Eski bağlantı için **kesme talebi** açılır (dört göz).
   6. Üretici eski şemayı kaldırır. Katalog sözleşmeyi emekliye ayırır; "kullanılmayan sözleşme" önerisi bunu destekler.
3. **Yardımcı salt okunurdur** (ADR-0009): sütun eşlemesi ve taslak üretir, hiçbir şeyi değiştirmez.
   - **Eşleme:**
     - Aynı ad ve tip: kendiliğinden taşınır.
     - Tipi değişen: taşınır ve işaretlenir.
     - Kaldırılan sütun ya da görünüm: işaretlenir, taşınmaz.
     - Kısıtlı sütun: taşınamaz.
     - Kişisel veriye yükselen: taşınır; talep güvenlik onayı ister.
     - Yeniden adlandırma tahmin edilmez: eski ad "yok", yeni ad "eklenen sütunlar" arasında görünür; seçimi kişi yapar.
   - **Taslak:**
     - Amaç, okuyucu roller, satır kapsamı, kimlik doğrulama ve sınırlar eskisinden alınır.
     - Seçim yalnız taşınabilen sütunlardır (yeni sözleşmenin sırasıyla).
     - Yerel şema sürüm eklidir.
   - **Hedef:** aynı taban adlı, yayımdaki en yeni sürüm. v1'den v3'e doğrudan geçilir.
4. **Kapanış tarihi** (`orc.contract.deprecation_date`, not ve kimin verdiği; göç 0007).
   - Üretici sahibi ya da güvenlik onaylayıcısı verir, ancak yeni sürüm yayımdaysa.
   - En erken **90 gün**, en geç iki yıl sonrası olabilir. Daha erkenini yalnız güvenlik onaylayıcısı, en az 10
     karakterlik gerekçeyle verir (ör. eski görünümde güvenlik açığı). Gerekçe tüketicilere gösterilir.
   - Geri alınabilir. Her değişiklik denetim izine yazılır (`contract_deprecated`, `contract_undeprecated`).
   - Tek kişinin kararıdır, çünkü bir **duyurudur**: erişimi değiştirmez. Erişimi değiştiren her adım dört gözlü
     taleptir. Tarih geçince orkestratör hiçbir şeyi kesmez.
   - "Eskiyor" durumu katalog alımında korunur. Sihirbaz yeni bağlantıda eski sürümü listelemez; doğrulama uyarı verir.
5. **Öneri ve bildirim.**
   - Eski sürümdeki her etkin bağlantı için tek öneri üretilir (`contract_migration`):
     - geçiş başlamadıysa "yeni sürüme geçin" (eylem: geçişi başlat);
     - iki sürüm yan yanaysa "taşıma bitince eskisini kesin" (eylem: kesme talebi);
     - yeni sürüm talebi açıksa öneri yoktur, eylem zaten sürüyor.
   - **Önem:**
     - tarih yoksa ya da 60 günden uzaksa bilgi;
     - 60 gün ve altında uyarı;
     - 14 gün ve altında ya da geçtiyse kritik.
   - Önem parmak izine girer. Kapatılmış bir bilgi önerisi, tarih yaklaşınca uyarı olarak yeniden açılır.
   - Uyarı ve kritik öneri tüketici uygulamanın sahiplerine ve yöneticilere bildirilir (ADR-0014).
6. **Arayüz:**
   - **Sözleşme ekranında "Sürüm geçişi" bölümü:**
     - yeni sürüm ve farklar;
     - eski sürümde kalan bağlantılar, aşamaları ve sıradaki eylem;
     - kapanış tarihi formu.
   - **Yeni sürüm yoksa:** üretici sahibine "yeni sürüm yayımla" yönergesi ve DBA satırları gösterilir.
   - **Bağlantı ekranı:** şerit.
   - **Sihirbaz:** `?migrate=` ile taslağı doldurur ve eşleme notlarını gösterir.

## Seçilmeyen yollar

- **Aynı bağlantıyı değişiklik talebiyle v2'ye çevirmek.** Şema değişiklikte kilitli alandır. Tek adımlı geçiş tüketici
  sorgularını o anda bozar ve geri dönüşü yoktur.
- **Tarih gelince orkestratörün eski bağlantıyı kendisi kesmesi.** Orkestratör kendi başına erişim değiştirmez
  (ADR-0001, ADR-0009). Üretici şemayı kaldırırsa bağlantı zaten "sahipsiz" kritik öneri olur.
- **v1 rolünü de sürüm ekli yapmak** (`esm_share_grc_v1`). Kurulu bağlantıların rolünü değiştirmek demektir; geriye
  uyumsuzdur ve kendisi bir geçiş ister.
- **Yeniden adlandırmayı tahmin etmek** (benzer ad ya da tip). Yanlış eşleme sessizce yanlış veriyi taşır; seçim kişide
  kalır.
- **Ajana "gelecekteki bütün şemalarda" varsayılan yetki** (`ALTER DEFAULT PRIVILEGES … ON SCHEMAS`). Sahibin açtığı
  her şemayı kapsar, paylaşım dışındakiler de dahil; çok geniştir. Şema başına üç satırlık DBA işi kalır.
- **Kapanış tarihini dört gözlü yapmak.** Erişim değiştirmediği için gerekmez. Tüketiciye baskı yaratabilecek erken
  tarih ise zaten yalnız güvenlik onaylayıcısındadır.

## Sonuçlar

- **Geçiş kesintisizdir.** İki sürüm yan yana okunur. Eski rol, eski parola ve eski yerel şema yeni bağlantıdan
  etkilenmez. Eskisinin kesilmesi yenisine dokunmaz.
- **Sınırlar:**
  - **Sertifikalı bağlantı:** yeni sürümün rolü için kurum PKI'sinden yeni sertifika gerekir (CN = rol adı). Yardımcı
    bunu notta söyler.
  - **Bağlantı sınırı:** yan yana dönemde tüketici üreticide iki rolün sınırı kadar bağlantı açabilir.
  - **Yerel şema:** yan yana dönemde iki yerel şema vardır. Tüketici sorguları şema adını ayardan okumalıdır (G-F8);
    o zaman geçiş bir ayar değişikliği olur.
  - **Evren:** E-F9 gerekir. Evren aracı `schema` alanını bilmiyorsa v2 rolü v1 okuyucu grubuna girer, `share_v2`
    okunamaz. Yoklama düşer ve talep başarısız görünür; v1 etkilenmez, fazladan yetki oluşmaz.
- **Testler:**
  - `tests/test_migration.py`:
    - sürüm başına rol ve Evren kaydı;
    - eşleme, taslak, aşama ve önem;
    - kapanış tarihi kuralları: sahip, güvenlik onaylayıcısı, 90 gün, geçmiş tarih, geri alma, CSRF, denetim izi;
    - geçiş görünümleri, öneri ve bildirim;
    - taslakla açılan talebin doğrulamadan geçmesi.
  - `tests/test_e2e.py`, gerçek `postgres_fdw` ile:
    - genel üreticide v1 → v2 yan yana geçiş: ayrı rol ve sunucu, eski parola değişmedi, v2 rolüne v1'de yetki yok,
      v1 kesilince v2 sağlıklı;
    - Evren bağdaştırıcısında yan yana iki tüketici kaydı (sahte araç E-F9 varsayımıyla).
  - Tarayıcı testi kapanış tarihi verir, geçiş sihirbazını açar, mobilde taşmayı denetler.
