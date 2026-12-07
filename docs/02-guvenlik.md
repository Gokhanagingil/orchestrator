# Güvenlik ve tehdit modeli

Hedef: OWASP ASVS Seviye 2. Bu belge yeni bir dış arayüz eklendiğinde güncellenir (CLAUDE.md). Son güncelleme:
07.12.2026 (Adım 12: paylaşımlı deneme sınırı ve denetim dışa aktarımı).

## Korunan varlıklar

| Varlık | Nerede | Neden değerli |
| --- | --- | --- |
| Uygulama veritabanlarındaki iş verisi | Evren, GRC, ITSM veritabanları | Asıl hedef; orkestratör buna hiç dokunmaz (ADR-0001, 0002) |
| FDW parolaları | Yalnız tüketici veritabanının kullanıcı eşlemesinde | Orkestratörden hiç geçmez; yalnız SCRAM doğrulayıcısı geçer (ADR-0003) |
| Plan imza anahtarı (Ed25519) | Orkestratör sunucusunda dosya | Ele geçerse ajanlara sahte iş imzalanabilir; ajan yerel değişmezleri yine de sınırlar |
| Panel hesapları ve oturumlar | `orc.user_account`, `orc.web_session` | Onay yetkisi; parola scrypt, oturum yalnız özetle |
| Denetim izi | `orc.audit_event` | Kim neyi onayladı; zincirli, yalnız eklenir |
| Orkestratör veritabanı adresi | `ORC_DATABASE_URL_FILE` (0600) | Sır; ortam değişkeni ve depo dışında |
| Ajan belirteci | Ajan sunucusunda belirteç dosyası; yenilenmişi ajan durum dosyasında (0600); orkestratörde yalnız özet | Ele geçerse ajan adına iş çekilir ve sonuç yazılır; süreli ve kendiliğinden yenilenir (ADR-0012) |
| SMTP parolası, webhook adresi ve imza sırrı | Sunucuda dosya (0600; `ORC_SMTP_PASSWORD_FILE`, `ORC_WEBHOOK_URL_FILE`, `ORC_WEBHOOK_SECRET_FILE`) | Ele geçerse kurum adına e-posta ya da kanala ileti gönderilir (oltalama); panelde ve API'de gösterilmez (ADR-0014) |
| Kişilerin e-posta adresi | `orc.user_account.email` | Kişisel veri; denetim izine yazılmaz, giden kutusunda tutulmaz |
| Dışa aktarılan raporlar (CSV) | Denetçinin bilgisayarı | Kişi adı, amaç ve bağlantı haritası taşır (iş verisi ve sır yok); kim aldığı denetim izinde (ADR-0017) |

## Tehditler ve önlemler (panel API'si)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Parola deneme, kullanıcı adı keşfi | scrypt, hesap kilidi (5/15 dk), istemci ağı başına sınır (IPv6'da /64), tek tip ileti, sahte doğrulama | `test_wrong_password_lockout_and_generic_message`, `test_rate_limit_per_ip` |
| Birden çok örnekte ya da yeniden başlatmada deneme sınırının katlanması | Sayaç PostgreSQL'de, anahtar başına tek satır, karar tek deyimde (satır kilidi); 429 + `Retry-After` (ADR-0016) | `test_login_limit_is_shared_between_instances`, `test_concurrent_hits_never_exceed_limit` |
| Çalınmış oturumla şu anki parolanın denenip hesabın kalıcı ele geçirilmesi | Parola değiştirmede kullanıcı başına ortak sınır (kilit eşiği ve süresiyle); hatalı deneme denetim izinde | `test_password_change_attempts_are_limited_per_user` |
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
| Ajanın orkestratör yerine başka yere konuşması (yönlendirme, `file:`, düz HTTP) | Ajan HTTP katmanı yalnız `https` (yerel deneme dışında); yönlendirme izlenmez; yol `/` ile başlamalı, `//` ve `\\` reddedilir; 3xx hata sayılır | `test_http_transport_rejects_plain_http_file_scheme_bad_paths_and_redirects`, `test_config_rejects_readable_secret_plain_http_and_bad_roles`, bandit (B310 kapandı) |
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

