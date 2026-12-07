"""Alan çekirdeği birim testleri: ad kuralları, veri sınıfı tahmini, işlem sözlüğü, SQL üretimi, SCRAM, imza."""
from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest

from esm_orchestrator.core import classify, names, ops, scram, signing, sqlgen, text

# --- metin ve adlar --------------------------------------------------------------------------------------------------

def test_turkish_fold_and_lower():
    assert text.lower_tr("İSTANBUL IŞIK") == "istanbul ışık"
    assert text.fold("Şifre Doğum Günü") == "sifre dogum gunu"
    assert text.join_tr(["a", "b", "c"]) == "a, b ve c"
    assert text.join_tr(["a"]) == "a"


@pytest.mark.parametrize("value,ok", [("evren_share", True), ("a", True), ("pg_read", False), ("Evren", False),
                                      ("x;drop", False), ('a"b', False), ("a" * 64, False), (None, False)])
def test_ident(value, ok):
    assert names.is_ident(value) is ok


def test_share_schema_version_and_names():
    assert names.share_version("share_v1") == 1
    assert names.share_version("grc_share_v12") == 12
    assert names.share_version("share") is None
    assert names.share_base("grc_share_v2") == "grc_share"
    assert names.server_name("evren", 1) == "esm_evren_v1"
    assert names.producer_role("grc") == "esm_share_grc"
    assert names.producer_role("grc", "evren_share_") == "evren_share_grc"


# --- veri sınıfı tahmini ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("column,description,expected", [
    ("password_hash", "", "restricted"),
    ("api_token", "", "restricted"),
    ("cve_list", "", "restricted"),
    ("owner_email", "", "personal"),
    ("telefon_no", "", "personal"),
    ("contact", "Sorumlunun telefonu", "personal"),
    ("tckn", "", "personal"),
    ("owned_by", "", "personal"),
    ("owned_by_name", "", "personal"),
    ("assigned_to", "", "personal"),
    ("owner", "Risk sahibi (kişi)", "personal"),   # GRC paylaşımı (G-F6): risk, kontrol, istisna sahibi
    ("approver", "Onaylayan (kişi)", "personal"),
    ("owner_group", "", "internal"),
    ("support_group_name", "", "internal"),
    ("os_end_of_support", "İşletim sistemi destek sonu", "internal"),
    ("hostname", "", "internal"),
    ("ip_address", "", "internal"),
    ("phone_model", "", "personal"),       # bilinçli tutucu: ad "phone" ile başlıyorsa kişisel sayılır, sahip düzeltir
    ("username", "", "personal"),          # kullanıcı adı kişiyi tanımlar (KVKK: kişisel veri)
])
def test_classify(column, description, expected):
    g = classify.guess(column, description)
    assert g.classification == expected, g.reason
    assert g.reason


def test_classify_stricter():
    assert classify.stricter("internal", "personal") == "personal"
    assert classify.stricter("restricted", "public") == "restricted"


def test_downgrade_needs_approval_only_from_sensitive_classes():
    """ADR-0022: kişisel/kısıtlı sınıftan her düşüş onay ister; sıkılaştırma ve iç → genel istemez."""
    assert classify.needs_approval("personal", "internal") and classify.needs_approval("restricted", "personal")
    assert classify.needs_approval("restricted", "public")
    assert not classify.needs_approval("internal", "public") and not classify.needs_approval("internal", "personal")
    assert not classify.needs_approval("personal", "personal") and not classify.needs_approval("personal", "restricted")


def test_hold_downgrades_keeps_previous_class():
    from esm_orchestrator.core import catalog as core_catalog
    from esm_orchestrator.core.model import Column, Contract, SharedObject
    cols = (Column("a", "text", "", "internal", 1), Column("b", "text", "", "public", 2),
            Column("c", "text", "", "restricted", 3), Column("d", "text", "", "internal", 4))
    contract = Contract("evren", "uretim", "share_v1", 1, (SharedObject("ci", "view", "", cols),))
    held_contract, held = core_catalog.hold_downgrades(
        contract, {("ci", "a"): "personal", ("ci", "b"): "internal", ("ci", "c"): "personal"})
    got = {c.name: c.classification for c in held_contract.objects[0].columns}
    assert got == {"a": "personal", "b": "public", "c": "restricted", "d": "internal"}   # d: yeni sütun
    assert held == [("ci", "a", "personal", "internal")]


