# Durum

Son güncelleme: 2026-12-07 · Aşama: **temel tamam, test ortamında pilota hazır** (API, dört göz, ajan, uçtan uca uygulama,
arayüz, öneri ve katılım analizi, kurulum paketi, ayar yönetişimi, belirteç ve anahtar yaşam döngüsü, bildirimler,
sızmış parola denetimi, paylaşımlı deneme sınırı, KVKK ve denetim dışa aktarımı, sözleşme sürüm geçişi, SBOM, kullanım ölçümü, ajan mTLS seçeneği, veri sınıfı düşürmenin dört gözü, sahip kararının tabanı, canlıya hazırlık, geri yükleme sınaması, üretim kontrol listesi ve izleme). Bu dosya her çalışma oturumunun sonunda güncellenir. Sıradaki işler ve öneriler: [docs/YOL_HARITASI.md](docs/YOL_HARITASI.md) · Kurulum: [docs/KURULUM.md](docs/KURULUM.md).

## Hedef

ESM platformunun uygulamalar arası PostgreSQL FDW bağlantılarını kuran, onaylatan ve izleyen denetim düzlemi; DBA
gerektirmeyen, üst düzey güvenlik ve kullanıcı deneyimi (proje sahibinin 06.12.2026 talebi). 8–10 saatlik ilk çalışmanın
sonunda ana hatlar hazır, yol haritası ve kurulum belgesi yazılmış olacak.

## Kararlar (özet)

- Orkestratör veri paylaşımı denetim düzlemidir; veri taşımaz, iş verisi görmez (ADR-0001).
- Orkestratör hiçbir uygulama veritabanına bağlanmaz; uygulama tarafında ajan, imzalı yapılandırılmış niyet, yerel
  değişmezler, dört göz (ADR-0002).
- FDW kimlik doğrulama: SCRAM doğrulayıcı değişimi öntanımlı (sır orkestratörden geçmez, süper kullanıcı gerekmez);
  kurum sertifikası destekli ama tüketicide süper kullanıcı ister — PostgreSQL 16'da sınandı (ADR-0003).
- Sütun düzeyinde abonelik; yabancı tablolar katalogdan açık tanımla; sürüm kuralları ve sapma (ADR-0004).
- Python 3.12, FastAPI, psycopg 3, derlemesiz arayüz; Evren ile aynı yığın (ADR-0005).
- Ortamlar karışmaz; onay politikası (ADR-0006).
- Kimlik ve oturum (ADR-0007); ajan protokolü: çekme modeli, çekişte imzalanan iş, tek işlem, tekrar koruması (ADR-0008).
- Öneri motoru kural tabanlı ve kendisi hiçbir şeyi değiştirmez; sapma yalnız taze görüntüyle; sağlık yoklaması
  tüketici ajanında; etki ve katılım analizi (ADR-0009).
- Kurulum paketi: özetle sabit ve hash'li tek imaj, sırları üreten compose servisi, süper kullanıcı olmayan veritabanı
  rolü, sertleştirilmiş konteyner ve systemd birimleri (ADR-0010).
- Ayarlar dört gözle (ADR-0011); ajan belirteci süreli ve kendiliğinden yenilenir (ADR-0012); imza anahtarı kesintisiz
  yenilenir (ADR-0013).
- Bildirimler türetilir, yalnız başlık ve panel bağlantısı taşır; giden kutusu, e-posta, Teams/genel webhook (ADR-0014).
- Sızmış parola denetimi kurumun sıralı SHA-1 listesinde, dışarıya istek göndermeden (ADR-0015).
- Deneme sınırı PostgreSQL'de, bütün örneklerde ortak; parola değiştirme de sınırlı (ADR-0016).
- Denetim dışa aktarımı: KVKK kişisel veri envanteri, talep geçmişi, denetim izi; CSV, formül kaçışlı (ADR-0017).
- Sözleşme sürüm geçişi: yeni bağlantı eskisinin yanında (sürüm başına giriş rolü), sonra eskisinin kesilmesi; yardımcı
  salt okunur; kapanış tarihi en az 90 gün (ADR-0018).
- SBOM: kilitli bağımlılıklardan CycloneDX 1.5, CI yapıtı; imaj imzası ve kayıt defteri proje sahibinin kararı (ADR-0019).
- Kullanım ölçümü üreticide örneklemeyle: ajan giriş rolüne yalnız gözlemci üye olur, sorgu metni ve veri okunmaz;
  "okunmayan bağlantı" bilgi önerisi, karar tüketici sahibinde (ADR-0020).
- Ajan istemci sertifikası (mTLS) isteğe bağlı, belirtecin yanında: doğrulama ters vekilde, adın ajanla eşleşmesi
  orkestratörde; başlıklara yalnız güvenilen vekilden güvenilir; açmak/kapatmak dört gözlü (ADR-0021).
- Kişisel ya da kısıtlı sınıftan her düşüş öneri olarak bekler, eski sınıf geçerli kalır; güvenlik onaylayıcısı karar
  verir (ADR-0022). Sahip kararı verildiği andaki kaynak sınıfını taban olarak saklar; kaynak sıkılaşırsa karar kalkar
  (ADR-0023).
- Canlıya hazırlık: dört göz onay kuralının kendisiyle denenir (demo hesaplar sayılmaz); yedekten geri yükleme CI'da
  sınanır; üretim kontrol listesi durumdan türetilir (ADR-0024).
- İzleme: `check --json`, yeni ağ ucu yok; çıkış kodu hazırlığı, `status` işletimi söyler; arka plan işçisinin nabzı
  (ADR-0025).

## Yapılanlar

- **Adım 1 (2026-12-06): GRC denetimi, engel giderme, kararlar ve iskelet.**
  - GRC (`tedarik`): üretimde PostgreSQL 16; test takımı PostgreSQL 16'da 193 test yeşil. Engel: veritabanı yalnız iç ağda,
    FDW için Evren'e ulaşamıyordu. Giderildi (GRC K-038, dal `claude/fdw-hazirligi`): isteğe bağlı FDW ağı
    (`deploy/compose.fdw.yaml`, `fdw.env`). Bulgu: GRC uygulama rolü süper kullanıcı (GRC bilinen eksiklerinde).
  - Evren: `share_v1` sözleşmesi ve `share_consumers.py` incelendi (çalışma dalı `claude/cool-knuth-r3lw30`; `main` ilk
    aktarımda kalmış). Bulgu: Evren `docs/19` bölüm 4'teki sertifikalı kullanıcı eşlemesi süper kullanıcı ister.
  - PostgreSQL 16'da sınandı: `sslcert/sslkey` süper kullanıcıya özgü; CREATEROLE rolü SCRAM doğrulayıcısıyla giriş rolü
    açabiliyor; süper kullanıcısız tüketici parolalı eşleme + açık yabancı tablo açabiliyor; sütun düzeyinde yetki görünümde
    çalışıyor.
  - ADR-0001 … 0006, mimari belge, README, CLAUDE.md, hash ile kilitli bağımlılıklar, CI iş akışı.

