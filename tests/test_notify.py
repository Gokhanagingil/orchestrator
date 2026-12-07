"""Bildirimler (ADR-0014) ve girişte sızmış parola denetimi (ADR-0015), PostgreSQL üzerinde: kime ne gider, konu kapanınca
kapanma, tekrar yok, giden kutusu yeniden deneme ve ölü ileti, kişi tercihi, yetki, deneme bildirimi, sırsız durum."""
from __future__ import annotations

import hashlib
import json

import pytest

from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.security import passwords  # noqa: E402
from esm_orchestrator.security.breached import BreachedList  # noqa: E402
from esm_orchestrator.services import notify  # noqa: E402
from esm_orchestrator.services.channels import ChannelError, Channels  # noqa: E402
from test_api import ADMIN_PW, DEMO_PW, SPEC, VIEW_PW, client, login  # noqa: E402
from test_api import env as api_env  # noqa: E402, F401 - test_api'deki tohumlu kurulum


@pytest.fixture
def env(api_env):  # noqa: F811
    return api_env


class FakeEmail:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, object]] = []
        self.fail = fail

    def send(self, to, msg):
        if self.fail:
            raise ChannelError("SMTP 451")
        self.sent.append((to, msg))

    def describe(self):
        return {"configured": True, "host": "smtp.kurum.example", "port": 587, "tls": "starttls",
                "sender": "esm@kurum.example", "auth": True}


class FakeHook(FakeEmail):
    def send(self, msg):                                   # type: ignore[override]
        if self.fail:
            raise ChannelError("HTTP 503")
        self.sent.append(("kanal", msg))

    def describe(self):
        return {"configured": True, "format": "teams", "host": "kurum.webhook.office.example", "signed": False}


def conn_of(env):
    return psycopg.connect(env["url"], row_factory=dict_row)


def run(env, channels):
    with conn_of(env) as conn:
        r = notify.refresh(conn, email=channels.email is not None, webhook=channels.webhook is not None)
        conn.commit()
        r.update(notify.deliver(conn, channels, "https://orc.test"))
    return r


def mine(env, username):
    with conn_of(env) as conn:
        return notify.list_for(conn, username)


