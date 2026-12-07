"""Uygulamalar, ortam örnekleri, sözleşmeler ve katalog alımı (ADR-0004)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from .. import audit
from ..core import catalog as core_catalog
from ..core import classify, names
from ..core.approvals import Actor
from ..core.model import Column, Contract, Endpoint, Instance, SharedObject
from .errors import conflict, forbidden, invalid, not_found

INSTANCE_SQL = """
SELECT i.*, a.name AS app_name, a.adapter, e.name AS env_name, e.is_production, ag.id AS agent_id, ag.status AS agent_status,
       ag.last_seen_at AS agent_last_seen
  FROM orc.app_instance i
  JOIN orc.app a ON a.key = i.app
  JOIN orc.environment e ON e.key = i.env
  LEFT JOIN orc.agent ag ON ag.instance_id = i.id AND ag.status <> 'revoked'
"""
CONTRACT_SQL = """
SELECT c.*, i.app, i.env FROM orc.contract c JOIN orc.app_instance i ON i.id = c.instance_id
"""


# ---------------------------------------------------------------------------------------------------- uygulamalar

def list_environments(conn: Any) -> list[dict[str, Any]]:
    return conn.execute("SELECT key, name, is_production FROM orc.environment ORDER BY sort, key").fetchall()


def app_names(conn: Any) -> dict[str, str]:
    return {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.app")}


def env_name(conn: Any, key: str) -> str:
    """Ortamın görünen adı (yoksa anahtarın kendisi)."""
    row = conn.execute("SELECT name FROM orc.environment WHERE key = %s", (key,)).fetchone()
    return row["name"] if row else key


def list_apps(conn: Any) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT a.*, (SELECT coalesce(array_agg(o.username ORDER BY o.username), '{}') FROM orc.app_owner o "
        "WHERE o.app = a.key) AS owners FROM orc.app a ORDER BY a.status = 'retired', a.name").fetchall()


def get_app(conn: Any, key: str) -> dict[str, Any]:
    row = conn.execute("SELECT a.*, (SELECT coalesce(array_agg(o.username ORDER BY o.username), '{}') FROM orc.app_owner o "
                       "WHERE o.app = a.key) AS owners FROM orc.app a WHERE a.key = %s", (key,)).fetchone()
    if row is None:
        raise not_found("Uygulama")
    return row


def save_app(conn: Any, by: str, *, key: str, name: str, description: str = "", status: str = "active",
             owner_group: str = "", adapter: str = "generic", repo_url: str | None = None, create: bool) -> None:
    if not names.is_app_key(key):
        raise invalid("Uygulama anahtarı 2–31 karakter: küçük harf ile başlar, küçük harf, rakam, alt çizgi.")
    if adapter not in ("generic", "evren"):
        raise invalid("Bağdaştırıcı generic ya da evren olmalı.")
    if repo_url and not re.fullmatch(r"https://[A-Za-z0-9./_-]{3,200}", repo_url):
        raise invalid("Depo adresi https:// ile başlamalı.")
    exists = conn.execute("SELECT 1 FROM orc.app WHERE key = %s", (key,)).fetchone()
    if create and exists:
        raise conflict(f"{key} uygulaması zaten var.")
    if not create and not exists:
        raise not_found("Uygulama")
    params = (name.strip(), description.strip(), status, owner_group.strip(), adapter, repo_url or None, key)
    if create:
        conn.execute("INSERT INTO orc.app (name, description, status, owner_group, adapter, repo_url, key) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s)", params)
    else:
        conn.execute("UPDATE orc.app SET name = %s, description = %s, status = %s, owner_group = %s, adapter = %s, "
                     "repo_url = %s, updated_at = now() WHERE key = %s", params)
    audit.record(conn, by, "app_created" if create else "app_updated", "app", key, f"{name.strip()} ({key})",
                 {"status": status, "adapter": adapter})


# ---------------------------------------------------------------------------------------------------- örnekler

def instance_model(row: dict[str, Any]) -> Instance:
    return Instance(row["app"], row["env"], Endpoint(row["db_host"], row["db_name"], row["db_port"], row["sslmode"]),
                    row["is_production"], row["adapter"], row["role_prefix"],
                    str(row["agent_id"]) if row.get("agent_id") else None)


def find_instance(conn: Any, app: str, env: str) -> dict[str, Any] | None:
    return conn.execute(INSTANCE_SQL + " WHERE i.app = %s AND i.env = %s", (app, env)).fetchone()


def list_instances(conn: Any, app: str | None = None) -> list[dict[str, Any]]:
    if app:
        return conn.execute(INSTANCE_SQL + " WHERE i.app = %s ORDER BY e.sort", (app,)).fetchall()
    return conn.execute(INSTANCE_SQL + " ORDER BY i.app, e.sort").fetchall()


def save_instance(conn: Any, by: str, *, app: str, env: str, db_host: str, db_name: str, db_port: int = 5432,
                  sslmode: str = "verify-full", role_prefix: str = "esm_share_", reader_roles: list[str] | None = None,
                  notes: str = "") -> int:
    get_app(conn, app)
    if not conn.execute("SELECT 1 FROM orc.environment WHERE key = %s", (env,)).fetchone():
        raise not_found("Ortam")
    reader_roles = reader_roles or []
    bad = [r for r in reader_roles if not names.is_ident(r) or r in names.RESERVED_ROLES]
    if bad:
        raise invalid(f"Geçersiz okuyucu rol: {', '.join(bad)}")
    if sslmode == "disable":
        raise invalid("FDW bağlantısı şifresiz olamaz; sslmode en az require olmalı (verify-full önerilir).")
    row = conn.execute(
        "INSERT INTO orc.app_instance (app, env, db_host, db_port, db_name, sslmode, role_prefix, reader_roles, notes) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (app, env) DO UPDATE SET db_host = EXCLUDED.db_host, "
        "db_port = EXCLUDED.db_port, db_name = EXCLUDED.db_name, sslmode = EXCLUDED.sslmode, "
        "role_prefix = EXCLUDED.role_prefix, reader_roles = EXCLUDED.reader_roles, notes = EXCLUDED.notes, "
        "updated_at = now() RETURNING id",
        (app, env, db_host, db_port, db_name, sslmode, role_prefix, reader_roles, notes)).fetchone()
    audit.record(conn, by, "instance_saved", "instance", row["id"], f"{app} · {env}: {db_host}:{db_port}/{db_name}",
                 {"sslmode": sslmode, "reader_roles": reader_roles})
    return row["id"]


# ---------------------------------------------------------------------------------------------------- sözleşmeler

def contract_model(row: dict[str, Any]) -> Contract:
    objects = []
    for o in row["content"].get("objects", []):
        cols = tuple(Column(c["name"], c["type"], c.get("description", ""), c.get("classification", "internal"),
                            c.get("position", 0)) for c in o.get("columns", []))
        objects.append(SharedObject(o["name"], o.get("kind", "view"), o.get("description", ""), cols))
    return Contract(row["app"], row["env"], row["schema_name"], row["version"], tuple(objects), row["status"])


def find_contract(conn: Any, app: str, env: str, schema: str) -> dict[str, Any] | None:
    return conn.execute(CONTRACT_SQL + " WHERE i.app = %s AND i.env = %s AND c.schema_name = %s",
                        (app, env, schema)).fetchone()


def get_contract(conn: Any, contract_id: int) -> dict[str, Any]:
    row = conn.execute(CONTRACT_SQL + " WHERE c.id = %s", (contract_id,)).fetchone()
    if row is None:
        raise not_found("Sözleşme")
    return row


def list_contracts(conn: Any, app: str | None = None, env: str | None = None) -> list[dict[str, Any]]:
    where, params = [], []
    if app:
        where.append("i.app = %s")
        params.append(app)
    if env:
        where.append("i.env = %s")
        params.append(env)
    sql_ = CONTRACT_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY i.app, i.env, c.schema_name"
    return conn.execute(sql_, params).fetchall()


def _content(contract: Contract, snap_share: dict[str, Any], overrides: dict[tuple[str, str, str], str],
             superseded: dict[tuple[str, str, str], str] | None = None) -> dict[str, Any]:
    """Sözleşme içeriği (JSON): sütun başına sınıf ve sınıfın kaynağı (sahip kararı, üretici beyanı, tahmin). Ayrıca
    kaynağın sahip kararından bağımsız bildirdiği sınıf (``source_class``, ``source_from``; ADR-0023)."""
    declared = {(o["name"], c["name"]): c.get("classification") for o in snap_share.get("objects") or []
                for c in o.get("columns") or []}
    superseded = superseded or {}
    objects = []
    for obj in contract.objects:
        cols = []
        for col in obj.columns:
            key = (contract.schema, obj.name, col.name)
            stated = declared.get((obj.name, col.name))
            if stated:
                source_class, source_from, natural = stated, "producer", "üretici uygulamanın beyanı"
            else:
                g = classify.guess(col.name, col.description)
                source_class, source_from, natural = g.classification, "guess", g.reason
            if key in overrides:
                source, reason = "owner", "üretici sahibinin kararı"
            else:
                source, reason = source_from, natural
            if key in superseded:
                reason += (f"; sahip kararı ({classify.LABELS[superseded[key]]}) kalktı: kaynak daha sıkı sınıf "
                           "bildirdi (ADR-0023)")
            cols.append({"name": col.name, "type": col.data_type, "description": col.description,
                         "position": col.position, "classification": col.classification, "class_source": source,
                         "class_reason": reason, "source_class": source_class, "source_from": source_from})
        objects.append({"name": obj.name, "kind": obj.kind, "description": obj.description, "columns": cols})
    return {"objects": objects}


def _classes(content: dict[str, Any]) -> dict[tuple[str, str], str]:
    return {(o["name"], c["name"]): c.get("classification", "internal") for o in content.get("objects") or []
            for c in o.get("columns") or []}


def _predecessor_classes(conn: Any, instance_id: int, contract: Any) -> dict[tuple[str, str], str]:
    """Yeni sürüm şemasının tabanı: aynı adlı paylaşımın bir önceki sürümündeki sınıflar (ADR-0018, ADR-0022)."""
    base = names.share_base(contract.schema)
    prior = [r for r in conn.execute("SELECT schema_name, version, content FROM orc.contract WHERE instance_id = %s "
                                     "AND version < %s", (instance_id, contract.version)).fetchall()
             if names.share_base(r["schema_name"]) == base]
    return _classes(max(prior, key=lambda r: r["version"])["content"]) if prior else {}


def _hold(conn: Any, contract_id: int, inst: dict[str, Any], content: dict[str, Any],
          held: list[tuple[str, str, str, str]]) -> int:
    """Tutulan düşüşleri öneriye çevirir ve içerikte işaretler (sınıfın kaynağı: "korunuyor")."""
    from . import classes  # döngüsel içe aktarmayı önler
    sources = {(o["name"], c["name"]): c["class_source"] for o in content["objects"] for c in o["columns"]}
    state = classes.note_catalog(conn, contract_id, inst["app"], inst["env"], held, sources)
    if not held:
        return 0
    marks = {(o, c): (new, state.get((o, c), "pending")) for o, c, _, new in held}
    for o in content["objects"]:
        for c in o["columns"]:
            mark = marks.get((o["name"], c["name"]))
            if mark:
                c["class_source"] = "held"
                verdict = "güvenlik onayı bekliyor" if mark[1] == "pending" else "güvenlik onaylayıcısınca reddedildi"
                c["class_reason"] = f"kaynak {classify.LABELS[mark[0]]} bildiriyor; düşürme {verdict}"
    conn.execute("UPDATE orc.contract SET content = %s WHERE id = %s", (json.dumps(content, ensure_ascii=False), contract_id))
    return len(held)


def _overrides(conn: Any, by: str, inst: dict[str, Any], snap: dict[str, Any]
               ) -> tuple[dict[tuple[str, str, str], str], dict[tuple[str, str, str], str]]:
    """Geçerli sahip kararları ve kalkanlar (ADR-0023). Kaynak, kararın tabanından farklı ve daha sıkı bir sınıf
    bildirirse karar silinir ve denetim izine yazılır; tabanı olmayan eski kararın tabanı bugünkü kaynakla dolar."""
    rows = {(r["schema_name"], r["object_name"], r["column_name"]): (r["classification"], r["basis"])
            for r in conn.execute("SELECT * FROM orc.column_class WHERE instance_id = %s FOR UPDATE", (inst["id"],))}
    sources = {k: v[0] for k, v in core_catalog.source_classes(snap).items()}
    keep, superseded, backfill = core_catalog.resolve_overrides(rows, sources)
    for (schema, obj, col), basis in backfill.items():
        conn.execute("UPDATE orc.column_class SET basis = %s WHERE instance_id = %s AND schema_name = %s AND "
                     "object_name = %s AND column_name = %s", (basis, inst["id"], schema, obj, col))
    gone: dict[tuple[str, str, str], str] = {}
    for (schema, obj, col), decided, source in superseded:
        conn.execute("DELETE FROM orc.column_class WHERE instance_id = %s AND schema_name = %s AND object_name = %s AND "
                     "column_name = %s", (inst["id"], schema, obj, col))
        gone[(schema, obj, col)] = decided
        audit.record(conn, by, "classification_override_superseded", "instance", inst["id"],
                     f"{schema}.{obj}.{col}: kaynak {classify.LABELS[source]} bildirdi; sahip kararı "
                     f"({classify.LABELS[decided]}) kalktı (sıkılaştırma)",
                     {"schema": schema, "object": obj, "column": col, "owner_class": decided, "source_class": source,
                      "basis": rows[(schema, obj, col)][1]})
    return keep, gone


def ingest_snapshot(conn: Any, by: str, instance_id: int, snap: dict[str, Any]) -> dict[str, Any]:
    """Ajan katalogunu alır: sözleşmeleri günceller, farkları kaydeder. İş verisi içermez (yalnız şema meta verisi)."""
    if not isinstance(snap, dict) or snap.get("v") != core_catalog.SNAPSHOT_VERSION:
        raise invalid("Katalog biçimi desteklenmiyor.")
    producer_side = "shares" in snap and snap["shares"] is not None     # yalnız tüketici ajanı paylaşım göndermez
    shares = snap.get("shares") or []
    if not isinstance(shares, list) or len(shares) > 50:
        raise invalid("Katalog en çok 50 paylaşım şeması içerebilir.")
    inst = conn.execute(INSTANCE_SQL + " WHERE i.id = %s", (instance_id,)).fetchone()
    if inst is None:
        raise not_found("Uygulama örneği")
    for share in shares:
        if not names.is_ident(share.get("schema")) or names.share_version(share["schema"]) is None:
            raise invalid(f"Paylaşım şeması adı sürüm eki taşımalı (ör. share_v1): {share.get('schema')!r}")
        for obj in share.get("objects") or []:
            if not names.is_ident(obj.get("name")):
                raise invalid(f"Geçersiz görünüm adı: {obj.get('name')!r}")
            for col in obj.get("columns") or []:
                if not names.is_ident(col.get("name")) or not isinstance(col.get("type"), str):
                    raise invalid(f"Geçersiz sütun: {obj.get('name')}.{col.get('name')!r}")
                if col.get("classification") not in (None, *classify.ORDER):
                    raise invalid(f"Geçersiz veri sınıfı: {obj.get('name')}.{col.get('name')} "
                                  "(public, internal, personal ya da restricted olmalı)")
    raw = json.dumps(snap, sort_keys=True, ensure_ascii=False)
    taken_at = snap.get("taken_at") or datetime.now(UTC).isoformat()
    conn.execute("INSERT INTO orc.catalog_snapshot (instance_id, taken_at, digest, content) VALUES (%s, %s, %s, %s::jsonb)",
                 (instance_id, taken_at, hashlib.sha256(raw.encode()).hexdigest(), raw))
    overrides, superseded = _overrides(conn, by, inst, snap)
    contracts = core_catalog.contracts_from_snapshot(inst["app"], inst["env"], snap, overrides)
    by_schema = {s["schema"]: s for s in shares}
    summary: dict[str, Any] = {"new": [], "changed": {}, "retired": [], "held": 0}
    seen = set()
    for contract in contracts:
        seen.add(contract.schema)
        existing = conn.execute("SELECT * FROM orc.contract WHERE instance_id = %s AND schema_name = %s FOR UPDATE",
                                (instance_id, contract.schema)).fetchone()
        # Sınıf mandalı (ADR-0022): kişisel/kısıtlı sınıftan düşüş bekler; yeni sürümde önceki sürümün sınıfı tabandır.
        floor = _classes(existing["content"]) if existing else _predecessor_classes(conn, instance_id, contract)
        contract, held = core_catalog.hold_downgrades(contract, floor)
        content = _content(contract, by_schema[contract.schema], overrides, superseded)
        if existing is None:
            new_id = conn.execute("INSERT INTO orc.contract (instance_id, schema_name, version, content) VALUES "
                                  "(%s, %s, %s, %s) RETURNING id", (instance_id, contract.schema, contract.version,
                                                                    json.dumps(content, ensure_ascii=False))).fetchone()["id"]
            summary["new"].append(contract.schema)
            summary["held"] += _hold(conn, new_id, inst, content, held)
            continue
        summary["held"] += _hold(conn, existing["id"], inst, content, held)
        old = contract_model({**existing, "app": inst["app"], "env": inst["env"]})
        changes = core_catalog.diff(old, contract)
        for ch in changes:
            conn.execute("INSERT INTO orc.contract_change (contract_id, kind, object_name, column_name, old_value, "
                         "new_value, breaking) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                         (existing["id"], ch.kind, ch.object, ch.column, ch.old, ch.new, ch.breaking))
        status = "published" if existing["status"] == "retired" else existing["status"]
        conn.execute("UPDATE orc.contract SET content = %s, last_seen_at = now(), status = %s WHERE id = %s",
                     (json.dumps(content, ensure_ascii=False), status, existing["id"]))
        if changes:
            summary["changed"][contract.schema] = [c.text() for c in changes]
    for row in conn.execute("SELECT id, schema_name FROM orc.contract WHERE instance_id = %s AND status <> 'retired'",
                            (instance_id,)).fetchall():
        if producer_side and row["schema_name"] not in seen:
            conn.execute("UPDATE orc.contract SET status = 'retired' WHERE id = %s", (row["id"],))
            summary["retired"].append(row["schema_name"])
    summary["health"] = _ingest_health(conn, by, inst, snap.get("health"))
    if producer_side and "usage" in snap:
        from . import usage  # döngüsel içe aktarmayı önler (usage → catalog)
        summary["usage"] = usage.ingest(conn, inst, snap["usage"])
    total = len(summary["new"]) + len(summary["changed"]) + len(summary["retired"])
    audit.record(conn, by, "catalog_ingested", "instance", instance_id,
                 f"{inst['app']} · {inst['env']} katalogu alındı" + (f" ({total} sözleşmede değişiklik)" if total else ""),
                 {"new": summary["new"], "changed": sorted(summary["changed"]), "retired": summary["retired"]})
    return summary


HEALTH_CODES = {"network", "auth", "tls", "pg_hba", "permission", "contract", "timeout", "internal"}


def _ingest_health(conn: Any, by: str, inst: dict[str, Any], items: Any) -> int:
    """Tüketici ajanının yoklamaları: sunucu + yerel şema → bağlantı. Sağlık değişirse denetim izine düşer."""
    if not isinstance(items, list):
        return 0
    from .dispatch import ERROR_LABELS
    subs = conn.execute(
        "SELECT s.id, s.health, s.applied_spec, c.version FROM orc.subscription s JOIN orc.contract c ON c.id = s.contract_id "
        "WHERE s.consumer_instance = %s AND s.status IN ('active', 'broken') AND s.applied_spec IS NOT NULL",
        (inst["id"],)).fetchall()
    by_key = {(names.server_name(s["applied_spec"]["producer"], s["version"]), s["applied_spec"].get("local_schema")): s
              for s in subs}
    count = 0
    for item in items[:100]:
        if not isinstance(item, dict):
            continue
        sub = by_key.get((item.get("server"), item.get("schema")))
        if sub is None:
            continue
        ok = bool(item.get("ok"))
        code = item.get("error_code") if item.get("error_code") in HEALTH_CODES else ("internal" if not ok else None)
        message = str(item.get("message") or "")[:300]
        latency = item.get("latency_ms") if isinstance(item.get("latency_ms"), int) else None
        conn.execute("INSERT INTO orc.probe (subscription_id, ok, latency_ms, error_class, message) VALUES (%s, %s, %s, %s, %s)",
                     (sub["id"], ok, latency, code, message or None))
        health = "ok" if ok else "down"
        detail = {} if ok else {"code": code, "label": ERROR_LABELS.get(code or "", code), "message": message}
        conn.execute("UPDATE orc.subscription SET health = %s, health_detail = %s WHERE id = %s",
                     (health, json.dumps(detail, ensure_ascii=False), sub["id"]))
        if health != sub["health"]:
            audit.record(conn, by, "health_changed", "subscription", sub["id"],
                         f"Bağlantı {sub['id']} sağlığı: {sub['health']} → {health}"
                         + (f" ({detail['label']})" if detail else ""), detail)
        count += 1
    return count


def record_owner_class(conn: Any, instance_id: int, schema: str, obj: str, target: dict[str, Any], classification: str,
                       note: str, by: str, reason: str = "üretici sahibinin kararı") -> None:
    """Sahip kararını yazar ve içerikteki sütunu günceller (``target`` yerinde değişir). Karar, kaynağın bildirdiği
    sınıfı taban olarak saklar (ADR-0023). Sahip kaynağın sınıfını seçerse karar silinir: sütun kaynağa döner."""
    source_class, source_from = target.get("source_class"), target.get("source_from")
    if source_class == classification and source_from in ("producer", "guess"):
        conn.execute("DELETE FROM orc.column_class WHERE instance_id = %s AND schema_name = %s AND object_name = %s AND "
                     "column_name = %s", (instance_id, schema, obj, target["name"]))
        target.update(classification=classification, class_source=source_from,
                      class_reason=f"sahip kararı kaldırıldı, kaynağa dönüldü ({by})")
        return
    conn.execute("INSERT INTO orc.column_class (instance_id, schema_name, object_name, column_name, classification, note, "
                 "set_by, basis) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (instance_id, schema_name, "
                 "object_name, column_name) DO UPDATE SET classification = EXCLUDED.classification, note = EXCLUDED.note, "
                 "set_by = EXCLUDED.set_by, set_at = now(), basis = EXCLUDED.basis",
                 (instance_id, schema, obj, target["name"], classification, (note or "")[:500], by, source_class))
    target.update(classification=classification, class_source="owner", class_reason=reason)


def set_classification(conn: Any, who: Actor, contract_id: int, obj: str, column: str, classification: str,
                       note: str = "") -> dict[str, Any]:
    """Üretici sahibi (ya da güvenlik onaylayıcısı) sütun sınıfını belirler. Sıkılaştırma hemen uygulanır; kişisel ya da
    kısıtlı sınıftan düşürme öneri olur ve güvenlik onaylayıcısının (önerenin değil) kararını bekler (ADR-0022)."""
    from . import classes  # döngüsel içe aktarmayı önler
    row = get_contract(conn, contract_id)
    if not (row["app"] in who.owns or "security_approver" in who.roles):
        raise forbidden("Veri sınıfını üretici uygulamanın sahibi ya da güvenlik onaylayıcısı belirler.")
    if classification not in classify.ORDER:
        raise invalid("Veri sınıfı public, internal, personal ya da restricted olmalı.")
    conn.execute("SELECT 1 FROM orc.contract WHERE id = %s FOR UPDATE", (contract_id,))
    content = row["content"]
    target = next((c for o in content.get("objects", []) if o["name"] == obj for c in o["columns"] if c["name"] == column),
                  None)
    if target is None:
        raise not_found("Sütun")
    old = target["classification"]
    if old == classification:
        raise invalid("Sütun zaten bu sınıfta.")
    if classify.needs_approval(old, classification):
        note = (note or "").strip()
        if len(note) < 10:
            raise invalid("Düşürme gerekçesi yazın (en az 10 karakter): neden bu sütun artık daha düşük sınıfta?")
        change = classes.propose(conn, contract_id=contract_id, obj=obj, column=column, old=old, new=classification,
                                 source="owner", by=who.username, note=note)
        return {"status": "pending", "change": classes.view(change, who) if change else None}
    record_owner_class(conn, row["instance_id"], row["schema_name"], obj, target, classification, note, who.username)
    conn.execute("UPDATE orc.contract SET content = %s WHERE id = %s", (json.dumps(content, ensure_ascii=False), contract_id))
    lowered = classify.ORDER.index(classification) < classify.ORDER.index(old)
    audit.record(conn, who.username, "classification_set", "contract", contract_id,
                 f"{row['schema_name']}.{obj}.{column}: {classify.LABELS[old]} → {classify.LABELS[classification]}"
                 + (" (sınıf düşürüldü)" if lowered else ""),
                 {"old": old, "new": classification, "note": note[:500], "lowered": lowered})
    classes.supersede(conn, contract_id, obj, column, who.username)
    return {"status": "applied"}
