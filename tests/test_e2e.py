"""Uçtan uca (PostgreSQL + gerçek postgres_fdw): orkestratör API'si + iki/üç ajan + ayrı uygulama veritabanları.

Akış: ajan kaydı → üretici ajan katalog gönderir (sözleşme oluşur) → talep → demo onaycı (dört göz) → ajanlar işleri
çeker, imzayı doğrular, kendi SQL'ini üretir → bağlantı aktif, uygulama rolü veriyi okur. Ardından değişiklik, kimlik
yenileme ve kesme; olumsuz durumlar (bozulmuş imza, iptal edilmiş belirteç, yanlış ajan ayarı) ve sırrın orkestratöre hiç
uğramadığı denetlenir. Ajan rolleri süper kullanıcı değildir; kurulumları `esm-agent bootstrap-sql` çıktısıyla yapılır.
Veriler sentetiktir.
"""
from __future__ import annotations

import dataclasses
import json
import secrets
import sys
import textwrap

import pytest

from conftest import PG_URL, db_url, requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_agent import bootstrap, executor, usage  # noqa: E402
from esm_agent.config import AgentConfig, ProducerConfig  # noqa: E402
from esm_agent.errors import AgentError  # noqa: E402
from esm_agent.runner import Agent  # noqa: E402
from esm_agent.state import State  # noqa: E402
from esm_agent.transport import TransportError  # noqa: E402
from esm_orchestrator.api.app import create_app  # noqa: E402
from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.core import signing, sqlgen  # noqa: E402
from esm_orchestrator.services import catalog, identity  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402

BASE = "https://orc.test"
ADMIN_PW = "Kurum-Paneli-Giris-2026!"
DEMO_PW = "Demo-Onayci-Parola-2026!"
SHARE_ROLES = ("esm_share_itsm", "evren_share_grc", "esm_share_itsm_v2", "evren_share_grc_v2")

FAKE_EVREN_TOOL = textwrap.dedent('''
    """Sahte Evren aracı (E-F1/E-F4/E-F7/E-F9 varsayımı): ajanın dosyasındaki tüketicileri rol olarak uygular.
    Kayıtta şema varsa (v2 ve sonrası) rol yalnız o şemayı okur; yoksa v1 okuyucu grubuna girer."""
    import os, sys
    import psycopg, yaml
    from psycopg import sql
    path = sys.argv[sys.argv.index("--file") + 1]
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    reader = os.environ["FAKE_EVREN_READER"]
    wanted = {"evren_share_" + c["name"]: c for c in doc.get("consumers", [])}
    with psycopg.connect(os.environ["FAKE_EVREN_DB"], autocommit=True) as conn:
        existing = {r[0] for r in conn.execute("SELECT rolname FROM pg_roles WHERE starts_with(rolname, 'evren_share_')")}
        for role, c in wanted.items():
            verb = "ALTER" if role in existing else "CREATE"
            conn.execute(sql.SQL(verb + " ROLE {} LOGIN NOINHERIT CONNECTION LIMIT {} PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(c["connection_limit"]), sql.Literal(c["password_verifier"])))
            if c.get("schema"):
                conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {s} TO {r}; GRANT SELECT ON ALL TABLES IN SCHEMA {s} TO {r}")
                             .format(s=sql.Identifier(c["schema"]), r=sql.Identifier(role)))
            else:
                conn.execute(sql.SQL("GRANT {} TO {} WITH INHERIT TRUE").format(sql.Identifier(reader),
                                                                              sql.Identifier(role)))
        for role in existing - set(wanted):
            conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(reader), sql.Identifier(role)))
    print("uygulandı:", ", ".join(sorted(wanted)) or "-")
''')


# --- düzen -------------------------------------------------------------------------------------------------------------

class ClientTransport:
    """Ajanın HTTPS istemcisinin test karşılığı: aynı uç noktalar, aynı taşıyıcı belirteç, aynı hata eşlemesi."""

    def __init__(self, app, token: str, tamper=None) -> None:
        self.c, self.token, self.tamper = TestClient(app, base_url=BASE), token, tamper

    def set_token(self, token: str) -> None:
        self.token = token

    def request(self, method, path, body=None):
        r = self.c.request(method, path, json=body, headers={"Authorization": f"Bearer {self.token}"})
        if r.status_code >= 400:
            raise TransportError(r.status_code, r.json().get("error", {}).get("message", ""))
        out = r.json()
        if self.tamper and path == "/agent/v1/jobs":
            for env_ in out["jobs"]:
                self.tamper(env_)
        return out


def _admin_exec(dbname: str | None, *statements: str) -> None:
    url = db_url(dbname) if dbname else PG_URL
    with psycopg.connect(url, autocommit=True) as c:
        for s in statements:
            c.execute(s)


def _set_password(role: str) -> str:
    pw = secrets.token_urlsafe(18)
    _admin_exec(None, sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(pw)).as_string(None))
    return pw


def _drop_share_roles() -> None:
    with psycopg.connect(PG_URL, autocommit=True) as c:
        for role in SHARE_ROLES:
            try:
                c.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
            except psycopg.Error:
                pass


