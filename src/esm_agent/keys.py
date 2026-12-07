"""Ajanın güvendiği orkestratör imza anahtarları (ADR-0013).

Başlangıçta yalnız ayarda sabitlenen anahtar vardır (ilk bağlantıda güvenme yok). Orkestratör anahtarını yenilerken
sıradaki anahtarı, **zaten güvenilen** bir anahtarla imzalı güven bildirimiyle duyurur; ajan onu durum dosyasına yazar.
Anahtar değiştikten sonra gelen bildirim eski anahtarı emekliye ayırır; emekli anahtar bir daha kabul edilmez (ayarda
yazılı olsa bile).

Kurallar: bildirimi imzalayan anahtar o bildirimle emekliye ayrılamaz; güvenilen anahtar kümesi hiçbir zaman boş kalmaz;
daha eski tarihli bildirim yenisinin yerine geçmez; bildirimdeki anahtar listesi yetkilidir (önceden öğrenilip listede
olmayan anahtar düşer, ayardaki anahtar emekli değilse kalır).
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from esm_orchestrator.core import signing

from .config import AgentConfig
from .errors import AgentError
from .state import State

log = logging.getLogger("esm_agent")
STATE_KEY = "trusted_keys"


def _stored(state: State | None) -> dict[str, Any]:
    return (state.get(STATE_KEY) if state else None) or {"keys": [], "retired": [], "issued_at": None}


def trusted(cfg: AgentConfig, state: State | None) -> dict[str, Any]:
    """Parmak izi → açık anahtar. Ayardaki anahtar + bildirimle öğrenilenler − emekliler."""
    stored = _stored(state)
    retired = set(stored["retired"])
    keys = {signing.key_fingerprint(cfg.public_key): cfg.public_key}
    for item in stored["keys"]:
        keys.setdefault(item["fingerprint"], signing.load_public(item["public_key"].encode("ascii")))
    out = {fp: k for fp, k in keys.items() if fp not in retired}
    if not out:                       # yalnız durum dosyası elle bozulursa: güvenilecek anahtar kalmadıysa iş uygulanmaz
        raise AgentError("invariant", "Güvenilen imza anahtarı kalmadı; ajan ayarındaki açık anahtarı güncelleyin.")
    return out


def apply_statement(cfg: AgentConfig, state: State, envelope: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """Güven bildirimini doğrular ve uygular. Değişiklik yoksa ya da bildirim eskiyse None; değiştiyse özet döner."""
    try:
        payload, signer = signing.verify_any(trusted(cfg, state), envelope, agent_id=cfg.agent_id, now=now)
        keys, retired, issued = signing.read_trust(payload)
    except signing.SignatureError as exc:
        raise AgentError("signature", f"Güven bildirimi reddedildi: {exc}") from exc
    if payload.get("app") != cfg.app or payload.get("env") != cfg.env:
        raise AgentError("invariant", "Güven bildirimi başka bir uygulama ya da ortam için.")
    stored = _stored(state)
    if stored["issued_at"] and issued <= datetime.fromisoformat(stored["issued_at"]):
        return None
    all_retired = (set(stored["retired"]) | retired) - {signer}      # imzalayan kendini emekliye ayıramaz
    learned = [{"fingerprint": fp, "public_key": signing.public_pem(k).decode("ascii")}
               for fp, k in sorted(keys.items()) if fp not in all_retired]
    config_fp = signing.key_fingerprint(cfg.public_key)
    after = ({config_fp} | {k["fingerprint"] for k in learned}) - all_retired
    if not after:
        raise AgentError("invariant", "Güven bildirimi bütün anahtarları geri çekiyor; uygulanmadı.")
    before = set(trusted(cfg, state))
    state.put(STATE_KEY, {"keys": learned, "retired": sorted(all_retired), "issued_at": issued.isoformat()})
    added, removed = sorted(after - before), sorted(before - after)
    if added or removed:
        log.info("imza anahtarları güncellendi: eklenen %s, çıkarılan %s", added or "-", removed or "-")
        return {"added": added, "removed": removed, "trusted": sorted(after)}
    return None