## Tehditler ve önlemler (dağıtım ve tedarik zinciri, ADR-0010)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Bağımlılık ya da taban imajın değiştirilmesi | Bütün Python bağımlılıkları hash ile kilitli (çalışma, geliştirme, derleme, güvenlik araçları); derleme yalıtımı kapalı; taban imajlar ve GitHub eylemleri özetle sabit; gitleaks Go modül sağlama toplamıyla | `test_requirements_are_fully_hashed`, `test_dockerfile_is_pinned_hashed_and_non_root` |
| Bilinen açıklı bağımlılık | pip-audit (çalışma + derleme bağımlılıkları) her CI koşusunda | CI `security` işi |
| Depoya sır girmesi | gitleaks bütün geçmişte (dar izin listesi: yalnız `Ed25519PrivateKey` tip adları); `.gitignore`/`.dockerignore` sır dosyalarını dışlar; ayar örneklerinde sır yok | CI `security` işi, `test_compose_services_are_hardened_and_secretless` |
| İmajda ya da derleme katmanında sır | İmajda sır yok; kurum CA'sı BuildKit sırrı (katmana girmez); sırlar çalışırken dosya | `test_dockerfile_is_pinned_hashed_and_non_root` |
| Konteynerden kaçış ya da yetki yükseltme | Root olmayan kullanıcı (10001), salt okunur kök, `cap_drop: ALL`, `no-new-privileges`; PostgreSQL'e yalnız giriş betiğinin gerektirdiği yetkiler | `test_compose_services_are_hardened_and_secretless`; CI `image` işi |
| Orkestratörün veritabanında gereğinden fazla yetki | Orkestratör rolü süper kullanıcı değil, yalnız kendi veritabanının sahibi; `check` uyarır | elle doğrulandı (compose), `test_db_init_creates_non_superuser_without_secret_in_argv` |
| Sırların konteynerler arasında okunması | Compose sır dosyaları 0600 ve kullanan konteynerin kullanıcısına ait: orkestratör, veritabanı süper kullanıcısının parolasını okuyamaz | elle doğrulandı ("Permission denied") |
| İmza anahtarının sızması | Üretim kipinde 0600 değilse sunucu açılmaz; `check` parmak izini gösterir; yedek sır gibi saklanır | `test_signing_key_permissions_enforced_in_production` |
| Sahte istemci adresiyle giriş sınırının aşılması | `X-Forwarded-*` yalnız güvenilen vekilden; vekil `X-Forwarded-For`'u ezer (KURULUM.md örneği) | elle doğrulandı (compose) |
| Ajan sunucusunda yanal hareket | systemd: ayrı kullanıcı, `ProtectSystem=strict`, yetki kümesi boş, sistem çağrısı ve ağ ailesi süzgeci, yalnız durum dizini yazılabilir | `test_systemd_units_are_sandboxed` |

## Bilinen sınırlar (YOL_HARITASI'nda)

