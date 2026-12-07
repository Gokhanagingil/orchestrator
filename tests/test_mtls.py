"""Ajan istemci sertifikası, gerçek TLS ile uçtan uca (ADR-0021): yerel CA'lar, nginx ters vekili (TLS orada sonlanır,
istemci sertifikası ajan CA'sıyla ve CRL ile doğrulanır), uvicorn'da orkestratör (``serve`` ile aynı vekil sarmalı) ve
PostgreSQL. Ajan, gerçek taşıma katmanıyla (``HttpTransport``) bağlanır.

Denenenler: kapalı, eşleşmeli ve zorunlu kipler; başka ajanın sertifikası; sahte CA ve iptal edilmiş sertifika (vekil
reddeder); istemcinin gönderdiği sahte sertifika başlıkları (vekil ezer); vekil dışından gelen sahte başlıklar (orkestratör
siler). nginx yoksa atlanır; ``ORC_REQUIRE_NGINX=1`` iken atlanmaz (CI). Veriler sentetiktir.
"""
from __future__ import annotations

import http.client
import os
import shutil
import ssl
import subprocess
import threading
import time
from pathlib import Path

import pytest

import pki
from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from esm_agent.config import AgentConfig  # noqa: E402
from esm_agent.runner import Agent  # noqa: E402
from esm_agent.transport import HttpTransport, TransportError  # noqa: E402
from esm_orchestrator.api import proxy  # noqa: E402
from test_ui import _free_port  # noqa: E402

NGINX = shutil.which("nginx") or ("/usr/sbin/nginx" if Path("/usr/sbin/nginx").exists() else None)
if not NGINX and os.environ.get("ORC_REQUIRE_NGINX") != "1":
    pytest.skip("nginx yok (ORC_REQUIRE_NGINX=1 ile zorunlu)", allow_module_level=True)

NGINX_CONF = """
worker_processes 1;
daemon off;
pid {d}/nginx.pid;
error_log {d}/error.log warn;
events {{ worker_connections 64; }}
http {{
  access_log off;
  client_body_temp_path {d}/body; proxy_temp_path {d}/proxy; fastcgi_temp_path {d}/fastcgi;
  uwsgi_temp_path {d}/uwsgi; scgi_temp_path {d}/scgi;
  # Ajanlara ayrılmış dinleyici: yalnız /agent/; istemci sertifikası ajan CA'sıyla ve CRL ile doğrulanır.
  server {{
    listen 127.0.0.1:{agent_port} ssl;
    ssl_certificate {d}/sunucu.crt;
    ssl_certificate_key {d}/sunucu.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_client_certificate {d}/ajan-ca.crt;
    ssl_crl {d}/ajan-ca.crl;
    ssl_verify_client optional;
    ssl_verify_depth 1;
    location /agent/ {{
      proxy_pass http://127.0.0.1:{app_port};
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-For $remote_addr;
      proxy_set_header X-Forwarded-Proto https;
      proxy_set_header X-ESM-Client-Verify $ssl_client_verify;
      proxy_set_header X-ESM-Client-DN $ssl_client_s_dn;
    }}
    location / {{ return 404; }}
  }}
  # Panel dinleyicisi: istemci sertifikası istemez; başlıkları yine ezer (NONE), istemcinin gönderdiği geçmez.
  server {{
    listen 127.0.0.1:{ui_port} ssl;
    ssl_certificate {d}/sunucu.crt;
    ssl_certificate_key {d}/sunucu.key;
    location / {{
      proxy_pass http://127.0.0.1:{app_port};
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-For $remote_addr;
      proxy_set_header X-Forwarded-Proto https;
      proxy_set_header X-ESM-Client-Verify $ssl_client_verify;
      proxy_set_header X-ESM-Client-DN $ssl_client_s_dn;
    }}
  }}
}}
"""


