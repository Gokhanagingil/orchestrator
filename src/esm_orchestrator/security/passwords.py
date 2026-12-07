"""Parola özeti (scrypt, OWASP önerisi N=2^17, r=8, p=1) ve parola politikası. Standart kitaplık; ek bağımlılık yok.

Sızmış parola denetimi (ASVS 2.1.7, ADR-0015) kurum listesi verildiyse yapılır: ``use_breached_list``."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets

from .breached import BreachedList, BreachedListError

COST_LOG2 = 17          # testlerde düşürülür
R, P = 8, 1
MIN_LENGTH = 12
MAX_LENGTH = 256
_COMMON = {"parola123456", "password1234", "123456789012", "qwertyuiopas", "sifresifre12", "esmorchestrator",
           "orkestrator123", "admin1234567", "yonetici1234"}
_dummy: str | None = None
_breached: BreachedList | None = None
log = logging.getLogger("esm.passwords")
BREACHED = "Bu parola sızmış parolalar listesinde; başka bir parola seçin (başka yerde kullanıyorsanız orada da değiştirin)."
UNCHECKABLE = "Parola şu an sızmış parola listesine karşı denetlenemiyor; platform yöneticisine bildirin."


def use_breached_list(lst: BreachedList | None) -> None:
    """Sızmış parola listesini etkinleştirir (None: kapatır). Uygulama ve komut satırı açılırken bir kez çağrılır."""
    global _breached
    _breached = lst


def breached_list_active() -> bool:
    return _breached is not None


def is_breached(password: str) -> bool | None:
    """Liste yoksa None. Liste okunamıyorsa BreachedListError (çağıran kapalı başarısız olur)."""
    return None if _breached is None else _breached.contains(password)


def _scrypt(password: str, salt: bytes, log2: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** log2, r=R, p=P, maxmem=2 ** (log2 + 11), dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    raw = _scrypt(password, salt, COST_LOG2)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${COST_LOG2}${R}${P}${b64(salt)}${b64(raw)}"


def verify_password(password: str, stored: str | None) -> bool:
    """Sabit süreli karşılaştırma. Kayıt yoksa da aynı maliyette sahte doğrulama yapılır (kullanıcı adı sızmaz)."""
    global _dummy
    if not stored:
        _dummy = _dummy or hash_password(secrets.token_urlsafe(16))
        stored, password = _dummy, password + "\x00"
    try:
        algo, log2, r, p, salt, raw = stored.split("$")
        if algo != "scrypt" or int(r) != R or int(p) != P:
            return False
        got = _scrypt(password, base64.b64decode(salt), int(log2))
        return hmac.compare_digest(got, base64.b64decode(raw))
    except (ValueError, TypeError):
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return int(stored.split("$")[1]) < COST_LOG2
    except (IndexError, ValueError):
        return True


def policy_problems(password: str, username: str = "") -> list[str]:
    out = []
    if len(password) < MIN_LENGTH:
        out.append(f"Parola en az {MIN_LENGTH} karakter olmalı.")
    if len(password) > MAX_LENGTH:
        out.append(f"Parola en çok {MAX_LENGTH} karakter olabilir.")
    if username and username.lower() in password.lower():
        out.append("Parola kullanıcı adını içermemeli.")
    if password.lower() in _COMMON or len(set(password)) < 5:
        out.append("Parola çok kolay tahmin edilir; daha uzun ve karışık bir parola seçin.")
    if not out:
        try:
            if is_breached(password):
                out.append(BREACHED)
        except BreachedListError:
            log.warning("Sızmış parola listesi okunamadı; parola kabul edilmedi.")   # kapalı başarısızlık
            out.append(UNCHECKABLE)
    return out


def generate() -> str:
    """Tek kullanımlık parola: 20 karakter, karışıklığı yüksek, okunması kolay (benzer harfler yok)."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))
