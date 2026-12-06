"""SCRAM-SHA-256 doğrulayıcısı (RFC 5802 / 7677; PostgreSQL biçimi) — ADR-0003.

Tüketici ajanı parolayı üretir ve yalnız doğrulayıcıyı gönderir; üretici ajanı giriş rolünü bununla açar. Parolanın
kendisi tüketici veritabanı sunucusundan çıkmaz.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

ITERATIONS = 4096
_VERIFIER = re.compile(r"^SCRAM-SHA-256\$(?P<it>[0-9]{4,7}):(?P<salt>[A-Za-z0-9+/=]{16,64})\$"
                       r"(?P<stored>[A-Za-z0-9+/=]{44}):(?P<server>[A-Za-z0-9+/=]{44})$")


def new_password() -> str:
    """256 bit rastgele parola (URL güvenli, tırnak ve ters bölü içermez)."""
    return secrets.token_urlsafe(32)


def verifier(password: str, *, salt: bytes | None = None, iterations: int = ITERATIONS) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def is_verifier(value: object) -> bool:
    if not isinstance(value, str):
        return False
    m = _VERIFIER.match(value)
    return bool(m) and int(m.group("it")) >= ITERATIONS


def fingerprint(value: str) -> str:
    """Panelde ve günlükte doğrulayıcının yerine gösterilen kısa iz (ilk 12 onaltılık)."""
    return hashlib.sha256(value.encode("ascii")).hexdigest()[:12]
