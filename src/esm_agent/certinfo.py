"""Ajanın istemci sertifikası hakkında bilgi (ADR-0021): ad ve bitiş tarihi. Anahtar okunmaz.

Sertifikayı kurum PKI'si verir ve yeniler; ajan yalnız dosyayı kullanır. Bilgi ``esm-agent check`` çıktısında ve
``hello`` yeteneklerinde görünür: panel, bitişi yaklaşan sertifika için öneri üretir. Bu değer ajanın kendi bildirimidir;
sertifikanın geçerliliğine ters vekil karar verir.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.x509.oid import NameOID

from esm_orchestrator.core.clientcert import expected_cn

from .config import AgentConfig

WARN_DAYS = 30


def describe(cfg: AgentConfig, now: datetime | None = None) -> dict[str, Any] | None:
    if not cfg.client_cert_file:
        return None
    try:
        cert = x509.load_pem_x509_certificate(Path(cfg.client_cert_file).read_bytes())
    except (OSError, ValueError):
        return None
    names = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    cn = str(names[0].value) if len(names) == 1 else None
    not_after = cert.not_valid_after_utc
    return {"cn": cn, "expected_cn": expected_cn(cfg.app, cfg.env),
            "not_after": not_after.isoformat(timespec="seconds"),
            "days_left": (not_after - (now or datetime.now(UTC))).days}
