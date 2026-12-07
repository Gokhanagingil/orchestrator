"""Veri sınıfı düşürmenin dört gözü (ADR-0022).

Kişisel ya da kısıtlı sınıftan aşağı her değişiklik öneri olarak bekler; karar verilene kadar sözleşmede eski (sıkı) sınıf
geçerlidir. Bu yüzden bekleyen bir düşürme varken talepler, öneriler ve dışa aktarma eski sınıfla değerlendirilir.

Düşürme dört yoldan gelebilir; hepsi aynı öneriye döner:

- üretici sahibi (ya da güvenlik onaylayıcısı) panelden düşürür (``owner``);
- üretici uygulama katalogda daha düşük sınıf beyan eder (``producer``; Evren'de E-F6);
- sütun açıklaması değişir, tahmin düşer (``guess``);
- yeni sürüm şeması aynı sütunu daha düşük sınıfla getirir (önceki sürümün sınıfı taban sayılır).

Kararı yalnız güvenlik onaylayıcısı verir, öneren veremez (veritabanı kısıtı da korur). Onay anında sütunun sınıfı öneriden
sonra değişmişse öneri "eskidi" olur. Katalogdan gelen öneri, kaynak yeniden eski sınıfı bildirirse kendiliğinden eskir;
reddedilen katalog önerisi aynı kaynak aynı sınıfı bildirdikçe yeniden açılmaz. Her adım denetim izinde.
"""
from __future__ import annotations

import json
from typing import Any

from .. import audit
from ..core import classify
from ..core.approvals import Actor
from .errors import conflict, forbidden, invalid, not_found

STATUS_LABELS = {"pending": "Onay bekliyor", "applied": "Uygulandı", "rejected": "Reddedildi",
                 "withdrawn": "Geri çekildi", "stale": "Eskidi"}
SOURCE_LABELS = {"owner": "üretici sahibinin önerisi", "producer": "üreticinin beyanı", "guess": "orkestratörün tahmini"}
DECIDER_ROLE = "security_approver"

_SQL = ("SELECT cc.*, i.app, i.env, c.schema_name FROM orc.class_change cc JOIN orc.contract c ON c.id = cc.contract_id "
        "JOIN orc.app_instance i ON i.id = c.instance_id")


def catalog_actor(app: str, env: str) -> str:
    return f"katalog:{app}-{env}"


def is_catalog(proposed_by: str) -> bool:
    return proposed_by.startswith("katalog:")


def can_decide(who: Actor, row: dict[str, Any]) -> bool:
    return row["status"] == "pending" and row["proposed_by"] != who.username and DECIDER_ROLE in who.roles


def view(row: dict[str, Any], who: Actor) -> dict[str, Any]:
    return {
        "id": row["id"], "contract_id": row["contract_id"], "app": row["app"], "env": row["env"],
        "schema": row["schema_name"], "object": row["object_name"], "column": row["column_name"],
        "old": row["old_class"], "new": row["new_class"], "old_label": classify.LABELS[row["old_class"]],
        "new_label": classify.LABELS[row["new_class"]], "source": row["source"],
        "source_label": SOURCE_LABELS[row["source"]], "note": row["note"], "status": row["status"],
        "status_label": STATUS_LABELS[row["status"]], "proposed_by": row["proposed_by"],
        "proposed_at": row["proposed_at"], "decided_by": row["decided_by"], "decided_at": row["decided_at"],
        "decision_note": row["decision_note"], "can_decide": can_decide(who, row),
        "can_withdraw": row["status"] == "pending" and row["proposed_by"] == who.username,
    }


def _row(conn: Any, change_id: int, *, lock: bool = False) -> dict[str, Any]:
    if lock:
        conn.execute("SELECT 1 FROM orc.class_change WHERE id = %s FOR UPDATE", (change_id,))
    row = conn.execute(_SQL + " WHERE cc.id = %s", (change_id,)).fetchone()
    if row is None:
        raise not_found("Sınıf düşürme önerisi")
    return row


def _target(content: dict[str, Any], obj: str, column: str) -> dict[str, Any] | None:
    return next((c for o in content.get("objects", []) if o["name"] == obj for c in o.get("columns", [])
                 if c["name"] == column), None)


def _where(row: dict[str, Any]) -> str:
    return f"{row['schema_name']}.{row['object_name']}.{row['column_name']}"


