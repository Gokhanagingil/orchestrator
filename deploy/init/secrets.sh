#!/bin/sh
# Compose ilk açılışı (her açılışta çalışır, yalnız eksik olanı üretir): veritabanı parolaları ve orkestratörün
# bağlantı adresi. Değerler hiçbir yere yazdırılmaz. Dosyalar 0600 ve yalnız kullanan konteynerin kullanıcısına aittir.
set -eu
umask 077
d=/secrets
gen() { python3 -c 'import secrets; print(secrets.token_hex(24))'; }
[ -s "$d/pg_superuser_password" ] || gen > "$d/pg_superuser_password"
[ -s "$d/orc_db_password" ] || gen > "$d/orc_db_password"
if [ ! -s "$d/database_url" ]; then
  pw="$(cat "$d/orc_db_password")"
  printf 'postgresql://orc:%s@db:5432/orc?application_name=esm-orchestrator\n' "$pw" > "$d/database_url"
  unset pw
fi
chown 999:999 "$d/pg_superuser_password" "$d/orc_db_password"      # postgres
chown 10001:10001 "$d/database_url"                                 # orkestratör (esm)
chmod 0600 "$d/pg_superuser_password" "$d/orc_db_password" "$d/database_url"
chmod 0755 "$d"
echo "Sırlar hazır (değerler yazdırılmaz)."
