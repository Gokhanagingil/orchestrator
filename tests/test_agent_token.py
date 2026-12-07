"""Ajan belirtecinin süresi ve kendiliğinden yenilenmesi (ADR-0012).

Ajan ömrünün son üçte birinde yeni belirteç ister, önce durum dosyasına yazar sonra kullanır; yeni belirteç ilk
kullanıldığında asıl belirteç olur ve eskisi geçersizleşir. Yenileme yarıda kalırsa eski belirteç çalışır. Süresi dolan
belirteç reddedilir ve panelde/önerilerde görünür. Veriler sentetiktir.
"""
from __future__ import annotations

import pytest

import test_api as base
from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_agent.config import AgentConfig  # noqa: E402
from esm_agent.errors import AgentError  # noqa: E402
from esm_agent.runner import Agent  # noqa: E402
from esm_agent.state import State  # noqa: E402
from esm_agent.transport import TransportError  # noqa: E402
from esm_orchestrator.services import insights  # noqa: E402
from test_e2e import ClientTransport  # noqa: E402


@pytest.fixture
def env(orc_db, tmp_path):
    base.seed(orc_db)
    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / "orc-signing.pem"
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    pool = base.make_pool(orc_db, min_size=1, max_size=4)
    settings = base.Settings(database_url=orc_db, mode="development", public_url=base.BASE, allow_demo=True,
                             signing_key_file=str(key_file))
    app = base.create_app(settings, pool)
    admin = base.TestClient(app, base_url=base.BASE)
    base.login(admin, "yonetici", base.ADMIN_PW)
    yield {"url": orc_db, "app": app, "admin": admin, "tmp": tmp_path, "key": key}
    pool.close()


def register(env, app_key="grc"):
    r = env["admin"].post(f"/api/apps/{app_key}/instances/uretim/agent")
    assert r.status_code == 201, r.text
    return r.json()


def make_agent(env, body, state_dir=None):
    cfg = AgentConfig(agent_id=body["agent_id"], app=body["app"], env="uretim", orchestrator_url=base.BASE,
                      token=body["token"], public_key=env["key"].public_key(), database_url="postgresql://yok",
                      state_dir=str(state_dir or env["tmp"] / f"state-{body['agent_id'][:8]}"), consumer_enabled=False)
    return Agent(cfg, ClientTransport(env["app"], body["token"]), connect=lambda: pytest.fail("veritabanı gerekmez"))


def age(env, agent_id, issued_days_ago, lifetime_days=90):
    with psycopg.connect(env["url"]) as conn:
        conn.execute("UPDATE orc.agent SET token_issued_at = now() - make_interval(days => %s), "
                     "token_expires_at = now() - make_interval(days => %s) + make_interval(days => %s) WHERE id = %s",
                     (issued_days_ago, issued_days_ago, lifetime_days, agent_id))


def agent_row(env, agent_id):
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM orc.agent WHERE id = %s", (agent_id,)).fetchone()


def hello_with(env, token):
    t = ClientTransport(env["app"], token)
    return t.request("POST", "/agent/v1/hello", {"version": "test", "capabilities": {}})


def test_fresh_token_is_not_renewed_and_lifetime_comes_from_setting(env):
    body = register(env)
    row = agent_row(env, body["agent_id"])
    assert (row["token_expires_at"] - row["token_issued_at"]).days == 90 and row["next_token_hash"] is None
    agent = make_agent(env, body)
    out = agent.hello()
    assert out["token"]["renew"] is False and out["token"]["days_left"] in (89, 90)
    assert agent.once(catalog=False) == {"catalog": None, "jobs": []}
    assert agent.transport.token == body["token"] and agent_row(env, body["agent_id"])["token_rotations"] == 0
    listed = env["admin"].get("/api/agents").json()["items"][0]
    assert listed["token_days_left"] in (89, 90) and listed["token_rotations"] == 0 and "token_hash" not in listed


