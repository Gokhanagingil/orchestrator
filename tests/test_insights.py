"""Öneri motoru, etki analizi ve katılım analizi (API + PostgreSQL). Gerçek ajanlı sağlık/sapma senaryosu test_e2e'de."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

import test_api as base
from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.services import catalog  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402


@pytest.fixture
def env(orc_db):
    base.seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    yield {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url=base.BASE, allow_demo=True)}
    pool.close()


def admin_and_demo(env):
    admin, demo = base.client(env), base.client(env)
    base.login(admin, "yonetici", base.ADMIN_PW)
    base.login(demo, "demo.onayci", base.DEMO_PW)
    return admin, demo


def active_subscription(env, admin, demo) -> tuple[int, int]:
    """Onaylı talep; ajan uygulamış gibi etkin bağlantı (ajanlı gerçek akış test_e2e'de). (abonelik, sözleşme)"""
    rid = admin.post("/api/requests", json={"kind": "create", "spec": base.SPEC}).json()["id"]
    assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve"}).json()["status"] == "approved"
    detail = admin.get(f"/api/requests/{rid}").json()
    with psycopg.connect(env["url"]) as conn:
        conn.execute("UPDATE orc.change_request SET status = 'done' WHERE id = %s", (rid,))
        conn.execute("UPDATE orc.subscription SET status = 'active', applied_spec = spec, health = 'ok', "
                     "credential_rotated_at = now(), created_at = now() - interval '1 minute' WHERE id = %s",
                     (detail["subscription_id"],))
        contract = conn.execute("SELECT contract_id FROM orc.subscription WHERE id = %s",
                                (detail["subscription_id"],)).fetchone()[0]
    return detail["subscription_id"], contract


def ingest(env, cols=(), drop=()):
    """Evren üretim örneğine yeni katalog görüntüsü (sütun ekleme/kaldırma)."""
    snap = base.snapshot(extra_cols=cols)
    for share in snap["shares"]:
        for o in share["objects"]:
            o["columns"] = [c for c in o["columns"] if f"{o['name']}.{c['name']}" not in drop]
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        catalog.ingest_snapshot(conn, "ajan", catalog.find_instance(conn, "evren", "uretim")["id"], snap)


def kinds(client, **params) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in client.get("/api/suggestions", params=params).json()["items"]:
        out.setdefault(s["kind"], []).append(s)
    return out


def test_overview_counts_and_platform_suggestions(env):
    admin, demo = admin_and_demo(env)
    o = admin.get("/api/overview").json()
    assert o["apps"] == 3 and o["contracts"] == 2 and o["open_requests"] == 0 and o["inbox"] == 0
    found = kinds(admin)
    assert found["demo_account"][0]["severity"] == "info"           # geliştirmede bilgi; üretimde uyarı
    assert {"no_agent", "agent_offline"} & set(found) == set()      # bağlantısı olmayan örnek için ajan istenmez
    rid = admin.post("/api/requests", json={"kind": "create", "spec": base.SPEC}).json()["id"]
    assert demo.get("/api/overview").json()["inbox"] == 1
    demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve"})
    found = kinds(admin)
    assert found["waiting_agent"][0]["title"] == f"T-{rid} onaylandı, ajan bekleniyor"
    titles = {s["title"] for s in found["no_agent"]}
    assert any("Evren CMDB" in t and "Üretim" in t for t in titles) and any("GRC" in t for t in titles)


def test_dismiss_needs_reason_stays_dismissed_and_is_audited(env):
    admin, _ = admin_and_demo(env)
    viewer = base.client(env)
    base.login(viewer, "izleyici", base.VIEW_PW)
    sid = kinds(admin)["demo_account"][0]["id"]
    short = admin.post(f"/api/suggestions/{sid}/decision", json={"verdict": "dismissed", "note": "yok"})
    assert short.status_code == 422
    assert viewer.post(f"/api/suggestions/{sid}/decision",
                       json={"verdict": "dismissed", "note": "gerekçe yazıldı"}).status_code == 403
    ok = admin.post(f"/api/suggestions/{sid}/decision", json={"verdict": "dismissed", "note": "Demo ortamı, bilerek açık"})
    assert ok.status_code == 200
    assert "demo_account" not in kinds(admin)                        # yenilemede geri gelmez
    dismissed = kinds(admin, status="dismissed")["demo_account"][0]
    assert dismissed["decided_by"] == "yonetici" and dismissed["decision_note"] == "Demo ortamı, bilerek açık"
    audit = admin.get("/api/audit", params={"object_type": "suggestion"}).json()["items"]
    assert audit[0]["action"] == "suggestion_dismissed"
    assert admin.post("/api/suggestions/999999/decision", json={"verdict": "accepted", "note": ""}).status_code == 404
    bad = admin.post(f"/api/suggestions/{sid}/decision", json={"verdict": "sil", "note": "gerekçe yazıldı"})
    assert bad.status_code == 422


def test_new_and_removed_columns_drive_suggestions_and_impact(env):
    admin, demo = admin_and_demo(env)
    sub_id, contract_id = active_subscription(env, admin, demo)

    # Üretici kullandığımız görünüme sütun ekledi: tek adımda eklenebilir öneri (aksiyon: değişiklik talebi).
    ingest(env, cols=[("location", "text"), ("owner_email", "text")])
    new = kinds(admin)["new_columns"][0]
    assert new["subscription_id"] == sub_id and new["severity"] == "info"
    assert new["action"] == {"type": "modify", "add": {"ci": ["location", "owner_email"]}}
    assert "Üretim" in new["title"] and "owner_email kişisel veri" in new["body"]

    # Kullanılan sütun kaldırıldı: kırıcı değişiklik, kritik.
    ingest(env, drop={"ci.retired"})
    broken = kinds(admin)["breaking_change"][0]
    assert broken["severity"] == "critical" and broken["subscription_id"] == sub_id and "retired" in broken["body"]
    assert admin.get("/api/overview").json()["suggestions"]["critical"] >= 1
    ingest(env)                                                      # geri geldi → öneri kendiliğinden çözülür
    assert "breaking_change" not in kinds(admin)
    assert kinds(admin, status="resolved")["breaking_change"][0]["id"] == broken["id"]

    # Etki analizi: kim kullanıyor, kaldırırsam ne olur.
    usage = admin.get(f"/api/contracts/{contract_id}/usage").json()["usage"]
    assert [u["subscription_id"] for u in usage["ci"]["name"]] == [sub_id]
    hit = admin.get(f"/api/contracts/{contract_id}/impact", params={"object": "ci", "column": "name"}).json()
    assert hit["breaking"] and hit["affected"][0]["consumer"] == "grc" and "GRC Platformu (Üretim)" in hit["steps"][0]
    assert "share_v2" in hit["steps"][2]
    free = admin.get(f"/api/contracts/{contract_id}/impact", params={"object": "ci", "column": "ip_address"}).json()
    assert free["affected"] == [] and not free["breaking"]
    assert admin.get(f"/api/contracts/{contract_id}/impact",
                     params={"object": "ci;drop", "column": "x"}).status_code == 422


def test_credential_age_and_health_suggestions(env):
    admin, demo = admin_and_demo(env)
    sub_id, _ = active_subscription(env, admin, demo)
    with psycopg.connect(env["url"]) as conn:
        conn.execute("UPDATE orc.subscription SET credential_rotated_at = %s, health = 'down', health_detail = %s "
                     "WHERE id = %s", (datetime.now(UTC) - timedelta(days=200),
                                       json.dumps({"code": "auth", "label": "Kimlik doğrulama başarısız"}), sub_id))
    found = kinds(admin)
    assert "200 gündür" in found["credential_age"][0]["title"] and found["credential_age"][0]["action"]["type"] == "rotate"
    assert found["health"][0]["severity"] == "critical" and "Kimlik doğrulama" in found["health"][0]["body"]
    assert admin.get("/api/overview").json()["subscriptions"]["problem"] == 1
    h = admin.get(f"/api/subscriptions/{sub_id}/health").json()
    assert h["health"] == "down" and h["detail"]["code"] == "auth"
    # Ajan katalog göndermediyse sapma "bilinmiyor" (bilgi); yanlış alarm yok.
    assert [d["code"] for d in h["drift"]] == ["no_snapshot"] and h["drift"][0]["severity"] == "info"
    assert admin.get("/api/subscriptions/999999/health").status_code == 404


def test_health_ingest_maps_probe_to_subscription(env):
    admin, demo = admin_and_demo(env)
    sub_id, _ = active_subscription(env, admin, demo)
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        grc = catalog.find_instance(conn, "grc", "uretim")
        snap = {"v": 1, "taken_at": "2026-12-06T10:00:00+00:00", "health": [
            {"server": "esm_evren_v1", "schema": "evren", "ok": False, "error_code": "permission",
             "message": "yetki yok"},
            {"server": "baska_sunucu", "schema": "x", "ok": True},            # yönetilmeyen: yok sayılır
            "bozuk"]}
        summary = catalog.ingest_snapshot(conn, "ajan:grc", grc["id"], snap)
    assert summary["health"] == 1
    h = admin.get(f"/api/subscriptions/{sub_id}/health").json()
    assert h["health"] == "down" and h["probes"][0]["error_class"] == "permission" and h["probes"][0]["ok"] is False
    audit = admin.get("/api/audit", params={"object_type": "subscription"}).json()["items"]
    assert any(a["action"] == "health_changed" and "ok → down" in a["summary"] for a in audit)


GOOD = {"key": "ppm", "name": "PPM", "roles": ["consumer"], "pg_version": 16, "app_role_superuser": False,
        "reader_roles": ["ppm_app"], "wants": ["evren", "grc"], "network_ok": True, "tls": "verify-full"}


def test_onboarding_analysis_blockers_artifacts_and_save(env):
    admin, _ = admin_and_demo(env)
    viewer = base.client(env)
    base.login(viewer, "izleyici", base.VIEW_PW)

    weak = admin.post("/api/onboarding/analyze", json={**GOOD, "pg_version": 14, "app_role_superuser": True,
                                                        "tls": "require"}).json()
    status = {i["id"]: i["status"] for i in weak["items"]}
    assert status["pg_version"] == "blocker" and status["app_role"] == "blocker" and status["tls"] == "todo"
    assert weak["blockers"] == 2 and weak["recommendations"][0].startswith("Önce 2 engeli")
    assert all(i["owner"] for i in weak["items"])                # her maddenin "kimin işi" yanıtı var

    good = admin.post("/api/onboarding/analyze", json=GOOD).json()
    assert good["blockers"] == 0 and good["readiness"] > weak["readiness"]
    art = good["artifacts"]
    assert "CREATE EXTENSION IF NOT EXISTS postgres_fdw" in art["consumer_sql"] and "NOSUPERUSER" in art["consumer_sql"]
    assert '"ppm_app"' in art["consumer_sql"] or "ppm_app" in art["consumer_sql"]
    assert "app: ppm" in art["agent_yaml"] and "token_file" in art["agent_yaml"] and art["producer_sql"] == ""
    assert {f["port"] for f in art["firewall"]} == {"443/TLS", "5432/TLS"}
    assert any(i["id"] == "net_evren" for i in good["items"])

    producer = admin.post("/api/onboarding/analyze", json={**GOOD, "roles": ["producer"], "share_schemas": ["ppm_share_v1"]})
    art = producer.json()["artifacts"]
    assert "ppm_share_v1" in art["producer_sql"] and art["pg_hba"][0].startswith("hostssl ppm +esm_share_login")

    for bad in ({**GOOD, "reader_roles": ["x; DROP ROLE y"]}, {**GOOD, "reader_roles": ["postgres"]},
                {**GOOD, "roles": ["producer"], "share_schemas": ["ppm_share"]}, {**GOOD, "key": "PPM!"},
                {**GOOD, "envs": ["Üretim ortamı"]}, {**GOOD, "pg_version": 99}, {**GOOD, "extra": 1}):
        assert admin.post("/api/onboarding/analyze", json=bad).status_code == 422, bad

    assert viewer.post("/api/onboarding", json=GOOD).status_code == 403
    saved = admin.post("/api/onboarding", json=GOOD)
    assert saved.status_code == 201
    oid = saved.json()["id"]
    assert admin.get("/api/onboarding").json()["items"][0]["id"] == oid
    got = admin.get(f"/api/onboarding/{oid}").json()
    assert got["answers"]["key"] == "ppm" and got["report"]["title"] == "PPM katılım analizi"
    assert admin.get("/api/onboarding/999999").status_code == 404
    audit = admin.get("/api/audit", params={"object_type": "onboarding"}).json()["items"]
    assert audit[0]["action"] == "onboarding_saved"


def test_onboarding_uses_agent_snapshot_when_app_exists(env):
    admin, _ = admin_and_demo(env)
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        inst = catalog.find_instance(conn, "grc", "uretim")
        catalog.ingest_snapshot(conn, "ajan:grc", inst["id"], {
            "v": 1, "taken_at": "2026-12-06T10:00:00+00:00", "server_version": "15.4", "database": "tedarik",
            "agent_role": {"name": "esm_agent", "superuser": True, "createrole": False, "bypassrls": False},
            "fdw": {"installed": True, "servers": [], "mappings": [], "foreign_tables": [], "managed_schemas": []}})
    r = admin.post("/api/onboarding/analyze", json={**GOOD, "key": "grc", "name": "GRC"}).json()
    assert r["auto"]["env"] == "uretim"
    status = {i["id"]: i["status"] for i in r["items"]}
    assert status["auto_pg"] == "blocker" and status["owners"] == "ok"
    assert status["auto_agent_role"] == "blocker"                    # ajan süper kullanıcıyla bağlanıyor
