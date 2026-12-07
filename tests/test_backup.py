"""Yedekten geri yükleme sınaması (KURULUM.md §9, "Yedekten geri yükleme"): denenmemiş yedek yedek sayılmaz.

Belgedeki yordamın aynısı: ``pg_dump -Fc`` → boş veritabanı → ``pg_restore --exit-on-error`` (standart girişten) →
``audit verify`` ve ``check``. CI'da araçlar belgedeki gibi veritabanı konteynerinin içinde çalışır
(``ORC_TEST_PG_EXEC="docker exec -i pg"``); yerelde makinedeki ``pg_dump`` kullanılır. Parola komut satırına yazılmaz.
"""
from __future__ import annotations

import os
import secrets
import shlex
import shutil
import subprocess
from urllib.parse import unquote, urlsplit

import pytest

from conftest import PG_URL, db_url, requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg import sql  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator import audit  # noqa: E402
from esm_orchestrator.services import identity  # noqa: E402
from esm_orchestrator.store import migrate  # noqa: E402
from esm_orchestrator.tools.seed import seed  # noqa: E402

EXEC = shlex.split(os.environ.get("ORC_TEST_PG_EXEC", ""))
ADMIN_PW = "Yedek-Sinamasi-Panel-2026!"


def _tool(name: str, db: str, *args: str, data: bytes | None = None) -> bytes:
    """pg_dump/pg_restore: konteynerde yerel soket (postgres), yerelde ORC_TEST_PG adresi; parola ortam değişkeninde."""
    if EXEC:
        cmd, env = [*EXEC, name, "--dbname", f"dbname={db} user=postgres", *args], None
    else:
        if not shutil.which(name):
            pytest.skip(f"{name} yok (yerelde PostgreSQL istemci araçları gerekir; CI'da konteynerde çalışır)")
        u = urlsplit(PG_URL)
        conninfo = f"host={u.hostname} port={u.port or 5432} user={unquote(u.username or 'postgres')} dbname={db}"
        cmd, env = [name, "--dbname", conninfo, *args], {**os.environ, "PGPASSWORD": unquote(u.password or "")}
    run = subprocess.run(cmd, input=data, capture_output=True, env=env, timeout=120, check=False)
    assert run.returncode == 0, run.stderr.decode(errors="replace")[-2000:]
    return run.stdout


def _counts(conn) -> dict[str, int]:
    tables = [r["tablename"] for r in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'orc' ORDER BY tablename")]
    return {t: conn.execute(sql.SQL("SELECT count(*) AS n FROM orc.{}").format(sql.Identifier(t))).fetchone()["n"]
            for t in tables}


@pytest.fixture
def restored(orc_db):
    """Tohumlanmış veritabanının yedeği alınıp boş bir veritabanına geri yüklenir; (kaynak, hedef) adresleri."""
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        seed(conn, {"yonetici": ADMIN_PW, "demo.onayci": "Yedek-Sinamasi-Ikinci-2026!"})
        conn.commit()
    dump = _tool("pg_dump", urlsplit(orc_db).path.lstrip("/"), "-Fc")
    assert dump[:5] == b"PGDMP"                                   # özel biçim (belgedeki -Fc)
    name = "orc_geri_" + secrets.token_hex(4)
    with psycopg.connect(PG_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        _tool("pg_restore", name, "--exit-on-error", "--no-password", data=dump)
        yield orc_db, db_url(name)
    finally:
        with psycopg.connect(PG_URL, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def test_restore_keeps_chain_data_and_guards(restored, monkeypatch, capsys):
    source, target = restored
    with psycopg.connect(source, row_factory=dict_row) as src, psycopg.connect(target, row_factory=dict_row) as dst:
        before, after = audit.verify(src), audit.verify(dst)
        assert before["ok"] and after == before and before["count"] > 10
        last = "SELECT id, hash FROM orc.audit_event ORDER BY id DESC LIMIT 1"
        assert src.execute(last).fetchone() == dst.execute(last).fetchone()
        assert _counts(dst) == _counts(src)                       # bütün tablolar, satır satır sayıca
        assert migrate.status(dst)["pending"] == []
        # Değiştirilemezlik geri yüklenen veritabanında da geçerli.
        with pytest.raises(psycopg.Error):
            dst.execute("UPDATE orc.audit_event SET summary = 'x' WHERE id = 1")
        dst.rollback()
        # Zincir kaldığı yerden sürer; sayaç geri yüklendi (çakışma yok).
        new_id = audit.record(dst, "yonetici", "restore_drill", "system", "geri-yukleme", "geri yükleme sınaması")
        dst.commit()
        assert new_id > src.execute(last).fetchone()["id"] and audit.verify(dst)["ok"]
        # Parola özetleri geri geldi: kişi aynı parolayla girer.
        assert identity.login(dst, "yonetici", ADMIN_PW, client_ip="127.0.0.1", allow_demo=False, threshold=10,
                              lockout_minutes=15).ok
        dst.commit()
    # Belgedeki son adım: hazırlık denetimi ve zincir doğrulaması geri yüklenen veritabanında.
    from esm_orchestrator import cli
    monkeypatch.setenv("ORC_MODE", "development")
    monkeypatch.setenv("ORC_DATABASE_URL", target)
    assert cli.main(["audit", "verify"]) == 0
    assert cli.main(["check"]) == 0
    assert "✓ Denetim izi sağlam" in capsys.readouterr().out


def test_tampered_backup_is_caught_after_restore(restored):
    """Yedek dosyasında (ya da geri yüklenen veritabanında) değiştirilen kayıt zincir doğrulamasında yakalanır."""
    _source, target = restored
    with psycopg.connect(target, row_factory=dict_row) as dst:
        dst.execute("ALTER TABLE orc.audit_event DISABLE TRIGGER audit_event_immutable")   # süper kullanıcının yapabileceği
        dst.execute("UPDATE orc.audit_event SET summary = summary || ' (değişti)' WHERE id = 3")
        dst.commit()
        result = audit.verify(dst)
    assert not result["ok"] and result["broken_at"] == 3
