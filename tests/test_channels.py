"""Bildirim kanalları (ADR-0014): ayar doğrulaması, e-posta ve webhook içeriği, gerçek yerel HTTPS ve SMTP sunucusuna
gönderim, yönlendirmenin izlenmemesi, STARTTLS'siz sunucuya düz metinle düşülmemesi, hata kaydında sır olmaması."""
from __future__ import annotations

import datetime as dt
import email
import hashlib
import hmac
import http.server
import ipaddress
import json
import socketserver
import ssl
import threading
from email import policy

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from esm_orchestrator.config import ConfigError, Settings, load_channels
from esm_orchestrator.services.channels import ChannelError, EmailChannel, Message, WebhookChannel

MSG = Message("approval", "critical", "Kararınızı bekleyen talep T-7: Yeni bağlantı · GRC ← Evren · Üretim",
              "https://orc.kurum.example/#/talep/7", "approval:7")
HOOK_SIG = "sahte-imza-degeri"


def secret(tmp_path, name, value, mode=0o600):
    p = tmp_path / name
    p.write_text(value)
    p.chmod(mode)
    return str(p)


# --------------------------------------------------------------------------------------------- ayar

def test_no_channels_by_default():
    ch = load_channels(Settings(database_url="x"))
    assert ch.email is None and ch.webhook is None
    assert ch.describe() == {"email": {"configured": False}, "webhook": {"configured": False}}


@pytest.mark.parametrize(("over", "match"), [
    ({"smtp_tls": "none", "smtp_host": "smtp.kurum.example"}, "yalnız aynı makinedeki"),
    ({"smtp_from": None}, "ORC_SMTP_FROM"),
    ({"smtp_from": "kotu adres"}, "ORC_SMTP_FROM"),
    ({"smtp_tls": "plain"}, "ORC_SMTP_TLS"),
    ({"smtp_username": "esm"}, "birlikte"),
    ({"smtp_host": None, "smtp_username": "esm"}, "ORC_SMTP_HOST yok"),
])
def test_email_config_errors(over, match):
    base = {"database_url": "x", "smtp_host": "smtp.kurum.example", "smtp_from": "esm@kurum.example"}
    with pytest.raises(ConfigError, match=match):
        load_channels(Settings(**{**base, **over}))