@pytest.fixture
def world(orc_db, tmp_path, monkeypatch):
    s = secrets.token_hex(3)
    dbs = {"grc": f"e2e_grc_{s}", "itsm": f"e2e_itsm_{s}", "evren": f"e2e_evren_{s}"}
    roles = {"ag_grc": f"ag_grc_{s}", "ag_itsm": f"ag_itsm_{s}", "ag_evren": f"ag_evren_{s}",
             "grc_reader": f"grc_app_{s}", "itsm_reader": f"itsm_app_{s}", "login": f"esm_login_{s}",
             "evren_reader": f"evren_reader_{s}"}
    _drop_share_roles()
    for db in dbs.values():
        _admin_exec(None, f'CREATE DATABASE "{db}"')
    _admin_exec(None, f'CREATE ROLE "{roles["grc_reader"]}" NOLOGIN', f'CREATE ROLE "{roles["itsm_reader"]}" NOLOGIN',
                f'CREATE ROLE "{roles["evren_reader"]}" NOLOGIN')
    # GRC (genel üretici): paylaşım şeması grc_share_v1; ayrıca Evren'in tüketicisi.
    _admin_exec(dbs["grc"],
                "CREATE TABLE risk_raw (risk_id text, title text, severity text, status text, owner_email text)",
                "INSERT INTO risk_raw VALUES ('R-1', 'Yedekleme eksik', 'yüksek', 'açık', 'ayse@kurum.local'), "
                "('R-2', 'Yama gecikmesi', 'orta', 'açık', 'ali@kurum.local')",
                "CREATE SCHEMA grc_share_v1",
                "CREATE VIEW grc_share_v1.risk AS SELECT risk_id, title, severity, status, owner_email FROM risk_raw",
                "COMMENT ON COLUMN grc_share_v1.risk.title IS 'Risk başlığı'")
    _admin_exec(dbs["grc"], bootstrap.producer_sql(dbs["grc"], ["grc_share_v1"], roles["login"], roles["ag_grc"],
                                                   "postgres"))
    _admin_exec(dbs["grc"], bootstrap.consumer_sql(dbs["grc"], [roles["grc_reader"]], roles["ag_grc"])
                .replace(f"CREATE ROLE {roles['ag_grc']} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;", ""))
    # ITSM: yalnız tüketici.
    _admin_exec(dbs["itsm"], bootstrap.consumer_sql(dbs["itsm"], [roles["itsm_reader"]], roles["ag_itsm"]))
    # Evren: paylaşım görünümleri; tüketici rollerini Evren aracı açar (ajan rol açamaz).
    _admin_exec(dbs["evren"],
                "CREATE TABLE ci_raw (sys_id text, name text, sys_class_name text, retired boolean, ip_address text)",
                "INSERT INTO ci_raw VALUES ('c1', 'srv-01', 'cmdb_ci_server', false, '10.0.0.1'), "
                "('c2', 'srv-02', 'cmdb_ci_server', true, '10.0.0.2')",
                "CREATE SCHEMA share_v1",
                "CREATE VIEW share_v1.ci AS SELECT sys_id, name, sys_class_name, retired, ip_address FROM ci_raw",
                f'GRANT USAGE ON SCHEMA share_v1 TO "{roles["evren_reader"]}"',
                f'GRANT SELECT ON ALL TABLES IN SCHEMA share_v1 TO "{roles["evren_reader"]}"',
                f'CREATE ROLE "{roles["ag_evren"]}" LOGIN NOSUPERUSER')
    pws = {k: _set_password(roles[k]) for k in ("ag_grc", "ag_itsm", "ag_evren")}

    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / "orc-signing.pem"
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        for k, name, adapter in (("evren", "Evren CMDB", "evren"), ("grc", "GRC Platformu", "generic"),
                                 ("itsm", "ITSM", "generic")):
            catalog.save_app(conn, "kurulum", key=k, name=name, adapter=adapter, create=True)
        catalog.save_instance(conn, "kurulum", app="grc", env="uretim", db_host="127.0.0.1", db_name=dbs["grc"],
                              sslmode="require", reader_roles=[roles["grc_reader"]])
        catalog.save_instance(conn, "kurulum", app="itsm", env="uretim", db_host="127.0.0.1", db_name=dbs["itsm"],
                              sslmode="require", reader_roles=[roles["itsm_reader"]])
        catalog.save_instance(conn, "kurulum", app="evren", env="uretim", db_host="127.0.0.1", db_name=dbs["evren"],
                              sslmode="require", role_prefix="evren_share_")
        identity.create_user(conn, "kurulum", username="yonetici", display_name="Yönetici", roles=["admin"],
                             owns=["grc", "itsm"], password=ADMIN_PW, must_change=False)
        identity.create_user(conn, "kurulum", username="demo.onayci", display_name="Demo Onaycı",
                             roles=["security_approver"], owns=["evren", "grc", "itsm"], password=DEMO_PW,
                             must_change=False, is_demo=True)
    pool = make_pool(orc_db, min_size=1, max_size=6)
    app = create_app(Settings(database_url=orc_db, mode="development", public_url=BASE, allow_demo=True,
                              signing_key_file=str(key_file)), pool)
    admin, demo = TestClient(app, base_url=BASE), TestClient(app, base_url=BASE)
    for c, user, pw in ((admin, "yonetici", ADMIN_PW), (demo, "demo.onayci", DEMO_PW)):
        r = c.post("/api/session", json={"username": user, "password": pw})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf"]

    tool = tmp_path / "fake_evren_tool.py"
    tool.write_text(FAKE_EVREN_TOOL)
    monkeypatch.setenv("FAKE_EVREN_DB", db_url(dbs["evren"]))
    monkeypatch.setenv("FAKE_EVREN_READER", roles["evren_reader"])

    def make_agent(app_key: str, *, consumer: bool, producer: ProducerConfig | None = None, readers=(), tamper=None,
                   agent_id: str | None = None):
        reg = admin.post(f"/api/apps/{app_key}/instances/uretim/agent")
        assert reg.status_code == 201, reg.text
        body = reg.json()
        assert body["key_fingerprint"] == signing.key_fingerprint(key)
        cfg = AgentConfig(
            agent_id=agent_id or body["agent_id"], app=app_key, env="uretim", orchestrator_url=BASE,
            token=body["token"], public_key=signing.load_public(body["orchestrator_public_key"].encode()),
            database_url=db_url(dbs[app_key], user=roles[f"ag_{app_key}"], password=pws[f"ag_{app_key}"]),
            state_dir=str(tmp_path / f"state-{app_key}-{secrets.token_hex(2)}"), consumer_enabled=consumer,
            reader_roles=tuple(readers), producer=producer or ProducerConfig())
        return Agent(cfg, ClientTransport(app, body["token"], tamper)), body

    w = {"s": s, "dbs": dbs, "roles": roles, "app": app, "admin": admin, "demo": demo, "key": key, "pool": pool,
         "orc_db": orc_db, "make_agent": make_agent, "tool": tool}
    try:
        yield w
    finally:
        pool.close()
        for db in dbs.values():
            _admin_exec(None, f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        _drop_share_roles()
        for r in roles.values():
            _admin_exec(None, f'DROP ROLE IF EXISTS "{r}"')


def grc_producer(w):
    return w["make_agent"]("grc", consumer=False, producer=ProducerConfig(
        enabled=True, adapter="generic", share_schemas=("grc_share_v*",), login_group=w["roles"]["login"]))


def itsm_consumer(w, **kw):
    return w["make_agent"]("itsm", consumer=True, readers=(w["roles"]["itsm_reader"],), **kw)


def drive(*agents, rounds: int = 6) -> list[dict]:
    """Ajanları sırayla çalıştırır; yeni iş kalmayınca durur."""
    reports = []
    for _ in range(rounds):
        batch = [r for a in agents for r in a.once(catalog=False)["jobs"]]
        reports += batch
        if not batch:
            break
    return reports


def request(w, kind: str, **body) -> int:
    r = w["admin"].post("/api/requests", json={"kind": kind, **body})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    d = w["demo"].post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"})
    assert d.status_code == 200, d.text
    assert d.json()["status"] == "applying", d.json()
    return rid


def detail(w, rid: int) -> dict:
    return w["admin"].get(f"/api/requests/{rid}").json()


def read_as(dbname: str, role: str, query: str):
    with psycopg.connect(db_url(dbname)) as c:
        c.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        return c.execute(query).fetchall()


def orchestrator_text(orc_db: str) -> str:
    """Orkestratör veritabanındaki bütün satırların metni (sır sızıntısı aramak için)."""
    with psycopg.connect(orc_db) as c:
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'orc'")]
        return "\n".join(str(row[0]) for t in tables
                         for row in c.execute(sql.SQL("SELECT t::text FROM orc.{} t").format(sql.Identifier(t))))


def mapping_password(dbname: str, server: str, role: str) -> str:
    with psycopg.connect(db_url(dbname)) as c:
        opts = c.execute("SELECT umoptions FROM pg_user_mappings WHERE srvname = %s AND usename = %s",
                         (server, role)).fetchone()[0]
    return dict(o.split("=", 1) for o in opts)["password"]


# --- genel üretici: tam yaşam döngüsü -----------------------------------------------------------------------------

def test_generic_producer_full_lifecycle(world):
    w, dbs, roles = world, world["dbs"], world["roles"]
    grc, _ = grc_producer(w)
    itsm, _ = itsm_consumer(w)

    # Katalog: üretici ajan paylaşım şemasını gönderir, sözleşme oluşur; kişisel sütun tahmini işaretlenir.
    out = grc.once(catalog=True)
    assert out["catalog"] and out["jobs"] == []
    contracts = w["admin"].get("/api/contracts", params={"app": "grc"}).json()["items"]
    assert [c["schema"] for c in contracts] == ["grc_share_v1"]
    cdetail = w["admin"].get(f"/api/contracts/{contracts[0]['id']}").json()
    cols = {c["name"]: c for o in cdetail["content"]["objects"] for c in o["columns"]}
    assert cols["owner_email"]["classification"] == "personal" and cols["title"]["description"] == "Risk başlığı"
    # Yalnız tüketici ajanı katalog gönderdiğinde üreticinin sözleşmeleri emekliye ayrılmaz.
    itsm.once(catalog=True)
    assert w["admin"].get("/api/contracts", params={"app": "grc"}).json()["items"][0]["status"] != "retired"

    spec = {"consumer": "itsm", "producer": "grc", "env": "uretim", "schema": "grc_share_v1",
            "selection": {"risk": ["risk_id", "title", "severity"]},
            "purpose": "Olay kaydında ilgili GRC riskini göstermek (ITSM olay modülü)"}
    rid = request(w, "create", spec=spec, justification="ITSM olay ekranı")
    reports = drive(itsm, grc)
    assert [r["ok"] for r in reports] == [True, True, True], reports
    d = detail(w, rid)
    assert d["status"] == "done", d
    assert [(j["side"], j["step"], j["status"]) for j in d["jobs"]] == [
        ("consumer", "prepare", "succeeded"), ("producer", "apply", "succeeded"), ("consumer", "finalize", "succeeded")]
    assert [t["action"] for t in d["timeline"]][-2:] == ["request_applying", "request_done"]
    sub_id = d["subscription_id"]
    sub = w["admin"].get(f"/api/subscriptions/{sub_id}").json()
    assert sub["status"] == "active" and sub["health"] == "ok"

    # Uygulama rolü veriyi okur; seçilmeyen sütun tüketicide yoktur, üretici de vermez.
    rows = read_as(dbs["itsm"], roles["itsm_reader"], "SELECT risk_id, title, severity FROM grc.risk ORDER BY 1")
    assert rows == [("R-1", "Yedekleme eksik", "yüksek"), ("R-2", "Yama gecikmesi", "orta")]
    with pytest.raises(psycopg.errors.UndefinedColumn):
        read_as(dbs["itsm"], roles["itsm_reader"], "SELECT owner_email FROM grc.risk")
    with psycopg.connect(db_url(dbs["grc"])) as c:
        granted = {r[0] for r in c.execute("SELECT column_name FROM information_schema.column_privileges "
                                           "WHERE grantee = 'esm_share_itsm' AND table_schema = 'grc_share_v1'")}
        role = c.execute("SELECT rolcanlogin, rolsuper, rolcreaterole, rolconnlimit, "
                         "shobj_description(oid, 'pg_authid') AS note FROM pg_roles WHERE rolname = 'esm_share_itsm'"
                         ).fetchone()
        in_group = c.execute("SELECT pg_has_role('esm_share_itsm', %s, 'MEMBER')", (roles["login"],)).fetchone()[0]
    assert granted == {"risk_id", "title", "severity"}
    assert role[:3] == (True, False, False) and role[4].startswith("esm-orchestrator:managed") and in_group

    # Sır orkestratöre hiç uğramadı: tüketicideki parola orkestratör veritabanının hiçbir satırında yok.
    pw1 = mapping_password(dbs["itsm"], "esm_grc_v1", roles["itsm_reader"])
    assert len(pw1) >= 32 and pw1 not in orchestrator_text(w["orc_db"])

    # Sağlık: tüketici ajanı katalogla birlikte yoklar; satır değil yalnız başarı/süre gider. Bağlantıdan önceki
    # (eski) üretici görüntüsü sapma için kullanılmaz: yanlış "rol yok" alarmı vermez.
    stale = w["admin"].get(f"/api/subscriptions/{sub_id}/health").json()
    assert [d["code"] for d in stale["drift"]] == ["no_snapshot"] and stale["drift"][0]["severity"] == "info"
    itsm.once(catalog=True)
    grc.once(catalog=True)
    health = w["admin"].get(f"/api/subscriptions/{sub_id}/health").json()
    assert health["health"] == "ok" and health["probes"][0]["ok"] is True and health["drift"] == []
    # Biri üreticide yetkiyi elle kaldırırsa: yoklama düşer, öneri kritik olur, sapma görünür, denetim izine yazılır.
    # (Süper kullanıcının REVOKE'u nesne sahibi adına çalışır; ajanın verdiği yetki ancak veren rolle kalkar.)
    with psycopg.connect(db_url(dbs["grc"])) as c:
        grantor = c.execute("SELECT DISTINCT grantor FROM information_schema.column_privileges "
                            "WHERE grantee = 'esm_share_itsm' AND table_schema = 'grc_share_v1'").fetchone()[0]

    def as_grantor(stmt: str) -> None:
        with psycopg.connect(db_url(dbs["grc"]), autocommit=True) as c:
            c.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(grantor)))
            c.execute(stmt)

    as_grantor("REVOKE SELECT (risk_id, title, severity) ON grc_share_v1.risk FROM esm_share_itsm")
    itsm.once(catalog=True)
    grc.once(catalog=True)
    health = w["admin"].get(f"/api/subscriptions/{sub_id}/health").json()
    assert health["health"] == "down" and health["probes"][0]["ok"] is False
    assert health["detail"]["code"] and "R-1" not in json.dumps(health, ensure_ascii=False)
    assert any("yetki" in d["message"].lower() or "grant" in d["message"].lower() for d in health["drift"]), health
    top = w["admin"].get("/api/suggestions").json()["items"]
    kinds = {s["kind"]: s for s in top if s["subscription_id"] == sub_id}
    assert kinds["health"]["severity"] == "critical" and "drift" in kinds
    assert w["admin"].get("/api/overview").json()["subscriptions"]["problem"] == 1
    audit_rows = w["admin"].get("/api/audit", params={"object_type": "subscription"}).json()["items"]
    assert any(a["action"] == "health_changed" and "ok → down" in a["summary"] for a in audit_rows)
    as_grantor("GRANT SELECT (risk_id, title, severity) ON grc_share_v1.risk TO esm_share_itsm")
    itsm.once(catalog=True)
    grc.once(catalog=True)
    assert w["admin"].get(f"/api/subscriptions/{sub_id}/health").json()["health"] == "ok"
    resolved = w["admin"].get("/api/suggestions", params={"status": "resolved"}).json()["items"]
    assert {"health", "drift"} <= {s["kind"] for s in resolved if s["subscription_id"] == sub_id}

    # Değişiklik: severity çıkar, status girer. Önce üretici yeni sütunu açar, tüketici eşitlenir, sonra eski kapanır.
    spec2 = {**spec, "selection": {"risk": ["risk_id", "title", "status"]}}
    rid2 = request(w, "modify", subscription_id=sub_id, spec=spec2)
    assert all(r["ok"] for r in drive(itsm, grc))
    assert detail(w, rid2)["status"] == "done"
    assert read_as(dbs["itsm"], roles["itsm_reader"], "SELECT status FROM grc.risk ORDER BY risk_id") == [("açık",), ("açık",)]
    with pytest.raises(psycopg.errors.UndefinedColumn):
        read_as(dbs["itsm"], roles["itsm_reader"], "SELECT severity FROM grc.risk")
    with psycopg.connect(db_url(dbs["grc"])) as c:
        granted = {r[0] for r in c.execute("SELECT column_name FROM information_schema.column_privileges "
                                           "WHERE grantee = 'esm_share_itsm' AND table_schema = 'grc_share_v1'")}
    assert granted == {"risk_id", "title", "status"}

    # Kimlik yenileme: yeni parola tüketicide üretilir; bağlantı kesintisiz sürer.
    rid3 = request(w, "rotate", subscription_id=sub_id)
    assert all(r["ok"] for r in drive(itsm, grc))
    assert detail(w, rid3)["status"] == "done"
    pw2 = mapping_password(dbs["itsm"], "esm_grc_v1", roles["itsm_reader"])
    assert pw2 != pw1 and pw2 not in orchestrator_text(w["orc_db"])
    assert len(read_as(dbs["itsm"], roles["itsm_reader"], "SELECT 1 FROM grc.risk")) == 2
    assert State(itsm.cfg.state_dir).staged(f"esm_grc_v1:{roles['itsm_reader']}") is None   # bekletilen parola silindi

    # Kesme: açık bir uygulama oturumu (önbellekteki FDW bağlantısı) bile bir sonraki sorguda okuyamaz.
    held = psycopg.connect(db_url(dbs["itsm"]), autocommit=True)
    held.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(roles["itsm_reader"])))
    assert len(held.execute("SELECT 1 FROM grc.risk").fetchall()) == 2
    rid4 = request(w, "revoke", subscription_id=sub_id)
    grc.once(catalog=False)                                   # yalnız üretici aşaması: erişim kapanır
    with pytest.raises(psycopg.Error):
        held.execute("SELECT 1 FROM grc.risk").fetchall()
    held.close()
    assert all(r["ok"] for r in drive(itsm, grc))
    assert detail(w, rid4)["status"] == "done"
    assert w["admin"].get(f"/api/subscriptions/{sub_id}").json()["status"] == "revoked"
    with psycopg.connect(db_url(dbs["itsm"])) as c:
        assert c.execute("SELECT count(*) FROM pg_foreign_server WHERE srvname = 'esm_grc_v1'").fetchone()[0] == 0
    with psycopg.connect(db_url(dbs["grc"])) as c:
        assert c.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'esm_share_itsm'").fetchone()[0] is False

    assert w["admin"].get("/api/audit/verify").json()["ok"] is True


