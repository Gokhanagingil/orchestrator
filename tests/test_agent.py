"""Ajan birim testleri: ayar, imza ve tekrar koruması, yerel değişmezler, Evren bağdaştırıcısı, hata sınıflandırma,
taşıma. Veritabanı gerektirenler (değişmezlerin katalog denetimleri) ORC_TEST_PG ile çalışır."""
from __future__ import annotations

import json
import os
import stat
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from conftest import requires_pg
from esm_agent import bootstrap, executor, invariants
from esm_agent.config import AgentConfig, ConfigError, ProducerConfig, load
from esm_agent.errors import AgentError, classify
from esm_agent.state import State
from esm_agent.transport import HttpTransport, TransportError
from esm_orchestrator.core import names, scram, signing

KEY = Ed25519PrivateKey.generate()
AGENT_ID = str(uuid.uuid4())


def cfg(tmp_path: Path, **kw) -> AgentConfig:
    base = dict(agent_id=AGENT_ID, app="grc", env="uretim", orchestrator_url="https://orc.test", token="esmag_x",
                public_key=KEY.public_key(), database_url="postgresql://yok", state_dir=str(tmp_path / "state"),
                reader_roles=("tedarik_app",))
    base.update(kw)
    return AgentConfig(**base)


def envelope(ops, *, key=KEY, agent_id=AGENT_ID, app="grc", env="uretim", job_id=None, ttl=timedelta(minutes=15)):
    now = datetime.now(UTC)
    return signing.sign(key, {"job_id": job_id or str(uuid.uuid4()), "request_id": 1, "agent_id": agent_id, "app": app,
                              "env": env, "kind": "create", "phase_index": 0, "side": "consumer", "step": "prepare",
                              "ops": ops, "issued_at": now.isoformat(), "expires_at": (now + ttl).isoformat()})


EVREN_OP = {"op": "evren_consumer", "name": "grc", "description": "GRC risk modülü", "connection_limit": 10,
            "classes": ["cmdb_ci_server"], "verifier": scram.verifier("deneme-parolasi-uzun-1")}


# --- ayar ------------------------------------------------------------------------------------------------------------

def _files(tmp_path: Path, mode: int = 0o600) -> dict[str, str]:
    paths = {"token": tmp_path / "token", "db": tmp_path / "db", "pub": tmp_path / "orc.pub"}
    paths["token"].write_text("esmag_deneme\n")
    paths["db"].write_text("postgresql://esm_agent@db/tedarik\n")
    paths["pub"].write_bytes(signing.public_pem(KEY))
    for p in (paths["token"], paths["db"]):
        os.chmod(p, mode)
    return {k: str(v) for k, v in paths.items()}


def _yaml(tmp_path: Path, files: dict[str, str], url: str = "https://orc.kurum.local", **extra) -> str:
    doc = {"agent_id": AGENT_ID, "app": "grc", "env": "uretim",
           "orchestrator": {"url": url, "token_file": files["token"], "public_key_file": files["pub"]},
           "database": {"url_file": files["db"]}, "consumer": {"reader_roles": ["tedarik_app"]}, **extra}
    path = tmp_path / "agent.yaml"
    path.write_text(json.dumps(doc))       # JSON, YAML'ın alt kümesidir
    return str(path)


def test_config_loads_secrets_from_files_and_hides_them(tmp_path):
    c = load(_yaml(tmp_path, _files(tmp_path)))
    assert c.token == "esmag_deneme" and c.database_url.startswith("postgresql://")
    assert c.reader_roles == ("tedarik_app",) and not c.producer.enabled
    assert "esmag_deneme" not in repr(c) and "postgresql://" not in repr(c)
    assert signing.key_fingerprint(c.public_key) == signing.key_fingerprint(KEY)


