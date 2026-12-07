"""Plan imzası (Ed25519; ADR-0002). Kanonik JSON üzerinde imzalanır; ajan açık anahtarı sabitler.

Anahtar yenilemede (ADR-0013) ajan birden çok anahtara güvenebilir: ``verify_any`` zarfı güvenilen anahtarlardan biriyle
doğrular ve hangisi olduğunu döndürür. Güven bildirimi (``trust_statement``) mevcut anahtarla imzalanır ve sıradaki
anahtarı duyurur, emekli anahtarları geri çeker.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ENVELOPE_VERSION = 1
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{4}(:[0-9a-f]{4}){3}$")
TRUST_KIND = "trust"
TRUST_MINUTES = 10
MAX_TRUSTED_KEYS = 4
MAX_RETIRED_KEYS = 32


class SignatureError(ValueError):
    """İmza ya da zarf geçersiz."""


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def new_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def private_pem(key: Ed25519PrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def public_pem(key: Ed25519PrivateKey | Ed25519PublicKey) -> bytes:
    pub = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def load_private(pem: bytes) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SignatureError("imza anahtarı Ed25519 değil")
    return key


def load_public(pem: bytes) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(pem)
    if not isinstance(key, Ed25519PublicKey):
        raise SignatureError("açık anahtar Ed25519 değil")
    return key


def key_fingerprint(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    """Açık anahtarın SHA-256 parmak izi (ilk 16 onaltılık, 4'lü gruplar): panelde ve ajan ayarında karşılaştırılır."""
    digest = hashlib.sha256(public_pem(key)).hexdigest()[:16]
    return ":".join(digest[i:i + 4] for i in range(0, 16, 4))


def sign(key: Ed25519PrivateKey, payload: dict[str, Any]) -> dict[str, Any]:
    body = dict(payload, v=ENVELOPE_VERSION)
    sig = key.sign(canonical(body))
    return {"payload": body, "signature": base64.b64encode(sig).decode("ascii")}


def _parse(envelope: Any) -> tuple[dict[str, Any], bytes]:
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise SignatureError("zarf biçimi geçersiz")
    payload, signature = envelope["payload"], envelope["signature"]
    if not isinstance(payload, dict) or not isinstance(signature, str):
        raise SignatureError("zarf biçimi geçersiz")
    try:
        return payload, base64.b64decode(signature, validate=True)
    except ValueError as exc:
        raise SignatureError("imza doğrulanamadı") from exc


def _claims(payload: dict[str, Any], agent_id: str, now: datetime | None) -> dict[str, Any]:
    if payload.get("v") != ENVELOPE_VERSION:
        raise SignatureError("desteklenmeyen zarf sürümü")
    if payload.get("agent_id") != agent_id:
        raise SignatureError("iş başka bir ajana ait")
    try:
        expires = datetime.fromisoformat(str(payload.get("expires_at")))
    except ValueError as exc:
        raise SignatureError("son geçerlilik zamanı okunamadı") from exc
    if (now or datetime.now(UTC)) >= expires:
        raise SignatureError("işin süresi dolmuş")
    return payload


def verify(public: Ed25519PublicKey, envelope: dict[str, Any], *, agent_id: str, now: datetime | None = None
           ) -> dict[str, Any]:
    """Zarfı doğrular ve yükü döndürür. Denetimler: imza, sürüm, hedef ajan, son geçerlilik zamanı."""
    return verify_any({key_fingerprint(public): public}, envelope, agent_id=agent_id, now=now)[0]


def verify_any(publics: dict[str, Ed25519PublicKey], envelope: Any, *, agent_id: str, now: datetime | None = None
               ) -> tuple[dict[str, Any], str]:
    """Zarfı güvenilen anahtarlardan biriyle doğrular. Dönüş: (yük, imzalayan anahtarın parmak izi)."""
    payload, signature = _parse(envelope)
    body = canonical(payload)
    for fingerprint, public in publics.items():
        try:
            public.verify(signature, body)
        except InvalidSignature:
            continue
        return _claims(payload, agent_id, now), fingerprint
    raise SignatureError("imza doğrulanamadı")


def trust_statement(key: Ed25519PrivateKey, *, agent_id: str, app: str, env: str,
                    keys: list[Ed25519PrivateKey | Ed25519PublicKey], retired: list[str],
                    now: datetime | None = None) -> dict[str, Any]:
    """Ajana hangi anahtarlara güveneceğini bildirir (mevcut + sıradaki) ve emekli anahtarları geri çeker. Mevcut anahtarla
    imzalanır; ajan yalnız zaten güvendiği bir anahtarla imzalanmış bildirimi kabul eder."""
    now = now or datetime.now(UTC)
    return sign(key, {"kind": TRUST_KIND, "agent_id": agent_id, "app": app, "env": env, "issued_at": now.isoformat(),
                      "expires_at": (now + timedelta(minutes=TRUST_MINUTES)).isoformat(),
                      "keys": [{"fingerprint": key_fingerprint(k), "public_key": public_pem(k).decode("ascii")}
                               for k in keys],
                      "retired": sorted(retired)})


def read_trust(payload: dict[str, Any]) -> tuple[dict[str, Ed25519PublicKey], set[str], datetime]:
    """Doğrulanmış bildirimin içeriğini denetler: tür, en çok 4 anahtar, parmak izi anahtarla tutarlı, emekli listesi
    biçimli. Dönüş: (anahtarlar, emekli parmak izleri, düzenlenme zamanı)."""
    if payload.get("kind") != TRUST_KIND:
        raise SignatureError("güven bildirimi değil")
    keys, retired = payload.get("keys"), payload.get("retired")
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_TRUSTED_KEYS:
        raise SignatureError("güven bildiriminde anahtar listesi geçersiz")
    if not isinstance(retired, list) or len(retired) > MAX_RETIRED_KEYS or not all(
            isinstance(r, str) and FINGERPRINT_RE.match(r) for r in retired):
        raise SignatureError("güven bildiriminde emekli listesi geçersiz")
    out: dict[str, Ed25519PublicKey] = {}
    for item in keys:
        if not isinstance(item, dict) or not isinstance(item.get("public_key"), str):
            raise SignatureError("güven bildiriminde anahtar biçimi geçersiz")
        try:
            public = load_public(item["public_key"].encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise SignatureError("güven bildiriminde anahtar okunamadı") from exc
        fingerprint = key_fingerprint(public)
        if item.get("fingerprint") != fingerprint:
            raise SignatureError("güven bildiriminde parmak izi anahtarla uyuşmuyor")
        out[fingerprint] = public
    try:
        issued = datetime.fromisoformat(str(payload.get("issued_at")))
    except ValueError as exc:
        raise SignatureError("güven bildiriminin zamanı okunamadı") from exc
    return out, set(retired), issued