# --- Evren bağdaştırıcısı -----------------------------------------------------------------------------------------

def test_evren_adapter_end_to_end(world, tmp_path):
    w, dbs, roles = world, world["dbs"], world["roles"]
    consumers_file = tmp_path / "evren" / "esm-consumers.yaml"
    evren, _ = w["make_agent"]("evren", consumer=False, producer=ProducerConfig(
        enabled=True, adapter="evren", share_schemas=("share_v*",), role_prefix="evren_share_",
        evren_file=str(consumers_file), evren_command=(sys.executable, str(w["tool"]), "--file", "{file}")))
    grc, _ = w["make_agent"]("grc", consumer=True, readers=(roles["grc_reader"],))
    evren.once(catalog=True)
    spec = {"consumer": "grc", "producer": "evren", "env": "uretim", "schema": "share_v1",
            "selection": {"ci": ["sys_id", "name", "retired"]}, "scope": {"classes": ["cmdb_ci_server"]},
            "purpose": "Risk kaydında etkilenen sunucuyu göstermek (GRC risk modülü)"}
    rid = request(w, "create", spec=spec)
    reports = drive(grc, evren)
    assert [r["ok"] for r in reports] == [True, True, True], reports
    assert detail(w, rid)["status"] == "done"
    doc = consumers_file.read_text()
    assert "cmdb_ci_server" in doc and "password_verifier: SCRAM-SHA-256$" in doc
    rows = read_as(dbs["grc"], roles["grc_reader"], "SELECT sys_id, name, retired FROM evren.ci ORDER BY 1")
    assert rows == [("c1", "srv-01", False), ("c2", "srv-02", True)]
    with pytest.raises(psycopg.errors.UndefinedColumn):          # Evren okuyucu grubu tümünü okur; kısıt tüketicide
        read_as(dbs["grc"], roles["grc_reader"], "SELECT ip_address FROM evren.ci")
    sub_id = detail(w, rid)["subscription_id"]
    # Kullanım ölçümü E-F10 ister: Evren aracı ajanı giriş rolüne üye yapmadıkça zamanlar görünmez; "okunmuyor" denmez.
    evren.once(catalog=True)
    assert w["admin"].get(f"/api/subscriptions/{sub_id}").json()["usage"]["state"] == "hidden"

    # Evren share_v2 yayımlar (ADR-0018): geçiş taslağıyla ikinci tüketici kaydı (grc_v2, şeması share_v2) yan yana açılır.
    _admin_exec(dbs["evren"], "CREATE SCHEMA share_v2",
                "CREATE VIEW share_v2.ci AS SELECT sys_id, name AS ci_name, sys_class_name, retired FROM ci_raw")
    evren.once(catalog=True)
    mig = w["admin"].get(f"/api/subscriptions/{sub_id}/migration").json()
    assert mig["draft"]["selection"] == {"ci": ["sys_id", "retired"]} and mig["draft"]["local_schema"] == "evren_v2"
    draft = {**mig["draft"], "selection": {"ci": ["sys_id", "ci_name", "retired"]}}    # yeniden adlandırılanı kişi seçer
    rid_v2 = request(w, "create", spec=draft)
    assert all(r["ok"] for r in drive(grc, evren)) and detail(w, rid_v2)["status"] == "done"
    entries = {c["name"]: c for c in __import__("yaml").safe_load(consumers_file.read_text())["consumers"]}
    assert set(entries) == {"grc", "grc_v2"} and entries["grc_v2"]["schema"] == "share_v2" and "schema" not in entries["grc"]
    assert read_as(dbs["grc"], roles["grc_reader"], "SELECT ci_name FROM evren_v2.ci ORDER BY 1") == [("srv-01",), ("srv-02",)]
    assert read_as(dbs["grc"], roles["grc_reader"], "SELECT name FROM evren.ci ORDER BY 1") == [("srv-01",), ("srv-02",)]

    rid2 = request(w, "revoke", subscription_id=sub_id)
    assert all(r["ok"] for r in drive(grc, evren))
    assert detail(w, rid2)["status"] == "done"
    assert [c["name"] for c in __import__("yaml").safe_load(consumers_file.read_text())["consumers"]] == ["grc_v2"]
    with psycopg.connect(db_url(dbs["evren"])) as c:
        assert c.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'evren_share_grc'").fetchone()[0] is False
        assert c.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'evren_share_grc_v2'").fetchone()[0] is True
    assert read_as(dbs["grc"], roles["grc_reader"], "SELECT count(*) FROM evren_v2.ci") == [(2,)]


