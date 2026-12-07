# ADR-0021: Ajan istemci sertifikası (mTLS) seçeneği

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0008 (ajan protokolü), ADR-0010 (dağıtım), ADR-0011 (ayarlar panelden dört gözle), ADR-0012 (ajan
  belirteci), `docs/KURULUM.md` §2 ve §6

## Bağlam

Ajan, orkestratöre taşıyıcı belirteçle (ADR-0012) kimlik kanıtlar. Belirteç süreli ve kendiliğinden yenilenir.
Kurumların bir kısmı ise makineden makineye her bağlantıda kurum PKI'sinin verdiği istemci sertifikasını şart koşar.

**Bu hangi uygulamanın işi?**

- Sertifikayı vermek, yenilemek ve iptal etmek kurum PKI'sinin işidir. Orkestratör sertifika dağıtmaz, CA tutmaz.
- TLS'i ters vekil sonlandırır (KURULUM §2: nginx, orkestratör `127.0.0.1:8095`'te düz HTTP). Sertifikayı doğrulamak
  da vekilin işidir: kurum CA'sı ve CRL'i oradadır.
- Orkestratör yalnız "doğrulanmış sertifikanın adı bu ajanınki mi?" sorusunu yanıtlar ve kayda geçirir.
- Ajan, sertifikayı ve anahtarı dosyadan okur ve bağlantıda sunar.

### İtiraz: mTLS neyi kazandırır, neyi kazandırmaz?

Seçenek yapıldı; ama "belirteçten daha güvenli" diye satılmamalı:

| Saldırı | Yalnız belirteç | Belirteç + mTLS |
| --- | --- | --- |
| Ağdan dinleme, ortadaki adam | TLS korur | Aynı |
| Ajan sunucusu ele geçirildi | Belirteç çalınır | Anahtar aynı sunucuda, aynı kullanıcıyla: o da çalınır. **Kazanç yok** |
| Belirteç sunucu dışına sızdı (yedek, yanlış kopyalanan dosya, günlük) | Saldırgan ajan gibi bağlanır | Anahtar da sızmadıysa bağlanamaz. **Kazanç var** |
| Kimliği doğrulanmamış biri ajan uçlarını yoklar | Uç açık, 401 döner | Ajan dinleyicisi sertifikasız bağlantıyı TLS'te keser. **Saldırı yüzeyi küçülür** |
| Ajan devre dışı bırakılmalı | Panelden iptal | Panelden iptal, ya da CRL ile vekilde. **İkinci yol** |
| Kurum politikası "makine bağlantısı mTLS olmalı" | Karşılanmaz | Karşılanır |

Sonuç: kazanç yüzey küçültme, ikinci etken ve uyumluluktur. Bu yüzden seçenek **isteğe bağlıdır ve öntanımlı
kapalıdır**. Kurum PKI'si yoksa açılması önerilmez; kendinden imzalı bir "orkestratör CA'sı" kurmak yeni bir sır ve
yeni bir işletim yükü getirir.

## Karar

1. **TLS ve sertifika doğrulaması ters vekildedir.**
   - Ajanlar için ayrı bir nginx dinleyicisi açılır (ayrı ad ya da port). Yalnız `/agent/` iletilir.
   - Dinleyicide `ssl_client_certificate` kurumun **yalnız ajanlara ayrılmış** CA'sıdır. Genel kurum CA'sı kullanılmaz:
     onunla her kurum sertifikası geçer.
   - İptal için `ssl_crl` ve `ssl_verify_depth` kullanılır.
   - Vekil sonucu iki başlıkla iletir ve istemcinin gönderdiği aynı adlı başlığı **ezer**:
     - `X-ESM-Client-Verify: $ssl_client_verify`
     - `X-ESM-Client-DN: $ssl_client_s_dn`
   - Panel dinleyicisi de aynı iki satırı taşır (orada değer `NONE` olur). Böylece istemci hiçbir dinleyiciden sahte
     başlık geçiremez.
