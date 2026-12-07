# deploy/kurum/

Kurumun verdiği, isteğe bağlı dosyalar buraya konur ve orkestratör konteynerine salt okunur bağlanır
(`/etc/esm/kurum`). Hangi dosyanın kullanılacağını `.env` içindeki `*_FILENAME` ayarları söyler
(`ornek.env`). Bu dizindeki dosyalar depoya girmez (`.gitignore`).

| Dosya (örnek ad)                              | Ne                                          | İzin                    |
|-----------------------------------------------|---------------------------------------------|-------------------------|
| `pwned-passwords-sha1-ordered-by-hash.txt`    | Sızmış parola listesi (ADR-0015)            | 0644 olabilir (sır değil) |
| `smtp_password`                               | SMTP parolası (ADR-0014)                    | 0600, sahibi 10001      |
| `webhook_url`                                 | Teams iş akışı ya da webhook adresi (belirteç taşır) | 0600, sahibi 10001 |
| `webhook_secret`                              | Genel webhook HMAC sırrı (`openssl rand -hex 32`) | 0600, sahibi 10001 |
| `kurum-ca.pem`                                | Kurum CA paketi (SMTP/webhook TLS)          | 0644                    |

```bash
sudo install -o 10001 -g 10001 -m 0600 /guvenli/yer/smtp_password deploy/kurum/smtp_password
```

Ayrıntı: `docs/KURULUM.md` §10.
