"""Kullanım ölçümü (ADR-0020): üreticideki giriş rollerinin FDW oturumlarından "son okuma" zamanı.

Ne ölçülür, ne ölçülmez:

- Tüketicide ölçülemez: PostgreSQL yabancı tablo okumalarını ``pg_stat_*`` sayaçlarına yazmaz (gerçek ``postgres_fdw``
  ile sınandı). Ölçüm üretici ajanındadır.
- Üreticide her tüketici oturumu, giriş rolüyle açık bir FDW oturumudur. ``pg_stat_activity.query_start`` o oturumdaki
  son sorgunun zamanıdır ve oturum boşta beklerken korunur. Ajan yalnız rol başına **en son zamanı ve oturum sayısını**
  okur; sorgu metni, istemci adresi ya da veri okunmaz ve gönderilmez (CLAUDE.md kural 8).
- Zamanı görmek için ajan rolün yetkilerine sahip olmalıdır (``pg_has_role(…, 'USAGE')``): genel üreticide ajan giriş
  rolüne kendisi üye olur (``sqlgen.share_role_observer``); Evren'de E-F10. Göremiyorsa ``visible: false`` gönderilir ve
  orkestratör "ölçülmüyor" der; "okunmuyor" demez.
- Ajanın kendi yoklaması (``names.PROBE_APPLICATION`` adlı oturum, PostgreSQL 15+) sayılmaz.
- Örnekleme aralığından kısa süren ve kapanan tüketici oturumları görülmeyebilir: ölçüm "en az" bilgisidir. Bu yüzden
  ``since`` (kesintisiz gözlemin başlangıcı) da gönderilir; gözlem kesilirse (ajan uzun süre çalışmadıysa ya da görünürlük
  gittiyse) yeniden başlar.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from esm_orchestrator.core import names

from .config import AgentConfig
from .state import State

log = logging.getLogger("esm_agent")
STATE_KEY = "usage"
#: Bu süreden uzun örnek boşluğu gözlemi keser: "N gündür okunmadı" ancak kesintisiz gözlemle söylenebilir.
GAP = timedelta(hours=6)
MAX_ROLES = 500

SAMPLE_SQL = (
    "SELECT r.rolname AS role, "
    "pg_has_role(r.oid, 'USAGE') OR pg_has_role('pg_read_all_stats', 'USAGE') AS visible, "
    "count(a.pid) AS sessions, max(a.query_start) AS last_read "
    "FROM pg_roles r LEFT JOIN pg_stat_activity a ON a.usesysid = r.oid AND a.datname = current_database() "
    "AND a.application_name IS DISTINCT FROM %s "
    "WHERE starts_with(r.rolname, %s) GROUP BY r.oid, r.rolname ORDER BY r.rolname LIMIT %s")


def role_prefix(cfg: AgentConfig) -> str:
    return names.EVREN_ROLE_PREFIX if cfg.producer.adapter == "evren" else cfg.producer.role_prefix


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="seconds") if value else None


def sample(cfg: AgentConfig, conn: Any, state: State, now: datetime | None = None) -> dict[str, Any]:
    """Bir örnek alır ve durum dosyasındaki birikimle birleştirir: son okuma hiç geri gitmez; gözlem başlangıcı
    görünürlük ya da süreklilik kesilince yeniden başlar."""
    now = now or datetime.now(UTC)
    stored = state.get(STATE_KEY) or {}
    previous = _when(stored.get("sampled_at"))
    continuous = previous is not None and timedelta(0) <= now - previous <= GAP
    old = stored.get("roles") or {}
    roles: dict[str, dict[str, Any]] = {}
    for r in conn.execute(SAMPLE_SQL, (names.PROBE_APPLICATION, role_prefix(cfg), MAX_ROLES)).fetchall():
        prev = old.get(r["role"]) or {}
        visible = bool(r["visible"])
        seen = _when(r["last_read"]) if visible else None
        last = max((t for t in (_when(prev.get("last_read")), seen) if t is not None), default=None)
        since = _when(prev.get("since")) if visible and continuous and prev.get("visible") else None
        roles[r["role"]] = {"visible": visible, "sessions": int(r["sessions"]), "last_read": _iso(last),
                            "since": _iso(since or (now if visible else None))}
    current = {"sampled_at": _iso(now), "roles": roles}
    state.put(STATE_KEY, current)
    return current


def try_sample(cfg: AgentConfig, conn: Any, state: State) -> bool:
    """Ölçüm hatası ajanın işini durdurmaz: günlüğe yazılır, sonraki turda yeniden denenir."""
    try:
        sample(cfg, conn, state)
        return True
    except psycopg.Error as exc:
        log.warning("kullanım ölçümü alınamadı: %s", type(exc).__name__)
        return False


def report(cfg: AgentConfig, state: State) -> dict[str, Any]:
    """Katalogla giden özet: rol başına görünürlük, açık oturum sayısı, son okuma ve gözlem başlangıcı."""
    stored = state.get(STATE_KEY) or {}
    return {"v": 1, "sampled_at": stored.get("sampled_at"), "interval_seconds": cfg.usage_seconds,
            "roles": [{"role": k, **v} for k, v in sorted((stored.get("roles") or {}).items())]}
