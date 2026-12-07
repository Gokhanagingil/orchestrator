# Yol haritası

Son güncelleme: 07.12.2026 (Adım 20). Bu belge **nerede durduğumuzu**, **canlıya giden yolu**, **sıradaki
işleri** ve **"Ben olsam"** önerilerini toplar. Ayrıntılı geçmiş [DURUM.md](../DURUM.md), kararlar [adr/](adr/README.md),
öteki uygulamalarda gereken düzenlemeler [DIS-DEGISIKLIKLER.md](DIS-DEGISIKLIKLER.md) belgesindedir.

Her maddede "bu hangi uygulamanın işi?" sorusu yanıtlanır (ADR-0001 kapsam süzgeci). Orkestratörün işi olmayan madde
sahibine yazılır.

## 1. Nerede duruyoruz

| Alan | Durum | Kanıt | Eksik |
| --- | --- | --- | --- |
| Katalog, sözleşme, sütun düzeyinde abonelik, plan, SQL üretimi | Tamam | Birim + PostgreSQL 16 testleri | — |
| Dört göz, kimlik, oturum, denetim izi | Tamam (yerel hesaplar) | API testleri; zincir doğrulama | OIDC, çok etkenli doğrulama |
| Ajan ve gerçek `postgres_fdw` (kurulum, değişiklik, kimlik yenileme, kesme) | Tamam (sentetik üç veritabanı) | Uçtan uca testler | **Gerçek Evren ve GRC ile denenmedi** |
| Arayüz (Türkçe, klavye, mobil) | Tamam | Statik denetim + gerçek tarayıcı testi (CI'da, kilitli Playwright) | — |
| Ayar yönetişimi: politika, eşikler, belirteç süresi (ADR-0011) | Tamam | API, veritabanı kısıtı ve tarayıcı testleri | — |
| Ajan belirteci süresi ve kendiliğinden yenileme (ADR-0012) | Tamam | API + ajan testleri | — |
| Ajan istemci sertifikası, mTLS seçeneği (ADR-0021) | Tamam (isteğe bağlı) | Birim, PostgreSQL; gerçek TLS ile nginx + uvicorn (sahte CA, CRL, başlık sahteciliği) | Kurum PKI'siyle denenmedi |
| İmza anahtarının kesintisiz yenilenmesi (ADR-0013) | Tamam | Birim + API üzerinden uçtan uca; compose'ta denendi | — |
| Öneri, sapma, sağlık, etki, katılım analizi | Tamam | API ve uçtan uca testler | — |
| Bildirimler: panel, giden kutusu, e-posta, Teams/webhook (ADR-0014) | Tamam | PostgreSQL + yerel HTTPS/SMTP sunucusu + tarayıcı testleri | Kurumun gerçek SMTP ve Teams kanalıyla denenmedi |
| Sızmış parola denetimi (ADR-0015, ASVS 2.1.7) | Tamam (liste konunca) | Birim + API testleri | Listeyi kurum koyar |
| Paylaşımlı deneme sınırı (ADR-0016, ASVS 2.2.1) | Tamam | İki uygulama örneği ve eşzamanlı deneme testleri | Kilitleme saldırısı: OIDC ile kapanır |
| KVKK envanteri ve denetim dışa aktarımı (ADR-0017) | Tamam | API + tarayıcıda indirme testi | — |
| Veri sınıfı düşürmenin dört gözü, sınıf mandalı, sahip kararının tabanı (ADR-0022, ADR-0023) | Tamam | Birim, PostgreSQL (panel, üretici beyanı, tahmin, yeni sürüm, kaynağın sıkılaşması), tarayıcı | Sınıfın kaynağı Evren'de E-F6, GRC'de G-F9 |
| Sözleşme sürüm geçişi: yan yana yeni bağlantı, kapanış tarihi (ADR-0018) | Tamam | Birim, API, gerçek `postgres_fdw` ile v1 → v2 (genel üretici ve Evren), tarayıcı | Evren'de E-F9; gerçek ortamda denenmedi |
| Kullanım ölçümü: son okuma, okunmayan bağlantı önerisi, geçiş ekranında son okuma (ADR-0020) | Tamam | Birim, PostgreSQL, gerçek `postgres_fdw` (yoklama ayıklama, eski rolde yenilemeyle açılma), tarayıcı | Evren'de E-F10; örnekleme kısa oturumları kaçırabilir |
| Canlıya hazırlık: dört gözün işletilebilirliği, yedekten geri yükleme sınaması, durumdan türetilen üretim kontrol listesi (ADR-0024) | Tamam | Birim (bütün talep durumları), PostgreSQL, CI'da konteyner araçlarıyla geri yükleme, tarayıcı | Kişileri kurum atar; gerçek yedek pilotta bir kez geri yüklenmeli |
| İzleme: `check --json`, işletim durumu, arka plan işçisinin nabzı (ADR-0025) | Tamam | PostgreSQL (işçi durumları, kanal sağlığı, JSON), API, tarayıcı | Kurumun izleme sistemine bağlanmadı |
| Kurulum paketi (compose, systemd, imaj) | Tamam | Docker'da denendi; CI'da imaj işi | İmaj imzası ve kayıt defteri (proje sahibinin kararı) |
| SBOM (CycloneDX 1.5, ADR-0019) | Tamam | CI yapıtı; kilit dosyasıyla bire bir test | Taban imajın işletim sistemi paketleri yok |
| Güvenlik taramaları (bandit, pip-audit, gitleaks) | Temiz | CI güvenlik işi | — |
| **Öteki uygulamalardaki düzenlemeler** | **0 / 21 yapıldı** | DIS-DEGISIKLIKLER.md | **Canlıya geçişin asıl engeli** |

Özet: orkestratör tarafı test ortamında pilota hazır. Canlıya geçişi Evren ve GRC tarafındaki düzenlemeler belirliyor;
bunlar proje sahibinin talimatıyla o depolarda yapılmadı.

## 2. Canlıya giden yol (sıralı)

| Faz | İş | Kimin işi | Bitti sayılır |
| --- | --- | --- | --- |
| 0 | Evren E-F3 (dal → `main`), E-F7, E-F8, E-F1, E-F4, E-F5 | Evren sahibi | `share_v1` ve araç `main`'de; iki dosya desteği |
| 0 | GRC G-F2 (süper kullanıcı olmayan uygulama rolü), G-F1 (FDW ağı), G-F3, G-F4 | GRC sahibi | GRC test ortamında ajan çalışıyor |
| 1 | Orkestratörün test kurulumu (`deploy/compose.yaml`), iki gerçek kişi (yönetici + güvenlik onaylayıcısı) | Platform | `check` → "Hazır." |
| 1 | **GRC ← Evren** (test): `ci`, `ci_support`; GRC CMDB seçicisi yabancı tablodan okur (G-F5), Table API bir süre yanında | GRC sahibi + Evren sahibi onayı | Bir hafta sağlıklı, sapma yok |
| 2 | ITSM katılımı (I-F1): katılım analizi, ajan, `itsm_share_v1` | ITSM ekibi | Analiz %100 |
| 2 | **ITSM ← Evren** (`ci`, `ci_relation`), **ITSM ← GRC** (G-F6 `grc_share_v1`, G-F7) | Uygulama sahipleri | Test ortamında sağlıklı |
| 3 | Üretim: demo hesabı kapalı, OIDC, bildirim kanalı bağlı, yedek geri yükleme denemesi, izleme (`check --json` kurumun izleme sistemine bağlı) | Platform + güvenlik | Üretim kontrol listesi (aşağıda) |
| 4 | PPM ve CRM katılımı | Uygulama ekipleri | Katılım analiziyle |

**Üretim kontrol listesi.** Orkestratörün görebildiği maddeler **Yönetim → Canlıya hazırlık** ekranında ve `check`
çıktısında durumdan türetilir ("N/10 tamam"); elle işaretlenmez, kurulum değişince kendiliğinden değişir (ADR-0024
madde 7). Liste tamam olmadan canlıya geçilmez.

Panelde ve `check`'te (türetilen):

- Üretim kipi ve HTTPS adresi (`check` de temiz).
- Dört göz gerçek kişilerle işliyor; en az iki gerçek onaylayıcı, hesap uyarısı yok.
- Demo hesaplar kapalı (`ORC_ALLOW_DEMO=0`, hesap devre dışı).
- Bütün veritabanı kayıtlarında `sslmode=verify-full`; orkestratörün kendi veritabanı bağlantısı da.
- İmza anahtarı tanımlı ve yenilemesi bir kez denendi (KURULUM.md §9).
- Sızmış parola listesi yerinde.
- Bildirim kanalı bağlı ve deneme bildirimi geçti (Yönetim → Bildirim kanalları).
- Bütün ajanlar bağlı.
- KVKK kişisel veri envanteri dışa aktarıldı (Denetim izi → Dışa aktar) ve veri sorumlusunun envanterine eklendi.

Elle doğrulanır (orkestratör göremez; listede "Elle" satırı):

- Kurumun gerçek yedeği pilotta bir kez geri yüklendi (`audit verify`; yordam KURULUM §9, CI sentetik veriyle sınıyor).
- İmza anahtarı yedeği kasada.
- Ajan belirteçleri yalnız 0600 dosyalarda; ajan durum dizinleri kalıcı ve yedekli (yenilenen belirteç ve güvenilen
  imza anahtarları orada).
- Güvenlik duvarı kuralları KURULUM.md bölüm 7'deki tablo kadar dar.
- Canlıya giden sürümün SBOM'u (CI yapıtı) kurumun açık yönetimi aracına alındı.
- `check --json` kurumun izleme sistemine bağlı; `status` kritikse nöbetçiye gidiyor (KURULUM §9, "İzleme").

## 3. Yapılacaklar (orkestratör)

### Şimdi: canlıdan önce

1. **Kurumsal kimlik (OIDC) ve çok etkenli doğrulama.** Evren'in sözleşmesi Entra ID kimliklerini taşıyor; kurum
   büyük olasılıkla Entra ID kullanıyor. Yerel hesaplar yalnız acil durum için kalır. Bunu ASVS V2/V3 istiyor.
   *Orkestratörün işi.*
2. **Gerçek ortamda uçtan uca kabul testi** (Faz 1). Sentetik testler canlı kabul sayılmaz (CLAUDE.md tamamlanma
   tanımı). Bildirim kanalları da burada kurumun gerçek SMTP ve Teams kanalıyla sınanır.

Bitti (Adım 20, 07.12.2026):

- izleme: `check --json` aynı satırları anahtarıyla verir. Yeni ağ ucu yok. Çıkış kodu hazırlığı, `status` işletimi
  söyler (ADR-0025).
- `check`'in işletim bölümü: arka plan işçisinin nabzı (yeni), açık kritik ve uyarı önerileri, bildirim kanalının
  gönderebilmesi.
- işçinin sessizce durması artık görünür: `check`, Yönetim → Bildirim kanalları, giriş uyarısı.
- sunucu metinlerindeki komutlar arayüzde kod olarak gösterilir (ham ters tırnak yoktu).

Bitti (Adım 19, 07.12.2026):

- üretim kontrol listesi panelde ve `check`'te: orkestratörün görebildiği on madde kendi verisinden ve ayarından
  türetilir (Tamam / Eksik), göremediği beş madde "Elle" satırında adıyla durur; her eksik ne yapılacağını söyler
  (ADR-0024 madde 7).

Bitti (Adım 18, 07.12.2026):

- canlıya hazırlık: dört göz bugünkü kişilerle bütün talep durumlarında denenir (demo hesaplar sayılmaz); tıkanma
  nedenine göre tek satır ve "ne yapmalı" (Yönetim, `check`, giriş uyarısı); yönetici ve onaylayıcı parola uyarıları
  (ADR-0024),
- yedekten geri yükleme yordamı KURULUM §9'a yazıldı ve CI'da her çalıştırmada sınanıyor ("Ben olsam" 9).

Bitti (Adım 17, 07.12.2026):

- sahip kararının tabanı: karar verildiği andaki kaynak sınıfı saklanır; kaynak değişip karardan sıkı bir sınıf
  bildirirse sıkılaştırma hemen uygulanır ve karar kalkar; listede kaynağın sınıfını seçmek kaynağa döndürür
  (ADR-0023),
- katalogdaki sınıf beyanı doğrulanıyor (bilinmeyen değer reddedilir),
- uygulamanın gezilebilir tanıtım sürümü (claude.ai artifact; gerçek arayüz, kaydedilmiş sentetik yanıtlar; üretim aracı
  `tools/demo/build.py`, arayüz değişince yeniden çalıştırılır).

Bitti (Adım 16, 07.12.2026):

- veri sınıfı düşürmenin dört gözü: kişisel ya da kısıtlı sınıftan her düşüş (panel, üreticinin beyanı, tahmin, yeni
  sürüm şeması) öneri olarak bekler, eski sınıf geçerli kalır; güvenlik onaylayıcısı (öneren değil) karar verir;
  onay kutusu, bildirim, denetim izi, KVKK envanterinde bekleyen düşürme (ADR-0022),
- GRC paylaşımının kişi sütunları (`owner`, `approver`) tahminde artık kişisel; beyan önerisi G-F9.

Bitti (Adım 15, 07.12.2026):

- ajan istemci sertifikası (mTLS) seçeneği: doğrulama ters vekilde (ajan CA'sı, CRL), adın ajanla eşleşmesi
  orkestratörde, başlıklara yalnız güvenilen vekilden güven, "eşleşmeli/zorunlu" ayarı dört gözle, `esm-agent check`
  tanısı, bitiş önerisi (ADR-0021); gerçek TLS ile nginx üzerinden test edildi, CI'da zorunlu,
- sürüm geçişi tablosunda son okuma ve "taşınmış görünüyor" işareti (eski bir haftadır okunmuyor, yeni okunuyor).

Bitti (Adım 14, 07.12.2026):

- kullanım ölçümü: üretici ajanı giriş rollerinin FDW oturumlarından son okumayı örnekler, bağlantı ekranında "Son
  okuma", "okunmayan bağlantı" bilgi önerisi (ADR-0020); ölçümün mümkün olduğu önce gerçek `postgres_fdw` ile
  doğrulandı (tüketicide mümkün değil),
- `httpx2` geçişi gerekçeyle ertelendi (aşağıda, Bakım).

Bitti (Adım 13, 07.12.2026):

- sözleşme sürüm geçiş yardımcısı: eski sürümdeki bağlantılar, sütun eşlemesi, sihirbaz taslağı, kapanış tarihi,
  yaklaştıkça öneri ve bildirim (ADR-0018); bu sırada bulunan paylaşılan giriş rolü hatası düzeltildi,
- SBOM (CycloneDX 1.5) CI yapıtı, yeni araç olmadan (ADR-0019).

Bitti (Adım 12, 07.12.2026):

- paylaşımlı deneme sınırı (PostgreSQL, bütün örneklerde ortak) ve parola değiştirme sınırı (ADR-0016),
- KVKK kişisel veri envanteri, talep geçmişi ve denetim izinin CSV dışa aktarımı (ADR-0017),
- CI eylemleri Node 24 sürümlerine sabitlendi, checkout git kimliğini bırakmıyor.

Bitti (Adım 11, 07.12.2026):

- bildirimler: panel kutusu, giden kutusu ve yeniden deneme, e-posta (SMTP), Teams/genel webhook, kişi tercihi
  (ADR-0014),
- sızmış parola denetimi, çevrimdışı liste (ADR-0015).

Bitti (Adım 10, 06–07.12.2026):

- politika ve eşiklerin panelden dört gözle değişmesi (ADR-0011),
- ajan belirtecinin süresi ve kendiliğinden yenilenmesi (ADR-0012),
- imza anahtarının kesintisiz yenilenmesi (ADR-0013),
- tarayıcı testinin CI'da çalışması.

### Sonra

1. **ITSM değişiklik kaydı entegrasyonu** (I-F2). Bağlantı talebi ITSM'de değişiklik kaydı olarak açılır; onaylar
   ITSM'in değişiklik danışma kurulundan da gelebilir. *Onay sürecinin sahibi ITSM; orkestratör kaydı açar ve sonucu
   okur.*
2. ~~Ajan kimliği için mTLS seçeneği~~ → Adım 15, ADR-0021. Kalan: kurum PKI'siyle gerçek ortamda deneme.
3. **Veri sınıfı kaynağında** (E-F6, G-F9). *Üretici uygulamaların işi.* Orkestratör tarafı Adım 16'da bitti:
   düşürme güvenlik onayına bağlı (ADR-0022); beyan gelince ek iş gerekmez.
4. **Tedarik zinciri (proje sahibinin kararıyla):** imaj imzası (cosign; kurum anahtarı mı, Sigstore mu), kayıt defteri,
   SBOM'un imaja bağlanması, imaj düzeyinde SBOM ve açık taraması (ADR-0019), sürüm notları.
5. **Bakım: test istemcisinin `httpx2`'ye geçişi (ertelendi, 07.12.2026).** Starlette `httpx` ile test istemcisini
   kullanımdan kaldırdı ama hâlâ çalışıyor; yalnız geliştirme bağımlılığı, imaja girmez. `httpx2` yeni adla yayımlanmış
   bir paket ve yeni bağımlılıklar getiriyor (`httpcore2`, `truststore`). Üst verisi httpx'in yazarını ve
   `github.com/pydantic/httpx2`'yi gösteriyor; ama yayın tanıklığı (PyPI trusted publishing) buradan doğrulanamadı.
   Gerekmeden yeni adlı paket almak tedarik zinciri riskidir. **Ne zaman:** Starlette `httpx` desteğini kaldırdığında
   (CI testleri hemen kırılır) ya da yayın tanıklığı doğrulandığında; gerekçe, ADR ve hash kilidiyle.
6. **Kullanım ölçümünün derinleşmesi** (ADR-0020 sonrası): kurum `pg_stat_statements` kullanıyorsa rol başına okuma
   sayısı (yoklama ayıklanabilirse). Sürüm geçişi ekranındaki son okuma Adım 15'te yapıldı.

### İleride

- PPM ve CRM katılımı (katılım analiziyle).
- Okuma yükü ağır bağlantılarda FDW yerine mantıksal çoğaltma seçeneği. Bu yeni ADR gerektirir: veri taşımak
  orkestratörün kapsamı dışında (ADR-0001), karar uygulama sahiplerinindir.
- Bölgeler ya da kurumlar arası federasyon.

## 4. Ben olsam

Bunlar kural değil, gerekçeli tavsiyelerdir; karar proje sahibinindir.

1. **Önce GRC'nin süper kullanıcı uygulama rolünü düzeltirdim (G-F2), sonra FDW.** Süper kullanıcı bütün kullanıcı
   eşlemelerini, yani FDW parolalarını görür ve değiştirir. Bu düzeltilmeden açılan bağlantının güvenlik değeri düşer.
2. **İlk canlı bağlantı olarak GRC ← Evren'i küçük açardım:** yalnız `ci` ve `ci_support`, yalnız gereken sütunlar.
   Kişisel sütunlar (`owned_by_name`, `managed_by_name`, `*_entra_id`) GRC'nin işine yaramıyorsa seçilmemeli: amaç
   yazmak ve güvenlik onayı gerekir, faydası yoktur. Table API iki hafta yedek olarak açık kalmalı.
3. **Evren'de ilk iş E-F3'ü yaptırırdım:** `share_v1` bugün yalnız çalışma dalında. Bütün plan bu dalın `main`'e
   alınmasına dayanıyor.
4. **Kırıcı değişikliği yeni sürüm şemasıyla yapardım.** Sütun kaldırmak ya da tip değiştirmek `share_v2` demektir;
   `share_v1` en az 90 gün yaşar. Geçiş yardımcısı (ADR-0018) yolu gösterir: yeni bağlantı eskisinin yanında açılır,
   sorgular taşınır, eskisi kesilir. Bu kural iki ekibin sözleşmesine yazılmalı. Tüketici uygulamalar FDW yerel şema
   adını ayardan okursa (G-F8) geçiş bir ayar değişikliğine iner.
5. **ITSM'i baştan katılım analiziyle başlatırdım.** `itsm_share_v1` görünümleri tasarım aşamasında yazılmalı (ham tablo
   değil), uygulama rolü süper kullanıcı olmamalı, ajan ilk sürümle gelmeli. Bu, GRC'deki geriye dönük düzeltmeleri
   ITSM'de hiç yaşamamak demektir.
6. **Orkestratörü ayrı, küçük bir sanal makinede ve kendi veritabanıyla çalıştırırdım,** uygulama kümelerinden ayrı.
   Orkestratör iş verisi görmez; ele geçirilse bile ajanların yerel değişmezleri onu sınırlar. Ayrı tutmak bu sınırı
   korur.
7. **Demo onaylayıcıyı ilk gerçek bağlantıdan önce kapatırdım** ve en az iki gerçek onaylayıcı atardım: biri uygulama
   tarafından, biri güvenlikten. Dört göz ancak gerçek iki kişiyle anlam taşır. **Yönetim → Canlıya hazırlık** boş
   görünmeden ve oradaki üretim kontrol listesi "10/10 tamam" demeden canlıya geçmezdim (ADR-0024).
8. **Öneri ekranını haftalık 15 dakikalık bir rutine bağlardım.** Kapatılan öneriler gerekçeli kalır, böylece denetimde
   "neden görmezden gelindi?" sorusunun yanıtı hazırdır.
9. **Yedekten geri yüklemeyi canlıdan önce bir kez denerdim.** Denenmemiş yedek yedek sayılmaz. Geri yüklemeden sonra
   `audit verify` ile zincir doğrulanır. Yordam KURULUM §9'da; CI onu sentetik veriyle her çalıştırmada sınıyor
   (ADR-0024), ama kurumun gerçek yedeği pilotta bir kez geri yüklenmeli.
10. **ITSM'in değişiklik süreciyle birleştirmeyi (I-F2) ikinci faza koyardım,** ilk faza değil. Önce bağlantı mekanizması
    gerçek ortamda kanıtlanmalı; onay kanalını değiştirmek ondan sonra kolaydır.
11. **İmza anahtarını canlıdan önce bir kez yenilerdim** (KURULUM.md §9). Yedek gibi, denenmemiş yenileme de acil
    durumda işe yaramaz. Pilot ortamda on dakikalık bir iştir ve bütün ajanların güncel olduğunu da gösterir.
12. **Ajan belirteci süresini 90 günde bırakırdım.** Yenileme kendiliğinden olduğu için kısaltmanın işletim maliyeti
    düşüktür, ama 30 günün altı uzun bakım pencerelerinde ajanı gereksiz yere kilitler. Süreyi uzatmak gevşetmedir ve
    güvenlik onayı ister.
13. **E-postayı kişiye, Teams'i ekibe bağlardım; ikisini de açardım.** Kararı bekleyen kişi e-postayla haberdar olur;
    ekip kanalı kritik durumları ve "kim bekliyor?" sorusunu görünür kılar. Teams kanalını yalnız platform ve güvenlik
    ekibine açardım: başlıklar iş verisi taşımasa da hangi uygulamanın hangisine bağlandığını gösterir.
14. **Sızmış parola listesini yılda iki kez güncellerdim** ve `check --json`'u izleme sistemine bağlardım (KURULUM §9,
    ADR-0025): `status` kritikse nöbetçiye, uyarıysa iş saatinde. Liste kaybolursa yeni parola kabul edilmediği için
    sorun hemen görünür. OIDC gelince bu yalnız acil durum hesaplarını korur.