# --- kullanım ölçümü (ADR-0020) -------------------------------------------------------------------------------------

def test_usage_measurement_with_real_fdw(world):
    """Üretici ajanı giriş rolüne yalnız gözlemci olarak üye olur (SET yok); tüketicinin okuması son okuma olarak görünür,
    oturum kapansa da kaybolmaz; ajanın kendi yoklaması sayılmaz; orkestratöre sorgu metni ve veri gitmez. Eski rollerde
    görünürlük ilk kimlik yenilemesinde gelir."""
    w, dbs, roles = world, world["dbs"], world["roles"]
    grc, _ = grc_producer(w)
    itsm, _ = itsm_consumer(w)
    grc.once(catalog=True)
    spec = {"consumer": "itsm", "producer": "grc", "env": "uretim", "schema": "grc_share_v1",
            "selection": {"risk": ["risk_id", "title", "status"]},
            "purpose": "Olay kaydında ilgili GRC riskini göstermek (ITSM olay modülü)"}
    rid = request(w, "create", spec=spec)
    assert all(r["ok"] for r in drive(itsm, grc)) and detail(w, rid)["status"] == "done"
    sub_id = detail(w, rid)["subscription_id"]
    with psycopg.connect(db_url(dbs["grc"])) as c:
        can = c.execute("SELECT pg_has_role(%s, 'esm_share_itsm', 'USAGE'), pg_has_role(%s, 'esm_share_itsm', 'SET')",
                        (roles["ag_grc"], roles["ag_grc"])).fetchone()
    assert can == (True, False)

    def role_usage():
        assert grc.sample_usage(force=True)
        return next(r for r in usage.report(grc.cfg, grc.state)["roles"] if r["role"] == "esm_share_itsm")

    def consumer_session(tag: bool):
        c = psycopg.connect(db_url(dbs["itsm"]), autocommit=True)
        if tag:
            c.execute(sqlgen.probe_tag().as_string(c).replace(", true)", ", false)"))
        c.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(roles["itsm_reader"])))
        assert c.execute("SELECT count(*) FROM grc.risk").fetchone() == (2,)
        return c                                       # açık kalır: üreticideki FDW oturumu yaşar

    # Yalnız yoklamalar: oturum ve okuma görünmez.
    itsm.once(catalog=True)
    probe = consumer_session(tag=True)
    first = role_usage()
    assert first["visible"] and first["sessions"] == 0 and first["last_read"] is None and first["since"]
    # Tüketici uygulaması okur: son okuma görünür; oturum kapansa da kaybolmaz.
    app = consumer_session(tag=False)
    seen = role_usage()
    assert seen["sessions"] == 1 and seen["last_read"]
    app.close()
    probe.close()
    grc.once(catalog=True)
    u = w["admin"].get(f"/api/subscriptions/{sub_id}").json()["usage"]
    assert u["state"] == "seen" and u["days"] == 0 and u["last_read_at"]
    text = orchestrator_text(w["orc_db"])
    assert "Yedekleme eksik" not in text and "DECLARE" not in text and "FETCH" not in text

    # Bu sürümden önce açılmış rol (ajan gözlemci değil): ölçülmüyor; ilk kimlik yenilemesi görünürlüğü getirir.
    _admin_exec(dbs["grc"], f'REVOKE esm_share_itsm FROM "{roles["ag_grc"]}" GRANTED BY "{roles["ag_grc"]}"')
    grc.once(catalog=True)
    assert w["admin"].get(f"/api/subscriptions/{sub_id}").json()["usage"]["state"] == "hidden"
    rid_rot = request(w, "rotate", subscription_id=sub_id, justification="Ölçüm görünürlüğü")
    assert all(r["ok"] for r in drive(itsm, grc)) and detail(w, rid_rot)["status"] == "done"
    grc.once(catalog=True)
    u = w["admin"].get(f"/api/subscriptions/{sub_id}").json()["usage"]
    assert u["state"] == "seen" and u["last_read_at"]                    # son okuma korunur
    assert read_as(dbs["itsm"], roles["itsm_reader"], "SELECT count(*) FROM grc.risk") == [(2,)]


