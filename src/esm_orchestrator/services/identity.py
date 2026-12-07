"""Kullanıcılar, platform rolleri, uygulama sahipliği ve giriş (ADR-0006, ADR-0007)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import audit
from ..core.approvals import Actor
from ..security import passwords
from .errors import ServiceError, conflict, forbidden, invalid, not_found

ROLES = ("admin", "security_approver", "auditor", "viewer")
ROLE_LABELS = {"admin": "Platform yöneticisi", "security_approver": "Güvenlik onaylayıcısı", "auditor": "Denetçi",
               "viewer": "İzleyici"}
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


def _email(value: str | None) -> str | None:
    """Bildirim adresi (ADR-0014). Boş: adres yok. Biçim denetlenir; başlık enjeksiyonuna karşı denetim kanalda da var."""
    from .channels import EMAIL
    value = (value or "").strip()
    if not value:
        return None
    if len(value) > 200 or not EMAIL.match(value):
        raise invalid("E-posta adresi geçersiz.")
    return value


def actor(conn: Any, username: str) -> Actor:
    roles = {r["role"] for r in conn.execute("SELECT role FROM orc.user_role WHERE username = %s", (username,))}
    owns = {r["app"] for r in conn.execute("SELECT app FROM orc.app_owner WHERE username = %s", (username,))}
    return Actor(username, frozenset(roles), frozenset(owns))


def require_admin(who: Actor) -> None:
    if "admin" not in who.roles:
        raise forbidden("Bu işlem platform yöneticisine özel.")


def _check_roles_and_apps(conn: Any, roles: list[str], owns: list[str]) -> None:
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise invalid(f"Bilinmeyen rol: {', '.join(bad)}")
    if owns:
        known = {r["key"] for r in conn.execute("SELECT key FROM orc.app WHERE key = ANY(%s)", (owns,))}
        missing = sorted(set(owns) - known)
        if missing:
            raise invalid(f"Bilinmeyen uygulama: {', '.join(missing)}")


def create_user(conn: Any, by: str, *, username: str, display_name: str, email: str | None = None,
                roles: list[str] | None = None, owns: list[str] | None = None, password: str | None = None,
                must_change: bool = True, is_demo: bool = False) -> str:
    """Kullanıcı ekler; parola verilmezse tek kullanımlık parola üretir ve döndürür (bir kez gösterilir)."""
    roles, owns = sorted(set(roles or [])), sorted(set(owns or []))
    if not USERNAME.match(username):
        raise invalid("Kullanıcı adı 3–64 karakter: küçük harf, rakam, nokta, tire, alt çizgi.")
    if not 1 <= len(display_name.strip()) <= 120:
        raise invalid("Görünen ad 1–120 karakter olmalı.")
    _check_roles_and_apps(conn, roles, owns)
    email = _email(email)
    generated = password is None
    password = password or passwords.generate()
    problems = passwords.policy_problems(password, username)
    if problems:
        raise invalid(" ".join(problems))
    if conn.execute("SELECT 1 FROM orc.user_account WHERE username = %s", (username,)).fetchone():
        raise conflict(f"{username} kullanıcısı zaten var.")
    conn.execute("INSERT INTO orc.user_account (username, display_name, email, password_hash, must_change_password, "
                 "is_demo) VALUES (%s, %s, %s, %s, %s, %s)",
                 (username, display_name.strip(), email, passwords.hash_password(password), must_change, is_demo))
    for role in roles:
        conn.execute("INSERT INTO orc.user_role (username, role) VALUES (%s, %s)", (username, role))
    for app in owns:
        conn.execute("INSERT INTO orc.app_owner (username, app) VALUES (%s, %s)", (username, app))
    audit.record(conn, by, "user_created", "user", username,
                 f"{display_name.strip()} ({username}) eklendi" + (" — demo hesabı" if is_demo else ""),
                 {"roles": roles, "owns": owns, "is_demo": is_demo})
    return password if generated else ""


def update_user(conn: Any, by: str, username: str, *, display_name: str | None = None, roles: list[str] | None = None,
                owns: list[str] | None = None, disabled: bool | None = None, email: str | None = None) -> None:
    """``email``: None değiştirmez, boş metin adresi siler. Denetim izine adresin kendisi yazılmaz (kişisel veri; iz
    silinemez), yalnız değiştiği yazılır."""
    row = conn.execute("SELECT * FROM orc.user_account WHERE username = %s FOR UPDATE", (username,)).fetchone()
    if row is None:
        raise not_found("Kullanıcı")
    changes: dict[str, Any] = {}
    if email is not None and _email(email) != row["email"]:
        conn.execute("UPDATE orc.user_account SET email = %s WHERE username = %s", (_email(email), username))
        changes["email"] = "değişti" if _email(email) else "silindi"
    if display_name is not None and display_name.strip() != row["display_name"]:
        if not 1 <= len(display_name.strip()) <= 120:
            raise invalid("Görünen ad 1–120 karakter olmalı.")
        conn.execute("UPDATE orc.user_account SET display_name = %s WHERE username = %s", (display_name.strip(), username))
        changes["display_name"] = display_name.strip()
    if roles is not None:
        roles = sorted(set(roles))
        _check_roles_and_apps(conn, roles, [])
        if username == by and "admin" not in roles:
            raise invalid("Kendi yönetici rolünüzü kaldıramazsınız (başka bir yönetici kaldırabilir).")
        conn.execute("DELETE FROM orc.user_role WHERE username = %s", (username,))
        for role in roles:
            conn.execute("INSERT INTO orc.user_role (username, role) VALUES (%s, %s)", (username, role))
        changes["roles"] = roles
    if owns is not None:
        owns = sorted(set(owns))
        _check_roles_and_apps(conn, [], owns)
        conn.execute("DELETE FROM orc.app_owner WHERE username = %s", (username,))
        for app in owns:
            conn.execute("INSERT INTO orc.app_owner (username, app) VALUES (%s, %s)", (username, app))
        changes["owns"] = owns
    if disabled is not None and disabled != row["disabled"]:
        if username == by and disabled:
            raise invalid("Kendi hesabınızı kapatamazsınız.")
        conn.execute("UPDATE orc.user_account SET disabled = %s, session_version = session_version + 1 "
                     "WHERE username = %s", (disabled, username))
        changes["disabled"] = disabled
    if changes:
        _ensure_an_admin(conn)
        audit.record(conn, by, "user_updated", "user", username, f"{username} güncellendi", changes)


def _ensure_an_admin(conn: Any) -> None:
    n = conn.execute("SELECT count(*) AS n FROM orc.user_role r JOIN orc.user_account u USING (username) "
                     "WHERE r.role = 'admin' AND NOT u.disabled").fetchone()["n"]
    if n == 0:
        raise invalid("En az bir etkin platform yöneticisi kalmalı.")


def set_password(conn: Any, by: str, username: str, new: str, *, current: str | None = None,
                 must_change: bool = False) -> None:
    row = conn.execute("SELECT password_hash FROM orc.user_account WHERE username = %s FOR UPDATE", (username,)).fetchone()
    if row is None:
        raise not_found("Kullanıcı")
    if current is not None and not passwords.verify_password(current, row["password_hash"]):
        raise ServiceError(400, "wrong_password", "Şu anki parola hatalı.")
    problems = passwords.policy_problems(new, username)
    if problems:
        raise invalid(" ".join(problems))
    if current is not None and current == new:
        raise invalid("Yeni parola eskisiyle aynı olamaz.")
    conn.execute("UPDATE orc.user_account SET password_hash = %s, must_change_password = %s, failed_logins = 0, "
                 "locked_until = NULL, password_breached = false, session_version = session_version + 1 "
                 "WHERE username = %s", (passwords.hash_password(new), must_change, username))
    action = "password_changed" if by == username else "password_reset"
    audit.record(conn, by, action, "user", username,
                 "Parola değişti" if by == username else f"{username} parolası sıfırlandı")


def reset_password(conn: Any, by: str, username: str) -> str:
    new = passwords.generate()
    set_password(conn, by, username, new, must_change=True)
    return new


@dataclass
class LoginResult:
    ok: bool
    user: dict[str, Any] | None = None
    reason: str = ""          # bad_credentials | locked | demo_disabled | disabled


def login(conn: Any, username: str, password: str, *, client_ip: str, allow_demo: bool, threshold: int,
          lockout_minutes: int) -> LoginResult:
    """Kimlik doğrulama. Başarısızlığın nedeni kullanıcıya ayrıntılı söylenmez (kilit hariç); denetim izine yazılır."""
    username = (username or "").strip().lower()
    row = None
    if USERNAME.match(username):
        row = conn.execute("SELECT * FROM orc.user_account WHERE username = %s FOR UPDATE", (username,)).fetchone()
    now = datetime.now(UTC)
    if row and row["locked_until"] and row["locked_until"] > now:
        passwords.verify_password(password, None)           # süre eşitliği
        audit.record(conn, username, "login_failed", "user", username, "Kilitli hesaba giriş denemesi",
                     {"ip": client_ip, "reason": "locked"})
        return LoginResult(False, reason="locked")
    ok = passwords.verify_password(password, row["password_hash"] if row else None)
    if not ok or row is None or row["disabled"]:
        if row is not None:
            failed = row["failed_logins"] + 1
            locked = now + timedelta(minutes=lockout_minutes) if failed >= threshold else None
            conn.execute("UPDATE orc.user_account SET failed_logins = %s, locked_until = %s WHERE username = %s",
                         (0 if locked else failed, locked, username))
            audit.record(conn, username, "login_failed", "user", username,
                         "Hatalı giriş" + (f"; hesap {lockout_minutes} dakika kilitlendi" if locked else ""),
                         {"ip": client_ip, "reason": "disabled" if (ok and row["disabled"]) else "bad_password",
                          "locked": bool(locked)})
        else:
            audit.record(conn, "anonim", "login_failed", "user", "", "Bilinmeyen kullanıcı adıyla giriş denemesi",
                         {"ip": client_ip, "reason": "unknown_user"})
        return LoginResult(False, reason="bad_credentials")
    if row["is_demo"] and not allow_demo:
        audit.record(conn, username, "login_failed", "user", username, "Demo hesabı bu kurulumda kapalı",
                     {"ip": client_ip, "reason": "demo_disabled"})
        return LoginResult(False, reason="demo_disabled")
    conn.execute("UPDATE orc.user_account SET failed_logins = 0, locked_until = NULL, last_login_at = now() "
                 "WHERE username = %s", (username,))
    if passwords.needs_rehash(row["password_hash"]):
        conn.execute("UPDATE orc.user_account SET password_hash = %s WHERE username = %s",
                     (passwords.hash_password(password), username))
    audit.record(conn, username, "login", "user", username, "Giriş", {"ip": client_ip})
    if not row["password_breached"] and _breached_at_login(password):
        # ASVS 2.1.7: girişte de denetlenir. Parola doğru olduğu için kişi girer ama değiştirmeden ilerleyemez.
        conn.execute("UPDATE orc.user_account SET must_change_password = true, password_breached = true "
                     "WHERE username = %s", (username,))
        audit.record(conn, username, "password_breached", "user", username,
                     "Parola sızmış parola listesinde çıktı; değiştirmesi istendi", {"ip": client_ip})
        row = {**row, "must_change_password": True, "password_breached": True}
    return LoginResult(True, user=row)


def _breached_at_login(password: str) -> bool:
    """Liste okunamazsa giriş engellenmez (kişi kilitlenmesin); parola değiştirirken kapalı başarısızlık geçerlidir."""
    try:
        return bool(passwords.is_breached(password))
    except passwords.BreachedListError:
        passwords.log.warning("Sızmış parola listesi okunamadı; giriş denetimi atlandı.")
        return False


def profile(conn: Any, username: str) -> dict[str, Any]:
    row = conn.execute("SELECT username, display_name, email, must_change_password, password_breached, is_demo, "
                       "last_login_at, notify_email FROM orc.user_account WHERE username = %s", (username,)).fetchone()
    if row is None:
        raise not_found("Kullanıcı")
    who = actor(conn, username)
    return {**row, "roles": sorted(who.roles), "owns": sorted(who.owns),
            "role_labels": [ROLE_LABELS[r] for r in sorted(who.roles)]}


def list_users(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT u.username, u.display_name, u.email, u.disabled, u.is_demo, u.must_change_password, u.last_login_at, "
        "u.locked_until, coalesce(array_agg(DISTINCT r.role) FILTER (WHERE r.role IS NOT NULL), '{}') AS roles, "
        "coalesce(array_agg(DISTINCT o.app) FILTER (WHERE o.app IS NOT NULL), '{}') AS owns "
        "FROM orc.user_account u LEFT JOIN orc.user_role r USING (username) LEFT JOIN orc.app_owner o USING (username) "
        "GROUP BY u.username ORDER BY u.username").fetchall()
    return [dict(r) for r in rows]


def warnings(conn: Any, allow_demo: bool, interval: int | None = None) -> list[str]:
    """Girişte yöneticiye ve güvenlik onaylayıcısına gösterilen kısa uyarılar; ayrıntı Yönetim → Canlıya hazırlık.

    ``interval`` verilirse arka plan işçisi de denetlenir (ADR-0025): son turu başarısızsa ya da durmuşsa öneriler ve
    bildirimler eskir. Hiç tur yoksa (sunucu yeni açıldı) uyarı yok.
    """
    from . import notify
    from .readiness import accounts, four_eyes
    out = [a["text"] for a in accounts(conn, allow_demo) if a["kind"] in ("security", "demo")]
    if interval is not None:
        hb = notify.heartbeat(conn, interval)
        if hb["state"] in ("failing", "stale"):
            out.insert(0, f"{notify.heartbeat_text(hb)} Ayrıntı: Yönetim → Bildirim kanalları.")
    eyes = four_eyes(conn, allow_demo)
    if eyes:
        out.append(f"Dört göz {len(eyes)} durumda tıkalı: bu talepleri onaylayacak kimse yok. Ayrıntı: Yönetim → Canlıya "
                   "hazırlık.")
    return out
