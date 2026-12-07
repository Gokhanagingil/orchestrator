"""Ajan istemci sertifikası (ADR-0021), birim düzeyi: konu adından CN, politika kararı, vekil başlık süzgeci, ajan ayarı,
sertifika bilgisi ve taşıma. PostgreSQL gerektirenler: kimlik doğrulamada bağlama, kayıt, denetim izi, ayarın dört gözü,
bitiş önerisi. Gerçek TLS ile uçtan uca deneme ``test_mtls.py``'de. Veriler sentetiktir."""
from __future__ import annotations

import asyncio
import json
import os
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import pki
from conftest import requires_pg
from esm_agent import certinfo
from esm_agent.config import ConfigError, load
from esm_agent.transport import HttpTransport
from esm_orchestrator.api import proxy
from esm_orchestrator.core import clientcert
from test_agent import _files, cfg

GRC_DN = "CN=esm-agent.grc.uretim,O=Deneme Kurumu,C=TR"
ON = {"bind": True, "required": False}
REQUIRED = {"bind": False, "required": True}
OFF = {"bind": False, "required": False}


# --- konu adı ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("dn", "cn"), [
    (GRC_DN, "esm-agent.grc.uretim"),
    ("C=TR,O=Kurum,CN=esm-agent.grc.uretim", "esm-agent.grc.uretim"),            # sıra önemli değil
    ("cn = esm-agent.grc.uretim , O=Kurum", "esm-agent.grc.uretim"),
    ("CN=esm-agent.grc.uretim\\,CN=sahte,O=Kurum", "esm-agent.grc.uretim,CN=sahte"),  # kaçışlı virgül tek değerdir
    ("O=Kurum\\, A.Ş.,CN=esm-agent.grc.uretim", "esm-agent.grc.uretim"),
    ("CN=esm-agent.grc.uretim+OU=x,O=Kurum", "esm-agent.grc.uretim"),            # çok değerli RDN
])
def test_cn_from_dn_reads_single_cn(dn, cn):
    assert clientcert.cn_from_dn(dn) == cn


@pytest.mark.parametrize("dn", [
    None, "", "O=Kurum,C=TR",                                                       # CN yok
    "CN=esm-agent.grc.uretim,CN=esm-agent.itsm.uretim",                            # iki CN: hangisi? eşleşme sayılmaz
    "CN=esm-agent.grc.uretim+CN=esm-agent.itsm.uretim",
    "CN=esm-agent.grc.uretim,bozuk",                                                # '=' yok
    "CN=esm-agent.grc.uretim\\",                                                    # yarım kaçış
    "CN=", "CN=" + "a" * 2000,                                                       # boş, çok uzun
])
def test_cn_from_dn_rejects_ambiguous_or_malformed(dn):
    assert clientcert.cn_from_dn(dn) is None


# --- politika kararı --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("policy", "verify", "dn", "ok", "status"), [
    (OFF, None, None, True, "none"),
    (OFF, "NONE", "", True, "none"),
    (OFF, "SUCCESS", GRC_DN, True, "bound"),
    (OFF, "SUCCESS", "CN=esm-agent.itsm.uretim", True, "mismatch"),     # kapalıyken yalnız kaydedilir
    (OFF, "FAILED:certificate has expired", "", True, "invalid"),
    (ON, None, None, True, "none"),                                       # eşleşmeli: sertifikasız ajan geçer
    (ON, "SUCCESS", GRC_DN, True, "bound"),
    (ON, "SUCCESS", "CN=esm-agent.itsm.uretim", False, "mismatch"),
    (ON, "SUCCESS", "CN=esm-agent.grc.test", False, "mismatch"),          # ortam da adın parçası
    (ON, "SUCCESS", "O=Kurum", False, "mismatch"),
    (ON, "FAILED:unable to get issuer certificate", "", False, "invalid"),
    (REQUIRED, None, None, False, "none"),
    (REQUIRED, "NONE", "", False, "none"),
    (REQUIRED, "SUCCESS", GRC_DN, True, "bound"),
    (REQUIRED, "SUCCESS", "CN=esm-agent.itsm.uretim", False, "mismatch"),  # zorunlu, eşleşmeyi de içerir
    (REQUIRED, "success", GRC_DN, False, "none"),                           # vekil değeri birebir
])
def test_check_matrix(policy, verify, dn, ok, status):
    v = clientcert.check(policy, verify, dn, "grc", "uretim")
    assert (v.ok, v.status) == (ok, status)
    assert v.ok or v.message


