"""API testleri (PostgreSQL): oturum, CSRF, kilit, parola değişimi, yetki, katalog, dört gözlü talep akışı, denetim izi."""
from __future__ import annotations

import json
import os
import stat

import pytest

from conftest import requires_pg
from fixtures import EVREN_CONTRACT

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from fastapi.testclient import TestClient  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.api.app import create_app  # noqa: E402
from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.services import catalog, identity  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402

BASE = "https://orc.test"
ADMIN_PW = "Kurum-Paneli-Giris-2026!"
DEMO_PW = "Demo-Onayci-Parola-2026!"
VIEW_PW = "Salt-Okur-Bakis-2026!"


def snapshot(contract=EVREN_CONTRACT, extra_cols=()):
    objs = []
    for o in contract.objects:
        cols = [{"name": c.name, "type": c.data_type, "description": c.description, "position": c.position}
                for c in o.columns]
        if o.name == "ci":
            cols += [{"name": n, "type": t, "description": "", "position": 100 + i} for i, (n, t) in enumerate(extra_cols)]
        objs.append({"name": o.name, "kind": "view", "description": o.description, "columns": cols})
    return {"v": 1, "taken_at": "2026-12-06T10:00:00+00:00", "shares": [{"schema": "share_v1", "objects": objs}]}


def seed(url: str) -> None:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        for key, name, adapter in (("evren", "Evren CMDB", "evren"), ("grc", "GRC Platformu", "generic"),
                                   ("itsm", "ITSM", "generic")):
            catalog.save_app(conn, "kurulum", key=key, name=name, adapter=adapter, create=True)
        for env in ("test", "uretim"):
            catalog.save_instance(conn, "kurulum", app="evren", env=env, db_host=f"evren-db-{env}.kurum.local",
                                  db_name="evren", role_prefix="evren_share_")
            catalog.save_instance(conn, "kurulum", app="grc", env=env, db_host=f"grc-db-{env}.kurum.local",
                                  db_name="tedarik", reader_roles=["tedarik_app"])
        inst = catalog.find_instance(conn, "evren", "uretim")
        catalog.ingest_snapshot(conn, "kurulum", inst["id"], snapshot())
        catalog.ingest_snapshot(conn, "kurulum", catalog.find_instance(conn, "evren", "test")["id"], snapshot())
        identity.create_user(conn, "kurulum", username="yonetici", display_name="Yönetici", roles=["admin"],
                             owns=["grc"], password=ADMIN_PW, must_change=False)
        identity.create_user(conn, "kurulum", username="demo.onayci", display_name="Demo Onaycı",
                             roles=["security_approver"], owns=["evren", "grc", "itsm"], password=DEMO_PW,
                             must_change=False, is_demo=True)
        identity.create_user(conn, "kurulum", username="izleyici", display_name="İzleyici", roles=["viewer"],
                             password=VIEW_PW, must_change=False)


@pytest.fixture
def env(orc_db):
    seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    settings = Settings(database_url=orc_db, mode="development", public_url=BASE, allow_demo=True)
    yield {"url": orc_db, "pool": pool, "settings": settings}
    pool.close()


def client(env, **overrides) -> TestClient:
    settings = Settings(**{**env["settings"].__dict__, **overrides}) if overrides else env["settings"]
    return TestClient(create_app(settings, env["pool"]), base_url=BASE)


