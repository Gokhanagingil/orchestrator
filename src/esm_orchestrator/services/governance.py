"""Platform ayarlarının dört gözle değiştirilmesi (ADR-0011): onay politikası, öneri eşikleri, ajan belirteci süresi.

Ayar doğrudan değişmez. Platform yöneticisi gerekçeyle önerir; **başka** bir yönetici ya da güvenlik onaylayıcısı onaylar.
Gevşetme (bir onayın kalkması, bir eşiğin büyümesi, belirteç süresinin uzaması) yalnız güvenlik onaylayıcısının onayıyla
uygulanır. Onay anında ayar öneriden sonra değişmişse öneri "eskidi" olur ve uygulanmaz (sessiz üzerine yazma yok).
Her adım denetim izine düşer; öneren karar veremez kuralı veritabanı kısıtıyla da korunur.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .. import audit
from ..core import approvals
from ..core.approvals import Actor
from .errors import conflict, forbidden, invalid, not_found

PROPOSER_ROLES = frozenset({"admin"})
DECIDER_ROLES = frozenset({"admin", "security_approver"})
STATUS_LABELS = {"pending": "Onay bekliyor", "applied": "Uygulandı", "rejected": "Reddedildi",
                 "withdrawn": "Geri çekildi", "stale": "Eskidi (ayar bu arada değişti)"}


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str                          # flag: açık = daha sıkı · number: büyük = daha gevşek
    minimum: int = 0
    maximum: int = 0
    unit: str = ""


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    help: str
    fields: tuple[Field, ...]
    defaults: dict[str, Any] = field(default_factory=dict)


SPECS: dict[str, Spec] = {
    "approval_policy": Spec(
        "approval_policy", "Onay politikası",
        "Bir onayı kaldırmak gevşetmedir ve yalnız güvenlik onaylayıcısının onayıyla uygulanır. Ortamların karışmaması ve "
        "talep edenin onaylayamaması kapatılamaz kurallardır.",
        tuple(Field(k, v, "flag") for k, v in approvals.POLICY_LABELS.items()), dict(approvals.DEFAULT_POLICY)),
    "insights": Spec(
        "insights", "Öneri eşikleri",
        "Eşiği büyütmek uyarıyı geciktirir (gevşetme).",
        (Field("credential_max_age_days", "FDW parolasının en çok yaşı", "number", 30, 730, "gün"),
         Field("agent_offline_minutes", "Ajan bu süre görünmezse çevrimdışı say", "number", 5, 1440, "dakika"),
         Field("unused_contract_days", "Kullanılmayan sözleşme önerisi", "number", 7, 365, "gün"),
         Field("idle_subscription_days", "Okunmayan bağlantı önerisi", "number", 7, 365, "gün")),
        {"credential_max_age_days": 180, "agent_offline_minutes": 20, "unused_contract_days": 30,
         "idle_subscription_days": 30}),
    "agent_token": Spec(
        "agent_token", "Ajan belirteci",
        "Ajan süresinin son üçte birinde belirtecini kendisi yeniler. Süreyi uzatmak gevşetmedir; yeni süre bundan sonra "
        "verilen belirteçlere uygulanır.",
        (Field("lifetime_days", "Belirtecin geçerlilik süresi", "number", 7, 365, "gün"),),
        {"lifetime_days": 90}),
    "agent_mtls": Spec(
        "agent_mtls", "Ajan istemci sertifikası (mTLS)",
        "Sertifikayı ters vekil kurum PKI'sinin ajan CA'sıyla doğrular; orkestratör adın ajanla eşleşmesine bakar "
        "(CN=esm-agent.<uygulama>.<ortam>). Önce 'eşleşmeli'yi açın; Ajanlar ekranında bütün ajanların sertifikası "
        "'Eşleşiyor' görününce 'zorunlu'yu açın. Kapatmak gevşetmedir (ADR-0021).",
        (Field("bind", "Sunulan sertifika ajanla eşleşmeli", "flag"),
         Field("required", "Ajan sertifikası zorunlu", "flag")),
        {"bind": False, "required": False}),
}


def current(conn: Any, key: str) -> dict[str, Any]:
    spec = SPECS[key]
    row = conn.execute("SELECT value FROM orc.setting WHERE key = %s", (key,)).fetchone()
    stored = row["value"] if row else {}
    return {f.name: stored.get(f.name, spec.defaults[f.name]) for f in spec.fields}


def normalize(key: str, value: Any) -> dict[str, Any]:
    """Önerilen değeri doğrular: bilinmeyen alan yok, tip ve sınır doğru. Eksik alan önerilmiş sayılmaz (hata)."""
    spec = SPECS.get(key)
    if spec is None:
        raise not_found("Ayar")
    if not isinstance(value, dict):
        raise invalid("Değer bir alan sözlüğü olmalı.")
    names = {f.name for f in spec.fields}
    unknown, missing = sorted(set(value) - names), sorted(names - set(value))
    if unknown or missing:
        raise invalid("Alanlar ayarın alanlarıyla aynı olmalı.", {"unknown": unknown, "missing": missing})
    out: dict[str, Any] = {}
    for f in spec.fields:
        v = value[f.name]
        if f.kind == "flag":
            if not isinstance(v, bool):
                raise invalid(f"{f.label}: açık ya da kapalı olmalı.")
        elif isinstance(v, bool) or not isinstance(v, int) or not f.minimum <= v <= f.maximum:
            raise invalid(f"{f.label}: {f.minimum}–{f.maximum} {f.unit} arasında tam sayı olmalı.")
        out[f.name] = v
    return out


def diff(key: str, old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Alan bazında fark; her alan için gevşetme mi."""
    out = []
    for f in SPECS[key].fields:
        a, b = old[f.name], new[f.name]
        if a == b:
            continue
        relaxes = (a is True and b is False) if f.kind == "flag" else b > a
        out.append({"field": f.name, "label": f.label, "old": a, "new": b, "unit": f.unit, "relaxes": relaxes})
    return out


