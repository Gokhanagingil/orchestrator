"""PostgreSQL testleri: göçler, değiştirilemez denetim izi, ve üretilen SQL'in gerçek ``postgres_fdw`` üzerinde
süper kullanıcı olmayan bir rolle uçtan uca çalışması (ADR-0003 varsayımlarının sınaması)."""
from __future__ import annotations

import secrets

import pytest

from conftest import PG_URL, db_url, requires_pg
from esm_orchestrator.core import plan, scram, sqlgen
from esm_orchestrator.core.model import Endpoint, Instance
from fixtures import EVREN_CONTRACT, grc_sub

pytestmark = requires_pg

psycopg = pytest.importorskip("psycopg")


def test_migrations_apply_once_and_detect_tampering(fresh_db, monkeypatch):
    from esm_orchestrator.store import migrate
    with psycopg.connect(fresh_db) as conn:
        assert migrate.status(conn)["applied"] == []
        first = migrate.apply(conn)
        assert first and first[0].startswith("0001_")
        assert migrate.apply(conn) == []
        assert migrate.status(conn)["pending"] == []
        envs = [r[0] for r in conn.execute("SELECT key FROM orc.environment ORDER BY key")]
        assert envs == ["test", "uretim"]
        original = migrate.available

        def tampered():
            return [(v, n, t + "\n-- değişti") for v, n, t in original()]

        monkeypatch.setattr(migrate, "available", tampered)
        with pytest.raises(RuntimeError, match="değişmiş"):
            migrate.apply(conn)