def login(c: TestClient, username: str, password: str) -> str:
    r = c.post("/api/session", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    csrf = r.json()["csrf"]
    c.headers.update({"X-CSRF-Token": csrf})
    return csrf


SPEC = {"consumer": "grc", "producer": "evren", "env": "uretim", "schema": "share_v1",
        "selection": {"ci": ["sys_id", "name", "retired"], "ci_support": ["sys_id", "os_end_of_support"]},
        "purpose": "Destek sonu riskinde sunucu seçimi ve risk kaydında CI gösterimi (GRC risk modülü)",
        "scope": {"classes": ["cmdb_ci_server"]}}


# --- oturum ve başlıklar ---------------------------------------------------------------------------------------------

def test_health_and_security_headers(env):
    c = client(env)
    r = c.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    h = r.headers
    assert "script-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff" and h["cache-control"] == "no-store" and h["x-request-id"]
    assert h["strict-transport-security"].startswith("max-age=")
    assert c.get("/api/apps").status_code == 401
    page, js = c.get("/"), c.get("/static/js/app.js")
    assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
    assert js.status_code == 200 and js.headers["cache-control"] == "no-cache" and js.headers["x-content-type-options"]
    assert c.get("/static/../pyproject.toml").status_code == 404 and c.get("/docs").status_code == 404


def test_login_cookie_csrf_and_origin(env):
    c = client(env)
    r = c.post("/api/session", json={"username": "yonetici", "password": ADMIN_PW})
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-orc_session=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "SameSite=strict" in cookie and "Path=/" in cookie
    body = r.json()
    assert body["user"]["roles"] == ["admin"] and body["csrf"]
    assert any("Demo hesabı etkin" in w for w in body["warnings"])
    payload = {"key": "ppm", "name": "PPM"}
    assert c.post("/api/apps", json=payload).json()["error"]["code"] == "csrf"
    c.headers["X-CSRF-Token"] = body["csrf"]
    bad = c.post("/api/apps", json=payload, headers={"Origin": "https://kotu.example"})
    assert bad.status_code == 403 and bad.json()["error"]["code"] == "bad_origin"
    cross = c.post("/api/apps", json=payload, headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    assert c.post("/api/apps", json=payload, headers={"Origin": BASE}).status_code == 201
    assert c.delete("/api/session").status_code == 200
    assert c.get("/api/apps").status_code == 401


def test_wrong_password_lockout_and_generic_message(env):
    c = client(env)
    msgs = set()
    for _ in range(5):
        r = c.post("/api/session", json={"username": "izleyici", "password": "yanlis-parola"})
        assert r.status_code == 401
        msgs.add(r.json()["error"]["message"])
    unknown = c.post("/api/session", json={"username": "yok.boyle", "password": "yanlis-parola"})
    msgs.add(unknown.json()["error"]["message"])
    assert len(msgs) == 1                                           # kullanıcı adı varlığı sızmaz
    locked = c.post("/api/session", json={"username": "izleyici", "password": VIEW_PW})
    assert locked.status_code == 401                                # doğru parola da kilitte reddedilir
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        events = [r["summary"] for r in conn.execute("SELECT summary FROM orc.audit_event WHERE action = 'login_failed'")]
    assert any("kilitlendi" in e for e in events) and any("Kilitli hesaba" in e for e in events)


def test_rate_limit_per_ip(env):
    c = client(env, login_attempts_per_ip=3)
    codes = [c.post("/api/session", json={"username": "x.y.z", "password": "p"}).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]


def test_demo_account_can_be_disabled(env):
    c = client(env, allow_demo=False)
    r = c.post("/api/session", json={"username": "demo.onayci", "password": DEMO_PW})
    assert r.status_code == 401 and "Demo" in r.json()["error"]["message"]


def test_body_limit(env):
    c = client(env, max_body_bytes=2000)
    r = c.post("/api/session", content=b"{" + b" " * 5000 + b"}", headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_validation_error_format(env):
    c = client(env)
    r = c.post("/api/session", json={"username": "a", "password": "b", "rol": "admin"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "bad_request"


# --- kullanıcılar ----------------------------------------------------------------------------------------------------

def test_admin_creates_user_who_must_change_password(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    r = admin.post("/api/users", json={"username": "ayse.kaya", "display_name": "Ayşe Kaya", "owns": ["itsm"]})
    assert r.status_code == 201
    otp = r.json()["one_time_password"]
    assert admin.post("/api/users", json={"username": "ayse.kaya", "display_name": "x"}).status_code == 409
    assert admin.post("/api/users", json={"username": "b", "display_name": "x", "roles": ["root"]}).status_code == 422

    user = client(env)
    login(user, "ayse.kaya", otp)
    blocked = user.get("/api/apps")
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "password_change_required"
    weak = user.post("/api/session/password", json={"current": otp, "new": "kisa"})
    assert weak.status_code == 422
    ok = user.post("/api/session/password", json={"current": otp, "new": "Ayse-Yeni-Parola-2026!"})
    assert ok.status_code == 200
    user.headers["X-CSRF-Token"] = ok.json()["csrf"]
    assert user.get("/api/apps").status_code == 200
    # Yönetici parolayı sıfırlayınca kullanıcının oturumu düşer.
    assert admin.post("/api/users/ayse.kaya/reset-password").status_code == 200
    assert user.get("/api/apps").status_code == 401


def test_admin_cannot_remove_last_admin_or_self(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    r = admin.patch("/api/users/yonetici", json={"roles": ["viewer"]})
    assert r.status_code == 422
    assert admin.patch("/api/users/yonetici", json={"disabled": True}).status_code == 422


def test_viewer_permissions(env):
    v = client(env)
    login(v, "izleyici", VIEW_PW)
    assert v.get("/api/apps").status_code == 200
    assert v.get("/api/audit").status_code == 403
    assert v.post("/api/users", json={"username": "xyz", "display_name": "x"}).status_code == 403
    assert v.post("/api/apps", json={"key": "ppm", "name": "PPM"}).status_code == 403
    prev = v.post("/api/requests/preview", json={"kind": "create", "spec": SPEC}).json()
    assert not prev["ok"] and any(i["code"] == "permission" for i in prev["issues"])
    assert v.post("/api/requests", json={"kind": "create", "spec": SPEC}).status_code == 422


# --- katalog ---------------------------------------------------------------------------------------------------------

def test_catalog_contracts_and_classification(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    items = admin.get("/api/contracts", params={"app": "evren", "env": "uretim"}).json()["items"]
    assert len(items) == 1 and items[0]["schema"] == "share_v1" and items[0]["objects"] == 2
    cid = items[0]["id"]
    detail = admin.get(f"/api/contracts/{cid}").json()
    owned = next(c for o in detail["content"]["objects"] for c in o["columns"] if c["name"] == "owned_by_name")
    assert owned["classification"] == "personal" and owned["class_source"] == "guess"
    assert detail["can_classify"] is False                         # yönetici Evren'in sahibi değil
    url = f"/api/contracts/{cid}/columns/ci/owned_by_name/classification"
    assert admin.put(url, json={"classification": "internal"}).status_code == 403
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    assert demo.put(url, json={"classification": "restricted", "note": "sahip kararı"}).status_code == 200
    detail = demo.get(f"/api/contracts/{cid}").json()
    owned = next(c for o in detail["content"]["objects"] for c in o["columns"] if c["name"] == "owned_by_name")
    assert owned["classification"] == "restricted" and owned["class_source"] == "owner"
    # Yeni katalogda karar korunur; eklenen sütun fark olarak kaydedilir.
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        inst = catalog.find_instance(conn, "evren", "uretim")
        summary = catalog.ingest_snapshot(conn, "ajan", inst["id"], snapshot(extra_cols=[("serial_number", "text")]))
    assert summary["changed"]["share_v1"] == ["Yeni sütun: ci.serial_number (text)"]
    detail = demo.get(f"/api/contracts/{cid}").json()
    assert detail["changes"][0]["kind"] == "column_added"
    owned = next(c for o in detail["content"]["objects"] for c in o["columns"] if c["name"] == "owned_by_name")
    assert owned["classification"] == "restricted"


def test_instance_rejects_plaintext(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    r = admin.put("/api/apps/grc/instances/test", json={"db_host": "h", "db_name": "tedarik", "sslmode": "disable"})
    assert r.status_code == 422 and "şifresiz" in r.json()["error"]["message"]


# --- dört gözlü talep akışı ------------------------------------------------------------------------------------------

def test_four_eyes_flow_with_demo_approver(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    prev = admin.post("/api/requests/preview", json={"kind": "create", "spec": SPEC}).json()
    assert prev["ok"], prev["issues"]
    assert [a["capacity"] for a in prev["approvals"]] == ["producer_owner", "security"]
    assert prev["spec"]["local_schema"] == "evren" and prev["spec"]["reader_roles"] == ["tedarik_app"]   # öntanımlılar
    assert prev["explanation"]["summary"][0].startswith("GRC Platformu, Evren CMDB uygulamasının share_v1")
    sql_text = json.dumps(prev["explanation"]["sql"], ensure_ascii=False)
    assert "CREATE FOREIGN TABLE" in sql_text and "••••••" in sql_text

    r = admin.post("/api/requests", json={"kind": "create", "spec": SPEC, "justification": "Risk modülü için"})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert admin.post("/api/requests", json={"kind": "create", "spec": SPEC}).status_code == 409

    own = admin.post(f"/api/requests/{rid}/decision", json={"verdict": "approve"})
    assert own.status_code == 403 and "dört göz" in own.json()["error"]["message"]

    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    inbox = demo.get("/api/inbox").json()["items"]
    assert [i["id"] for i in inbox] == [rid] and inbox[0]["can_approve"]
    assert admin.get("/api/inbox").json()["items"] == []
    d = demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"}).json()
    assert d["status"] == "approved" and d["filled"] == ["producer_owner", "security"]
    assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve"}).status_code == 409

    detail = admin.get(f"/api/requests/{rid}").json()
    assert detail["status"] == "approved" and detail["code"] == f"T-{rid}"
    assert {a["capacity"] for a in detail["approvals"]} == {"producer_owner", "security"}
    assert all(a["is_demo"] for a in detail["approvals"])
    assert [t["action"] for t in detail["timeline"]] == ["request_created", "request_approved"]
    assert detail["plan"]["phases"][1]["ops"][0]["op"] == "evren_consumer"

    audit_rows = admin.get("/api/audit", params={"object_type": "request"}).json()["items"]
    assert len(audit_rows) == 2
    assert admin.get("/api/audit/verify").json()["ok"] is True


def test_reject_needs_reason_and_returns_to_draft(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    rid = admin.post("/api/requests", json={"kind": "create", "spec": SPEC}).json()["id"]
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "reject", "comment": "hayır"}).status_code == 422
    r = demo.post(f"/api/requests/{rid}/decision", json={"verdict": "reject", "comment": "Amaç kişisel veri için yetersiz"})
    assert r.json()["status"] == "rejected"
    subs = admin.get("/api/subscriptions").json()["items"]
    assert subs[0]["status"] == "draft"
    again = admin.post("/api/requests", json={"kind": "create", "spec": SPEC})
    assert again.status_code == 201
    assert admin.post(f"/api/requests/{again.json()['id']}/cancel", json={"reason": "vazgeçtim"}).status_code == 200
    assert admin.get(f"/api/requests/{again.json()['id']}").json()["status"] == "cancelled"


def test_distinct_approvers_policy_keeps_request_pending(env):
    with psycopg.connect(env["url"]) as conn:
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES ('approval_policy', %s, 'test')",
                     (json.dumps({"distinct_approvers": True}),))
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    rid = admin.post("/api/requests", json={"kind": "create", "spec": SPEC}).json()["id"]
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    d = demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve"}).json()
    assert d["status"] == "pending" and d["missing"] == ["security"]
    detail = admin.get(f"/api/requests/{rid}").json()
    assert detail["distinct_approvers"] is True and [n["done"] for n in detail["needed"]] == [True, False]


def test_invalid_request_is_not_submitted(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    bad = dict(SPEC, env="test", selection={"ci": ["sys_id", "nope"]}, purpose="kısa")
    prev = admin.post("/api/requests/preview", json={"kind": "create", "spec": bad}).json()
    codes = {i["code"] for i in prev["issues"]}
    assert not prev["ok"] and {"column_missing", "purpose"} <= codes
    r = admin.post("/api/requests", json={"kind": "create", "spec": bad})
    assert r.status_code == 422 and r.json()["error"]["details"]
    mixed = admin.post("/api/requests/preview", json={"kind": "create", "spec": dict(SPEC, consumer="itsm")}).json()
    assert any(i["code"] == "consumer_instance" for i in mixed["issues"])


def test_modify_and_revoke_need_active_subscription(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    rid = admin.post("/api/requests", json={"kind": "create", "spec": SPEC}).json()["id"]
    sub_id = admin.get(f"/api/requests/{rid}").json()["subscription_id"]
    prev = admin.post("/api/requests/preview", json={"kind": "revoke", "subscription_id": sub_id}).json()
    assert any(i["code"] == "subscription_status" for i in prev["issues"])
    with psycopg.connect(env["url"]) as conn:     # ajan uygulamış gibi (Adım 4'te gerçek akış)
        conn.execute("UPDATE orc.change_request SET status = 'done' WHERE id = %s", (rid,))
        conn.execute("UPDATE orc.subscription SET status = 'active', applied_spec = spec WHERE id = %s", (sub_id,))
    change = {"selection": {"ci": ["sys_id", "name", "retired", "ip_address"]}, "connection_limit": 5}
    prev = admin.post("/api/requests/preview", json={"kind": "modify", "subscription_id": sub_id, "spec": change}).json()
    assert prev["ok"], prev["issues"]
    steps = [p["title"] for p in prev["explanation"]["plan"]["phases"]]
    assert steps[0].startswith("1. Evren CMDB") and any("GRC Platformu" in s for s in steps)
    locked = admin.post("/api/requests/preview", json={"kind": "modify", "subscription_id": sub_id,
                                                         "spec": {"producer": "itsm"}})
    assert locked.status_code == 422
    revoke = admin.post("/api/requests/preview", json={"kind": "revoke", "subscription_id": sub_id, "emergency": True}).json()
    assert revoke["ok"] and [a["capacity"] for a in revoke["approvals"]] == ["producer_owner"]


# --- denetim izi -----------------------------------------------------------------------------------------------------

def test_audit_chain_detects_tampering(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    assert admin.get("/api/audit/verify").json()["ok"]
    with psycopg.connect(env["url"]) as conn:
        conn.execute("ALTER TABLE orc.audit_event DISABLE TRIGGER audit_event_immutable")
        conn.execute("UPDATE orc.audit_event SET summary = 'değiştirildi' WHERE id = 2")
        conn.execute("ALTER TABLE orc.audit_event ENABLE TRIGGER audit_event_immutable")
    result = admin.get("/api/audit/verify").json()
    assert result == {"ok": False, "count": 2, "broken_at": 2}


def test_audit_never_stores_passwords(env):
    with psycopg.connect(env["url"]) as conn:
        dump = json.dumps([r for r in conn.execute("SELECT summary, detail FROM orc.audit_event")], ensure_ascii=False,
                          default=str)
    for secret in (ADMIN_PW, DEMO_PW, VIEW_PW):
        assert secret not in dump


# --- komut satırı ----------------------------------------------------------------------------------------------------

def test_cli_demo_account_and_check(env, tmp_path, monkeypatch, capsys):
    from esm_orchestrator import cli
    monkeypatch.setenv("ORC_MODE", "development")
    monkeypatch.setenv("ORC_DATABASE_URL", env["url"])
    out = tmp_path / "demo.txt"
    assert cli.main(["demo-account", "--username", "demo.ikinci", "--out", str(out)]) == 0
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    username, password = out.read_text().split()
    printed = capsys.readouterr().out
    assert password not in printed and "evren, grc, itsm" in printed
    c = client(env)
    login(c, username, password)
    me = c.get("/api/session").json()["user"]
    assert me["is_demo"] and me["roles"] == ["security_approver"] and me["owns"] == ["evren", "grc", "itsm"]
    assert cli.main(["check"]) == 0
    printed = capsys.readouterr().out
    assert "Demo hesabı etkin" in printed
    assert "! Dört göz: Evren CMDB: uygulamanın sahibi yok" in printed and "Bugün yalnız demo hesap aşıyor" in printed
    assert cli.main(["audit", "verify"]) == 0


# --- canlıya hazırlık (Adım 18) ----------------------------------------------------------------------------------------

def test_readiness_finds_four_eyes_bottlenecks_without_demo_accounts(env):
    c = client(env)
    login(c, "izleyici", VIEW_PW)
    assert c.get("/api/readiness").status_code == 403
    c = client(env)
    body = c.post("/api/session", json={"username": "yonetici", "password": ADMIN_PW}).json()
    assert any(w.startswith("Dört göz 2 durumda tıkalı") for w in body["warnings"])
    r = c.get("/api/readiness").json()
    eyes = [x["text"] for x in r["four_eyes"]]
    assert eyes == [
        "Evren CMDB: uygulamanın sahibi yok (demo hesaplar sayılmaz). Bu uygulamanın verisini okuyan talepleri "
        "onaylayacak kimse yok.",
        "GRC Platformu: tek sahibi yonetici. yonetici talep açınca ikinci göz güvenlik onaylayıcısından gelir, ama gerçek "
        "güvenlik onaylayıcısı yok; bu talepler onaylanamaz."]
    assert all(x["demo_only"] for x in r["four_eyes"])          # bugün demo.onayci aşıyor; canlıda kapalı
    kinds = [x["kind"] for x in r["accounts"]]
    assert kinds == ["security", "demo", "admin"] and "yalnız demo hesap (demo.onayci)" in r["accounts"][0]["text"]
    assert not r["ok"]
    # Gerçek güvenlik onaylayıcısı ve Evren sahibi tanımlanınca dört göz her yerde işler.
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        identity.create_user(conn, "yonetici", username="guvenlik.uzmani", display_name="Güvenlik Uzmanı",
                             roles=["security_approver"])
        identity.create_user(conn, "yonetici", username="evren.sahibi", display_name="Evren Sahibi", owns=["evren"],
                             password="Evren-Sahibi-Parola-2026!", must_change=False)
    r = c.get("/api/readiness").json()
    assert r["four_eyes"] == []
    assert [x["kind"] for x in r["accounts"]] == ["demo", "password", "admin"]
    assert "Güvenlik Uzmanı (guvenlik.uzmani, güvenlik onaylayıcısı) ilk parolasını değiştirmedi." == r["accounts"][1]["text"]
    body = client(env).post("/api/session", json={"username": "yonetici", "password": ADMIN_PW}).json()
    assert not any(w.startswith("Dört göz") for w in body["warnings"])


def test_readiness_in_production_mode_ignores_demo_and_reports_policy(env):
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        identity.create_user(conn, "yonetici", username="guvenlik.uzmani", display_name="Güvenlik Uzmanı",
                             roles=["security_approver"], owns=["evren"], password="Guvenlik-Uzmani-Parola-2026!",
                             must_change=False)
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES ('approval_policy', %s, 'yonetici') "
                     "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                     (json.dumps({"distinct_approvers": True}),))
        conn.commit()
        from esm_orchestrator.services import readiness
        r = readiness.report(conn, allow_demo=False)
    assert [x["kind"] for x in r["accounts"]] == ["admin"]          # demo kapalıyken demo uyarısı yok
    texts = [x["text"] for x in r["four_eyes"]]
    assert any(t.startswith("Evren CMDB") and "ayrı kişiden" in t for t in texts)
    assert not any(x["demo_only"] for x in r["four_eyes"])


def test_production_checklist_is_derived_from_state(env, capsys, monkeypatch):
    c = client(env)
    login(c, "yonetici", ADMIN_PW)
    items = {x["key"]: x for x in c.get("/api/readiness").json()["checklist"]}
    assert list(items) == ["mode", "people", "demo", "fdw_tls", "db_tls", "signing", "breached", "notify", "agents",
                           "kvkk", "manual"]
    assert {k for k, x in items.items() if x["status"] == "ok"} == {"fdw_tls", "db_tls"}   # tohumda verify-full
    assert items["demo"]["detail"] == "ORC_ALLOW_DEMO açık; etkin demo hesap: demo.onayci."
    assert items["manual"]["status"] == "manual" and all(x["fix"] for x in items.values() if x["status"] != "ok")
    # Durum değişince madde kendiliğinden değişir: zayıf TLS ve KVKK dışa aktarımı.
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        catalog.save_instance(conn, "yonetici", app="grc", env="test", db_host="grc-db-test.kurum.local",
                              db_name="tedarik", reader_roles=["tedarik_app"], sslmode="require")
        conn.commit()
    assert c.post("/api/export/kisisel-veri", json={}).status_code == 200
    items = {x["key"]: x for x in c.get("/api/readiness").json()["checklist"]}
    assert items["fdw_tls"]["status"] == "missing" and items["fdw_tls"]["detail"] == "GRC Platformu (Test): require."
    assert items["kvkk"]["status"] == "ok"
    # check aynı listeyi özetler.
    from esm_orchestrator import cli
    monkeypatch.setenv("ORC_MODE", "development")
    monkeypatch.setenv("ORC_DATABASE_URL", env["url"])
    assert cli.main(["check"]) == 0
    printed = capsys.readouterr().out
    assert "! Üretim kontrol listesi: 2/10 tamam" in printed
    assert ("  - Eksik: FDW bağlantılarında sunucu sertifikası doğrulanıyor (verify-full): "
            "GRC Platformu (Test): require.") in printed
    assert "  ✗" not in printed                                      # liste check'i düşürmez


def test_production_checklist_all_done(env):
    """Üretim ayarı, anahtar yenilemesi, kanal denemesi, bağlı ajan, dışa aktarma ve gerçek kişilerle liste tamam."""
    from types import SimpleNamespace

    from esm_orchestrator.services import readiness
    prod = Settings(**{**env["settings"].__dict__, "mode": "production", "allow_demo": False})
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        conn.execute("UPDATE orc.user_account SET disabled = true WHERE is_demo")
        for username, roles, owns in (("guvenlik.uzmani", ["security_approver"], []),
                                      ("evren.sahibi", [], ["evren"]), ("ikinci.yonetici", ["admin"], ["grc"])):
            identity.create_user(conn, "yonetici", username=username, display_name=username, roles=roles, owns=owns,
                                 password="Uzun-Ve-Ozel-Parola-2026!", must_change=False)
        from esm_orchestrator.core.approvals import Actor
        from esm_orchestrator.services import agents
        admin = Actor("yonetici", frozenset({"admin"}), frozenset())
        for i in conn.execute("SELECT app, env FROM orc.app_instance").fetchall():
            agents.register(conn, admin, i["app"], i["env"])
        conn.execute("UPDATE orc.agent SET status = 'active', last_seen_at = now() WHERE status <> 'revoked'")
        conn.execute("INSERT INTO orc.notification_outbox (channel, kind, severity, title, link, dedupe_key, status, "
                     "sent_at) VALUES ('webhook', 'test', 'info', 'Deneme', '#/bildirimler', 'test:x', 'sent', now())")
        from esm_orchestrator import audit
        audit.record(conn, "yonetici", "audit_exported", "export", "kisisel-veri", "dışa aktarıldı")
        conn.commit()
        r = readiness.report(conn, False, s=prod, signing_key=object(), signing_retired=("eski",),
                             channels=SimpleNamespace(email=None, webhook=object()), breached=True)
    assert r["ok"] and r["four_eyes"] == [] and r["accounts"] == []
    assert [x["key"] for x in r["checklist"] if x["status"] != "ok"] == ["manual"]


def test_worker_heartbeat_in_panel_and_login_warning(env):
    """İşçinin son turu başarısızsa yönetici girişte görür; Bildirim kanalları bölümü son turu gösterir (ADR-0025)."""
    c = client(env)
    login(c, "yonetici", ADMIN_PW)
    w = c.get("/api/notify/status").json()["worker"]
    assert w == {"state": "never", "ago": None,
                 "problem": "Arka plan işçisi henüz bir tur tamamlamadı (sunucu yeni açıldıysa olağandır)."}
    assert not any("işçi" in x for x in c.get("/api/session").json().get("warnings", []))
    with psycopg.connect(env["url"]) as conn:
        conn.execute("INSERT INTO orc.worker_heartbeat (name, last_ok_at, last_error_at, last_error) VALUES "
                     "('notify', now() - interval '40 minutes', now(), 'OperationalError')")
        conn.commit()
    w = c.get("/api/notify/status").json()["worker"]
    assert w["state"] == "failing" and w["ago"] == "40 dk"
    text = ("Arka plan işçisinin son turu başarısız (OperationalError; son başarılı tur 40 dk önce): öneriler ve "
            "bildirimler güncellenmiyor.")
    assert w["problem"] == text
    assert c.get("/api/session").json()["warnings"][0] == f"{text} Ayrıntı: Yönetim → Bildirim kanalları."
    login(c, "demo.onayci", DEMO_PW)                    # güvenlik onaylayıcısı da uyarıları görür; durum yalnız yöneticiye
    assert c.get("/api/session").json()["warnings"][0].startswith("Arka plan işçisinin son turu başarısız")
    assert c.get("/api/notify/status").status_code == 403
