# ADR-0020: Kullanım ölçümü (son okuma, "okunmayan bağlantı" önerisi)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0002 (ajan ve yetki modeli), ADR-0008 (ajan protokolü), ADR-0009 (öneri motoru kendisi değiştirmez),
  ADR-0011 (eşikler panelden dört gözle), ADR-0018 (sürüm geçişi), `docs/DIS-DEGISIKLIKLER.md` E-F10

## Bağlam

Onaylı bir bağlantı gerçekten kullanılıyor mu? Kullanılmayan açık erişim gereksiz risktir; sürüm geçişinde de eski
bağlantının ne zaman kesileceğini bu soru belirler. Ölçüm iş verisi görmeden yapılmalıdır (CLAUDE.md kural 8).

**Bu hangi uygulamanın işi?**

- Ölçüm ajanındır; ajan kendi veritabanında yalnız katalog sorgusu çalıştırır.
- Karar tüketici sahibinindir.
- Orkestratör yalnız gösterir ve öneri üretir; hiçbir bağlantıyı kendisi kesmez (ADR-0009).

**Gerçek `postgres_fdw` ile denendi (PostgreSQL 16):**

| Seçenek | Sonuç |
| --- | --- |
| Tüketicide `pg_stat_user_tables` ya da `pg_stat_get_numscans` | Yabancı tablo okumaları sayılmıyor (0). Tüketicide ölçüm **mümkün değil**. |
| Üreticide `pg_stat_activity`, ayrıcalıksız ajan rolüyle | Paylaşım rolünün oturumu görünüyor (pid, rol, `application_name`); ama `query_start` ve `backend_start` boş. |
| Aynısı, ajan giriş rolüne `INHERIT TRUE, SET FALSE` üye | `query_start` görünüyor: oturumdaki son sorgunun zamanı. Boşta beklerken korunuyor, her okumada ilerliyor. Üyelik kaldırılınca yine boş. |
| Ajanın yoklaması, `postgres_fdw.application_name` ile | Üreticide ayrı adla görünüyor (`esm-agent-yoklama`), ayıklanabiliyor (PostgreSQL 15+). |
| Tüketici oturumu kapanınca | Üreticideki FDW oturumu da kapanıyor; iz kalmıyor. |
| `pg_stat_statements` | Rol başına birikimli sayaç verirdi; ama eklenti ön yükleme ister, kurulum kararıdır. Ajanın yoklaması sayacı her turda artırır; sorgu metni görülmeden ayıklanamaz. |
| `pg_read_all_stats` | Zamanları gösterir; ama kümedeki bütün oturumların sorgu metnini de açar. Gereğinden geniş. |

## Karar

1. **Ölçüm üreticide, örneklemeyle yapılır.**
   - Üretici ajanı `usage_seconds` aralıkla (öntanımlı 60 sn, 10–900) giriş rollerinin oturumlarına bakar.
   - Rol başına gönderilenler: görünürlük, açık oturum sayısı, en son `query_start`.
   - Sorgu metni, istemci adresi ve veri okunmaz. SQL yalnız bu sütunları seçer (`esm_agent/usage.py`).
   - Ajan son okumayı kendi durum dosyasında biriktirir. Değer geri gitmez; tüketici oturumu kapansa da korunur.
   - **Kesintisiz gözlemin başlangıcı** (`since`) da gönderilir. Görünürlük gider ya da örnekler arasında 6 saatten uzun
     boşluk olursa gözlem yeniden başlar. "N gündür okunmuyor" yalnız kesintisiz gözlemle söylenebilir.
   - Özet katalogla gider. Orkestratör rol adını plandaki giriş rolüyle eşleştirip bağlantıya yazar
     (`orc.subscription_usage`, göç 0008).
   - Orkestratörde son okuma `GREATEST` ile yalnız ileri gider. Biçimsiz öğe yok sayılır, katalogu reddettirmez; gelecek
     zaman ve saat dilimsiz zaman alınmaz.
