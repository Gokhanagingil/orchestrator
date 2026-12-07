"""Katalog: ajanın anlık görüntüsünden sözleşme keşfi, iki sözleşme sürümü arasındaki fark ve sapma (ADR-0004).

Anlık görüntü biçimi (ajan üretir, ``esm_agent.snapshot``):

    {"v": 1, "taken_at": "...", "server_version": "16.4", "database": "evren",
     "fdw": {"available": true, "installed": true, "servers": [...], "mappings": [...], "foreign_tables": [...],
             "managed_schemas": [...]},
     "agent_role": {...}, "app_roles": [...],
     "shares": [{"schema": "share_v1", "objects": [{"name", "kind", "description", "columns": [{"name", "type",
                 "description", "position"}]}]}],
     "share_roles": [{"name", "login", "connection_limit", "grants": {"share_v1": {"ci": ["sys_id", ...]}}}]}
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from . import classify, names
from .model import Column, Contract, SharedObject, Subscription

SNAPSHOT_VERSION = 1


def contracts_from_snapshot(app: str, env: str, snap: dict[str, Any],
                            overrides: dict[tuple[str, str, str], str] | None = None) -> list[Contract]:
    """Paylaşım şemalarından sözleşmeler. ``overrides``: (şema, görünüm, sütun) → üretici sahibinin verdiği veri sınıfı."""
    overrides = overrides or {}
    out = []
    for share in snap.get("shares") or []:
        schema = share.get("schema", "")
        version = names.share_version(schema) or 1
        objects = []
        for obj in sorted(share.get("objects") or [], key=lambda o: o.get("name", "")):
            cols = []
            for col in sorted(obj.get("columns") or [], key=lambda c: c.get("position", 0)):
                key = (schema, obj["name"], col["name"])
                cls = overrides.get(key) or col.get("classification") or classify.guess(col["name"], col.get("description", "")
                                                                                         ).classification
                cols.append(Column(col["name"], col["type"], col.get("description", ""), cls, col.get("position", 0)))
            objects.append(SharedObject(obj["name"], obj.get("kind", "view"), obj.get("description", ""), tuple(cols)))
        out.append(Contract(app, env, schema, version, tuple(objects)))
    return out


def source_classes(snap: dict[str, Any]) -> dict[tuple[str, str, str], tuple[str, str]]:
    """Kaynağın bildirdiği sınıf, sahip kararından bağımsız: (şema, görünüm, sütun) → (sınıf, kaynak). Kaynak üreticinin
    beyanıdır (``producer``, Evren'de E-F6); beyan yoksa orkestratörün tahmini (``guess``)."""
    out: dict[tuple[str, str, str], tuple[str, str]] = {}
    for share in snap.get("shares") or []:
        for obj in share.get("objects") or []:
            for col in obj.get("columns") or []:
                declared = col.get("classification")
                if declared in classify.ORDER:
                    out[(share.get("schema", ""), obj["name"], col["name"])] = (declared, "producer")
                else:
                    out[(share.get("schema", ""), obj["name"], col["name"])] = (
                        classify.guess(col["name"], col.get("description", "")).classification, "guess")
    return out


def resolve_overrides(rows: dict[tuple[str, str, str], tuple[str, str | None]],
                      sources: dict[tuple[str, str, str], str]
                      ) -> tuple[dict[tuple[str, str, str], str], list[tuple[tuple[str, str, str], str, str]],
                                 dict[tuple[str, str, str], str]]:
    """Sahip kararının tabanı (ADR-0023). ``rows``: anahtar → (sahip kararı, taban); ``sources``: anahtar → kaynağın şimdi
    bildirdiği sınıf. Döner: (geçerli kararlar, kalkan kararlar [(anahtar, karar, kaynak)], tabanı doldurulacaklar).

    - Kaynak tabandaysa (sahip bu bildirimi görerek karar verdi) karar geçerlidir; karar daha düşük olsa bile.
    - Kaynak tabandan farklı ve karardan daha sıkıysa karar kalkar: sıkılaştırma her zaman hemen uygulanır.
    - Kaynak tabandan farklı ama karardan sıkı değilse karar geçerlidir.
    - Taban yoksa (eski karar) bugünkü kaynak taban olur; davranış değişmez.
    - Sütun bu katalogda yoksa karar olduğu gibi kalır."""
    keep: dict[tuple[str, str, str], str] = {}
    superseded: list[tuple[tuple[str, str, str], str, str]] = []
    backfill: dict[tuple[str, str, str], str] = {}
    for key, (decided, basis) in rows.items():
        source = sources.get(key)
        if source is None:
            keep[key] = decided
        elif basis is None:
            backfill[key] = source
            keep[key] = decided
        elif source != basis and classify.ORDER.index(source) > classify.ORDER.index(decided):
            superseded.append((key, decided, source))
        else:
            keep[key] = decided
    return keep, superseded, backfill


def hold_downgrades(contract: Contract, previous: dict[tuple[str, str], str]
                    ) -> tuple[Contract, list[tuple[str, str, str, str]]]:
    """Sınıf mandalı (ADR-0022). ``previous``: (görünüm, sütun) → yürürlükteki sınıf (aynı sözleşmenin son içeriği ya da
    yeni sürümde önceki sürümünki). Kişisel ya da kısıtlı sınıftan düşüş uygulanmaz: eski sınıf kalır ve
    (görünüm, sütun, eski, aday) listesi döner; karar güvenlik onaylayıcısınındır. Sıkılaştırma ve yeni sütun hemen geçer."""
    held: list[tuple[str, str, str, str]] = []
    objects = []
    for obj in contract.objects:
        cols = []
        for col in obj.columns:
            prev = previous.get((obj.name, col.name))
            if prev and classify.needs_approval(prev, col.classification):
                held.append((obj.name, col.name, prev, col.classification))
                col = replace(col, classification=prev)
            cols.append(col)
        objects.append(replace(obj, columns=tuple(cols)))
    return replace(contract, objects=tuple(objects)), held


@dataclass(frozen=True)
class Change:
    kind: str            # object_added | object_removed | column_added | column_removed | type_changed | described
    object: str
    column: str = ""
    old: str = ""
    new: str = ""

    @property
    def breaking(self) -> bool:
        return self.kind in ("object_removed", "column_removed", "type_changed")

    def text(self) -> str:
        target = f"{self.object}.{self.column}" if self.column else self.object
        return {"object_added": f"Yeni görünüm: {target}",
                "object_removed": f"Görünüm kaldırıldı: {target}",
                "column_added": f"Yeni sütun: {target} ({self.new})",
                "column_removed": f"Sütun kaldırıldı: {target}",
                "type_changed": f"Tip değişti: {target} ({self.old} → {self.new})",
                "described": f"Açıklama değişti: {target}"}[self.kind]


def diff(old: Contract | None, new: Contract) -> list[Change]:
    """İki sözleşme durumu arasındaki fark. ``old`` yoksa her şey yeni sayılmaz (ilk keşif değişiklik değildir)."""
    if old is None:
        return []
    out: list[Change] = []
    old_objs = {o.name: o for o in old.objects}
    new_objs = {o.name: o for o in new.objects}
    for name in sorted(set(new_objs) - set(old_objs)):
        out.append(Change("object_added", name))
    for name in sorted(set(old_objs) - set(new_objs)):
        out.append(Change("object_removed", name))
    for name in sorted(set(old_objs) & set(new_objs)):
        oc = {c.name: c for c in old_objs[name].columns}
        nc = {c.name: c for c in new_objs[name].columns}
        for col in [c for c in new_objs[name].columns if c.name not in oc]:
            out.append(Change("column_added", name, col.name, new=col.data_type))
        for col in sorted(set(oc) - set(nc)):
            out.append(Change("column_removed", name, col))
        for col in sorted(set(oc) & set(nc)):
            if oc[col].data_type != nc[col].data_type:
                out.append(Change("type_changed", name, col, oc[col].data_type, nc[col].data_type))
            elif oc[col].description != nc[col].description:
                out.append(Change("described", name, col))
    return out


@dataclass(frozen=True)
class Drift:
    code: str
    message: str
    severity: str = "warning"     # info | warning | error


def contract_breaks(sub: Subscription, contract: Contract | None) -> list[Drift]:
    """Üretici sözleşmeden bağlantının kullandığı görünümü/sütunu kaldırdı mı? (Tüketici görüntüsünden bağımsız.)"""
    out: list[Drift] = []
    if contract:
        for obj, cols in sorted(sub.selection.items()):
            found = contract.object(obj)
            if found is None:
                out.append(Drift("contract_object_gone", f"Sözleşmede {obj} artık yok: bağlantı kırık.", "error"))
                continue
            gone = [c for c in cols if found.column(c) is None]
            if gone:
                out.append(Drift("contract_column_gone", f"Sözleşmede {obj}: {', '.join(gone)} artık yok: sorgular hata "
                                 "verir.", "error"))
    return out


def consumer_drift(sub: Subscription, contract: Contract | None, snap: dict[str, Any] | None,
                   server: str) -> list[Drift]:
    """İstenen (onaylı abonelik) ile tüketicide gerçekte olan arasındaki fark; sözleşme kırılmaları her zaman denetlenir."""
    out = contract_breaks(sub, contract)
    if not snap:
        return out + [Drift("no_snapshot", "Son değişiklikten sonra tüketici ajanından katalog gelmedi; sapma denetimi "
                            "bir sonraki katalogda yapılır.", "info")]
    fdw = snap.get("fdw") or {}
    if server not in {s.get("name") for s in fdw.get("servers") or []}:
        out.append(Drift("server_missing", f"{server} yabancı sunucusu tüketicide yok.", "error"))
    tables = {(t.get("schema"), t.get("name")): t for t in fdw.get("foreign_tables") or []}
    for obj, cols in sorted(sub.selection.items()):
        table = tables.get((sub.local_schema, obj))
        if table is None:
            out.append(Drift("table_missing", f"{sub.local_schema}.{obj} yabancı tablosu yok.", "error"))
            continue
        have = {c["name"]: c["type"] for c in table.get("columns") or []}
        missing = [c for c in cols if c not in have]
        extra = [c for c in have if c not in cols]
        if missing:
            out.append(Drift("columns_missing", f"{sub.local_schema}.{obj}: eksik sütun: {', '.join(missing)}.", "error"))
        if extra:
            out.append(Drift("columns_extra", f"{sub.local_schema}.{obj}: onaysız fazla sütun: {', '.join(extra)}.", "error"))
        if contract and contract.object(obj):
            for col in contract.object(obj).columns:
                if col.name in have and col.name in cols and have[col.name] != col.data_type:
                    out.append(Drift("type_mismatch", f"{sub.local_schema}.{obj}.{col.name}: tüketicide {have[col.name]}, "
                                     f"sözleşmede {col.data_type}.", "error"))
    return out


def producer_drift(sub: Subscription, snap: dict[str, Any] | None, role: str, adapter: str) -> list[Drift]:
    """Genel üreticide giriş rolü ve sütun yetkileri istenenle aynı mı? (Evren'in kaydını Evren denetler.)"""
    if adapter == "evren" or not snap:
        return []
    roles = {r.get("name"): r for r in snap.get("share_roles") or []}
    r = roles.get(role)
    if r is None:
        return [Drift("role_missing", f"Üreticide {role} giriş rolü yok.", "error")]
    out: list[Drift] = []
    if not r.get("login"):
        out.append(Drift("role_nologin", f"{role} girişi kapalı.", "error"))
    if r.get("connection_limit") != sub.connection_limit:
        out.append(Drift("role_limit", f"{role} bağlantı sınırı {r.get('connection_limit')}, istenen {sub.connection_limit}."))
    grants = (r.get("grants") or {}).get(sub.schema) or {}
    for obj, cols in sorted(sub.selection.items()):
        have = set(grants.get(obj) or [])
        if set(cols) - have:
            out.append(Drift("grant_missing", f"{obj}: yetkisi eksik sütun: {', '.join(sorted(set(cols) - have))}.", "error"))
        if have - set(cols):
            out.append(Drift("grant_extra", f"{obj}: onaysız fazla yetki: {', '.join(sorted(have - set(cols)))}.", "error"))
    for obj in sorted(set(grants) - set(sub.selection)):
        out.append(Drift("grant_extra", f"{obj}: onaysız görünüm yetkisi.", "error"))
    return out