_ROW = "SELECT * FROM orc.setting_change WHERE id = %s"
_ROW_LOCKED = "SELECT * FROM orc.setting_change WHERE id = %s FOR UPDATE"


def _row(conn: Any, change_id: int, *, lock: bool = False) -> dict[str, Any]:
    row = conn.execute(_ROW_LOCKED if lock else _ROW, (change_id,)).fetchone()
    if row is None:
        raise not_found("Ayar değişikliği önerisi")
    return row


def can_decide(who: Actor, row: dict[str, Any]) -> bool:
    if row["status"] != "pending" or row["proposed_by"] == who.username:
        return False
    return "security_approver" in who.roles if row["relaxes"] else bool(DECIDER_ROLES & who.roles)


def view(row: dict[str, Any], who: Actor) -> dict[str, Any]:
    return {"id": row["id"], "key": row["key"], "label": SPECS[row["key"]].label, "changes": row["changes"],
            "relaxes": row["relaxes"], "reason": row["reason"], "status": row["status"],
            "status_label": STATUS_LABELS[row["status"]], "proposed_by": row["proposed_by"],
            "proposed_at": row["proposed_at"], "decided_by": row["decided_by"], "decided_at": row["decided_at"],
            "decision_note": row["decision_note"],
            "needs": "Güvenlik onaylayıcısı (gevşetme)" if row["relaxes"] else "Başka bir yönetici ya da güvenlik onaylayıcısı",
            "can_decide": can_decide(who, row),
            "can_withdraw": row["status"] == "pending" and row["proposed_by"] == who.username}


def overview(conn: Any, who: Actor) -> dict[str, Any]:
    items = []
    for spec in SPECS.values():
        items.append({"key": spec.key, "label": spec.label, "help": spec.help, "value": current(conn, spec.key),
                      "defaults": spec.defaults,
                      "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "min": f.minimum, "max": f.maximum,
                                  "unit": f.unit} for f in spec.fields]})
    rows = conn.execute("SELECT * FROM orc.setting_change ORDER BY (status = 'pending') DESC, proposed_at DESC LIMIT 30"
                        ).fetchall()
    return {"settings": items, "changes": [view(r, who) for r in rows],
            "can_propose": bool(PROPOSER_ROLES & who.roles)}


def pending_for(conn: Any, who: Actor) -> list[dict[str, Any]]:
    """Kişinin karar verebileceği açık öneriler (onay kutusu)."""
    rows = conn.execute("SELECT * FROM orc.setting_change WHERE status = 'pending' ORDER BY proposed_at").fetchall()
    return [view(r, who) for r in rows if can_decide(who, r)]


