"""Orkestratöre HTTPS istemcisi (standart kitaplık). Ajan dışarı bağlanır; orkestratör ajana bağlanmaz."""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol

from . import __version__


class TransportError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"{status}: {message}")
        self.status, self.message = status, message


class Transport(Protocol):
    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]: ...

    def set_token(self, token: str) -> None: ...


LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class HttpTransport:
    """Yalnız ``https://`` (yerel geliştirmede ``http://127.0.0.1``). Yalnız HTTP(S) işleyicisi kurulur: ``file:`` ve öteki
    şemalar açılamaz; yönlendirme izlenmez (belirteç başka adrese taşınmaz)."""

    def __init__(self, base_url: str, token: str, ca_file: str | None = None, timeout: float = 30,
                 client_cert: tuple[str, str] | None = None) -> None:
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme not in ("https", "http") or not parts.hostname or (
                parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS):
            raise ValueError("orkestratör adresi https:// olmalı (yalnız yerel geliştirmede http://127.0.0.1)")
        if client_cert and parts.scheme != "https":
            raise ValueError("istemci sertifikası yalnız https:// ile kullanılır")
        self.base, self._token, self.timeout = base_url.rstrip("/"), token, timeout
        self.context = ssl.create_default_context(cafile=ca_file) if parts.scheme == "https" else None
        if self.context and client_cert:            # mTLS (ADR-0021): sertifika ve anahtar dosyadan; anahtar ajanda kalır
            self.context.load_cert_chain(certfile=client_cert[0], keyfile=client_cert[1])
        self._opener = urllib.request.OpenerDirector()
        for handler in (urllib.request.HTTPSHandler(context=self.context) if self.context else urllib.request.HTTPHandler(),
                        urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
            self._opener.add_handler(handler)

    def set_token(self, token: str) -> None:
        """Kendiliğinden yenilenen belirteç (ADR-0012); sonraki istekler onu taşır."""
        self._token = token

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        if not path.startswith("/") or "//" in path or "\\" in path:
            raise ValueError("geçersiz istek yolu")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={  # noqa: S310 - şema yukarıda denetlendi
            "Authorization": f"Bearer {self._token}", "Content-Type": "application/json",
            "User-Agent": f"esm-agent/{__version__}", "Accept": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                if resp.status >= 300:                       # yönlendirme izlenmez
                    raise TransportError(resp.status, "beklenmeyen yönlendirme")
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read() or b"{}").get("error", {}).get("message", "")
            except ValueError:
                message = ""
            raise TransportError(exc.code, message or exc.reason) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(0, f"orkestratöre ulaşılamadı: {type(exc).__name__}") from None