- **Adım 2 (2026-12-06): alan çekirdeği ve veritabanı göçleri** (`src/esm_orchestrator/core`, `db/0001_core.sql`).
  - İşlem sözlüğü (`ops`): orkestratör ile ajanın ortak sözleşmesi; bilinmeyen işlem/alan, ayrılmış şema/rol, yerleşik
    olmayan tip, `esm_` öneki olmayan sunucu reddedilir.
  - SQL üretimi (`sqlgen`): panel önizlemesi ve ajanın çalıştırdığı SQL aynı işlevden; var olan nesnede yalnız fark (ALTER);
    sır yerine yer tutucu; `DROP … CASCADE` yok.
  - Plan (`plan`): yeni bağlantı, değişiklik (önce ekle, sonra kaldır: geçişte kesinti yok), kesme (önce üretici),
    kimlik yenileme; genel üretici ve Evren bağdaştırıcısı.
  - Doğrulama, dört göz, veri sınıfı tahmini, katalog farkı ve sapma, SCRAM doğrulayıcısı, Ed25519 imza, sade Türkçe
    açıklamalar.
  - `orc` şeması: 22 tablo; denetim izi ve onaylar yalnız eklenir (tetikleyici). Göç çalıştırıcı danışma kilidi ve özet
    denetimiyle.
  - Testler: 117 (birim + PostgreSQL 16). Uçtan uca sınama: üretilen SQL gerçek `postgres_fdw` üzerinde süper kullanıcı
    olmayan ajan rolüyle çalıştı; seçilmeyen sütun okunamıyor (elle açılan yabancı tabloda bile üretici reddediyor);
    eşleme parolası okuyucu role görünmüyor; kesmede okuma anında duruyor; tüketicinin kendi görünümü varken sunucu
    silinmiyor.

