# Mimari karar kayıtları (ADR)

Kalıcı kararlar burada yazılır. Bir kuralı çiğnemek gerekiyorsa önce yeni ADR açılır.

| No | Karar |
| --- | --- |
| [0001](0001-kapsam-ve-gorev.md) | Orkestratörün kapsamı ve görevi: veri paylaşımı denetim düzlemi; veri taşımaz |
| [0002](0002-yetki-modeli-ve-ajan.md) | Yetki modeli: orkestratör veritabanı yetkisi taşımaz; imzalı niyet, ajan, yerel değişmezler |
| [0003](0003-fdw-kimlik-dogrulama.md) | FDW kimlik doğrulama: SCRAM doğrulayıcı değişimi (öntanımlı), kurum sertifikası |
| [0004](0004-sozlesme-ve-abonelik-modeli.md) | Sözleşme ve abonelik: sütun düzeyinde abonelik, katalogdan açık yabancı tablo, sürüm kuralları |
| [0005](0005-uygulama-yigini.md) | Uygulama yığını: Python 3.12, FastAPI, psycopg 3, derlemesiz arayüz |
| [0006](0006-ortamlar-ve-onay-politikasi.md) | Ortamlar ve onay politikası: ortamlar karışmaz, dört göz (ek: çok sıfatlı onay, demo onaylayıcı) |
| [0007](0007-kimlik-ve-oturum.md) | Kimlik, oturum ve istek güvenliği: scrypt, kilit, sunucu tarafı oturum, üç katmanlı CSRF, demo hesabı |
| [0008](0008-ajan-protokolu.md) | Ajan protokolü: çekme modeli, çekişte imzalanan iş, yerel değişmezler, tek işlem, tekrar koruması |
| [0009](0009-oneri-sapma-etki-katilim.md) | Öneri motoru (kural tabanlı, parmak izli, kendisi değiştirmez), taze görüntüyle sapma, sağlık yoklaması, etki ve katılım analizi |
| [0010](0010-kurulum-paketi.md) | Kurulum paketi: özetle sabit ve hash'li tek imaj, sırları üreten compose servisi, süper kullanıcı olmayan veritabanı rolü, sertleştirilmiş birimler |
| [0011](0011-ayarlarin-dort-gozle-degismesi.md) | Platform ayarları (onay politikası, öneri eşikleri, belirteç süresi) dört gözle değişir; gevşetmeyi yalnız güvenlik onaylayıcısı onaylar; eskiyen öneri uygulanmaz |
| [0012](0012-ajan-belirteci-suresi.md) | Ajan belirteci süreli; ajan ömrünün son üçte birinde kendisi yeniler, yeni belirteç ilk kullanımda asıl olur |
| [0013](0013-imza-anahtari-yenileme.md) | İmza anahtarı kesintisiz yenilenir: mevcut anahtarla imzalı güven bildirimi, sıradaki anahtar, kalıcı emeklilik |
| [0014](0014-bildirimler.md) | Bildirimler türetilir (onay kutusu, ayar önerisi, öneri motoru); yalnız başlık ve panel bağlantısı taşır; giden kutusu ve yeniden denemeyle e-posta (SMTP) ve Teams/genel webhook |
| [0015](0015-sizmis-parola-denetimi.md) | Sızmış parola denetimi kurumun sıralı SHA-1 listesinde ikili aramayla; dışarıya istek yok; parola belirlerken kapalı başarısızlık, girişte zorunlu değişim |
| [0016](0016-paylasimli-deneme-siniri.md) | Paylaşımlı deneme sınırı: PostgreSQL'de anahtar başına tek satırlık kova (GCRA); giriş istemci ağı başına, parola değiştirme kullanıcı başına; bütün örneklerde ortak |
| [0017](0017-denetim-disa-aktarimi.md) | Denetim dışa aktarımı: KVKK kişisel veri envanteri, talep ve onay geçmişi, denetim izi; CSV (BOM, `;`, formül kaçışı); POST + CSRF, yetkili roller, her dışa aktarma denetim izinde |
| [0018](0018-sozlesme-surum-gecisi.md) | Sözleşme sürüm geçişi: sürüm başına giriş rolü ve Evren kaydı; yeni bağlantı eskisinin yanında, sonra eskisinin kesilmesi; salt okunur yardımcı; en az 90 günlük kapanış tarihi; yaklaştıkça öneri ve bildirim |
| [0019](0019-sbom.md) | SBOM: kilitli bağımlılıklardan ve taban imajdan CycloneDX 1.5 (yeni araç yok), CI yapıtı; imaj imzası ve kayıt defteri proje sahibinin kararı |
| [0020](0020-kullanim-olcumu.md) | Kullanım ölçümü: üretici ajanı giriş rollerinin FDW oturumlarından son okumayı örnekler (ajan role yalnız gözlemci üye); yoklama sayılmaz; "okunmayan bağlantı" bilgi önerisi, karar tüketici sahibinde |
| [0021](0021-ajan-mtls.md) | Ajan istemci sertifikası (mTLS) seçeneği: doğrulama ters vekilde (ajan CA'sı, CRL), adın ajanla eşleşmesi orkestratörde (`esm-agent.<uygulama>.<ortam>`); başlıklara yalnız güvenilen vekilden güven; eşleşmeli/zorunlu ayarı dört gözle; belirtecin yerine değil yanına |
| [0022](0022-sinif-dusurme.md) | Veri sınıfı düşürmenin dört gözü: kişisel/kısıtlı sınıftan her düşüş (panel, üretici beyanı, tahmin, yeni sürüm) öneri olur, eski sınıf geçerli kalır; güvenlik onaylayıcısı (öneren değil) karar verir; sıkılaştırma ve iç → genel hemen |
| [0023](0023-sahip-karari-tabani.md) | Sahip kararının tabanı: karar verildiğindeki kaynak sınıfı saklanır; kaynak tabandan farklı ve karardan sıkı bir sınıf bildirirse sıkılaştırma hemen, karar kalkar; kaynağın sınıfını seçmek kaynağa döndürür; katalogdaki sınıf beyanı doğrulanır |
| [0024](0024-canliya-hazirlik.md) | Canlıya hazırlık: dört göz, onay kuralının kendisiyle bütün talep durumlarında denenir (demo hesaplar sayılmaz); tıkanma nedenine göre tek satır ve "ne yapmalı" (Yönetim, `check`, giriş uyarısı); yedekten geri yükleme yordamı yazıldı ve CI'da sınanıyor; üretim kontrol listesi durumdan türetilir, görülemeyen maddeler "Elle" |
| [0025](0025-izleme.md) | İzleme: `check --json` (yeni ağ ucu yok; çıkış kodu hazırlığı, `status` işletimi söyler); işletim bölümü öneri motorunu, bildirim kanalını ve arka plan işçisinin nabzını okur; izlemeye iş verisi gitmez |