def test_owner_decision_yields_only_to_a_new_stricter_source():
    """ADR-0023: sahip kararı, verildiği andaki kaynak (taban) değişip daha sıkı bir sınıf bildirince kalkar."""
    from esm_orchestrator.core import catalog as core_catalog
    k = ("s", "o", "c")
    rows = {k: ("internal", "personal")}                       # onaylı düşürme: tahmin kişisel, sahip iç
    assert core_catalog.resolve_overrides(rows, {k: "personal"}) == ({k: "internal"}, [], {})
    assert core_catalog.resolve_overrides(rows, {k: "public"}) == ({k: "internal"}, [], {})
    assert core_catalog.resolve_overrides(rows, {k: "restricted"}) == ({}, [(k, "internal", "restricted")], {})
    tightened = {k: ("restricted", "personal")}                # sahip sıkılaştırdı: kaynak kısıtlı derse de geçerli
    assert core_catalog.resolve_overrides(tightened, {k: "restricted"}) == ({k: "restricted"}, [], {})
    assert core_catalog.resolve_overrides({k: ("public", None)}, {k: "personal"}) == ({k: "public"}, [], {k: "personal"})
    assert core_catalog.resolve_overrides(rows, {}) == ({k: "internal"}, [], {})      # sütun bu katalogda yok


def test_source_classes_prefers_declaration():
    from esm_orchestrator.core import catalog as core_catalog
    snap = {"shares": [{"schema": "share_v1", "objects": [{"name": "ci", "columns": [
        {"name": "owned_by_name", "type": "text"},
        {"name": "name", "type": "text", "classification": "personal"}]}]}]}
    assert core_catalog.source_classes(snap) == {("share_v1", "ci", "owned_by_name"): ("personal", "guess"),
                                                ("share_v1", "ci", "name"): ("personal", "producer")}


# --- işlem sözlüğü ---------------------------------------------------------------------------------------------------

def _server_op(**kw):
    op = {"op": "fdw_server", "server": "esm_evren_v1", "host": "evren-db.kurum.local", "port": 5432, "dbname": "evren",
          "sslmode": "verify-full", "fetch_size": 1000, "statement_timeout_ms": 15000, "connect_timeout_s": 10}
    op.update(kw)
    return op


def _table_op(**kw):
    op = {"op": "foreign_table", "schema": "evren", "name": "ci", "server": "esm_evren_v1", "remote_schema": "share_v1",
          "remote_name": "ci", "columns": [{"name": "sys_id", "type": "text"}, {"name": "retired", "type": "boolean"}]}
    op.update(kw)
    return op


def test_ops_valid():
    assert ops.validate(_server_op()) == []
    assert ops.validate(_table_op()) == []
    assert ops.side_of(_table_op()) == ops.CONSUMER
    assert ops.validate({"op": "share_grant", "role": "esm_share_grc", "schema": "grc_share_v1",
                         "objects": {"risk": ["id", "title"]}}) == []


@pytest.mark.parametrize("op,fragment", [
    ({"op": "drop_database"}, "bilinmeyen işlem"),
    ("DROP TABLE x", "sözlük"),
    (_server_op(server="evren_v1"), "esm_"),
    (_server_op(host="evil host;"), "sunucu adresi"),
    (_server_op(port=True), "port"),
    (_server_op(extra="x"), "bilinmeyen alan"),
    (_table_op(schema="public"), "ayrılmış şema"),
    (_table_op(schema="pg_catalog"), "şema"),
    (_table_op(columns=[{"name": "x", "type": "text); DROP TABLE y; --"}]), "desteklenmeyen tip"),
    (_table_op(columns=[{"name": "x", "type": "text"}, {"name": "x", "type": "text"}]), "tekrar"),
    (_table_op(columns=[{"name": "X", "type": "text"}]), "geçersiz"),
    ({"op": "grant_select", "schema": "evren", "table": "ci", "roles": ["postgres"]}, "rol"),
    ({"op": "share_role", "role": "esm_share_grc", "connection_limit": 10, "method": "scram"}, "doğrulayıcı gerekli"),
    ({"op": "share_role", "role": "esm_share_grc", "connection_limit": 10, "method": "keep",
      "verifier": scram.verifier("x")}, "yalnız SCRAM"),
    ({"op": "share_role", "role": "esm_share_grc", "connection_limit": 10, "method": "scram",
      "verifier": "md5abcdef"}, "doğrulayıcı"),
    ({"op": "share_role", "role": "esm_share_grc", "connection_limit": 0, "method": "cert"}, "1–200"),
    ({"op": "fdw_credential", "server": "esm_evren_v1", "local_role": "tedarik_app", "remote_user": "evren_share_grc",
      "method": "cert", "stage": "apply"}, "sslcert"),
    ({"op": "fdw_credential", "server": "esm_evren_v1", "local_role": "tedarik_app", "remote_user": "evren_share_grc",
      "method": "scram", "stage": "apply", "sslcert": "/etc/a.crt"}, "sertifika yolu"),
    ({"op": "fdw_credential", "server": "esm_evren_v1", "local_role": "tedarik_app", "remote_user": "evren_share_grc",
      "method": "cert", "stage": "apply", "sslcert": "/etc/../a.crt", "sslkey": "/etc/a.key"}, "dosya yolu"),
    ({"op": "evren_consumer", "name": "grc", "description": "a\nb", "connection_limit": 5}, "metin"),
    ({"op": "evren_consumer", "name": "grc", "description": "x", "connection_limit": 5, "customers": []}, "müşteri"),
])
def test_ops_rejects(op, fragment):
    errs = ops.validate(op)
    assert errs, op
    assert any(fragment in e for e in errs), errs


