"""Orkestratöre HTTPS istemcisi (standart kitaplık). Ajan dışarı bağlanır; orkestratör ajana bağlanmaz."""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from typing import Any, Protocol

from . import __version__


class TransportError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"{status}: {message}")
        self.status, self.message = status, message


class Transport(Protocol):
    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]: ...


class HttpTransport:
    def __init__(self, base_url: str, token: str, ca_file: str | None = None, timeout: float = 30) -> None:
        self.base, self._token, self.timeout = base_url.rstrip("/"), token, timeout
        self.context = ssl.create_default_context(cafile=ca_file) if base_url.startswith("https://") else None

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={  # noqa: S310 - yalnız https/yerel
            "Authorization": f"Bearer {self._token}", "Content-Type": "application/json",
            "User-Agent": f"esm-agent/{__version__}", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.context) as resp:  # noqa: S310
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read() or b"{}").get("error", {}).get("message", "")
            except ValueError:
                message = ""
            raise TransportError(exc.code, message or exc.reason) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(0, f"orkestratöre ulaşılamadı: {type(exc).__name__}") from None
