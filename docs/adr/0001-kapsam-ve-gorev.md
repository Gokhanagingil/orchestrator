# ADR-0001: Orkestratörün kapsamı ve görevi

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Proje sahibi (hedef ve talepler), mimari

## Bağlam

ESM platformu tek bir dev uygulama değil, sahipleri ayrı uygulamaların federasyonudur: Evren CMDB, GRC Platformu, ITSM
(yakında), ileride PPM ve CRM. Uygulamalar PostgreSQL Foreign Data Wrappers (`postgres_fdw`) ile birbirinin verisini
salt okunur okur (Evren ADR-0108). Bugün her bağlantı elle kurulur: üretici tarafında giriş rolü ve yetkiler, tüketici
tarafında yabancı sunucu, kullanıcı eşlemesi ve yabancı tablolar. Bu iş PostgreSQL uzmanlığı ister, kim neyi okuyor
sorusunun tek bir cevabı yoktur ve bir uygulamaya eklenen tablo ya da alan ötekilerde sessizce görünmez kalır.

Proje sahibinin talebi (06.12.2026): uygulamalar arası FDW ilişkilerini kuran, bir uygulamaya tablo ya da alan eklendiğinde
hızlıca tanım yapılmasını sağlayan, değişikliklere göre öneri sunan, yeni bir uygulama ekosisteme katılmak istediğinde
gereksinim analizi yapan, DBA olmayan ama işin mantığını bilen birinin kullanabileceği bir uygulama. Üst düzey güvenlik ve
kullanıcı deneyimi.

## Kapsam süzgeci

Her talep ve öneri plana girmeden önce şu sorularla süzülür; sonucu ADR'de ya da DURUM.md'de yazılır:

1. Uygulamalar arası **veri paylaşım bağlantılarının** kaydına, onayına, kurulmasına ya da izlenmesine hizmet ediyor mu?
2. Hangi uygulamanın işi: Evren, GRC, ITSM, PPM, CRM, orkestratör ya da platform kabuğu?
3. Orkestratörün işi değilse orkestratör ne sağlamalı: veri, olay, bağlantı?

## Karar

Orkestratör, ESM platformunun **veri paylaşımı denetim düzlemidir** (control plane). Görevi:

| Orkestratörün işi | Açıklama |
| --- | --- |
| Uygulama ve ortam kataloğu | Hangi uygulama var, sahibi kim, hangi ortamda hangi veritabanıyla çalışıyor, ajanı sağlıklı mı |
| Sözleşme kataloğu | Üreticinin yayınladığı sürümlü paylaşım şeması (görünümler, sütunlar, tipler, açıklamalar, veri sınıfı); ajanın raporladığı gerçek katalogdan keşfedilir |
| Abonelikler (bağlantılar) | Kim, kimin hangi görünümünün hangi sütunlarını, hangi kapsamla, hangi ortamda, ne amaçla okur |
| Talep ve onay | Her bağlantı değişikliği bir taleptir; dört göz (talep eden onaylayamaz, üretici sahibi onaylar, kişisel veri ya da üretim ortamında güvenlik onayı) |
| Plan | Talebin her iki taraf için yapılandırılmış işlem listesi, sade Türkçe açıklaması ve SQL önizlemesi |
| Uygulama | Planı uygulama tarafındaki ajan uygular (ADR-0002); orkestratör sıralar ve izler |
| İzleme | İstenen ↔ gerçek durum (sapma), sözleşme kırılması, bağlantı sağlığı ve gecikmesi, sertifika/parola yaşı |
| Öneri | Katalog değişikliğinden, sapmadan ve kullanımdan kurallı, açıklanabilir öneriler |
| Katılım analizi | Yeni uygulamanın gereksinimlerinden hazırlık raporu, eksikler, tek seferlik kurulum betiği ve ajan ayarı |
| Denetim izi | Her talep, onay, plan, uygulama ve ayar değişikliği zincirli (değiştirilemez) kayıtta |

**Orkestratörün işi olmayanlar:**

- **Veri taşımak ya da okumak.** Orkestratör hiçbir uygulamanın iş verisini görmez; yalnız katalog (şema meta verisi) ve
  sağlık ölçümü görür. Veri, tüketici veritabanından üretici veritabanına doğrudan akar.
- **Yazma, olay, kullanıcı bazlı yetki.** FDW yalnız okuma içindir (Evren ADR-0108). Yazma uygulamanın API'siyle, olaylar
  olay omurgası ve imzalı webhook ile; kullanıcı bazlı yetki ve müşteri yalıtımı tüketici uygulamanın API katmanında.
- **Sözleşmenin içeriği.** Paylaşım şemasını (hangi görünüm, hangi sütun, hangi satır süzgeci) üretici uygulama tasarlar ve
  yayınlar. Orkestratör keşfeder, gösterir, sürüm kurallarını denetler; üreticinin şemasını değiştirmez.
- **Ortak arayüz kabuğu ve kimlik.** Uygulama değiştirici, ortak arama, ortak "İşlerim" platform kabuğunun işidir (Evren
  ADR-0095). Orkestratör kabuğa ekran ve API sağlar, kabuğun yerini almaz.
- **Süreç yönetimi.** Bağlantı talebinin onayı bugün orkestratörde yürür; ITSM canlıya geçince değişiklik kaydı ITSM'de
  açılır, orkestratör kayda başvurur (ADR-0006'da ayrıntı). Orkestratör kendi değişiklik yönetimi ürününe dönüşmez.

## Gözden geçirilen seçenekler

- **Git deposu + CI ile istenen durum** (yalnız YAML ve PR onayı): geliştiriciler için iyi, ama süreç sahipleri ve
  denetçiler için erişilemez; öneri, sağlık ve katılım analizi gibi canlı işlevler yer bulamaz. Reddedildi; istenen durum
  orkestratörün veritabanında tutulur ve dışa aktarılabilir (YAML) kalır.
- **Merkezi sorgu motoru (Trino vb.)**: veri tek noktadan geçer, işletmesi ağır. Evren ADR-0108'de reddedildi; bu kararla
  uyumlu kalınır.
- **Her uygulamanın kendi aracıyla elle** (bugünkü durum): ölçeklenmez, kim neyi okuyor sorusunun tek cevabı olmaz.

## Sonuçlar

- Orkestratör bir uygulamadır (arayüz, API, veritabanı) ve uygulama tarafında çalışan bir ajanla birlikte gelir.
- Orkestratör kapalıyken var olan FDW bağlantıları çalışmaya devam eder (veri yolu orkestratörden geçmez); yalnız yeni
  talep, onay ve izleme durur.
- Sözleşmeyi değiştirmek üreticinin işi olduğu için orkestratörün önerileri üreticiye "şu görünümü yayınlayın" biçiminde
  gider; orkestratör yalnız yayınlanmışı bağlar.
