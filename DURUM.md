# Durum

Son güncelleme: 2026-12-06 · Aşama: **temel** (alan çekirdeği ve göçler). Bu dosya her çalışma oturumunun sonunda güncellenir.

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

## Bilinen eksikler

- API, arayüz ve ajan henüz yok (Adım 3–6).
- Evren bağdaştırıcısı Evren'deki E-F1/E-F4 düzenlemelerini varsayıyor (`docs/DIS-DEGISIKLIKLER.md`); gerçek Evren ile
  sınanmadı.
- Veri sınıfı tahmini kurallıdır; tutucu davranır (ör. `phone_model` kişisel sayılır), üretici sahibi düzeltir.

## Sıradaki adımlar (sırayla)

1. Adım 3: API, yerel giriş, roller ve uygulama sahipliği, talep ve dört gözlü onay, zincirli denetim izi.
2. Adım 4: ajan (imza doğrulama, yerel değişmezler, üretici/tüketici bağdaştırıcıları, katalog, yoklama) ve gerçek
   `postgres_fdw` ile uçtan uca test.
3. Adım 5–6: arayüz; öneri motoru, sapma, etki analizi, katılım analizi.
4. Adım 7–9: Evren/GRC/ITSM tohumu, güvenlik sıkılaştırma, kurulum paketi, `docs/KURULUM.md`, `docs/YOL_HARITASI.md`.

## Proje sahibinden beklenenler

- GRC ve Evren'de şu an değişiklik yapılmıyor (talimat, 06.12.2026). Gereken düzenlemeler `docs/DIS-DEGISIKLIKLER.md`'de;
  orkestratör bunlar yapılmış varsayılarak geliştiriliyor. GRC'deki `claude/fdw-hazirligi` dalı talimattan önce açıldı,
  birleştirilmedi; silinmesi istenirse silinir.
- Dört göz için en az bir güvenlik onaylayıcısı kim olacak (ADR-0006)?
