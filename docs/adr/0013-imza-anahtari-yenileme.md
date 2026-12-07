# ADR-0013: İmza anahtarının kesintisiz yenilenmesi

- Durum: Kabul edildi (06.12.2026)
- İlgili: ADR-0002 (imzalı niyet, sabitlenen açık anahtar), ADR-0008 (ajan protokolü), ADR-0010 (sınır: anahtar
  yenileme)

## Bağlam

Ajan orkestratörün açık anahtarını ayarında sabitler; ilk bağlantıda güvenme yoktur. Anahtarı yenilemek (kurum
politikası, personel ayrılığı, şüpheli sızıntı) her ajan sunucusunda dosya değiştirmeyi ve aynı anda yeniden başlatmayı
gerektiriyordu. Aradaki sürede ajanlar iş uygulayamıyordu. ADR-0010 bunu sınır olarak yazmıştı.

## Karar

1. **İki anahtar dönemi.** Sunucu üç ayar okur:
   - `ORC_SIGNING_KEY_FILE`: imzalayan anahtar,
   - `ORC_SIGNING_KEY_NEXT_FILE`: duyurulan sıradaki anahtar,
   - `ORC_SIGNING_KEYS_RETIRED`: emekli anahtarların parmak izleri.

   Tutarsız birleşimde sunucu açılmaz: sıradaki anahtar mevcut anahtarla aynı olamaz, emekli listesinde kullanımdaki
   anahtar bulunamaz.
2. **Güven bildirimi.**
   - Her merhaba yanıtı, **mevcut anahtarla** imzalı kısa ömürlü (10 dk) bir bildirim taşır.
   - Bildirim ajan, uygulama ve ortama bağlıdır. İçinde güvenilecek anahtarlar (mevcut + sıradaki) ve emekli parmak
     izleri vardır.
   - Ajan bildirimi yalnız **zaten güvendiği** bir anahtarla doğrularsa uygular.
3. **Ajan kuralları** (`esm_agent/keys.py`):
   - Güvenilen küme = ayardaki anahtar + bildirimle öğrenilenler − emekliler. Ajan, işi bu kümeyle doğrular.
   - Bildirimin anahtar listesi yetkilidir: listede olmayan öğrenilmiş anahtar düşer.
   - Emeklilik kalıcıdır. Emekli anahtar ayarda yazılı olsa bile bir daha kabul edilmez.
   - Bildirimi imzalayan anahtar o bildirimle emekliye ayrılamaz.
   - Küme hiçbir zaman boşalmaz.
   - Daha eski tarihli bildirim yenisinin yerine geçmez.
   - Bildirim iş yerine, iş de bildirim yerine geçemez.
4. **İlerleyiş görünür.**
   - Ajan güvendiği anahtarların parmak izlerini her merhabada bildirir.
   - Yönetim ekranındaki "İmza anahtarı" bölümü ve `esm-orchestrator check` şunu gösterir: hangi bağlı ajan sıradaki
     anahtarı aldı, hangisi eskisini bıraktı. Güvendiği anahtarları bildirmeyen eski sürüm ajan "hazır" sayılmaz.
5. **İşletim adımları** (KURULUM.md):
   1. `keygen` ile sıradaki anahtarı üret, `NEXT` olarak ver, yeniden başlat.
   2. Bütün ajanlar aldığında yeni anahtarı `KEY` yap ve eskisinin parmak izini `RETIRED`'e yaz.
   3. Ajanlar eskisini bıraktığında eski anahtar dosyasını sil.

   Ajan sunucularında hiçbir adım yoktur. İş imzası çekişte atıldığı için yeniden başlatmadan sonra bütün işler yeni
   anahtarla imzalanır.
6. **Gizli anahtar panelden geçmez.** Panel ve API yalnız parmak izi gösterir. Anahtar dosyası sunucu ayarıdır
   (0600, sır kasası).

## Seçilmeyen yollar

- **İmza zarfına anahtar kimliği (kid) eklemek.** En çok dört anahtar denendiği için gerekmez. Zarf biçimi değişmeden
  kalır; eski ajanlar yeni işleri doğrulamayı sürdürür.
- **Anahtar zinciri ya da kök anahtar (PKI).** Daha esnektir ama ikinci bir sırrın saklanmasını ve kurum PKI'si kararını
  ister. Kimlik sağlayıcısı ve PKI seçimi proje sahibinindir.
- **Panelden anahtar değiştirme.** Gizli anahtarın web katmanından geçmesi ve tek tıkla değişmesi saldırı yüzeyini
  büyütürdü.

## Sonuçlar

- Olağan yenilemede kesinti ve ajan sunucusunda iş yoktur.
- **Sınır, şüpheli sızıntı:** saldırgan eski anahtarla bildirim imzalayabilir. Ancak ajanın orkestratörle TLS
  bağlantısının arasına da girmesi gerekir; sahte bir sıradaki anahtar bile yenileme bitince yetkili listeden düşer.
  Kesin çözüm acil yenilemedir: yeni anahtar hemen `KEY` olur, eskisi `RETIRED`'e yazılır. Eski anahtarı bırakmamış
  ajanlara açık anahtar elle dağıtılır (KURULUM.md).
- Sunucu saati geri giderse yeni bildirimler, saat önceki bildirimi geçene kadar yok sayılır. Bu durum yenilemeyi
  geciktirir ama güvenliği bozmaz.
- Testler: `tests/test_key_rotation.py`.
  - Çekirdek: çoklu anahtar, bildirim içeriği, iş/bildirim ayrımı.
  - Ajan: öğrenme, emekliye ayırma, yeniden başlama.
  - Olumsuz durumlar: bilinmeyen imzalayan, başka uygulama, kendini emekliye ayırma, eski tarih, boş küme.
  - Sunucu ayarı tutarlılığı.
  - API üzerinden uçtan uca üç aşama; eski sürüm ajanın yenilemeyi bekletmesi.