def test_audit_and_approval_are_append_only(orc_db):
    with psycopg.connect(orc_db) as conn:
        cols = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns "
                                           "WHERE table_schema = 'orc' AND table_name = 'audit_event'")}
        assert {"prev_hash", "hash"} <= cols
        conn.execute("INSERT INTO orc.audit_event (actor, action, object_type, summary, prev_hash, hash) "
                     "VALUES ('sistem', 'test', 'deneme', 'deneme kaydı', '', 'h1')")
        conn.commit()
        for stmt in ("UPDATE orc.audit_event SET actor = 'kotu'", "DELETE FROM orc.audit_event",
                     "TRUNCATE orc.audit_event"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(stmt)
            conn.rollback()
        assert conn.execute("SELECT count(*) FROM orc.audit_event").fetchone()[0] == 1


# --- gerçek postgres_fdw ---------------------------------------------------------------------------------------------

@pytest.fixture
def fdw_pair():
    """Üretici ve tüketici veritabanı; tüketicide süper kullanıcı olmayan ajan rolü (USAGE ON FDW + CREATE ON DB)."""
    suffix = secrets.token_hex(3)
    prod, cons = f"orc_p_{suffix}", f"orc_c_{suffix}"
    agent, app = f"orc_agent_{suffix}", f"orc_app_{suffix}"
    with psycopg.connect(PG_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{prod}"')
        admin.execute(f'CREATE DATABASE "{cons}"')
        admin.execute(f'CREATE ROLE "{agent}" LOGIN NOSUPERUSER CREATEROLE')
        admin.execute(f'CREATE ROLE "{app}" NOLOGIN')
        admin.execute(f'GRANT CREATE ON DATABASE "{cons}" TO "{agent}"')
        admin.execute(f'GRANT "{app}" TO "{agent}" WITH ADMIN OPTION, INHERIT FALSE, SET TRUE')
    with psycopg.connect(db_url(prod), autocommit=True) as p:
        p.execute("CREATE SCHEMA share_v1")
        p.execute("CREATE TABLE ci_raw (sys_id text, name text, sys_class_name text, retired boolean, ip_address text, "
                  "owned_by_name text, updated_at timestamptz)")
        p.execute("INSERT INTO ci_raw VALUES ('c1', 'srv-01', 'cmdb_ci_server', false, '10.0.0.1', 'Ayşe', now())")
        p.execute("CREATE VIEW share_v1.ci AS SELECT * FROM ci_raw")
        p.execute("CREATE VIEW share_v1.ci_support AS SELECT sys_id, date '2027-01-01' AS os_end_of_support, "
                  "'active'::text AS state FROM ci_raw")
    with psycopg.connect(db_url(cons), autocommit=True) as c:
        c.execute("CREATE EXTENSION postgres_fdw")
        c.execute(f'GRANT USAGE ON FOREIGN DATA WRAPPER postgres_fdw TO "{agent}"')
    agent_pw = secrets.token_urlsafe(16)
    with psycopg.connect(PG_URL, autocommit=True) as admin:
        admin.execute(sqlgen.sql.SQL("ALTER ROLE {} PASSWORD {}").format(sqlgen.sql.Identifier(agent),
                                                                       sqlgen.sql.Literal(agent_pw)))
    try:
        yield {"prod": prod, "cons": cons, "agent": agent, "app": app, "agent_pw": agent_pw}
    finally:
        with psycopg.connect(PG_URL, autocommit=True) as admin:
            for db in (prod, cons):
                admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            for role in (f"esm_share_{suffix}", agent, app):
                admin.execute(f'DROP ROLE IF EXISTS "{role}"')


def _run(conn, statements):
    for stmt in statements:
        conn.execute(stmt)


def test_generated_sql_end_to_end_on_real_fdw(fdw_pair):
    """Genel üretici yolu: SCRAM doğrulayıcı alışverişi, sütun düzeyinde yetki, yabancı tablo, yoklama, kesme.
    Tüketici tarafındaki bütün işlemler süper kullanıcı olmayan ajan rolüyle yapılır."""
    from urllib.parse import urlsplit
    host = urlsplit(PG_URL).hostname or "127.0.0.1"
    port = urlsplit(PG_URL).port or 5432
    consumer_key = "c" + fdw_pair["prod"][-6:]       # rol adı benzersiz olsun
    sub = grc_sub(consumer=consumer_key, producer="evren", selection={"ci": ["sys_id", "name", "retired"]},
                  local_schema="evren", reader_roles=[fdw_pair["app"]], scope={})
    producer = Instance("evren", "uretim", Endpoint(host, fdw_pair["prod"], port, "require"), True, "generic")
    consumer = Instance(consumer_key, "uretim", Endpoint("localhost", fdw_pair["cons"]), True)
    p = plan.build("create", sub, EVREN_CONTRACT, consumer, producer)
    role = plan.producer_role(sub, producer)
    assert role == f"esm_share_{consumer_key}"

    agent_url = db_url(fdw_pair["cons"], user=fdw_pair["agent"], password=fdw_pair["agent_pw"])

    # 1) tüketici hazırlık: sunucu + parolalı eşleme (parola burada üretilir, yalnız doğrulayıcı çıkar)
    password = scram.new_password()
    verifier = scram.verifier(password)
    server_op, cred_op = p.phases[0].ops
    with psycopg.connect(agent_url) as c:
        _run(c, sqlgen.fdw_server(server_op))
        _run(c, sqlgen.fdw_credential(cred_op, password=password))
        c.commit()

    # 2) üretici: giriş rolü doğrulayıcıyla, sütun düzeyinde yetki (süper kullanıcı olmayan ajan da yapabilir; burada yönetici)
    prod_ops = plan.fill(p.phases[1].ops, {"verifier": verifier})
    with psycopg.connect(db_url(fdw_pair["prod"])) as pc:
        for op in prod_ops:
            _run(pc, sqlgen.share_role(op) if op["op"] == "share_role" else sqlgen.share_grant(op))
        pc.commit()
        stored = pc.execute("SELECT rolpassword FROM pg_authid WHERE rolname = %s", (role,)).fetchone()[0]
        assert stored == verifier                     # PostgreSQL doğrulayıcıyı olduğu gibi sakladı

    # 3) tüketici tamamlama: şema, yabancı tablo, yetki, yoklama (yoklama SET LOCAL ROLE ile uygulama rolünde okur)
    app = sqlgen.sql.Identifier(fdw_pair["app"])
    with psycopg.connect(agent_url) as c:
        for op in p.phases[2].ops:
            _run(c, getattr(sqlgen, op["op"])(op))
        c.commit()
        comment = c.execute("SELECT obj_description('evren'::regnamespace)").fetchone()[0]
        assert comment.startswith("esm-orchestrator:managed")
        c.execute(sqlgen.sql.SQL("SET ROLE {}").format(app))
        assert c.execute("SELECT sys_id, name, retired FROM evren.ci").fetchone() == ("c1", "srv-01", False)
        # Yabancı tablo seçilmeyen sütunu bilmez.
        with pytest.raises(psycopg.errors.UndefinedColumn):
            c.execute("SELECT ip_address FROM evren.ci")
        c.rollback()
        # Tüketici elle yabancı tablo açsa da üretici sütun yetkisi vermediği için okuyamaz.
        c.execute(sqlgen.sql.SQL("CREATE FOREIGN TABLE evren.ci_hack (ip_address text) SERVER {} "
                                 "OPTIONS (schema_name 'share_v1', table_name 'ci')").format(
            sqlgen.sql.Identifier(server_op["server"])))
        c.execute(sqlgen.sql.SQL("GRANT SELECT ON evren.ci_hack TO {}").format(app))
        c.execute(sqlgen.sql.SQL("SET LOCAL ROLE {}").format(app))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT ip_address FROM evren.ci_hack")
        c.rollback()
        # Eşlemedeki parola, sunucuda USAGE yetkisi olmayan rollere görünmez.
        c.execute(sqlgen.sql.SQL("SET ROLE {}").format(app))
        opts = c.execute("SELECT umoptions FROM pg_user_mappings WHERE srvname = %s", (server_op["server"],)).fetchone()
        assert opts == (None,)
        c.execute("RESET ROLE")
        c.commit()

    # 4) kesme: önce üretici kapanır, okuma anında kesilir; sonra tüketici temizlenir (CASCADE yok)
    rp = plan.build("revoke", sub, EVREN_CONTRACT, consumer, producer)
    with psycopg.connect(db_url(fdw_pair["prod"])) as pc:
        _run(pc, sqlgen.share_disable(rp.phases[0].ops[0]))
        pc.commit()
    with psycopg.connect(agent_url) as c:
        c.execute(sqlgen.sql.SQL("SET LOCAL ROLE {}").format(app))
        with pytest.raises(psycopg.errors.SqlclientUnableToEstablishSqlconnection):
            c.execute("SELECT 1 FROM evren.ci")
        c.rollback()
        for op in rp.phases[1].ops:
            _run(c, getattr(sqlgen, op["op"])(op))
        c.commit()
        assert c.execute("SELECT count(*) FROM pg_foreign_server WHERE srvname = %s",
                         (server_op["server"],)).fetchone()[0] == 0


def test_drop_server_stops_on_dependent_objects(fdw_pair):
    """CASCADE kullanılmadığı için tüketicinin kendi görünümü varken sunucu silinmez; hata kodu açıktır."""
    with psycopg.connect(db_url(fdw_pair["cons"])) as c:
        op = {"op": "fdw_server", "server": "esm_dep_v1", "host": "127.0.0.1", "port": 5432, "dbname": fdw_pair["prod"],
              "sslmode": "require", "fetch_size": 100, "statement_timeout_ms": 5000, "connect_timeout_s": 5}
        _run(c, sqlgen.fdw_server(op))
        c.execute("CREATE SCHEMA dep")
        _run(c, sqlgen.foreign_table({"schema": "dep", "name": "ci", "server": "esm_dep_v1", "remote_schema": "share_v1",
                                      "remote_name": "ci", "columns": [{"name": "sys_id", "type": "text"}]}))
        c.execute("CREATE VIEW public.my_report AS SELECT sys_id FROM dep.ci")
        c.commit()
        with pytest.raises(psycopg.errors.DependentObjectsStillExist):
            _run(c, sqlgen.drop_server({"server": "esm_dep_v1", "local_role": "postgres"}))
        c.rollback()
        assert c.execute("SELECT to_regclass('public.my_report')").fetchone()[0] is not None
