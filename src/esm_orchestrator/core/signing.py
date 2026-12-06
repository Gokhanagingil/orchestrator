"""Plan imzası (Ed25519; ADR-0002). Kanonik JSON üzerinde imzalanır; ajan açık anahtarı sabitler."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ENVELOPE_VERSION = 1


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


def verify(public: Ed25519PublicKey, envelope: dict[str, Any], *, agent_id: str, now: datetime | None = None
           ) -> dict[str, Any]:
    """Zarfı doğrular ve yükü döndürür. Denetimler: imza, sürüm, hedef ajan, son geçerlilik zamanı."""
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise SignatureError("zarf biçimi geçersiz")
    payload, signature = envelope["payload"], envelope["signature"]
    if not isinstance(payload, dict) or not isinstance(signature, str):
        raise SignatureError("zarf biçimi geçersiz")
    try:
        public.verify(base64.b64decode(signature, validate=True), canonical(payload))
    except (InvalidSignature, ValueError) as exc:
        raise SignatureError("imza doğrulanamadı") from exc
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