def test_config_rejects_readable_secret_plain_http_and_bad_roles(tmp_path):
    with pytest.raises(ConfigError, match="chmod 600"):
        load(_yaml(tmp_path, _files(tmp_path, 0o644)))
    files = _files(tmp_path)
    with pytest.raises(ConfigError, match="https"):
        load(_yaml(tmp_path, files, url="http://orc.kurum.local"))
    assert load(_yaml(tmp_path, files, url="http://127.0.0.1:8095")).orchestrator_url == "http://127.0.0.1:8095"
    with pytest.raises(ConfigError, match="reader_roles"):
        load(_yaml(tmp_path, files, consumer={"reader_roles": ["postgres"]}))
    with pytest.raises(ConfigError, match="Evren"):
        load(_yaml(tmp_path, files, producer={"enabled": True, "adapter": "evren"}))


# --- imza, ortam, tekrar ----------------------------------------------------------------------------------------------

def test_signature_tampering_foreign_key_expiry_and_wrong_agent(tmp_path):
    c = cfg(tmp_path)
    good = envelope([EVREN_OP])
    assert executor.verify(c, good)["app"] == "grc"
    tampered = json.loads(json.dumps(good))
    tampered["payload"]["ops"][0]["connection_limit"] = 500
    for env_ in (tampered, envelope([EVREN_OP], key=Ed25519PrivateKey.generate()),
                 envelope([EVREN_OP], ttl=timedelta(seconds=-1)), envelope([EVREN_OP], agent_id=str(uuid.uuid4()))):
        with pytest.raises(AgentError) as exc:
            executor.verify(c, env_)
        assert exc.value.code == "signature"


def test_envelope_for_other_app_or_env_is_refused(tmp_path):
    c = cfg(tmp_path)
    for kw in ({"env": "test"}, {"app": "evren"}):
        with pytest.raises(AgentError) as exc:
            executor.verify(c, envelope([EVREN_OP], **kw))
        assert exc.value.code == "invariant"


def test_side_rules(tmp_path):
    consumer_only = cfg(tmp_path)
    with pytest.raises(AgentError, match="üretici görevi kapalı"):
        invariants.check_side(consumer_only, {"op": "share_role"})
    evren_producer = cfg(tmp_path, consumer_enabled=False,
                         producer=ProducerConfig(enabled=True, adapter="evren", evren_file="x", evren_command=("true",)))
    with pytest.raises(AgentError, match="tüketici görevi kapalı"):
        invariants.check_side(evren_producer, {"op": "fdw_server"})
    with pytest.raises(AgentError, match="Evren bağdaştırıcısıyla"):
        invariants.check_side(evren_producer, {"op": "share_grant"})
    with pytest.raises(AgentError, match="yalnız Evren"):
        invariants.check_side(cfg(tmp_path, producer=ProducerConfig(enabled=True)), EVREN_OP)


def _evren_cfg(tmp_path: Path, script: str) -> AgentConfig:
    tool = tmp_path / "evren_tool.py"
    tool.write_text(script)
    return cfg(tmp_path, app="evren", consumer_enabled=False, producer=ProducerConfig(
        enabled=True, adapter="evren", share_schemas=("share_v1",), evren_file=str(tmp_path / "esm-consumers.yaml"),
        evren_command=(sys.executable, str(tool), "--file", "{file}")))


OK_TOOL = "import sys, pathlib; pathlib.Path(sys.argv[2] + '.applied').write_text(pathlib.Path(sys.argv[2]).read_text())\n"
FAIL_TOOL = "import sys; print('rol oluşturulamadı: izin yok', file=sys.stderr); sys.exit(3)\n"


def test_replay_returns_stored_result_and_never_reapplies(tmp_path):
    c = _evren_cfg(tmp_path, OK_TOOL)
    state = State(c.state_dir)
    env_ = envelope([EVREN_OP], app="evren")
    job_id, first = executor.run_job(c, lambda: None, state, env_)
    applied = Path(c.producer.evren_file + ".applied")
    applied.unlink()
    again_id, again = executor.run_job(c, lambda: None, state, env_)
    assert (again_id, again) == (job_id, first) and not applied.exists()     # araç ikinci kez çalışmadı
    assert stat.S_IMODE(os.stat(Path(c.state_dir) / "state.db").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(c.state_dir).st_mode) == 0o700