15. **KVKK envanterini orkestratörden alırdım, elle tutmazdım.** Her yeni kişisel veri bağlantısından sonra ve yılda
    bir kez kişisel veri envanterini dışa aktarıp veri sorumlusuna verirdim. "Sınıfın kaynağı: orkestratörün tahmini"
    yazan satırları üretici sahibine onaylatırdım; tahmin tutucudur ama envanterde sahibin kararı olmalı.
16. **Kapanış tarihini 90 günün altına indirmezdim,** güvenlik açığı dışında. Tüketici ekibinin sorgu taşıması kendi
    sürüm takvimine bağlıdır; erken tarih ekipleri acele, denenmemiş geçişe iter. Erken kapanış gerekiyorsa (eski
    görünüm yetkisiz satır gösteriyor gibi) güvenlik onaylayıcısı gerekçesini yazarak verir ve tüketicilere ayrıca haber
    verirdim.
17. **İmaj imzasında kurum içi kayıt defteri ve kurum KMS anahtarını seçerdim** (ADR-0019): Sigstore'un kamuya açık
    günlüğü kurum dışına iz bırakır. SBOM'u imaja tanık olarak bağlar, dağıtımda imzayı doğrulatırdım.
18. **"Okunmayan bağlantı" önerisini üç ayda bir gözden geçirirdim** ve tüketici sahibine sorarak keserdim; eşiği 30
    günde bırakırdım. Canlıya geçişte var olan bağlantılara bir kez kimlik yenileme yapar (ölçüm böylece başlar), ayda bir
    çalışan işler için öneriyi gerekçeyle kapattırırdım.