2. **Başlıklara yalnız güvenilen vekilden gelince güvenilir.**
   - Güven modeli `X-Forwarded-For` ile aynıdır: `--forwarded-allow-ips` (compose'ta `ORC_TRUSTED_PROXY`).
   - uvicorn'un vekil ara katmanı istemci adresini değiştirdiği için uygulama, isteğin vekilden gelip gelmediğini sonradan
     bilemez. Bu yüzden `serve`, uygulamayı `api/proxy.py` ile sarar. En dıştaki süzgeç, güvenilmeyen adresten gelen
     istekte iki başlığı siler. Hemen içinde aynı adres listesiyle uvicorn ara katmanı vardır.
3. **Eşleşme adla yapılır, parmak iziyle değil.**
   - Sertifikanın tek CN'i `esm-agent.<uygulama>.<ortam>` olmalıdır (ör. `esm-agent.grc.uretim`).
   - CN yoksa, birden çoksa ya da ad biçimsizse eşleşme sayılmaz (`core/clientcert.py`).
   - Ad yenilemede değişmez: sertifika yenilenince orkestratörde bir şey yapılmaz.
   - Parmak izi kaydı reddedildi (aşağıda).
4. **İki ayar, panelden dört gözle (ADR-0011): `agent_mtls`.**

   | `bind` (eşleşmeli) | `required` (zorunlu) | Davranış |
   | --- | --- | --- |
   | kapalı | kapalı | Öntanımlı. Sertifika durumu yalnız kaydedilir; Ajanlar ekranında görünür. |
   | açık | kapalı | Sertifika sunulduysa adı ajanla eşleşmeli. Sertifikasız ajan geçer: geçiş dönemi. |
   | — | açık | Her ajan istemci sertifikasıyla ve eşleşen adla gelmeli. |

   - Açmak sıkılaştırmadır: ikinci bir yönetici onaylar.
   - Kapatmak gevşetmedir: yalnız güvenlik onaylayıcısı onaylar.
   - Ayar ajan başına değil, ortak tutulur. Ajan başına "zorunlu" seçeneği reddedildi: hangi ajanın hazır olduğu
     Ajanlar ekranından ("N / M ajan sertifikayla bağlanıyor") ve `esm-agent check` çıktısından zaten görünür; ajan
     başına bir anahtar ayrıca dört göz ister ve unutulan bir istisna kalıcı açık olur.
5. **Ret ve kayıt.**
   - Ret `403 agent_certificate` döner ve ajan günlüğüne Türkçe gerekçe düşer.
   - Ret, isteğin işleminden ayrı bir bağlantıyla kaydedilir: istek geri alınsa da kayıt kalır. Denetim izine
     `agent_certificate_rejected` düşer.
   - Durum ya da ad değişince `agent_certificate_changed` yazılır. Aynı durum her istekte yazılmaz; saatte bir tazelenir.
6. **Ajan tarafı.**
   - Ayarda `orchestrator.client_cert_file` ve `orchestrator.client_key_file` birlikte verilir. Yalnız `https://`
     adresle kullanılır.
   - Anahtar dosyası 0600 olmalıdır; gevşek izinde ajan açılmaz. Ajan anahtarın içeriğini tutmaz, `ssl` yükler.
   - `esm-agent check` şunları gösterir:
     - sertifikanın adı ve bitişi;
     - ad yanlışsa hata, 30 günden az kaldıysa uyarı;
     - orkestratörün sertifikayı nasıl gördüğü (`hello` yanıtı). Sertifika sunulduğu hâlde orkestratör "yok"
       görüyorsa vekil ayarı ya da ajanın bağlandığı adres yanlıştır.
   - Ajan adı ve bitişi `hello` yeteneklerinde bildirir.
7. **Bitiş önerisi** (`agent_cert`). Yalnız vekilin doğruladığı ve ajana bağlanan sertifika için verilir:
   - 30 günden az kaldıysa uyarı;
   - 7 günden az kaldıysa ya da süresi dolduysa kritik.

   Süresi dolan sertifikayı vekil reddeder; ajan bağlanamaz ama bağlantılar çalışır.

## Seçilmeyen yollar

- **mTLS'i uvicorn'da sonlandırmak.** Kurulum TLS'i vekilde sonlandırıyor (KURULUM §2). İkinci bir TLS ucu, sertifika
  ve anahtar dosyalarını konteynere taşır; CRL güncellemesi uygulamanın işi olur.
- **Parmak izi kaydı ve yenilemede panelden güncelleme.** Her yenilemede ajan başına bir panel işi doğurur. Unutulursa
  ajan kesilir. İptal zaten CRL ile vekilde yapılır. Ad üzerinden eşleşme yenilemeye dayanıklıdır.
- **Orkestratörün kendi CA'sı ve sertifika dağıtımı.** Sertifika vermek PKI'nin işidir. Ayrıca bir CA anahtarı
  orkestratörde sır demektir; CLAUDE.md kural 4'e aykırıdır.
- **Belirteci kaldırıp yalnız sertifika.** Anahtar ve belirteç aynı sunucuda durur. Belirteç süreli, kendiliğinden
  yenilenen ve panelden iptal edilen kimliktir; mTLS onun yerine geçmez, yanına eklenir.
- **Vekil ile uygulama arasında paylaşılan sır başlığı.** nginx ayarında bir sır daha demektir. Güvenilen adres modeli
  `X-Forwarded-For` için zaten kabul edilmiş durumda.

## Sonuçlar

- **Kurum PKI'si olan kuruluşlar için geçiş:**
  1. Ajan dinleyicisi açılır.
  2. Ajanlara sertifika dağıtılır; Ajanlar ekranında sertifikalar "Eşleşiyor" görünür.
  3. `bind` açılır.
  4. Bütün ajanlar hazır olunca `required` açılır.
  5. İsteğe bağlı: nginx'te `ssl_verify_client on` yapılır. Sertifikasız bağlantı TLS'te kesilir, uygulamaya hiç
     ulaşmaz.
- **Sınırlar:**
  - Başlık güveni ağa dayanır. Orkestratörün portuna vekil dışında, güvenilen adresten erişebilen biri (ör. compose'ta
    aynı sunucudaki yerel kullanıcı, docker-proxy üzerinden) başlıkları da taklit edebilir. Bu sınır
    `X-Forwarded-For` ile aynıdır. Yine de ajan belirteci gerekir: sahte başlık mTLS denetimini atlatır, kimliği değil.
  - Panel dinleyicisi iki başlığı ezmezse, istemcinin gönderdiği başlık güvenilen vekil üzerinden geçer. KURULUM'daki
    örnek iki dinleyicide de ezer. `test_mtls.py` ikisini de dener.
  - Bitiş tarihi ajanın bildirimidir (vekilin değil). Yalnız öneri içindir; geçerliliğe vekil karar verir.
  - Ajan sunucusu ele geçerse mTLS korumaz (yukarıdaki tablo).
- **Testler:**
  - `tests/test_clientcert.py`:
    - konu adı ayrıştırma (kaçış, çok değerli RDN, iki CN, biçimsiz ad);
    - politika matrisi;
    - vekil başlık süzgeci (güvenilmeyen adreste silinir, CIDR);
    - ajan ayarı (birlikte verilme, 0600, https);
    - sertifika bilgisi, taşıma, `check` tanısı;
    - PostgreSQL'de bağlama, kayıt, denetim izi, dört göz ve bitiş önerisi.
  - `tests/test_mtls.py`, gerçek TLS ile: yerel CA'lar, nginx (ajan ve panel dinleyicisi), uvicorn (`serve` ile aynı
    sarma), PostgreSQL ve ajanın kendi taşıma katmanı. Denenenler:
    - üç kip;
    - başka ajanın sertifikası;
    - aynı adlı sahte CA ve CRL'deki sertifika (vekil 400 döner);
    - iki dinleyicide sahte başlıklar (vekil ezer);
    - vekil dışından sahte başlık (orkestratör siler).

    CI'da `ORC_REQUIRE_NGINX=1` ile atlanmaz. nginx yalnız test aracıdır; çalıştırıcıda yoksa imzalı Ubuntu
    arşivinden kurulur, ürün imajına girmez.