def test_evren_adapter_writes_own_file_and_restores_on_tool_failure(tmp_path):
    c = _evren_cfg(tmp_path, OK_TOOL)
    state = State(c.state_dir)
    executor.run_job(c, lambda: None, state, envelope([EVREN_OP], app="evren"))
    path = Path(c.producer.evren_file)
    text = path.read_text()
    assert text.startswith("# ESM orkestratörünün") and stat.S_IMODE(path.stat().st_mode) == 0o600
    doc = __import__("yaml").safe_load(text)
    assert doc["consumers"][0]["name"] == "grc" and doc["consumers"][0]["classes"] == ["cmdb_ci_server"]
    assert doc["consumers"][0]["password_verifier"].startswith("SCRAM-SHA-256$")
    # Kapsam güncellemesi doğrulayıcısız gelir; var olan doğrulayıcı korunur, kaldırılan kapsam alanı silinir.
    upd = {k: v for k, v in EVREN_OP.items() if k not in ("verifier", "classes")} | {"retired": False}
    executor.run_job(c, lambda: None, state, envelope([upd], app="evren"))
    entry = __import__("yaml").safe_load(path.read_text())["consumers"][0]
    assert entry["retired"] is False and "classes" not in entry and entry["password_verifier"] == EVREN_OP["verifier"]
    # Araç hata verirse dosya eski hâline döner ve iş "adapter" koduyla başarısız olur; tekrar gelirse aynı hata.
    before = path.read_text()
    bad = _evren_cfg(tmp_path, FAIL_TOOL)
    env_ = envelope([{"op": "evren_consumer_remove", "name": "grc"}], app="evren")
    for _ in range(2):
        with pytest.raises(AgentError) as exc:
            executor.run_job(bad, lambda: None, state, env_)
        assert exc.value.code == "adapter" and "izin yok" in exc.value.message
    assert path.read_text() == before


def test_new_evren_consumer_without_verifier_is_refused(tmp_path):
    c = _evren_cfg(tmp_path, OK_TOOL)
    op = {k: v for k, v in EVREN_OP.items() if k != "verifier"}
    with pytest.raises(AgentError, match="doğrulayıcı yok"):
        executor.run_job(c, lambda: None, State(c.state_dir), envelope([op], app="evren"))
    assert not Path(c.producer.evren_file).exists()


def test_invalid_op_is_refused_before_touching_anything(tmp_path):
    c = cfg(tmp_path)
    bad = {"op": "fdw_server", "server": "esm_x_v1", "host": "h", "port": 5432, "dbname": "d", "sslmode": "require",
           "fetch_size": 100, "statement_timeout_ms": 5000, "connect_timeout_s": 5, "extra_sql": "DROP TABLE x"}
    with pytest.raises(AgentError) as exc:
        executor.run_job(c, lambda: pytest.fail("bağlanılmamalı"), State(c.state_dir), envelope([bad]))
    assert exc.value.code == "plan_invalid"


def test_error_classification_masks_secrets():
    code, msg = classify(AgentError("auth", "bağlantı: password=GizliDeger123 reddedildi"))
    assert code == "auth" and "GizliDeger123" not in msg and "[gizli]" in msg
    assert classify(ValueError("iç ayrıntı /etc/x")) == ("internal", "ValueError")


def test_bootstrap_sql_is_least_privilege():
    c = bootstrap.consumer_sql("tedarik", ["tedarik_app"])
    assert "NOSUPERUSER" in c and "NOCREATEROLE" in c and "WITH INHERIT FALSE, SET TRUE" in c
    p = bootstrap.producer_sql("tedarik", ["grc_share_v1"])
    assert "CREATEROLE" in p and "NOSUPERUSER" in p and "WITH ADMIN OPTION" in p and "WITH GRANT OPTION" in p
    assert "+esm_share_login" in p and "SUPERUSER;" not in p.replace("NOSUPERUSER", "")


