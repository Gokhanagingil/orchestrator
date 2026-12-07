# ADR-0017: Denetim dışa aktarımı (KVKK kişisel veri envanteri, talep geçmişi, denetim izi)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0001 (kapsam), ADR-0004 (veri sınıfı ve amaç), ADR-0006 (onay), ADR-0007 (kimlik ve yetki)

## Bağlam

KVKK, veri sorumlusundan kişisel veri işleme envanteri ister: hangi kişisel veri, hangi amaçla, kimlerle paylaşılıyor.
Uygulamalar arası FDW bağlantısı bir paylaşımdır. Orkestratör bu bilginin tek doğru kaynağıdır: hangi tüketici hangi
üreticinin hangi sütununu okuyor, sütunun sınıfı ne, amaç ne, kim onayladı. Denetçiler bu bilgiyi panelde ekran ekran
değil, dosya olarak ister; iç denetim ve dış denetim kendi araçlarında (çoğunlukla Excel) çalışır.

Bu hangi uygulamanın işi? Envanterin **paylaşım** kısmı orkestratörün işidir. Uygulamaların kendi içindeki işleme (GRC'nin
risk kaydında kişi adı tutması) o uygulamanın envanteridir. Orkestratör yalnız kendi kaydını dışa aktarır.

## Karar

1. **Üç rapor, CSV:**
   - **Kişisel veri envanteri** (`kisisel-veri`). Bugün açık bağlantılarda kişisel ya da kısıtlı sınıftaki her sütun
     için bir satır: tüketici, üretici, ortam, şema ve sürüm, nesne, sütun, sınıf ve sınıfın kaynağı (sahip kararı,
     üretici beyanı, tahmin), amaç, tüketicide okuyabilen roller, erişim başlangıcı, erişimi açan talep, onaylayanlar
     (sıfat, karar, tarih, demo işareti), bağlantı durumu ve sağlığı.
     - Ölçüt son **uygulanan** durumdur (`applied_spec`), istenen değil.
     - "Erişim başlangıcı", sütunu erişime açan tamamlanmış taleptir. Sütun çıkarılıp yeniden eklenirse ya da bağlantı
       kesilip yeniden kurulursa sayaç sıfırlanır.
     - Abonelikten sonra kısıtlıya alınan sütun ayrıca işaretlenir: bu bir uyumsuzluktur.
   - **Talep ve onay geçmişi** (`talepler`). Talep başına satır: tür, durum, taraflar, talep eden, tarihler, üretim,
     kişisel veri, acil işareti, seçilen sütun sayısı, amaç, gerekçe, dış kayıt ve bütün kararlar.
   - **Denetim izi** (`denetim-izi`). Olay başına satır, ayrıntı JSON ve özet zinciri ile. Zincirin doğrulaması
     `esm-orchestrator audit verify` iledir; dosya karşılaştırma içindir.
2. **Tarih aralığı** talep geçmişi ve denetim izinde isteğe bağlıdır (gün dahil). Envanter "bugün"dür, aralık almaz.
   Rapor başına en çok 50.000 satır alınır; aşılırsa yanıt ve denetim kaydı bunu belirtir.
3. **Yetki:** platform yöneticisi, denetçi ve güvenlik onaylayıcısı (denetim izini görenler). Dışa aktarma `POST` ile
   yapılır: oturum, CSRF ve köken denetimi ister. Her dışa aktarma denetim izine yazılır (`audit_exported`: rapor,
   satır sayısı, aralık).
4. **İçerik sınırı:**
   - İş verisi yoktur; orkestratörde hiç yoktur (ADR-0001).
   - Sır, parola özeti, SCRAM doğrulayıcısı, plan ve SQL rapora girmez.
   - Kişi adı ve kullanıcı adı girer: envanterin "kimin onayıyla" sorusu bunu gerektirir. Dosya kişisel veri taşır;
     dağıtımı kurumun belge kuralına bağlıdır.
5. **Biçim:**
   - UTF-8 BOM'lu, `;` ayraçlı, her hücre tırnaklı. Türkçe Excel'de doğrudan açılır, Türkçe karakterler bozulmaz.
   - **Formül enjeksiyonuna karşı** `=`, `+`, `-`, `@`, sekme ya da satır başıyla başlayan hücrenin önüne kesme
     işareti konur. Baştaki boşluktan sonra gelen formül de kaçışlanır. Gerekçe ve amaç kullanıcı metnidir;
     `=HYPERLINK(…)` denetçinin bilgisayarında çalışmamalı.
   - `Cache-Control: no-store`; dosya adı sunucuda üretilir (`esm-<rapor>-<tarih>.csv`).
6. **Arayüz:** Denetim izi ekranında **Dışa aktar (CSV)** bölümü: üç düğme, iki tarih alanı. Ek ekran yok.

## Seçilmeyen yollar

- **PDF.** Yeni bağımlılık (şablon, yazı tipi) ve imzalı belge beklentisi doğurur; denetçiler veriyi süzmek ister.
  İhtiyaç doğarsa CSV'den kurumun kendi aracıyla üretilir.
- **XLSX.** Hücreyi metin tipinde yazarak formül riskini kaldırırdı, ama yeni bağımlılık ister; kaçışlı CSV yeterli.
- **`GET` ile indirme bağlantısı.** Basit olurdu, ama yan etkisi (denetim kaydı) olan istek CSRF korumasız kalırdı.
- **Zamanlanmış e-posta raporu.** Kişisel veri taşıyan dosyanın e-postayla dolaşması istenmez; panelden, yetkiyle
  alınır.
- **Envanterde geçmiş tarih ("1 Mart'ta kim okuyordu?").** Talep geçmişinden çıkarılabilir; ayrı rapor ihtiyaç
  doğunca.

## Sonuçlar

- KVKK envanterinin FDW paylaşımı kısmı tek tıkla güncel alınır; kişisel veri onaylarının izi denetçide.
- Sınırlar:
  - Envanter orkestratörün bildiğini gösterir: sınıf tahmini tutucudur ama yanlış olabilir. Sınıfın kaynağı sütunu bunu
    açıkça yazar.
  - Tüketici uygulamanın veriyi kendi içinde kime gösterdiği o uygulamanın envanteridir; orkestratör yalnız okuyabilen
    veritabanı rollerini bilir.
- Testler: `tests/test_export.py`:
  - hücre kaçışı (formül başlangıçları, tırnak, ayraç, satır sonu),
  - sütun geçmişi (çıkarma, yeniden ekleme, kesme),
  - uçtan uca: envanter içeriği ve kısıtlıya alınan sütun, talep geçmişinde formül kaçışı, tarih aralığı, yetki,
    CSRF, denetim kaydı, dosyalarda sır yok.

  Tarayıcı testi talep geçmişini indirip içeriğini denetler.