def propose(conn: Any, who: Actor, key: str, value: Any, reason: str) -> dict[str, Any]:
    if not PROPOSER_ROLES & who.roles:
        raise forbidden("Ayar değişikliğini platform yöneticisi önerir.")
    new = normalize(key, value)
    reason = (reason or "").strip()
    if not 10 <= len(reason) <= 500:
        raise invalid("Gerekçe 10–500 karakter olmalı: neden değişiyor, kimin isteği?")
    old = current(conn, key)
    changes = diff(key, old, new)
    if not changes:
        raise invalid("Önerilen değer şu anki değerle aynı.")
    if conn.execute("SELECT 1 FROM orc.setting_change WHERE key = %s AND status = 'pending'", (key,)).fetchone():
        raise conflict("Bu ayar için onay bekleyen bir öneri var; önce o sonuçlanmalı ya da geri çekilmeli.")
    relaxes = any(c["relaxes"] for c in changes)
    row = conn.execute(
        "INSERT INTO orc.setting_change (key, old_value, new_value, changes, relaxes, reason, proposed_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (key, json.dumps(old), json.dumps(new), json.dumps(changes), relaxes, reason, who.username)).fetchone()
    audit.record(conn, who.username, "setting_change_proposed", "setting", str(row["id"]),
                 f"{SPECS[key].label} değişikliği önerildi" + (" (gevşetme: güvenlik onayı gerekir)" if relaxes else ""),
                 {"key": key, "changes": changes, "reason": reason})
    return view(row, who)


def decide(conn: Any, who: Actor, change_id: int, verdict: str, note: str, *, is_demo: bool = False) -> dict[str, Any]:
    row = _row(conn, change_id, lock=True)
    if row["status"] != "pending":
        raise conflict("Bu öneri artık karar beklemiyor.")
    if row["proposed_by"] == who.username:
        raise forbidden("Öneren kendi önerisine karar veremez (dört göz).")
    if not can_decide(who, row):
        raise forbidden("Bu gevşetmeyi yalnız güvenlik onaylayıcısı onaylar." if row["relaxes"]
                        else "Ayar değişikliğine yönetici ya da güvenlik onaylayıcısı karar verir.")
    note = (note or "").strip()
    if verdict not in ("approve", "reject"):
        raise invalid("Karar onay ya da ret olmalı.")
    if verdict == "reject" and len(note) < 5:
        raise invalid("Ret gerekçesi yazın (en az 5 karakter).")
    label = SPECS[row["key"]].label
    detail = {"key": row["key"], "changes": row["changes"], "note": note, "demo": is_demo}
    if verdict == "reject":
        status, action, summary = "rejected", "setting_change_rejected", f"{label} değişikliği reddedildi"
    elif current(conn, row["key"]) != row["old_value"]:
        status, action, summary = "stale", "setting_change_stale", f"{label} değişikliği uygulanmadı: ayar öneriden sonra değişti"
    else:
        status, action, summary = "applied", "setting_change_applied", f"{label} değişti (onaylayan {who.username})"
        conn.execute("INSERT INTO orc.setting (key, value, updated_by) VALUES (%s, %s, %s) ON CONFLICT (key) DO UPDATE "
                     "SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = now()",
                     (row["key"], json.dumps(row["new_value"]), who.username))
    row = conn.execute("UPDATE orc.setting_change SET status = %s, decided_by = %s, decided_at = now(), decision_note = %s "
                       "WHERE id = %s RETURNING *", (status, who.username, note or None, change_id)).fetchone()
    audit.record(conn, who.username, action, "setting", str(change_id), summary, detail)
    return view(row, who)


def withdraw(conn: Any, who: Actor, change_id: int) -> dict[str, Any]:
    row = _row(conn, change_id, lock=True)
    if row["proposed_by"] != who.username:
        raise forbidden("Öneriyi yalnız öneren geri çeker.")
    if row["status"] != "pending":
        raise conflict("Bu öneri artık karar beklemiyor.")
    row = conn.execute("UPDATE orc.setting_change SET status = 'withdrawn', decided_by = %s, decided_at = now() "
                       "WHERE id = %s RETURNING *", (who.username, change_id)).fetchone()
    audit.record(conn, who.username, "setting_change_withdrawn", "setting", str(change_id),
                 f"{SPECS[row['key']].label} değişikliği geri çekildi", {"key": row["key"]})
    return view(row, who)

