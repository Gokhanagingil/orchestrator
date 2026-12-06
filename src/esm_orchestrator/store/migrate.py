"""Göç çalıştırıcı: ``db/NNNN_*.sql`` dosyalarını sırayla, tek işlemde ve danışma kilidi altında uygular.

Uygulanan her göçün özeti saklanır; uygulanmış bir göç dosyası sonradan değişmişse çalıştırıcı durur (sessiz sapma yok).
"""
from __future__ import annotations

import hashlib
import re
from importlib import resources
from typing import Any

from psycopg.rows import tuple_row

LOCK_KEY = 0x45534D4F52430001     # "ESMORC" + 1: aynı anda iki örnek göç uygulamaz
_NAME = re.compile(r"^(?P<version>[0-9]{4})_(?P<name>[a-z0-9_]+)\.sql$")


def available() -> list[tuple[int, str, str]]:
    """(sürüm, ad, içerik) sırayla."""
    out = []
    for entry in resources.files("esm_orchestrator.db").iterdir():
        m = _NAME.match(entry.name)
        if m:
            out.append((int(m.group("version")), m.group("name"), entry.read_text(encoding="utf-8")))
    return sorted(out)


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def apply(conn: Any) -> list[str]:
    """Bekleyen göçleri uygular; uygulananların adlarını döndürür. ``conn``: psycopg bağlantısı (autocommit kapalı)."""
    done: list[str] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        conn.execute("CREATE SCHEMA IF NOT EXISTS orc")
        conn.execute("""CREATE TABLE IF NOT EXISTS orc.schema_migration (
                          version integer PRIMARY KEY, name text NOT NULL, checksum text NOT NULL,
                          applied_at timestamptz NOT NULL DEFAULT now())""")
        cur = conn.cursor(row_factory=tuple_row)     # bağlantının satır biçimi ne olursa olsun
        applied = {r[0]: (r[1], r[2]) for r in cur.execute("SELECT version, name, checksum FROM orc.schema_migration")}
        for version, name, text in available():
            if version in applied:
                if applied[version][1] != checksum(text):
                    raise RuntimeError(f"uygulanmış göç değişmiş: {version:04d}_{name}.sql (yeni göç dosyası açın)")
                continue
            conn.execute(text)
            conn.execute("INSERT INTO orc.schema_migration (version, name, checksum) VALUES (%s, %s, %s)",
                         (version, name, checksum(text)))
            done.append(f"{version:04d}_{name}")
    return done


def status(conn: Any) -> dict[str, Any]:
    """Uygulanmış ve bekleyen göçler (sürüm, ad)."""
    have: set[int] = set()
    cur = conn.cursor(row_factory=tuple_row)
    if cur.execute("SELECT to_regclass('orc.schema_migration')").fetchone()[0]:
        have = {r[0] for r in cur.execute("SELECT version FROM orc.schema_migration")}
    pending = [f"{v:04d}_{n}" for v, n, _ in available() if v not in have]
    return {"applied": sorted(have), "pending": pending}
