# ADR-0024: Canlıya hazırlık: dört gözün işletilebilirliği ve geri yükleme sınaması

- Durum: Kabul edildi (07.12.2026); madde 7 Adım 19'da eklendi
- İlgili: ADR-0006 (dört göz), ADR-0011 (ayarlar), ADR-0022 (sınıf düşürme), `docs/YOL_HARITASI.md` "Ben olsam" 7 ve 9

## Bağlam

Dört göz kuraldır: talep eden kendi talebini onaylayamaz ve bu kural kapatılamaz. Ama kuralın işlemesi için onaylayacak
ikinci bir kişi bulunmalıdır. Adım 17'ye kadar orkestratör yalnız iki şeye bakıyordu: güvenlik onaylayıcısı var mı,
demo hesap açık mı. İkisi de eksikti.

- **Demo hesap onaylayıcı sayılıyordu.** Test kurulumunda tek güvenlik onaylayıcısı `demo.onayci` iken "güvenlik
  onaylayıcısı tanımlı değil" uyarısı çıkmıyordu. Canlıda demo hesaplar kapalıdır; o gün bütün üretim talepleri takılır.
- **Tıkanma sessizdi.** Örnekler:
  - Sahibi olmayan bir uygulamanın verisini isteyen talebi hiç kimse onaylayamaz.
  - Tek sahip kendi uygulamasından veri isterse ikinci göz güvenlik onaylayıcısından gelir (ADR-0006 madde 4).
    Güvenlik onaylayıcısı yoksa talep sonsuza kadar bekler.
  - Tek güvenlik onaylayıcısının kendi açtığı üretim talebini onaylayacak kimse yoktur.
  - "Her sıfat ayrı kişiden" politikası açıksa sahip ile güvenlik onaylayıcısı aynı kişi olamaz.
  Bunlar ancak bir talep takılınca fark edilir. Takılan talep de gölge süreci (onaysız elle bağlantı) doğurur.
- **Yedekten geri yükleme hiç denenmemişti.** KURULUM'da yedek alma vardı, geri yükleme yordamı yoktu. Zincirli denetim
  izinin, değiştirilemezlik tetiklerinin, kimlik sayaçlarının ve parola özetlerinin geri yüklemeden sağlam çıktığı
  varsayımdı.
- **Üretim kontrol listesi yalnız belgedeydi** (`YOL_HARITASI` §2). Maddelerin çoğu orkestratörün kendi verisinde
  görünür: kip, demo hesaplar, FDW bağlantılarının `sslmode`'u, emekli imza anahtarı, deneme bildirimi, ajanların son
  bağlanışı, KVKK dışa aktarımı. Yine de elle işaretlenen bir listeydi ve kurulum değiştikçe eskiyordu.

**Bu hangi uygulamanın işi?** Orkestratörün. Dört göz ve denetim izi orkestratörün kuralıdır. Kişileri atamak kurumun
kararıdır; orkestratör yalnız eksiği gösterir. Evren ve GRC'de iş yok.

## Karar

1. **Kural yeniden yazılmaz, denenir** (`core/approvals.blocked`).
   - Her etkin uygulama, ortam ve aynı ortamdaki tüketici için talep durumları denenir: kurma (kişisel olan ve
     olmayan) ve kesme. Talebi açabilen her kişi denenir: yönetici, tüketici sahibi ve üretici sahibi.
   - Gereksinim `requirement`, sıfatlar `capacities` ile hesaplanır. Talep eden dışındaki kişilerle karşılanabilir mi
     diye bakılır; "ayrı kişi" politikasında eşleştirme yapılır.
   - Böylece onay politikası panelden değişince (ADR-0011) denetim de kendiliğinden değişir; ikinci bir kural kopyası
     yoktur.
2. **Demo hesaplar sayılmaz.** Canlıda kapalıdırlar. Bir tıkanmayı bugün yalnız demo hesap aşıyorsa satırda "Bugün
   yalnız demo hesap aşıyor" yazar.
