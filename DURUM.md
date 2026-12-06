# Durum

Son güncelleme: 2026-12-06 · Aşama: **temel** (API, dört göz, ajan ve uçtan uca uygulama). Bu dosya her çalışma oturumunun sonunda güncellenir.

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

## Bilinen eksikler

- Arayüz henüz yok (Adım 5–6); işlemler API ve komut satırıyla.
- Ajan belirteci süresiz (iptal edilene kadar); belirteç yenileme ve mTLS yol haritasında.
- Sağlık yoklaması yalnız uygulama sırasında; düzenli yoklama ve sapma uyarısı Adım 5–6'da.
- Onay politikası panelden değişmiyor (veritabanı ayarı); kurumsal kimlik sağlayıcısı (OIDC) yok.
- Evren bağdaştırıcısı Evren'deki E-F1/E-F4/E-F7/E-F8 düzenlemelerini varsayıyor (`docs/DIS-DEGISIKLIKLER.md`); gerçek Evren ile
  sınanmadı.
- Veri sınıfı tahmini kurallıdır; tutucu davranır (ör. `phone_model` kişisel sayılır), üretici sahibi düzeltir.

## Sıradaki adımlar (sırayla)

1. Adım 5–6: arayüz (genel bakış, uygulamalar, katalog, bağlantı sihirbazı, onay kutusu, öneriler, katılım, ajanlar,
   denetim izi, yönetim); öneri motoru, sapma, etki analizi, katılım analizi; düzenli sağlık yoklaması.
2. Adım 7–9: Evren/GRC/ITSM tohumu, güvenlik sıkılaştırma, kurulum paketi, `docs/KURULUM.md`, `docs/YOL_HARITASI.md`.

## Proje sahibinden beklenenler

- GRC ve Evren'de şu an değişiklik yapılmıyor (talimat, 06.12.2026). Gereken düzenlemeler `docs/DIS-DEGISIKLIKLER.md`'de;
  orkestratör bunlar yapılmış varsayılarak geliştiriliyor.
- GRC'deki `claude/fdw-hazirligi` dalının silinmesi istendi; bu oturumun git erişimi dal silmeye izin vermedi (403).
  GitHub'da Branches sayfasından silinmeli.
- Dört göz için şimdilik demo onaylayıcı kullanılıyor (proje sahibinin kararı, 06.12.2026); canlıya geçmeden gerçek
  güvenlik onaylayıcısı tanımlanmalı.
