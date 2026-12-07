"""Bildirim kanalları (ADR-0014): e-posta (SMTP) ve webhook (Microsoft Teams iş akışı ya da genel JSON). Standart kitaplık;
ek bağımlılık yok.

Kanal adresi ve parolası kurumun altyapısıdır ve sunucu ayarıdır: SMTP parolası ve webhook adresi (içinde erişim belirteci
taşır) **dosyadan** okunur, panelde ve API'de gösterilmez, günlüğe ve hata kaydına yazılmaz. Hata kaydı yalnız durum kodu
taşır ("SMTP 535", "HTTP 403"); sunucunun yanıt metni, alıcı adresi ve webhook adresi kayda girmez.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from .. import __version__

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
EMAIL = re.compile(r"^[^@\s<>,;:\"'()\[\]\\]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+$")
SEVERITY_LABELS = {"critical": "Kritik", "warning": "Uyarı", "info": "Bilgi"}
TIMEOUT = 15


class ChannelError(RuntimeError):
    """Gönderim başarısız. İleti yalnız durum kodunu taşır; giden kutusuna bu yazılır."""


@dataclass(frozen=True)
class Message:
    kind: str
    severity: str
    title: str
    url: str                 # panelin tam adresi + bağlantı
    key: str                 # tekilleştirme anahtarı (alıcı tarafında da tekrarı ayıklamak için)


def _short(exc: BaseException) -> str:
    """Hatayı sırsız kısa metne çevirir (sunucu yanıtı, adres, belirteç yazılmaz)."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "SMTP alıcı reddedildi"
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"SMTP {exc.smtp_code}"
    if isinstance(exc, smtplib.SMTPException):
        return f"SMTP hatası ({type(exc).__name__})"
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}" + (" (yönlendirme izlenmez)" if 300 <= exc.code < 400 else "")
    if isinstance(exc, ssl.SSLError):
        return "TLS hatası (sertifika ya da protokol)"
    if isinstance(exc, TimeoutError):
        return "Zaman aşımı"
    if isinstance(exc, urllib.error.URLError):
        return _short(exc.reason) if isinstance(exc.reason, BaseException) else "Bağlantı hatası"
    return f"Bağlantı hatası ({type(exc).__name__})"


# --------------------------------------------------------------------------------------------- e-posta

@dataclass(frozen=True)
class EmailChannel:
    host: str
    port: int
    sender: str
    tls: str = "starttls"                     # starttls | tls | none (none yalnız aynı makinedeki aktarıcıya)
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None

    def describe(self) -> dict[str, Any]:
        return {"configured": True, "host": self.host, "port": self.port, "tls": self.tls, "sender": self.sender,
                "auth": bool(self.username)}

    def build(self, to: str, msg: Message) -> EmailMessage:
        if not EMAIL.match(to):
            raise ChannelError("Alıcı adresi geçersiz")
        mail = EmailMessage()
        mail["Subject"] = ("KRİTİK: " if msg.severity == "critical" else "") + msg.title + " · ESM Orkestratör"
        mail["From"] = self.sender
        mail["To"] = to
        mail["Date"] = formatdate(localtime=False)
        mail["Message-ID"] = make_msgid(domain=self.sender.rsplit("@", 1)[-1])
        mail["Auto-Submitted"] = "auto-generated"              # RFC 3834: otomatik yanıtlayıcılar yanıt vermesin
        mail.set_content(
            f"{msg.title}\n\n"
            f"Önem: {SEVERITY_LABELS.get(msg.severity, msg.severity)}\n"
            f"Panelde açın: {msg.url}\n\n"
            "Ayrıntı yalnız panelde, oturum açtıktan sonra görünür; bu iletide veri yoktur.\n"
            "Bu ileti otomatik gönderildi, yanıtlamayın. E-posta bildirimlerini panelde Bildirimler sayfasından "
            "kapatabilirsiniz.\n")
        return mail

    def send(self, to: str, msg: Message) -> None:
        mail = self.build(to, msg)
        context = ssl.create_default_context(cafile=self.ca_file)
        try:
            if self.tls == "tls":
                client: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, timeout=TIMEOUT, context=context)
            else:
                client = smtplib.SMTP(self.host, self.port, timeout=TIMEOUT)
            with client:
                client.ehlo()
                if self.tls == "starttls":
                    client.starttls(context=context)       # sunucu STARTTLS sunmazsa hata: düz metne düşülmez
                    client.ehlo()
                if self.username:
                    client.login(self.username, self.password or "")
                client.send_message(mail)
        except (smtplib.SMTPException, OSError) as exc:
            raise ChannelError(_short(exc)) from None