19. **mTLS'i yalnız kurum PKI'si hazırsa açardım,** kendinden imzalı bir CA kurmazdım (ADR-0021): kazanç, belirtecin
    sunucu dışına sızmasına karşı ikinci etken ve ajan uçlarının dışarıya kapanmasıdır; ajan sunucusu ele geçerse
    korumaz. Açarsam önce "eşleşmeli", bütün ajanlar "Eşleşiyor" olunca "zorunlu", sonra nginx'te
    `ssl_verify_client on`. Sertifika ömrünü PKI'nin standardında bırakır, yenilemeyi kurumun otomasyonuna bağlardım.
20. **Sınıf düşürmeyi güvenlik onaylayıcısının haftalık rutinine koyardım** ve ret gerekçesini üretici sahibiyle
    konuşurdum (ADR-0022). Evren E-F6'yı yayımladığında ilk katalogda çok sayıda öneri açılabilir: beyan tahminden
    düşükse her sütun ayrı öneridir. Bunu toplu onaylamaz, önce Evren sahibiyle sütun listesini gözden geçirirdim;
    kişisel sütunu "iç" beyan etmek KVKK envanterinden düşürmek demektir.

## 5. Bilinen sınırlar

- Öneriler katalog sıklığı kadar tazedir (öntanımlı 15 dk); bildirimler en geç bir işçi turunda (30 sn) çıkar.
- Hesap kilidi kilitleme saldırısına açıktır: kullanıcı adını bilen biri hesabı tekrar tekrar kilitleyebilir (ADR-0016). OIDC ve çok etkenli doğrulamayla kapanır.
- Bildirim tercihi kanal bazındadır (e-posta açık/kapalı), tür bazında değildir. Sorunlu (çalışmayan değil) bağlantı
  uyarısı bildirim üretmez; panelde öneri olarak kalır.
