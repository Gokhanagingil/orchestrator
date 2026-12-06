# Güvenlik ve tehdit modeli

Hedef: OWASP ASVS Seviye 2. Bu belge yeni bir dış arayüz eklendiğinde güncellenir (CLAUDE.md). Son güncelleme:
06.12.2026 (Adım 5–6: arayüz, öneri, sağlık ve katılım uçları).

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
| XSS | CSP `script-src 'self'`; arayüz DOM'u yalnız `createElement`/`textContent` ile kurar; `innerHTML`, `eval`, satır içi betik/stil/olay özniteliği ve dış kaynak yok (statik denetim); sunucu verisi asla HTML olarak yorumlanmaz | `test_health_and_security_headers`, `test_ui_has_no_html_sinks_or_inline_code`, `test_browser_smoke` (konsol/CSP hatası yok) |
| Yetki aşımı (yatay/dikey) | Her uçta rol ve uygulama sahipliği denetimi; talep eden onaylayamaz; sınıfı yalnız üretici sahibi değiştirir | `test_viewer_permissions`, `test_four_eyes_flow_with_demo_approver`, `test_catalog_contracts_and_classification` |
| Onay atlatma, yarış | Talep anında plan/açıklama/gereksinim donar; bağlantı başına tek açık talep (veritabanı dizini); kişi başına tek karar | `test_four_eyes_flow_with_demo_approver`, `test_distinct_approvers_policy_keeps_request_pending` |
| Denetim izinin değiştirilmesi | Tetikleyiciyle yalnız eklenir; hash zinciri; `esm-orchestrator audit verify` | `test_audit_chain_detects_tampering`, `test_audit_and_approval_are_append_only` |
| Sırrın günlüğe/denetim izine düşmesi | Ayrıntıda sır çağrıştıran anahtarlar `[gizli]`; komut satırı parola yazdırmaz | `test_audit_never_stores_passwords`, `test_cli_demo_account_and_check` |
| SQL enjeksiyonu | Bütün sorgular parametreli; tanımlayıcılar `sql.Identifier` + ad doğrulaması; tip izin listesi | `test_ops_rejects`, `test_ops_types_rejected` |
| Kaynak tüketimi | Gövde 1 MB; liste uçlarında üst sınır; veritabanı sorgu zaman aşımı 15 sn | `test_body_limit` |
| Bilgi sızıntısı | Beklenmeyen hatada iç ayrıntı yok, istek numarası var; sunucu sürüm başlığı yok; üretimde API belgesi kapalı | elle doğrulandı (Adım 3) |
| Test verisinin üretime sızması | Ortamlar karışmaz (kodda; panelden kapatılamaz) | `test_env_mix_is_always_an_error` |
| Demo hesabının canlıda unutulması | Üretimde `ORC_ALLOW_DEMO=1` olmadan giriş yok; panel ve `check` uyarır; onaylarda "demo" işareti | `test_demo_account_can_be_disabled` |

## Tehditler ve önlemler (ajan ve ajan API'si, ADR-0008)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Araya girip işi değiştirme | Ed25519 imza, hedef ajan, uygulama/ortam, 15 dk süre; ajan açık anahtarı sabitler | `test_tampered_job_fails_safely_and_retry_succeeds`, `test_signature_tampering_foreign_key_expiry_and_wrong_agent` |
| Ele geçmiş orkestratör (geçerli imzalı kötü iş) | Ajanın yerel değişmezleri: `esm_` önekli ve işaretli sunucu, işaretli şema, izinli okuyucu rol, izinli paylaşım şeması, işaretli ve ayrıcalıksız üretici rolü; yalnız SELECT | `test_revoked_token_wrong_identity_and_forged_job`, `test_invariants_against_real_catalog` |
| Tekrar (replay) | Ajan iş numarasını bir kez uygular; sonuç ikinci kez bildirilirse orkestratör yok sayar | `test_replay_returns_stored_result_and_never_reapplies` |
| Çalınan ajan belirteci | Yalnız özet saklanır; yeniden kayıt eskisini iptal eder; belirteç yalnız kendi örneğinin işini görür | `test_revoked_token_wrong_identity_and_forged_job` |
| Sırrın orkestratöre ulaşması | Parola tüketici ajanında üretilir; sonuçta yalnız doğrulayıcı kabul edilir; orkestratör veritabanının bütün satırlarında parola aranır | `test_generic_producer_full_lifecycle` |
| İş verisinin orkestratöre ulaşması | Katalog yalnız şema meta verisi; eşleme seçenekleri gönderilmez | `test_snapshot_sends_metadata_only` |
| Ajanın gereğinden yetkili olması | Kurulum betikleri: tüketicide süper kullanıcı değil, üreticide yalnız `CREATEROLE` + şemada yetki verme hakkı; `esm-agent check` süper kullanıcıyı uyarır | `test_bootstrap_sql_is_least_privilege`, uçtan uca testler bu betiklerle |
| Ajan yerel durumunun okunması | SQLite dosyası 0600, dizin 0700; sır dosyaları başkalarınca okunabiliyorsa ajan açılmaz | `test_config_rejects_readable_secret_plain_http_and_bad_roles` |
| Kesmenin gecikmesi | Üretici aşaması yetkiyi kaldırır: açık FDW bağlantısı bir sonraki sorguda okuyamaz | `test_generic_producer_full_lifecycle` |

