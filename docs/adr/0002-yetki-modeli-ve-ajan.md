# ADR-0002: Yetki modeli — orkestratör veritabanı yetkisi taşımaz; uygulama tarafında ajan

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Mimari (proje sahibinin "üst düzey güvenlik" ve "DBA gerekmesin" talepleriyle)

## Bağlam

FDW bağlantısı iki veritabanında ayrıcalıklı işlem ister: üreticide giriş rolü açmak ve yetki vermek, tüketicide yabancı
sunucu, kullanıcı eşlemesi ve yabancı tablo açmak. Her veritabanının yönetici parolasını tutan merkezi bir orkestratör
tek noktadan büyük risk olur: onu ele geçiren bütün uygulamaların verisine ulaşır. Öte yandan proje sahibi bu işlemlerin
DBA gerektirmeden yapılmasını istiyor.

Yalnız yetkiyi orkestratörden almak yetmez: uygulama tarafındaki bir araç orkestratörden gelen her şeyi sorgusuz uygularsa
orkestratör parola taşımadan **dolaylı süper kullanıcı** olur.

## Karar

1. **Orkestratör hiçbir uygulama veritabanına bağlanmaz.** İstenen durumu tutar, onaylatır, plan üretir ve izler.
2. **Her uygulama veritabanının yanında bir ajan çalışır** (`esm-agent`). Ajanı uygulamanın sahibi kurar ve işletir; yerel
   veritabanı bağlantısı ajanın sır dosyasındadır, orkestratöre hiç gitmez. Ajan orkestratöre yalnız dışarı doğru HTTPS ile
   bağlanır (çekme modeli); orkestratörün ajana gelen bir bağlantısı yoktur.
3. **Orkestratör SQL göndermez, yapılandırılmış niyet gönderir.** Plan, işlem türleri ve parametrelerinden oluşur
   (`ensure_login_role`, `grant_columns`, `ensure_foreign_table` …). SQL'i ajan, kendi şablonlarından ve
   `psycopg.sql.Identifier` ile üretir. Bilinmeyen işlem türü reddedilir.
4. **Ajan yerel değişmezleri her planda yeniden denetler** (orkestratör ne derse desin):
   - Üretici: rol adı yapılandırılan önekle başlar (`esm_share_`); yetki yalnız izinli paylaşım şemalarında ve yalnız
     `SELECT`; var olan bir rol ayrıcalıklıysa (süper kullanıcı, rol ya da veritabanı açabilen, çoğaltma, RLS atlayan) ya da
     başka bir role üyeyse dokunulmaz; bağlantı sınırı üst sınırı aşamaz.
   - Tüketici: yabancı sunucu adı önekle başlar (`esm_`); yabancı tablolar yalnız ajanın yönettiği şemalarda (şema
     açıklamasındaki işaretle) açılır; `SELECT` yalnız izinli uygulama rollerine verilir; FDW dışındaki nesnelere dokunulmaz.
5. **Plan imzalıdır.** Orkestratör planı Ed25519 anahtarıyla imzalar (anahtar dosyadan; repoya ve günlüğe girmez). Ajan
   açık anahtarı yapılandırmada sabitler; imzayı, hedef ajan kimliğini, son geçerlilik zamanını ve daha önce uygulanmadığını
   (yerel günlük) denetler. Ağ yolu ya da API ele geçirilse de imzasız plan uygulanmaz.
6. **Dört göz.** Talep eden kendi talebini onaylayamaz. Üretici uygulamanın sahibi onaylar; üretim ortamında ya da kişisel
   veri sınıfındaki sütunlarda güvenlik onaylayıcısı da onaylar (politika panelden değişir, gevşetilmesi de dört gözlüdür).
7. **İsteğe bağlı yerel onay.** Ajan `approval: manual` kipinde planı uygulamadan önce bekletir; uygulama sahibi
   `esm-agent approve <iş>` ile onaylar. Üretici tarafında kritik veritabanları için önerilir.
8. **Tek seferlik kurulum DBA işidir, sonrası değildir.** `postgres_fdw` eklentisi güvenilir (trusted) eklenti olmadığı için
   kurulması süper kullanıcı ister. Katılım analizi her veritabanı için bir kerelik kurulum betiğini üretir (eklenti, ajan
   rolü, en az yetkiler). Ajan rolü süper kullanıcı değildir:
   - Üreticide `CREATEROLE` (PostgreSQL 16'da yalnız kendi açtığı rolleri yönetebilir) ve paylaşım görünümlerinde
     `SELECT ... WITH GRANT OPTION`.
   - Tüketicide `USAGE ON FOREIGN DATA WRAPPER postgres_fdw` ve veritabanında `CREATE`.

## Gözden geçirilen seçenekler

- **Orkestratör her veritabanına yönetici rolüyle bağlanır:** en kolay, en riskli; tek noktadan bütün veriye erişim.
  Reddedildi.
- **Ajan orkestratörden gelen SQL'i çalıştırır:** imza olsa bile orkestratörün ele geçirilmesi her şeye yeter. Reddedildi;
  niyet + yerel şablon + yerel değişmez.
- **İtme modeli (orkestratör ajana bağlanır):** uygulama ağına gelen bağlantı açmak gerekir. Reddedildi; çekme modeli.

## Sonuçlar

- Orkestratör ele geçirilse bile saldırgan yalnız ajan değişmezlerinin izin verdiği işlemleri yaptırabilir: paylaşım
  şemalarında salt okunur rol açmak. Üretim üreticilerinde yerel onay kipi bunu da kapatır.
- Her uygulama için bir kez ajan kurulumu ve kurulum betiği gerekir (katılım analizi üretir).
- Ajan, katalog anlık görüntüsü ve sağlık ölçümü gönderir; iş verisi göndermez.
