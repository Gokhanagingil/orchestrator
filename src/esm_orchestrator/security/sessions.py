"""Sunucu tarafı oturum. Çerezde yalnız rastgele belirteç; veritabanında yalnız SHA-256 özeti. CSRF belirteci oturum
belirtecinden türetilir (HttpOnly çerezi okuyamayan başka köken onu hesaplayamaz) ve her yazan istekte başlıkla gelir."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

TOUCH_EVERY = timedelta(seconds=60)


def _h(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def csrf_for(token: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(b"orc-csrf|" + token.encode("ascii")).digest()).decode("ascii").rstrip("=")


def csrf_ok(token: str, provided: str | None) -> bool:
    return bool(provided) and hmac.compare_digest(csrf_for(token), provided or "")


def create(conn: Any, username: str, session_version: int, *, max_hours: int, client_ip: str = "",
           user_agent: str = "") -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO orc.web_session (id_hash, username, session_version, csrf_token_hash, expires_at, client_ip, "
                 "user_agent) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (_h(token), username, session_version, _h(csrf_for(token)),
                  datetime.now(UTC) + timedelta(hours=max_hours), client_ip[:64], user_agent[:200]))
    return token


def load(conn: Any, token: str | None, *, idle_minutes: int) -> dict[str, Any] | None:
    """Geçerli oturumun kullanıcısını döndürür; süresi dolmuş, boşta kalmış ya da kullanıcısı kapatılmışsa siler."""
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        "SELECT s.id_hash, s.username, s.session_version AS s_version, s.last_seen_at, s.expires_at, u.display_name, "
        "u.session_version, u.disabled, u.must_change_password, u.is_demo FROM orc.web_session s "
        "JOIN orc.user_account u ON u.username = s.username WHERE s.id_hash = %s", (_h(token),)).fetchone()
    if row is None:
        return None
    now = datetime.now(UTC)
    if (row["expires_at"] <= now or now - row["last_seen_at"] > timedelta(minutes=idle_minutes) or row["disabled"]
            or row["s_version"] != row["session_version"]):
        conn.execute("DELETE FROM orc.web_session WHERE id_hash = %s", (row["id_hash"],))
        return None
    if now - row["last_seen_at"] > TOUCH_EVERY:
        conn.execute("UPDATE orc.web_session SET last_seen_at = now() WHERE id_hash = %s", (row["id_hash"],))
    return row


def destroy(conn: Any, token: str) -> None:
    conn.execute("DELETE FROM orc.web_session WHERE id_hash = %s", (_h(token),))


def destroy_all(conn: Any, username: str, keep_token: str | None = None) -> None:
    if keep_token:
        conn.execute("DELETE FROM orc.web_session WHERE username = %s AND id_hash <> %s", (username, _h(keep_token)))
    else:
        conn.execute("DELETE FROM orc.web_session WHERE username = %s", (username,))


def purge_expired(conn: Any) -> int:
    return conn.execute("DELETE FROM orc.web_session WHERE expires_at < now()").rowcount