@pytest.fixture
def stack(orc_db, tmp_path):
    import uvicorn

    from test_agent_token import register
    from test_clientcert import _token_env
    env = _token_env(orc_db, tmp_path)
    d = tmp_path / "vekil"
    d.mkdir()
    server_ca = pki.CA(d, "sunucu-ca", "Deneme Sunucu CA")
    server = server_ca.issue("sunucu", "localhost", server=True)
    agent_ca = pki.CA(d, "ajan-ca", "Deneme Ajan CA")
    rogue_ca = pki.CA(d, "sahte-ca", "Deneme Ajan CA")                 # aynı ad, başka anahtar
    certs = {"grc": agent_ca.issue("grc", "esm-agent.grc.uretim"),
             "evren": agent_ca.issue("evren", "esm-agent.evren.uretim"),
             "revoked": agent_ca.issue("iptal", "esm-agent.grc.uretim"),
             "rogue": rogue_ca.issue("sahte", "esm-agent.grc.uretim")}
    agent_ca.revoke(certs["revoked"])
    agent_ca.crl("ajan-ca")
    assert server.cert == d / "sunucu.crt"

    app_port, agent_port, ui_port = _free_port(), _free_port(), _free_port()
    uv = uvicorn.Server(uvicorn.Config(proxy.wrap(env["app"], "127.0.0.1"), host="127.0.0.1", port=app_port,
                                       log_level="warning", proxy_headers=False))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    conf = d / "nginx.conf"
    conf.write_text(NGINX_CONF.format(d=d, agent_port=agent_port, ui_port=ui_port, app_port=app_port))
    # -e: derlemedeki öntanımlı günlük yoluna (/var/log/nginx) yazma denemesi olmasın (CI root değil).
    test = subprocess.run([NGINX, "-t", "-e", str(d / "error.log"), "-p", str(d), "-c", str(conf)],  # noqa: S603
                          capture_output=True, text=True, check=False)
    assert test.returncode == 0, test.stderr
    ngx = subprocess.Popen([NGINX, "-e", str(d / "error.log"), "-p", str(d), "-c", str(conf)],  # noqa: S603
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if uv.started and _listening(agent_port) and _listening(ui_port):
                break
            time.sleep(0.1)
        assert uv.started and _listening(agent_port), (d / "error.log").read_text() if (d / "error.log").exists() else ""
        agents = {k: register(env, k) for k in ("grc", "evren")}
        yield {**env, "dir": d, "certs": certs, "server_ca": server_ca.issued.cert, "agents": agents,
               "agent_url": f"https://127.0.0.1:{agent_port}", "ui_port": ui_port, "agent_port": agent_port,
               "app_port": app_port}
    finally:
        ngx.terminate()
        ngx.wait(timeout=10)
        uv.should_exit = True
        thread.join(timeout=10)
        env["pool"].close()


def _listening(port: int) -> bool:
    import socket
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _mode(stack, **value) -> None:
    with psycopg.connect(stack["url"]) as conn:
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES ('agent_mtls', %s, 'test') "
                     "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                     (Jsonb({"bind": False, "required": False, **value}),))


def _agent(stack, who: str, cert: str | None):
    body = stack["agents"][who]
    pair = (str(stack["certs"][cert].cert), str(stack["certs"][cert].key)) if cert else None
    cfg = AgentConfig(agent_id=body["agent_id"], app=body["app"], env="uretim", orchestrator_url=stack["agent_url"],
                      token=body["token"], public_key=stack["key"].public_key(), database_url="postgresql://yok",
                      state_dir=str(stack["tmp"] / f"durum-{who}-{cert}"), consumer_enabled=False,
                      ca_file=str(stack["server_ca"]),
                      client_cert_file=pair[0] if pair else None, client_key_file=pair[1] if pair else None)
    transport = HttpTransport(cfg.orchestrator_url, cfg.token, cfg.ca_file, timeout=10, client_cert=pair)
    return Agent(cfg, transport, connect=lambda: pytest.fail("veritabanı gerekmez"))


def _status(stack, who: str) -> dict:
    with psycopg.connect(stack["url"], row_factory=dict_row) as conn:
        return conn.execute("SELECT client_cert_status, client_cert_cn FROM orc.agent WHERE id = %s",
                            (stack["agents"][who]["agent_id"],)).fetchone()


def _raw(stack, port: int, headers: dict[str, str], cert: str | None = None) -> tuple[int, bytes]:
    ctx = ssl.create_default_context(cafile=str(stack["server_ca"]))
    if cert:
        ctx.load_cert_chain(str(stack["certs"][cert].cert), str(stack["certs"][cert].key))
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=10)
    try:
        conn.request("POST", "/agent/v1/hello", body=b'{"version":"test","capabilities":{}}',
                     headers={"Content-Type": "application/json", **headers})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def test_modes_with_real_tls(stack):
    # Kapalı: sertifikasız ve sertifikalı ajan bağlanır; sertifika doğrulanıp ajana bağlandığı kaydedilir.
    assert _agent(stack, "evren", None).hello()["app"] == "evren"
    seen = _agent(stack, "grc", "grc").hello()["client_cert"]           # `esm-agent check` bunu gösterir
    assert seen["status"] == "bound" and seen["cn"] == seen["expected_cn"] == "esm-agent.grc.uretim"
    assert seen["bind"] is False and seen["required"] is False
    assert _status(stack, "grc") == {"client_cert_status": "bound", "client_cert_cn": "esm-agent.grc.uretim"}
    assert _status(stack, "evren")["client_cert_status"] == "none"
    # Ajan sertifikasının adı ve bitişi yeteneklerde; panel bitişi bundan izler.
    with psycopg.connect(stack["url"], row_factory=dict_row) as conn:
        caps = conn.execute("SELECT capabilities FROM orc.agent WHERE id = %s",
                            (stack["agents"]["grc"]["agent_id"],)).fetchone()["capabilities"]
    assert caps["client_cert"]["cn"] == "esm-agent.grc.uretim"

    # Eşleşmeli: GRC sertifikası Evren ajanının belirteciyle kullanılamaz.
    _mode(stack, bind=True)
    with pytest.raises(TransportError) as exc:
        _agent(stack, "evren", "grc").hello()
    assert exc.value.status == 403 and "esm-agent.evren.uretim" in exc.value.message
    assert _status(stack, "evren") == {"client_cert_status": "mismatch", "client_cert_cn": "esm-agent.grc.uretim"}
    assert _agent(stack, "evren", "evren").hello()["app"] == "evren"
    assert _agent(stack, "grc", None).hello()["app"] == "grc"                 # eşleşmeli kipte sertifikasız geçer

    # Zorunlu: sertifikasız ajan reddedilir, doğru sertifikayla geçer.
    _mode(stack, required=True)
    with pytest.raises(TransportError) as exc:
        _agent(stack, "grc", None).hello()
    assert exc.value.status == 403 and "zorunlu" in exc.value.message
    assert _agent(stack, "grc", "grc").hello()["app"] == "grc"