# --- sözleşme sürüm geçişi (ADR-0018) -----------------------------------------------------------------------------

def test_contract_version_migration_side_by_side(world):
    """grc_share_v1 → grc_share_v2: yeni bağlantı eskisinin yanında açılır (ayrı rol, ayrı sunucu, ayrı yerel şema);
    eski parolaya dokunulmaz; eski bağlantı kesilince yenisi çalışmaya devam eder."""
    w, dbs, roles = world, world["dbs"], world["roles"]
    grc, _ = grc_producer(w)
    itsm, _ = itsm_consumer(w)
    grc.once(catalog=True)
    spec = {"consumer": "itsm", "producer": "grc", "env": "uretim", "schema": "grc_share_v1",
            "selection": {"risk": ["risk_id", "title", "severity", "status"]},
            "purpose": "Olay kaydında ilgili GRC riskini göstermek (ITSM olay modülü)"}
    rid = request(w, "create", spec=spec)
    assert all(r["ok"] for r in drive(itsm, grc)) and detail(w, rid)["status"] == "done"
    sub_id = detail(w, rid)["subscription_id"]
    pw_v1 = mapping_password(dbs["itsm"], "esm_grc_v1", roles["itsm_reader"])

    # Üretici kırıcı değişikliği yeni sürümde yayımlar: severity → level (ad değişti), yeni sütun score.
    _admin_exec(dbs["grc"], "CREATE SCHEMA grc_share_v2",
                "CREATE VIEW grc_share_v2.risk AS SELECT risk_id, title, severity AS level, status, "
                "length(title) AS score FROM risk_raw",
                bootstrap.share_schema_sql("grc_share_v2", roles["ag_grc"], "postgres"))
    grc.once(catalog=True)
    contracts = {c["schema"]: c for c in w["admin"].get("/api/contracts", params={"app": "grc"}).json()["items"]}
    v1_id, v2_id = contracts["grc_share_v1"]["id"], contracts["grc_share_v2"]["id"]
    until = (__import__("datetime").date.today() + __import__("datetime").timedelta(days=90)).isoformat()
    assert w["demo"].put(f"/api/contracts/{v1_id}/deprecation", json={"until": until}).status_code == 200
    mig = w["admin"].get(f"/api/subscriptions/{sub_id}/migration").json()
    assert mig["to"]["id"] == v2_id and mig["stage"] == "not_started"
    assert {c["column"]: c["status"] for c in mig["columns"]}["severity"] == "missing"
    assert [a["column"] for a in mig["added"]] == ["level", "score"]
    assert mig["draft"]["selection"] == {"risk": ["risk_id", "title", "status"]} and mig["draft"]["local_schema"] == "grc_v2"

    # Yeni sürüme yeni bağlantı (dört göz), eski bağlantı çalışırken.
    draft = {**mig["draft"], "selection": {"risk": ["risk_id", "title", "level", "status"]}}
    rid_v2 = request(w, "create", spec=draft, justification="grc_share_v2'ye geçiş")
    reports = drive(itsm, grc)
    assert [r["ok"] for r in reports] == [True, True, True], reports
    v2_sub = detail(w, rid_v2)["subscription_id"]
    assert v2_sub != sub_id
    old_rows = read_as(dbs["itsm"], roles["itsm_reader"], "SELECT risk_id, severity FROM grc.risk ORDER BY 1")
    new_rows = read_as(dbs["itsm"], roles["itsm_reader"], "SELECT risk_id, level FROM grc_v2.risk ORDER BY 1")
    assert old_rows == new_rows == [("R-1", "yüksek"), ("R-2", "orta")]
    assert mapping_password(dbs["itsm"], "esm_grc_v1", roles["itsm_reader"]) == pw_v1   # eski kimlik bozulmadı
    pw_v2 = mapping_password(dbs["itsm"], "esm_grc_v2", roles["itsm_reader"])
    assert pw_v2 != pw_v1 and pw_v2 not in orchestrator_text(w["orc_db"])
    with psycopg.connect(db_url(dbs["grc"])) as c:
        granted = {r[0] for r in c.execute("SELECT column_name FROM information_schema.column_privileges "
                                           "WHERE grantee = 'esm_share_itsm_v2' AND table_schema = 'grc_share_v2'")}
        leaked = c.execute("SELECT count(*) FROM information_schema.column_privileges WHERE grantee = "
                           "'esm_share_itsm_v2' AND table_schema = 'grc_share_v1'").fetchone()[0]
    assert granted == {"risk_id", "title", "level", "status"} and leaked == 0
    assert w["admin"].get(f"/api/subscriptions/{sub_id}/migration").json()["stage"] == "parallel"
    sugg = [s for s in w["admin"].get("/api/suggestions").json()["items"] if s["kind"] == "contract_migration"]
    assert len(sugg) == 1 and sugg[0]["action"] == {"type": "revoke"} and sugg[0]["subscription_id"] == sub_id

    # Tüketici sorgularını taşıdı: eski bağlantı kesilir; yenisi etkilenmez.
    rid_cut = request(w, "revoke", subscription_id=sub_id, justification="Sorgular grc_v2'ye taşındı")
    assert all(r["ok"] for r in drive(itsm, grc)) and detail(w, rid_cut)["status"] == "done"
    with pytest.raises(psycopg.errors.UndefinedTable):
        read_as(dbs["itsm"], roles["itsm_reader"], "SELECT 1 FROM grc.risk")
    assert read_as(dbs["itsm"], roles["itsm_reader"], "SELECT count(*) FROM grc_v2.risk") == [(2,)]
    with psycopg.connect(db_url(dbs["grc"])) as c:
        login = dict(c.execute("SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname LIKE 'esm\\_share\\_itsm%'"
                               ).fetchall())
    assert login == {"esm_share_itsm": False, "esm_share_itsm_v2": True}
    ov = w["admin"].get(f"/api/contracts/{v1_id}/migration").json()
    assert ov["subscriptions"] == [] and ov["deadline"]["date"] == until
    assert [s for s in w["admin"].get("/api/suggestions").json()["items"] if s["kind"] == "contract_migration"] == []
    itsm.once(catalog=True)
    grc.once(catalog=True)
    assert w["admin"].get(f"/api/subscriptions/{v2_sub}/health").json()["health"] == "ok"