def test_agent_renews_in_last_third_and_old_token_dies(env):
    body = register(env)
    agent = make_agent(env, body)
    age(env, body["agent_id"], 61)                                 # 90 günün 61'i geçti: son üçte bir
    agent.once(catalog=False)
    new = agent.transport.token
    assert new != body["token"] and new.startswith("esmag_")
    assert agent.state.get("token")["token"] == new                 # önce kalıcı kayıt
    row = agent_row(env, body["agent_id"])
    # Yeni belirteç ilk kullanımda (aynı turdaki iş çekişi) asıl belirteç oldu; eskisi geçersiz.
    assert row["token_rotations"] == 1 and row["next_token_hash"] is None and row["token_hint"] == new[-4:]
    assert (row["token_expires_at"] - row["token_issued_at"]).days == 90
    with pytest.raises(TransportError) as exc:
        hello_with(env, body["token"])
    assert exc.value.status == 401
    assert agent.hello()["token"]["renew"] is False
    # Ajan yeniden başlar: belirteç durum dosyasından gelir (ayar dosyasındaki eski belirteç değişmedi).
    restarted = make_agent(env, body, state_dir=agent.cfg.state_dir)
    assert restarted.transport.token == new and restarted.hello()["agent_id"] == body["agent_id"]
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        actions = [r["action"] for r in conn.execute(
            "SELECT action FROM orc.audit_event WHERE object_type = 'agent' ORDER BY id")]
        text = "\n".join(r["t"] for r in conn.execute("SELECT t::text AS t FROM orc.audit_event t"))
    assert actions[-2:] == ["agent_token_requested", "agent_token_rotated"]
    assert new not in text and body["token"] not in text           # belirteç denetim izine düşmez


def test_interrupted_renewal_keeps_old_token_and_last_request_wins(env):
    body = register(env)
    age(env, body["agent_id"], 70)
    t = ClientTransport(env["app"], body["token"])
    first = t.request("POST", "/agent/v1/token/rotate", {})["token"]       # yanıt ajana ulaşmadı varsayalım
    assert hello_with(env, body["token"])["token"]["renew"] is True       # eski belirteç hâlâ geçerli
    second = t.request("POST", "/agent/v1/token/rotate", {})["token"]
    with pytest.raises(TransportError):
        hello_with(env, first)                                            # kullanılmamış ilk istek geçersiz
    assert hello_with(env, second)["token"]["renew"] is False             # ikinci terfi etti
    with pytest.raises(TransportError):
        hello_with(env, body["token"])


def test_state_token_is_dropped_after_re_registration(env):
    body = register(env)
    agent = make_agent(env, body)
    age(env, body["agent_id"], 80)
    agent.once(catalog=False)
    assert agent.state.get("token")
    again = register(env)                                       # panelden yeniden kayıt; yeni belirteç dosyaya yazılır
    fresh = make_agent(env, {**again}, state_dir=agent.cfg.state_dir)
    assert fresh.transport.token == again["token"] and State(agent.cfg.state_dir).get("token") is None
    assert fresh.hello()["agent_id"] == again["agent_id"]


def test_expired_token_is_rejected_and_flagged(env):
    body = register(env)
    agent = make_agent(env, body)
    agent.hello()
    age(env, body["agent_id"], 80)
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        insights.refresh(conn)
        warn = conn.execute("SELECT severity, title FROM orc.suggestion WHERE kind = 'agent_token' AND status = 'open'"
                            ).fetchall()
    assert [w["severity"] for w in warn] == ["warning"] and "gün sonra bitiyor" in warn[0]["title"]
    age(env, body["agent_id"], 91)
    with pytest.raises(TransportError) as exc:
        agent.hello()
    assert exc.value.status == 401 and "süresi doldu" in exc.value.message
    with pytest.raises(TransportError):
        agent.transport.request("POST", "/agent/v1/token/rotate", {})       # süresi dolan belirteç yenilenemez
    with psycopg.connect(env["url"], row_factory=dict_row) as conn:
        insights.refresh(conn)
        rows = conn.execute("SELECT severity, status FROM orc.suggestion WHERE kind = 'agent_token' ORDER BY id"
                            ).fetchall()
    assert [(r["severity"], r["status"]) for r in rows] == [("warning", "resolved"), ("critical", "open")]


def test_malformed_rotation_answer_is_refused(env):
    body = register(env)
    agent = make_agent(env, body)

    class Liar(ClientTransport):
        def request(self, method, path, body=None):
            return {"token": "x"} if path.endswith("/token/rotate") else super().request(method, path, body)

    agent.transport = Liar(env["app"], body["token"])
    with pytest.raises(AgentError):
        agent.renew_token({"renew": True})
    assert agent.state.get("token") is None and agent.transport.token == body["token"]


def test_shorter_lifetime_applies_to_new_tokens(env):
    demo = base.TestClient(env["app"], base_url=base.BASE)
    base.login(demo, "demo.onayci", base.DEMO_PW)
    ch = env["admin"].post("/api/settings/agent_token/changes",
                           json={"value": {"lifetime_days": 30}, "reason": "Denetim: belirteç ömrü 30 gün"}).json()
    assert demo.post(f"/api/settings/changes/{ch['id']}/decision", json={"verdict": "approve"}).json()["status"] == "applied"
    row = agent_row(env, register(env)["agent_id"])
    assert (row["token_expires_at"] - row["token_issued_at"]).days == 30
