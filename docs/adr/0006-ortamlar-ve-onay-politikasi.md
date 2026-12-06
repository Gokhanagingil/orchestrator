# ADR-0006: Ortamlar ve onay politikası

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Mimari

## Bağlam

Aynı uygulama test ve üretim ortamında ayrı veritabanlarıyla çalışır. Test ortamındaki bir tüketicinin üretim verisini
okuması (ya da tersi) hem güvenlik hem veri koruma ihlalidir. Onay kuralları da ortama göre değişmeli: test ortamında hız,
üretimde güvence. Proje sahibinin daha önce sorduğu "dört gözün ikinci gözü kim" sorusu bu ADR'de cevaplanır.

## Karar

1. **Ortam** birinci sınıf kavramdır (öntanımlı: `test`, `uretim`; panelden eklenebilir; her ortamın "üretim mi" bayrağı
   vardır). Uygulama örneği = uygulama × ortam × veritabanı × ajan.
2. **Ortamlar karışmaz.** Abonelik tek ortamdadır; tüketici ve üretici örnekleri aynı ortamda olmalıdır. Bu kural koddadır,
   panelden kapatılamaz.
3. **Onay politikası** (panelden değişir; değişikliği dört gözlüdür ve denetim izine düşer):

| Durum | Gereken onaylar |
| --- | --- |
| Her talep | Talep eden onaylayamaz |
| Her talep | Üretici uygulamanın sahiplerinden biri |
| Üretim ortamı | Ek olarak güvenlik onaylayıcısı |
| Kişisel veri sınıfında sütun | Ek olarak güvenlik onaylayıcısı ve amaç açıklaması |
| Bağlantıyı kesme (iptal) | Tüketici ya da üretici sahibi; acil kesmede tek onay, sonradan gözden geçirme |
| Test ortamı, kişisel veri yok | Üretici sahibi (tüketici sahibi talep etmişse tek onay yeter) |

4. **Roller** (orkestratörün kendi rolleri): Platform yöneticisi, Uygulama sahibi (uygulama başına), Güvenlik onaylayıcısı,
   Denetçi (salt okur, denetim izini dışa aktarır), İzleyici. Bir kişi kendi uygulamasının sahibiyse ve talebi kendisi açtıysa
   onaylayamaz; aynı kişinin hem üretici hem tüketici sahibi olması durumunda ikinci onay başka bir sahipten ya da güvenlik
   onaylayıcısından gelir.
5. **ITSM'e devir.** ITSM canlıya geçince her üretim talebi ITSM'de değişiklik kaydı açar (olay sözleşmesiyle); onay ITSM'de
   verilir, orkestratör kaydın onay durumunu okur. O güne kadar onay orkestratörde yürür.

## Sonuçlar

- Bugün bütün uygulamaların sahibi aynı kişiyse dört göz için en az bir güvenlik onaylayıcısı tanımlanmalıdır; orkestratör
  bunu kurulum denetiminde ve panelde uyarı olarak gösterir.
- Ortam ayrımı plan üretiminde ve ajan tarafında (ajan yalnız kendi ortamının işini alır) iki kez denetlenir.

## Ek (06.12.2026): Bir kişi birden çok sıfatla onaylayabilir; demo onaylayıcı

Proje sahibi dört göz denemeleri için tek bir demo onaylayıcı hesabı istedi (talep eden kendisi, onaylayan demo
hesabı). İlk uygulamada üretim talebi iki **ayrı kişiden** onay istiyordu (üretici sahibi + güvenlik onaylayıcısı); bu
fiilen "altı göz"dür ve tek onaylayıcıyla hiçbir üretim talebi tamamlanamazdı.

Karar:

- **Dört göz = talep eden onaylayamaz.** Bu kural değişmedi ve kapatılamaz.
- Bir kişi, sahip olduğu her sıfatla (üretici sahibi, tüketici sahibi, güvenlik onaylayıcısı) tek kararda onay verebilir;
  her sıfat ayrı onay kaydı olarak görünür. Bir kişi bir talepte tek karar verir (onay ya da ret).
- Daha sıkı isteyen kurum için politika anahtarı: `distinct_approvers` (öntanımlı kapalı). Açıkken her sıfat ayrı bir
  kişiden gelir. Politika talep anında donar; sonradan değişmesi açık talepleri etkilemez.
- Demo onaylayıcı ve sınırları ADR-0007 madde 7'de.
