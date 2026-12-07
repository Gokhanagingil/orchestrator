# Kurulum ve işletim

Bu belge ESM Orkestratör'ün kurulumunu, bir uygulamanın (Evren, GRC, ITSM …) ekosisteme katılmasını ve günlük işletimi
anlatır. Her adımda **kimin işi** olduğu yazılıdır. Hedef: veritabanı yöneticisi (DBA) yalnız bir kez, kısa bir betik
çalıştırır; sonrası panel ve ajanlarla yürür.

| Kim | Ne yapar | Ne zaman |
| --- | --- | --- |
| Platform yöneticisi | Orkestratörü kurar, ilk hesapları açar, uygulamaları ekler | Bir kez; güncellemelerde |
| Uygulama ekibi | Kendi sunucusuna ajanı kurar, paylaşım şemasını (görünümleri) yazar | Uygulama ortamı başına bir kez |
| DBA | Ajan rolünü ve `postgres_fdw`'yi kuran betiği çalıştırır, `pg_hba` satırını ekler | Veritabanı başına bir kez |
| Ağ ve güvenlik | Güvenlik duvarı kuralları; güvenlik onaylayıcısı hesabı | Bir kez |
| Bağlantı isteyen | Panelde sihirbazla talep açar; onaylar gelince ajanlar uygular | Her bağlantıda |

