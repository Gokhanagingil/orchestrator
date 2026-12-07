"""İmza anahtarının kesintisiz yenilenmesi (ADR-0013).

Akış: sıradaki anahtar duyurulur (mevcut anahtarla imzalı güven bildirimi) → ajanlar alır ve bildirir → anahtar değişir,
eskisi emekliye ayrılır → ajanlar eskisini bırakır; emekli anahtarla imzalanmış iş bir daha uygulanmaz. Olumsuz durumlar:
bilinmeyen anahtarla imzalı bildirim, kendini emekliye ayıran imzalayan, bütün anahtarları geri çeken bildirim, eski
tarihli bildirim, işin yerine geçmeye çalışan bildirim, tutarsız sunucu ayarı. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from esm_agent import executor, keys
from esm_agent.config import AgentConfig
from esm_agent.errors import AgentError
from esm_agent.state import State
from esm_orchestrator.config import ConfigError, Settings, load_signing_keys
from esm_orchestrator.core import signing

AGENT = "6f1c2d3e-0000-4000-8000-000000000001"


def cfg_for(tmp_path, public, app="grc", env="uretim"):
    return AgentConfig(agent_id=AGENT, app=app, env=env, orchestrator_url="https://orc.test", token="esmag_x" * 7,
                       public_key=public, database_url="postgresql://yok", state_dir=str(tmp_path / "state"))


def job(key, **over):
    now = datetime.now(UTC)
    return signing.sign(key, {"job_id": str(uuid.uuid4()), "request_id": 1, "agent_id": AGENT, "app": "grc",
                              "env": "uretim", "kind": "create", "phase_index": 0, "side": "consumer", "step": "x",
                              "ops": [], "issued_at": now.isoformat(),
                              "expires_at": (now + timedelta(minutes=5)).isoformat(), **over})


def statement(signer, keys_, retired=(), now=None, app="grc"):
    return signing.trust_statement(signer, agent_id=AGENT, app=app, env="uretim", keys=list(keys_), retired=list(retired),
                                   now=now)


def fp(k):
    return signing.key_fingerprint(k)


# --- çekirdek ----------------------------------------------------------------------------------------------------------

def test_verify_any_reports_signer_and_rejects_unknown_key():
    a, b, c = (signing.new_private_key() for _ in range(3))
    env_ = job(b)
    payload, signer = signing.verify_any({fp(a): a.public_key(), fp(b): b.public_key()}, env_, agent_id=AGENT)
    assert signer == fp(b) and payload["app"] == "grc"
    with pytest.raises(signing.SignatureError, match="imza doğrulanamadı"):
        signing.verify_any({fp(a): a.public_key(), fp(c): c.public_key()}, env_, agent_id=AGENT)
    with pytest.raises(signing.SignatureError, match="başka bir ajana"):          # imza doğru ama hedef yanlış
        signing.verify_any({fp(b): b.public_key()}, env_, agent_id="baska-ajan")


def test_trust_statement_content_is_checked():
    a, b = signing.new_private_key(), signing.new_private_key()
    payload = statement(a, [a, b], retired=["0000:1111:2222:3333"])["payload"]
    found, retired, _ = signing.read_trust(payload)
    assert set(found) == {fp(a), fp(b)} and retired == {"0000:1111:2222:3333"}
    for bad in ({"kind": "job"}, {"keys": []}, {"keys": [payload["keys"][0]] * 5}, {"retired": ["kotu"]},
                {"keys": [{"fingerprint": fp(a), "public_key": payload["keys"][1]["public_key"]}]},
                {"keys": [{"fingerprint": fp(a), "public_key": "bozuk"}]}):
        with pytest.raises(signing.SignatureError):
            signing.read_trust({**payload, **bad})


def test_statement_is_not_a_job_and_job_is_not_a_statement(tmp_path):
    a = signing.new_private_key()
    cfg = cfg_for(tmp_path, a.public_key())
    with pytest.raises(AgentError, match="iş değil"):
        executor.verify(cfg, statement(a, [a]))
    with pytest.raises(AgentError, match="güven bildirimi değil"):
        keys.apply_statement(cfg, State(cfg.state_dir), job(a))


# --- ajan --------------------------------------------------------------------------------------------------------------

def test_agent_learns_next_key_then_retires_old_one(tmp_path):
    a, b = signing.new_private_key(), signing.new_private_key()
    cfg = cfg_for(tmp_path, a.public_key())
    state = State(cfg.state_dir)
    with pytest.raises(AgentError):
        executor.verify(cfg, job(b), state)                                    # henüz güvenilmiyor
    # 1) Duyuru: A ile imzalı bildirim B'yi ekler.
    assert keys.apply_statement(cfg, state, statement(a, [a, b]))["added"] == [fp(b)]
    assert set(keys.trusted(cfg, state)) == {fp(a), fp(b)}
    assert executor.verify(cfg, job(b), state) and executor.verify(cfg, job(a), state)
    assert keys.apply_statement(cfg, state, statement(a, [a, b])) is None     # değişiklik yok
    # 2) Değişim: B ile imzalı bildirim A'yı emekliye ayırır (A ayardaki sabit anahtar olsa da).
    out = keys.apply_statement(cfg, state, statement(b, [b], retired=[fp(a)]))
    assert out == {"added": [], "removed": [fp(a)], "trusted": [fp(b)]}
    with pytest.raises(AgentError, match="imza doğrulanamadı"):
        executor.verify(cfg, job(a), state)                                    # emekli anahtarla iş uygulanmaz
    # 3) Ajan yeniden başlar: durum dosyasından aynı küme; A ile imzalı eski bildirim de artık kabul edilmez.
    again = State(cfg.state_dir)
    assert set(keys.trusted(cfg, again)) == {fp(b)}
    with pytest.raises(AgentError):
        keys.apply_statement(cfg, again, statement(a, [a]))


def test_hostile_or_stale_statements_change_nothing(tmp_path):
    a, b, x = (signing.new_private_key() for _ in range(3))
    cfg = cfg_for(tmp_path, a.public_key())
    state = State(cfg.state_dir)
    with pytest.raises(AgentError, match="reddedildi"):
        keys.apply_statement(cfg, state, statement(x, [x]))                   # bilinmeyen anahtarla imzalı
    with pytest.raises(AgentError, match="başka bir uygulama"):
        keys.apply_statement(cfg, state, statement(a, [a, x], app="itsm"))
    # İmzalayan kendini emekliye ayıramaz; yalnız ondan başka anahtar yoksa küme boşalmaz.
    out = keys.apply_statement(cfg, state, statement(a, [a], retired=[fp(a)]))
    assert out is None and set(keys.trusted(cfg, state)) == {fp(a)}
    # Daha eski tarihli bildirim yenisinin yerine geçmez.
    now = datetime.now(UTC)
    keys.apply_statement(cfg, state, statement(a, [a, b], now=now))
    assert keys.apply_statement(cfg, state, statement(a, [a], now=now - timedelta(minutes=1))) is None
    assert fp(b) in keys.trusted(cfg, state)
    # Bildirim listesi yetkilidir: listede olmayan öğrenilmiş anahtar düşer, ayardaki kalır.
    keys.apply_statement(cfg, state, statement(a, [a], now=now + timedelta(seconds=1)))
    assert set(keys.trusted(cfg, state)) == {fp(a)}


def test_empty_trust_set_is_refused(tmp_path):
    a, b = signing.new_private_key(), signing.new_private_key()
    cfg = cfg_for(tmp_path, a.public_key())
    state = State(cfg.state_dir)
    keys.apply_statement(cfg, state, statement(a, [a, b]))
    with pytest.raises(AgentError, match="bütün anahtarları"):
        keys.apply_statement(cfg, state, statement(b, [a], retired=[fp(a)]))  # A emekli, B listede yok: küme boşalırdı
    state.put(keys.STATE_KEY, {"keys": [], "retired": [fp(a)], "issued_at": None})      # elle bozulmuş durum
    with pytest.raises(AgentError, match="kalmadı"):
        executor.verify(cfg, job(a), state)


# --- sunucu ayarı ------------------------------------------------------------------------------------------------------

def test_server_key_settings_must_be_consistent(tmp_path):
    files = {}
    for name in ("a", "b"):
        k = signing.new_private_key()
        p = tmp_path / f"{name}.key"
        p.write_bytes(signing.private_pem(k))
        p.chmod(0o600)
        files[name] = (str(p), fp(k))
    base = Settings(database_url="postgresql://x", signing_key_file=files["a"][0])
    cur, nxt, retired = load_signing_keys(Settings(**{**base.__dict__, "signing_key_next_file": files["b"][0],
                                                     "signing_keys_retired": ("0000:1111:2222:3333",)}))
    assert fp(cur) == files["a"][1] and fp(nxt) == files["b"][1] and retired == ("0000:1111:2222:3333",)
    for bad in ({"signing_key_next_file": files["a"][0]}, {"signing_keys_retired": (files["a"][1],)},
                {"signing_key_next_file": files["b"][0], "signing_keys_retired": (files["b"][1],)},
                {"signing_key_file": None, "signing_key_next_file": files["b"][0]}):
        with pytest.raises(ConfigError):
            load_signing_keys(Settings(**{**base.__dict__, **bad}))
    from esm_orchestrator.config import from_env
    env = {"ORC_MODE": "development", "ORC_DATABASE_URL": "postgresql://x"}
    assert from_env({**env, "ORC_SIGNING_KEYS_RETIRED": " ABCD:0000:1111:2222 ,abcd:0000:1111:2222"}
                    ).signing_keys_retired == ("abcd:0000:1111:2222",)
    with pytest.raises(ConfigError, match="parmak izi"):
        from_env({**env, "ORC_SIGNING_KEYS_RETIRED": "abcd"})


# --- uçtan uca: orkestratör API'si + ajan (PostgreSQL) -----------------------------------------------------------------

@pytest.mark.skipif(not __import__("conftest").PG_URL, reason="ORC_TEST_PG yok")
def test_rotation_end_to_end_through_the_api(orc_db, tmp_path):
    import test_api as base
    from esm_agent.runner import Agent
    from test_e2e import ClientTransport

    base.seed(orc_db)
    paths = {}
    for name in ("a", "b"):
        k = signing.new_private_key()
        p = tmp_path / f"{name}.key"
        p.write_bytes(signing.private_pem(k))
        p.chmod(0o600)
        paths[name] = (str(p), k)
    a, b = paths["a"][1], paths["b"][1]
    pool = base.make_pool(orc_db, min_size=1, max_size=4)

    def server(**keys_):
        app = base.create_app(base.Settings(database_url=orc_db, mode="development", public_url=base.BASE,
                                            allow_demo=True, **keys_), pool)
        admin = base.TestClient(app, base_url=base.BASE)
        base.login(admin, "yonetici", base.ADMIN_PW)
        return app, admin

    try:
        app1, admin = server(signing_key_file=paths["a"][0])
        assert admin.get("/api/signing-keys").json()["stage"] == "steady"
        reg = admin.post("/api/apps/grc/instances/uretim/agent").json()
        cfg = AgentConfig(agent_id=reg["agent_id"], app="grc", env="uretim", orchestrator_url=base.BASE,
                          token=reg["token"], public_key=signing.load_public(reg["orchestrator_public_key"].encode()),
                          database_url="postgresql://yok", state_dir=str(tmp_path / "state"), consumer_enabled=False)
        agent = Agent(cfg, ClientTransport(app1, reg["token"]))
        agent.hello()

        # 1) Duyuru. Eski sürüm bir ajan (güvendiği anahtarları bildirmiyor) yenilemeyi bekletir.
        app2, admin = server(signing_key_file=paths["a"][0], signing_key_next_file=paths["b"][0])
        agent.transport = ClientTransport(app2, agent.transport.token)
        old = admin.post("/api/apps/evren/instances/uretim/agent").json()
        ClientTransport(app2, old["token"]).request("POST", "/agent/v1/hello", {"version": "0.0.9", "capabilities": {}})
        agent.hello()
        assert fp(b) in keys.trusted(cfg, agent.state)
        agent.hello()                                                  # bildirim bir sonraki merhabada orkestratörde
        r = admin.get("/api/signing-keys").json()
        assert (r["stage"], r["next"], r["active"], r["waiting"], r["ready"]) == ("announcing", fp(b), 2, 1, False)
        assert {x["app"]: x["trusts_next"] for x in r["agents"]} == {"evren": False, "grc": True}
        assert "BEGIN" not in str(r)                                   # gizli anahtar hiç dönmez
        assert admin.delete(f"/api/agents/{old['agent_id']}").status_code == 200
        assert admin.get("/api/signing-keys").json()["ready"] is True

        # 2) Değişim: B imzalar, A emekli. Ajan B'ye zaten güveniyor; A'yı bırakır.
        app3, admin = server(signing_key_file=paths["b"][0], signing_keys_retired=(fp(a),))
        agent.transport = ClientTransport(app3, agent.transport.token)
        agent.hello()
        assert set(keys.trusted(cfg, agent.state)) == {fp(b)}
        assert admin.get("/api/signing-keys").json()["ready"] is False          # orkestratör henüz eski bildirimi görüyor
        agent.hello()
        r = admin.get("/api/signing-keys").json()
        assert (r["stage"], r["retired"], r["ready"]) == ("retiring", [fp(a)], True)
        now = datetime.now(UTC)
        payload = {"job_id": str(uuid.uuid4()), "agent_id": cfg.agent_id, "app": "grc", "env": "uretim", "ops": [],
                   "expires_at": (now + timedelta(minutes=5)).isoformat()}
        assert executor.verify(cfg, signing.sign(b, payload), agent.state)
        with pytest.raises(AgentError, match="imza doğrulanamadı"):
            executor.verify(cfg, signing.sign(a, payload), agent.state)
        new = admin.post("/api/apps/evren/instances/uretim/agent").json()        # yeni kayıt yeni anahtarı alır
        assert new["key_fingerprint"] == fp(b)
        _, plain = server()
        assert plain.get("/api/signing-keys").json() == {"configured": False}
    finally:
        pool.close()