2. **Görünürlük en dar yetkiyle sağlanır.**
   - Genel üreticide ajan açtığı giriş rolüne kendisi üye olur: PostgreSQL 16+'da `GRANT rol TO CURRENT_USER WITH INHERIT
     TRUE, SET FALSE`, önceki sürümlerde `GRANT rol TO CURRENT_USER`.
   - Bu adım `share_role` işleminin SQL şablonundadır; yeni işlem türü yoktur. İmzalı ve dört gözlü planla uygulanır.
   - Ajan yeni yetki kazanmaz: rolün yetkisi paylaşım görünümlerinde SELECT'tir ve onu ajan zaten verir. PostgreSQL
     16+'da `SET FALSE` olduğu için ajan rolün kimliğine bürünemez.
   - Bu sürümden önce açılmış rollerde üyelik ilk kimlik yenilemesinde ya da değişiklik talebinde gelir. O zamana kadar
     bağlantı "ölçülmüyor" görünür.
   - Evren'de rolleri Evren aracı açar; aynı üyeliği araç vermelidir (E-F10). Verilmediyse bağlantı "ölçülmüyor"
     görünür.
3. **Ajanın kendi yoklaması sayılmaz.**
   - Sağlık yoklaması ve plandaki yoklama, FDW oturumunu `postgres_fdw.application_name = esm-agent-yoklama` ile açar
     (`sqlgen.probe_tag`). Üretici bu oturumları saymaz.
   - PostgreSQL 13–14 tüketicide ayar etkisizdir. Yoklama oturumu milisaniyeler sürdüğü için nadiren örneğe düşer;
     hatası "kullanılıyor" yönündedir, yanlış "okunmuyor" önerisi üretmez.
4. **Bağlantı ekranı "Son okuma" gösterir:**
   - tarih ve kaç gün önce;
   - ya da "gözlem başlangıcından beri okuma görülmedi";
   - ya da "ölçülmüyor" (görünmüyor ya da bildirim yok);
   - ya da "ölçüm güncel değil" (son bildirim bir günden eski).
5. **"Okunmayan bağlantı" önerisi** (`idle_subscription`, bilgi düzeyi, eylem: kesme talebi). Koşulların hepsi gerekir:
   - bağlantı etkin;
   - ölçüm görünür ve güncel;
   - kesintisiz gözlem en az eşik kadar;
   - son okuma eşikten eski ya da hiç yok;
   - açık talep yok;
   - sürüm geçişinin "eskisini kesin" önerisi yok.

   Eşik öntanımlı 30 gün, 7–365 arası. Panelden dört gözle değişir; büyütmek gevşetmedir (ADR-0011). Son okuma parmak
   izine girer: kapatılmış öneri, bağlantı yeniden okunup sonra yine boşta kalırsa yeniden açılır. Bildirim yoktur;
   karar acil değildir.

## Seçilmeyen yollar

- **Tüketicide ölçüm.** PostgreSQL yabancı tablo taramasını sayaçlara yazmaz. Sorgu metninden tahmin hem güvenilmez hem
  iş verisine yakındır.
- **`pg_read_all_stats`.** Bütün kümede bütün oturumların sorgu metnini açar; ajanın kimliği sızarsa zarar büyür.
- **`pg_stat_statements`.** Kurulum kararı ister. Yoklama sayacı kirletir; ayıklamak sorgu metnini görmeyi gerektirir.
- **Okumada sayaç artıran görünüm ya da işlev.** Üreticinin sözleşmesine dokunur ve okumayı yazmaya çevirir.
- **Eşik geçince kendiliğinden kesme.** Orkestratör kendi başına erişim değiştirmez (ADR-0009). Ölçüm "en az" bilgisidir.

## Sonuçlar

- **Kesme kararı veriye dayanır.**
  - Okunmayan erişim görünür olur.
  - Sürüm geçişinde eski sürümün son okunduğu gün bağlantı ekranında görünür.
- **Sınırlar:**
  - Ölçüm örneklemedir. Örnekleme aralığından kısa süren ve kapanan tüketici oturumları (ör. dakikalık toplu iş)
    görülmeyebilir. Bağlantı havuzu kullanan uygulamalarda oturum açık kaldığı için okuma görülür.
  - Öneri bu yüzden bilgi düzeyindedir ve metni tüketici sahibine sormayı söyler.
  - Okunan satır ya da sorgu sayısı ölçülmez; yalnız son okuma zamanı.
  - Zaman üretici veritabanının saatidir. On dakikadan fazla ilerideki değer alınmaz.
- **Testler:**
  - `tests/test_usage.py`:
    - ajan örneklemesi: son okuma geri gitmez; boşlukta ve görünürlük kaybında gözlem yeniden başlar;
    - SQL şablonları;
    - rapor doğrulaması;
    - görünüm durumları;
    - PostgreSQL'de öneri kuralları: eşik, kısa gözlem, görünmez, eski ölçüm, açık talep.
  - `tests/test_e2e.py`, gerçek `postgres_fdw` ile:
    - ajan gözlemci üye ama SET yetkisi yok;
    - yoklama oturumu sayılmaz;
    - tüketici okuması görünür ve oturum kapansa da korunur;
    - orkestratöre sorgu metni ve veri gitmez;
    - eski rolde ölçüm kimlik yenilemesiyle açılır;
    - Evren'de E-F10 yokken "ölçülmüyor".
  - Tarayıcı testi bağlantı ekranında son okumayı denetler.
