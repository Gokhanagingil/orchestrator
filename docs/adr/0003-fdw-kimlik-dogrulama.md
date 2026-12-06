# ADR-0003: FDW bağlantısında kimlik doğrulama — SCRAM doğrulayıcı değişimi (öntanımlı) ve kurum sertifikası

- Durum: Kabul edildi
- Tarih: 06.12.2026
- Karar verenler: Mimari

## Bağlam

Tüketici veritabanı üreticiye `postgres_fdw` ile bağlanır; kimlik bilgisi tüketicideki kullanıcı eşlemesinde (user mapping)
durur. Evren ADR-0108 parolasız giriş rolü ve kurum sertifikasını seçti (`pg_hba`: `cert`). PostgreSQL 16 üzerinde
06.12.2026'da yerelde sınandı:

- Süper kullanıcı olmayan rol kullanıcı eşlemesine `sslcert` ve `sslkey` **koyamaz**:
  `ERROR: sslcert and sslkey are superuser-only`.
- Parolasız bağlantıda süper kullanıcı olmayan rolün sorgusu `password_required 'false'` ister; bu seçeneği de yalnız süper
  kullanıcı koyabilir.
- Süper kullanıcı olmayan, yalnız `CREATEROLE` yetkili rol, giriş rolüne **önceden hesaplanmış SCRAM-SHA-256 doğrulayıcısı**
  verebilir (`CREATE ROLE ... PASSWORD 'SCRAM-SHA-256$4096:...'`).
- Süper kullanıcı olmayan, `USAGE ON FOREIGN DATA WRAPPER` yetkili rol parolalı kullanıcı eşlemesi açabilir; uygulama rolü
  sunucuda `USAGE` yetkisi olmadıkça eşlemenin seçeneklerini (parolayı) göremez (`pg_user_mappings`).

Yani sertifika yöntemi tüketici veritabanında her bağlantı için süper kullanıcı işlemi gerektirir; bu ADR-0002'deki "kurulumdan
sonra DBA gerekmez" hedefiyle çelişir.

## Karar

Bağlantı başına iki yöntem desteklenir; öntanımlı **SCRAM doğrulayıcı değişimi**dir.

### 1. SCRAM doğrulayıcı değişimi (`scram`, öntanımlı)

1. Tüketici ajanı güçlü rastgele bir parola üretir (256 bit) ve kendi veritabanında kullanıcı eşlemesine yazar.
2. Aynı parolanın SCRAM-SHA-256 doğrulayıcısını (tuz, 4096 tur, StoredKey, ServerKey) hesaplar ve **yalnız doğrulayıcıyı**
   orkestratöre gönderir. Parolanın kendisi tüketici veritabanı sunucusundan çıkmaz; orkestratör, ağ ve günlük onu görmez.
3. Üretici ajanı giriş rolünü bu doğrulayıcıyla açar ya da günceller.
4. Döndürme aynı akışla yapılır (öntanımlı 90 gün; panelden). Döndürme penceresinde açık FDW bağlantıları sürer; yeni
   bağlantılar üretici güncellendikten sonra tüketici güncellenene kadar birkaç saniye reddedilebilir.

Doğrulayıcı istemciyi taklit etmeye yetmez (SCRAM'in tasarımı); ele geçirilse çevrimdışı kaba kuvvet ister, 256 bit rastgele
parolada bu pratik değildir.

### 2. Kurum sertifikası (`cert`)

Kurum PKI'si zorunluysa ya da üretici yalnız bunu destekliyorsa (bugün Evren). Gerekenler: üreticide `pg_hba`
(`hostssl … cert`, CN = rol adı), tüketici veritabanı sunucusunda sertifika ve anahtar dosyası, tüketicide süper kullanıcı
yetkisiyle kullanıcı eşlemesi (`sslcert`, `sslkey`, `password_required 'false'`). Ajan bu yöntemi yalnız yerel bağlantısı
süper kullanıcıysa uygular; değilse işi "DBA işlemi gerekiyor" durumunda bırakır ve gereken tek komutu gösterir.
Sertifikanın süresi orkestratörde izlenir (ajan raporu), bitmeden 30 gün önce öneri açılır.

### 3. Ortak kurallar

- Bağlantı her zaman TLS ile (`sslmode` üretimde en az `verify-ca`; test ortamında `require` izinli, panelde uyarıyla).
- Tüketicideki kullanıcı eşlemesi yalnız uygulamanın çalışma rolü için açılır (`FOR PUBLIC` asla); yabancı sunucunun
  sahibi ajan rolüdür, uygulama rolü sunucuda `USAGE` almaz.
- Üreticide giriş rolünün bağlantı sınırı aboneliktedir; tüketicinin bağlantı havuzu bu sınırı aşmamalıdır (öneri kuralı).

## Sonuçlar

- SCRAM yöntemi hiçbir veritabanında süper kullanıcı gerektirmez ve hiçbir sırrı orkestratörden geçirmez.
- Evren bugün parolasız (sertifikalı) rol açıyor. Evren'in `share-consumers` istenen durum dosyasına isteğe bağlı SCRAM
  doğrulayıcı alanı eklenmesi önerilir (Evren deposunda, proje sahibinin onayıyla). O zamana kadar Evren bağlantıları `cert`
  yöntemiyle kurulur ve tüketicide tek bir DBA işlemi gerekir.
- Evren `docs/19-veri-paylasimi.md` bölüm 4'teki örnek komut yalnız süper kullanıcıyla çalışır; bu bilgi Evren'e iletilecek.
