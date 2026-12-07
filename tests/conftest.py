"""Ortak test düzeni. PostgreSQL testleri ORC_TEST_PG verilirse çalışır (yönetici bağlantı adresi); her test oturumu kendi
geçici veritabanlarını açar ve sonunda siler. Veriler sentetiktir."""
from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from urllib.parse import quote, urlsplit, urlunsplit

import pytest

PG_URL = os.environ.get("ORC_TEST_PG", "")
requires_pg = pytest.mark.skipif(not PG_URL, reason="ORC_TEST_PG verilmedi (PostgreSQL testleri atlandı)")


def db_url(name: str, user: str | None = None, password: str | None = None) -> str:
    """ORC_TEST_PG adresinde başka veritabanı (ve istenirse başka kullanıcı)."""
    parts = urlsplit(PG_URL)
    netloc = parts.netloc
    if user is not None:
        host = netloc.rsplit("@", 1)[-1]
        netloc = f"{quote(user, safe='')}:{quote(password or '', safe='')}@{host}"
    return urlunsplit(parts._replace(path="/" + name, netloc=netloc))


@pytest.fixture
def fresh_db() -> Iterator[str]:
    """Boş, geçici bir veritabanı; adresini verir, test bitince siler."""
    import psycopg
    name = "orc_t_" + secrets.token_hex(4)
    with psycopg.connect(PG_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield db_url(name)
    finally:
        with psycopg.connect(PG_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def orc_db(fresh_db: str) -> str:
    """Göçleri uygulanmış orkestratör veritabanı."""
    import psycopg

    from esm_orchestrator.store import migrate
    with psycopg.connect(fresh_db) as conn:
        migrate.apply(conn)
    return fresh_db


@pytest.fixture(autouse=True)
def fast_password_hash(monkeypatch):
    """Testlerde scrypt maliyeti düşük (üretimde 2^17)."""
    from esm_orchestrator.security import passwords
    monkeypatch.setattr(passwords, "COST_LOG2", 10)
    monkeypatch.setattr(passwords, "_dummy", None)
    monkeypatch.setattr(passwords, "_breached", None)          # uygulama açılışı ayarlar; testler birbirini etkilemesin
