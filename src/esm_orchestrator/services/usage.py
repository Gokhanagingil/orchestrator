"""Kullanım ölçümü (ADR-0020): üretici ajanının gönderdiği rol başına son okuma → bağlantı.

Ölçüm ajanındır, karar tüketici sahibinin. Orkestratör yalnız gösterir ve "okunmayan bağlantı" önerisi üretir; kendisi
hiçbir bağlantıyı kesmez (ADR-0009). "Görülmedi" "okunmadı" demek değildir: örnekleme aralığından kısa süren oturumlar
görülmeyebilir. Bu yüzden öneri yalnız kesintisiz gözlem eşik kadar sürdüyse ve bilgi düzeyinde çıkar.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from ..core import names
from ..core import plan as plan_mod
from . import catalog
from .requests import spec_to_sub

#: Bu süreden eski ölçüm "güncel değil" sayılır (üretici ajanı çevrimdışı): öneri üretilmez.
STALE = timedelta(days=1)
#: Ajan saatiyle orkestratör saati arasındaki kabul edilen fark; ileriki zaman yok sayılır.
SKEW = timedelta(minutes=10)
MAX_ITEMS = 500


def _when(value: Any, now: datetime) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    if t.tzinfo is None or t > now + SKEW:
        return None
    return t


def _clean(report: Any, now: datetime) -> dict[str, dict[str, Any]]:
    """Ajan raporunu doğrular; biçimsiz öğe yok sayılır (ölçüm yardımcı bilgidir, katalogu reddettirmez)."""
    if not isinstance(report, dict) or report.get("v") != 1 or not isinstance(report.get("roles"), list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for item in report["roles"][:MAX_ITEMS]:
        if not isinstance(item, dict) or not names.is_ident(item.get("role")) or not isinstance(item.get("visible"), bool):
            continue
        sessions = item.get("sessions")
        out[item["role"]] = {
            "visible": item["visible"],
            "sessions": sessions if isinstance(sessions, int) and not isinstance(sessions, bool)
            and 0 <= sessions <= 100_000 else 0,
            "last_read_at": _when(item.get("last_read"), now) if item["visible"] else None,
            "observed_since": _when(item.get("since"), now) if item["visible"] else None,
        }
    return out


def ingest(conn: Any, inst: dict[str, Any], report: Any) -> int:
    """Üretici katalogundaki ``usage`` raporu: rol adı plandaki giriş rolüyle eşleşen etkin bağlantılara yazılır."""
    now = datetime.now(UTC)
    roles = _clean(report, now)
    if not roles:
        return 0
    producer = catalog.instance_model(inst)
    count = 0
    for s in conn.execute(
            "SELECT s.id, s.spec, s.applied_spec, c.version FROM orc.subscription s JOIN orc.contract c ON c.id = s.contract_id "
            "WHERE c.instance_id = %s AND s.status IN ('active', 'broken')", (inst["id"],)).fetchall():
        sub = spec_to_sub(s["applied_spec"] or s["spec"], s["version"])
        item = roles.get(plan_mod.producer_role(sub, producer))
        if item is None:
            continue
        conn.execute(
            "INSERT INTO orc.subscription_usage AS u (subscription_id, visible, sessions, last_read_at, observed_since, "
            "reported_at) VALUES (%(id)s, %(visible)s, %(sessions)s, %(last)s, %(since)s, now()) "
            "ON CONFLICT (subscription_id) DO UPDATE SET visible = EXCLUDED.visible, sessions = EXCLUDED.sessions, "
            "last_read_at = GREATEST(u.last_read_at, EXCLUDED.last_read_at), observed_since = EXCLUDED.observed_since, "
            "reported_at = now()",
            {"id": s["id"], "visible": item["visible"], "sessions": item["sessions"], "last": item["last_read_at"],
             "since": item["observed_since"]})
        count += 1
    return count


def load(conn: Any) -> dict[int, dict[str, Any]]:
    return {r["subscription_id"]: r for r in conn.execute("SELECT * FROM orc.subscription_usage")}


def brief(conn: Any, sub_row: dict[str, Any], row: dict[str, Any] | None = None, now: datetime | None = None
          ) -> dict[str, Any]:
    """Bağlantı ekranı için: ``state`` unknown (ölçüm gelmedi) | hidden (ajan zamanları göremiyor) | stale (ölçüm eski)
    | seen (son okuma var) | not_seen (gözlem boyunca okuma görülmedi)."""
    now = now or datetime.now(UTC)
    if row is None:
        row = conn.execute("SELECT * FROM orc.subscription_usage WHERE subscription_id = %s",
                           (sub_row["id"],)).fetchone()
    if row is None:
        return {"state": "unknown"}
    out: dict[str, Any] = {"reported_at": row["reported_at"], "sessions": row["sessions"],
                           "last_read_at": row["last_read_at"], "observed_since": row["observed_since"]}
    if row["last_read_at"]:
        out["days"] = max((now - row["last_read_at"]).days, 0)
    if row["observed_since"]:
        out["observed_days"] = max((now - row["observed_since"]).days, 0)
    if not row["visible"]:
        out["state"] = "hidden"
    elif now - row["reported_at"] > STALE:
        out["state"] = "stale"
    else:
        out["state"] = "seen" if row["last_read_at"] else "not_seen"
    return out


def idle(info: dict[str, Any], threshold_days: int) -> bool:
    """Öneri koşulu: güncel ve görünür ölçüm, kesintisiz gözlem en az eşik kadar, son okuma eşikten eski ya da hiç."""
    if info.get("state") not in ("seen", "not_seen") or info.get("observed_days", -1) < threshold_days:
        return False
    return info["state"] == "not_seen" or info.get("days", 0) >= threshold_days