# --------------------------------------------------------------------------------------------- webhook

def _card_text(text: str) -> str:
    """Teams kartında metin bağlantıya dönüşmesin: köşeli ayraç kaldırılır (bildirim başlığında bağlantı olmaz)."""
    return text.replace("[", "(").replace("]", ")")


@dataclass(frozen=True)
class WebhookChannel:
    url: str
    fmt: str = "teams"                       # teams | generic
    secret: bytes | None = None              # yalnız generic: HMAC-SHA256 imza
    ca_file: str | None = None

    def describe(self) -> dict[str, Any]:
        # Adresin yolu ve sorgusu erişim belirteci taşır: yalnız ana makine gösterilir.
        return {"configured": True, "format": self.fmt, "host": urllib.parse.urlsplit(self.url).hostname,
                "signed": self.secret is not None}

    def payload(self, msg: Message) -> dict[str, Any]:
        if self.fmt == "generic":
            return {"source": "esm-orchestrator", "event": msg.kind, "severity": msg.severity, "title": msg.title,
                    "url": msg.url, "key": msg.key}
        card = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
            "body": [
                {"type": "TextBlock", "text": _card_text(msg.title), "wrap": True, "weight": "Bolder",
                 **({"color": "Attention"} if msg.severity == "critical" else {})},
                {"type": "TextBlock", "text": f"ESM Orkestratör · {SEVERITY_LABELS.get(msg.severity, msg.severity)}",
                 "isSubtle": True, "spacing": "None", "size": "Small"},
            ],
            "actions": [{"type": "Action.OpenUrl", "title": "Panelde aç", "url": msg.url}],
        }
        return {"type": "message", "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}

    def request(self, msg: Message, now: float | None = None) -> urllib.request.Request:
        body = json.dumps(self.payload(msg), ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": f"esm-orchestrator/{__version__}"}
        if self.secret is not None:
            stamp = str(int(now if now is not None else time.time()))
            mac = hmac.new(self.secret, stamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()
            headers.update({"X-ESM-Timestamp": stamp, "X-ESM-Signature": f"sha256={mac}"})
        return urllib.request.Request(self.url, data=body, method="POST", headers=headers)  # noqa: S310 - https denetlendi

    def send(self, msg: Message) -> None:
        # Yalnız HTTPS işleyicisi ve kurumun vekil sunucusu (HTTPS_PROXY); yönlendirme izlenmez, belirteçli adres başka
        # yere taşınmaz. file: ve öteki şemalar açılamaz.
        if urllib.parse.urlsplit(self.url).scheme != "https":
            raise ChannelError("Webhook adresi https değil")
        opener = urllib.request.OpenerDirector()
        for handler in (urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(
                context=ssl.create_default_context(cafile=self.ca_file)), urllib.request.UnknownHandler(),
                urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
            opener.add_handler(handler)
        try:
            with opener.open(self.request(msg), timeout=TIMEOUT) as resp:
                if resp.status >= 300:
                    raise ChannelError(f"HTTP {resp.status} (yönlendirme izlenmez)")
        except ChannelError:
            raise
        except (urllib.error.URLError, OSError) as exc:
            raise ChannelError(_short(exc)) from None


@dataclass(frozen=True)
class Channels:
    email: EmailChannel | None = None
    webhook: WebhookChannel | None = None

    def describe(self) -> dict[str, Any]:
        return {"email": self.email.describe() if self.email else {"configured": False},
                "webhook": self.webhook.describe() if self.webhook else {"configured": False}}
