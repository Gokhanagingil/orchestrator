# Mimari

ESM Orkestratör, uygulamalar arası PostgreSQL FDW bağlantılarının **denetim düzlemidir**. Veri düzlemi (FDW sorguları)
orkestratörden geçmez: tüketici veritabanı üretici veritabanına doğrudan bağlanır. Kararlar `docs/adr/`.

## Bileşenler

```
                       ┌──────────────────────────────────────────────┐
  Tarayıcı (HTTPS) ───▶│ ESM Orkestratör                               │
                       │  arayüz (derlemesiz) · API (FastAPI)          │
                       │  çekirdek: katalog, sözleşme, abonelik,       │
                       │  onay, plan + imza, sapma, öneri, katılım     │
                       │  orc veritabanı (PostgreSQL) · denetim izi    │
                       └──────────────▲───────────────▲───────────────┘
                     yalnız dışarı    │ HTTPS         │ HTTPS   (ajan belirteci; plan Ed25519 imzalı)
                     doğru bağlantı   │               │
              ┌───────────────────────┴──┐       ┌────┴────────────────────────┐
              │ esm-agent (Evren tarafı) │       │ esm-agent (GRC tarafı)       │
              │ üretici bağdaştırıcısı   │       │ tüketici bağdaştırıcısı      │
              └───────────┬──────────────┘       └────────────┬─────────────────┘
                          │ yerel yönetici rolü                │ yerel yönetici rolü
                  ┌───────▼────────┐   postgres_fdw (TLS)  ┌───▼────────────┐
                  │ Evren PG       │◀──────────────────────│ GRC PG         │
                  │ share_v1       │  esm_share_grc rolü   │ evren.* yabancı│
                  └────────────────┘                       │ tablolar       │
                                                           └────────────────┘
```

| Bileşen | Görev | Teknoloji |
| --- | --- | --- |
| Arayüz | Genel bakış haritası, uygulamalar, veri kataloğu, bağlantılar, sihirbaz, onaylar, öneriler, katılım, ajanlar, denetim izi | Derlemesiz ES modülleri, CSP `script-src 'self'` |
| API | Oturum, yetki, CSRF; katalog, talep, onay, plan, ajan uçları | FastAPI |
| Çekirdek (`esm_orchestrator.core`) | Saf alan mantığı: doğrulama, plan, Türkçe açıklama, SQL önizleme, sapma, öneri, katılım analizi, veri sınıfı tahmini | Python, G/Ç yok |
| Orkestratör veritabanı | İstenen durum, talepler, işler, anlık görüntüler, öneriler, denetim izi | PostgreSQL 16 (`orc` şeması) |
| Ajan (`esm_agent`) | Planı doğrular ve uygular, katalog anlık görüntüsü, sağlık ölçümü ve (üreticide) bağlantı başına son okuma zamanı gönderir (ADR-0020) | Python, psycopg, cryptography |
| Bildirim işçisi (ADR-0014) | Sunucu içinde arka plan görevi: öneri motorunu ve bildirimleri yeniler, giden kutusunu kurumun SMTP sunucusuna ve Teams/webhook adresine gönderir (orkestratörden dışarı giden tek bağlantı); hakkı dolmuş deneme sınırı satırlarını siler (ADR-0016) | Standart kitaplık (`smtplib`, `urllib`) |

## Akışlar

### 1. Bağlantı kurma (SCRAM, ADR-0003)

```
Talep eden        Orkestratör                Tüketici ajanı (GRC)        Üretici ajanı (Evren/generic)
   │ sihirbaz ──────▶│ talep (taslak→onayda)
   │                 │◀── onaylar (dört göz)
   │                 │ plan üret + imzala
   │                 │ iş 1: tüketici/hazırla ─────▶│ parola üret, kullanıcı eşlemesi,
   │                 │◀──────── SCRAM doğrulayıcı ───│ yabancı sunucu
   │                 │ iş 2: üretici/uygula ──────────────────────────────────▶│ giriş rolü (doğrulayıcı),
   │                 │◀───────────────────────────────────────────── sonuç ───│ USAGE + sütun SELECT
   │                 │ iş 3: tüketici/tamamla ──────▶│ yabancı tablolar, SELECT,
   │                 │◀──────────── sonuç + yoklama ──│ yoklama sorgusu
   │◀── "Etkin" ─────│
```

Her iş tek veritabanı işleminde uygulanır; hata varsa o taraf hiçbir şey değiştirmez ve iş "başarısız" olur, gerekçesi
sade Türkçeyle panelde görünür. Yeniden deneme aynı imzalı planla değil yeni bir işle yapılır.

