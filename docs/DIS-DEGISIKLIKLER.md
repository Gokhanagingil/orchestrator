# Öteki uygulamalarda gereken düzenlemeler

Proje sahibinin talimatı (06.12.2026): **GRC ve Evren depolarında şu an değişiklik yapılmaz.** Orkestratörün ihtiyaç duyduğu
düzenlemeler burada not edilir ve orkestratör bunlar **yapılmış varsayılarak** geliştirilir. Her madde ilgili uygulamanın
sahibinin onayıyla, o uygulamanın deposunda yapılır.

Durum: `bekliyor` (yapılmadı) · `hazır dal` (dalda var, birleştirilmedi) · `yapıldı`.

## GRC Platformu (`Gokhanagingil/tedarik`)

| No | Düzenleme | Neden | Orkestratör ne varsayıyor | Durum |
| --- | --- | --- | --- | --- |
| G-F1 | Veritabanı konteynerinin isteğe bağlı FDW ağına bağlanması (`deploy/compose.fdw.yaml`, `fdw.env`; GRC K-038) | Veritabanı yalnız iç ağda; FDW bağlantısını veritabanı sunucusu açar, Evren'e ulaşamaz | GRC veritabanı Evren veritabanına TLS ile ulaşabiliyor | hazır dal: `claude/fdw-hazirligi` (06.12.2026 talimatından önce açıldı; birleştirilmedi, dokunulmuyor) |
| G-F2 | Ayrı, en az yetkili uygulama rolü (`tedarik_app`, nesnelerin sahibi); `tedarik` yalnız kurulum/bakım | Uygulama bugün süper kullanıcı rolüyle bağlanıyor; süper kullanıcı her kullanıcı eşlemesini görür ve değiştirir | Uygulama rolü süper kullanıcı değil; yabancı tablolar bu role `SELECT` ile açılır | bekliyor |
| G-F3 | Tek seferlik veritabanı kurulumu: `CREATE EXTENSION postgres_fdw`, `esm_agent` rolü (süper kullanıcı değil), `USAGE ON FOREIGN DATA WRAPPER`, veritabanında `CREATE` | `postgres_fdw` güvenilir eklenti değil; süper kullanıcı bir kez kurar | Katılım analizinin ürettiği betik GRC veritabanında çalıştırılmış | bekliyor |
| G-F4 | `esm-agent` servisinin GRC kurulumuna eklenmesi (compose profili; ajan ayarı ve sır dosyası sunucuda) | Planları GRC tarafında ajan uygular | GRC'nin her ortamında bir ajan çalışıyor | bekliyor |
| G-F5 | CMDB modülünün CI'ları `evren.*` yabancı tablolarından okuması (CI seçici, destek sonu riski); Table API bir süre yanında | FDW'ye geçiş GRC sahibinin kararı (Evren ADR-0108) | GRC, `evren.ci` ve `evren.ci_support` yabancı tablolarını kullanıyor | bekliyor |
| G-F6 | (İleride) GRC'nin kendi paylaşım şeması (`grc_share_v1`: risk, kontrol, istisna, tedarikçi özeti; yalnız görünümler, ham tablo değil) | ITSM ve Evren'in GRC verisini okuması | Orkestratör GRC'yi üretici olarak da destekler (genel üretici bağdaştırıcısı; uçtan uca testte sınandı). Önerilen görünüm ve sütunlar: `src/esm_orchestrator/tools/contracts.py` (`GRC_SHARE_V1`; vergi kimliği ve iletişim bilgisi yok) | bekliyor |
| G-F7 | Üretici olacaksa tek seferlik üretici kurulumu: `esm-agent bootstrap-sql producer` çıktısı (ajan rolüne `CREATEROLE`, `esm_share_login` grubu `WITH ADMIN OPTION`, paylaşım şemasında `USAGE` ve `SELECT … WITH GRANT OPTION`, varsayılan yetki) ve `pg_hba` satırı `hostssl tedarik +esm_share_login <tüketici-ağı> scram-sha-256` | Ajan süper kullanıcı olmadan yalnız kendi açtığı rolleri yönetir ve yalnız paylaşım şemasında yetki verebilir | Betik çalıştırılmış, `pg_hba` satırı eklenmiş | bekliyor |
| G-F8 | Evren'i okuyan sorgular yerel şema adını sabit yazmasın; ayardan alsın (ör. `EVREN_FDW_SCHEMA=evren`) | Evren yeni sözleşme sürümü yayımladığında (`share_v2`) yeni bağlantı yan yana `evren_v2` şemasında açılır (ADR-0018). Sorgular ayardan okursa geçiş kod değişikliği değil ayar değişikliği olur; geri dönüş de öyle | Geçişte sorguları tüketici ekibi taşır; orkestratör yalnız yolu gösterir | bekliyor (öneri) |
| G-F9 | (G-F6 ile) Paylaşım şemasında sütun veri sınıfı beyanı (`classification`; Evren E-F6'nın eşi). Kişi sütunları (`owner`, `approver`) `personal` | Veri sınıfı kaynağında bilinmeli; orkestratör tahmini yalnız ad ve açıklamaya bakar | Beyan yoksa tahmin (Adım 16'dan beri `owner`/`approver` kişisel sayılır) ve sahibin düzeltmesi. Beyandaki düşüş (kişisel/kısıtlı → daha düşük) uygulanmaz, güvenlik onayı bekler (ADR-0022) | bekliyor (öneri) |

