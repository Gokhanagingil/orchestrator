# ADR-0025: İzleme: `check --json` ve arka plan işçisinin nabzı

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0009 (öneri motoru), ADR-0014 (bildirimler), ADR-0024 (canlıya hazırlık), `docs/YOL_HARITASI.md` Faz 3
  ve "Ben olsam" 14

## Bağlam

Canlıya giden yolun 3. fazı "izleme" istiyor. Kurumun izleme sistemi (Zabbix, Prometheus, Nagios ya da başka biri)
orkestratörün durumunu bilmeli. Adım 19'da durum şöyleydi:

- `/api/health` yalnız yaşam yoklamasıydı: süreç ayakta ve veritabanına `SELECT 1` gidiyor. Docker'ın sağlık denetimi
  bunu kullanır.
- `check` insan için yazılmış metindi. Çıkış kodu kurulumun hazır olup olmadığını söyler (0, 1, 2); işletimde bir
  bağlantının düşmesini söylemez.
- **İşletim sorunları yalnız panelde ve bildirimlerdeydi.** Öneri motoru zaten bağlantı sağlığını, ajanı, belirteç ve
  sertifika süresini, kırıcı değişikliği ve sahipsiz bağlantıyı önem derecesiyle üretiyor; bildirimler kritik olanları
  e-postaya ve Teams'e taşıyor. Ama bildirim kanalı bozulunca kimse haberdar olmaz. İzleme ikinci kanaldır.
- **Sessiz bir boşluk vardı.** Öneri motorunu ve bildirimleri arka plan işçisi çalıştırır. İşçi turda hata alırsa yalnız
  günlüğe uyarı yazıp sürüyordu: öneriler ve bildirimler eskiyor, panel eski durumu "güncel" gibi gösteriyordu. Bunu
  ne panel ne `check` görüyordu.

**Bu hangi uygulamanın işi?** Orkestratörün: kendi işletim durumunu dışarıya okunur biçimde vermek. İzleme sisteminin
kurulması ve uyarı kuralları kurumun platform ekibinindir. Evren ve GRC'de iş yok.

## Karar