İçindekiler: [1. Gereksinimler](#1-gereksinimler) · [2. Orkestratör: hızlı kurulum](#2-orkestratör-hızlı-kurulum-compose) ·
[3. Orkestratör: kurumsal kurulum](#3-orkestratör-kurumsal-kurulum) · [4. Uygulamayı ekleme](#4-uygulamayı-ekleme-katılım) ·
[5. DBA'nın tek seferlik işi](#5-dbanın-tek-seferlik-işi) · [6. Ajan](#6-ajan) · [7. Ağ](#7-ağ-ve-güvenlik-duvarı) ·
[8. Bağlantıların sırası](#8-bağlantıların-sırası-grc--evren-itsm--evren-itsm--grc) · [9. Günlük işletim](#9-günlük-işletim) ·
[10. Bildirimler ve sızmış parola listesi](#10-bildirimler-ve-sızmış-parola-listesi) · [11. Sorun giderme](#11-sorun-giderme) ·
[12. Yerel deneme](#12-yerel-deneme-geliştirici)

---

## 1. Gereksinimler

- **Orkestratör**: Linux sunucu ya da sanal makine (2 vCPU, 2 GB bellek yeter). Ya Docker Engine 24+ ve Compose v2,
  ya da Python 3.12. Kendi PostgreSQL veritabanı (16 önerilir; compose kurulumunda gelir).
- **HTTPS**: orkestratörün önünde TLS sonlandıran ters vekil (nginx, kurum yük dengeleyicisi). Üretim kipinde
  `ORC_PUBLIC_URL` `https://` olmak zorundadır; oturum çerezi yalnız TLS üzerinden gider.
- **Her uygulama veritabanı**: PostgreSQL 13+ (16 önerilir; uçtan uca testler 16'da), `postgres_fdw` eklentisi
  (PostgreSQL paketinde gelir), uygulama rolü **süper kullanıcı olmamalı** (GRC için G-F2).
- **Ajan sunucusu**: uygulama veritabanına ve orkestratöre ulaşabilen bir makine (çoğunlukla uygulama sunucusunun
  kendisi), Python 3.12 ya da Docker.

Bilinen sınır: kurulum paketi bu ortamda gerçek Docker ve PostgreSQL 16 ile denendi (`docker compose up --wait`, hazırlık
denetimi, yeniden açılış). Gerçek Evren ve GRC sunucularında henüz kurulmadı; önce test ortamında deneyin.

---

## 2. Orkestratör: hızlı kurulum (compose)

Pilot ya da küçük kurulum için. Orkestratör, kendi PostgreSQL'i ve sırlar tek makinede durur. Kim: platform yöneticisi.

```bash
git clone https://github.com/Gokhanagingil/orchestrator.git && cd orchestrator/deploy
```

```bash
cp ornek.env .env
```

`.env` dosyasında `ORC_PUBLIC_URL`'yi orkestratörün kullanıcıların açacağı adresiyle değiştirin
(ör. `https://orkestrator.kurum.example`). Bu dosyada sır yoktur.

```bash
docker compose up -d --build --wait
```

İlk açılışta sırasıyla şunlar olur:

1. `secrets`: veritabanı parolalarını ve orkestratörün bağlantı adresini üretir. Bu yalnız eksikse olur; değerler
   yazdırılmaz. Dosyalar `esm-secrets` biriminde, 0600 izinlidir ve yalnız kullanan konteynerin kullanıcısına aittir.
2. `db`: PostgreSQL 16 açılır. İlk açılışta **süper kullanıcı olmayan** `orc` rolü ve `orc` veritabanı oluşur.
   Veritabanı yalnız iç ağdadır, dışarıya port açılmaz.
3. `prepare`: plan imza anahtarını üretir (varsa dokunmaz) ve veritabanı göçlerini uygular.
4. `orchestrator`: yalnız `127.0.0.1:8095`'te dinler. Kök dosya sistemi salt okunur, Linux yetkileri kapalıdır.

**Ters vekil (HTTPS).** Örnek nginx ayarı:

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name orkestrator.kurum.example;
    ssl_certificate     /etc/ssl/kurum/orkestrator.crt;
    ssl_certificate_key /etc/ssl/kurum/orkestrator.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 1m;
    location / {
        proxy_pass http://127.0.0.1:8095;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;     # eklemez, ezer: istemci sahte adres gönderemez
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-ESM-Client-Verify $ssl_client_verify;   # burada hep NONE: istemcinin gönderdiği geçmez
        proxy_set_header X-ESM-Client-DN $ssl_client_s_dn;         # (ajan sertifikası, §6 ve ADR-0021)
    }
}
server { listen 80; server_name orkestrator.kurum.example; return 301 https://$host$request_uri; }
```

Orkestratör `X-Forwarded-*` başlıklarına ve ajan sertifikası başlıklarına yalnız `ORC_TRUSTED_PROXY` adresinden gelince
güvenir. Öteki adreslerden gelen istekte sertifika başlıklarını siler. Compose'ta bu adres, `frontend` ağının geçidi
`172.30.0.1`'dir. Giriş denemesi sınırı istemci adresine göre işler; bu yüzden vekil `X-Forwarded-For`'u **ezmelidir**.
Son iki satır mTLS kullanılmasa da kalmalıdır: istemci "sertifikam doğrulandı" başlığını kendisi gönderemesin.

**İlk hesaplar.**

```bash
docker compose run --rm --no-deps orchestrator user create yonetici --display-name "Platform Yöneticisi" --role admin
```

```bash
docker compose run --rm --no-deps orchestrator user create guvenlik --display-name "Güvenlik Onaylayıcısı" --role security_approver
```

Parola ekranda sorulur ve hiçbir yere yazdırılmaz. Dört göz kuralı gereği talep eden kendi talebini onaylayamaz. Bu
yüzden en az iki kişi gerekir: biri yönetici ya da uygulama sahibi, öteki güvenlik onaylayıcısı. Yalnız deneme için demo
onaylayıcı açılabilir:

```bash
sudo install -d -m 0700 -o 10001 -g 10001 demo && docker compose run --rm --no-deps -v "$PWD/demo:/out" orchestrator demo-account --out /out/demo.txt
```

Parola `demo/demo.txt` dosyasındadır (0600, sahibi konteyner kullanıcısı). Okuduktan sonra silin:
`sudo cat demo/demo.txt && sudo rm -r demo`.

Bu komut `demo.onayci` hesabını açar: güvenlik onaylayıcısıdır, o an kayıtlı bütün uygulamaların sahibidir ve demo olarak
işaretlidir. Uygulamaları ekledikten sonra çalıştırın; yeniden çalıştırmak sahipliği günceller ve yeni parola üretir.
Üretim kipinde `.env`'e `ORC_ALLOW_DEMO=1` yazılmadıkça bu hesap giriş yapamaz. Panel ve hazırlık denetimi açık demo
hesabını uyarı olarak gösterir.

**Hazırlık denetimi.**

```bash
docker compose run --rm --no-deps orchestrator check
```

Çıkış kodu 0 ise hazırdır, 1 ise eksik vardır (✗ satırları), 2 ise orkestratör açılamaz. Denetlenenler: ayarlar, imza
anahtarı ve izinleri, veritabanı bağlantısının TLS'i, veritabanı rolünün süper kullanıcı olup olmadığı, göçler,
yönetici, güvenlik onaylayıcısı, denetim zinciri ve demo hesabı. Sonda işletim satırları gelir: arka plan işçisi, açık
öneriler, bildirim kanalı. `!!` kritik ve `!` uyarı satırları çıkış kodunu değiştirmez. İzleme sistemine bağlamak için
§9, "İzleme". Compose'ta "sertifika doğrulanmıyor" uyarısı beklenir:
veritabanı aynı makinededir ve yalnız iç ağdadır.

`check`'in sonunda **üretim kontrol listesi** özetlenir (`! Üretim kontrol listesi: N/10 tamam`, altında `- Eksik:` ve
`- Elle:` satırları). Liste çıkış kodunu değiştirmez: kurulumun ilk günü maddelerin çoğu eksiktir. Aynı liste panelde
**Yönetim → Canlıya hazırlık** bölümündedir. Canlıya geçmeden önce "10/10 tamam" olmalı; "Elle" satırındaki beş madde
de ayrıca doğrulanmalıdır.

Tarayıcıda `ORC_PUBLIC_URL`'yi açın ve yönetici hesabıyla girin. İlk girişte parolayı değiştirmeniz istenir.

**Kurumsal TLS denetimli vekil arkasında derleme.** Kurum CA'sı imaja girmeden, BuildKit sırrı olarak verilir:

```bash
docker build -f Dockerfile --secret id=ca,src=/yol/kurum-ca.pem -t esm-orchestrator:0.1.0 ..
```

Ardından `docker compose up -d --no-build --wait` çalıştırın.

---

## 3. Orkestratör: kurumsal kurulum

Kurumun PostgreSQL kümesi, sır kasası ve izleme altyapısı varsa bu yol izlenir. Orkestratör tek bir süreçtir. Docker
imajıyla (`deploy/Dockerfile`) ya da Docker'sız, systemd ile (`deploy/esm-orchestrator.service`) çalışır.

**Veritabanı (DBA, bir kez).** Süper kullanıcı gerekmez; rol yalnız kendi veritabanının sahibidir:

```sql
CREATE ROLE orc LOGIN;                 -- parola: \password orc
CREATE DATABASE orc OWNER orc;
REVOKE ALL ON DATABASE orc FROM PUBLIC;
```

**Sırlar dosyadan okunur.** Ortam değişkeninden doğrudan okuma yalnız geliştirme kipindedir.

| Dosya | İçerik | İzin |
| --- | --- | --- |
| `ORC_DATABASE_URL_FILE` | `postgresql://orc:<parola>@db.kurum.example:5432/orc?sslmode=verify-full&sslrootcert=/etc/esm-orchestrator/kurum-ca.pem` | 0600, sahibi `esm` |
| `ORC_SIGNING_KEY_FILE` | `esm-orchestrator keygen --out …` çıktısı (Ed25519) | 0600, sahibi `esm` |

Sır kasası (Vault Agent, CyberArk, Kubernetes Secret) bu dosyaları yazabilir. İzinler gevşekse (grup ya da herkes
okuyabiliyorsa) orkestratör üretim kipinde açılmaz.

**Ayarlar** (`/etc/esm-orchestrator/orchestrator.env`; sır içermez):

| Değişken | Öntanımlı | Açıklama |
| --- | --- | --- |
| `ORC_MODE` | `production` | `development` yalnız yerel deneme |
| `ORC_PUBLIC_URL` | — | Kullanıcıların ve ajanların açtığı `https://` adresi |
| `ORC_DATABASE_URL_FILE` | — | Bağlantı adresi dosyası |
| `ORC_SIGNING_KEY_FILE` | — | Plan imza anahtarı; yoksa planlar imzalanmaz, ajanlar uygulamaz |
| `ORC_SIGNING_KEY_NEXT_FILE` | — | Yalnız anahtar yenilerken: ajanlara duyurulan sıradaki anahtar (§9) |
| `ORC_SIGNING_KEYS_RETIRED` | — | Emekli anahtarların parmak izleri, virgülle (§9); ajanlar bunlara bir daha güvenmez |
| `ORC_SESSION_IDLE_MINUTES` | 30 | Boşta oturum süresi (5–480) |
| `ORC_SESSION_MAX_HOURS` | 12 | En uzun oturum (1–24) |
| `ORC_LOCKOUT_THRESHOLD` / `ORC_LOCKOUT_MINUTES` | 5 / 15 | Art arda hatalı giriş kilidi |
| `ORC_LOGIN_ATTEMPTS_PER_IP` / `ORC_LOGIN_WINDOW_SECONDS` | 20 / 300 | İstemci ağı başına giriş denemesi sınırı; bütün örneklerde ortak (ADR-0016) |
| `ORC_ALLOW_DEMO` | 0 (üretim) | Demo hesaplarının girişi |
| `ORC_BREACHED_PASSWORDS_FILE` | — | Sızmış parola listesi (§10); yoksa `check` uyarır |
| `ORC_SMTP_HOST`, `ORC_SMTP_PORT`, `ORC_SMTP_TLS`, `ORC_SMTP_FROM`, `ORC_SMTP_USERNAME`, `ORC_SMTP_PASSWORD_FILE` | — | E-posta bildirimi (§10); parola dosyadan |
| `ORC_WEBHOOK_URL_FILE`, `ORC_WEBHOOK_FORMAT`, `ORC_WEBHOOK_SECRET_FILE` | — / `teams` | Teams ya da genel webhook (§10); adres dosyadan (belirteç taşır) |
| `ORC_NOTIFY_CA_FILE` | sistem CA'ları | Kurum içi CA ile imzalı SMTP/webhook sertifikası için CA paketi |
| `ORC_NOTIFY_INTERVAL_SECONDS` | 30 | Bildirim işçisi aralığı (10–3600); 0: kapalı, `esm-orchestrator notify run` zamanlayıcıyla |

**Docker'sız kurulum** (RHEL, Ubuntu; Python 3.12):

```bash
sudo useradd --system --home-dir /var/lib/esm --shell /usr/sbin/nologin esm
```

```bash
sudo python3.12 -m venv /opt/esm-orchestrator && sudo /opt/esm-orchestrator/bin/pip install --require-hashes -r requirements/app.txt
```

```bash
sudo /opt/esm-orchestrator/bin/pip install --no-deps dist/esm_orchestrator-0.1.0-py3-none-any.whl
```

Tekerlek (`dist/*.whl`) şu komutla üretilir:

```bash
docker build -f deploy/Dockerfile --target wheel --output type=local,dest=dist .
```

Docker yoksa `pip wheel --no-deps --no-build-isolation .` kullanılır; derleme ortamına önce
`requirements/build.txt` kurulur.

```bash
sudo install -m 0644 deploy/esm-orchestrator.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now esm-orchestrator
```

Birim her açılışta önce göçleri uygular. Göç çalıştırıcısı danışma kilidi kullanır; iki örnek aynı anda açılsa da
güvenlidir. Hazırlık denetimi:

```bash
sudo systemd-run --pty --wait --collect -p User=esm -p EnvironmentFile=/etc/esm-orchestrator/orchestrator.env /opt/esm-orchestrator/bin/esm-orchestrator check
```

**Birden çok örnek.** Panel durumsuzdur, oturumlar veritabanındadır; iki örnek yük dengeleyici arkasında çalışabilir.
Sınır: giriş denemesi sayacı süreç içindedir, örnek başına sayılır (yol haritasında).

---

## 4. Uygulamayı ekleme (katılım)

Kim: platform yöneticisi ve uygulama ekibi.

1. **Katılım analizi.** Panel → **Katılım** → **Analiz et**. Uygulama sahibi rolünü (tüketici, üretici), PostgreSQL
   sürümünü, uygulama rolünün süper kullanıcı olup olmadığını, okuyucu rolleri, paylaşım şemalarını, ağı ve TLS
   durumunu yanıtlar. Çıktıda şunlar bulunur:
   - her madde için "kimin işi" ve "ne yapılmalı",
   - hazırlık yüzdesi ve engeller,
   - **Ben olsam** önerileri,
   - tüketici ve üretici kurulum betikleri, ajan ayarı, `pg_hba` satırı ve güvenlik duvarı kuralları.

   **Analiz et ve kaydet** ile uygulama kayıt altına alınır.
2. **Ortam örnekleri.** Panel → **Uygulamalar** → uygulama → **Veritabanı bilgisini gir**, her ortam için ayrı (test,
   üretim …): sunucu, port, veritabanı adı, `sslmode` (`verify-full` önerilir). Bu bilgi tüketicilerin FDW sunucusu için
   kullanılır. Orkestratör bu veritabanına **bağlanmaz**.
3. **Ajan kaydı.** Aynı ekranda **Ajan kaydet**. Belirteç (`esm_agt_…`) **yalnız bir kez** gösterilir. Aynı ekranda
   orkestratörün açık anahtarı ve parmak izi de vardır. Üçünü ajan sunucusuna taşıyın (bölüm 6). Yeniden kayıt eski
   belirteci iptal eder.
4. Ajan ilk kataloğunu gönderdiğinde katılım analizi gerçek durumla güncellenir: sürüm, ajan rolü, eklenti, paylaşım
   şeması, açıklaması olmayan ve kişisel olabilecek sütunlar.

---

## 5. DBA'nın tek seferlik işi

Kim: DBA, veritabanı başına bir kez. Betikleri katılım analizi üretir. Aynısı komut satırından da alınabilir. Betiklerde
**sır yoktur**: parola `\password` ile yerinde verilir ve yalnız ajan sunucusundaki 0600 dosyaya yazılır.

**Tüketici veritabanı** (başka uygulamanın verisini okuyacak olan; ör. GRC, ITSM):

```bash
esm-agent bootstrap-sql consumer --database itsm --reader-role itsm_app
```

Bu betik şunları kurar:

- `postgres_fdw` eklentisi,
- süper kullanıcı olmayan `esm_agent` rolü,
- sarmalayıcıda `USAGE` ve veritabanında `CREATE`,
- okuyucu role yalnız yoklama için `SET` hakkı (`INHERIT FALSE`).

**Üretici veritabanı** (verisini paylaşan; ör. Evren, GRC `grc_share_v1` ile):

```bash
esm-agent bootstrap-sql producer --database grc --share-schema grc_share_v1
```

Bu betik şunları kurar:

- `esm_agent` rolü yalnız `CREATEROLE` ile,
- `esm_share_login` giriş grubu,
- paylaşım şemasında `USAGE` ve `SELECT … WITH GRANT OPTION`,
- varsayılan yetki.

Ajan yalnız kendi açtığı giriş rollerini yönetir ve yalnız paylaşım şemasında yetki verebilir. Ham tablolara erişemez.

**`pg_hba.conf`** (üretici). Tek satır yeter; yeni tüketici eklendiğinde değişmez:

```text
hostssl grc +esm_share_login 10.20.0.0/24 scram-sha-256
```

**Evren.** Evren'in üretici tarafını kendi aracı (`share-consumers`) yönetir. Ajan, Evren bağdaştırıcısıyla bu aracı
çalıştırır ve yalnız kendi dosyasını yazar. Gereken Evren düzenlemeleri: E-F1, E-F4, E-F7, E-F8
([DIS-DEGISIKLIKLER.md](DIS-DEGISIKLIKLER.md)).

**GRC.** Uygulama rolünün süper kullanıcı olmaktan çıkarılması (G-F2), tüketici betiği (G-F3), ajanın kurulumu (G-F4).
Üretici olacaksa `grc_share_v1` görünümleri (G-F6) ve üretici betiği (G-F7). Önerilen `grc_share_v1` sütunları
`src/esm_orchestrator/tools/contracts.py` dosyasındadır: vergi kimliği ve iletişim bilgisi yoktur.

---

## 6. Ajan

Kim: uygulama ekibi. Her uygulama ortamında (ör. `grc-test`, `grc-uretim`) bir ajan çalışır. Ajan **yalnız dışarı**
bağlanır: orkestratöre HTTPS ile, kendi veritabanına PostgreSQL ile. Dinlediği port yoktur.

```bash
sudo useradd --system --home-dir /var/lib/esm-agent --shell /usr/sbin/nologin esm-agent
```

```bash
sudo python3.12 -m venv /opt/esm-agent && sudo /opt/esm-agent/bin/pip install --require-hashes -r requirements/app.txt
```

```bash
sudo /opt/esm-agent/bin/pip install --no-deps dist/esm_orchestrator-0.1.0-py3-none-any.whl
```

```bash
sudo install -d -o root -g esm-agent -m 0750 /etc/esm-agent/grc-test
```

Bu dizine dört dosya konur. Sır dosyalarının sahibi `esm-agent`, izni 0600'dür; izin gevşekse ajan açılmaz.

| Dosya | İçerik |
| --- | --- |
| `agent.yaml` | `deploy/agent/agent.ornek.yaml`'dan uyarlanır (ya da katılım analizinin "Ajan ayarı") |
| `token` | Panelde bir kez gösterilen belirteç |
| `orchestrator.pub` | Paneldeki açık anahtar; parmak izi `esm-orchestrator check` çıktısıyla aynı olmalı |
| `database-url` | `postgresql://esm_agent:<parola>@<sunucu>:5432/<veritabanı>?sslmode=verify-full` |

```bash
sudo -u esm-agent /opt/esm-agent/bin/esm-agent check --config /etc/esm-agent/grc-test/agent.yaml
```

Hazırlık denetimi şunlara bakar:

- ayar ve izinler,
- veritabanı bağlantısı,
- ajan rolünün süper kullanıcı olup olmadığı,
- FDW ve `CREATE` yetkisi (tüketici), `CREATEROLE` (üretici),
- orkestratöre kayıt.

```bash
sudo install -m 0644 deploy/agent/esm-agent@.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now esm-agent@grc-test
```

systemd birimi ajanı kısıtlar: yetkisiz kullanıcı, salt okunur sistem, yalnız durum dizini yazılabilir, ağ aileleri ve
sistem çağrıları sınırlı. Ajan katalogu (yalnız şema meta verisi) her 15 dakikada ve her başarılı işten hemen sonra
gönderir. Sağlık yoklaması da aynı sıklıktadır. Panelde **Ajanlar** ekranı son görülme zamanını gösterir.

Üretici ajanı ayrıca her `intervals.usage_seconds` (öntanımlı 60) saniyede giriş rollerinin oturumlarına bakar ve
bağlantı başına son okuma zamanını katalogla gönderir (ADR-0020). Sorgu metni ve veri okunmaz. DBA'ya ek iş düşmez:
genel üreticide ajan açtığı giriş rolüne kendisi gözlemci üye olur. Bu sürümden önce açılmış bağlantılarda ölçüm ilk
kimlik yenilemesiyle başlar. Evren'de E-F10 gerekir.

### İstemci sertifikası (mTLS, isteğe bağlı; ADR-0021)

Kurum PKI'si makine bağlantılarında istemci sertifikası istiyorsa açılır. Belirtecin **yerine değil yanına** gelir.
Kurum PKI'si yoksa açmayın: güvenlik kazancı yeni bir işletim yükünü karşılamaz (ADR-0021'deki tablo).

**Kim ne yapar?**

- **PKI ekibi:**
  - ajanlara ayrılmış bir CA ya da ara CA açar (genel kurum CA'sı değil);
  - her ajana `CN=esm-agent.<uygulama>.<ortam>` adlı istemci sertifikası verir (ör. `esm-agent.grc.uretim`);
  - CRL yayımlar ve sertifikaları yeniler.
- **Vekil sahibi:** ajanlar için ayrı bir dinleyici açar.
- **Uygulama ekibi:** sertifikayı ve anahtarı ajan sunucusuna koyar.
- **Panelde:** iki yönetici ayarı açar.

**Ajan dinleyicisi (nginx).** Panel dinleyicisinden ayrıdır, yalnız `/agent/` iletir:

```nginx
server {
    listen 8443 ssl;                                   # ya da ayrı ad: ajan.orkestrator.kurum.example
    server_name orkestrator.kurum.example;
    ssl_certificate     /etc/ssl/kurum/orkestrator.crt;
    ssl_certificate_key /etc/ssl/kurum/orkestrator.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_client_certificate /etc/ssl/kurum/esm-ajan-ca.pem;   # yalnız ajan CA'sı (zincir: ara + kök)
    ssl_crl /etc/ssl/kurum/esm-ajan-ca.crl;                  # PKI'nin yayımladığı CRL; yenilenince nginx -s reload
    ssl_verify_depth 2;
    ssl_verify_client optional;                        # bütün ajanlar hazır olunca: on
    client_max_body_size 1m;
    location /agent/ {
        proxy_pass http://127.0.0.1:8095;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-ESM-Client-Verify $ssl_client_verify;   # ezer: istemcinin gönderdiği geçmez
        proxy_set_header X-ESM-Client-DN $ssl_client_s_dn;
    }
    location / { return 404; }
}
```

Geçersiz, süresi dolmuş, iptal edilmiş ya da başka CA'dan sertifika sunan bağlantıyı nginx kendisi reddeder (400).
Sertifikasız bağlantı `optional` iken geçer; ona orkestratör karar verir.

**Ajan ayarı.** Anahtar 0600 olmalıdır, sahibi `esm-agent`; gevşek izinde ajan açılmaz:

```yaml
orchestrator:
  url: https://orkestrator.kurum.example:8443        # ajan dinleyicisi
  client_cert_file: /etc/esm-agent/grc-uretim/client.crt
  client_key_file: /etc/esm-agent/grc-uretim/client.key
```

`esm-agent check` şunları gösterir:

- sertifikanın adı ve bitişi;
- orkestratörün sertifikayı nasıl gördüğü ("Eşleşiyor" olmalı);
- sertifika sunulduğu hâlde orkestratör "yok" görüyorsa: ajan, sertifika istemeyen dinleyiciye bağlanıyor ya da vekil
  başlıkları yazmıyor.

**Geçiş sırası.**

1. Ajan dinleyicisi açılır. Ajanlara sertifika verilir; ajan ayarları güncellenir, ajanlar yeniden başlatılır.
2. **Ajanlar** ekranında kip satırı ve **Sertifika** sütunu görünür. Bütün ajanlar "Eşleşiyor" olana kadar beklenir.
3. **Yönetim → Ajan istemci sertifikası (mTLS)**: "Sunulan sertifika ajanla eşleşmeli" açılır. İkinci bir yönetici
   onaylar. Artık başka ajanın sertifikası reddedilir; sertifikasız ajan geçer.
4. "Ajan sertifikası zorunlu" açılır. Sertifikasız ajan 403 alır.
5. İsteğe bağlı: nginx'te `ssl_verify_client on;` yapılır. Sertifikasız bağlantı TLS'te kesilir, uygulamaya ulaşmaz.

Ayarı kapatmak gevşetmedir; yalnız güvenlik onaylayıcısı onaylar. Sertifika yenilemesinde panelde bir şey yapılmaz: ad
aynı kaldıkça yeni sertifika aynı dosya yoluna yazılır ve ajan yeniden başlatılır. Bitişe 30 gün kala **Öneriler**'de
uyarı çıkar (7 gün kala kritik). Bir ajanı hemen kesmek için panelden ajan iptal edilir ya da sertifikası CRL'e eklenir.

**Docker ile ajan** (genel bağdaştırıcı; Evren bağdaştırıcısı Evren aracına eriştiği için sunucuda önerilir):

```bash
docker run -d --name esm-agent-grc-test --restart unless-stopped --read-only --cap-drop ALL --security-opt no-new-privileges:true -v /etc/esm-agent/grc-test:/etc/esm-agent/grc-test:ro -v esm-agent-grc-test:/var/lib/esm/agent --entrypoint esm-agent esm-orchestrator:0.1.0 run --config /etc/esm-agent/grc-test/agent.yaml
```

Bu durumda ayarda `state_dir: /var/lib/esm/agent` yazılır (imajdaki 0700 dizin, birim ilk bağlandığında sahipliğini
alır). Sır dosyalarının sahibi 10001 olmalıdır.

**Durum dizini kalıcıdır, silinmez.** Ajan burada şunları tutar:

- uygulanan işler (tekrar koruması),
- yenilenen belirteç: belirteç ömrünün son üçte birinde ajan onu kendisi yeniler (ADR-0012),
- güvendiği imza anahtarları (ADR-0013).

Belirteç yenilendikten sonra `token` dosyasındaki ilk belirteç artık geçersizdir. Durum dizini kaybolursa panelden
**Ajanı yeniden kaydet** yapılır ve yeni belirteç `token` dosyasına yazılır. Ajan dosyadaki belirtecin değiştiğini görür
ve durumdaki eski belirteci kendisi atar.

---

## 7. Ağ ve güvenlik duvarı

| Kaynak | Hedef | Port | Not |
| --- | --- | --- | --- |
| Kullanıcı tarayıcıları | Ters vekil | 443/TLS | Panel |
| Her ajan | Ters vekil | 443/TLS | Ajan API'si (`/agent/v1`); ajan çeker, orkestratör ajana bağlanmaz |
| Her ajan (mTLS açıksa) | Ters vekil, ajan dinleyicisi | 8443/TLS (örnek) | İstemci sertifikasıyla ajan API'si (§6, ADR-0021) |
| Orkestratör | Kendi PostgreSQL'i | 5432/TLS | Uygulama veritabanlarına **bağlantı yok** |
| Ajan | Kendi uygulama veritabanı | 5432 | Çoğunlukla aynı makine ya da aynı ağ |
| Tüketici **veritabanı sunucusu** | Üretici veritabanı | 5432/TLS | FDW bağlantısını veritabanı sunucusu açar (uygulama sunucusu değil) |
| Orkestratör (isteğe bağlı) | Kurumun SMTP sunucusu | 587 ya da 465/TLS | E-posta bildirimi (§10) |
| Orkestratör (isteğe bağlı) | Teams iş akışı ya da webhook adresi | 443/TLS (vekil üzerinden olabilir) | Kanal bildirimi (§10); yalnız başlık ve panel bağlantısı gider |

Üretici tarafında `pg_hba` yalnız tüketici veritabanı sunucularının ağına `hostssl … scram-sha-256` izni verir. GRC'nin
compose kurulumunda bunun için isteğe bağlı FDW ağı gerekir (G-F1). Evren için E-F5 geçerlidir.

---

## 8. Bağlantıların sırası (GRC ← Evren, ITSM ← Evren, ITSM ← GRC)

Kim: bağlantıyı isteyen uygulama sahibi, sonra onaylayıcılar.

1. **Yeni bağlantı** sihirbazı:
   1. tüketici ve ortam,
   2. üretici sözleşmesi (ör. Evren `share_v1`),
   3. görünümler ve **sütunlar**,
   4. amaç; kişisel veri varsa zorunlu,
   5. özet.

   Özette sade Türkçe açıklama, ajanların çalıştıracağı SQL'in önizlemesi ve gerekecek onaylar görünür.
2. **Talebi gönder.** Onay kutusunda ilgili kişiler görür. Gerekenler: üretici sahibi; kişisel veri ya da üretim varsa
   güvenlik onaylayıcısı. Talep eden onaylayamaz.
3. Onaylar tamamlanınca iş sırası işler:
   1. üretici ajanı giriş rolünü açar ve yalnız seçilen sütunlara yetki verir,
   2. tüketici ajanı parolayı **kendisi** üretir, FDW sunucusunu, kullanıcı eşlemesini ve yalnız seçilen sütunlarla
      yabancı tabloları açar,
   3. okuyucu role `SELECT` verir.

   Parola orkestratörden geçmez; orkestratöre yalnız SCRAM doğrulayıcısı gider.
4. **Bağlantılar** → bağlantı: sağlık (yoklama), sapma ve geçmiş. Değişiklik (sütun ekle/çıkar), kimlik yenileme ve
   kesme de buradan, yine dört gözlü talep olarak yapılır.

Önerilen ilk sıra: **test ortamlarında** GRC ← Evren (`evren.ci`, `evren.ci_support`; G-F5). ITSM geldiğinde
ITSM ← Evren (`ci`, `ci_relation`) ve ITSM ← GRC (risk, kontrol). Üretim, test bir hafta sorunsuz çalıştıktan sonra.

---

## 9. Günlük işletim

**Güncelleme.**

```bash
git pull && cd deploy && docker compose up -d --build --wait
```

`prepare` göçleri uygular. Ardından `docker compose run --rm --no-deps orchestrator check` çalıştırın. Ajanlar ayrı
güncellenir. Ajan ile orkestratör aynı sürümde tutulmalıdır (işlem sözlüğü ortaktır).

**Yedekleme.** Üç şey yedeklenir:

| Ne | Nasıl | Not |
| --- | --- | --- |
| Orkestratör veritabanı | `docker compose exec -T -u postgres db pg_dump -Fc orc > orc-$(date +%F).dump` | Denetim izi, talepler, katalog; iş verisi yok |
| İmza anahtarı | `esm-keys` birimi ya da `ORC_SIGNING_KEY_FILE` | Kaybolursa kesintisiz yenileme yapılamaz: yeni anahtar üretilir ve **bütün ajanlara** yeni açık anahtar elle dağıtılır |
| Sırlar (compose) | `esm-secrets` birimi | Kaybolursa veritabanı parolası `ALTER ROLE` ile yenilenir |

Yedek dosyaları da sır gibi saklanır (`umask 077`). Yedek parola özetlerini ve denetim izini taşır; iş verisi taşımaz.

**Yedekten geri yükleme.** Denenmemiş yedek yedek sayılmaz: canlıdan önce pilot ortamda bir kez deneyin. Bu yordamı CI
her çalıştırmada sınar (`tests/test_backup.py`): zincir, bütün tabloların satır sayısı, değiştirilemezlik kuralı, parola
özetleri ve zincirin kaldığı yerden sürmesi.

```bash
docker compose stop orchestrator
docker compose exec -T -u postgres db dropdb orc
docker compose exec -T -u postgres db createdb -O orc orc
docker compose exec -T -u postgres db psql -c "REVOKE ALL ON DATABASE orc FROM PUBLIC"
docker compose exec -T -u postgres db pg_restore -d orc --exit-on-error < orc-2026-12-07.dump
docker compose run --rm --no-deps orchestrator audit verify
docker compose run --rm --no-deps orchestrator check
docker compose start orchestrator
```

- `dropdb` geri alınamaz. Önce yedeğin okunabildiğini görün: `pg_restore --list orc-2026-12-07.dump | head`.
- Kurumsal kurulumda (§3) aynı komutlar DBA tarafından, kümenin kendi araçlarıyla çalıştırılır. Nesnelerin sahibi
  yedekteki gibi `orc` rolü olur; rolün önceden var olması gerekir.
- `audit verify` "kırık" derse geri yükleme yarıda kalmış ya da yedek değiştirilmiştir. Orkestratörü açmayın; başka
  bir yedekle yeniden deneyin ve güvenlik ekibine bildirin.
- İmza anahtarı ayrı yedeklenir. Geri yüklemeden sonra `check`'teki parmak izi ajanlarınkiyle aynı olmalıdır.
- Yedek alındıktan sonra uygulanan talepler veritabanında görünmez, ama ajanlar onları uygulamıştır. Geri yüklemeden
  sonra sapma önerilerine bakın (**Öneriler**): ajanlar bir katalog turunda (öntanımlı 15 dk) farkı bildirir.

**Ayarların değiştirilmesi (dört göz, ADR-0011).** Onay politikası, öneri eşikleri ve ajan belirteci süresi
**Yönetim → Ayarlar (dört göz)** bölümünden değişir:

1. Platform yöneticisi yeni değeri ve gerekçeyi yazıp önerir.
2. Başka bir yönetici ya da güvenlik onaylayıcısı **Onay kutusu**ndan karar verir.

Gevşetmeyi (bir onayı kaldırma, eşiği büyütme, belirteç süresini uzatma) yalnız güvenlik onaylayıcısı onaylar. Öneri
beklerken ayar başka yoldan değişirse öneri "eskidi" olur ve uygulanmaz. Ortamların karışmaması ve talep edenin
onaylayamaması ayar değildir; değiştirilemez.

**Ajan belirteci** süreli (öntanımlı 90 gün) ve ajan çalıştıkça kendiliğinden yenilenir; kimsenin bir şey yapması
gerekmez. **Ajanlar** ekranı kalan günü gösterir:

- Ömrün son altıda birinde hâlâ yenilenmediyse uyarı ve "Ajan belirteci" önerisi çıkar. Ajan çalışmıyor, eski sürüm ya
  da durum dizinine yazamıyor olabilir: `esm-agent check` ve ajan günlüğüne bakın.
- Süre dolarsa ajan bağlanamaz: panelden **Ajanı yeniden kaydet** yapılır.

Belirteç sızdıysa da yeniden kayıt yapılır: eski belirteç o anda geçersiz olur.

**İmza anahtarının yenilenmesi (kesintisiz, ADR-0013).** Ajan sunucularında hiçbir şey yapılmaz. Ajanlar sıradaki
anahtarı orkestratörün mevcut anahtarla imzaladığı güven bildiriminden öğrenir. İlerleyiş **Yönetim → İmza anahtarı**
bölümünde ve `check` çıktısında görünür. Compose kurulumunda:

1. **Sıradaki anahtarı üret ve duyur.**

   ```bash
   docker compose run --rm --no-deps --entrypoint esm-orchestrator prepare keygen --out /var/lib/esm/keys/signing-2027.key
   ```

   `.env` dosyasına `ORC_SIGNING_KEY_NEXT=signing-2027.key` yazın, sonra:

   ```bash
   docker compose up -d --wait
   ```

2. **Bekle.** Bağlı bütün ajanlar sıradaki anahtarı alana kadar bekleyin (ajan başına birkaç saniye). `check` "N/N bağlı
   ajan sıradaki anahtarı aldı" der; panelde durum "Hazır" olur. Güvendiği anahtarları bildirmeyen eski sürüm ajan hazır
   sayılmaz: önce onu güncelleyin.

   ```bash
   docker compose run --rm --no-deps orchestrator check
   ```

3. **Anahtarı değiştir.** `.env` dosyasında:
   - `ORC_SIGNING_KEY=signing-2027.key` yazın,
   - `ORC_SIGNING_KEY_NEXT` satırını silin,
   - `ORC_SIGNING_KEYS_RETIRED=<eski anahtarın parmak izi>` yazın (parmak izi `check` çıktısında ve panelde).

   Sonra `docker compose up -d --wait`. Yeni işler yeni anahtarla imzalanır; ajanlar bir sonraki bağlantıda eski
   anahtarı bırakır ve ona bir daha güvenmez.
4. **Temizle.** Panelde "Eski anahtar emekliye ayrılıyor: Hazır" görününce eski anahtar dosyalarını silin.
   `ORC_SIGNING_KEYS_RETIRED` satırı `.env`'de kalır. `prepare` yalnız öntanımlı adla (`signing.key`) ve
   `ORC_SIGNING_KEY` o ad iken anahtar üretir; silinen eski anahtar yeniden üretilmez.

   ```bash
   docker compose run --rm --no-deps --entrypoint rm prepare /var/lib/esm/keys/signing.key /var/lib/esm/keys/signing.pub
   ```

Kurumsal kurulumda aynı adımlar `ORC_SIGNING_KEY_FILE`, `ORC_SIGNING_KEY_NEXT_FILE` ve `ORC_SIGNING_KEYS_RETIRED`
değişkenleriyle yapılır. Anahtar dosyasını sır kasası yazar (0600, sahibi `esm`), sonra servis yeniden başlatılır.
Tutarsız birleşimde (sıradaki anahtar mevcutla aynı, emekli listesinde kullanımdaki anahtar) sunucu açılmaz.

**Anahtar sızdıysa (acil yenileme).** Bekleme aşamasını atlayın: yeni anahtarı hemen `ORC_SIGNING_KEY` yapın ve eskisini
`ORC_SIGNING_KEYS_RETIRED`'e yazın. Sıradaki anahtarı henüz almamış ajanlar yeni işleri reddeder ("imza doğrulanamadı").
Bu ajanların sunucusunda `orchestrator.pub` yeni açık anahtarla değiştirilip ajan yeniden başlatılır. Ajanın yerel
değişmezleri, sızan anahtarla imzalanmış bir işin bile yapabileceklerini sınırlar (ADR-0002).

**Denetim ve KVKK raporları (ADR-0017).** **Denetim izi → Dışa aktar (CSV)** üç rapor verir: kişisel veri
envanteri (bugün kim, hangi kişisel sütunu, hangi amaçla, kimin onayıyla, ne zamandan beri okuyor), talep ve onay
geçmişi, denetim izi. Platform yöneticisi, denetçi ve güvenlik onaylayıcısı alabilir; her dışa aktarma denetim izine
yazılır. Dosya Türkçe Excel'de doğrudan açılır (`;` ayraç, UTF-8). Kişi adı taşıdığı için kurumun belge kuralıyla
saklanır. KVKK envanteri güncellenirken (yılda en az bir kez ve her yeni kişisel veri bağlantısından sonra) envanter
dosyası alınıp veri sorumlusunun envanterine eklenir.

**Sözleşmenin yeni sürümü (ADR-0018).** Üretici kırıcı değişikliği (sütun ya da görünüm kaldırma, tip değiştirme)
var olan paylaşım şemasında yapmaz; yeni sürüm şeması açar (`grc_share_v1` → `grc_share_v2`). Sıra:

1. Üretici yeni şemayı ve görünümlerini açar. Genel üreticide DBA, ajanın bu şemada yetki verebilmesi için bir kez üç
   satır çalıştırır. Satırları sözleşme ekranındaki **Kırıcı değişiklik mi gerekiyor?** bölümü gösterir; ajan
   sunucusunda gerçek rol adlarıyla: `esm-agent bootstrap-sql share-schema --share-schema grc_share_v2 --agent-role
   <ajan rolü> --schema-owner <şemanın sahibi>`. Ajan ayarındaki `share_schemas` (ör. `grc_share_v*`) yeni şemayı
   kapsamalı. Evren'de bu işi Evren aracı yapar (E-F9).
2. Ajan katalogu gönderince eski sözleşmenin ekranında **Sürüm geçişi** bölümü açılır. Üretici sahibi eski sürüme
   **kapanış tarihi** verir (en erken 90 gün; daha erkenini yalnız güvenlik onaylayıcısı, gerekçeyle).
3. Her tüketici **Geçişi başlat** ile yeni sürüme yeni bağlantı talebi açar. Sihirbaz eski seçimi, amacı ve rolleri
   getirir; kaldırılan ve tipi değişen sütunları gösterir. Eski bağlantı çalışmaya devam eder; yenisi ayrı yerel şemada
   (`grc_v2`) açılır.
4. Tüketici ekibi sorgularını yeni yerel şemaya taşır (en kolayı şema adını ayardan okumak; G-F8), sonra eski bağlantı
   için kesme talebi açar.
5. Eski sürümde bağlantı kalmayınca ("kullanılmayan sözleşme" önerisi) ya da kapanış tarihinden sonra üretici eski şemayı
   kaldırır.

Kapanış tarihi yaklaştıkça (60 gün, 14 gün) öneri uyarıya ve kritiğe çıkar, tüketici sahiplerine bildirilir. Orkestratör
tarih gelince hiçbir bağlantıyı kendisi kesmez.

**Yazılım malzeme listesi (SBOM, ADR-0019).** CI her koşuda CycloneDX 1.5 SBOM üretir; GitHub'da ilgili çalıştırmanın
**Artifacts** bölümünde `sbom-cyclonedx` adıyla 90 gün durur. Elle: `python tools/sbom.py --output sbom.cdx.json`.
Listede çalışma zamanı Python paketleri (sürüm, özet), derleme araçları ve taban imaj (özetiyle) vardır; taban imajın
işletim sistemi paketleri yoktur. Kurumun açık yönetimi aracı (Dependency-Track vb.) dosyayı doğrudan alır.

**Birden çok sunucu.** Orkestratör aynı veritabanına bağlı birden çok örnekle çalışabilir. Giriş denemesi sınırı,
hesap kilidi, bildirim türetme ve gönderimi örnekler arasında ortaktır (ADR-0014, ADR-0016). Yük dengeleyicide yapışkan
oturum gerekmez: oturum veritabanındadır.

**İzleme (ADR-0025).** İki katman vardır:

- **Yaşam yoklaması:** `GET /api/health`. Süreç ayakta ve veritabanına ulaşıyor. Yük dengeleyici ve Docker'ın sağlık
  denetimi içindir.
- **Durum:** `esm-orchestrator check --json`. İzleme sistemi bunu orkestratör sunucusunda, 5 dakikada bir çalıştırır.
  Yeni bir ağ ucu açılmaz. Komut yalnız okur.

```bash
docker compose exec -T orchestrator esm-orchestrator check --json
```

Kurumsal kurulumda (§3) aynı ayar dosyasıyla, `esm` kullanıcısı olarak:

```bash
sudo systemd-run --quiet --wait --collect --pipe -p User=esm -p EnvironmentFile=/etc/esm-orchestrator/orchestrator.env /opt/esm-orchestrator/bin/esm-orchestrator check --json
```

İzleme ajanına `sudoers`'ta yalnız bu komut için izin verin. Ayarlar komut satırına yazılmaz, süreç listesinde görünmez.

Çıktıda bakılacak alanlar:

| Alan | Anlamı | Önerilen kural |
| --- | --- | --- |
| `status` | `ok`, `warning` ya da `critical` | `critical` → nöbetçiye; `warning` → iş saatinde |
| `exit_code` | Kurulumun hazırlığı: 0 hazır, 1 eksik (✗), 2 açılamaz | 2 → nöbetçiye (orkestratör veritabanına ulaşamıyor) |
| `items[].key` | Satırın anahtarı: `worker`, `suggestion_critical`, `channel_webhook`, `audit`, `checklist` … | Ayrı ayrı tetik gerekiyorsa |
| `operations` | Sayılar: işçinin yaşı, açık kritik/uyarı önerisi, kanal başına bekleyen ve ölü ileti, bağlı ajan | Grafik için |

İşletim satırları (`!!` kritik, `!` uyarı) çıkış kodunu değiştirmez: bir bağlantının düşmesi kurulumu "eksik" yapmaz.
Kritik satırlar şunlardır:

- açık kritik öneri (bağlantı sağlığı, ajan, belirteç ya da sertifika süresi, kırıcı değişiklik, sahipsiz bağlantı);
- arka plan işçisinin son turunun başarısız olması;
- işçinin eşikten uzun süre tur tamamlamaması (aralığın üç katı, en az 10 dakika; işçi kapalıysa 15 dakika).

Bildirim kanalı bozulursa (`channel_*` uyarısı) e-posta ve Teams iletileri gitmez. İzleme ikinci kanaldır.

Bir uyarıyı izlemede susturmanın yolu, öneriyi panelde gerekçeyle kapatmaktır. Kapatma denetim izinde kalır.

Örnek: Zabbix ajanı.

```text
UserParameter=esm.orchestrator.check,docker compose -f /opt/esm/deploy/compose.yaml exec -T orchestrator esm-orchestrator check --json
```

Öğenin ön işlemesinde JSONPath `$.status` ve `$.operations.suggestions.critical` kullanılır.

Çıktıda parola, belirteç, anahtar, öneri metni ve sütun adı yoktur. Öneri türü ve uygulama adı, ilk kurulum uyarılarında
da kullanıcı adları vardır. Çıktıyı yalnız platform ekibinin izleme alanında tutun.

Panelde **Genel bakış** sorunlu bağlantıları ve kritik önerileri gösterir. **Ajanlar** ekranı son görülme zamanını,
**Yönetim → Bildirim kanalları** arka plan işçisinin son başarılı turunu gösterir. Günlüklerde parola, belirteç ve
bağlantı adresi yoktur.

---

## 10. Bildirimler ve sızmış parola listesi

İkisi de isteğe bağlıdır; orkestratör onlarsız da çalışır. `check` eksik olanı `!` ile gösterir.

### Bildirimler (ADR-0014)

**Ne bildirilir, kime?**

| Konu | Kime | Bağlantı |
| --- | --- | --- |
| Kararını bekleyen talep | Onaylayabilecek kişiler (talep eden değil) | Talep |
| Kararını bekleyen ayar değişikliği | Karar verebilecek kişiler (öneren değil; gevşetmede yalnız güvenlik onaylayıcısı) | Onay kutusu |
| Kritik öneri, başarısız talep, ajan belirteci uyarısı | Platform yöneticileri ve ilgili uygulamanın sahipleri | Öneriler ya da talep |
| İmza anahtarı yenilemesinde sıradaki adımın zamanı geldi (§9) | Platform yöneticileri | Yönetim |

Konu kapanınca (karar verildi, sorun giderildi) bildirim kendiliğinden kapanır; aynı konu için ikinci bildirim gelmez.
Bildirim yalnız kısa başlık ve panel bağlantısı taşır: talep gerekçesi, sütun adı, sır ve iş verisi taşımaz. Ayrıntı
oturum açınca panelde görünür.

**Kanallar.** Panel kutusu (başlıktaki **Bildirimler**) her zaman çalışır. E-posta ve webhook kurumun altyapısıdır;
adresleri ve parolaları kurum verir, panelde gösterilmez:

- **E-posta (SMTP).** Kişiye, panelde kayıtlı adresine gider (**Yönetim → Kullanıcılar → E-posta**). Kişi
  **Bildirimler** sayfasından e-postayı kapatabilir. Bağlantı `starttls` (587) ya da `tls` (465) ile şifrelidir;
  sunucu STARTTLS sunmazsa ileti düz metinle gönderilmez. `none` yalnız aynı makinedeki aktarıcıya (127.0.0.1) izinlidir.
- **Webhook.** Ekibin kanalına, kişisiz biçimde gider. `teams`: Microsoft Teams iş akışının ("Workflows", webhook
  isteği alındığında) adresine Adaptive Card. `generic`: JSON; `ORC_WEBHOOK_SECRET_FILE` verilirse
  `X-ESM-Signature: sha256=HMAC(sır, zaman + "." + gövde)` ve `X-ESM-Timestamp` başlıkları eklenir. Yalnız `https://`;
  yönlendirme izlenmez. Kurumun vekil sunucusu `HTTPS_PROXY` ile verilir.

**Compose kurulumunda** kurum dosyaları `deploy/kurum/` dizinine konur (sahibi 10001, 0600), `.env`'e yalnız dosya
adları yazılır. Aşağıdaki adresler örnektir; kurumunuzunkileri yazın:

```bash
sudo install -o 10001 -g 10001 -m 0600 /guvenli/yer/smtp_password deploy/kurum/smtp_password
```

```bash
sudo install -o 10001 -g 10001 -m 0600 /guvenli/yer/webhook_url deploy/kurum/webhook_url
```

```ini
# deploy/.env
ORC_SMTP_HOST=smtp.kurum.example
ORC_SMTP_FROM=esm-orkestrator@kurum.example
ORC_SMTP_USERNAME=esm-orkestrator
ORC_SMTP_PASSWORD_FILENAME=smtp_password
ORC_WEBHOOK_FORMAT=teams
ORC_WEBHOOK_URL_FILENAME=webhook_url
```

```bash
docker compose up -d --wait && docker compose run --rm --no-deps orchestrator check
```

Kurumsal kurulumda aynı değişkenler `orchestrator.env`'e (§3), dosyalar sır kasasına yazılır (0600, sahibi `esm`).
Ardından **Yönetim → Bildirim kanalları → Deneme bildirimi gönder** her kanalın sonucunu hemen gösterir.

**Teslim ve yeniden deneme.** Sunucunun içindeki işçi her 30 saniyede bir önerileri ve bildirimleri günceller, giden
kutusunu gönderir. Gönderilemeyen ileti 1, 2, 4 … 64 dakika arayla 8 kez denenir, sonra "gönderilemedi" olur.
**Yönetim → Bildirim kanalları** sayıları ve son hatayı gösterir; hata yalnız durum kodudur ("SMTP 535", "HTTP 403").
Birden çok sunucu çalışırken bir ileti bir kez gönderilir. İşçiyi kapatıp (`ORC_NOTIFY_INTERVAL_SECONDS=0`) ayrı bir
zamanlayıcıyla da çalıştırabilirsiniz:

```bash
esm-orchestrator notify run
```

**Güvenlik duvarı.** Orkestratörden yalnız kurumun SMTP sunucusuna (587/465) ve webhook adresine (443, gerekirse vekil
üzerinden) çıkış açılır.

### Sızmış parola listesi (ADR-0015, ASVS 2.1.7)

Yeni parola (kullanıcı ekleme, sıfırlama, değiştirme) ve girişteki parola, bilinen veri sızıntılarında yayımlanmış
parolaların listesine karşı denetlenir. Dışarıya istek gitmez: liste sunucudaki bir dosyadır, orkestratör içinde ikili
arama yapar (dosya çok büyük olabilir; okunan birkaç satırdır).

- **Biçim:** her satırda büyük harfli SHA-1 özeti, isteğe bağlı `:sayı`, özete göre sıralı. Have I Been Pwned "Pwned
  Passwords" listesinin **SHA-1, ordered by hash** sürümü bu biçimdedir. Kurum kendi listesini aynı biçimde üretebilir.
- **İndirme kurumun işidir** (internete çıkabilen bir makinede, kurumun onayladığı araçla). Dosya sır değildir; 0644
  olabilir.
- **Yerleştirme:** compose'da `deploy/kurum/` dizinine koyup `.env`'e `ORC_BREACHED_FILENAME=<dosya adı>`; kurumsal
  kurulumda `ORC_BREACHED_PASSWORDS_FILE=/yol/liste.txt`. Biçimi bozuk ya da sırasız liste sunucuyu açtırmaz (yanlış
  dosya denetimi sessizce kapatmasın). Liste yerinde güncellenebilir; yeniden başlatmak gerekmez.
- **Girişte listede çıkan parola:** kişi girer ama parolasını değiştirmeden ilerleyemez; ekranda nedeni yazar, denetim
  izine "Parola sızmış listede çıktı" düşer.
- **Liste okunamazsa:** yeni parola kabul edilmez ("denetlenemiyor; yöneticiye bildirin"); giriş engellenmez.

---

## 11. Sorun giderme

| Belirti | Neden | Çözüm |
| --- | --- | --- |
| `… başkalarınca okunabiliyor; chmod 600` | Sır dosyası grup ya da herkesçe okunabiliyor | `chmod 600` ve sahibini düzeltin |
| `Üretim kipinde ORC_PUBLIC_URL https:// ile başlamalı` | Adres `http://` | Ters vekil kurun, adresi `https://` yapın |
| `check`: "İmza anahtarı yok" | `ORC_SIGNING_KEY_FILE` verilmemiş | `esm-orchestrator keygen --out …` ve değişkeni ayarlayın |
| Ajan: `orchestrator.url https:// ile başlamalı` | Ajan ayarında `http://` | Yalnız `127.0.0.1` ya da `localhost` için `http` kabul edilir |
| Ajan: "imza doğrulanamadı" | Ajandaki `orchestrator.pub` başka anahtara ait ya da ajan anahtar yenilemesini kaçırdı | Paneldeki açık anahtarı ve parmak izini yeniden alın (§9, acil yenileme) |
| Ajan: "Ajan belirtecinin süresi doldu" | Ajan belirteci zamanında yenileyemedi (uzun süre kapalı kaldı, durum dizini silindi) | Panelden **Ajanı yeniden kaydet**; yeni belirteci `token` dosyasına yazın |
| Ajan: "Ajan belirteci geçersiz ya da iptal edilmiş" yenilemeden hemen sonra | Durum dizini silinmiş ya da yazılamıyor, ajan eski belirteci kullanıyor | Durum dizininin izinlerini düzeltin; gerekirse yeniden kayıt |
| `check`: "Anahtar yenileme: 2/3 bağlı ajan…" ilerlemiyor | Bir ajan kapalı ya da eski sürüm | Panelde **Yönetim → İmza anahtarı** hangi ajan olduğunu gösterir; ajanı açın ya da güncelleyin |
| Sunucu açılmıyor: "Emekli listesinde kullanımdaki anahtar var" | Yenilemenin 3. adımında `ORC_SIGNING_KEY` değişmeden emekli listesi yazıldı | Önce `ORC_SIGNING_KEY`'i yeni anahtara çevirin |
| Ayar önerisi "Eskidi" | Öneri beklerken ayar başka bir öneriyle değişti | Güncel değere göre yeniden önerin |
| FDW: `permission denied for schema share_v1` | Evren'in açtığı rol okuyucu grubunun yetkisini almıyor | E-F8 (Evren) |
| FDW: `password is required` | Kullanıcı eşlemesinde parola yok ya da süper kullanıcı olmayan rol için sertifikalı eşleme | Kimlik yenileme talebi; sertifikalı eşleme süper kullanıcı ister (ADR-0003) |
| Bağlantı "sağlıksız", sapma: "sütun yetkisi yok" | Üreticide yetki elle değiştirilmiş | Öneri ekranındaki eylemle ya da kimlik yenileme ve değişiklik talebiyle onarın |
| Sapma: "sapma denetimi bir sonraki katalogda" | Bağlantı değişti, tüketici kataloğu henüz gelmedi | Bekleyin (en geç 15 dk) ya da ajanda `esm-agent once --config …` |
| Giriş: "Giriş başarısız." ve sonra kilit | 5 hatalı deneme (15 dk kilit) | Bekleyin ya da yönetici parolayı sıfırlasın |
| Giriş: "Çok fazla giriş denemesi" (429) | Aynı ağdan 5 dakikada 20'den çok deneme; NAT ya da vekil arkasındaki çok kullanıcı tek adres görünüyor olabilir | `Retry-After` kadar bekleyin. Vekilin `X-Forwarded-For`'u doğru ilettiğini ve `ORC_TRUSTED_PROXY`'yi denetleyin; gerekirse `ORC_LOGIN_ATTEMPTS_PER_IP` |
| Dışa aktarılan CSV'de hücre `'=` ile başlıyor | Formül enjeksiyonuna karşı kaçış (ADR-0017) | Bilinçli; metin olduğu gibi okunur |
| Sunucu açılmıyor: "ORC_BREACHED_PASSWORDS_FILE: … biçimi" ya da "sıralı değil" | Liste NTLM ya da "ordered by count" sürümü, ya da sıkıştırılmış | SHA-1 "ordered by hash" sürümünü açılmış metin olarak koyun (§10) |
| "Parola şu an sızmış parola listesine karşı denetlenemiyor" | Liste dosyası silindi ya da okunamıyor | Dosyayı ve izinlerini düzeltin; `check` |
| Deneme bildirimi: "Gönderilemedi: SMTP 535" | SMTP kullanıcı adı ya da parolası yanlış | `smtp_password` dosyasını ve `ORC_SMTP_USERNAME`'i düzeltin, yeniden başlatın |
| Deneme bildirimi: "TLS hatası" | SMTP/webhook sertifikası kurum içi CA ile imzalı | `ORC_NOTIFY_CA_FILE` ile kurum CA paketini verin |
| Deneme bildirimi: "HTTP 302 (yönlendirme izlenmez)" ya da "HTTP 404" | Webhook adresi eskimiş ya da yanlış | Teams iş akışındaki adresi yeniden kopyalayıp `webhook_url` dosyasına yazın |
| Kapanış tarihi: "en erken … olabilir" | Tüketicilere en az 90 gün tanınır (ADR-0018) | Daha uzak tarih verin; güvenlik gerekçesiyle erken kapanışı güvenlik onaylayıcısı verir |
| Kapanış tarihi: "Önce yeni sürüm yayımlanmalı" | Aynı taban adlı daha yeni sürüm katalogda yok | Yeni şemayı açın, ajan ayarındaki `share_schemas` kapsasın, katalog gönderilsin |
| Yeni sürüm bağlantısı yoklamada "permission denied for schema grc_share_v2" | DBA yeni şema için ajan yetki satırlarını çalıştırmadı (Evren'de: E-F9 yok) | Sözleşme ekranındaki satırları çalıştırın; talebi yeniden deneyin |
| Bağlantı ekranında "Son okuma: Ölçülmüyor: üretici ajanı oturum zamanlarını göremiyor" | Bağlantı bu sürümden önce kuruldu (ajan giriş rolüne gözlemci üye değil) ya da Evren'de E-F10 yok | Kimlik yenileme talebi açın (genel üretici); Evren için E-F10 |
| "Son okuma: Ölçülmüyor (üretici ajanı bildirmedi)" | Üretici ajanı eski sürüm ya da çevrimdışı | Ajanı güncelleyin; **Ajanlar** ekranında son görülmeye bakın |
| "N gündür okuma görülmedi" ama tüketici kullandığını söylüyor | Kısa süren oturumlar (ör. dakikalık iş) örnekler arasında kalıyor | Öneriyi gerekçeyle kapatın; gerekirse `usage_seconds`'ı küçültün (en az 10) |
| Ajan: "403 … Ajan sertifikası zorunlu; ajan sertifikasız bağlandı" | mTLS zorunlu; ajan ayarında sertifika yok ya da ajan panel dinleyicisine (443) bağlanıyor | `client_cert_file`/`client_key_file` ekleyin; `orchestrator.url` ajan dinleyicisini göstersin (§6) |
| Ajan: "403 … Sertifikanın adı (…) bu ajanınki değil" | Başka ajanın sertifikası ya da ad kuralına uymayan sertifika | PKI'den `CN=esm-agent.<uygulama>.<ortam>` adlı sertifika isteyin |
| Ajan: "400" ya da "orkestratöre ulaşılamadı: SSLError" ajan dinleyicisinde | Sertifika ajan CA'sından değil, süresi dolmuş ya da CRL'de; anahtar sertifikayla eşleşmiyor | `esm-agent check`; nginx hata günlüğünde `client SSL certificate verify error` satırına bakın |
| `check`: "Sertifika sunuluyor ama orkestratöre ulaşmıyor" | Ajan sertifika istemeyen dinleyiciye bağlanıyor ya da vekil `X-ESM-Client-*` başlıklarını yazmıyor | Ajan dinleyicisinin adresini ve §6'daki nginx satırlarını denetleyin; `ORC_TRUSTED_PROXY` vekilin adresi olmalı |
| E-posta gelmiyor, panelde bildirim var | Kişinin adresi yok ya da kişi e-postayı kapattı | **Yönetim → Kullanıcılar → E-posta**; kişi **Bildirimler** sayfasında tercihini görür |
| Sözleşmede sütunun kaynağı "önceki sınıf korunuyor"; üretici daha düşük sınıf bildiriyor | Kişisel ya da kısıtlı sınıftan düşüş güvenlik onayı bekliyor ya da reddedildi (ADR-0022) | **Onay kutusu → Veri sınıfı düşürmeleri** (güvenlik onaylayıcısı); reddedildiyse beyanı üretici sahibiyle konuşun. Onaylanana kadar eski sınıf geçerlidir |
| Veri sınıfını düşürünce "onaya gönderildi" çıkıyor, sınıf değişmiyor | Kişisel ya da kısıtlı sınıftan düşürme dört gözlüdür | Öneren dışında bir güvenlik onaylayıcısı karar verir; öneren geri çekebilir |
| Yönetimde "Dört göz tıkalı" satırı; girişte "Dört göz N durumda tıkalı" uyarısı | Bazı talepleri bugünkü kişilerle kimse onaylayamaz: uygulamanın sahibi yok, tek sahip kendi talebini açıyor ve güvenlik onaylayıcısı yok, ya da tek güvenlik onaylayıcısı kendi talebini açıyor. Demo hesaplar sayılmaz | Satırdaki **Ne yapmalı** önerisini uygulayın (sahip ya da onaylayıcı atayın). `check` aynı satırları gösterir |
| `check`: "!! Arka plan işçisinin son turu başarısız (…)"; girişte aynı uyarı | Öneri motoru ya da bildirim turu hata veriyor (parantezdeki hata türü). Öneriler ve bildirimler güncellenmiyor | Orkestratör günlüğünde "Bildirim turu tamamlanamadı" satırına bakın; çoğunlukla veritabanı bağlantısı ya da kanal ayarıdır. Düzelince bir sonraki turda uyarı kendiliğinden kalkar |
| `check`: "!! Arka plan işçisi N dk tur tamamlamadı" | Sunucu kapalı ya da asılı; işçi kapalıysa (`ORC_NOTIFY_INTERVAL_SECONDS=0`) `notify run` zamanlayıcısı çalışmıyor | `docker compose ps`, sunucu günlüğü; zamanlayıcı kullanılıyorsa `systemctl list-timers` |
| `check`: "! Üretim kontrol listesi: N/10 tamam" | Orkestratörün kendi verisinden görebildiği canlı maddelerinden biri eksik (kip, demo hesap, `sslmode`, anahtar yenilemesi, bildirim denemesi, ajanlar, KVKK dışa aktarımı) | Altındaki `- Eksik:` satırının okla gösterdiği işi yapın; liste bir sonraki `check`'te ve panelde kendiliğinden güncellenir |
| Sahibin verdiği sınıf kendiliğinden kalktı; sütunda "sahip kararı (…) kalktı: kaynak daha sıkı sınıf bildirdi" | Üretici sütunu, sahibin karar verdiği andakinden daha sıkı beyan etti ya da tahmin sıkılaştı (ADR-0023) | Bu bilinçli bir sıkılaştırmadır; denetim izinde "Sahip kararı kalktı" kaydı vardır. Yeniden düşürmek gerekiyorsa sahibe ve güvenlik onaylayıcısına gerekçeyle sorun; düşüş dört gözlüdür |

---

## 12. Yerel deneme (geliştirici)

```bash
python3.12 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements/dev.txt -r requirements/build.txt
```

```bash
.venv/bin/pip install --no-deps --no-build-isolation -e .
```

```bash
ORC_DEV_PG=postgresql://postgres:<parola>@127.0.0.1:5432/postgres .venv/bin/python -m esm_orchestrator.tools.dev
```

Geliştirme sunucusu `http://127.0.0.1:8095`'te açılır. Tohum verileri şunlardır:

- Evren'in gerçek `share_v1` sözleşmesi,
- önerilen `grc_share_v1`,
- ITSM,
- `yonetici` ve `demo.onayci` hesapları; parolaları `.dev/` altında 0600 dosyalarda.

Testler:

```bash
ORC_TEST_PG=postgresql://postgres:<parola>@127.0.0.1:5432/postgres .venv/bin/python -m pytest
```

Bu komut gerçek `postgres_fdw` ile uçtan uca testleri ve Node ile Playwright varsa tarayıcı testini de çalıştırır.
