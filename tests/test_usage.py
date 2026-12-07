"""Kullanım ölçümü (ADR-0020): ajan örneklemesi, SQL şablonları, rapor doğrulaması, bağlantı görünümü ve "okunmayan
bağlantı" önerisi. Gerçek postgres_fdw ile uçtan uca akış: tests/test_e2e.py."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from conftest import requires_pg
from esm_agent import usage as agent_usage
from esm_agent.config import AgentConfig, ProducerConfig
from esm_agent.state import State
from esm_orchestrator.core import names, sqlgen
from esm_orchestrator.services import usage

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        return _Rows(self.rows)


def _cfg(tmp_path, adapter="generic") -> AgentConfig:
    return AgentConfig(agent_id="a", app="grc", env="uretim", orchestrator_url="https://orc.test", token="t",
                       public_key=None, database_url="postgresql://x", state_dir=str(tmp_path / "state"),
                       consumer_enabled=False, producer=ProducerConfig(enabled=True, adapter=adapter))


def test_agent_sample_keeps_last_read_and_restarts_observation_on_gaps(tmp_path):
    cfg, state = _cfg(tmp_path), State(str(tmp_path / "state"))
    row = {"role": "esm_share_itsm", "visible": True, "sessions": 2, "last_read": NOW - timedelta(minutes=3)}
    conn = FakeConn([row])
    first = agent_usage.sample(cfg, conn, state, now=NOW)
    query, params = conn.calls[0]
    assert params == (names.PROBE_APPLICATION, "esm_share_", agent_usage.MAX_ROLES)      # yoklama sayılmaz
    assert "query" not in query.replace("query_start", "") and "client_addr" not in query  # sorgu metni okunmaz
    assert first["roles"]["esm_share_itsm"] == {"visible": True, "sessions": 2, "since": NOW.isoformat(),
                                                "last_read": (NOW - timedelta(minutes=3)).isoformat()}
    # Tüketici oturumu kapandı: son okuma geri gitmez, gözlem sürer.
    later = agent_usage.sample(cfg, FakeConn([{**row, "sessions": 0, "last_read": None}]), state,
                               now=NOW + timedelta(minutes=1))
    assert later["roles"]["esm_share_itsm"]["last_read"] == first["roles"]["esm_share_itsm"]["last_read"]
    assert later["roles"]["esm_share_itsm"]["since"] == NOW.isoformat()
    # Ajan 7 saat çalışmadı: "N gündür okunmadı" kesintisiz gözlem ister; gözlem yeniden başlar.
    gap = NOW + timedelta(hours=7, minutes=1)
    after = agent_usage.sample(cfg, FakeConn([{**row, "sessions": 0, "last_read": None}]), state, now=gap)
    assert after["roles"]["esm_share_itsm"]["since"] == gap.isoformat()
    # Görünürlük gitti (üyelik kaldırıldı): zaman gönderilmez, gözlem kesilir; geri gelince yeniden başlar.
    hidden = agent_usage.sample(cfg, FakeConn([{**row, "visible": False, "last_read": None}]), state,
                                now=gap + timedelta(minutes=1))
    assert hidden["roles"]["esm_share_itsm"]["since"] is None and hidden["roles"]["esm_share_itsm"]["visible"] is False
    back = agent_usage.sample(cfg, FakeConn([row]), state, now=gap + timedelta(minutes=2))
    assert back["roles"]["esm_share_itsm"]["since"] == (gap + timedelta(minutes=2)).isoformat()
    rep = agent_usage.report(cfg, state)
    assert rep["v"] == 1 and rep["interval_seconds"] == 60 and rep["roles"][0]["role"] == "esm_share_itsm"
    assert agent_usage.role_prefix(_cfg(tmp_path, "evren")) == "evren_share_"


def test_agent_sample_failure_does_not_stop_the_agent(tmp_path):
    import psycopg

    class Broken:
        def execute(self, *_a):
            raise psycopg.errors.InsufficientPrivilege("izin yok")

    cfg, state = _cfg(tmp_path), State(str(tmp_path / "state"))
    assert agent_usage.try_sample(cfg, Broken(), state) is False
    assert agent_usage.report(cfg, state)["roles"] == []


def test_sql_templates_for_observer_membership_and_probe_tag():
    def text(stmts):
        return [s.as_string(None) for s in stmts]
    assert text(sqlgen.share_role_observer("esm_share_itsm", 160004)) == [
        'GRANT "esm_share_itsm" TO CURRENT_USER WITH INHERIT TRUE, SET FALSE']
    assert text(sqlgen.share_role_observer("esm_share_itsm", 150008)) == ['GRANT "esm_share_itsm" TO CURRENT_USER']
    assert sqlgen.probe_tag().as_string(None) == (
        "SELECT set_config('postgres_fdw.application_name', 'esm-agent-yoklama', true)")


def test_config_bounds_usage_interval(tmp_path):
    from esm_agent.config import ConfigError, load
    from test_agent import _files, _yaml
    files = _files(tmp_path)
    with pytest.raises(ConfigError, match="usage_seconds"):
        load(_yaml(tmp_path, files, intervals={"usage_seconds": 5}))
    assert load(_yaml(tmp_path, files)).usage_seconds == 60
    assert load(_yaml(tmp_path, files, intervals={"usage_seconds": 120})).usage_seconds == 120


def test_report_validation_ignores_malformed_items():
    report = {"v": 1, "roles": [
        {"role": "esm_share_itsm", "visible": True, "sessions": 3, "last_read": (NOW - timedelta(hours=1)).isoformat(),
         "since": (NOW - timedelta(days=2)).isoformat()},
        {"role": "kötü ad; DROP", "visible": True},                                   # geçersiz tanımlayıcı
        {"role": "esm_share_ppm", "visible": "evet"},                                 # tip yanlış
        {"role": "esm_share_crm", "visible": True, "sessions": True, "last_read": (NOW + timedelta(days=1)).isoformat()},
        {"role": "esm_share_hr", "visible": True, "last_read": "2026-12-07T10:00:00"},  # saat dilimi yok
        {"role": "esm_share_x", "visible": False, "last_read": NOW.isoformat(), "since": NOW.isoformat()},
    ]}
    clean = usage._clean(report, NOW)
    assert set(clean) == {"esm_share_itsm", "esm_share_crm", "esm_share_hr", "esm_share_x"}
    assert clean["esm_share_itsm"]["sessions"] == 3
    assert clean["esm_share_crm"] == {"visible": True, "sessions": 0, "last_read_at": None, "observed_since": None}
    assert clean["esm_share_hr"]["last_read_at"] is None
    assert clean["esm_share_x"]["last_read_at"] is None and clean["esm_share_x"]["observed_since"] is None
    assert usage._clean({"v": 2, "roles": []}, NOW) == {} and usage._clean("x", NOW) == {}


def _row(**kw):
    base = {"subscription_id": 1, "visible": True, "sessions": 0, "last_read_at": None,
            "observed_since": NOW - timedelta(days=40), "reported_at": NOW - timedelta(minutes=5)}
    return {**base, **kw}


def test_brief_states_and_idle_rule():
    def brief(**kw):
        return usage.brief(None, {"id": 1}, _row(**kw), NOW)
    assert brief(visible=False)["state"] == "hidden"
    assert brief(reported_at=NOW - timedelta(days=2))["state"] == "stale"
    seen = brief(last_read_at=NOW - timedelta(days=35))
    assert seen["state"] == "seen" and seen["days"] == 35 and seen["observed_days"] == 40
    assert usage.idle(seen, 30) and not usage.idle(seen, 36)
    assert not usage.idle(brief(last_read_at=NOW - timedelta(days=2)), 30)
    never = brief()
    assert never["state"] == "not_seen" and usage.idle(never, 30)
    assert not usage.idle(brief(observed_since=NOW - timedelta(days=10)), 30)      # gözlem kısa: karar verilmez
    assert not usage.idle(brief(visible=False), 30) and not usage.idle(brief(reported_at=NOW - timedelta(days=3)), 30)


@requires_pg
def test_ingest_view_and_idle_suggestion(orc_db):
    psycopg = pytest.importorskip("psycopg")
    from psycopg.rows import dict_row

    from esm_orchestrator.config import Settings
    from esm_orchestrator.services import catalog, insights
    from esm_orchestrator.store.db import make_pool
    from test_api import ADMIN_PW, DEMO_PW, SPEC, client, login, seed

    seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    env = {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url="https://orc.test", allow_demo=True)}
    try:
        admin, demo = client(env), client(env)
        login(admin, "yonetici", ADMIN_PW)
        login(demo, "demo.onayci", DEMO_PW)
        rid = admin.post("/api/requests", json={"kind": "create", "spec": SPEC}).json()["id"]
        assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"}).status_code == 200
        sub_id = admin.get(f"/api/requests/{rid}").json()["subscription_id"]
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:          # ajan uygulamış gibi (gerçek akış: e2e)
            conn.execute("UPDATE orc.change_request SET status = 'done', finished_at = now() WHERE id = %s", (rid,))
            conn.execute("UPDATE orc.subscription SET status = 'active', applied_spec = spec, health = 'ok' WHERE id = %s",
                         (sub_id,))
        assert admin.get(f"/api/subscriptions/{sub_id}").json()["usage"] == {"state": "unknown"}

        def ingest(*items):
            with psycopg.connect(orc_db, row_factory=dict_row) as conn:
                inst = catalog.find_instance(conn, "evren", "uretim")
                return usage.ingest(conn, inst, {"v": 1, "roles": list(items)})

        def suggestions():
            with psycopg.connect(orc_db, row_factory=dict_row) as conn:
                insights.refresh(conn)
                return conn.execute("SELECT * FROM orc.suggestion WHERE kind = 'idle_subscription' AND status = 'open'"
                                    ).fetchall()

        def backdate(last_days, since_days):
            with psycopg.connect(orc_db) as conn:
                conn.execute("UPDATE orc.subscription_usage SET last_read_at = now() - make_interval(days => %s), "
                             "observed_since = now() - make_interval(days => %s) WHERE subscription_id = %s",
                             (last_days, since_days, sub_id))

        now = datetime.now(UTC)
        role = names.producer_role("grc", names.EVREN_ROLE_PREFIX)               # Evren'de giriş rolü: evren_share_grc
        assert ingest({"role": role, "visible": True, "sessions": 1, "last_read": (now - timedelta(hours=1)).isoformat(),
                       "since": (now - timedelta(days=2)).isoformat()},
                      {"role": "evren_share_baska", "visible": True, "sessions": 9}) == 1   # bağlantısı olmayan rol
        u = admin.get(f"/api/subscriptions/{sub_id}").json()["usage"]
        assert u["state"] == "seen" and u["days"] == 0 and u["sessions"] == 1 and u["observed_days"] == 2
        ingest({"role": role, "visible": True, "sessions": 0, "last_read": (now - timedelta(days=5)).isoformat(),
                "since": (now - timedelta(days=2)).isoformat()})
        assert admin.get(f"/api/subscriptions/{sub_id}").json()["usage"]["days"] == 0          # son okuma geri gitmez
        assert suggestions() == []

        # 40 gündür izleniyor, 35 gündür okunmuyor: bilgi düzeyinde kesme önerisi.
        backdate(35, 40)
        sug = suggestions()
        assert len(sug) == 1 and sug[0]["severity"] == "info" and sug[0]["action"] == {"type": "revoke"}
        assert sug[0]["subscription_id"] == sub_id and "35 gündür okunmuyor" in sug[0]["title"]
        assert "kısa süren oturumlar" in sug[0]["body"] and sug[0]["app"] == "grc"
        # Gözlem kısa ya da ölçüm görünmez ya da eski: "okunmuyor" denmez.
        backdate(35, 10)
        assert suggestions() == []
        backdate(35, 40)
        ingest({"role": role, "visible": False, "sessions": 0})
        assert admin.get(f"/api/subscriptions/{sub_id}").json()["usage"]["state"] == "hidden" and suggestions() == []
        ingest({"role": role, "visible": True, "sessions": 0, "since": (now - timedelta(days=45)).isoformat()})
        with psycopg.connect(orc_db) as conn:
            conn.execute("UPDATE orc.subscription_usage SET reported_at = now() - interval '2 days'")
        assert admin.get(f"/api/subscriptions/{sub_id}").json()["usage"]["state"] == "stale" and suggestions() == []
        ingest({"role": role, "visible": True, "sessions": 0, "since": (now - timedelta(days=45)).isoformat()})
        assert len(suggestions()) == 1
        # Açık talep varken öneri tekrarlanmaz (eylem zaten sürüyor).
        r = admin.post("/api/requests", json={"kind": "rotate", "subscription_id": sub_id, "justification": "Yenileme"})
        assert r.status_code == 201, r.text
        assert suggestions() == []
        # Eşik panelden dört gözle değişir (ADR-0011); öntanımlı 30 gün.
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            assert insights.settings(conn)["idle_subscription_days"] == 30
    finally:
        pool.close()
