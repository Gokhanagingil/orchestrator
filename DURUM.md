# Durum

Son güncelleme: 2026-12-06 · Aşama: **temel** (kararlar ve iskelet). Bu dosya her çalışma oturumunun sonunda güncellenir.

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

## Bilinen eksikler

- Henüz kod yok (Adım 2'de başlıyor).

## Sıradaki adımlar (sırayla)

1. Adım 2: alan çekirdeği (model, doğrulama, plan, SQL önizleme, Türkçe açıklama, imza) ve veritabanı göçleri.
2. Adım 3: API, yerel giriş, roller ve uygulama sahipliği, talep ve dört gözlü onay, zincirli denetim izi.
3. Adım 4: ajan (imza doğrulama, yerel değişmezler, üretici/tüketici bağdaştırıcıları, katalog, yoklama) ve gerçek
   `postgres_fdw` ile uçtan uca test.
4. Adım 5–6: arayüz; öneri motoru, sapma, etki analizi, katılım analizi.
5. Adım 7–9: Evren/GRC/ITSM tohumu, güvenlik sıkılaştırma, kurulum paketi, `docs/KURULUM.md`, `docs/YOL_HARITASI.md`.

## Proje sahibinden beklenenler

- GRC dalı `claude/fdw-hazirligi`'nin `main`'e alınması (ya da alınmasını istemeniz).
- Evren'e iki öneri (Evren deposunda, onayınızla): `share-consumers` dosyasına isteğe bağlı SCRAM doğrulayıcı alanı;
  `docs/19` bölüm 4'e süper kullanıcı notu.
- Dört göz için en az bir güvenlik onaylayıcısı kim olacak (ADR-0006)?