### 2. Katalog ve öneri döngüsü

1. Ajan belirli aralıkla (öntanımlı 5 dk) kendi veritabanının katalog anlık görüntüsünü gönderir: üreticide paylaşım
   şemalarındaki görünümler/sütunlar/tipler/açıklamalar; tüketicide yönetilen yabancı sunucu, tablo ve sütunlar; her iki
   tarafta PostgreSQL sürümü, `postgres_fdw`, ajan rolünün yetkileri, uygulama rolünün ayrıcalıkları.
2. Orkestratör bir önceki anlık görüntüyle farkı çıkarır (eklenen/kaldırılan görünüm ve sütun, tip değişikliği).
3. Öneri kuralları çalışır: yeni sütun → okuyan tüketicilere "bu sütunu da alın"; kaldırılan sütun → kırık abonelikler;
   yeni sözleşme sürümü → geçiş; sapma → "yeniden uygula"; sertifika/parola yaşı → döndürme; havuz > bağlantı sınırı → uyarı.
4. Öneri kabul edilirse sihirbaz hazır dolu açılır; reddedilen öneri gerekçesiyle kapanır ve aynı parmak iziyle yeniden
   açılmaz.
5. Yeni sözleşme sürümü (ADR-0018): üretici `…_v2` şemasını yayımlayınca geçiş yardımcısı eski sürümdeki bağlantıları,
   sütun eşlemesini ve "yeni bağlantı" taslağını gösterir (salt okunur). Yeni bağlantı ayrı giriş rolü
   (`esm_share_<tüketici>_v2`), ayrı yabancı sunucu (`esm_<üretici>_v2`) ve ayrı yerel şemayla eskisinin yanında açılır;
   tüketici sorgularını taşıyınca eskisi kesilir. Kapanış tarihi yaklaştıkça öneri uyarıya ve kritiğe çıkar.

### 3. Yeni uygulamanın katılımı

Sihirbaz uygulamanın ne ürettiğini, neyi okumak istediğini, veritabanını, ağını ve ortamlarını sorar. Çekirdek bundan bir
hazırlık raporu üretir: eksikler (ör. PostgreSQL sürümü, ağ, uygulama rolünün süper kullanıcı olması), riskler, önerilen
paylaşım şeması iskeleti, tek seferlik DBA kurulum betiği ve ajan ayar dosyası. Ajan ilk anlık görüntüsünü gönderince rapor
gerçek veriyle yeniden değerlendirilir.

## Veri modeli (özet)

| Tablo | Anlamı |
| --- | --- |
| `app` | Uygulama: anahtar, ad, açıklama, sahip grubu, durum (planlanan/etkin/emekli) |
| `environment` | Ortam: anahtar, ad, üretim mi |
| `app_instance` | Uygulama × ortam: veritabanı adresi ve adı, ajan, son anlık görüntü |
| `agent` | Ajan: belirteç özeti, son görülme, sürüm, yetenekler, onay kipi |
| `contract`, `contract_object`, `contract_column` | Sözleşme (paylaşım şeması ve sürümü), görünümler, sütunlar, veri sınıfı; eskiyen sürümün kapanış tarihi ve notu (ADR-0018) |
| `subscription`, `subscription_column` | Abonelik (bağlantı) ve seçilen sütunlar |
| `change_request`, `approval` | Talep, onaylar |
| `job` | Ajana giden imzalı iş, durum, sonuç |
| `catalog_snapshot` | Ajanın gönderdiği katalog |
| `probe` | Bağlantı yoklaması: başarı, gecikme, hata sınıfı |
| `suggestion` | Öneri: tür, önem, gerekçe, parmak izi, durum |
| `onboarding` | Katılım analizi: yanıtlar, rapor |
| `audit_event` | Zincirli denetim izi (yalnız eklenir) |
| `notification`, `notification_outbox` | Kişinin panel bildirimleri (konu başına bir); e-posta ve webhook giden kutusu (yeniden deneme) |
| `rate_limit` | Paylaşımlı deneme sınırı (giriş: istemci ağı, parola değiştirme: kullanıcı); anahtar başına tek satır, hakkı dolunca silinir (ADR-0016) |
| `user_account`, `user_role`, `app_owner`, `web_session` | Yerel kimlik, roller, uygulama sahipliği, oturum |

## Bağımlılık yönü

`core` hiçbir şeye bağımlı değildir. `api` ve `store` `core`'u kullanır. `esm_agent` `core`'dan yalnız ortak sözleşmeyi
(işlem türleri, ad kuralları, imza biçimi) alır; sunucu kodunu içe aktarmaz.