## Evren CMDB (`Gokhanagingil/evren`)

| No | Düzenleme | Neden | Orkestratör ne varsayıyor | Durum |
| --- | --- | --- | --- | --- |
| E-F1 | `share-consumers` istenen durum dosyasında tüketici başına isteğe bağlı SCRAM doğrulayıcısı (`password_verifier`); varsa rol parolasız değil bu doğrulayıcıyla açılır | Sertifikalı kullanıcı eşlemesi tüketicide süper kullanıcı ister (PostgreSQL 16'da sınandı; ADR-0003) | Evren ajanı tüketici kaydına doğrulayıcıyı yazar; Evren aracı rolü bununla açar | bekliyor |
| E-F2 | `docs/19-veri-paylasimi.md` bölüm 4'e not: `sslcert/sslkey` ve `password_required` süper kullanıcıya özgü | Örnek komut süper kullanıcı olmayan rolle hata verir | — (belge) | bekliyor |
| E-F3 | Çalışma dalının (`claude/cool-knuth-r3lw30`) `main`'e alınması | `main` ilk aktarımda kalmış; ADR-0108 ve `share_v1` yalnız dalda | `share_v1` ve `share_consumers.py` üretimde var | bekliyor |
| E-F4 | Tek seferlik kurulum: `esm-agent` için Evren tarafında `share-consumers` aracını çalıştırabilen ayrı işletim yolu (ajan aracı konteynerde çağırır) ve `pg_hba` satırı (`hostssl evren evren_share_<ad> <ağ> scram-sha-256`) | Üretici tarafını ajan uygular; araç sahip rolüyle çalışır | Evren ajanı `evren share-consumers apply --file <dosya> --by esm-orchestrator` çalıştırabiliyor | bekliyor |
| E-F5 | Evren veritabanının FDW ağına açılması (ortak `esm-data` ağı ya da kurum ağında 5432/TLS, yalnız tüketici ağlarından) | Tüketiciler Evren veritabanına bağlanır | Evren veritabanına tüketici ağlarından TLS ile ulaşılabiliyor | bekliyor |
| E-F6 | (Öneri) `share_v1.contract` görünümüne sütun veri sınıfı (`classification`) | Orkestratör veri sınıfını tahmin ediyor; kaynağında bilinmesi daha doğru | Yoksa orkestratörün tahmini ve üretici sahibinin düzeltmesi kullanılır. Beyandaki düşüş (kişisel/kısıtlı → daha düşük) hemen uygulanmaz: eski sınıf korunur, güvenlik onaylayıcısı karar verir (ADR-0022). Evren'de ek bir şey gerekmez | bekliyor |
| E-F7 | `share-consumers apply` aracının birden çok `--file` alması ve tüketicileri birleştirmesi (aynı tüketici adı iki dosyada varsa hata); orkestratörün dosyası (`esm-consumers.yaml`) Evren sahibinin dosyasından ayrı tutulur. Dosyadan çıkan tüketicinin rolü kapatılır (`NOLOGIN`, okuyucu grubundan çıkarılır) | İstenen durum dosyası "tam liste"; ajan Evren sahibinin dosyasını yazarsa sahibin elle yaptığı kayıtları siler ya da onunla çakışır | Evren ajanı yalnız kendi dosyasını yazar ve aracı `--file <sahip> --file <ajan>` ile çalıştırır; araç hata verirse ajan dosyayı eski hâline döndürür | bekliyor |
| E-F8 | Evren aracının açtığı tüketici rolünün okuyucu grubundan yetkiyi alması (`GRANT evren_share_reader TO … WITH INHERIT TRUE` ya da rolün `INHERIT` açılması) | Rol `NOINHERIT` açılır ve grup üyeliği `INHERIT` olmadan verilirse FDW okuması "permission denied for schema share_v1" ile durur (uçtan uca testte görüldü) | Aracın açtığı rol okuyucu grubunun yetkisiyle okur | bekliyor (Evren'de doğrulanmalı) |
| E-F9 | `share-consumers` kaydında isteğe bağlı `schema` alanı: varsa araç rolü okuyucu grubuna değil, yalnız o paylaşım şemasına yetkilendirir (`USAGE ON SCHEMA`, `SELECT ON ALL TABLES IN SCHEMA`, ileride sütun düzeyi). Tüketici adı sürüm eki taşıyabilir (`grc_v2` → rol `evren_share_grc_v2`) | Evren `share_v2` yayımladığında aynı tüketici iki sürüme yan yana bağlanır; tek kayıt ve tek rol olsaydı v2 kurulumu v1'in parolasını değiştirir, v1'in kesilmesi v2'yi kapatırdı (ADR-0018) | v1 kaydı eskisi gibi şemasız; v2 ve sonrası kayıtta `schema: share_v2` taşır; ajan kaydı yazar, araç uygular (uçtan uca testteki sahte araç bunu yapıyor) | bekliyor |
| E-F10 | Evren aracı açtığı `evren_share_*` rolüne Evren ajanının veritabanı rolünü gözlemci üye yapar: `GRANT evren_share_<tüketici> TO <ajan rolü> WITH INHERIT TRUE, SET FALSE` (PostgreSQL 16+) | Kullanım ölçümü (ADR-0020): ajan, rolün oturumlarının son sorgu zamanını ancak rolün yetkilerine sahipse görür; yoksa bağlantı "ölçülmüyor" kalır ve "okunmayan bağlantı" önerisi üretilmez | Evren bağlantılarında bağlantı ekranında "Son okuma" görünür; ajan yeni yetki kazanmaz (rolün yetkisi paylaşım görünümünde SELECT) | bekliyor |

## ITSM (henüz yok)

| No | Düzenleme | Neden | Durum |
| --- | --- | --- | --- |
| I-F1 | Katılım analizi ile başlar: veritabanı PostgreSQL 16+, uygulama rolü süper kullanıcı değil, ajan, `evren.ci` için abonelik; kendi paylaşım şeması (`itsm_share_v1`: olay, değişiklik özeti) | ITSM ekosisteme orkestratörle katılır | bekliyor |
| I-F2 | Bağlantı taleplerinin değişiklik kaydı olarak ITSM'de açılması (ADR-0006 madde 5) | Onay süreci ITSM'in işi | bekliyor |
