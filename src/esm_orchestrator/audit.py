"""Denetim izi: her yazma işlemi zincirli kayda düşer (CLAUDE.md kural 9).

Her kaydın özeti, bir öncekinin özetini ve kaydın kanonik içeriğini kapsar; bir kayıt değişir ya da silinirse zincir
``verify`` ile kırık görünür (tablo ayrıca tetikleyiciyle yalnız eklenir). Ayrıntıya sır yazılmaz: anahtar adı sır
çağrıştıranlar ``[gizli]`` olur.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

LOCK_KEY = 0x45534D4F52430002
GENESIS = "0" * 64
_SENSITIVE = re.compile(r"pass|parola|sifre|şifre|secret|token|verifier|private|cookie|csrf|sslkey", re.I)

ACTION_LABELS = {
    "onboarding_saved": "Katılım analizi kaydedildi", "suggestion_accepted": "Öneri kabul edildi",
    "suggestion_dismissed": "Öneri kapatıldı", "health_changed": "Bağlantı sağlığı değişti",
    "login": "Giriş", "login_failed": "Hatalı giriş", "logout": "Çıkış", "password_changed": "Parola değişti",
    "password_reset": "Parola sıfırlandı", "user_created": "Kullanıcı eklendi", "user_updated": "Kullanıcı güncellendi",
    "app_created": "Uygulama eklendi", "app_updated": "Uygulama güncellendi", "instance_saved": "Veritabanı kaydedildi",
    "catalog_ingested": "Katalog alındı", "classification_set": "Veri sınıfı değişti",
    "request_created": "Talep açıldı", "request_approved": "Talep onaylandı", "request_rejected": "Talep reddedildi",
    "approval_given": "Onay verildi", "request_cancelled": "Talep geri çekildi", "policy_changed": "Onay politikası değişti",
    "agent_registered": "Ajan kaydedildi", "agent_revoked": "Ajan iptal edildi", "agent_connected": "Ajan bağlandı",
    "request_applying": "Uygulama başladı", "request_done": "Talep tamamlandı", "request_failed": "Talep durdu",
    "request_retried": "Yeniden denendi",
    "setting_change_proposed": "Ayar değişikliği önerildi", "setting_change_applied": "Ayar değişti",
    "setting_change_rejected": "Ayar değişikliği reddedildi", "setting_change_withdrawn": "Ayar önerisi geri çekildi",
    "setting_change_stale": "Ayar önerisi eskidi",
    "agent_token_requested": "Ajan yeni belirteç istedi", "agent_token_rotated": "Ajan belirteci yenilendi",
    "password_breached": "Parola sızmış listede çıktı", "notifications_read": "Bildirimler okundu",
    "notification_prefs_changed": "Bildirim tercihi değişti", "notify_test": "Deneme bildirimi",
    "password_change_failed": "Parola değiştirme reddedildi", "audit_exported": "Kayıt dışa aktarıldı",
    "contract_deprecated": "Sözleşmeye kapanış tarihi verildi", "contract_undeprecated": "Kapanış tarihi kaldırıldı",
    "class_change_proposed": "Sınıf düşürme önerildi", "class_change_applied": "Sınıf düşürüldü",
    "class_change_rejected": "Sınıf düşürme reddedildi", "class_change_withdrawn": "Sınıf düşürme geri çekildi",
    "class_change_stale": "Sınıf düşürme önerisi eskidi",
    "classification_override_superseded": "Sahip kararı kalktı (kaynak sıkılaştırdı)",
}


def scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[gizli]" if _SENSITIVE.search(str(k)) else scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def _canonical(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def digest(prev_hash: str, at: datetime, actor: str, action: str, object_type: str, object_id: str, summary: str,
           detail: dict[str, Any]) -> str:
    body = {"at": at.astimezone(UTC).isoformat(), "actor": actor, "action": action, "object_type": object_type,
            "object_id": object_id, "summary": summary, "detail": detail}
    return hashlib.sha256(prev_hash.encode("ascii") + b"|" + _canonical(body)).hexdigest()


def record(conn: Any, actor: str, action: str, object_type: str, object_id: str | int, summary: str,
           detail: dict[str, Any] | None = None) -> int:
    """Kaydı çağıranın işlemi içinde ekler (iş geri alınırsa kayıt da geri alınır)."""
    detail = json.loads(_canonical(scrub(detail or {})))
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
    last = conn.execute("SELECT hash FROM orc.audit_event ORDER BY id DESC LIMIT 1").fetchone()
    prev = _first(last) if last else GENESIS
    at = datetime.now(UTC)
    h = digest(prev, at, actor, action, object_type, str(object_id), summary, detail)
    row = conn.execute("INSERT INTO orc.audit_event (at, actor, action, object_type, object_id, summary, detail, prev_hash, "
                       "hash) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id",
                       (at, actor, action, object_type, str(object_id), summary, json.dumps(detail, ensure_ascii=False),
                        prev, h)).fetchone()
    return _first(row)


def verify(conn: Any) -> dict[str, Any]:
    """Zinciri baştan doğrular. Sonuç: geçerli mi, kayıt sayısı, ilk kırık kaydın numarası."""
    prev = GENESIS
    count = 0
    cur = conn.execute("SELECT id, at, actor, action, object_type, object_id, summary, detail, prev_hash, hash "
                       "FROM orc.audit_event ORDER BY id")
    for row in cur:
        r = row if isinstance(row, dict) else dict(zip([d.name for d in cur.description], row, strict=True))
        count += 1
        expected = digest(prev, r["at"], r["actor"], r["action"], r["object_type"], r["object_id"], r["summary"],
                          r["detail"])
        if r["prev_hash"] != prev or r["hash"] != expected:
            return {"ok": False, "count": count, "broken_at": r["id"]}
        prev = r["hash"]
    return {"ok": True, "count": count, "broken_at": None}


def _first(row: Any) -> Any:
    return next(iter(row.values())) if isinstance(row, dict) else row[0]