1. **Yeni ağ yüzeyi açılmaz.** İzleme sistemi orkestratör sunucusunda komut çalıştırır:
   `esm-orchestrator check --json` (compose'ta `docker compose exec -T orchestrator esm-orchestrator check --json`).
   - Komut yalnız okur: veritabanına yazmaz, dış servise istek göndermez.
   - Çıktı `check` metninin aynı satırlarıdır, anahtarlı: `items[]` = `{key, level, text, detail?}`. Satırın metni iki
     biçimde aynıdır; ikinci bir kural ya da ikinci bir metin yoktur.
   - Düzeyler: `ok`, `warning`, `critical` (işletim), `fail` (kurulum eksik, çıkış kodu 1).
   - Üst alanlar: `status` (`ok` / `warning` / `critical`), `exit_code`, `counts`, `checklist` (ADR-0024 madde 7) ve
     `operations` sayıları (işçinin yaşı, açık kritik ve uyarı önerisi, kanal başına bekleyen ve ölü ileti, bağlı ajan).
   - `status`: çıkış kodu 0 değilse ya da kritik satır varsa `critical`; uyarı varsa `warning`; yoksa `ok`.
   - Veritabanına ulaşılamazsa da JSON döner (`exit_code` 2, `status` `critical`).
2. **Çıkış kodu hazırlık anlamını korur.** İşletim satırları çıkış kodunu değiştirmez: bir bağlantının düşmesi kurulumu
   "eksik" yapmaz ve güncelleme sonrası `check` bu yüzden düşmemeli. İzleme sistemi `status` alanına bakar.
   Metin çıktısında kritik satır `!!` ile, son satır "Hazır. İşletimde N kritik durum var" diye yazılır.
3. **İşletim bölümü var olan türetmeleri okur** (`services/monitor`):
   - **İşçi:** `orc.worker_heartbeat` (göç 0012). Her tur sonunda başarı aynı işlemde, hata ayrı bağlantıyla ve yalnız
     hata türünün adıyla yazılır; hata metni sır ya da adres taşıyabileceği için tutulmaz. Durumlar: tur yok (uyarı),
     son tur başarısız (kritik), eşikten eski (kritik). Eşik aralığın üç katı, en az 10 dakika; işçi kapalıyken
     (`notify run` zamanlayıcıyla) 15 dakika. Denetim izine yazılmaz: kişi işlemi değil, işletim ölçümüdür (ajanın
     `last_seen_at` alanı gibi).
   - **Öneriler:** açık kritik öneriler tek tek, uyarı önerileri sayıyla. Gerekçeyle kapatılan öneri sayılmaz. İzlemedeki
     uyarıyı susturmanın yolu budur ve denetim izinde kalır.
   - **Bildirim kanalı:** ayarlı kanal başına yeniden denenen ileti ve son başarılı gönderimden sonra ölen ileti.
     Eskiden ölmüş ama sonra gönderim yapılmış kanal sağlıklı sayılır.
4. **İzlemeye iş verisi gitmez** (ADR-0014 ile aynı ilke): öneri türü ve uygulama adı gider; öneri başlığı, gövdesi,
   sütun adı gitmez. Kanal hatası yalnız durum kodudur.
5. **Panel de işçiyi gösterir:** Yönetim → Bildirim kanalları'nda "son başarılı tur". İşçi başarısızsa ya da durmuşsa
   yönetici ve güvenlik onaylayıcısı girişte uyarı görür. Hiç tur yoksa (sunucu yeni açıldı) uyarı yoktur.

## Seçilmeyen yollar

- **`/metrics` (Prometheus) ya da durum uç noktası.** Yeni bir dış arayüz olurdu: izleme için ayrı kimlik bilgisi,
  yetki modeli ve tehdit modeli ister. Kurumun izleme ajanı zaten sunucuda çalışır; komut yeterli. Kurum Prometheus
  kullanıyorsa JSON, sunucudaki textfile toplayıcısına küçük bir dönüştürücüyle verilebilir. Gerekirse ayrı ADR ile
  açılır.
- **İşletim sorunlarında çıkış kodunu değiştirmek.** Kurulum akışı ve güncelleme sonrası `check` düşerdi; "hazır mı"
  sorusuyla "şu an sorun var mı" sorusu karışırdı.
- **İzlemenin kendi kurallarını yazmak.** Öneri motorunun eşikleri panelden dört gözle değişir (ADR-0011); izleme aynı
  eşikleri okur, ikinci bir kopya tutmaz.
- **İşçi hatasını denetim izine yazmak.** Zincir işletim gürültüsüyle dolardı; hata kişi işlemi değildir.

## Sonuçlar

- İzleme sistemine bağlamak bir komut ve bir JSONPath kuralıdır (KURULUM §9, "İzleme").
- İşçinin sessizce durması artık üç yerde görünür: `check`, panel ve giriş uyarısı.
- **Sınırlar:**
  - Öneriler işçinin son turu kadar tazedir; bu yüzden işçi satırı ayrıca denetlenir.
  - Komut her çalıştırmada denetim zincirini baştan doğrular. Zincir çok büyürse (milyonlarca kayıt) izleme aralığı
    buna göre seçilmelidir.
  - Ajan sunucusunun kendisi (disk, süreç) bu komutla izlenmez; ajanın bağlanmaması öneri olarak görünür.
- **Testler:**
  - `tests/test_monitor.py` (PostgreSQL): işçinin durumları (tur yok, başarılı, başarısız, eşikten eski, düzelince
    kalkma), hata metninin tutulmaması, kanal sağlığı, iş verisi taşımayan öneri satırları, kapatılan önerinin
    sayılmaması, `check --json` (durum, anahtarlar, kritik öneri, çıkış kodunun değişmemesi), veritabanına
    ulaşılamadığında JSON.
  - `tests/test_api.py`: Bildirim kanalları bölümünde işçi, giriş uyarısı, yetki.
  - `tests/ui/smoke.mjs`: "son başarılı tur" satırı; sunucu metnindeki komutun kod olarak gösterilmesi.
