# ADR-0010: Kurulum paketi ve dağıtım

- Durum: Kabul edildi (06.12.2026)
- İlgili: ADR-0002 (ajan), ADR-0005 (yığın, bağımlılıklar), ADR-0007 (oturum), CLAUDE.md güvenlik kuralları

## Bağlam

Proje sahibi "DBA gerekmesin" ve "üst düzey güvenlik" istedi. Kurulum belgesi (`docs/KURULUM.md`) ve kurulum dosyaları
(`deploy/`) iki ortamı karşılamalı: kendi veritabanıyla tek makinede pilot (Docker) ve kurumun PostgreSQL'i ile sır
kasasını kullanan kurumsal kurulum (Docker ya da Docker'sız). Kurallar şunlardır:

- sır dosyadan okunur,
- bağımlılıklar hash ile kilitlidir,
- en az yetki uygulanır,
- hedef ASVS Seviye 2'dir.

## Karar

1. **Tek imaj, iki komut.** `deploy/Dockerfile` hem sunucuyu (`esm-orchestrator`) hem ajanı (`esm-agent`) taşır:
   - taban imaj özetle (digest) sabittir,
   - bağımlılıklar `--require-hashes` ile kurulur,
   - paket derleme yalıtımı kapalı derlenir (`--no-build-isolation`) ve setuptools `requirements/build.txt`'ten hash ile
     gelir; böylece derleme sırasında da kilitsiz paket inmez,
   - çalışma kullanıcısı 10001'dir (root değil),
   - imajda sır yoktur.

   `wheel` hedefi, Docker'sız ajan sunucuları için tekerlek üretir. Kurum TLS vekili arkasında derlemede CA, BuildKit
   sırrı olarak verilir; imaja ve katmanlara girmez.
2. **Compose'ta sırları bir servis üretir** (`secrets`). Değerler `esm-secrets` biriminde durur ve yazdırılmaz. Her dosya
   0600'dür ve yalnız kullanan konteynerin kullanıcısına aittir: postgres 999, orkestratör 10001. Böylece orkestratör
   veritabanı süper kullanıcısının parolasını okuyamaz. Sunucuda elle sır üretme ve `chown` adımı yoktur.
   Seçilmeyen yol: sırları ana makinede betikle üretmek. Platforma göre değişen sahiplik (rootless Docker, Docker Desktop)
   kurulumu kırılgan yapıyordu.
3. **Orkestratörün veritabanı rolü süper kullanıcı değildir.** Compose'ta ilk açılış betiği `orc` rolünü ve veritabanını
   açar; parola psql değişkenine dosyadan okunur, komut satırına düşmez. Kurumsal kurulumda DBA'nın tek işi üç satırdır.
   `esm-orchestrator check` süper kullanıcı rolünü uyarır.
4. **Her açılışta göç ve anahtar.** Compose'ta `prepare`, systemd'de `ExecStartPre` çalışır:
   - imza anahtarı yalnız yoksa üretilir (`keygen --if-missing`),
   - göçler danışma kilidiyle uygulanır.

   İmza anahtarı üretim kipinde 0600 değilse sunucu açılmaz; bu, veritabanı adresiyle aynı kuraldır.
5. **Ağ.**
   - Veritabanı yalnız iç ağdadır (`internal: true`), port açılmaz.
   - Orkestratör yalnız `127.0.0.1`'de dinler; TLS'i önündeki ters vekil sağlar.
   - `X-Forwarded-*` başlıklarına yalnız vekil adresinden güvenilir. Vekil `X-Forwarded-For`'u ezer, eklemez: giriş
     sınırı istemci adresine göre işler.
6. **Konteyner ve servis sertleştirmesi.**
   - Compose: salt okunur kök, `cap_drop: ALL`, `no-new-privileges`. PostgreSQL'e resmî giriş betiğinin gerektirdiği
     en az yetki kümesi verilir.
   - systemd birimleri (`esm-orchestrator.service`, `esm-agent@.service`): ayrı sistem kullanıcısı,
     `ProtectSystem=strict`, yetki kümesi boş, sistem çağrısı ve ağ ailesi süzgeci, yalnız durum dizini yazılabilir.
   - Ajan uygulama örneği başına ayrı birim örneğidir.
7. **Yeni bağımlılıklar** (yalnız derleme ve CI; imaja ya da çalışma ortamına girmez): setuptools
   (`requirements/build.txt`), bandit ve pip-audit (`requirements/security.txt`). Hepsi hash ile kilitlidir; CI artık
   kilitsiz paket kurmaz. Gerekçe: daha önce derleme yalıtımı setuptools'u, güvenlik işi de tarayıcıları kilitsiz
   indiriyordu.
8. **Kurulum dosyaları testlidir** (`tests/test_deploy.py`): özet, hash, kullanıcı, yetki kısma, sırsız ayar, birimlerdeki
   sertleştirme ve örnek ajan ayarının gerçekten yüklenmesi. CI'da `image` işi imajı derler, compose'u boş birimlerle
   açar, sağlığı ve hazırlık denetimini sınar.

## Sonuçlar

- Pilot kurulum dört komuttur:
  1. `cp ornek.env .env`,
  2. `docker compose up -d --build --wait`,
  3. yönetici hesabı,
  4. `check`.

  Kurumsal kurulumda DBA bir kez rol açar, sır kasası iki dosya yazar.
- Sınır: imaj imzası (cosign) ve SBOM yayımı yok; yol haritasında.
- ~~Sınır: imza anahtarı yenilemesi bütün ajanlara yeni açık anahtar dağıtmayı gerektirir.~~ ADR-0013 ile giderildi
  (iki anahtarla kesintisiz geçiş).
- Sınır: compose'ta orkestratör ile veritabanı arasında TLS yoktur. İkisi aynı makinede, yalnız iç ağdadır;
  `check` bunu uyarı olarak gösterir.