@pytest.mark.parametrize("cert", ["rogue", "revoked"])
def test_proxy_rejects_untrusted_or_revoked_certificate(stack, cert):
    """Sahte CA'nın (aynı adla) ve CRL'deki sertifikanın isteği orkestratöre hiç ulaşmaz: vekil 400 döner. Kip kapalıyken
    de: geçersiz sertifika sunmak, sertifikasız gelmekten kötüdür."""
    with pytest.raises(TransportError) as exc:
        _agent(stack, "grc", cert).hello()
    assert exc.value.status == 400
    assert _status(stack, "grc")["client_cert_status"] == "none"


def test_spoofed_certificate_headers_are_overwritten(stack):
    _mode(stack, required=True)
    token = stack["agents"]["grc"]["token"]
    spoof = {"Authorization": f"Bearer {token}", "X-ESM-Client-Verify": "SUCCESS",
             "X-ESM-Client-DN": "CN=esm-agent.grc.uretim,O=Deneme Kurumu,C=TR",
             "x-esm-client-verify": "SUCCESS"}                                # küçük harfli ikinci kopya da ezilir
    # Ajan dinleyicisinde sertifikasız: vekil başlığı NONE ile ezer.
    status, body = _raw(stack, stack["agent_port"], spoof)
    assert status == 403 and b"zorunlu" in body
    # Panel dinleyicisinde (sertifika istemez): yine ezilir.
    status, _ = _raw(stack, stack["ui_port"], spoof)
    assert status == 403
    # Başka ajanın gerçek sertifikasıyla, sahte DN başlığı: vekil gerçek DN'i yazar.
    status, _ = _raw(stack, stack["agent_port"], {**spoof, "X-ESM-Client-DN": "CN=esm-agent.grc.uretim"}, cert="evren")
    assert status == 403
    assert _status(stack, "grc") == {"client_cert_status": "mismatch", "client_cert_cn": "esm-agent.evren.uretim"}
    # Gerçek sertifikayla geçer.
    status, _ = _raw(stack, stack["agent_port"], {"Authorization": f"Bearer {token}"}, cert="grc")
    assert status == 200


def test_direct_connection_from_untrusted_address_cannot_claim_certificate(stack):
    """Orkestratör portuna vekil dışından gelen istek: sertifika başlıkları silinir (güvenilen adres listesinde değil)."""
    import uvicorn
    _mode(stack, required=True)
    token = stack["agents"]["grc"]["token"]
    port = _free_port()
    # Aynı uygulama, güvenilen vekil başka adres: 127.0.0.1'den gelen bağlantı artık "vekil" değil.
    uv = uvicorn.Server(uvicorn.Config(proxy.wrap(stack["app"], "172.30.0.1"), host="127.0.0.1", port=port,
                                       log_level="warning", proxy_headers=False))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if uv.started:
                break
            time.sleep(0.1)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", "/agent/v1/hello", body=b'{"version":"test","capabilities":{}}',
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}",
                              "X-ESM-Client-Verify": "SUCCESS", "X-ESM-Client-DN": "CN=esm-agent.grc.uretim"})
        resp = conn.getresponse()
        assert resp.status == 403 and b"zorunlu" in resp.read()
        conn.close()
    finally:
        uv.should_exit = True
        thread.join(timeout=10)
