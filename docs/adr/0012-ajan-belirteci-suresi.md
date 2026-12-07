# ADR-0012: Ajan belirtecinin süresi ve kendiliğinden yenilenmesi

- Durum: Kabul edildi (06.12.2026)
- İlgili: ADR-0002 (ajan kimliği), ADR-0008 (ajan protokolü), ADR-0011 (süre ayarı dört gözle değişir)

## Bağlam

Ajan orkestratöre kayıtta bir kez gösterilen taşıyıcı belirteçle bağlanıyordu ve belirtecin süresi yoktu. Çalınan bir
belirteç, yeniden kayda kadar sınırsız kullanılabilirdi. Kısa ömürlü belirteç ise elle yenileme gerektirirse işletim yükü
olur ("DBA gerekmesin" hedefiyle çelişir). ASVS 2 uzun ömürlü sırların süreli ve yenilenebilir olmasını ister.

## Karar

1. **Belirteç süreli.** Süre ayardır (öntanımlı 90 gün, 7–365) ve ADR-0011 ile değişir. Uzatmak gevşetmedir. Yeni süre
   bundan sonra verilen belirteçlere uygulanır. Göçte var olan ajanlara kayıt tarihinden itibaren 90 gün verilir.
2. **Ajan kendisi yeniler.**
   - Merhaba yanıtı bitiş zamanını ve "yenile" işaretini taşır. İşaret ömrün son üçte birinde açılır.
   - Ajan `POST /agent/v1/token/rotate` ile yeni belirteç ister.
   - Yeni belirteci **önce** durum dosyasına (SQLite, 0600) yazar, **sonra** kullanır.
3. **Yeni belirteç ilk kullanımda asıl belirteç olur.**
   - Orkestratör yalnız özetini `next_token_hash` olarak saklar.
   - Ajan yeni belirteçle ilk kez geldiğinde yeni belirteç asıl olur ve eskisi o anda geçersizleşir. Eşzamanlı iki
     istekte yalnız biri terfi ettirir.
   - O ana kadar eski belirteç çalışır: yanıt kaybolur ya da ajan çökerse ajan kilitlenmez. Yeni istek, kullanılmamış
     önceki isteği geçersiz kılar.
4. **Yenilenen belirteç durum dosyasında durur.** Ayar dizini systemd altında salt okunurdur; durum dizini ajanındır ve
   aynı korumadadır (0700/0600). Kayıt, ayardaki belirtecin özetini de taşır. Ayardaki belirteç değişmişse (ajan panelden
   yeniden kaydedildi), durumdaki eski belirteç atılır ve ayardaki kullanılır.
5. **Süresi dolan belirteç reddedilir** (`401 agent_token_expired`); ileti panelden yeniden kaydı söyler. Süresi dolan
   belirteç yenileme de isteyemez.
6. **Görünürlük.**
   - Ajanlar ekranı kalan günü gösterir. Ömrün son altıda birinde uyarı, sürenin dolmasından sonra "Süresi doldu" çıkar.
   - Öneri motoru aynı durumları "Ajan belirteci" önerisi olarak üretir (uyarı / kritik). Yenileme olunca öneri
     kendiliğinden çözülür.
   - `esm-agent check` kalan günü yazar.
   - Denetim izine yenileme isteği ve terfi düşer; belirteç değeri düşmez.

## Seçilmeyen yollar

- **Orkestratörün yeni belirteci ajana itmesi.** Model çekme modelidir; orkestratör ajana bağlanmaz.
- **İki belirtecin süre boyunca birlikte geçerli kalması.** Çalınan eski belirteç gereğinden uzun yaşardı. Terfi anında
  eskisini bırakmak pencereyi bir döngüye indirir.
- **mTLS istemci sertifikası.** Daha güçlüdür ama kurum PKI'si ve sertifika dağıtımı ister. Yol haritasında seçenek
  olarak kalır. *Sonra (07.12.2026): ADR-0021 ile belirtecin yanında isteğe bağlı seçenek oldu. Oradaki değerlendirme:
  yalnız belirteç sunucu dışına sızarsa daha güçlüdür; ajan sunucusu ele geçerse fark yoktur.*

## Sonuçlar

- Çalınan bir belirteç en geç ömrü kadar yaşar. Saldırgan yeni belirteci önce terfi ettirirse gerçek ajan 401 alır; bu
  da panelde ve önerilerde görünür, belirtecin çalındığını ortaya çıkarır.
- Eski sürüm ajan yenilemez; son altıda birde uyarı çıkar.
- Testler:
  - `tests/test_agent_token.py`: süre, yenileme, terfi, yarıda kalan yenileme, yeniden kayıt, süre dolumu ve öneri,
    biçimsiz yanıt, ayardan gelen süre.
  - `test_http_transport_bearer_and_error_mapping`: belirteç değişimi.
  - Tarayıcı testinde kalan gün.