- **Adım 3 (2026-12-06): API, kimlik, yetki, dört göz, denetim izi** (`api/`, `services/`, `security/`, `audit.py`,
  `cli.py`, `db/0002_kimlik_ve_talep.sql`).
  - Panel API'si: oturum, kullanıcılar, uygulamalar ve ortam örnekleri, sözleşmeler ve veri sınıfı, bağlantılar,
    talepler (önizleme → gönderme → karar → geri çekme), onay kutusu, politika, denetim izi ve zincir doğrulaması.
  - Kimlik ve oturum (ADR-0007): scrypt, hesap kilidi, IP başına sınır, `__Host-` çerez, üç katmanlı CSRF, ilk girişte
    parola değişimi, güvenlik başlıkları (CSP), gövde sınırı, iç ayrıntısız hata.
  - Dört göz (ADR-0006 eki): talep eden onaylayamaz; bir kişi sahip olduğu sıfatlarla tek kararda onaylar;
    `distinct_approvers` ile her sıfat ayrı kişiden. Talep anında plan, açıklama ve gereksinim donar.
  - **Demo onaylayıcı**: `esm-orchestrator demo-account --out DOSYA` → `demo.onayci` (güvenlik onaylayıcısı + bütün
    uygulamaların sahibi, demo işaretli; üretimde `ORC_ALLOW_DEMO=1` olmadan giremez, panel uyarır).
  - Komut satırı: `migrate`, `check` (hazırlık denetimi), `user create`, `demo-account`, `catalog import`,
    `audit verify`, `serve`. Parola ekrana yazılmaz.
  - Tehdit modeli ilk sürüm: `docs/02-guvenlik.md`.
  - Testler: 145 (24'ü PostgreSQL). Canlı duman testi: sunucu açıldı, giriş, CSP, günlükte kullanıcı/parola yok.

- **Adım 4 (2026-12-06): ajan ve uçtan uca uygulama** (`src/esm_agent/`, `services/agents.py`, `services/dispatch.py`,
  `api/agent_routes.py`, `db/0003_ajan.sql`; ADR-0008).
  - Ajan: ayar (sırlar 0600 dosyalardan, orkestratör anahtarı sabit), imza/süre/hedef/ortam denetimi, tekrar koruması
    (SQLite 0600), yerel değişmezler, genel üretici, Evren bağdaştırıcısı (ayrı dosya + Evren aracı, hata olursa geri
    alma), tüketici, katalog anlık görüntüsü (yalnız meta veri), hata sınıflandırma, döngü ve komut satırı
    (`run`, `once`, `check`, `snapshot`, `bootstrap-sql`).
  - Orkestratör: ajan kaydı (belirteç bir kez), dağıtıcı (aşama sırası, çekişte doldurma ve imza, sonuç, yeniden deneme,
    bağlantı durumu kuralları), ajan bağlanınca bekleyen onaylı talebin kendiliğinden başlaması.
  - **Uçtan uca (gerçek `postgres_fdw`, üç veritabanı, süper kullanıcı olmayan ajanlar)**: ITSM ← GRC genel üretici
    yolunda kurulum → okuma → değişiklik (sütun ekle/çıkar, kesintisiz) → kimlik yenileme → kesme; GRC ← Evren
    bağdaştırıcı yolu (sahte Evren aracıyla); bozulmuş imza güvenle durur ve yeniden deneme başarır; iptal edilen
    belirteç, yanlış ajan ayarı ve geçerli imzalı ama kural dışı iş reddedilir; parola orkestratör veritabanının hiçbir
    satırında yok; kesmede açık FDW bağlantısı bile bir sonraki sorguda okuyamıyor.
  - Testlerin bulduğu ve düzeltilen iki gerçek hata: süper kullanıcı olmayan ajan `ALTER ROLE … NOSUPERUSER` yazamıyor;
    kullanıcı eşlemesinin seçeneklerini sunucu sahibi ajan da göremediği için eşleme fark yerine aynı işlemde yeniden
    açılıyor. Yalnız tüketici ajanının katalogu üreticinin sözleşmelerini emekliye ayırmıyor.
  - Dış değişiklik notları: G-F7 (GRC üretici kurulumu), E-F7 (Evren aracında iki dosya), E-F8 (rolün okuyucu grubundan
    yetki alması).
  - Testler: 163 (ajan birim 14, uçtan uca 4).

- **Adım 5–6 (2026-12-06): arayüz, öneri motoru, sapma, etki ve katılım analizi** (`web/`, `services/insights.py`,
  `services/onboarding.py`, `api/insight_routes.py`, `tools/`; ADR-0009).
  - Arayüz (derlemesiz, Türkçe, klavye ve mobil uyumlu): genel bakış, onay kutusu, bağlantılar ve ayrıntı (sağlık,
    sapma, yoklamalar), 5 adımlı bağlantı sihirbazı (sade özet + SQL önizleme + gerekecek onaylar), öneriler, katalog ve
    sözleşme (veri sınıfı, kullanım, "kaldırırsam ne olur?"), uygulamalar ve ortam örnekleri (ajan kaydı: belirteç bir
    kez), talepler ve ayrıntı (onay/ret/geri çekme/yeniden deneme, zaman çizelgesi), ajanlar, katılım analizi, denetim
    izi (zincir doğrulama), yönetim (kullanıcılar, tek seferlik parola, politika görünümü), parola değiştirme.
  - Öneri motoru: yeni sütun/görünüm, kırıcı değişiklik, sahipsiz bağlantı, sapma, parola yaşı, sağlık, ajan
    yok/çevrimdışı/süper kullanıcı, TLS, başarısız/ajan bekleyen talep, veri sınıfı tahmini, kullanılmayan sözleşme, demo
    hesabı. Parmak izli; kapatılan kapalı kalır, düzelen kendiliğinden çözülür.
  - Düzenli sağlık yoklaması (tüketici ajanı, satır göndermeden), sağlık değişimi denetim izinde.
  - Katılım analizi: "kimin işi" ve "ne yapılmalı" ile madde madde hazırlık, engeller, "Ben olsam", kurulum betikleri,
    ajan ayarı, `pg_hba`, güvenlik duvarı; ajan katalog gönderdiyse gerçek durum.
  - Yerel geliştirme sunucusu (`python -m esm_orchestrator.tools.dev`, `ORC_DEV_PG`) ve sentetik tohum (Evren, GRC,
    ITSM; yönetici + demo onaycı).
  - Testlerin bulduğu ve düzeltilen hatalar: sapmanın bağlantıdan önceki (eski) üretici görüntüsüyle ölçülüp yanlış
    "rol yok" alarmı vermesi (artık yalnız taze görüntü; ajan iş sonrası katalogu hemen gönderir); kırıcı sözleşme
    değişikliğinin tüketici görüntüsü yokken gözden kaçması; ilk açılışta yersiz "oturum sona erdi" bildirimi; ortam
    adı olmayan yinelenen öneriler.
  - Testler: 173 (arayüz statik denetim 2, gerçek tarayıcı 1 [Playwright: giriş, klavye, bütün ekranlar, etki analizi,
    sihirbaz → talep, demo onaycıyla onay, katılım, 375 px'te taşma yok], öneri/etki/katılım API 7; uçtan uca
    senaryoya yoklama, elle bozulan yetki → kritik öneri + sapma + denetim izi → düzelince çözülme eklendi).

- **Adım 7–9 (2026-12-06): gerçek sözleşmeli tohum, güvenlik sıkılaştırma, kurulum paketi, kurulum belgesi ve yol
  haritası** (`tools/contracts.py`, `deploy/`, `docs/KURULUM.md`, `docs/YOL_HARITASI.md`; ADR-0010).
  - Tohum: Evren `share_v1` sözleşmesi Evren göç 0107'den birebir alındı (yalnız okundu, Evren commit 6ed3a46):
    8 görünüm, `ci` 51 sütun, gerçek tipler. GRC için önerilen `grc_share_v1` (G-F6): risk, kontrol, istisna,
    tedarikçi özeti; vergi kimliği ve iletişim bilgisi yok.
  - Güvenlik:
    - ajan HTTP katmanı yalnız https (yerel deneme dışında); yönlendirme, `file:` ve şüpheli yol reddediliyor,
    - bandit `-ll -ii` bulguları gerçekten giderildi (parametreli sorgular; doğrulama `assert` yerine hata),
    - statik dosyalarda `no-cache`,
    - gitleaks bütün geçmişte temiz ve CI'da çalışıyor,
    - pip-audit temiz,
    - CI artık hiçbir paketi kilitsiz kurmuyor (derleme ve güvenlik araçları da hash'li).
  - Hazırlık denetimi (`check`) genişledi: imza anahtarı ve izinleri, veritabanı TLS'i, süper kullanıcı rolü, denetim
    zinciri, demo uyarısı. İmza anahtarı üretimde 0600 değilse sunucu açılmıyor.
  - Kurulum paketi gerçek Docker'da denendi:
    - `docker compose up --wait` boş birimlerle açıldı; sırlar üretildi; süper kullanıcı olmayan `orc` rolü oluştu,
    - göç ve imza anahtarı tamam; sağlık 200,
    - orkestratör veritabanı parolasını okuyamıyor,
    - yeniden açılışta anahtar ve sırlar korunuyor,
    - vekil başlıklarına yalnız geçitten güveniliyor,
    - `check` yöneticisiz kurulumda 1, yönetici açıldıktan sonra 0 dönüyor.
  - Ajan paketi: sertleştirilmiş `esm-agent@.service`, örnek ayar (yüklenebilirliği testli), Evren bağdaştırıcısı
    örneği Evren'in gerçek `share-consumers` komutuyla. Docker'sız kurum için `esm-orchestrator.service`.
  - Belgeler: `docs/KURULUM.md` (kimin işi tablosu, pilot ve kurumsal kurulum, katılım, DBA'nın tek seferlik işi,
    ajan, ağ, ilk bağlantılar, işletim, sorun giderme) ve `docs/YOL_HARITASI.md` (nerede duruyoruz, canlıya giden yol,
    yapılacaklar, "Ben olsam"). Tehdit modeline dağıtım ve tedarik zinciri bölümü eklendi.
  - Testler: 193 (tohum 4, kurulum paketi 15, ajan HTTP katmanı 1).
- **Adım 10 (06–07.12.2026): canlıdan önceki yönetişim ve anahtar yaşam döngüsü.**
  - Tarayıcı testi CI'da: Node 22 + Playwright 1.63.0 `tests/ui/package-lock.json` bütünlük özetiyle kilitli;
    `npm ci --ignore-scripts`; CI'da `ORC_REQUIRE_BROWSER=1` (tarayıcı yoksa test atlanmaz, düşer); güvenlik işinde
    `npm audit`.
  - Ayarlar dört gözle (ADR-0011): onay politikası, öneri eşikleri ve ajan belirteci süresi.
    - Yönetici önerir; başka bir yönetici ya da güvenlik onaylayıcısı karar verir.
    - Gevşetmeyi yalnız güvenlik onaylayıcısı onaylar.
    - Öneren karar veremez; bu, veritabanı kısıtıyla da korunur.
    - Ayar arada değiştiyse öneri "eskidi" olur, uygulanmaz.
    - Yönetim ekranında form, onay kutusunda "Ayar değişiklikleri".
  - Ajan belirteci süreli (öntanımlı 90 gün) ve kendiliğinden yenilenir (ADR-0012).
    - Ajan son üçte birde yeni belirteç ister ve önce durum dosyasına yazar; yeni belirteç ilk kullanımda asıl olur,
      eskisi o anda ölür.
    - Yarıda kalan yenileme ajanı kilitlemez.
    - Süresi dolan belirteç reddedilir.
    - Ajanlar ekranında kalan gün; "Ajan belirteci" önerisi (uyarı / kritik).
  - İmza anahtarı kesintisiz yenilenir (ADR-0013).
    - Mevcut anahtarla imzalı güven bildirimi sıradaki anahtarı duyurur.
    - Ajanlar alır ve bildirir; anahtar değişir, eskisi kalıcı olarak emekliye ayrılır.
    - Ajan sunucusunda iş yok.
    - Yönetim → İmza anahtarı ve `check` ilerleyişi gösterir.
    - Compose'ta yalnız `.env` ile yapılır; gerçek Docker'da duyuru → değişim → temizlik ve tutarsız ayarda açılmama
      denendi.
  - Testler: 212 (ayar yönetişimi 4, belirteç 7, anahtar yenileme 8; tarayıcı testinde ajan kaydı, ayar önerisi →
    başka kişinin onayı ve imza anahtarı bölümü). Güvenlik taramaları temiz (bandit, pip-audit, npm audit, gitleaks).
  - **CI düzeltmesi (dürüst not):** CI'daki test işi Adım 2'den beri kırmızıydı ve ben yalnız yerel sonuca bakıyordum.
    - Neden kodda değil, test ortamındaydı: CI'daki PostgreSQL servis konteynerinde TLS kapalıydı, gerçek FDW
      testleri ise `sslmode=require` ile bağlanıyor.
    - Yerelde aynı konteyneri kurunca ikinci fark çıktı: resmî imaj `127.0.0.1`'e `trust` veriyor, `postgres_fdw` ise
      süper kullanıcı olmayan rolden parola ister.
    - CI artık PostgreSQL 16'yı kurulum paketiyle aynı özetle, TLS açık ve TCP'de `scram-sha-256` ile başlatıyor.
      Testler gevşetilmedi; FDW'nin TLS ve SCRAM ile kurulması CI'da da sınanıyor.
    - Aynı koşulda yerelde 212/212 geçti. Güvenlik ve imaj işleri baştan beri yeşildi.
- **Adım 11 (07.12.2026): bildirimler ve sızmış parola denetimi.**
  - Bildirimler (ADR-0014).
    - Kime ne: kararını bekleyen talep ve ayar değişikliği (talep eden ve öneren almaz); kritik öneri, başarısız
      talep ve ajan belirteci uyarısı (yöneticilere ve uygulama sahiplerine); imza anahtarı yenilemesinde sıradaki
      adımın zamanı (yöneticilere).
    - Konu kapanınca bildirim kendiliğinden kapanır; aynı konu için ikinci bildirim ve ikinci e-posta yok.
    - Bildirim yalnız kısa başlık (tür, talep numarası, uygulama ve ortam adı) ve panel bağlantısı taşır; gerekçe,
      şema, sütun, sır ve iş verisi taşımaz (testte aranıyor).
    - Kanallar: panel kutusu (başlıkta **Bildirimler**, sayaçlı), e-posta (SMTP, STARTTLS zorunlu, parola dosyadan),
      Teams iş akışı (Adaptive Card) ya da genel JSON webhook (isteğe bağlı HMAC imza; adres dosyadan, yönlendirme
      izlenmez).
    - Giden kutusu: aynı işlemde yazılır, `SKIP LOCKED` kiralamayla gönderilir, 1–64 dk arayla 8 deneme, sonra
      "gönderilemedi"; konusu kapanan ileti gönderilmez; hata kaydı yalnız durum kodu.
    - Sunucu içinde arka plan işçisi (30 sn; öneri motorunu da yeniler) ya da `esm-orchestrator notify run`.
    - Kişi e-postayı kapatabilir; adresi yalnız yönetici değiştirir; denetim izine adres yazılmaz.
    - Yönetim → Bildirim kanalları: sırsız kanal özeti, sayılar, son hatalar, deneme bildirimi (sonuç hemen).
  - Sızmış parola denetimi (ADR-0015, ASVS 2.1.7): kurumun sıralı SHA-1 listesinde ikili arama (40 GB'da ~35 konum),
    dışarıya istek yok. Yeni parolada ret (liste okunamazsa kapalı başarısızlık), girişte zorunlu değişim ve denetim
    izi; bozuk/sırasız liste sunucuyu açtırmaz; liste yoksa `check` uyarır.
  - Kurulum: compose'ta `deploy/kurum/` dizini (salt okunur bağlanır; depoya girmez), `.env`'de yalnız dosya adları;
    KURULUM.md §10 (yeni bölüm), ağ tablosu ve sorun giderme satırları. Kanal adresleri örnektir; gerçek adres yazılmadı.
  - Testler: 243 (sızmış parola 9, kanallar 13 — gerçek yerel HTTPS ve SMTP sunucusuyla —, bildirim akışı 9;
    tarayıcı testinde demo onaycı bildirimi görüp talebi açıyor). Güvenlik taramaları temiz.
- **Adım 12 (07.12.2026): paylaşımlı deneme sınırı, denetim dışa aktarımı, CI bakımı.**
  - Paylaşımlı deneme sınırı (ADR-0016, ASVS 2.2.1).
    - Giriş sınırı süreç belleğinden PostgreSQL'e taşındı: anahtar başına tek satırlık kova (GCRA), karar tek SQL
      deyiminde; iki örnek aynı hakkı iki kez kullanamaz, yeniden başlatmada sıfırlanmaz. 429 + `Retry-After`.
    - Anahtar istemci ağı: IPv4 adresi, IPv6'da /64. `ORC_LOGIN_ATTEMPTS_PER_IP` ve `ORC_LOGIN_WINDOW_SECONDS` artık
      ortam değişkeniyle ayarlanır.
    - Yeni: parola değiştirmede "şu anki parola" denemesi kullanıcı başına sınırlı (çalınmış oturumla hesabı kalıcı
      ele geçirmeye karşı); hatalı deneme denetim izinde.
    - Hakkı dolmuş satırları arka plan işçisi siler.
    - **İtiraz (planı değiştirdim):** plandaki "kullanıcı + adres" anahtarını eklemedim. Hesap kilidi aynı eşikle bu işi
      zaten görüyor, veritabanında ve örnekler arasında ortak. Kilitleme saldırısı (hesabı tekrar tekrar kilitlemek)
      bilinen sınır olarak yazıldı; asıl çözüm OIDC ve çok etkenli doğrulama.
  - Denetim dışa aktarımı (ADR-0017). **Denetim izi → Dışa aktar (CSV)**:
    - Kişisel veri envanteri: bugün açık bağlantılarda kim, hangi kişisel sütunu, hangi amaçla, kimin onayıyla (sıfat,
      demo işareti), ne zamandan beri okuyor. Abonelikten sonra kısıtlıya alınan sütun işaretli.
    - Talep ve onay geçmişi; denetim izi (özet zinciriyle). Tarih aralığı isteğe bağlı; rapor başına 50.000 satır.
    - Yetki: yönetici, denetçi, güvenlik onaylayıcısı. `POST` + CSRF; her dışa aktarma denetim izinde.
    - CSV: UTF-8 BOM, `;` ayraç, her hücre tırnaklı (Türkçe Excel'de doğrudan açılır). Formül enjeksiyonuna karşı
      `=`, `+`, `-`, `@`, sekme, satır başıyla başlayan hücre kaçışlanır. Sır ve iş verisi yok (testte aranıyor).
  - CI bakımı:
    - `actions/checkout` v7.0.1 ve `actions/setup-python` v7.1.0 (Node 24) commit özetiyle sabitlendi; Node 20 uyarısı
      gider. Özetler `git ls-remote` ile alındı, `action.yml`'de `node24` doğrulandı.
    - checkout'ta `persist-credentials: false`: git kimliği diskte kalmaz.
    - Bütün eylemlerin özetle sabit olduğunu bir test denetliyor.
  - Testler: 251 (deneme sınırı 4 — iki ayrı uygulama örneği ve iki havuzdan eşzamanlı 40 deneme —, dışa aktarma 3,
    iş akışı 1; tarayıcı testinde talep geçmişi CSV olarak indirilip içeriği denetleniyor). Güvenlik taramaları temiz.
- **Adım 13 (07.12.2026): sözleşme sürüm geçiş yardımcısı, SBOM.**
  - **İtiraz / hata düzeltmesi:** önce plan ve ajan tarafında sürüm değişiminin nasıl uygulandığını koddan doğruladım.
    Yabancı sunucu sürüm taşıyordu (`esm_grc_v2`), ama üreticideki giriş rolü yalnız tüketici başınaydı
    (`esm_share_itsm`; Evren'de tek kayıt `grc`). v2'ye yeni bağlantı açmak rolün parolasını değiştirip **v1'i
    koparırdı**; v1'i kesmek **v2'yi de kapatırdı**. Henüz hiçbir yerde v2 olmadığı için canlı etkisi yok. Düzeltme:
    v2 ve sonrasında giriş rolü ve Evren tüketici kaydı sürüm ekli (`esm_share_itsm_v2`, `grc_v2` + `schema`); v1
    adları değişmedi (geriye uyum). Evren aracı için E-F9 yazıldı.
  - Geçiş yardımcısı (ADR-0018), salt okunur:
    - Eski sürüme bağlı etkin bağlantılar ve aşamaları (başlamadı, talep açık, iki sürüm yan yana).
    - Sütun eşlemesi: aynı ad ve tip taşınır; tipi değişen taşınır ve işaretlenir; kaldırılan, kısıtlı ve kişisel veriye
      yükselen işaretlenir; yeniden adlandırma tahmin edilmez.
    - Bağlantı başına "yeni bağlantı" taslağı (`?migrate=` ile sihirbaz dolu açılır): amaç, roller, kapsam eskisinden;
      yerel şema `grc_v2`. Talep yine dört gözlüdür.
    - Eski sürümün kapanış tarihi: üretici sahibi en az 90 gün; daha erkeni yalnız güvenlik onaylayıcısı, gerekçeyle.
      Geri alınabilir; denetim izinde. Tarih erişim değiştirmez; orkestratör hiçbir şeyi kendisi kesmez.
    - Öneri (`contract_migration`): "yeni sürüme geçin" ya da "iki sürüm yan yana, eskisini kesin"; 60 gün kala uyarı,
      14 gün kala kritik; uyarı ve kritik tüketici sahiplerine bildirilir.
    - Genel üreticide yeni şema için DBA'nın bir kez çalıştıracağı üç satır panelde ve
      `esm-agent bootstrap-sql share-schema` ile.
    - Bu hangi uygulamanın işi? Sorguları tüketici taşır (G-F8: yerel şema adı ayardan okunsun); şemayı üretici
      kaldırır; orkestratör yolu gösterir.
  - SBOM (ADR-0019): `tools/sbom.py` (yalnız standart kitaplık) hash'li kilit dosyalarından ve Dockerfile'dan CycloneDX
    1.5 üretir: çalışma zamanı paketleri (purl, SHA-256), derleme araçları, taban imaj özeti, bağımlılık ağacı.
    Yeniden üretilebilir. CI `security` işinde `sbom-cyclonedx` yapıtı (90 gün; `upload-artifact` v7.0.2 özetle sabit).
    CycloneDX 1.5 katı şema doğrulayıcısıyla geliştirmede denetlendi. İmaj imzası (cosign), kayıt defteri ve imaj
    düzeyinde SBOM dışarıya yayım ya da yeni altyapı olduğu için yapılmadı; proje sahibinin kararı olarak yazıldı.
  - Testler: 264, atlanan yok (sürüm geçişi 8 — PostgreSQL'de kapanış kuralları, görünümler, öneri ve bildirim —, gerçek
    `postgres_fdw` ile yan yana v1 → v2 geçişi: genel üretici ve Evren; SBOM 4; tarayıcı testinde kapanış tarihi ve
    geçiş sihirbazı). Güvenlik taramaları temiz.
- **Adım 14 (07.12.2026): kullanım ölçümü.**
  - **Önce doğrulama (gerçek `postgres_fdw`, PostgreSQL 16):** tüketicide yabancı tablo okumaları `pg_stat_*`
    sayaçlarına düşmüyor, yani tüketicide ölçüm mümkün değil. Üreticide paylaşım rolünün FDW oturumu
    `pg_stat_activity`'de görünüyor ve `query_start` son okumayı veriyor (boşta beklerken korunuyor). Ama ayrıcalıksız
    ajan zamanları göremiyor. `pg_read_all_stats` kümedeki bütün sorgu metinlerini açacağı için seçilmedi; ajanın giriş
    rolüne `INHERIT TRUE, SET FALSE` üyeliği yetiyor. Ajanın yoklaması `postgres_fdw.application_name` ile ayıklanıyor
    (15+).
  - Ajan (`esm_agent/usage.py`): `usage_seconds` (60) aralıkla rol başına görünürlük, oturum sayısı ve son okuma;
    durum dosyasında birikir. Kesintisiz gözlem başlangıcı da tutulur; 6 saatten uzun boşlukta ya da görünürlük
    kaybında yeniden başlar. Katalogla gider.
  - `share_role` şablonu ajanı role gözlemci üye yapar; yeni işlem türü yok. Eski rollerde ilk kimlik yenilemesinde
    gelir. Evren'de E-F10.
  - Orkestratör: `orc.subscription_usage` (göç 0008), son okuma yalnız ileri. Bağlantı ekranında "Son okuma"
    (tarih, görülmedi, ölçülmüyor, güncel değil).
  - "Okunmayan bağlantı" önerisi (bilgi; eşik 30 gün, panelden dört gözle). Kesintisiz, görünür ve güncel ölçüm ister;
    açık talep ya da sürüm geçişinin kesme önerisi varken çıkmaz.
  - Bu hangi uygulamanın işi? Ölçüm ajanın, karar tüketici sahibinin; orkestratör kendisi kesmez.
  - `httpx2` geçişi ertelendi: uyarı yalnız kullanımdan kaldırma, paket yalnız geliştirmede. Yeni adlı paketin yayın
    tanıklığı buradan doğrulanamadı. Koşulu YOL_HARITASI "Sonra" 5'te.
  - Testler: 272, atlanan yok. Yeni testler: kullanım 7; gerçek `postgres_fdw` ile ölçüm (yoklama ayıklama, oturum
    kapanınca korunma, veri ve sorgu metni sızmaması, eski rolde yenilemeyle açılma, Evren'de E-F10 yokken
    "ölçülmüyor"); tarayıcıda son okuma.
- **Adım 15 (07.12.2026): ajan mTLS seçeneği ve geçişte son okuma.**
  - **İtiraz (ADR-0021):** mTLS, ajan sunucusu ele geçerse korumaz: anahtar belirteçle aynı sunucuda durur. Kazanç
    şurada: belirtecin sunucu dışına sızmasına karşı ikinci etken, ajan uçlarının sertifikasız bağlantıya TLS'te
    kapanması ve kurum politikası. Bu yüzden seçenek isteğe bağlı ve öntanımlı kapalı. Kurum PKI'si yoksa önerilmiyor.
  - **Mimari doğrulandı:** TLS nginx'te sonlanıyor (KURULUM §2); orkestratör düz HTTP. Sertifikayı vekil doğrular (ajan
    CA'sı, CRL) ve iki başlıkla iletir. Orkestratör tek CN'in `esm-agent.<uygulama>.<ortam>` olduğuna bakar.
  - Parmak izi kaydı yok: ad yenilemede değişmez, iptal CRL ile.
  - **Başlık sahteciliği:**
    - Vekil başlıkları her dinleyicide ezer (panel dinleyicisinde `NONE`).
    - Orkestratör, güvenilen vekil dışından gelen istekte başlıkları siler. Bunun için `serve` uygulamayı
      `api/proxy.py` ile sarar; uvicorn'un vekil ara katmanı adresi değiştirmeden önce süzgeç çalışır.
  - **Ayar `agent_mtls` (dört göz):** "eşleşmeli" (geçiş dönemi) ve "zorunlu". Ajan başına ayar reddedildi; hazırlık
    Ajanlar ekranında "N / M ajan sertifikayla bağlanıyor" satırıyla görünür. Ret ayrı bağlantıyla kaydedilir, denetim
    izine düşer.
  - **Ajan tarafı:**
    - `client_cert_file` ve `client_key_file` (anahtar 0600);
    - `esm-agent check` sertifikanın adını, bitişini ve orkestratörün nasıl gördüğünü gösterir; "sunuluyor ama
      ulaşmıyor" tanısı yapar;
    - bitiş önerisi `agent_cert`.
  - **Geçiş ekranı:** eski sürüm bağlantıları tablosunda "Son okuma". Yan yana aşamada eskisi ve yenisi birlikte
    gösterilir. Yenisi okunuyor, eskisi en az bir haftadır okunmuyorsa "Taşınmış görünüyor" işareti çıkar (yalnız yol
    gösterir).
  - **Bu hangi uygulamanın işi?**
    - Sertifika dağıtımı, yenileme ve CRL: kurum PKI'si.
    - Doğrulama: ters vekil.
    - Orkestratör: yalnız eşleşme ve kayıt.
  - **Testler:** 319, atlanan yok.
    - Yeni: sertifika birim ve PostgreSQL testleri 41.
    - Gerçek TLS ile 5 test: yerel CA'lar, nginx ve uvicorn; üç kip, sahte CA, CRL, başlık sahteciliği, vekil dışından
      gelen başlık.
    - Geçişte son okuma; tarayıcıda Ajanlar ekranının sertifika sütunu.
  - CI'a nginx eklendi (`ORC_REQUIRE_NGINX=1`). Yalnız test aracıdır, ürün imajına girmez.
- **Adım 16 (07.12.2026): veri sınıfı düşürmenin dört gözü (ADR-0022).**
  - **İtiraz, kapsam genişletildi:** yalnız panelden düşürmeyi onaya bağlamak açığı kapatmazdı. Sınıf dört yoldan
    düşebiliyordu ve öbür üçü sessizdi:
    - panel;
    - üreticinin beyanı (E-F6);
    - tahmin (açıklama değişir);
    - yeni sürüm şeması (`share_v2` sıfırdan tahminle başlar).
  - **Karar: sınıf mandalı.**
    - Kişisel ya da kısıtlı sınıftan her düşüş, kaynağı ne olursa olsun, öneri olarak bekler. Sözleşmede eski sınıf
      kalır; bu yüzden etkilenen bağlantılar, yeni talepler, öneriler ve KVKK envanteri eski sınıfla değerlendirilir.
    - Kararı güvenlik onaylayıcısı verir, öneren veremez. Veritabanı kısıtı da bunu korur.
    - Sıkılaştırma ve iç → genel hemen uygulanır. İç ile genel arasında kural farkı yok; onaya bağlamak boş iş olurdu.
  - **Ayrıntılar:**
    - Panelden düşürme en az 10 karakter gerekçe ister. Ret de gerekçe ister.
    - Öneren "Geri çek" ile öneriyi kaldırabilir.
    - Onay anında sınıf değişmişse ya da sütun doğrudan sıkılaştırılmışsa öneri "eskidi" olur.
    - Kaynak eski sınıfa dönerse katalog önerisi eskir. Reddedilen beyan aynı kaldıkça yeniden açılmaz.
    - Onaylanan sahip kararı kalıcıdır (`column_class`).
  - **Görünürlük:**
    - sözleşme ekranında sütun altında bekleyen ya da reddedilen düşürme;
    - onay kutusunda "Veri sınıfı düşürmeleri";
    - güvenlik onaylayıcılarına bildirim (başlıkta sütun adı yok);
    - denetim izinde `class_change_*`;
    - KVKK envanterinde "düşürme önerisi: → İç (güvenlik onayı bekliyor)".
  - **Bulgu:** GRC paylaşımının kişi sütunları (`owner`, `approver`: risk, kontrol, istisna sahibi) tahminde "iç"
    çıkıyordu. Tahmin düzeltildi; kaynağında beyan için G-F9 yazıldı.
  - **Bu hangi uygulamanın işi?**
    - Sınıfın kaynağı üretici uygulamadır: Evren E-F6, GRC G-F9. Bunlara orkestratör tarafında ek iş gerekmez.
    - Orkestratörün işi yalnız düşürme kararının dört gözüdür.
  - **Testler:** 331, atlanan yok.
    - Yeni PostgreSQL testleri 7: panel, sıkılaştırma, geri çekme, eskime, üretici beyanı mandalı, tahmin, yeni sürüm
      tabanı, servis korumaları.
    - Birim testleri: `needs_approval`, `hold_downgrades`, GRC kişi sütunları.
    - KVKK envanterinde bekleyen düşürme.
    - Tarayıcı: sahip düşürür (kısa gerekçe reddedilir, eski sınıf kalır, öneren karar bağlantısı görmez); demo onaycı
      onay kutusundan onaylar, sütun İç olur.
- **Adım 17 (07.12.2026): sahip kararının tabanı (ADR-0023) ve gezilebilir tanıtım sürümü.**
  - **Açık:** ADR-0022'nin yazdığı sınırdı. Sahip bir sütunu "iç" yaptıktan sonra üretici aynı sütunu "kişisel" beyan
    ederse sahip kararı kazanıyordu. Kişisel veri güvenlik onayı ve amaç olmadan paylaşılır, KVKK envanterine girmezdi.
  - **İtiraz:** iki kolay çözüm de yanlıştı.
    - "Sahip kararı ile kaynaktan sıkı olanı geçerli" onaylı düşürmeleri boşa çıkarırdı: tutucu tahmin (ör.
      `phone_model` kişisel) her katalogda sütunu yeniden sıkılaştırırdı.
    - Ayrı bir "kaynağa dön" düğmesi ekranı zorlaştırırdı ve sahip basmazsa açık kalırdı.
  - **Karar: taban.**
    - Sahip kararı, verildiği andaki kaynak sınıfını saklar (`column_class.basis`, `0011` göçü).
    - Kaynak tabandan farklı ve karardan sıkı bir sınıf bildirirse sıkılaştırma hemen uygulanır ve karar silinir.
      Denetim izine `classification_override_superseded` düşer; sütunun açıklamasında yazar.
    - Kaynak aynı kaldıkça ya da düştükçe sahip kararı geçerlidir. Taban yoksa (eski karar) bugünkü kaynak taban olur.
  - **Kaynağa dönüş ayrı düğme değil:** sözleşme listesinde kaynağın sınıfı "(kaynak)" diye işaretli, altında
    "kaynak … bildiriyor" yazar. Sahip kaynağın sınıfını seçerse karar silinir. Bu bir düşüşse önce güvenlik onayı
    gerekir (ADR-0022).
  - **Bulgu:** katalogdaki sınıf beyanı doğrulanmıyordu; bilinmeyen değer sözleşmeye olduğu gibi giriyordu. Artık
    katalog reddedilir.
  - **Bu hangi uygulamanın işi?** Sınıfın kaynağı üretici uygulamadır (E-F6, G-F9). Hangi kararın geçerli olduğu
    orkestratörün işidir; Evren ve GRC'de ek iş gerekmez.
  - **Tanıtım sürümü (proje sahibinin isteği):**
    - Uygulamanın gezilebilir sürümü claude.ai'de artifact olarak yayımlandı; yalnız proje sahibine açık.
    - Arayüz gerçek arayüzdür. Yanıtlar, sentetik tohumla çalışan gerçek sunucudan iki kullanıcıyla (yonetici,
      demo.onayci) kaydedildi. Yazmalar kaydedilmez.
    - Üretim aracı `tools/demo/build.py`; ürün imajına girmez. Kayıtta sır aranır, CSRF belirteci boşaltılır.
    - Arayüz değişince araç yeniden çalıştırılmalı; tanıtım kendiliğinden güncellenmez.
  - **Testler:** 336, atlanan yok.
    - Birim: çözüm tablosunun her satırı ve `source_classes`.
    - PostgreSQL 3:
      - kaynak aynı ya da düşükken kararın kalması, kaynak sıkılaşınca kalkması, denetim izi ve mandal;
      - kaynağa dönüş (hemen ve onaylı);
      - tabansız eski kararın doldurulması ve geçersiz beyanın reddi.
    - Tarayıcı: sahip kararı olan sütunda "kaynak … bildiriyor" ve "(kaynak)" seçeneği.
- **Adım 18 (07.12.2026): canlıya hazırlık: dört gözün işletilebilirliği ve geri yükleme sınaması (ADR-0024).**
  - **Açık:** dört göz kuraldı ama işleyip işlemediğine bakılmıyordu.
    - Demo hesap onaylayıcı sayılıyordu. Tek güvenlik onaylayıcısı `demo.onayci` iken uyarı çıkmıyordu; canlıda demo
      kapalı olacağı için bütün üretim talepleri takılırdı.
    - Sahipsiz uygulama, kendi talebini açan tek sahip ya da tek güvenlik onaylayıcısı sessizce tıkanıyordu. Takılan
      talep gölge süreç doğurur.
    - KURULUM'da yedek alma vardı, geri yükleme yordamı yoktu ve hiç denenmemişti.
  - **Karar:**
    - Kural yeniden yazılmadı. Onay kuralının kendisiyle (`requirement`, `capacities`) her uygulama, ortam, tüketici,
      talep türü ve talebi açabilecek her kişi denenir. Politika panelden değişince denetim de değişir.
    - Demo hesaplar sayılmaz. Bir tıkanmayı bugün yalnız demo hesap aşıyorsa satırda ayrıca yazar.
    - Sonuç nedenine indirgenir, satır başına "Ne yapmalı" vardır. İlk denemede örnek kurulumda sekiz satır çıktı;
      nedene göre gruplayınca iki satır kaldı.
    - Nerede görünür: Yönetim → Canlıya hazırlık (en üstte), `check` (`! Dört göz: …`, çıkış kodunu değiştirmez),
      girişte kısa uyarı, `GET /api/readiness` (yönetici, güvenlik onaylayıcısı, denetçi).
    - Hesap uyarıları: gerçek güvenlik onaylayıcısı yok ya da yalnız demo; demo etkin; yönetici ya da onaylayıcı ilk
      parolasını değiştirmedi ya da parolası sızmış listede; tek platform yöneticisi.
  - **Geri yükleme:** yordam KURULUM §9'a yazıldı ve CI'da sınanıyor. Araçlar belgedeki gibi veritabanı konteynerinde
    çalışır; parola komut satırına yazılmaz. Denetlenenler:
    - zincir ve son özet aynı, bütün tabloların satır sayısı aynı, bekleyen göç yok;
    - değiştirilemezlik tetiği çalışıyor, zincir kaldığı yerden sürüyor, kişi aynı parolayla giriyor;
    - değiştirilmiş kaydı `audit verify` yakalıyor.
  - **Bu hangi uygulamanın işi?** Orkestratörün: dört göz ve denetim izi onun kuralıdır. Kişileri atamak kurumun
    kararıdır; orkestratör yalnız eksiği gösterir. Evren ve GRC'de iş yok.
  - **Örnek kurulumda görünen:** "Evren CMDB: uygulamanın sahibi yok" ve "GRC Platformu, ITSM: tek sahibi yonetici …
    gerçek güvenlik onaylayıcısı yok". Bugün ikisini de demo hesap aşıyor; canlıdan önce gerçek kişi atanmalı.
  - **Testler:** 347, atlanan yok.
    - Birim 7: sağlıklı kurulum, sahipsiz uygulama, tek sahip, tek güvenlik onaylayıcısı, ayrı kişi politikası,
      kesmede tüketici sahibi politikası, ortamların karışmaması.
    - PostgreSQL ve API 4:
      - yetki, iki satır, kişiler atanınca kalkma, parola uyarısı, giriş uyarısı;
      - üretim kipi ve ayrı kişi politikası;
      - geri yükleme ve değiştirilmiş yedek.
    - `check` satırları; tarayıcıda Canlıya hazırlık.

- **Adım 19 (07.12.2026): üretim kontrol listesi panelde ve `check`'te, durumdan türetilir (ADR-0024 madde 7).**
  - **Açık:** `YOL_HARITASI` §2'deki liste yalnız belgedeydi; elle işaretlenen liste kurulum değiştikçe eskir.
    Maddelerin çoğu orkestratörün kendi verisinde zaten görünüyordu.
  - **Karar:**
    - Orkestratörün görebildiği on madde her açılışta yeniden hesaplanır:
      - kip ve HTTPS adresi, dört göz, demo hesaplar;
      - FDW kayıtlarında `verify-full`, kendi veritabanı bağlantısı;
      - imza anahtarı ve yenilemesi (emekli anahtar), sızmış parola listesi;
      - bildirim kanalı ve başarılı deneme bildirimi, ajanların son 20 dakikada bağlanması, KVKK dışa aktarımı.
    - Göremediği beş madde tek "Elle" satırında adıyla durur ve tamam sayılmaz: gerçek yedeğin geri yüklenmesi, imza
      anahtarı yedeği, ajan durum dizinleri, güvenlik duvarı, SBOM.
    - Durumlar Tamam / Eksik / Elle. Her eksik ne yapılacağını ve KURULUM'un ilgili bölümünü söyler.
    - Nerede görünür:
      - Yönetim → Canlıya hazırlık: tablo, "N/10 tamam";
      - `check`: `! Üretim kontrol listesi: N/10 tamam`, altında `- Eksik:` ve `- Elle:` satırları;
      - `GET /api/readiness`.
    - Liste `check`'in çıkış kodunu değiştirmez ve `✗` kullanmaz; kurulumun ilk günü maddelerin çoğu eksiktir.
  - **Bu hangi uygulamanın işi?** Orkestratörün: kendi kurulumunun canlıya hazır olup olmadığı. Evren ve GRC'de iş yok.
  - **Örnek kurulumda görünen:** geliştirme kipinde, demo hesap açık, bildirim kanalı ve ajan yok; liste eksikleri
    tek tek gösteriyor.
  - **Testler:** 349, atlanan yok.
    - PostgreSQL ve API 2:
      - liste durumdan türüyor: zayıf `sslmode` ve KVKK dışa aktarımı listeyi değiştiriyor, `check` özeti;
      - üretim ayarı, yenilenmiş anahtar, bağlı ajanlar, deneme bildirimi ve gerçek kişilerle her madde tamam, yalnız
        "Elle" kalıyor.
    - Tarayıcıda liste başlığı, "Eksik" ve "Elle" satırları.

- **Adım 20 (07.12.2026): izleme: `check --json` ve arka plan işçisinin nabzı (ADR-0025).**
  - **Açık:**
    - Faz 3 "izleme" istiyordu. `/api/health` yalnız yaşam yoklamasıydı; `check` insan için metindi ve çıkış kodu
      yalnız kurulumun hazırlığını söylüyordu.
    - İşletim sorunları (bağlantı düştü, belirteç doldu) yalnız panelde ve bildirimlerdeydi. Bildirim kanalı bozulunca
      kimse bilmezdi.
    - Sessiz bir boşluk: arka plan işçisi her turda hata alsa da yalnız günlüğe yazıp sürüyordu. Öneriler ve
      bildirimler eskiyor, panel eski durumu güncel gibi gösteriyordu.
  - **Karar:**
    - Yeni ağ ucu açılmadı. İzleme sistemi sunucuda `esm-orchestrator check --json` çalıştırır.
    - Çıktı `check`'in aynı satırlarıdır, anahtarlı (`items[]`), ve sayılar (`operations`).
    - Çıkış kodu hazırlığı, `status` işletimi söyler. İşletim satırları çıkış kodunu değiştirmez; metinde kritik satır
      `!!` ile yazılır.
    - İşletim bölümü var olanı okur: öneri motorunun açık kritik ve uyarı önerileri, kanal başına yeniden denenen ve
      son başarılı gönderimden sonra ölen ileti.
    - İşçinin nabzı yeni (göç 0012): her turun sonucu, hata yalnız türünün adıyla. `check`, Yönetim → Bildirim kanalları
      ve giriş uyarısı gösterir; hiç tur yoksa uyarı yok.
    - İzlemeye iş verisi gitmez: öneri türü ve uygulama adı gider; öneri metni ve sütun adı gitmez.
    - Gerekçeyle kapatılan öneri sayılmaz; izlemedeki uyarıyı susturmanın yolu budur ve denetim izinde kalır.
  - **Yanında:** sunucu metinlerindeki komutlar (`esm-agent check` gibi) arayüzde ham ters tırnakla görünüyordu.
    Artık satır içi kod olarak gösteriliyor; metin yine HTML olarak yorumlanmıyor.
  - **Bu hangi uygulamanın işi?** Orkestratörün: kendi işletim durumunu dışarıya okunur vermek. İzleme sistemini kurmak
    ve kurallarını yazmak kurumun platform ekibinindir. Evren ve GRC'de iş yok.
  - **Testler:** 355, atlanan yok.
    - PostgreSQL 5:
      - işçinin durumları (tur yok, başarılı, başarısız, eşikten eski, düzelince kalkma), hata metninin tutulmaması;
      - kanal sağlığı;
      - iş verisi taşımayan öneri satırları ve kapatılan önerinin sayılmaması;
      - `check --json` (durum, anahtarlar, kritik öneri, çıkış kodunun değişmemesi);
      - veritabanına ulaşılamadığında JSON.
    - API 1: panelde işçi, giriş uyarısı, yetki.
    - Tarayıcıda "son başarılı tur" ve komutun kod olarak gösterilmesi.

## Bilinen eksikler

- Ajan kimliği taşıyıcı belirteçtir (süreli, kendiliğinden yenilenir); mTLS isteğe bağlı ikinci etken (ADR-0021),
  kurum PKI'siyle denenmedi. Sertifika başlıklarına güven ağa dayanır (`X-Forwarded-For` ile aynı sınır).
- Hesap kilidi kilitleme saldırısına açıktır (kullanıcı adını bilen biri hesabı tekrar tekrar 15 dk kilitleyebilir);
  OIDC ve çok etkenli doğrulamayla kapanır (ADR-0016).
- Öneriler katalog sıklığı kadar tazedir (öntanımlı 15 dk). Bildirimler en geç bir işçi turunda (30 sn) çıkar; e-posta ve
  Teams kanalları gerçek kurum sunucularıyla denenmedi (yerel HTTPS ve SMTP test sunucularıyla denendi).
- Sızmış parola denetimi kurum listeyi koyduğunda çalışır; liste indirme ve güncelleme kurumun işidir.
- Kurumsal kimlik sağlayıcısı (OIDC) yok; yerel hesaplar. Sağlayıcı seçimi proje sahibinin kararı (Entra ID mi?).
- Evren bağdaştırıcısı Evren'deki E-F1/E-F4/E-F7/E-F8/E-F9/E-F10 düzenlemelerini varsayıyor (`docs/DIS-DEGISIKLIKLER.md`); gerçek Evren ile
  sınanmadı.
- Veri sınıfı tahmini kurallıdır; tutucu davranır (ör. `phone_model` kişisel sayılır), üretici sahibi düzeltir.
  Kişisel/kısıtlı sınıftan düşürme güvenlik onayı bekler (ADR-0022). Sütun kaldırılıp yeniden eklenirse yeni sütun
  sayılır (tabanı yok). Sahip kararı kaynak sıkılaşınca kalkar (ADR-0023); sahibe ayrı bildirim gitmez.
- İmaj imzası ve kayıt defteri yok (proje sahibinin kararı, ADR-0019); SBOM taban imajın işletim sistemi paketlerini
  kapsamaz.
- Sürüm geçişinde yeniden adlandırılan sütunu kişi eşler; sertifikalı bağlantıda yeni sürüm rolü yeni sertifika ister.
- Kullanım ölçümü örneklemedir: kısa süren oturumlar görülmeyebilir, okuma sayısı yok; eski bağlantılarda ölçüm ilk kimlik
  yenilemesiyle başlar.
- Üç ayar dışındaki işletim ayarları (oturum süreleri, kilit eşiği) ortam değişkeniyle değişir (bilinçli; ADR-0011).
- Kurulum paketi gerçek Evren ve GRC sunucularında kurulmadı.
- Geri yükleme sınaması sentetik veriyle CI'dadır; kurumun gerçek yedeği pilotta bir kez geri yüklenmeli. Hazırlık
  denetimi kişinin izinde olduğunu bilmez.

## Sıradaki adımlar (sırayla; ayrıntı YOL_HARITASI.md)

1. Faz 0: Evren ve GRC sahiplerinin `docs/DIS-DEGISIKLIKLER.md` maddeleri (önce E-F3 ve G-F2). Orkestratörün dışında.
2. Faz 1: orkestratörün test kurulumu ve gerçek ortamda GRC ← Evren (`ci`, `ci_support`) kabul testi.
3. Orkestratör: OIDC ve çok etkenli doğrulama (sağlayıcı seçimi bekleniyor), imaj imzası ve kayıt defteri (karar
   bekleniyor), ITSM değişiklik kaydı entegrasyonu (I-F2), `httpx2` (koşul gelince). mTLS kurum PKI'si hazır olunca
   gerçek ortamda denenir.

## Proje sahibinden beklenenler

- GRC ve Evren'de şu an değişiklik yapılmıyor (talimat, 06.12.2026). Gereken düzenlemeler `docs/DIS-DEGISIKLIKLER.md`'de;
  orkestratör bunlar yapılmış varsayılarak geliştiriliyor.
- GRC'deki `claude/fdw-hazirligi` dalının silinmesi istendi; bu oturumun git erişimi dal silmeye izin vermedi (403).
  GitHub'da Branches sayfasından silinmeli.
- Dört göz için şimdilik demo onaylayıcı kullanılıyor (proje sahibinin kararı, 06.12.2026); canlıya geçmeden gerçek
  güvenlik onaylayıcısı tanımlanmalı. Sınıf düşürmeleri (ADR-0022) de yalnız güvenlik onaylayıcısının kararıyla
  uygulanır; gerçek onaylayıcı yoksa öneriler bekler.
- Kurumsal kimlik sağlayıcısı kararı (OIDC; Evren'in sözleşmesi Entra ID kimliklerini taşıdığı için büyük olasılıkla
  Entra ID). Karar gelene kadar OIDC'ye başlanmıyor.
- Bildirim kanalları kurumun altyapısıdır: SMTP sunucusu ve gönderen adres, Teams kanalı için iş akışı (webhook)
  adresi, gerekirse vekil sunucu ve kurum CA'sı. Bunlar verilince KURULUM.md §10'daki adımlarla bağlanır ve panelden
  deneme bildirimiyle sınanır.
- Sızmış parola listesinin (HIBP "SHA-1, ordered by hash" ya da kurumun kendi listesi) indirilip sunucuya konması.
- İmaj imzası ve kayıt defteri kararı (ADR-0019): kurum içi kayıt defteri mi GHCR mı; cosign kurum anahtarıyla mı
  (önerim) Sigstore ile mi (kamuya açık günlük); imaj düzeyinde SBOM ve açık taraması için araç.
