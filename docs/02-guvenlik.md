# Güvenlik ve tehdit modeli

Hedef: OWASP ASVS Seviye 2. Bu belge yeni bir dış arayüz eklendiğinde güncellenir (CLAUDE.md). Son güncelleme:
06.12.2026 (Adım 3: panel API'si).

## Korunan varlıklar

| Varlık | Nerede | Neden değerli |
| --- | --- | --- |
| Uygulama veritabanlarındaki iş verisi | Evren, GRC, ITSM veritabanları | Asıl hedef; orkestratör buna hiç dokunmaz (ADR-0001, 0002) |
| FDW parolaları | Yalnız tüketici veritabanının kullanıcı eşlemesinde | Orkestratörden hiç geçmez; yalnız SCRAM doğrulayıcısı geçer (ADR-0003) |
| Plan imza anahtarı (Ed25519) | Orkestratör sunucusunda dosya | Ele geçerse ajanlara sahte iş imzalanabilir; ajan yerel değişmezleri yine de sınırlar |
| Panel hesapları ve oturumlar | `orc.user_account`, `orc.web_session` | Onay yetkisi; parola scrypt, oturum yalnız özetle |
| Denetim izi | `orc.audit_event` | Kim neyi onayladı; zincirli, yalnız eklenir |
| Orkestratör veritabanı adresi | `ORC_DATABASE_URL_FILE` (0600) | Sır; ortam değişkeni ve depo dışında |

## Tehditler ve önlemler (panel API'si)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Parola deneme, kullanıcı adı keşfi | scrypt, hesap kilidi (5/15 dk), IP başına sınır, tek tip ileti, sahte doğrulama | `test_wrong_password_lockout_and_generic_message`, `test_rate_limit_per_ip` |
| Oturum çalma, sabitleme | HttpOnly + Secure + `__Host-` + SameSite=Strict; girişte ve parola değişiminde yeni belirteç; boşta/toplam süre | `test_login_cookie_csrf_and_origin`, `test_admin_creates_user_who_must_change_password` |
| CSRF | SameSite=Strict + türetilmiş başlık belirteci + Origin / Sec-Fetch-Site denetimi | `test_login_cookie_csrf_and_origin` |
| XSS | CSP `script-src 'self'`, satır içi betik/stil yok, arayüzde `innerHTML` yasak (Adım 5 testleri) | `test_health_and_security_headers` |
| Yetki aşımı (yatay/dikey) | Her uçta rol ve uygulama sahipliği denetimi; talep eden onaylayamaz; sınıfı yalnız üretici sahibi değiştirir | `test_viewer_permissions`, `test_four_eyes_flow_with_demo_approver`, `test_catalog_contracts_and_classification` |
| Onay atlatma, yarış | Talep anında plan/açıklama/gereksinim donar; bağlantı başına tek açık talep (veritabanı dizini); kişi başına tek karar | `test_four_eyes_flow_with_demo_approver`, `test_distinct_approvers_policy_keeps_request_pending` |
| Denetim izinin değiştirilmesi | Tetikleyiciyle yalnız eklenir; hash zinciri; `esm-orchestrator audit verify` | `test_audit_chain_detects_tampering`, `test_audit_and_approval_are_append_only` |
| Sırrın günlüğe/denetim izine düşmesi | Ayrıntıda sır çağrıştıran anahtarlar `[gizli]`; komut satırı parola yazdırmaz | `test_audit_never_stores_passwords`, `test_cli_demo_account_and_check` |
| SQL enjeksiyonu | Bütün sorgular parametreli; tanımlayıcılar `sql.Identifier` + ad doğrulaması; tip izin listesi | `test_ops_rejects`, `test_ops_types_rejected` |
| Kaynak tüketimi | Gövde 1 MB; liste uçlarında üst sınır; veritabanı sorgu zaman aşımı 15 sn | `test_body_limit` |
| Bilgi sızıntısı | Beklenmeyen hatada iç ayrıntı yok, istek numarası var; sunucu sürüm başlığı yok; üretimde API belgesi kapalı | elle doğrulandı (Adım 3) |
| Test verisinin üretime sızması | Ortamlar karışmaz (kodda; panelden kapatılamaz) | `test_env_mix_is_always_an_error` |
| Demo hesabının canlıda unutulması | Üretimde `ORC_ALLOW_DEMO=1` olmadan giriş yok; panel ve `check` uyarır; onaylarda "demo" işareti | `test_demo_account_can_be_disabled` |

## Bilinen sınırlar (YOL_HARITASI'nda)

- Kurumsal kimlik sağlayıcısı (OIDC) ve çok etkenli doğrulama henüz yok; yerel hesaplar.
- Giriş hız sınırı süreç içi; birden çok örnekte paylaşımlı sınır gerekir.
- Onay politikasının panelden değiştirilmesi (dört gözlü) henüz yok; politika veritabanı ayarıyla değişir.
- Veri sınıfını düşürmek (kişisel → iç) üretici sahibinin tek kararıdır; denetim izinde "sınıf düşürüldü" diye işaretlenir.
  Güvenlik onayına bağlanması önerilir.
