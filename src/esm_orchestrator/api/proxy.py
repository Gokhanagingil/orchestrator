"""Ters vekil başlıklarına güven (ADR-0021): ``X-Forwarded-*`` ile ajan sertifikası başlıkları aynı güven modelindedir.

uvicorn'un ``ProxyHeadersMiddleware``'i ``X-Forwarded-For``'a yalnız güvenilen vekilden gelince güvenir ve istemci adresini
değiştirir; bundan sonra uygulama isteğin vekilden gelip gelmediğini bilemez. Bu yüzden sertifika başlıklarını, adres
değişmeden **önce**, en dışta süzeriz: bağlanan adres güvenilen vekillerden değilse ``X-ESM-Client-Verify`` ve
``X-ESM-Client-DN`` istekten silinir (orkestratör portuna doğrudan bağlanan biri "sertifikam doğrulandı" diyemez).

``serve`` komutu uygulamayı ``wrap`` ile sarar ve uvicorn'un kendi vekil ara katmanını kapatır (aynı ara katman burada,
aynı güvenilen adres listesiyle kurulur).
"""
from __future__ import annotations

import ipaddress
from typing import Any

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from ..core import clientcert

_STRIP = frozenset({clientcert.VERIFY_HEADER.encode("latin1"), clientcert.DN_HEADER.encode("latin1")})


class TrustedHosts:
    """``--forwarded-allow-ips`` biçimi: virgülle ayrılmış IP, CIDR ya da ``*``."""

    def __init__(self, value: str) -> None:
        items = [x.strip() for x in value.split(",") if x.strip()]
        self.any = "*" in items
        self.networks, self.literals = [], set()
        for item in items:
            try:
                self.networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                self.literals.add(item)

    def __contains__(self, host: str | None) -> bool:
        if self.any:
            return True
        if not host:
            return False
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return host in self.literals
        return any(addr in net for net in self.networks)


class ClientCertHeaderGuard:
    """Güvenilmeyen adresten gelen istekte ajan sertifikası başlıklarını siler."""

    def __init__(self, app: Any, trusted: str) -> None:
        self.app, self.trusted = app, TrustedHosts(trusted)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            peer = (scope.get("client") or (None,))[0]
            if peer not in self.trusted and any(name in _STRIP for name, _ in scope["headers"]):
                scope = {**scope, "headers": [(n, v) for n, v in scope["headers"] if n not in _STRIP]}
        await self.app(scope, receive, send)


def wrap(app: Any, forwarded_allow_ips: str) -> Any:
    """Dışta başlık süzgeci, içte uvicorn vekil ara katmanı; ikisi aynı güvenilen adres listesini kullanır."""
    return ClientCertHeaderGuard(ProxyHeadersMiddleware(app, trusted_hosts=forwarded_allow_ips), forwarded_allow_ips)