# --- olumsuz durumlar ---------------------------------------------------------------------------------------------

def test_tampered_job_fails_safely_and_retry_succeeds(world):
    w, dbs = world, world["dbs"]

    def tamper(env_):                       # saldırgan araya girip üretici adresini değiştirir
        for op in env_["payload"]["ops"]:
            if op["op"] == "fdw_server":
                op["host"] = "kotu.example"

    grc, _ = grc_producer(w)
    grc.once(catalog=True)
    itsm, _ = itsm_consumer(w, tamper=tamper)
    spec = {"consumer": "itsm", "producer": "grc", "env": "uretim", "schema": "grc_share_v1",
            "selection": {"risk": ["risk_id", "title"]}, "purpose": "Olay kaydında ilgili GRC riskini göstermek"}
    rid = request(w, "create", spec=spec)
    reports = drive(itsm, grc)
    assert [(r["ok"], r.get("error", {}).get("code")) for r in reports] == [(False, "signature")]
    d = detail(w, rid)
    assert d["status"] == "failed" and d["error"]["code"] == "signature" and d["can_retry"]
    assert d["jobs"][0]["error_label"] == "İmza doğrulanamadı"
    with psycopg.connect(db_url(dbs["itsm"])) as c:          # tüketicide hiçbir şey oluşmadı
        assert c.execute("SELECT count(*) FROM pg_foreign_server").fetchone()[0] == 0
    sub_id = d["subscription_id"]
    assert w["admin"].get(f"/api/subscriptions/{sub_id}").json()["status"] == "failed"

    itsm.transport.tamper = None
    assert w["admin"].post(f"/api/requests/{rid}/retry").status_code == 200
    assert all(r["ok"] for r in drive(itsm, grc))
    assert detail(w, rid)["status"] == "done"
    assert w["admin"].get(f"/api/subscriptions/{sub_id}").json()["status"] == "active"