# --- taşıma -----------------------------------------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    seen: dict = {}

    def do_POST(self):  # noqa: N802
        _Handler.seen = {"auth": self.headers.get("Authorization"), "body": json.loads(self.rfile.read(
            int(self.headers["Content-Length"])))}
        code, body = (200, {"ok": True}) if self.path == "/agent/v1/hello" else (401, {"error": {"message": "iptal"}})
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_http_transport_bearer_and_error_mapping():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        t = HttpTransport(f"http://127.0.0.1:{srv.server_port}", "esmag_abc", timeout=5)
        assert t.request("POST", "/agent/v1/hello", {"version": "1"}) == {"ok": True}
        assert _Handler.seen == {"auth": "Bearer esmag_abc", "body": {"version": "1"}}
        t.set_token("esmag_yenilenmis")                     # kendiliğinden yenilenen belirteç (ADR-0012)
        t.request("POST", "/agent/v1/hello", {"version": "1"})
        assert _Handler.seen["auth"] == "Bearer esmag_yenilenmis"
        with pytest.raises(TransportError) as exc:
            t.request("POST", "/agent/v1/catalog", {})
        assert exc.value.status == 401 and exc.value.message == "iptal"
    finally:
        srv.shutdown()
        srv.server_close()
    with pytest.raises(TransportError) as exc:
        HttpTransport(f"http://127.0.0.1:{srv.server_port}", "esmag_abc", timeout=1).request("GET", "/x")
    assert exc.value.status == 0 and "esmag_abc" not in str(exc.value)