3. **Sonuç nedenine indirgenir; tek ekran, tek satır** (`services/readiness`).
   - Nedenler: "uygulamanın sahibi yok", "tek sahip ve ikinci göz yok", "tek güvenlik onaylayıcısı", "ayrı kişi
     politikası", "kesmede tüketici sahibi".
   - Güvenlik onaylayıcısının hiç olmaması hesap uyarısında bir kez söylenir; her uygulama için tekrarlanmaz.
   - Her satır ne yapılacağını söyler ("Ne yapmalı").
   - İlk denemede satırlar talep türüne göre gruplanmıştı ve örnek kurulumda sekiz satır çıktı. Nedene indirgenince
     iki satır kaldı. Ekran yalın kalmalı.
4. **Hesap uyarıları:**
   - gerçek güvenlik onaylayıcısı yok ya da yalnız demo hesap;
   - demo hesap etkin;
   - yönetici ya da güvenlik onaylayıcısı ilk parolasını değiştirmedi ya da parolası sızmış listede görüldü;
   - tek platform yöneticisi.
5. **Nerede görünür:**
   - **Yönetim → Canlıya hazırlık:** ekranın en üstü.
   - **`check`:** `! Dört göz: …` satırları. Çıkış kodunu değiştirmez; kurulumun ilk adımında henüz kişi yoktur ve
     `check` bu yüzden düşmemeli. Kişi eksikleri bugün de uyarı satırıdır.
   - **Giriş:** yöneticiye ve güvenlik onaylayıcısına kısa uyarı, "Dört göz N durumda tıkalı".
   - **`GET /api/readiness`:** yalnız okur. Yönetici, güvenlik onaylayıcısı ve denetçi görebilir.
6. **Geri yükleme yordamı yazıldı ve CI'da sınanıyor** (`tests/test_backup.py`, KURULUM.md §9).
   - Yordam: `pg_dump -Fc` → boş veritabanı → `pg_restore --exit-on-error` → `audit verify` → `check`. CI'da araçlar
     belgedeki gibi veritabanı konteynerinde çalışır.
   - Denetlenenler:
     - zincir ve son kaydın özeti aynı;
     - bütün tabloların satır sayısı aynı;
     - göç bekleyen yok;
     - değiştirilemezlik tetiği çalışıyor;
     - zincir kaldığı yerden sürüyor (sayaç geri geldi);
     - kişi aynı parolayla giriyor.
   - Olumsuz senaryo: geri yüklenen kayıtta değiştirilen satırı `audit verify` yakalıyor.