def propose(conn: Any, *, contract_id: int, obj: str, column: str, old: str, new: str, source: str, by: str,
            note: str = "") -> dict[str, Any] | None:
    """Düşürme önerisi açar. Sütunda bekleyen öneri varsa: aynıysa ona dokunmaz; katalog önerisi başka sınıf diyorsa eskisini
    eskitip yenisini açar; kişi önerisi bekliyorsa katalog yenisini açmaz (karar zaten bekliyor)."""
    if not classify.needs_approval(old, new):
        raise invalid("Yalnız kişisel ya da kısıtlı sınıftan düşürme öneri ister.")
    pending = conn.execute("SELECT * FROM orc.class_change WHERE contract_id = %s AND object_name = %s AND "
                           "column_name = %s AND status = 'pending' FOR UPDATE", (contract_id, obj, column)).fetchone()
    if pending is not None:
        if (pending["new_class"], pending["source"]) == (new, source) and pending["old_class"] == old:
            return None
        if not is_catalog(by):
            raise conflict("Bu sütun için onay bekleyen bir sınıf düşürmesi var; önce o sonuçlanmalı.")
        if not is_catalog(pending["proposed_by"]):
            return None
        _close(conn, pending["id"], "stale", None, "Kaynak başka bir sınıf bildirdi.")
    row = conn.execute(
        "INSERT INTO orc.class_change (contract_id, object_name, column_name, old_class, new_class, source, note, "
        "proposed_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (contract_id, obj, column, old, new, source, note[:500], by[:100])).fetchone()
    full = _row(conn, row["id"])
    audit.record(conn, by, "class_change_proposed", "contract", contract_id,
                 f"{_where(full)}: {classify.LABELS[old]} → {classify.LABELS[new]} düşürmesi önerildi "
                 f"({SOURCE_LABELS[source]}); güvenlik onayı bekliyor",
                 {"change_id": row["id"], "old": old, "new": new, "source": source, "note": note[:500]})
    return full


def _close(conn: Any, change_id: int, status: str, by: str | None, note: str | None) -> dict[str, Any]:
    return conn.execute("UPDATE orc.class_change SET status = %s, decided_by = %s, decided_at = now(), decision_note = %s "
                        "WHERE id = %s RETURNING *", (status, by, note, change_id)).fetchone()


def note_catalog(conn: Any, contract_id: int, app: str, env: str, held: list[tuple[str, str, str, str]],
                 sources: dict[tuple[str, str], str]) -> dict[tuple[str, str], str]:
    """Katalog alımında tutulan düşüşler: öneri açılır (reddedilmişse yeniden açılmaz); tutulmayan sütunun bekleyen katalog
    önerisi eskir (kaynak yeniden eski sınıfı bildiriyor ya da sütun kalktı). Döner: (görünüm, sütun) → pending | rejected."""
    by = catalog_actor(app, env)
    state: dict[tuple[str, str], str] = {}
    for obj, column, old, new in held:
        source = sources.get((obj, column), "guess")
        refused = conn.execute(
            "SELECT 1 FROM orc.class_change WHERE contract_id = %s AND object_name = %s AND column_name = %s AND "
            "old_class = %s AND new_class = %s AND source = %s AND status = 'rejected'",
            (contract_id, obj, column, old, new, source)).fetchone()
        if refused:
            state[(obj, column)] = "rejected"
            continue
        propose(conn, contract_id=contract_id, obj=obj, column=column, old=old, new=new, source=source, by=by)
        state[(obj, column)] = "pending"
    keep = {(o, c) for o, c, _, _ in held}
    for r in conn.execute("SELECT id, object_name, column_name FROM orc.class_change WHERE contract_id = %s AND "
                          "status = 'pending' AND proposed_by = %s", (contract_id, by)).fetchall():
        if (r["object_name"], r["column_name"]) not in keep:
            _close(conn, r["id"], "stale", None, "Kaynak artık daha düşük sınıf bildirmiyor.")
            audit.record(conn, by, "class_change_stale", "contract", contract_id,
                         f"{r['object_name']}.{r['column_name']}: sınıf düşürme önerisi eskidi (kaynak geri döndü)",
                         {"change_id": r["id"]})
    return state


def supersede(conn: Any, contract_id: int, obj: str, column: str, by: str) -> None:
    """Sütunun sınıfı doğrudan değişti (sıkılaştırma): bekleyen düşürme artık eski sınıftan söz eder, eskir."""
    for r in conn.execute("SELECT id FROM orc.class_change WHERE contract_id = %s AND object_name = %s AND "
                          "column_name = %s AND status = 'pending' FOR UPDATE", (contract_id, obj, column)).fetchall():
        _close(conn, r["id"], "stale", None, "Sütunun sınıfı öneriden sonra değişti.")
        audit.record(conn, by, "class_change_stale", "contract", contract_id,
                     f"{obj}.{column}: sınıf düşürme önerisi eskidi (sınıf doğrudan değişti)", {"change_id": r["id"]})


def decide(conn: Any, who: Actor, change_id: int, verdict: str, note: str, *, is_demo: bool = False) -> dict[str, Any]:
    row = _row(conn, change_id, lock=True)
    if row["status"] != "pending":
        raise conflict("Bu öneri artık karar beklemiyor.")
    if row["proposed_by"] == who.username:
        raise forbidden("Öneren kendi önerisine karar veremez (dört göz).")
    if DECIDER_ROLE not in who.roles:
        raise forbidden("Veri sınıfı düşürmesini yalnız güvenlik onaylayıcısı onaylar.")
    note = (note or "").strip()
    if verdict not in ("approve", "reject"):
        raise invalid("Karar onay ya da ret olmalı.")
    if verdict == "reject" and len(note) < 5:
        raise invalid("Ret gerekçesi yazın (en az 5 karakter).")
    where = _where(row)
    change = f"{classify.LABELS[row['old_class']]} → {classify.LABELS[row['new_class']]}"
    detail = {"change_id": change_id, "old": row["old_class"], "new": row["new_class"], "source": row["source"],
              "proposed_by": row["proposed_by"], "note": note, "demo": is_demo}
    contract = conn.execute("SELECT id, instance_id, schema_name, content FROM orc.contract WHERE id = %s FOR UPDATE",
                            (row["contract_id"],)).fetchone()
    target = _target(contract["content"], row["object_name"], row["column_name"])
    if verdict == "reject":
        status, action, summary = "rejected", "class_change_rejected", f"{where}: {change} düşürmesi reddedildi"
    elif target is None or target["classification"] != row["old_class"]:
        status, action, summary = "stale", "class_change_stale", f"{where}: düşürme uygulanmadı, sınıf öneriden sonra değişti"
    else:
        status, action, summary = "applied", "class_change_applied", f"{where}: {change} (onaylayan {who.username})"
        if row["source"] == "owner" and not is_catalog(row["proposed_by"]):   # sahip kararı kalıcıdır
            conn.execute(
                "INSERT INTO orc.column_class (instance_id, schema_name, object_name, column_name, classification, note, "
                "set_by) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (instance_id, schema_name, object_name, "
                "column_name) DO UPDATE SET classification = EXCLUDED.classification, note = EXCLUDED.note, "
                "set_by = EXCLUDED.set_by, set_at = now()",
                (contract["instance_id"], contract["schema_name"], row["object_name"], row["column_name"],
                 row["new_class"], row["note"], row["proposed_by"]))
        content = contract["content"]
        target.update(classification=row["new_class"], class_source=row["source"],
                      class_reason=f"düşürme güvenlik onaylayıcısınca onaylandı ({who.username})")
        conn.execute("UPDATE orc.contract SET content = %s WHERE id = %s",
                     (json.dumps(content, ensure_ascii=False), contract["id"]))
    _close(conn, change_id, status, who.username, note or None)
    audit.record(conn, who.username, action, "contract", row["contract_id"], summary, detail)
    return view(_row(conn, change_id), who)


def withdraw(conn: Any, who: Actor, change_id: int) -> dict[str, Any]:
    row = _row(conn, change_id, lock=True)
    if row["proposed_by"] != who.username:
        raise forbidden("Öneriyi yalnız öneren geri çeker.")
    if row["status"] != "pending":
        raise conflict("Bu öneri artık karar beklemiyor.")
    _close(conn, change_id, "withdrawn", who.username, None)
    audit.record(conn, who.username, "class_change_withdrawn", "contract", row["contract_id"],
                 f"{_where(row)}: sınıf düşürme önerisi geri çekildi", {"change_id": change_id})
    return view(_row(conn, change_id), who)


def pending_for(conn: Any, who: Actor) -> list[dict[str, Any]]:
    """Kişinin karar verebileceği bekleyen düşürmeler (onay kutusu)."""
    if DECIDER_ROLE not in who.roles:
        return []
    rows = conn.execute(_SQL + " WHERE cc.status = 'pending' ORDER BY cc.proposed_at, cc.id").fetchall()
    return [view(r, who) for r in rows if can_decide(who, r)]


def for_contract(conn: Any, who: Actor, contract_id: int) -> list[dict[str, Any]]:
    """Sözleşme ekranı: sütun başına bekleyen öneri; yoksa son karar retse o (neden eski sınıf korunuyor)."""
    rows = conn.execute(_SQL + " WHERE cc.contract_id = %s ORDER BY cc.id", (contract_id,)).fetchall()
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r["object_name"], r["column_name"])
        if r["status"] == "pending" or latest.get(key, {}).get("status") != "pending":
            latest[key] = r
    return [view(r, who) for r in latest.values() if r["status"] in ("pending", "rejected")]


def pending_by_column(conn: Any) -> dict[tuple[int, str, str], dict[str, Any]]:
    """Dışa aktarma için: (sözleşme, görünüm, sütun) → bekleyen öneri."""
    return {(r["contract_id"], r["object_name"], r["column_name"]): r
            for r in conn.execute("SELECT * FROM orc.class_change WHERE status = 'pending'").fetchall()}