@pytest.mark.parametrize("typ", ["text", "character varying(255)", "numeric(12,2)", "timestamp with time zone", "text[]",
                                 "uuid", "jsonb", "double precision"])
def test_ops_types_allowed(typ):
    assert ops.validate(_table_op(columns=[{"name": "c", "type": typ}])) == []


@pytest.mark.parametrize("typ", ["public.my_enum", "text collate \"C\"", "integer default 1", "varchar(0)", "serial"])
def test_ops_types_rejected(typ):
    assert ops.validate(_table_op(columns=[{"name": "c", "type": typ}]))


# --- SQL üretimi -----------------------------------------------------------------------------------------------------

def test_sql_create_server_and_table():
    stmt = sqlgen.preview(_server_op())[0]
    assert stmt.startswith('CREATE SERVER "esm_evren_v1" FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host ')
    assert "sslmode 'verify-full'" in stmt and "'-c statement_timeout=15000'" in stmt
    assert "application_name 'esm-fdw-evren_v1'" in stmt
    table = sqlgen.preview(_table_op())[0]
    assert table == ('CREATE FOREIGN TABLE "evren"."ci" ("sys_id" text, "retired" boolean) SERVER "esm_evren_v1" '
                     "OPTIONS (schema_name 'share_v1', table_name 'ci')")


def test_sql_alter_server_only_changes():
    current = dict(sqlgen.server_options(_server_op()))
    assert sqlgen.fdw_server(_server_op(), current) == []
    current["sslmode"] = "require"
    del current["fetch_size"]
    stmt = sqlgen.fdw_server(_server_op(), current)[0].as_string(None)
    assert stmt == """ALTER SERVER "esm_evren_v1" OPTIONS (SET sslmode 'verify-full', ADD fetch_size '1000')"""


def test_sql_alter_foreign_table():
    current = {"sys_id": "text", "retired": "text", "old_col": "text"}
    stmts = [s.as_string(None) for s in sqlgen.foreign_table(_table_op(), current)]
    assert stmts == ['ALTER FOREIGN TABLE "evren"."ci" ALTER COLUMN "retired" TYPE boolean',
                     'ALTER FOREIGN TABLE "evren"."ci" DROP COLUMN "old_col"']


def test_sql_credential_never_shows_secret():
    op = {"op": "fdw_credential", "server": "esm_evren_v1", "local_role": "tedarik_app", "remote_user": "evren_share_grc",
          "method": "scram", "stage": "apply"}
    shown = sqlgen.preview(op)[0]
    assert sqlgen.SECRET_PLACEHOLDER in shown
    real = sqlgen.fdw_credential(op, password="s3cr3t-'quote").pop().as_string(None)
    assert "'s3cr3t-''quote'" in real          # değer Literal ile kaçışlanır
    commit = sqlgen.preview(dict(op, stage="commit"))
    assert commit[0].startswith("DROP USER MAPPING") and commit[1].startswith("CREATE USER MAPPING")
    assert sqlgen.SECRET_PLACEHOLDER in commit[1]
    assert sqlgen.preview(dict(op, stage="stage"))[0].startswith("--")