def new_request(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    r = admin.post("/api/requests", json={"kind": "create", "spec": SPEC, "justification": "Risk modülü için"})
    assert r.status_code == 201, r.text
    return admin, r.json()["id"]


def test_approver_is_notified_and_notification_closes_after_decision(env):
    admin, rid = new_request(env)
    assert admin.patch("/api/users/demo.onayci", json={"email": "demo.onayci@kurum.example"}).status_code == 200
    mail, hook = FakeEmail(), FakeHook()
    ch = Channels(mail, hook)
    r = run(env, ch)
    assert r["sent"] == 2 and r["failed"] == 0
    demo = mine(env, "demo.onayci")
    assert demo["unread"] == 1
    n = demo["items"][0]
    assert n["title"] == f"Kararınızı bekleyen talep T-{rid}: Yeni bağlantı · GRC Platformu ← Evren CMDB · Üretim"
    assert n["link"] == f"#/talep/{rid}" and n["severity"] == "warning"
    assert mine(env, "yonetici")["items"] == [] and mine(env, "izleyici")["items"] == []   # talep eden onaylayamaz
    (to, msg), = mail.sent
    assert to == "demo.onayci@kurum.example" and msg.url == f"https://orc.test/#/talep/{rid}"
    assert hook.sent[0][1].title.startswith(f"Onay bekleyen talep T-{rid}")
    # Bildirimde gerekçe, şema, sütun yok.
    text = json.dumps([n, msg.title, hook.sent[0][1].title], default=str, ensure_ascii=False)
    for leak in ("Risk modülü", "share_v1", "sys_id", "os_end_of_support", "cmdb_ci_server"):
        assert leak not in text

    assert run(env, ch) == {"created": 0, "resolved": 0, "queued": 0, "sent": 0, "failed": 0, "skipped": 0, "dead": 0}
    assert len(mail.sent) == 1 and len(hook.sent) == 1                                     # tekrar yok

    demo_c = client(env)
    login(demo_c, "demo.onayci", DEMO_PW)
    assert demo_c.get("/api/overview").json()["notifications"] == 1
    assert demo_c.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"}).status_code == 200
    r = run(env, ch)
    assert r["resolved"] == 1
    assert mine(env, "demo.onayci")["items"][0]["state"] == "resolved"
    assert demo_c.get("/api/overview").json()["notifications"] == 0


def test_closed_topic_is_not_sent_and_email_preference(env):
    admin, rid = new_request(env)
    admin.patch("/api/users/demo.onayci", json={"email": "demo.onayci@kurum.example"})
    mail = FakeEmail(fail=True)
    with conn_of(env) as conn:
        notify.refresh(conn, email=True, webhook=False)
        conn.commit()
    # Gönderilmeden önce karar verildi: "kararınızı bekliyor" e-postası artık gitmez.
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"})
    r = run(env, Channels(mail, None))
    assert r["sent"] == 0 and not mail.sent
    with conn_of(env) as conn:
        row = conn.execute("SELECT status, last_error FROM orc.notification_outbox").fetchone()
    assert row == {"status": "skipped", "last_error": "Konu kapandı"}

    # Kişi e-postayı kapatır: panel bildirimi gelir, e-posta kuyruğa alınmaz. Değişiklik denetim izinde.
    assert demo.get("/api/me/notifications").json() == {"email": "demo.onayci@kurum.example", "email_enabled": True,
                                                        "email_channel": False, "webhook_channel": False}
    assert demo.put("/api/me/notifications", json={"email_enabled": False}).json()["email_enabled"] is False
    admin2 = client(env)
    login(admin2, "yonetici", ADMIN_PW)
    other = dict(SPEC, env="test")
    assert admin2.post("/api/requests", json={"kind": "create", "spec": other}).status_code == 201
    mail = FakeEmail()
    run(env, Channels(mail, None))
    assert not mail.sent and mine(env, "demo.onayci")["unread"] == 1
    audit = admin2.get("/api/audit", params={"object_type": "user"}).json()["items"]
    prefs = [a for a in audit if a["action"] == "notification_prefs_changed"]
    assert prefs and prefs[0]["detail"] == {"email_enabled": False}
    changed = [a for a in audit if a["action"] == "user_updated" and "email" in (a["detail"] or {})]
    assert changed and changed[0]["detail"]["email"] == "değişti"                         # adres izde yok
    assert "kurum.example" not in json.dumps(audit, ensure_ascii=False)


def test_retry_backoff_and_dead_letter(env):
    new_request(env)
    hook = FakeHook(fail=True)
    ch = Channels(None, hook)
    r = run(env, ch)
    assert r["failed"] == 1
    with conn_of(env) as conn:
        row = conn.execute("SELECT attempts, status, last_error, next_attempt_at > now() AS later "
                           "FROM orc.notification_outbox").fetchone()
    assert row == {"attempts": 1, "status": "pending", "last_error": "HTTP 503", "later": True}
    assert run(env, ch)["failed"] == 0                                   # vadesi gelmedi
    for _ in range(notify.MAX_ATTEMPTS - 1):
        with conn_of(env) as conn:
            conn.execute("UPDATE orc.notification_outbox SET next_attempt_at = now()")
        run(env, ch)
    with conn_of(env) as conn:
        assert conn.execute("SELECT status, attempts FROM orc.notification_outbox").fetchone() == {
            "status": "dead", "attempts": notify.MAX_ATTEMPTS}
    assert notify._backoff(1).total_seconds() == 60 and notify._backoff(20).total_seconds() == 64 * 60


def test_suggestions_go_to_admins_and_app_owners(env):
    with conn_of(env) as conn:
        conn.execute("INSERT INTO orc.suggestion (fingerprint, kind, severity, title, body, app, action) VALUES "
                     "('failed:x', 'failed_request', 'warning', 'T-99 başarısız: gizli ayrıntı', 'gövde', 'evren', "
                     "'{\"type\": \"open_request\", \"request_id\": 99}'), "
                     "('drift:x', 'drift', 'critical', 'Sapma: kolon_adi', 'gövde', 'itsm', '{}'), "
                     "('tls:x', 'tls', 'info', 'TLS', 'gövde', 'grc', '{}')")
    run(env, Channels())
    admin = {n["title"]: n["link"] for n in mine(env, "yonetici")["items"]}
    assert admin == {"Öneri: Başarısız talep · Evren CMDB": "#/talep/99", "Kritik öneri: Sapma · ITSM": "#/oneriler"}
    assert {n["title"] for n in mine(env, "demo.onayci")["items"]} == set(admin)          # evren ve itsm sahibi
    assert mine(env, "izleyici")["items"] == []
    with conn_of(env) as conn:
        conn.execute("UPDATE orc.suggestion SET status = 'resolved' WHERE fingerprint = 'drift:x'")
    run(env, Channels())
    states = {n["title"]: n["state"] for n in mine(env, "yonetici")["items"]}
    assert states["Kritik öneri: Sapma · ITSM"] == "resolved"


def test_api_read_status_and_test_permissions(env):
    new_request(env)
    run(env, Channels())
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    items = demo.get("/api/notifications").json()
    assert items["unread"] == 1
    nid = items["items"][0]["id"]
    viewer = client(env)
    login(viewer, "izleyici", VIEW_PW)
    assert viewer.post("/api/notifications/read", json={"ids": [nid]}).json() == {"read": 0, "unread": 0}   # başkasınınki
    assert demo.post("/api/notifications/read", json={"ids": [nid]}).json() == {"read": 1, "unread": 0}
    assert demo.post("/api/notifications/read", json={}).json()["read"] == 0
    assert demo.post("/api/notifications/read", json={"ids": [nid]}, headers={"X-CSRF-Token": "yanlis"}).status_code == 403
    assert viewer.get("/api/notify/status").status_code == 403
    assert viewer.post("/api/notify/test").status_code == 403

    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    st = admin.get("/api/notify/status").json()
    assert st["email"] == {"configured": False} and st["interval_seconds"] == 30
    r = admin.post("/api/notify/test")
    assert r.status_code == 422 and "KURULUM.md" in r.json()["error"]["message"]

    mail, hook = FakeEmail(), FakeHook()
    admin.app.state.channels = Channels(mail, hook)
    assert admin.post("/api/notify/test").json()["result"] == {
        "email": "E-posta adresiniz kayıtlı değil (Yönetim → Kullanıcılar)", "webhook": "Gönderildi"}
    admin.patch("/api/users/yonetici", json={"email": "yonetici@kurum.example"})
    assert admin.post("/api/notify/test").json()["result"] == {"email": "Gönderildi", "webhook": "Gönderildi"}
    assert mail.sent[0][0] == "yonetici@kurum.example" and len(hook.sent) == 2
    hook.fail = True
    assert admin.post("/api/notify/test").json()["result"]["webhook"] == "Gönderilemedi: HTTP 503"
    st = admin.get("/api/notify/status").json()
    assert st["webhook"]["host"] == "kurum.webhook.office.example"
    assert st["problems"][0]["last_error"] == "HTTP 503"
    assert {(c["channel"], c["status"]) for c in st["counts"]} >= {("email", "sent"), ("webhook", "sent")}
    assert admin.patch("/api/users/izleyici", json={"email": "kotu adres"}).status_code == 422
    assert any(a["action"] == "notify_test" for a in admin.get("/api/audit").json()["items"])


def test_breached_password_at_login_and_change(env, tmp_path):
    bad = "Sizmis-Parola-Listesinde-1"
    digests = sorted(hashlib.sha1(p.encode(), usedforsecurity=False).hexdigest().upper() for p in (ADMIN_PW, bad))
    path = tmp_path / "pwned.txt"
    path.write_text("".join(f"{d}:12\n" for d in digests))
    admin, viewer = client(env), client(env)                 # uygulama açılışı listeyi ayardan okur; sonra test listesi
    passwords.use_breached_list(BreachedList(str(path)))
    r = admin.post("/api/session", json={"username": "yonetici", "password": ADMIN_PW})
    assert r.status_code == 200
    user = r.json()["user"]
    assert user["must_change_password"] and user["password_breached"]
    admin.headers.update({"X-CSRF-Token": r.json()["csrf"]})
    assert admin.get("/api/overview").json()["error"]["code"] == "password_change_required"
    r = admin.post("/api/session/password", json={"current": ADMIN_PW, "new": bad})
    assert r.status_code == 422 and "sızmış" in r.json()["error"]["message"]
    r = admin.post("/api/session/password", json={"current": ADMIN_PW, "new": "Yepyeni-Uzun-Parola-2026"})
    assert r.status_code == 200 and not r.json()["user"]["password_breached"]
    actions = [a["action"] for a in admin.get("/api/audit", params={"object_type": "user"}).json()["items"]]
    assert "password_breached" in actions
    # Liste dosyası kaybolursa giriş engellenmez (kişi kilitlenmez) ama yeni parola kabul edilmez.
    path.unlink()
    login(viewer, "izleyici", VIEW_PW)
    r = viewer.post("/api/session/password", json={"current": VIEW_PW, "new": "Baska-Uzun-Parola-2026"})
    assert r.status_code == 422 and "denetlenemiyor" in r.json()["error"]["message"]


def test_background_worker_derives_notifications(env):
    """Sunucunun arka plan işçisi (lifespan) kimse paneli açmadan bildirimi üretir."""
    import time

    from fastapi.testclient import TestClient

    from esm_orchestrator.api.app import create_app
    from esm_orchestrator.config import Settings
    new_request(env)
    s = Settings(**{**env["settings"].__dict__, "notify_interval_seconds": 1})
    with TestClient(create_app(s, env["pool"]), base_url="https://orc.test"):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not mine(env, "demo.onayci")["items"]:
            time.sleep(0.2)
    assert mine(env, "demo.onayci")["unread"] == 1


def test_setting_change_notifies_deciders_only(env):
    admin = client(env)
    login(admin, "yonetici", ADMIN_PW)
    r = admin.post("/api/settings/insights/changes", json={
        "value": {"credential_max_age_days": 400, "agent_offline_minutes": 30, "unused_contract_days": 30,
                  "idle_subscription_days": 30},
        "reason": "Parola yaşı eşiği gevşesin (deneme)"})
    assert r.status_code == 201, r.text
    run(env, Channels())
    demo = mine(env, "demo.onayci")["items"]
    assert [(n["title"], n["link"], n["severity"]) for n in demo] == [
        ("Kararınızı bekleyen ayar değişikliği: Öneri eşikleri (gevşetme)", "#/onay", "warning")]
    assert mine(env, "yonetici")["items"] == []                    # öneren karar veremez


def test_signing_key_rollout_steps_notify_admins(env):
    """ADR-0013 yenilemesi elle ilerler: bekleme bitince yöneticilere ve kanala sıradaki adım bildirilir."""
    cur, nxt = "aaaa:bbbb:cccc:dddd", "1111:2222:3333:4444"
    hook = FakeHook()

    def step(keys):
        with conn_of(env) as conn:
            notify.refresh(conn, email=False, webhook=True, keys=keys)
            conn.commit()
            notify.deliver(conn, Channels(None, hook), "https://orc.test")
        return {n["title"]: n["state"] for n in mine(env, "yonetici")["items"]}

    assert step((cur, None, ())) == {}                                   # yenileme yok
    announce = "İmza anahtarı: bütün bağlı ajanlar sıradaki anahtarı aldı; anahtar değiştirilebilir"
    assert step((cur, nxt, ())) == {announce: "unread"}                  # bağlı ajan yok: hemen hazır
    retire = "İmza anahtarı: ajanlar eski anahtarı bıraktı; eski anahtar dosyası silinebilir"
    assert step((nxt, None, (cur,))) == {announce: "resolved", retire: "unread"}
    assert mine(env, "demo.onayci")["items"] == [] and mine(env, "izleyici")["items"] == []
    assert [m.title for _, m in hook.sent] == [announce, retire]
    assert all(m.url == "https://orc.test/#/yonetim" for _, m in hook.sent)