7. **Üretim kontrol listesi durumdan türetilir** (Adım 19, `services/readiness.checklist`).
   - Orkestratörün görebildiği on madde her açılışta yeniden hesaplanır; işaretleme yoktur, liste kendiliğinden eskimez:
     - üretim kipi ve HTTPS adresi;
     - dört göz işliyor ve hesap uyarısı yok (madde 1–4'ün sonucu);
     - demo hesaplar kapalı (ayar ve etkin demo hesap);
     - bütün veritabanı kayıtlarında `sslmode=verify-full`;
     - orkestratörün kendi veritabanı bağlantısı (yerel ya da `verify-full`; değilse "Elle");
     - imza anahtarı tanımlı ve en az bir kez yenilenmiş (emekli anahtar var; yoksa "Elle");
     - sızmış parola listesi yüklü;
     - bildirim kanalı bağlı ve deneme bildirimi gönderildi;
     - bütün etkin ajanlar son 20 dakikada bağlandı;
     - kişisel veri envanteri en az bir kez dışa aktarıldı.
   - Göremediği beş madde tek "Elle" satırında adıyla yazılır: gerçek yedeğin pilotta geri yüklenmesi, imza anahtarı
     yedeğinin kasada olması, ajan durum dizinlerinin kalıcılığı, güvenlik duvarı, SBOM'un açık yönetimine alınması.
     Orkestratör bunları bildiğini iddia etmez.
   - Durumlar üç tanedir: Tamam, Eksik, Elle. Eksik ve Elle satırları ne yapılacağını söyler.
   - Nerede görünür:
     - Yönetim → Canlıya hazırlık: tablo, "N/10 tamam".
     - `check`: `! Üretim kontrol listesi: N/10 tamam` ve altında `- Eksik:` ve `- Elle:` satırları.
     - `GET /api/readiness`: aynı liste.
   - Liste `check`'in çıkış kodunu değiştirmez (madde 5 ile aynı gerekçe) ve `✗` kullanmaz. `✗` yalnız `check`'i düşüren
     satırlardadır. İzleme sistemi `!` satırına bakar.

## Seçilmeyen yollar

- **Tıkanmayı talep anında göstermek.** Gerekli ama yetmez: talep açıldığında artık geçtir. Hazırlık denetimi kişi
  atanırken ve canlıdan önce görülür. Talep ekranındaki "Onaylar" listesi bugün de eksik sıfatı gösteriyor.
- **Dört göz tıkalıyken `check`'i düşürmek.** Kurulumun ilk adımında henüz kişi yoktur; `check` düşerse kurulum
  akışı bozulur. Kişi eksikleri bugün de uyarı satırıdır (`!`).
- **Kontrol listesini elle işaretlenen bir form yapmak.** İşaret kurulumdan bağımsız kalır: demo hesap yeniden
  açılınca ya da bir kayıt `require`'a düşünce liste "tamam" demeye devam ederdi. Türetilemeyen maddeler bu yüzden
  işaretlenmez, "Elle" satırında adıyla kalır.
- **Yedekleme aracı yazmak.** `pg_dump`/`pg_restore` yeterli ve kurumun DBA'sının bildiği araçlar. Orkestratörün işi
  yordamın çalıştığını kanıtlamak, yeni araç değil.

## Sonuçlar

- Örnek kurulum (demo onaycı, sahipsiz Evren) iki satır gösterir: "Evren CMDB: uygulamanın sahibi yok" ve "GRC
  Platformu, ITSM: tek sahibi yonetici … gerçek güvenlik onaylayıcısı yok". Bugün demo hesap ikisini de aşıyor.
- **Sınırlar:**
  - Denetim kişilerin bugün var olduğunu varsayar; izindeki kişiyi bilmez. Tek onaylayıcı bulunan her yer zaten
    "tek kişi" diye işaretlidir.
  - Denetim girişte de çalışır. Sıfatlar her durum için bir kez hesaplanır; 8 uygulama ve 300 kişide yaklaşık
    0,15 sn sürer.
  - Talep türlerinden yalnız kurma ve kesme denenir. Değiştirme ve kimlik yenileme kurmayla aynı kuralı izler.
  - Kontrol listesi orkestratörün kendi verisine bakar. "Deneme bildirimi gönderildi" kanalın bugün çalıştığını
    kanıtlamaz; "ajan bağlandı" ajan sunucusunun yedeklendiğini göstermez.
  - Geri yükleme sınaması sentetik veriyle CI'dadır. Kurumun gerçek yedeği canlıdan önce pilotta bir kez geri
    yüklenmelidir; sentetik sınama canlı kabul sayılmaz.
- **Testler:**
  - `tests/test_readiness.py` (birim): sağlıklı kurulum, sahipsiz uygulama, tek sahip, tek güvenlik onaylayıcısı, ayrı
    kişi politikası, kesmede tüketici sahibi politikası, ortamların karışmaması.
  - `tests/test_api.py` (PostgreSQL):
    - uç noktanın yetkisi;
    - demo hesap sayılmadan iki satır;
    - kişiler atanınca tıkanmanın kalkması;
    - parola uyarısı;
    - giriş uyarısı;
    - üretim kipinde demo hesap;
    - ayrı kişi politikası;
    - `check` satırları;
    - kontrol listesinin durumdan türemesi (zayıf `sslmode` ve KVKK dışa aktarımı listeyi değiştirir, `check` özeti);
    - üretim ayarı, yenilenmiş anahtar, bağlı ajanlar, deneme bildirimi ve gerçek kişilerle bütün maddelerin tamam
      olması (yalnız "Elle" kalır).
  - `tests/test_backup.py` (PostgreSQL, CI'da konteyner araçlarıyla): geri yükleme ve değiştirilmiş yedeğin
    yakalanması.
  - `tests/ui/smoke.mjs`: Yönetim'de "Canlıya hazırlık" satırları, "Ne yapmalı" ve kontrol listesi (Eksik, Elle).