# --- vekil başlık süzgeci ---------------------------------------------------------------------------------------------

def _through(guard_trusted: str, peer: str, headers: dict[str, str]) -> tuple[dict[str, str], tuple]:
    seen: dict[str, object] = {}

    async def app(scope, receive, send):
        seen["headers"] = {k.decode(): v.decode() for k, v in scope["headers"]}
        seen["client"] = scope["client"]

    scope = {"type": "http", "client": (peer, 40000), "scheme": "http",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(proxy.wrap(app, guard_trusted)(scope, None, None))
    return seen["headers"], seen["client"]


def test_guard_strips_certificate_headers_from_untrusted_peer():
    spoof = {"X-ESM-Client-Verify": "SUCCESS", "X-ESM-Client-DN": GRC_DN, "X-Forwarded-For": "10.9.9.9",
             "Authorization": "Bearer esmag_x"}
    headers, client = _through("172.30.0.1", "10.0.0.5", spoof)
    assert clientcert.VERIFY_HEADER not in headers and clientcert.DN_HEADER not in headers
    assert headers["authorization"] == "Bearer esmag_x" and client == ("10.0.0.5", 40000)   # X-Forwarded-For da yok sayılır
    # Güvenilen vekilden gelince ikisi de geçer; istemci adresi X-Forwarded-For'dan (uvicorn ara katmanı).
    headers, client = _through("172.30.0.1", "172.30.0.1", spoof)
    assert headers[clientcert.VERIFY_HEADER] == "SUCCESS" and headers[clientcert.DN_HEADER] == GRC_DN
    assert client[0] == "10.9.9.9"
    headers, _ = _through("10.0.0.0/8, 192.168.1.1", "10.20.30.40", spoof)                # CIDR
    assert headers[clientcert.VERIFY_HEADER] == "SUCCESS"


def test_trusted_hosts_parsing():
    t = proxy.TrustedHosts("172.30.0.1, 10.0.0.0/8, ::1, unix-soket")
    assert "172.30.0.1" in t and "10.1.2.3" in t and "::1" in t and "unix-soket" in t
    assert "172.30.0.2" not in t and None not in t and "" not in t
    assert "203.0.113.9" in proxy.TrustedHosts("*")


# --- ajan ayarı, sertifika bilgisi, taşıma -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def ca(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")
    agents = pki.CA(d, "ajan-ca", "Deneme Ajan CA")
    return {"agents": agents, "grc": agents.issue("grc", "esm-agent.grc.uretim"),
            "itsm": agents.issue("itsm", "esm-agent.itsm.uretim"),
            "short": agents.issue("short", "esm-agent.grc.uretim", days=10)}


def _yaml(tmp_path: Path, orchestrator: dict) -> str:
    files = _files(tmp_path)
    doc = {"agent_id": "8b1d1f5e-1111-4c4c-9a9a-000000000001", "app": "grc", "env": "uretim",
           "orchestrator": {"url": "https://orc.kurum.local", "token_file": files["token"],
                            "public_key_file": files["pub"], **orchestrator},
           "database": {"url_file": files["db"]}}
    path = tmp_path / "agent.yaml"
    path.write_text(json.dumps(doc))
    return str(path)


def test_config_client_certificate_paths_and_key_permissions(tmp_path, ca):
    grc = ca["grc"]
    c = load(_yaml(tmp_path, {"client_cert_file": str(grc.cert), "client_key_file": str(grc.key)}))
    assert c.client_cert_file == str(grc.cert) and c.client_key_file == str(grc.key)
    assert "BEGIN" not in repr(c)                                   # anahtar içeriği ayarda tutulmaz, yalnız yol
    assert load(_yaml(tmp_path, {})).client_cert_file is None
    with pytest.raises(ConfigError, match="birlikte"):
        load(_yaml(tmp_path, {"client_cert_file": str(grc.cert)}))
    with pytest.raises(ConfigError, match="İstemci sertifikası dosyası"):
        load(_yaml(tmp_path, {"client_cert_file": str(tmp_path / "yok.crt"), "client_key_file": str(grc.key)}))
    loose = tmp_path / "gevsek.key"
    loose.write_bytes(grc.key.read_bytes())
    os.chmod(loose, 0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load(_yaml(tmp_path, {"client_cert_file": str(grc.cert), "client_key_file": str(loose)}))
    doc = json.loads(Path(_yaml(tmp_path, {"client_cert_file": str(grc.cert), "client_key_file": str(grc.key)})).read_text())
    doc["orchestrator"]["url"] = "http://127.0.0.1:8095"
    (tmp_path / "yerel.yaml").write_text(json.dumps(doc))
    with pytest.raises(ConfigError, match="https"):
        load(str(tmp_path / "yerel.yaml"))


def test_certinfo_reports_name_and_expiry(tmp_path, ca):
    info = certinfo.describe(cfg(tmp_path, client_cert_file=str(ca["grc"].cert), client_key_file=str(ca["grc"].key)))
    assert info["cn"] == info["expected_cn"] == "esm-agent.grc.uretim" and 88 <= info["days_left"] <= 90
    assert datetime.fromisoformat(info["not_after"]).tzinfo is not None
    other = certinfo.describe(cfg(tmp_path, client_cert_file=str(ca["itsm"].cert), client_key_file=str(ca["itsm"].key)))
    assert other["cn"] == "esm-agent.itsm.uretim" != other["expected_cn"]
    assert certinfo.describe(cfg(tmp_path)) is None
    bad = tmp_path / "bozuk.crt"
    bad.write_text("sertifika değil")
    assert certinfo.describe(cfg(tmp_path, client_cert_file=str(bad), client_key_file=str(ca["grc"].key))) is None


def test_agent_reports_certificate_in_capabilities(tmp_path, ca, caplog):
    from esm_agent.runner import Agent
    a = Agent(cfg(tmp_path, client_cert_file=str(ca["short"].cert), client_key_file=str(ca["short"].key)), transport=None)
    caps = a.capabilities()["client_cert"]
    assert caps["cn"] == "esm-agent.grc.uretim" and set(caps) == {"cn", "not_after"}
    assert "gün sonra bitiyor" in caplog.text                       # 30 günden az: ajan günlüğe uyarı yazar
    assert Agent(cfg(tmp_path), transport=None).capabilities()["client_cert"] is None


def test_transport_loads_client_certificate_only_over_https(ca):
    t = HttpTransport("https://orc.kurum.local", "esmag_x", client_cert=(str(ca["grc"].cert), str(ca["grc"].key)))
    assert t.context is not None
    with pytest.raises(ssl.SSLError):                                # sertifika ile anahtar eşleşmiyor
        HttpTransport("https://orc.kurum.local", "esmag_x", client_cert=(str(ca["grc"].cert), str(ca["itsm"].key)))
    with pytest.raises(ValueError, match="https"):
        HttpTransport("http://127.0.0.1:8095", "esmag_x", client_cert=(str(ca["grc"].cert), str(ca["grc"].key)))


def test_agent_check_diagnoses_certificate_not_reaching_orchestrator(tmp_path, ca, capsys):
    from esm_agent.cli import _report_certificate
    with_cert = cfg(tmp_path, client_cert_file=str(ca["grc"].cert), client_key_file=str(ca["grc"].key))
    seen = {"status": "none", "label": "Sertifika yok", "cn": None, "expected_cn": "esm-agent.grc.uretim",
            "bind": True, "required": False}
    assert _report_certificate(with_cert, seen) == 1
    assert "orkestratöre ulaşmıyor" in capsys.readouterr().out          # vekil iletmiyor ya da yanlış dinleyici
    assert _report_certificate(cfg(tmp_path), seen) == 0                 # sertifikasız ajan için sorun değil
    assert _report_certificate(with_cert, {**seen, "status": "mismatch", "label": "Başka ajanın sertifikası",
                                           "cn": "esm-agent.itsm.uretim"}) == 1
    assert _report_certificate(with_cert, {**seen, "status": "bound", "label": "Eşleşiyor",
                                           "cn": "esm-agent.grc.uretim"}) == 0
    assert "mTLS ayarı: eşleşmeli" in capsys.readouterr().out
    assert _report_certificate(with_cert, None) == 0                      # eski orkestratör


# --- orkestratör: kimlik doğrulamada bağlama (PostgreSQL) ---------------------------------------------------------------

def _set_mtls(url: str, **value) -> None:
    import psycopg
    from psycopg.types.json import Jsonb
    with psycopg.connect(url) as conn:
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES ('agent_mtls', %s, 'test') "
                     "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (Jsonb({**OFF, **value}),))


def _hello(env, token, verify=None, dn=None):
    headers = {"Authorization": f"Bearer {token}"}
    if verify is not None:
        headers[clientcert.VERIFY_HEADER] = verify
    if dn is not None:
        headers[clientcert.DN_HEADER] = dn
    c = env["admin"].__class__(env["app"], base_url="https://orc.test")
    return c.post("/agent/v1/hello", json={"version": "test", "capabilities": {}}, headers=headers)


@requires_pg
def test_agent_auth_binds_certificate_and_records_it(orc_db, tmp_path):
    import psycopg
    from psycopg.rows import dict_row

    from test_agent_token import register
    env = _token_env(orc_db, tmp_path)
    try:
        grc, evren = register(env, "grc"), register(env, "evren")
        # Kapalı: her şey geçer, durum kaydedilir (geçişte hazırlık görünsün).
        assert _hello(env, grc["token"]).status_code == 200
        assert _hello(env, evren["token"], "SUCCESS", "CN=esm-agent.grc.uretim").status_code == 200
        rows = _agents(orc_db)
        assert rows[grc["agent_id"]]["client_cert_status"] == "none"
        assert rows[evren["agent_id"]]["client_cert_status"] == "mismatch"
        # Eşleşmeli: başka ajanın sertifikası reddedilir; ret ayrı bağlantıyla kaydedilir ve denetim izine düşer.
        _set_mtls(orc_db, bind=True)
        r = _hello(env, evren["token"], "SUCCESS", "CN=esm-agent.grc.uretim,O=Kurum")
        assert r.status_code == 403 and r.json()["error"]["code"] == "agent_certificate"
        assert "esm-agent.evren.uretim" in r.json()["error"]["message"]
        assert _hello(env, grc["token"]).status_code == 200                       # sertifikasız ajan hâlâ geçer
        assert _hello(env, grc["token"], "FAILED:certificate revoked", "").status_code == 403
        assert _hello(env, grc["token"], "SUCCESS", GRC_DN).status_code == 200
        # Zorunlu: sertifikasız ajan reddedilir.
        _set_mtls(orc_db, required=True)
        assert _hello(env, evren["token"]).status_code == 403
        assert _hello(env, grc["token"], "SUCCESS", GRC_DN).status_code == 200
        rows = _agents(orc_db)
        assert rows[grc["agent_id"]]["client_cert_status"] == "bound"
        assert rows[grc["agent_id"]]["client_cert_cn"] == "esm-agent.grc.uretim"
        assert rows[evren["agent_id"]]["client_cert_status"] == "none"
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            actions = [r["action"] for r in conn.execute(
                "SELECT action FROM orc.audit_event WHERE action LIKE 'agent_certificate%%' ORDER BY id")]
        assert "agent_certificate_rejected" in actions and "agent_certificate_changed" in actions
        # Aynı durum her istekte yeniden yazılmaz (denetim izi şişmez).
        before = len(actions)
        for _ in range(3):
            assert _hello(env, grc["token"], "SUCCESS", GRC_DN).status_code == 200
        with psycopg.connect(orc_db) as conn:
            after = conn.execute("SELECT count(*) FROM orc.audit_event WHERE action LIKE 'agent_certificate%%'").fetchone()[0]
        assert after == before
        listed = env["admin"].get("/api/agents").json()
        assert listed["mtls"] == {"bind": False, "required": True}
        assert {a["client_cert_status"] for a in listed["items"]} == {"bound", "none"}
    finally:
        env["pool"].close()


@requires_pg
def test_mtls_setting_is_four_eyed_and_turning_off_relaxes(orc_db):
    import psycopg
    from psycopg.rows import dict_row

    import test_api as base
    from esm_orchestrator.services import identity
    from test_governance import ADMIN2_PW, clients
    base.seed(orc_db)
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        identity.create_user(conn, "kurulum", username="yonetici2", display_name="İkinci Yönetici", roles=["admin"],
                             password=ADMIN2_PW, must_change=False)
    pool = base.make_pool(orc_db, min_size=1, max_size=4)
    env = {"url": orc_db, "pool": pool,
           "settings": base.Settings(database_url=orc_db, mode="development", public_url=base.BASE, allow_demo=True)}
    try:
        c = clients(env)
        on = c["yonetici"].post("/api/settings/agent_mtls/changes",
                                json={"value": {"bind": True, "required": True}, "reason": "Kurum PKI'si hazır"}).json()
        assert on["relaxes"] is False
        assert c["yonetici2"].post(f"/api/settings/changes/{on['id']}/decision",
                                   json={"verdict": "approve"}).json()["status"] == "applied"
        off = c["yonetici"].post("/api/settings/agent_mtls/changes",
                                 json={"value": {"bind": True, "required": False}, "reason": "Sertifika yenileme gecikti"}).json()
        assert off["relaxes"] is True
        assert c["yonetici2"].post(f"/api/settings/changes/{off['id']}/decision",
                                   json={"verdict": "approve"}).status_code == 403          # gevşetme: güvenlik onayı
        assert c["demo.onayci"].post(f"/api/settings/changes/{off['id']}/decision",
                                     json={"verdict": "approve"}).json()["status"] == "applied"
    finally:
        pool.close()


@requires_pg
def test_certificate_expiry_suggestion(orc_db, tmp_path):
    import psycopg
    from psycopg.rows import dict_row

    from esm_orchestrator.services import insights
    from test_agent_token import register
    env = _token_env(orc_db, tmp_path)
    try:
        body = register(env, "grc")
        now = datetime.now(UTC)

        def report(days, status="bound"):
            with psycopg.connect(orc_db, row_factory=dict_row) as conn:
                conn.execute("UPDATE orc.agent SET client_cert_status = %s, capabilities = %s WHERE id = %s",
                             (status, json.dumps({"client_cert": {"cn": "esm-agent.grc.uretim",
                                                                  "not_after": (now + timedelta(days=days)).isoformat()}}),
                              body["agent_id"]))
                insights.refresh(conn)
                return [(r["severity"], r["title"]) for r in insights.list_suggestions(conn)
                        if r["kind"] == "agent_cert"]

        assert report(60) == []
        assert [s for s, _ in report(20)] == ["warning"]
        assert [s for s, _ in report(3)] == ["critical"]
        assert "süresi doldu" in report(-1)[0][1]
        assert report(3, status="none") == []                      # kullanılmayan sertifika için öneri yok
        assert report(400) == []                                   # yenilendi: öneri kapanır
    finally:
        env["pool"].close()


def _token_env(orc_db, tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    import test_api as base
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
    return {"url": orc_db, "app": app, "admin": admin, "tmp": tmp_path, "key": key, "pool": pool}


def _agents(url):
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return {str(r["id"]): r for r in conn.execute("SELECT * FROM orc.agent")}