- Veri sınıfı tahmini kurallıdır ve tutucudur (ör. `phone_model` kişisel sayılır); düzeltmeyi üretici sahibi yapar.
  Kişisel ya da kısıtlı sınıftan düşürme güvenlik onayı bekler (ADR-0022). Sütun kaldırılıp yeniden eklenirse yeni
  sütun sayılır ve tabanı yoktur. Sahip kararı kalkınca sahibe ayrı bildirim gitmez (denetim izinde ve sözleşmede
  görünür; ADR-0023).
- Üreticinin satır kapsamı (Evren sınıf ve müşteri kapsamı) Evren'in kendi aracıyla denetlenir; orkestratör Evren'in
  kaydını görmez.
- Sertifikalı FDW eşlemesi tüketicide süper kullanıcı ister (PostgreSQL 16; ADR-0003). Öntanımlı yol SCRAM
  doğrulayıcısıdır.
- Compose kurulumunda orkestratör ile kendi veritabanı arasında TLS yoktur (aynı makine, iç ağ).
- Sürüm geçişinde sütun yeniden adlandırması tahmin edilmez; eşlemeyi kişi sihirbazda yapar. Sertifikalı bağlantıda yeni
  sürümün rolü için yeni sertifika gerekir (ADR-0018).
- SBOM taban imajın işletim sistemi paketlerini kapsamaz ve imzasızdır (ADR-0019).
- Kullanım ölçümü örneklemedir: örnekleme aralığından kısa süren ve kapanan tüketici oturumları görülmeyebilir; okuma
  sayısı ölçülmez. PostgreSQL 13–14 tüketicide ajanın yoklaması ayıklanamaz (yalnız "kullanılıyor" yönünde yanılır).
  Bu sürümden önce kurulan bağlantılarda ölçüm ilk kimlik yenilemesiyle başlar (ADR-0020).
- Ajan sertifikası başlıklarına güven ağa dayanır: orkestratör portuna güvenilen vekil adresinden erişebilen (ör. aynı
  sunucudaki yerel kullanıcı) başlığı taklit edebilir; sınır `X-Forwarded-For` ile aynıdır ve ajan belirteci yine
  gerekir. Sertifika bitiş tarihi ajanın bildirimidir; mTLS kurum PKI'siyle denenmedi (ADR-0021).
