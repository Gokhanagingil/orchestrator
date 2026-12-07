"""Ayarların dört gözle değiştirilmesi (ADR-0011): öneren karar veremez, gevşetmeyi yalnız güvenlik onaylayıcısı onaylar,
ayar öneriden sonra değiştiyse öneri uygulanmaz, her adım denetim izinde, veritabanı kısıtı da dört gözü korur."""
from __future__ import annotations

import pytest

import test_api as base
from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.services import governance, identity  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402

ADMIN2_PW = "Ikinci-Yonetici-Parola-2026!"
POLICY = {"producer_owner_always": True, "security_on_production": True, "security_on_personal": True,
          "consumer_owner_on_revoke": False, "distinct_approvers": False}


@pytest.fixture
def env(orc_db):
    base.seed(orc_db)
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        identity.create_user(conn, "kurulum", username="yonetici2", display_name="İkinci Yönetici", roles=["admin"],
                             password=ADMIN2_PW, must_change=False)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    yield {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url=base.BASE, allow_demo=True)}
    pool.close()


def clients(env):
    out = {}
    for user, pw in (("yonetici", base.ADMIN_PW), ("yonetici2", ADMIN2_PW), ("demo.onayci", base.DEMO_PW),
                     ("izleyici", base.VIEW_PW)):
        c = base.client(env)
        base.login(c, user, pw)
        out[user] = c
    return out


def test_tightening_needs_a_second_person_and_is_applied(env):
    c = clients(env)
    stricter = {**POLICY, "distinct_approvers": True}
    r = c["yonetici"].post("/api/settings/approval_policy/changes",
                           json={"value": stricter, "reason": "Altı göz: denetim bulgusu"})
    assert r.status_code == 201, r.text
    ch = r.json()
    assert ch["relaxes"] is False and ch["changes"] == [{"field": "distinct_approvers", "label": ch["changes"][0]["label"],
                                                         "old": False, "new": True, "unit": "", "relaxes": False}]
    assert ch["can_decide"] is False and ch["can_withdraw"] is True
    # Öneren karar veremez; izleyici öneremez ve karar veremez.
    assert c["yonetici"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).status_code == 403
    assert c["izleyici"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).status_code == 403
    assert c["izleyici"].post("/api/settings/approval_policy/changes",
                              json={"value": POLICY, "reason": "yetkisiz deneme"}).status_code == 403
    # Aynı ayar için ikinci açık öneri yok.
    assert c["yonetici"].post("/api/settings/approval_policy/changes",
                              json={"value": {**stricter, "consumer_owner_on_revoke": True},
                                    "reason": "İkinci öneri denemesi"}).status_code == 409
    # Başka yönetici onaylar (sıkılaştırma güvenlik onayı istemez); onay kutusunda görünür.
    inbox = c["yonetici2"].get("/api/inbox").json()
    assert [s["id"] for s in inbox["settings"]] == [ch["id"]]
    d = c["yonetici2"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).json()
    assert d["status"] == "applied"
    assert c["izleyici"].get("/api/policy").json()["policy"]["distinct_approvers"] is True
    assert c["yonetici2"].get("/api/inbox").json()["settings"] == []


def test_relaxing_needs_security_approver(env):
    c = clients(env)
    looser = {**POLICY, "security_on_personal": False}
    ch = c["yonetici"].post("/api/settings/approval_policy/changes",
                            json={"value": looser, "reason": "Deneme ortamı için gevşetme"}).json()
    assert ch["relaxes"] is True and "Güvenlik" in ch["needs"]
    r = c["yonetici2"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"})
    assert r.status_code == 403 and "güvenlik onaylayıcısı" in r.json()["error"]["message"]
    assert c["yonetici2"].get("/api/inbox").json()["settings"] == []          # yetkisiz kişinin kutusuna düşmez
    assert c["demo.onayci"].post(f"/api/settings/changes/{ch['id']}/decision",
                                 json={"verdict": "reject", "note": ""}).status_code == 422      # ret gerekçe ister
    d = c["demo.onayci"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).json()
    assert d["status"] == "applied" and d["decided_by"] == "demo.onayci"
    assert c["yonetici"].get("/api/policy").json()["policy"]["security_on_personal"] is False
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        ev = conn.execute("SELECT detail FROM orc.audit_event WHERE action = 'setting_change_applied'").fetchone()
    assert ev["detail"]["demo"] is True and ev["detail"]["changes"][0]["relaxes"] is True


def test_thresholds_validation_stale_and_withdraw(env):
    c = clients(env)
    s = c["izleyici"].get("/api/settings").json()
    assert {i["key"] for i in s["settings"]} == {"approval_policy", "insights", "agent_token", "agent_mtls"}
    assert s["can_propose"] is False
    insights = next(i for i in s["settings"] if i["key"] == "insights")["value"]
    for bad in ({**insights, "credential_max_age_days": 5}, {**insights, "bilinmeyen": 1},
                {k: v for k, v in insights.items() if k != "agent_offline_minutes"}, insights):
        r = c["yonetici"].post("/api/settings/insights/changes", json={"value": bad, "reason": "Geçersiz değer denemesi"})
        assert r.status_code == 422, bad
    assert c["yonetici"].post("/api/settings/yok/changes",
                              json={"value": {}, "reason": "Olmayan ayar denemesi"}).status_code == 404
    # Eşik küçülür (sıkılaştırma) ama onaydan önce ayar başka yoldan değişir: öneri eskir, uygulanmaz.
    ch = c["yonetici"].post("/api/settings/insights/changes",
                            json={"value": {**insights, "credential_max_age_days": 90},
                                  "reason": "Parola 90 günde yenilensin"}).json()
    assert ch["relaxes"] is False
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES ('insights', %s, 'elle')",
                     (psycopg.types.json.Jsonb({**insights, "agent_offline_minutes": 30}),))
    d = c["yonetici2"].post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).json()
    assert d["status"] == "stale"
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        assert governance.current(conn, "insights")["credential_max_age_days"] == 180
    # Belirteç süresini uzatmak gevşetmedir; öneren geri çekebilir, başkası çekemez.
    ch = c["yonetici"].post("/api/settings/agent_token/changes",
                            json={"value": {"lifetime_days": 180}, "reason": "Bakım penceresi seyrek"}).json()
    assert ch["relaxes"] is True
    assert c["yonetici2"].post(f"/api/settings/changes/{ch['id']}/withdraw").status_code == 403
    assert c["yonetici"].post(f"/api/settings/changes/{ch['id']}/withdraw").json()["status"] == "withdrawn"
    assert c["yonetici"].post(f"/api/settings/changes/{ch['id']}/withdraw").status_code == 409
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        actions = [r["action"] for r in conn.execute(
            "SELECT action FROM orc.audit_event WHERE object_type = 'setting' ORDER BY id")]
    assert actions == ["setting_change_proposed", "setting_change_stale", "setting_change_proposed",
                       "setting_change_withdrawn"]


def test_database_enforces_four_eyes(env):
    c = clients(env)
    ch = c["yonetici"].post("/api/settings/agent_token/changes",
                            json={"value": {"lifetime_days": 30}, "reason": "Daha kısa belirteç ömrü"}).json()
    with psycopg.connect(env["url"]) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE orc.setting_change SET status = 'applied', decided_by = proposed_by, decided_at = now() "
                     "WHERE id = %s", (ch["id"],))