- Kurumsal kimlik sağlayıcısı (OIDC) ve çok etkenli doğrulama henüz yok; yerel hesaplar.
- ~~Giriş hız sınırı süreç içi~~ → ADR-0016 (PostgreSQL'de, bütün örneklerde ortak).
- Hesap kilidi kilitleme saldırısına açıktır: kullanıcı adını bilen biri hesabı tekrar tekrar 15 dakika kilitleyebilir.
  Asıl çözüm OIDC ve çok etkenli doğrulama; kilidi kaynak başına yapmak gevşetme olur (ADR-0016).
- ~~Veri sınıfını düşürmek üretici sahibinin tek kararıdır~~ → ADR-0022: kişisel ya da kısıtlı sınıftan her düşüş
  (panel, üreticinin beyanı, tahmin, yeni sürüm) güvenlik onayı bekler. Kalan sınır: sütun kaldırılıp yeniden eklenirse
  yeni sütun sayılır (kaldırma kırıcıdır, denetim izinde görünür).
- Ajan kimliği taşıyıcı belirteçtir: süreli ve kendiliğinden yenilenir (ADR-0012). İstemci sertifikası (mTLS,
  ADR-0021) isteğe bağlı ikinci etkendir; ajan sunucusu ele geçerse korumaz (anahtar aynı sunucuda). Belirteci çalan
  saldırgan, ajan yenilemeden önce yenileme isterse gerçek ajanı dışarıda bırakabilir; bu durum 401,
  "ajan görünmüyor" önerisi ve denetim izindeki yenileme kayıtlarıyla görünür, yeniden kayıtla kapanır.
- İmza anahtarı sızarsa güven bildirimi de imzalanabilir; acil yenileme (KURULUM.md §9) eski anahtarı hemen emekliye
  ayırır, sıradaki anahtarı almamış ajanlara açık anahtar elle dağıtılır (ADR-0013).
- İmaj imzası (cosign) ve kayıt defteri yok: proje sahibinin kararı (ADR-0019). SBOM CI yapıtıdır; taban imajın işletim
  sistemi paketlerini kapsamaz.
- ~~Sızmış parola denetimi (ASVS 2.1.7) yok~~ → ADR-0015 (kurum listeyi koyduğunda). OIDC ile yerel hesaplar acil
  durum hesabına inecek.
- Bildirim e-postası ve kanal iletisi kurumun e-posta/Teams altyapısından geçer; içerikleri (başlık: talep numarası,
  uygulama ve ortam adı) o altyapının sahibince görülebilir. İş verisi ve sır taşımazlar (ADR-0014).

## Tehditler ve önlemler (ayar yönetişimi ve anahtar yaşam döngüsü, ADR-0011–0013)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Tek yöneticinin denetimi sessizce zayıflatması (onayı kaldırma, eşiği büyütme, belirteç süresini uzatma) | Ayar önerilir, başka biri karar verir; gevşetmeyi yalnız güvenlik onaylayıcısı onaylar; öneren karar veremez (veritabanı kısıtı da); her adım denetim izinde | `test_tightening_needs_a_second_person_and_is_applied`, `test_relaxing_needs_security_approver`, `test_database_enforces_four_eyes` |
| Eski bilgiyle onay (onaylayan başka bir değeri gördü) | Önerinin eski değeri saklanır; ayar bu arada değiştiyse öneri "eskidi", uygulanmaz; ayar başına tek açık öneri | `test_thresholds_validation_stale_and_withdraw` |
| Çalınan ajan belirtecinin uzun süre kullanılması | Belirteç süreli (öntanımlı 90 gün); ajan son üçte birde yeniler; yeni belirteç ilk kullanımda asıl olur, eskisi o anda ölür; süresi dolan reddedilir ve yenileyemez | `test_agent_renews_in_last_third_and_old_token_dies`, `test_expired_token_is_rejected_and_flagged` |
| Yenilemenin yarıda kalıp ajanı kilitlemesi | Ajan yeni belirteci önce kalıcı yazar; terfiye kadar eski belirteç geçerli; yeni istek kullanılmamış öncekini geçersiz kılar | `test_interrupted_renewal_keeps_old_token_and_last_request_wins` |
| Saldırganın çaldığı belirteçle yenileme yapıp gerçek ajanı dışarıda bırakması | Gerçek ajan 401 alır; ajan "görünmüyor" ve "belirteç" önerileri, denetim izinde yenileme isteği ve terfi kayıtları; panelden yeniden kayıt saldırganın belirtecini iptal eder | `test_revoked_token_wrong_identity_and_forged_job`, denetim izi kayıtları `test_agent_renews_in_last_third_and_old_token_dies` |
| Belirtecin denetim izine ya da günlüğe düşmesi | Denetim izinde yalnız bitiş zamanı ve sayı; ajan günlüğü belirteci yazmaz | `test_agent_renews_in_last_third_and_old_token_dies` (denetim izinde belirteç aranır) |
| Sahte güven bildirimiyle ajana anahtar yüklenmesi | Bildirim yalnız zaten güvenilen anahtarla doğrulanırsa uygulanır; ajan/uygulama/ortama bağlı, 10 dk; parmak izi anahtarla tutarlı olmalı; en çok 4 anahtar | `test_hostile_or_stale_statements_change_nothing`, `test_trust_statement_content_is_checked` |
| Emekli (sızmış olabilecek) anahtarla iş imzalanması | Emeklilik ajanda kalıcı, ayardaki sabit anahtar için de geçerli; emekli anahtarla imzalı iş ve bildirim reddedilir | `test_agent_learns_next_key_then_retires_old_one`, `test_rotation_end_to_end_through_the_api` |
| Bildirimle ajanın bütün anahtarlarını düşürüp hizmet dışı bırakma | İmzalayan kendini emekliye ayıramaz; güvenilen küme boşalacaksa bildirim uygulanmaz | `test_empty_trust_set_is_refused` |
| Bildirimin iş yerine (ya da tersi) kullanılması | İş zarfı `job_id` ve `ops` ister, `kind: trust` reddedilir; bildirim `kind: trust` ister | `test_statement_is_not_a_job_and_job_is_not_a_statement` |
| Eski sürüm ajan varken anahtarın değiştirilip ajanın kopması | Ajan güvendiği anahtarları her merhabada bildirir; bildirmeyen ajan "hazır" sayılmaz; panel ve `check` bekleyen ajanı gösterir | `test_rotation_end_to_end_through_the_api` |
| Yanlış anahtar ayarıyla açılış | Sıradaki anahtar mevcutla aynıysa ya da emekli listesinde kullanımdaki anahtar varsa sunucu açılmaz; parmak izi biçimi denetlenir | `test_server_key_settings_must_be_consistent` |

## Tehditler ve önlemler (bildirimler ve sızmış parola denetimi, ADR-0014–0015)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Bildirimle iş verisi ya da ayrıntının kurum dışına (Teams bulutu, e-posta) sızması | Başlık sabit kalıptan: tür, talep numarası, uygulama/ortam adı; gerekçe, şema, sütun, öneri metni girmez; ayrıntı yalnız panelde, oturum ve yetkiyle | `test_approver_is_notified_and_notification_closes_after_decision` (gerekçe, şema, sütun aranır) |
| Kanal sırrının (SMTP parolası, belirteçli webhook adresi) sızması | Dosyadan (0600, üretimde gevşek izinle açılmaz); panel/API yalnız ana makineyi gösterir; hata kaydı yalnız durum kodu; günlükte yok | `test_email_config_password_from_file`, `test_webhook_config`, `test_webhook_send_verifies_tls_and_does_not_follow_redirects` |
| Webhook belirtecinin yönlendirmeyle başka adrese taşınması; `file:`/`http:` ile SSRF | Yalnız HTTPS işleyicisi, yönlendirme izlenmez, adres yalnız sunucu ayarı (panelden değişmez), `https://` zorunlu, adreste kullanıcı/parola yok | `test_webhook_send_verifies_tls_and_does_not_follow_redirects`, `test_webhook_config` |
| Araya girme (SMTP düz metne düşürme, sahte sertifika) | STARTTLS zorunlu, sunucu sunmazsa gönderim durur; sertifika doğrulanır (sistem ya da kurum CA'sı); şifresiz yalnız 127.0.0.1 ve parolasız | `test_email_send_and_no_plaintext_fallback`, `test_email_config_errors` |
| E-posta başlık enjeksiyonu, kartta bağlantı enjeksiyonu (uygulama adıyla) | Başlıkta denetim karakteri yok (veritabanı kısıtı ve temizleme); alıcı adresi biçim denetimi; `EmailMessage` satır sonunu reddeder; Teams kartında köşeli ayraç etkisiz | `test_email_content_has_only_title_and_link`, `test_teams_card_and_generic_signature` |
| Sahte genel webhook iletisi (alıcı tarafında) | İsteğe bağlı HMAC-SHA256 imza ve zaman damgası (sır ≥ 32 karakter) | `test_teams_card_and_generic_signature` |
| Bildirimin başka kişiye gitmesi; kişinin bildirimi kendi adresine yönlendirmesi | Alıcı onay kuralıyla hesaplanır (talep eden ve öneren almaz); adres gönderimde kullanıcı kaydından okunur; adresi yalnız yönetici değiştirir; kapatılan hesaba gitmez | `test_approver_is_notified_and_notification_closes_after_decision`, `test_setting_change_notifies_deciders_only`, `test_suggestions_go_to_admins_and_app_owners` |
| Başkasının bildirimini okundu sayma | Yalnız kendi bildirimleri (sorguda kişi); oturum + CSRF + denetim izi | `test_api_read_status_and_test_permissions` |
| Bildirim seliyle kanal/kişi yorma; çok sunucuda çift gönderim | Konu başına tek bildirim ve tek ileti (benzersiz dizin); türetme danışma kilidiyle, gönderim `SKIP LOCKED` kiralamayla; 8 denemeden sonra durur | `test_approver_is_notified_and_notification_closes_after_decision`, `test_retry_backoff_and_dead_letter` |
| Kanal kesintisinde bildirimin kaybolması ya da isteğin bozulması | Giden kutusu aynı işlemde yazılır, ayrı gönderilir; yeniden deneme; panel kutusu kanaldan bağımsız; yönetimde son hata görünür | `test_retry_backoff_and_dead_letter`, `test_background_worker_derives_notifications` |
| Bilinen sızmış parolayla hesap ele geçirme (parola püskürtme) | Kurum listesinde ikili arama; yeni parolada ret, girişte zorunlu değişim; liste okunamazsa yeni parola kabul edilmez | `test_policy_uses_list_and_fails_closed`, `test_breached_password_at_login_and_change` |
| Yanlış liste dosyasıyla denetimin sessizce kapanması | Açılışta biçim ve sıra denetimi; bozuk liste sunucuyu açtırmaz; liste yoksa `check` uyarır | `test_bad_lists_are_rejected`, `test_settings_load_breached` |
| Parola özetinin dışarı gönderilmesi | Dış servis yok; özet yalnız bellekte; günlük ve denetim izinde yok | kod incelemesi; `test_audit_never_stores_passwords` |

## Tehditler ve önlemler (paylaşımlı deneme sınırı ve dışa aktarma, ADR-0016–0017)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Dışa aktarılan CSV'de formül enjeksiyonu (gerekçe, amaç, uygulama adı kullanıcı metnidir; `=HYPERLINK(…)` denetçinin bilgisayarında çalışır) | `=`, `+`, `-`, `@`, sekme, satır başıyla (baştaki boşluktan sonra da) başlayan hücreye kesme işareti; her hücre tırnaklı | `test_cells_are_escaped_against_formula_injection`, `test_exports_end_to_end` |
| Yetkisiz kişinin kişisel veri haritasını ya da denetim izini toplu alması | Yalnız yönetici, denetçi, güvenlik onaylayıcısı; `POST` + CSRF + köken; her dışa aktarma denetim izinde (rapor, satır, aralık) | `test_exports_end_to_end` |
| Raporla sırrın ya da iş verisinin dışarı çıkması | Rapor yalnız orkestratör kaydından; plan, SQL, doğrulayıcı, parola özeti girmez; dosyalarda aranır | `test_exports_end_to_end` |
| Büyük raporla bellek ya da veritabanı yorma | Rapor başına 50.000 satır; aşılırsa işaretlenir; tarih aralığı | kod incelemesi |
| Dosyanın tarayıcı önbelleğinde kalması | `Cache-Control: no-store`; dosya bellekte oluşturulup indirilir | `test_exports_end_to_end` |

## Tehditler ve önlemler (sözleşme sürüm geçişi ve SBOM, ADR-0018–0019)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Yeni sürüme bağlanırken eski bağlantının parolasının değişmesi ya da eskisinin kesilmesinin yenisini kapatması (kesinti) | Giriş rolü ve Evren tüketici kaydı sürüm başına (`…_v2`); yabancı sunucu ve kullanıcı eşlemesi zaten sürüm başına; v1 adları değişmedi | `test_v2_plan_uses_its_own_role_and_v1_revoke_does_not_touch_it`, `test_evren_v2_consumer_entry_is_separate`, `test_contract_version_migration_side_by_side` (eski parola değişmedi, v1 kesilince v2 sağlıklı) |
| Yeni sürüm rolünün eski şemada ya da fazladan sütunda yetki alması | Yetki yalnız talepte seçilen sütunlara ve yalnız yeni şemada; geçiş talebi de dört gözlü ve doğrulamalı (kısıtlı sütun taşınamaz, kişisel veri güvenlik onayı ister) | `test_contract_version_migration_side_by_side` (v2 rolünün v1'de yetkisi yok), `test_column_map_marks_removed_changed_restricted_and_added` |
| Yardımcının kendi başına erişim değiştirmesi | Yardımcı salt okunur; taslak sihirbazı doldurur; yeni bağlantı ve kesme dört gözlü talep; tarih gelince hiçbir şey kesilmez | tasarım (ADR-0009, ADR-0018); `test_deprecation_rules_views_suggestions_and_notifications` |
| Kapanış tarihiyle tüketicilere baskı ya da yetkisiz duyuru | Yalnız üretici sahibi ya da güvenlik onaylayıcısı; yeni sürüm yayımda olmalı; en erken 90 gün, daha erkeni yalnız güvenlik onaylayıcısı ve gerekçeyle; oturum + CSRF + denetim izi | `test_deprecation_rules_views_suggestions_and_notifications` |
| Yeniden adlandırılan sütunun sessizce yanlış eşlenmesi | Ad tahmini yok; eski ad "yok", yeni ad "eklenen" olarak gösterilir, seçimi kişi yapar | `test_column_map_marks_removed_changed_restricted_and_added` |
| Bileşen envanteri olmadan açığa geç tepki | Her koşuda CycloneDX SBOM (sürüm, özet, ağaç, taban imaj); kilit dosyasıyla bire bir | `test_components_match_the_lock_files_with_hashes`, `test_dependency_graph_is_closed_and_rooted_at_the_app` |

## Tehditler ve önlemler (kullanım ölçümü, ADR-0020)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Ölçümle iş verisinin ya da sorgu metninin orkestratöre gitmesi (FDW sorgusu tüketicinin süzgeç değerlerini taşıyabilir) | Ajan SQL'i yalnız rol adı, görünürlük, oturum sayısı ve en son `query_start`'ı seçer; sorgu metni ve istemci adresi okunmaz | `test_agent_sample_keeps_last_read_and_restarts_observation_on_gaps` (SQL'de sorgu metni yok), `test_usage_measurement_with_real_fdw` (orkestratörde veri ve `DECLARE`/`FETCH` yok) |
| Ajanın gözlem için fazla yetki alması | `pg_read_all_stats` yerine yalnız açtığı giriş rolüne üyelik; 16+'da `SET FALSE` (role bürünemez); rolün yetkisi ajanın zaten verdiği SELECT; üyelik imzalı, dört gözlü planla | `test_usage_measurement_with_real_fdw` (`USAGE` var, `SET` yok), `test_sql_templates_for_observer_membership_and_probe_tag` |
| Yanlış "okunmuyor" önerisiyle kullanılan bağlantının kesilmesi | Öneri bilgi düzeyinde, kesintisiz gözlem ve güncel, görünür ölçüm ister; metin örneklemenin sınırını söyler; kesme yine dört gözlü talep; yoklama sayılmaz | `test_ingest_view_and_idle_suggestion`, `test_brief_states_and_idle_rule` |
| Sahte ya da biçimsiz kullanım raporu (ele geçmiş ajan) | Yalnız kayıtlı ajanın katalogu; rol adı plandaki giriş rolüyle eşleşmeli; biçimsiz öğe ve gelecek zaman yok sayılır; son okuma yalnız ileri gider. Etkisi bir bilgi önerisiyle sınırlı | `test_report_validation_ignores_malformed_items` |
| Tüketicinin okumalarını yoklama adıyla gizlemesi | Yalnız kendini "okunmuyor" gösterir; zararı kendisine (kesme önerisi), karar yine insanda | tasarım (ADR-0020) |

## Tehditler ve önlemler (ajan istemci sertifikası, ADR-0021)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| İstemcinin "sertifikam doğrulandı" başlığını kendisinin göndermesi | Vekil iki başlığı her dinleyicide `proxy_set_header` ile ezer (panel dinleyicisinde `NONE`) | `test_spoofed_certificate_headers_are_overwritten` (gerçek nginx, iki dinleyici, büyük/küçük harf kopyası) |
| Orkestratör portuna vekil dışından bağlanıp başlık göndermek | Başlıklar yalnız güvenilen vekil adresinden kabul edilir; öteki isteklerde en dıştaki süzgeç siler (`api/proxy.py`). Sınır `X-Forwarded-For` ile aynı | `test_guard_strips_certificate_headers_from_untrusted_peer`, `test_direct_connection_from_untrusted_address_cannot_claim_certificate` |
| Kurumun başka bir sertifikasıyla ya da başka ajanın sertifikasıyla bağlanmak | Vekilde yalnız ajanlara ayrılmış CA; orkestratörde tek CN `esm-agent.<uygulama>.<ortam>` olmalı; iki CN ya da biçimsiz ad eşleşme sayılmaz | `test_cn_from_dn_*`, `test_check_matrix`, `test_modes_with_real_tls` (Evren belirteci + GRC sertifikası → 403) |
| Sahte CA'dan aynı adla sertifika, iptal edilmiş sertifika | Vekil CA ve CRL ile doğrular, istek orkestratöre ulaşmaz (400) | `test_proxy_rejects_untrusted_or_revoked_certificate` |
| Ajan anahtarının sızması | Dosya 0600 değilse ajan açılmaz; anahtar ayarda tutulmaz, günlüğe yazılmaz; iptal CRL ile | `test_config_client_certificate_paths_and_key_permissions` |
| Zorunluluğun sessizce kapatılması | Ayar dört gözlü; kapatmak gevşetme, yalnız güvenlik onaylayıcısı; denetim izinde | `test_mtls_setting_is_four_eyed_and_turning_off_relaxes` |
| Ret sırasında kaydın kaybolması (istek geri alınır) | Ret ayrı bağlantıyla yazılır ve `agent_certificate_rejected` denetim kaydı düşer; aynı durum her istekte yazılmaz | `test_agent_auth_binds_certificate_and_records_it` |
| Sertifikanın fark edilmeden dolması | `agent_cert` önerisi (30 gün uyarı, 7 gün kritik), `esm-agent check` ve ajan günlüğünde uyarı | `test_certificate_expiry_suggestion`, `test_agent_reports_certificate_in_capabilities` |

## Tehditler ve önlemler (veri sınıfı düşürme, ADR-0022)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Üretici sahibi kişisel sütunu "iç" yapıp güvenlik onayı ve amaç kuralını atlar | Kişisel/kısıtlı sınıftan düşüş öneri olur; karar verilene kadar eski sınıf geçerli; gerekçe zorunlu | `test_owner_downgrade_waits_for_security_approval` |
| Öneren kendi önerisini onaylar | Uygulamada ve veritabanında kısıt (`class_change_four_eyes`); yalnız `security_approver` karar verir | aynı test (403 ve CheckViolation) |
| Panel yerine paylaşım şemasında beyanı düşürmek (E-F6) ya da açıklamayı değiştirip tahmini düşürmek | Katalog alımında mandal: düşüş uygulanmaz, katalog önerisi açılır; kaynak geri dönerse eskir | `test_producer_declaration_downgrade_is_held`, `test_guess_downgrade_from_description_is_held` |
| Yeni sürüm şemasıyla (`share_v2`) sınıfı sıfırlamak | Önceki sürümün sınıfı taban | `test_new_version_inherits_previous_class` |
| Reddedilen düşüşü katalogla tekrar tekrar önermek (onaylayıcıyı yorma) | Aynı (eski, yeni, kaynak) reddedildiyse yeniden açılmaz | `test_producer_declaration_downgrade_is_held` |
| Eski bir öneriyi sınıf değiştikten sonra onaylatıp sıkılaştırmayı geri almak | Onayda sınıf öneridekiyle aynı değilse "eskidi"; doğrudan sıkılaştırma bekleyeni hemen eskitir | `test_withdraw_and_stale_on_decision`, `test_tightening_is_immediate_and_supersedes_pending` |
| Bildirimden kişisel veri sütun adının sızması | Bildirim başlığı yalnız uygulama ve ortam taşır | `test_owner_downgrade_waits_for_security_approval` |

## Tehditler ve önlemler (sahip kararının tabanı, ADR-0023)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Eski bir sahip kararı ("iç") üreticinin sonraki "kişisel" beyanını gölgeler; kişisel veri onaysız paylaşılır | Karar verildiği andaki kaynak sınıfı taban; kaynak tabandan farklı ve karardan sıkıysa sıkılaştırma hemen, karar silinir, denetim izine yazılır | `test_owner_decision_keeps_basis_and_yields_to_stricter_source` |
| Kararın kalkmasından sonra kaynağı geri düşürerek sınıfı indirmek | Kişisel/kısıtlıdan düşüş ADR-0022 mandalına takılır | aynı test |
| Bilinmeyen sınıf değeri ("gizli") beyan ederek kuralları şaşırtmak | Katalog alımında yalnız dört sınıf kabul edilir; başka değer katalogu reddeder | `test_legacy_owner_decision_gets_basis_and_invalid_declaration_is_rejected` |
| "Kaynağa dön" ile kısıtlıdan kişisele onaysız inmek | Kaynağa dönüş de bir sınıf değişikliğidir; düşüşse güvenlik onayı ister | `test_choosing_source_class_removes_owner_decision` |

## Tehditler ve önlemler (canlıya hazırlık ve geri yükleme, ADR-0024)

| Tehdit | Önlem | Test |
| --- | --- | --- |
| Dört göz sessizce tıkanır (sahipsiz uygulama, tek sahip, tek güvenlik onaylayıcısı); takılan talep gölge süreç doğurur (onaysız elle bağlantı) | Onay kuralının kendisiyle bütün talep durumları denenir; tıkanma nedeniyle ve "ne yapmalı" ile Yönetim'de, `check`'te ve girişte görünür | `tests/test_readiness.py`, `test_readiness_finds_four_eyes_bottlenecks_without_demo_accounts` |
| Canlıya eksik ayarla geçilir (demo hesap açık, `sslmode=require`, anahtar hiç yenilenmemiş, bildirim kanalı denenmemiş); elle işaretlenen liste kurulum değişince eskir | Üretim kontrol listesi her açılışta orkestratörün kendi verisinden türetilir; göremediği maddeler "Elle" diye adıyla yazılır, tamam sayılmaz | `test_production_checklist_is_derived_from_state`, `test_production_checklist_all_done` |
| Arka plan işçisi sessizce durur ya da her turda hata alır; öneriler ve bildirimler eskir, panel eski durumu güncel gibi gösterir | İşçinin son başarılı ve başarısız turu kaydedilir (hata yalnız türünün adı); `check`, panel ve giriş uyarısı gösterir | `test_worker_heartbeat_states`, `test_worker_heartbeat_in_panel_and_login_warning` |
| Bildirim kanalı bozulur, kritik durum kimseye ulaşmaz | `check --json` izleme sistemine ikinci kanal; kanalın son başarılı gönderimden sonra ölen ve yeniden denenen iletileri sayılır | `test_channel_health`, `test_check_json_for_monitoring` |
| İzleme çıktısı iş verisi ya da sır taşır; izleme için yeni bir uç saldırı yüzeyi olur | Yeni ağ ucu yok: izleme sunucuda komut çalıştırır. Çıktıda öneri türü ve uygulama adı var; öneri metni, sütun adı, parola ve anahtar yok | `test_operations_read_suggestions_without_business_data`, `test_check_json_for_monitoring` |
| Demo hesap gerçek onaylayıcı sanılır; canlıya geçişte bütün üretim talepleri takılır | Demo hesaplar sayılmaz; yalnız demo hesabın aştığı tıkanma ayrıca işaretlenir | `test_readiness_in_production_mode_ignores_demo_and_reports_policy` |
| Hazırlık raporu kişi ve rol listesini yetkisiz kişiye açar | `GET /api/readiness` yalnız yönetici, güvenlik onaylayıcısı ve denetçi; yalnız okur | aynı test (izleyici 403) |
| Yedek geri yüklenemez ya da eksik yüklenir; denetim izi, değiştirilemezlik tetiği ya da sayaç bozulur | Yordam yazıldı (KURULUM §9) ve CI'da her çalıştırmada sınanıyor: zincir, bütün tablolar, tetik, sayaç, parola özetleri | `test_restore_keeps_chain_data_and_guards` |
| Değiştirilmiş yedek geri yüklenir | Geri yüklemeden sonra `audit verify` zorunlu adım; değişen kaydı yakalar | `test_tampered_backup_is_caught_after_restore` |
