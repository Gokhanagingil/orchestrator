#!/bin/sh
# PostgreSQL ilk açılışı (veri dizini boşken, bir kez): orkestratörün süper kullanıcı OLMAYAN rolü ve kendi veritabanı.
# Parola dosyadan psql değişkenine okunur; komut satırına ve günlüğe düşmez.
# Not: resmî imajın giriş betiği bu dosyayı "source" eder; bu yüzden burada "set" kullanılmaz.
psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\set pw `cat /run/esm-secrets/orc_db_password`
CREATE ROLE orc LOGIN PASSWORD :'pw';
\unset pw
CREATE DATABASE orc OWNER orc;
REVOKE ALL ON DATABASE orc FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE orc TO orc;
SQL
