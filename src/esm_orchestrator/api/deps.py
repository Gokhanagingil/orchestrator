"""İstek bağlamı: veritabanı bağlantısı, oturum, CSRF ve köken denetimi, yetki."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, Request

from ..config import Settings
from ..core.approvals import Actor
from ..security import sessions
from ..services import identity
from ..services.errors import ServiceError

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
#: Parola değiştirmesi gereken kullanıcının yapabildikleri.
PASSWORD_CHANGE_ALLOWED = {("GET", "/api/session"), ("POST", "/api/session/password"), ("DELETE", "/api/session")}


def settings(request: Request) -> Settings:
    return request.app.state.settings


def get_conn(request: Request) -> Iterator[Any]:
    """İstek başına tek işlem: hata olursa geri alınır, olmazsa kaydedilir (denetim izi dahil)."""
    with request.app.state.pool.connection() as conn:
        yield conn


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def check_origin(request: Request, s: Settings) -> None:
    """Yazan isteklerde köken denetimi (CSRF'ye karşı ikinci katman; SameSite=Strict çerez üçüncü)."""
    site = request.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"):
        raise ServiceError(403, "cross_site", "Başka bir siteden gelen istek reddedildi.")
    origin = request.headers.get("origin")
    if origin:
        want = urlsplit(s.public_url)
        got = urlsplit(origin)
        if (got.scheme, got.netloc) != (want.scheme, want.netloc):
            raise ServiceError(403, "bad_origin", "İsteğin kaynağı bu panel değil.")


@dataclass
class Ctx:
    conn: Any
    actor: Actor
    user: dict[str, Any]
    token: str
    settings: Settings
    ip: str

    @property
    def username(self) -> str:
        return self.actor.username

    def require(self, *roles: str) -> None:
        if not self.actor.roles.intersection(roles):
            raise ServiceError(403, "forbidden", "Bu işlem için yetkiniz yok.")


def auth(request: Request, conn: Any = Depends(get_conn)) -> Ctx:
    s = settings(request)
    token = request.cookies.get(s.cookie_name)
    row = sessions.load(conn, token, idle_minutes=s.session_idle_minutes)
    if row is None or (row["is_demo"] and not s.allow_demo):
        raise ServiceError(401, "unauthenticated", "Oturum yok ya da süresi doldu; yeniden giriş yapın.")
    if request.method in UNSAFE:
        check_origin(request, s)
        if not sessions.csrf_ok(token or "", request.headers.get("x-csrf-token")):
            raise ServiceError(403, "csrf", "Güvenlik belirteci eksik ya da geçersiz; sayfayı yenileyin.")
    if row["must_change_password"] and (request.method, request.url.path) not in PASSWORD_CHANGE_ALLOWED:
        raise ServiceError(403, "password_change_required", "Devam etmeden önce parolanızı değiştirin.")
    return Ctx(conn, identity.actor(conn, row["username"]), row, token or "", s, client_ip(request))
