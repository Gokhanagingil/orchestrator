"""Sözleşme sürüm geçişi (ADR-0018): sürüm başına giriş rolü, sütun eşlemesi, taslak, aşama, kapanış önemi; PostgreSQL
ile kapanış tarihi kuralları, geçiş görünümleri, öneri ve bildirim. Gerçek postgres_fdw ile yan yana geçiş:
``tests/test_e2e.py::test_contract_version_migration_side_by_side``."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import requires_pg
from esm_orchestrator.core import names, ops, plan, scram
from esm_orchestrator.core.model import Column, Contract, SharedObject
from esm_orchestrator.services import migration
from fixtures import EVREN, EVREN_CONTRACT, GRC, grc_sub
from test_plan import GRC_CONTRACT, ITSM, _all_ops_valid, itsm_sub

OWNER_PW = "Evren-Sahibi-Parola-2026!"

GRC_V2 = Contract("grc", "uretim", "grc_share_v2", 2, (
    SharedObject("risk", "view", "Riskler", (Column("id", "uuid", "", "internal", 1),
                                             Column("title", "text", "", "internal", 2),
                                             Column("score", "numeric", "", "internal", 3),        # tip değişti
                                             Column("owner_name", "text", "", "personal", 4),      # yeni (ad değişti)
                                             Column("secret_note", "text", "", "restricted", 5))),
    SharedObject("control", "view", "Kontroller", (Column("id", "uuid", "", "internal", 1),)),
))


# --- plan: sürüm başına rol ---------------------------------------------------------------------------------------------

def test_names_are_versioned_but_v1_is_unchanged():
    assert names.versioned("grc") == "grc" and names.versioned("grc", 1) == "grc"
    assert names.versioned("grc", 2) == "grc_v2"
    assert names.producer_role("itsm", version=2) == "esm_share_itsm_v2"
    assert names.producer_role("grc", "evren_share_", 3) == "evren_share_grc_v3"


def test_v2_plan_uses_its_own_role_and_v1_revoke_does_not_touch_it():
    v2 = itsm_sub(schema="grc_share_v2", version=2, local_schema="grc_v2", selection={"risk": ["id", "title"]})
    p = plan.build("create", v2, GRC_V2, ITSM, GRC)
    role, grant = p.phases[1].ops
    assert role["role"] == grant["role"] == "esm_share_itsm_v2" and grant["schema"] == "grc_share_v2"
    cred = p.phases[0].ops[1]
    assert cred["server"] == "esm_grc_v2" and cred["remote_user"] == "esm_share_itsm_v2"
    _all_ops_valid(p, scram.verifier("x"))
    old = plan.build("revoke", itsm_sub(), GRC_CONTRACT, ITSM, GRC)
    assert old.phases[0].ops[0]["role"] == "esm_share_itsm"                  # yalnız v1 rolü kapanır
    assert {o.get("server") for o in old.phases[1].ops if o.get("server")} == {"esm_grc_v1"}
    rot = plan.build("rotate", v2, GRC_V2, ITSM, GRC)
    assert rot.phases[1].ops[0]["role"] == "esm_share_itsm_v2"               # v2 parolası v1'i bozmaz


def test_evren_v2_consumer_entry_is_separate():
    ev2 = Contract("evren", "uretim", "share_v2", 2, EVREN_CONTRACT.objects)
    sub = grc_sub(schema="share_v2", version=2, local_schema="evren_v2")
    p = plan.build("create", sub, ev2, GRC, EVREN)
    op = p.phases[1].ops[0]
    assert op["op"] == "evren_consumer" and op["name"] == "grc_v2" and op["schema"] == "share_v2"
    assert p.phases[0].ops[1]["remote_user"] == "evren_share_grc_v2"
    _all_ops_valid(p, scram.verifier("x"))
    v1 = plan.build("create", grc_sub(), EVREN_CONTRACT, GRC, EVREN).phases[1].ops[0]
    assert v1["name"] == "grc" and "schema" not in v1                       # v1 kaydı eskisiyle bire bir aynı
    rv = plan.build("revoke", sub, ev2, GRC, EVREN)
    assert rv.phases[0].ops == [{"op": "evren_consumer_remove", "name": "grc_v2"}]
    assert ops.validate({**op, "schema": "Share v2"})                         # şema adı da doğrulanır


def test_agent_cli_prints_grants_for_a_new_share_schema(capsys):
    from esm_agent import cli
    assert cli.main(["bootstrap-sql", "share-schema", "--share-schema", "grc_share_v2", "--agent-role", "ag_grc",
                     "--schema-owner", "tedarik"]) == 0
    out = capsys.readouterr().out
    assert "GRANT USAGE ON SCHEMA grc_share_v2 TO ag_grc WITH GRANT OPTION;" in out
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE tedarik IN SCHEMA grc_share_v2" in out and "CREATE ROLE" not in out
    assert cli.main(["bootstrap-sql", "share-schema", "--share-schema", "public"]) == 2     # sürüm eki zorunlu
    assert cli.main(["bootstrap-sql", "producer"]) == 2                                      # veritabanı adı zorunlu


# --- eşleme ve taslak ---------------------------------------------------------------------------------------------------

def test_column_map_marks_removed_changed_restricted_and_added():
    old = Contract("grc", "uretim", "grc_share_v1", 1, (
        SharedObject("risk", "view", "", (Column("id", "uuid", "", "internal", 1), Column("title", "text", "", "internal", 2),
                                          Column("owner_email", "text", "", "personal", 3),
                                          Column("score", "integer", "", "internal", 4),
                                          Column("secret_note", "text", "", "internal", 5))),
        SharedObject("legacy", "view", "", (Column("x", "text", "", "internal", 1),)),
    ))
    m = migration.column_map(old, GRC_V2, {"risk": ["score", "id", "title", "owner_email", "secret_note"],
                                           "legacy": ["x"]})
    status = {(c["object"], c["column"]): c["status"] for c in m["columns"]}
    assert status == {("risk", "score"): "type_changed", ("risk", "id"): "same", ("risk", "title"): "same",
                      ("risk", "owner_email"): "missing", ("risk", "secret_note"): "restricted",
                      ("legacy", "x"): "object_missing"}
    assert m["carried"] == {"risk": ["id", "title", "score"]}                 # yeni sözleşmenin sırasıyla
    assert m["added"] == [{"object": "risk", "column": "owner_name", "type": "text", "classification": "personal"}]
    assert m["new_objects"] == ["control"]
    assert m["counts"] == {"type_changed": 1, "same": 2, "missing": 1, "restricted": 1, "object_missing": 1,
                           "became_personal": 0}
    raised = migration.column_map(GRC_CONTRACT, Contract("grc", "uretim", "grc_share_v2", 2, (
        SharedObject("risk", "view", "", (Column("title", "text", "", "personal", 1),)),)), {"risk": ["title"]})
    assert raised["columns"][0]["became_personal"] and raised["carried"] == {"risk": ["title"]}


def test_draft_and_local_schema():
    assert migration.next_local_schema("grc", 2) == "grc_v2"
    assert migration.next_local_schema("grc_v2", 3) == "grc_v3"
    assert migration.next_local_schema("a" * 63, 12) == "a" * 59 + "_v12"
    assert names.is_ident(migration.next_local_schema("a" * 63, 999))
    spec = {"consumer": "itsm", "producer": "grc", "env": "uretim", "schema": "grc_share_v1", "local_schema": "grc",
            "selection": {"risk": ["id"]}, "reader_roles": ["itsm_app"], "purpose": "Olay ekranı", "auth": "scram",
            "connection_limit": 5, "scope": {}, "unknown": "x"}
    d = migration.draft_spec(spec, {"schema_name": "grc_share_v2", "version": 2}, {"risk": ["id", "title"]})
    assert d["schema"] == "grc_share_v2" and d["local_schema"] == "grc_v2" and d["selection"] == {"risk": ["id", "title"]}
    assert d["purpose"] == "Olay ekranı" and d["connection_limit"] == 5 and "unknown" not in d
    assert spec["schema"] == "grc_share_v1"                                   # girdi değişmez


def test_stage_and_urgency():
    assert migration.stage("active", None) == "not_started"
    assert migration.stage("active", {"status": "failed", "request_id": None}) == "not_started"
    assert migration.stage("active", {"status": "pending", "request_id": 5}) == "requested"
    assert migration.stage("broken", {"status": "active", "request_id": None}) == "parallel"
    assert migration.stage("revoked", {"status": "active", "request_id": None}) == "done"
    d = date(2027, 1, 1)
    assert migration.urgency(None, d) == ("info", None)
    assert migration.urgency(d + timedelta(days=61), d) == ("info", 61)
    assert migration.urgency(d + timedelta(days=60), d) == ("warning", 60)
    assert migration.urgency(d + timedelta(days=14), d) == ("critical", 14)
    assert migration.urgency(d - timedelta(days=3), d) == ("critical", -3)


def test_looks_moved_needs_new_reads_and_a_quiet_week_on_the_old():
    seen = lambda days: {"state": "seen", "days": days}  # noqa: E731
    quiet = lambda days: {"state": "not_seen", "observed_days": days}  # noqa: E731
    assert migration.looks_moved(seen(9), seen(0)) is True
    assert migration.looks_moved(quiet(8), seen(1)) is True
    assert migration.looks_moved(seen(3), seen(0)) is False            # eskisi hâlâ yakın zamanda okunuyor
    assert migration.looks_moved(quiet(2), seen(0)) is False           # gözlem çok kısa
    assert migration.looks_moved(seen(9), seen(10)) is False           # yenisi eskisinden de eski
    assert migration.looks_moved(seen(30), {"state": "not_seen", "observed_days": 30}) is False
    assert migration.looks_moved({"state": "hidden"}, seen(0)) is False  # ölçülmeyen eski için bir şey denmez
    assert migration.looks_moved(seen(30), None) is False


# --- PostgreSQL ile: kapanış tarihi, görünümler, öneri, bildirim ---------------------------------------------------------

@requires_pg
def test_deprecation_rules_views_suggestions_and_notifications(orc_db):
    psycopg = pytest.importorskip("psycopg")
    from psycopg.rows import dict_row

    from esm_orchestrator.config import Settings
    from esm_orchestrator.services import catalog, identity, insights, notify
    from esm_orchestrator.store.db import make_pool
    from test_api import ADMIN_PW, DEMO_PW, SPEC, VIEW_PW, client, login, seed

    seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    env = {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url="https://orc.test", allow_demo=True)}
    try:
        admin, demo, viewer = client(env), client(env), client(env)
        login(admin, "yonetici", ADMIN_PW)
        login(demo, "demo.onayci", DEMO_PW)
        login(viewer, "izleyici", VIEW_PW)
        spec = dict(SPEC, selection={"ci": ["sys_id", "name", "owned_by_name"], "ci_support": ["sys_id", "state"]})
        rid = admin.post("/api/requests", json={"kind": "create", "spec": spec}).json()["id"]
        assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"}).status_code == 200
        sub_id = admin.get(f"/api/requests/{rid}").json()["subscription_id"]
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:          # ajan uygulamış gibi (gerçek akış: e2e)
            conn.execute("UPDATE orc.change_request SET status = 'done', finished_at = now() WHERE id = %s", (rid,))
            conn.execute("UPDATE orc.subscription SET status = 'active', applied_spec = spec, health = 'ok' WHERE id = %s",
                         (sub_id,))
            v1 = conn.execute("SELECT c.* FROM orc.contract c JOIN orc.subscription s ON s.contract_id = c.id "
                              "WHERE s.id = %s", (sub_id,)).fetchone()
        v1_id = v1["id"]

        # Yeni sürüm yokken: geçiş yok, kapanış tarihi verilemez.
        assert admin.get(f"/api/subscriptions/{sub_id}").json()["migration"] is None
        r = admin.get(f"/api/subscriptions/{sub_id}/migration")
        assert r.status_code == 404 and r.json()["error"]["code"] == "no_successor"
        far = (date.today() + timedelta(days=120)).isoformat()
        r = demo.put(f"/api/contracts/{v1_id}/deprecation", json={"until": far})
        assert r.status_code == 422 and "yeni sürüm" in r.json()["error"]["message"]
        assert admin.get(f"/api/contracts/{v1_id}/migration").json()["next_schema"] == "share_v2"

        # Üretici share_v2 yayımlar: owned_by_name kalkar, state'in tipi değişir, yeni sütun gelir.
        content = v1["content"]
        ci = next(o for o in content["objects"] if o["name"] == "ci")
        ci["columns"] = [c for c in ci["columns"] if c["name"] != "owned_by_name"] + [
            {"name": "owner_ref", "type": "text", "description": "", "position": 99, "classification": "internal",
             "class_source": "guess", "class_reason": ""}]
        sup = next(o for o in content["objects"] if o["name"] == "ci_support")
        for c in sup["columns"]:
            if c["name"] == "state":
                c["type"] = "integer"
        with psycopg.connect(orc_db) as conn:
            import json
            v2_id = conn.execute("INSERT INTO orc.contract (instance_id, schema_name, version, content) VALUES "
                                 "(%s, 'share_v2', 2, %s) RETURNING id",
                                 (v1["instance_id"], json.dumps(content))).fetchone()[0]

        m = admin.get(f"/api/subscriptions/{sub_id}/migration").json()
        assert m["to"]["schema"] == "share_v2" and m["stage"] == "not_started"
        st = {(c["object"], c["column"]): c["status"] for c in m["columns"]}
        assert st[("ci", "owned_by_name")] == "missing" and st[("ci_support", "state")] == "type_changed"
        assert m["draft"]["schema"] == "share_v2" and m["draft"]["local_schema"] == "evren_v2"
        assert m["draft"]["selection"] == {"ci": ["sys_id", "name"], "ci_support": ["sys_id", "state"]}
        assert m["draft"]["purpose"] == SPEC["purpose"] and m["added"][0]["column"] == "owner_ref"
        assert any("owned_by_name" in n for n in m["notes"]) and any("Tipi değişen" in n for n in m["notes"])
        ov = viewer.get(f"/api/contracts/{v1_id}/migration").json()                    # okuma herkese açık
        assert ov["successor"]["id"] == v2_id and ov["subscriptions"][0]["stage"] == "not_started"
        assert ov["can_set_deadline"] is False and ov["subscriptions"][0]["counts"]["missing"] == 1
        # Son okuma (ADR-0020): ölçüm yokken "bilinmiyor"; yan yana aşama yokken yeni bağlantınınki istenmez.
        assert ov["subscriptions"][0]["usage"] == {"state": "unknown"}
        assert ov["subscriptions"][0]["successor_usage"] is None and ov["subscriptions"][0]["looks_moved"] is False
        assert any(ch["breaking"] and ch["column"] == "owned_by_name" for ch in ov["changes"])
        assert admin.get(f"/api/contracts/{v2_id}/migration").json()["predecessors"][0]["live"] == 1

        # Öneri: tarih yokken bilgi düzeyinde, geçişi başlatma eylemiyle.
        def migration_suggestions():
            with psycopg.connect(orc_db, row_factory=dict_row) as conn:
                insights.refresh(conn)
                return conn.execute("SELECT * FROM orc.suggestion WHERE kind = 'contract_migration' AND status = 'open'"
                                    ).fetchall()
        sug = migration_suggestions()
        assert len(sug) == 1 and sug[0]["severity"] == "info" and sug[0]["action"] == {"type": "migrate"}
        assert sug[0]["app"] == "grc" and "share_v2" in sug[0]["title"]

        # Kapanış tarihi kuralları: üretici sahibi en az 90 gün; daha erkeni yalnız güvenlik onaylayıcısı, gerekçeyle.
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            identity.create_user(conn, "kurulum", username="evren.sahibi", display_name="Evren Sahibi", roles=["viewer"],
                                 owns=["evren"], password=OWNER_PW, must_change=False)
        owner = client(env)
        login(owner, "evren.sahibi", OWNER_PW)
        soon = (date.today() + timedelta(days=30)).isoformat()
        assert viewer.put(f"/api/contracts/{v1_id}/deprecation", json={"until": far}).status_code == 403
        r = admin.put(f"/api/contracts/{v1_id}/deprecation", json={"until": far})   # yönetici üretici sahibi değil
        assert r.status_code == 403
        no_csrf = client(env)
        login(no_csrf, "evren.sahibi", OWNER_PW)
        no_csrf.headers.pop("X-CSRF-Token")
        assert no_csrf.put(f"/api/contracts/{v1_id}/deprecation", json={"until": far}).status_code == 403
        past = (date.today() - timedelta(days=1)).isoformat()
        assert owner.put(f"/api/contracts/{v1_id}/deprecation", json={"until": past}).status_code == 422
        r = owner.put(f"/api/contracts/{v1_id}/deprecation", json={"until": soon, "note": "Acil kapatıyoruz lütfen"})
        assert r.status_code == 422 and "en erken" in r.json()["error"]["message"]
        r = owner.put(f"/api/contracts/{v1_id}/deprecation", json={"until": far, "note": "v2 özet görünümü ekler"})
        assert r.status_code == 200, r.text
        assert migration_suggestions()[0]["severity"] == "info"                      # 120 gün: hâlâ bilgi
        r = demo.put(f"/api/contracts/{v1_id}/deprecation", json={"until": soon, "note": "kısa"})
        assert r.status_code == 422 and "gerekçe" in r.json()["error"]["message"]
        r = demo.put(f"/api/contracts/{v1_id}/deprecation",
                     json={"until": soon, "note": "Kritik açık: v1 görünümü yetkisiz satır gösteriyor"})
        assert r.status_code == 200, r.text
        sug = migration_suggestions()
        assert len(sug) == 1 and sug[0]["severity"] == "warning" and "30 gün" in sug[0]["body"]
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            _people, team = notify.derive(conn)
        assert any(i.kind == "suggestion" and "Sürüm geçişi" in i.title for i in team.values())
        listed = {c["id"]: c for c in admin.get("/api/contracts").json()["items"]}
        assert listed[v1_id]["deprecation_date"] == soon and listed[v2_id]["deprecation_date"] is None
        brief = admin.get(f"/api/subscriptions/{sub_id}").json()["migration"]
        assert brief["deadline"]["date"] == soon and brief["deadline"]["severity"] == "warning"
        assert admin.put(f"/api/contracts/{v1_id}/deprecation", json={"until": "2030-02-30"}).status_code == 422
        too_far = (date.today() + timedelta(days=800)).isoformat()
        assert demo.put(f"/api/contracts/{v1_id}/deprecation", json={"until": too_far}).status_code == 422

        # Geri alma ve denetim izi; deprecated durum katalog alımında korunur (catalog.ingest_snapshot).
        assert demo.put(f"/api/contracts/{v1_id}/deprecation", json={"until": None}).status_code == 200
        assert demo.put(f"/api/contracts/{v1_id}/deprecation", json={"until": None}).status_code == 422
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            row = conn.execute("SELECT status, deprecation_date FROM orc.contract WHERE id = %s", (v1_id,)).fetchone()
            ev = conn.execute("SELECT action, detail FROM orc.audit_event WHERE object_type = 'contract' AND "
                              "action LIKE 'contract_%%deprecated' ORDER BY id").fetchall()
            assert catalog.get_contract(conn, v2_id)["status"] == "published"
        assert row == {"status": "published", "deprecation_date": None}
        assert [e["action"] for e in ev] == ["contract_deprecated", "contract_deprecated", "contract_undeprecated"]
        assert ev[0]["detail"]["early"] is False and ev[1]["detail"]["early"] is True
        assert ev[1]["detail"]["previous"] == far and ev[1]["detail"]["successor"] == "share_v2"

        # Taslakla "yeni bağlantı" talebi doğrulamadan geçer; aşama "talep açık" olur, öneri susar.
        draft = m["draft"]
        p = admin.post("/api/requests/preview", json={"kind": "create", "spec": draft}).json()
        assert [i for i in p["issues"] if i["severity"] == "error"] == [], p["issues"]
        r = admin.post("/api/requests", json={"kind": "create", "spec": draft, "justification": "Sürüm geçişi"})
        assert r.status_code == 201, r.text
        assert admin.get(f"/api/subscriptions/{sub_id}/migration").json()["stage"] == "requested"
        assert migration_suggestions() == []
    finally:
        pool.close()