class _Redirect(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_POST(self):  # noqa: N802
        _Redirect.hits.append(self.path)
        self.send_response(302)
        self.send_header("Location", "http://127.0.0.1:9/elsewhere")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_http_transport_rejects_plain_http_file_scheme_bad_paths_and_redirects():
    for url in ("http://orc.kurum.local", "file:///etc/passwd", "ftp://orc.kurum.local", "https://"):
        with pytest.raises(ValueError):
            HttpTransport(url, "esmag_abc")
    t = HttpTransport("https://orc.kurum.local", "esmag_abc", timeout=1)
    for path in ("agent/v1/hello", "//evil.example/x", "/agent\\v1"):
        with pytest.raises(ValueError):
            t.request("POST", path, {})
    srv = HTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(TransportError) as exc:
            HttpTransport(f"http://127.0.0.1:{srv.server_port}", "esmag_abc", timeout=5).request("POST", "/agent/v1/hello", {})
        assert exc.value.status == 302 and _Redirect.hits == ["/agent/v1/hello"]     # yönlendirme izlenmez
    finally:
        srv.shutdown()
        srv.server_close()


# --- yerel değişmezler (gerçek katalog) -------------------------------------------------------------------------------

@requires_pg
def test_invariants_against_real_catalog(fresh_db, tmp_path):
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(fresh_db, row_factory=dict_row, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION postgres_fdw")
        conn.execute("CREATE SCHEMA app_data")
        conn.execute("CREATE TABLE app_data.risk (id int)")
        conn.execute("CREATE SCHEMA evren")                                  # işaretsiz: uygulamanın kendi şeması
        conn.execute("CREATE SERVER esm_elle_v1 FOREIGN DATA WRAPPER postgres_fdw")   # işaretsiz sunucu
        c = cfg(tmp_path)
        deny = [
            {"op": "managed_schema", "schema": "evren", "owner_note": "x"},
            {"op": "foreign_table", "schema": "app_data", "name": "risk", "server": "esm_elle_v1",
             "remote_schema": "share_v1", "remote_name": "ci", "columns": []},
            {"op": "fdw_server", "server": "esm_elle_v1"},
            {"op": "fdw_credential", "server": "esm_elle_v1", "local_role": "tedarik_app"},
            {"op": "grant_select", "schema": "app_data", "table": "risk", "roles": ["tedarik_app"]},
            {"op": "probe", "schema": "evren", "table": "ci", "role": "postgres"},
            {"op": "drop_server", "server": "esm_elle_v1", "local_role": "postgres"},
        ]
        for op in deny:
            with pytest.raises(AgentError) as exc:
                invariants.check_op(c, conn, op)
            assert exc.value.code == "invariant", op
        # Ajanın işaretlediği şemada da normal tabloya dokunulmaz.
        conn.execute("CREATE SCHEMA yonetilen")
        conn.execute(f"COMMENT ON SCHEMA yonetilen IS '{names.MANAGED_MARK} deneme'")
        conn.execute("CREATE TABLE yonetilen.ci (id int)")
        with pytest.raises(AgentError, match="yabancı tablo değil"):
            invariants.check_op(c, conn, {"op": "drop_foreign_table", "schema": "yonetilen", "name": "ci"})
        invariants.check_op(c, conn, {"op": "drop_foreign_table", "schema": "yonetilen", "name": "yok"})

        # Üretici: ayrıcalıklı ya da işaretsiz role, izin verilmeyen şemaya dokunulmaz.
        suffix = uuid.uuid4().hex[:6]
        prod = cfg(tmp_path, producer=ProducerConfig(enabled=True, share_schemas=("share_v*",)))
        priv, plain = f"esm_share_p{suffix}", f"esm_share_u{suffix}"
        conn.execute(f'CREATE ROLE "{priv}" CREATEROLE')
        conn.execute(f'CREATE ROLE "{plain}" LOGIN')
        try:
            for op in ({"op": "share_role", "role": priv}, {"op": "share_role", "role": plain},
                       {"op": "share_role", "role": "postgres"},
                       {"op": "share_disable", "role": f"esm_share_n{suffix}", "schemas": ["public"]},
                       {"op": "share_disable", "role": f"esm_share_n{suffix}", "schemas": ["grc_share_v1"]}):
                with pytest.raises(AgentError) as exc:
                    invariants.check_op(prod, conn, op)
                assert exc.value.code == "invariant", op
            invariants.check_op(prod, conn, {"op": "share_role", "role": f"esm_share_n{suffix}"})
        finally:
            conn.execute(f'DROP ROLE "{priv}"')
            conn.execute(f'DROP ROLE "{plain}"')


@requires_pg
def test_snapshot_sends_metadata_only(fresh_db, tmp_path):
    import psycopg
    from psycopg.rows import dict_row

    from esm_agent.snapshot import take
    with psycopg.connect(fresh_db, row_factory=dict_row, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION postgres_fdw")
        conn.execute("CREATE SCHEMA grc_share_v1")
        conn.execute("CREATE TABLE risk_raw (id text, title text, secret_note text)")
        conn.execute("INSERT INTO risk_raw VALUES ('R1', 'Yedekleme eksik', 'GIZLI-IS-VERISI')")
        conn.execute("CREATE VIEW grc_share_v1.risk AS SELECT id, title FROM risk_raw")
        conn.execute("COMMENT ON COLUMN grc_share_v1.risk.title IS 'Risk başlığı'")
        conn.execute("CREATE SERVER esm_x_v1 FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host 'h', dbname 'd')")
        conn.execute("CREATE USER MAPPING FOR CURRENT_USER SERVER esm_x_v1 OPTIONS (user 'u', password 'GIZLI-PAROLA')")
        c = cfg(tmp_path, producer=ProducerConfig(enabled=True, share_schemas=("grc_share_v*",)))
        snap = take(c, conn)
    text = json.dumps(snap, ensure_ascii=False)
    assert "GIZLI-IS-VERISI" not in text and "GIZLI-PAROLA" not in text and "secret_note" not in text
    assert snap["shares"][0]["schema"] == "grc_share_v1"
    cols = snap["shares"][0]["objects"][0]["columns"]
    assert [c["name"] for c in cols] == ["id", "title"] and cols[1]["description"] == "Risk başlığı"
    assert snap["fdw"]["servers"][0]["name"] == "esm_x_v1" and snap["agent_role"]["superuser"] is True
