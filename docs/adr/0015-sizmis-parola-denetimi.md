# ADR-0015: Sızmış parola denetimi (çevrimdışı liste)

- Durum: Kabul edildi (07.12.2026)
- İlgili: ADR-0007 (kimlik ve oturum), ADR-0010 (kurulum paketi)

## Bağlam

ASVS 2.1.7, yeni parolaların ve girişte kullanılan parolaların bilinen sızıntı listelerine karşı denetlenmesini ister.
Yaygın çözüm bir dış servise (k-anonimlik ile özet öneki) sormaktır. Orkestratör kurum içinde, çoğu zaman internete
kapalı çalışır. Proje sahibi dış servise istek gönderilmemesini istedi. Yerel hesaplar OIDC gelene kadar asıl giriş
yoludur; sonra acil durum hesabı olarak kalır.

## Karar

1. **Liste kurumun dosyasıdır.** `ORC_BREACHED_PASSWORDS_FILE` sunucudaki metin dosyasını gösterir: her satırda büyük
   harfli SHA-1 özeti, isteğe bağlı `:sayı`, özete göre sıralı (Have I Been Pwned "SHA-1, ordered by hash" biçimi).
   İndirmek ve güncellemek kurumun işidir. Orkestratör dışarıya hiç istek göndermez.
2. **İkili arama.** Dosya belleğe alınmaz. Bayt konumları üzerinde ikili arama yapılır: konuma gidilir, yarım satır
   atlanır, sonraki satırın özeti karşılaştırılır. 40 GB'lık listede bile yalnız yaklaşık 35 konumda birkaç satır
   okunur. Dosya yerinde güncellenirse yeniden başlatmak gerekmez. SHA-1 burada güvenlik özeti değil, listenin anahtar
   biçimidir.
3. **Açılışta biçim denetimi.** İlk 200 satırın biçimi ve sırası denetlenir. Biçimi bozuk, sırasız ya da okunamayan liste
   sunucuyu açtırmaz: yanlış dosya (NTLM sürümü, sayıya göre sıralı sürüm, sıkıştırılmış dosya) denetimi sessizce
   kapatmasın.
4. **Nerede denetlenir:**
   - **Parola belirlenirken** (kullanıcı ekleme, sıfırlama, değiştirme, komut satırı): listedeki parola reddedilir.
     Liste okunamazsa parola **kabul edilmez** (kapalı başarısızlık) ve kişiye yöneticiye bildirmesi söylenir.
   - **Girişte:** parola doğrulandıktan sonra denetlenir. Listedeyse kişi girer ama parolasını değiştirmeden başka işlem
     yapamaz; ekranda nedeni yazar, denetim izine kaydedilir. Liste okunamazsa giriş engellenmez (kişi kilitlenmesin);
     sunucu günlüğüne uyarı düşer.
5. **Liste yoksa** denetim yapılmaz; `esm-orchestrator check` her çalışmada uyarır. Eski kısa liste (yaygın parolalar)
   ve uzunluk kuralı yine geçerlidir.
6. **Parola ve özeti hiçbir yere yazılmaz** (günlük, hata, denetim izi). Denetim izinde yalnız "listede çıktı" olayı
   vardır.

## Seçilmeyen yollar

- **Dış servis (k-anonimlik API'si).** Proje sahibinin kuralı; kapalı ağda da çalışmaz, servisin erişilebilirliğine
  bağlanırdı.
- **Listeyi veritabanına yüklemek.** Yaklaşık bir milyar satır; yükleme ve güncelleme işletim yükü getirir, kazancı yok.
- **Bloom süzgeci ya da ikili özet dosyası.** Daha küçük olur ama yeni bir dönüştürme aracı ve biçim ister; kurum hazır
  listeyi doğrudan kullanamazdı. Gerekirse aynı arayüzle eklenebilir.

## Sonuçlar

- ASVS 2.1.7 kurum listeyi koyduğunda karşılanır; koymadığı her `check` çıktısında görünür.
- Testler: `tests/test_breached.py` (ikili arama küme ile karşılaştırma, ilk/son satır, `\r\n`, sayılı ve sayısız biçim,
  yerinde güncelleme, bozuk/sırasız liste, kapalı başarısızlık, okunan satır sayısı) ve
  `test_breached_password_at_login_and_change` (girişte işaretleme, zorunlu değişim, listedeki yeni parolanın
  reddi, liste kaybolunca kapalı başarısızlık).