def test_email_config_password_from_file(tmp_path):
    pw = secret(tmp_path, "smtp.pw", "smtp-parolasi-xyz")
    base = {"database_url": "x", "smtp_host": "smtp.kurum.example", "smtp_from": "esm@kurum.example",
            "smtp_username": "esm-orc", "smtp_password_file": pw}
    ch = load_channels(Settings(**base))
    assert ch.email.port == 587 and ch.email.password == "smtp-parolasi-xyz"
    assert "smtp-parolasi-xyz" not in json.dumps(ch.describe())
    assert load_channels(Settings(**{**base, "smtp_tls": "tls"})).email.port == 465
    with pytest.raises(ConfigError, match="şifresiz"):
        load_channels(Settings(**{**base, "smtp_host": "127.0.0.1", "smtp_tls": "none"}))
    loose = secret(tmp_path, "gevsek.pw", "x", 0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load_channels(Settings(**{**base, "smtp_password_file": loose}))
    assert load_channels(Settings(**{**base, "smtp_password_file": loose, "mode": "development"})).email


def test_webhook_config(tmp_path):
    url = secret(tmp_path, "hook.url", f"https://kurum.webhook.office.example/workflows/abc?sig={HOOK_SIG}")
    ch = load_channels(Settings(database_url="x", webhook_url_file=url))
    d = ch.describe()["webhook"]
    assert d == {"configured": True, "format": "teams", "host": "kurum.webhook.office.example", "signed": False}
    assert HOOK_SIG not in json.dumps(ch.describe())
    for bad in ("http://kurum.example/hook", "https://kul:parola@kurum.example/hook", "file:///etc/passwd"):
        with pytest.raises(ConfigError, match="https://"):
            load_channels(Settings(database_url="x", webhook_url_file=secret(tmp_path, "b.url", bad)))
    key = secret(tmp_path, "hook.key", "k" * 40)
    with pytest.raises(ConfigError, match="generic"):
        load_channels(Settings(database_url="x", webhook_url_file=url, webhook_secret_file=key))
    with pytest.raises(ConfigError, match="32"):
        load_channels(Settings(database_url="x", webhook_url_file=url, webhook_format="generic",
                               webhook_secret_file=secret(tmp_path, "k2", "kisa")))
    gen = load_channels(Settings(database_url="x", webhook_url_file=url, webhook_format="generic", webhook_secret_file=key))
    assert gen.webhook.describe()["signed"] is True
    with pytest.raises(ConfigError, match="teams ya da generic"):
        load_channels(Settings(database_url="x", webhook_url_file=url, webhook_format="slack"))


# --------------------------------------------------------------------------------------------- içerik

def test_email_content_has_only_title_and_link():
    ch = EmailChannel("smtp.kurum.example", 587, "esm@kurum.example")
    mail = ch.build("onayci@kurum.example", MSG)
    assert mail["Subject"].startswith("KRİTİK: Kararınızı bekleyen talep T-7")
    assert mail["Auto-Submitted"] == "auto-generated" and mail["To"] == "onayci@kurum.example"
    body = mail.get_content()
    assert MSG.url in body and "bu iletide veri yoktur" in body
    for bad in ("a@b.example\r\nBcc: x@y.example", "kimse", "a@b", "<a@b.example>"):
        with pytest.raises(ChannelError):
            ch.build(bad, MSG)


def test_teams_card_and_generic_signature():
    title = Message("suggestion", "critical", "Kritik öneri: [tıkla](https://kotu.example) · GRC", MSG.url, "s:1")
    card = WebhookChannel("https://h.example/x", "teams").payload(title)
    content = card["attachments"][0]["content"]
    assert card["type"] == "message" and content["type"] == "AdaptiveCard"
    assert "[" not in content["body"][0]["text"] and content["body"][0]["color"] == "Attention"
    assert content["actions"] == [{"type": "Action.OpenUrl", "title": "Panelde aç", "url": MSG.url}]
    key = b"s" * 32
    req = WebhookChannel("https://h.example/x", "generic", key).request(MSG, now=1_800_000_000)
    body = req.data
    assert json.loads(body) == {"source": "esm-orchestrator", "event": "approval", "severity": "critical",
                                "title": MSG.title, "url": MSG.url, "key": "approval:7"}
    assert req.get_header("X-esm-timestamp") == "1800000000"
    expected = hmac.new(key, b"1800000000." + body, hashlib.sha256).hexdigest()
    assert req.get_header("X-esm-signature") == f"sha256={expected}"


# --------------------------------------------------------------------------------------------- gerçek gönderim

@pytest.fixture
def tls_files(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=1))
            .not_valid_after(now + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    crt, pem = tmp_path / "srv.crt", tmp_path / "srv.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    return str(crt), str(pem)


@pytest.fixture
def https_server(tls_files, monkeypatch):
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    got: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server adı
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append({"path": self.path, "body": body, "headers": dict(self.headers)})
            if self.path.startswith("/yonlendir"):
                self.send_response(302)
                self.send_header("Location", f"https://127.0.0.1:{self.server.server_port}/baska")
            else:
                self.send_response(403 if self.path.startswith("/red") else 200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(*tls_files)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield {"base": f"https://127.0.0.1:{srv.server_port}", "got": got, "ca": tls_files[0]}
    srv.shutdown()


def test_webhook_send_verifies_tls_and_does_not_follow_redirects(https_server):
    base, ca = https_server["base"], https_server["ca"]
    WebhookChannel(f"{base}/tamam?sig={HOOK_SIG}", "teams", None, ca).send(MSG)
    sent = https_server["got"][-1]
    assert sent["path"] == f"/tamam?sig={HOOK_SIG}" and json.loads(sent["body"])["type"] == "message"
    with pytest.raises(ChannelError) as exc:
        WebhookChannel(f"{base}/yonlendir?sig={HOOK_SIG}", "teams", None, ca).send(MSG)
    assert str(exc.value) == "HTTP 302 (yönlendirme izlenmez)"
    assert [g["path"] for g in https_server["got"]].count("/baska") == 0
    with pytest.raises(ChannelError) as exc:
        WebhookChannel(f"{base}/red?sig={HOOK_SIG}", "generic", b"k" * 32, ca).send(MSG)
    assert str(exc.value) == "HTTP 403" and HOOK_SIG not in str(exc.value)
    with pytest.raises(ChannelError, match="TLS"):                 # kurum CA'sı verilmezse sertifika doğrulanmaz
        WebhookChannel(f"{base}/tamam", "teams").send(MSG)
    with pytest.raises(ChannelError, match="https değil"):
        WebhookChannel(base.replace("https", "http") + "/tamam", "teams").send(MSG)


class FakeSMTP(socketserver.StreamRequestHandler):
    """En küçük ESMTP sunucusu: STARTTLS sunmaz; gelen iletiyi saklar."""
    received: list[bytes] = []

    def reply(self, line: str) -> None:
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        self.reply("220 sahte ESMTP")
        while True:
            line = self.rfile.readline().decode().strip()
            verb = line.split(" ")[0].upper()
            if verb in ("EHLO", "HELO"):
                self.wfile.write(b"250-sahte\r\n250 8BITMIME\r\n")
            elif verb in ("MAIL", "RCPT", "RSET", "NOOP"):
                self.reply("250 tamam")
            elif verb == "DATA":
                self.reply("354 gonder")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += self.rfile.readline()
                FakeSMTP.received.append(data)
                self.reply("250 alindi")
            elif verb == "QUIT" or not line:
                self.reply("221 hosca kal")
                return
            else:
                self.reply("502 yok")


@pytest.fixture
def smtp_server():
    FakeSMTP.received = []
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeSMTP)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_email_send_and_no_plaintext_fallback(smtp_server):
    EmailChannel("127.0.0.1", smtp_server, "esm@kurum.example", tls="none").send("onayci@kurum.example", MSG)
    mail = email.message_from_bytes(FakeSMTP.received[-1], policy=policy.default)
    assert mail["To"] == "onayci@kurum.example" and "T-7" in str(mail["Subject"])
    assert MSG.url in mail.get_content()
    with pytest.raises(ChannelError) as exc:                       # sunucu STARTTLS sunmuyor: düz metne düşülmez
        EmailChannel("127.0.0.1", smtp_server, "esm@kurum.example", tls="starttls", username="esm",
                     password="parola-gitmemeli").send("onayci@kurum.example", MSG)
    assert str(exc.value).startswith("SMTP") and "parola" not in str(exc.value)
    assert len(FakeSMTP.received) == 1
    with pytest.raises(ChannelError, match="Bağlantı hatası|Zaman aşımı"):
        EmailChannel("127.0.0.1", 1, "esm@kurum.example", tls="none").send("onayci@kurum.example", MSG)