def test_sql_share_role_and_grant():
    v = scram.verifier("pw")
    role = sqlgen.preview({"op": "share_role", "role": "esm_share_grc", "connection_limit": 5, "method": "scram",
                           "verifier": v})[0]
    assert v not in role and "PASSWORD 'SCRAM-SHA-256$…'" in role and "NOSUPERUSER" in role and "LIMIT 5" in role
    keep = sqlgen.share_role({"role": "esm_share_grc", "connection_limit": 7, "method": "keep"}, exists=True)
    assert keep[0].as_string(None).startswith('ALTER ROLE "esm_share_grc" LOGIN') and "PASSWORD" not in keep[0].as_string(None)
    grant = sqlgen.preview({"op": "share_grant", "role": "esm_share_grc", "schema": "grc_share_v1",
                            "objects": {"risk": ["id", "title"]}})
    assert grant[0].startswith("REVOKE ALL ON ALL TABLES IN SCHEMA")
    assert grant[-1] == 'GRANT SELECT ("id", "title") ON "grc_share_v1"."risk" TO "esm_share_grc"'


def test_sql_drop_server_without_cascade():
    stmts = sqlgen.preview({"op": "drop_server", "server": "esm_evren_v1", "local_role": "tedarik_app"})
    assert all("CASCADE" not in s for s in stmts)


def test_sql_evren_ops_are_tool_calls():
    out = sqlgen.preview({"op": "evren_consumer", "name": "grc", "description": "x", "connection_limit": 5})
    assert out[0].startswith("-- Evren aracı")


# --- SCRAM -----------------------------------------------------------------------------------------------------------

def test_scram_verifier_matches_rfc():
    salt = b"0123456789abcdef"
    v = scram.verifier("pencil", salt=salt)
    assert scram.is_verifier(v)
    _, rest = v.split("$", 1)
    params, keys = rest.split("$")
    stored, server = keys.split(":")
    salted = hashlib.pbkdf2_hmac("sha256", b"pencil", salt, 4096)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    assert base64.b64decode(stored) == hashlib.sha256(client_key).digest()
    assert base64.b64decode(server) == hmac.new(salted, b"Server Key", "sha256").digest()
    assert params == "4096:" + base64.b64encode(salt).decode()


def test_scram_rejects_weak_or_other_formats():
    assert not scram.is_verifier("md5" + "0" * 32)
    assert not scram.is_verifier(scram.verifier("x", iterations=1000))
    assert not scram.is_verifier(None)
    p1, p2 = scram.new_password(), scram.new_password()
    assert p1 != p2 and len(p1) >= 43 and "'" not in p1 and "\\" not in p1
    assert len(scram.fingerprint(scram.verifier(p1))) == 12


# --- imza ------------------------------------------------------------------------------------------------------------

def _env(key, **kw):
    payload = {"agent_id": "a-grc", "job_id": "j1", "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
               "ops": [_server_op()]}
    payload.update(kw)
    return signing.sign(key, payload)


def test_sign_verify_roundtrip():
    key = signing.new_private_key()
    pub = signing.load_public(signing.public_pem(key))
    payload = signing.verify(pub, _env(key), agent_id="a-grc")
    assert payload["ops"][0]["server"] == "esm_evren_v1" and payload["v"] == 1
    assert signing.load_private(signing.private_pem(key))
    assert len(signing.key_fingerprint(key)) == 19


@pytest.mark.parametrize("mutate,fragment", [
    (lambda e: e["payload"]["ops"][0].update(host="attacker.example"), "imza"),
    (lambda e: e.update(signature=base64.b64encode(b"x" * 64).decode()), "imza"),
    (lambda e: e.update(signature="***"), "imza"),
    (lambda e: e.update(extra=1), "zarf"),
])
def test_verify_rejects_tampering(mutate, fragment):
    key = signing.new_private_key()
    env = _env(key)
    mutate(env)
    with pytest.raises(signing.SignatureError, match=fragment):
        signing.verify(key.public_key(), env, agent_id="a-grc")


def test_verify_rejects_wrong_agent_expired_and_other_key():
    key = signing.new_private_key()
    with pytest.raises(signing.SignatureError, match="başka bir ajana"):
        signing.verify(key.public_key(), _env(key), agent_id="a-evren")
    old = _env(key, expires_at=(datetime.now(UTC) - timedelta(seconds=1)).isoformat())
    with pytest.raises(signing.SignatureError, match="süresi"):
        signing.verify(key.public_key(), old, agent_id="a-grc")
    with pytest.raises(signing.SignatureError, match="imza"):
        signing.verify(signing.new_private_key().public_key(), _env(key), agent_id="a-grc")
    bad_time = _env(key, expires_at="yarın")
    with pytest.raises(signing.SignatureError, match="okunamadı"):
        signing.verify(key.public_key(), bad_time, agent_id="a-grc")