## Tehditler ve önlemler (arayüz, öneri ve katılım uçları, ADR-0009)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Arayüzde betik enjeksiyonu (sütun adı, açıklama, öneri metni üretici veritabanından gelir) | Bütün metinler `textContent`; şablon/HTML birleştirme yok; CSP; tarayıcı testinde konsol ve sayfa hatası izlenir | `test_ui_has_no_html_sinks_or_inline_code`, `test_browser_smoke` |
| Talep edenin kendi talebini arayüzden onaylaması | Onay düğmesi sunucunun `can_approve` bilgisine göre; sunucu ayrıca reddeder | `test_browser_smoke`, `test_four_eyes_flow_with_demo_approver` |
| Önerinin yetkisiz kapatılması (uyarının susturulması) | Platform önerisini yalnız yönetici, uygulama önerisini o uygulamanın sahibi kapatır; gerekçe zorunlu; denetim izine düşer | `test_dismiss_needs_reason_stays_dismissed_and_is_audited` |
| Önerinin kendiliğinden değişiklik yapması | Öneri yalnız sihirbazı doldurur; değişiklik dört gözlü talepten geçer | tasarım (ADR-0009); `test_new_and_removed_columns_drive_suggestions_and_impact` |
| Sağlık yoklamasıyla iş verisinin orkestratöre gitmesi | Yoklama `SELECT 1 … LIMIT 1`; yalnız başarı/süre/hata sınıfı; ileti 300 karakter; yönetilmeyen sunucu yok sayılır | `test_generic_producer_full_lifecycle`, `test_health_ingest_maps_probe_to_subscription` |
| Katılım analizinde betik enjeksiyonu (rol/şema adı kurulum betiğine girer) | Rol, şema, ortam ve uygulama anahtarları ad doğrulamasından geçer; ayrılmış rol reddedilir; betikte sır yok | `test_onboarding_analysis_blockers_artifacts_and_save` |
| Eski görüntüyle yanlış alarm ya da gözden kaçan kırılma | Sapma yalnız bağlantının son değişikliğinden sonraki görüntüyle; sözleşme kırılması görüntüden bağımsız | `test_generic_producer_full_lifecycle`, `test_new_and_removed_columns_drive_suggestions_and_impact` |
| Oturumsuz arayüz | Bütün `/api` uçları oturum ister; ilk açılışta oturum yoksa yalnız giriş ekranı | `test_browser_smoke` |

## Bilinen sınırlar (YOL_HARITASI'nda)

- Kurumsal kimlik sağlayıcısı (OIDC) ve çok etkenli doğrulama henüz yok; yerel hesaplar.
- Giriş hız sınırı süreç içi; birden çok örnekte paylaşımlı sınır gerekir.
- Onay politikasının panelden değiştirilmesi (dört gözlü) henüz yok; politika veritabanı ayarıyla değişir.
- Veri sınıfını düşürmek (kişisel → iç) üretici sahibinin tek kararıdır; denetim izinde "sınıf düşürüldü" diye işaretlenir.
  Güvenlik onayına bağlanması önerilir.
- Ajan belirteci süresiz (iptal edilene kadar); belirteç yenileme ve mTLS ile ajan kimliği yol haritasında.