def test_revoked_token_wrong_identity_and_forged_job(world):
    w = world
    old, _ = itsm_consumer(w)
    old.hello()
    new, _ = itsm_consumer(w)                                  # yeniden kayıt eski ajanı iptal eder
    with pytest.raises(TransportError) as exc:
        old.hello()
    assert exc.value.status == 401
    new.hello()

    wrong = dataclasses.replace(new.cfg, env="test")
    with pytest.raises(AgentError, match="uyuşmuyor"):
        Agent(wrong, new.transport).hello()

    # Orkestratörün anahtarıyla imzalanmış olsa bile yerel kural dışı iş uygulanmaz (ele geçmiş orkestratör senaryosu).
    from datetime import UTC, datetime, timedelta
    now = datetime.now(UTC)
    forged = signing.sign(w["key"], {
        "job_id": "f5d1c0de-0000-4000-8000-000000000001", "request_id": 1, "agent_id": new.cfg.agent_id, "app": "itsm",
        "env": "uretim", "kind": "create", "phase_index": 0, "side": "consumer", "step": "finalize",
        "ops": [{"op": "grant_select", "schema": "olay", "table": "x", "roles": [w["roles"]["itsm_reader"]]}],
        "issued_at": now.isoformat(), "expires_at": (now + timedelta(minutes=5)).isoformat()})
    with pytest.raises(AgentError) as exc:
        executor.run_job(new.cfg, new.connect, new.state, forged)
    assert exc.value.code == "invariant"
    # İş sonucu başka ajanın işine yazılamaz; bilinmeyen iş 404.
    with pytest.raises(TransportError) as exc:
        new.transport.request("POST", "/agent/v1/jobs/f5d1c0de-0000-4000-8000-000000000001/result", {"ok": True})
    assert exc.value.status == 404
    listed = w["admin"].get("/api/agents").json()["items"]
    assert [(a["id"], a["status"]) for a in listed] == [(new.cfg.agent_id, "active")]   # iptal edilen listede yok
    audit = w["admin"].get("/api/audit", params={"object_type": "agent"}).json()["items"]
    assert any("önceki ajan iptal edildi" in a["summary"] for a in audit)
