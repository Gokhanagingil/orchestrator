"""Talepten plan üretimi (ADR-0002, ADR-0003, ADR-0004).

Plan, iki tarafın ajanlarına sırayla gidecek **aşamalardan** oluşur. Her aşama tek bir ajanın tek veritabanı işlemidir.
Bir aşamanın ihtiyaç duyduğu değer önceki aşamanın sonucundan gelir (``needs``: SCRAM doğrulayıcısı); iş, aşama hazır
olduğunda doldurulup imzalanır.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import names
from .model import Contract, Instance, Subscription
from .ops import CONSUMER, PRODUCER

KINDS = ("create", "modify", "revoke", "rotate")
KIND_LABELS = {"create": "Yeni bağlantı", "modify": "Bağlantı değişikliği", "revoke": "Bağlantıyı kesme",
               "rotate": "Kimlik bilgisini yenileme"}


@dataclass
class Phase:
    side: str                      # consumer | producer
    step: str                      # prepare | apply | finalize
    app: str
    ops: list[dict[str, Any]]
    needs: list[str] = field(default_factory=list)      # önceki aşamanın sonucundan doldurulacak alanlar
    provides: list[str] = field(default_factory=list)   # bu aşamanın sonucunda dönecek değerler


@dataclass
class Plan:
    kind: str
    phases: list[Phase]
    notes: list[str] = field(default_factory=list)


def producer_role(sub: Subscription, producer: Instance) -> str:
    """Üreticideki giriş rolü: tüketici ve sözleşme sürümü başına bir tane (ADR-0018). İki sürüm aynı rolü paylaşsaydı
    yeni sürümün kurulumu rolün parolasını değiştirip eski sürümü koparır, eskisinin kesilmesi yenisini kapatırdı."""
    prefix = names.EVREN_ROLE_PREFIX if producer.adapter == "evren" else producer.role_prefix
    return names.producer_role(sub.consumer, prefix, sub.version)


def server(sub: Subscription) -> str:
    return names.server_name(sub.producer, sub.version)


def _columns(contract: Contract, obj: str, cols: list[str]) -> list[dict[str, str]]:
    """Seçilen sütunlar sözleşmedeki sırayla ve sözleşmedeki tiplerle."""
    found = contract.object(obj)
    order = {c.name: (c.position, c.data_type) for c in found.columns} if found else {}
    picked = [c for c in cols if c in order]
    return [{"name": c, "type": order[c][1]} for c in sorted(picked, key=lambda c: order[c][0])]


def _server_op(sub: Subscription, producer: Instance) -> dict[str, Any]:
    ep = producer.endpoint
    return {"op": "fdw_server", "server": server(sub), "host": ep.host, "port": ep.port, "dbname": ep.dbname,
            "sslmode": ep.sslmode, "fetch_size": sub.fetch_size, "statement_timeout_ms": sub.statement_timeout_ms,
            "connect_timeout_s": 10}


def _credential_op(sub: Subscription, producer: Instance, stage: str = "apply") -> dict[str, Any]:
    op = {"op": "fdw_credential", "server": server(sub), "local_role": sub.reader_roles[0],
          "remote_user": producer_role(sub, producer), "method": sub.auth, "stage": stage}
    if sub.auth == "cert":
        op.update(sslcert=sub.cert_paths["sslcert"], sslkey=sub.cert_paths["sslkey"])
    return op


def _producer_ops(sub: Subscription, producer: Instance, selection: dict[str, list[str]],
                  with_verifier: bool) -> list[dict[str, Any]]:
    if producer.adapter == "evren":
        op: dict[str, Any] = {"op": "evren_consumer", "name": names.versioned(sub.consumer, sub.version),
                              "description": sub.purpose[:300], "connection_limit": sub.connection_limit}
        if sub.version > 1:                  # v1 kaydı eskisiyle aynı kalır; sonraki sürüm şemasını açıkça söyler (E-F9)
            op["schema"] = sub.schema
        for key in ("classes", "customers", "retired", "provider"):
            if key in sub.scope:
                op[key] = sub.scope[key]
        return [op]
    role = producer_role(sub, producer)
    return [{"op": "share_role", "role": role, "connection_limit": sub.connection_limit, "method": sub.auth},
            {"op": "share_grant", "role": role, "schema": sub.schema,
             "objects": {o: list(c) for o, c in sorted(selection.items())}}]


def _consumer_finalize(sub: Subscription, contract: Contract, objects: list[str]) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = [{"op": "managed_schema", "schema": sub.local_schema,
                                  "label": f"{sub.producer} {sub.schema} (ESM orkestratörü yönetir)"}]
    for obj in objects:
        ops.append({"op": "foreign_table", "schema": sub.local_schema, "name": obj, "server": server(sub),
                    "remote_schema": sub.schema, "remote_name": obj,
                    "columns": _columns(contract, obj, sub.selection[obj])})
        ops.append({"op": "grant_select", "schema": sub.local_schema, "table": obj, "roles": list(sub.reader_roles)})
    if objects:
        ops.append(_probe(sub, objects[0]))
    return ops


def _probe(sub: Subscription, obj: str) -> dict[str, Any]:
    return {"op": "probe", "schema": sub.local_schema, "table": obj, "role": sub.reader_roles[0]}


def build(kind: str, sub: Subscription, contract: Contract, consumer: Instance, producer: Instance,
          previous: Subscription | None = None) -> Plan:
    """Talep türü için planı üretir. ``previous``: değişiklik ve kesmede bugünkü onaylı abonelik."""
    if kind not in KINDS:
        raise ValueError(f"bilinmeyen talep türü: {kind}")
    if kind == "create":
        return _create(sub, contract, consumer, producer)
    if kind == "modify":
        if previous is None:
            raise ValueError("değişiklik için bugünkü abonelik gerekli")
        return _modify(previous, sub, contract, consumer, producer)
    if kind == "revoke":
        return _revoke(previous or sub, producer)
    return _rotate(sub, producer)


def _create(sub, contract, consumer, producer) -> Plan:
    objects = sorted(sub.selection)
    scram = sub.auth == "scram"
    phases = [
        Phase(CONSUMER, "prepare", sub.consumer, [_server_op(sub, producer), _credential_op(sub, producer)],
              provides=["verifier"] if scram else []),
        Phase(PRODUCER, "apply", sub.producer, _producer_ops(sub, producer, sub.selection, scram),
              needs=["verifier"] if scram else []),
        Phase(CONSUMER, "finalize", sub.consumer, _consumer_finalize(sub, contract, objects)),
    ]
    notes = []
    if not scram:
        notes.append("Sertifika yöntemi: üreticide pg_hba satırı (hostssl … cert, CN = "
                     f"{producer_role(sub, producer)}) ve tüketici sunucusunda sertifika dosyaları hazır olmalı.")
    if producer.adapter == "evren":
        notes.append("Evren tarafında satır kapsamını Evren'in aracı uygular; Evren okuyucu grubu bütün görünümü okur, "
                     "sütun kısıtı tüketici tarafındaki yabancı tablodadır (ADR-0004).")
    return Plan("create", phases, notes)


def _modify(old: Subscription, new: Subscription, contract, consumer, producer) -> Plan:
    union = {o: sorted(set(old.selection.get(o, [])) | set(new.selection.get(o, [])))
             for o in set(old.selection) | set(new.selection)}
    added = any(set(new.selection.get(o, [])) - set(old.selection.get(o, [])) for o in new.selection)
    removed = any(set(old.selection.get(o, [])) - set(new.selection.get(o, [])) for o in old.selection)
    limit_changed = old.connection_limit != new.connection_limit
    settings_changed = limit_changed or old.scope != new.scope or old.purpose != new.purpose
    role = producer_role(new, producer)
    phases: list[Phase] = []
    if producer.adapter == "evren":
        if settings_changed:     # doğrulayıcı verilmez: Evren bağdaştırıcısı var olanı korur
            phases.append(Phase(PRODUCER, "apply", new.producer, _producer_ops(new, producer, new.selection, False)))
    elif added or limit_changed:
        ops: list[dict[str, Any]] = []
        if limit_changed:
            ops.append({"op": "share_role", "role": role, "connection_limit": new.connection_limit, "method": "keep"})
        if added:
            ops.append({"op": "share_grant", "role": role, "schema": new.schema,
                        "objects": {o: list(c) for o, c in sorted(union.items()) if c}})
        phases.append(Phase(PRODUCER, "apply", new.producer, ops))
    consumer_ops: list[dict[str, Any]] = []
    for obj in sorted(new.selection):
        if obj not in old.selection or set(old.selection[obj]) != set(new.selection[obj]):
            consumer_ops.append({"op": "foreign_table", "schema": new.local_schema, "name": obj, "server": server(new),
                                 "remote_schema": new.schema, "remote_name": obj,
                                 "columns": _columns(contract, obj, new.selection[obj])})
            consumer_ops.append({"op": "grant_select", "schema": new.local_schema, "table": obj,
                                 "roles": list(new.reader_roles)})
    for obj in sorted(set(old.selection) - set(new.selection)):
        consumer_ops.append({"op": "drop_foreign_table", "schema": old.local_schema, "name": obj})
    if consumer_ops and new.selection:
        consumer_ops.append(_probe(new, sorted(new.selection)[0]))
    if consumer_ops:
        phases.append(Phase(CONSUMER, "apply", new.consumer, consumer_ops))
    if producer.adapter != "evren" and removed:
        phases.append(Phase(PRODUCER, "finalize", new.producer,
                            [{"op": "share_grant", "role": role, "schema": new.schema,
                              "objects": {o: list(c) for o, c in sorted(new.selection.items())}}]))
    return Plan("modify", phases, ["Önce üreticide yeni sütunlar açılır, sonra tüketici eşitlenir, en son kaldırılan "
                                   "sütunların yetkisi geri alınır; geçiş boyunca bağlantı kesilmez."])


def _revoke(sub: Subscription, producer: Instance) -> Plan:
    if producer.adapter == "evren":
        producer_ops = [{"op": "evren_consumer_remove", "name": names.versioned(sub.consumer, sub.version)}]
    else:
        producer_ops = [{"op": "share_disable", "role": producer_role(sub, producer), "schemas": [sub.schema]}]
    consumer_ops: list[dict[str, Any]] = [{"op": "drop_foreign_table", "schema": sub.local_schema, "name": o}
                                          for o in sorted(sub.selection)]
    consumer_ops.append({"op": "drop_server", "server": server(sub), "local_role": sub.reader_roles[0]})
    return Plan("revoke", [Phase(PRODUCER, "apply", sub.producer, producer_ops),
                           Phase(CONSUMER, "finalize", sub.consumer, consumer_ops)],
                ["Önce üreticide erişim kapanır (okuma anında kesilir), sonra tüketicideki tanımlar kaldırılır. "
                 "Tüketicide bu tablolara bağlı görünüm varsa kaldırma durur ve hangi nesnenin engel olduğu gösterilir."])


def _rotate(sub: Subscription, producer: Instance) -> Plan:
    if sub.auth != "scram":
        raise ValueError("kimlik bilgisini yenileme yalnız SCRAM yönteminde; sertifika kurum PKI'siyle yenilenir")
    return Plan("rotate", [
        Phase(CONSUMER, "prepare", sub.consumer, [_credential_op(sub, producer, "stage")], provides=["verifier"]),
        Phase(PRODUCER, "apply", sub.producer, [o for o in _producer_ops(sub, producer, sub.selection, True)
                                                if o["op"] in ("share_role", "evren_consumer")], needs=["verifier"]),
        Phase(CONSUMER, "finalize", sub.consumer, [_credential_op(sub, producer, "commit"),
                                                   _probe(sub, sorted(sub.selection)[0])]),
    ], ["Açık FDW bağlantıları sürer; yeni bağlantılar üretici güncellendikten sonra tüketici tamamlanana kadar birkaç "
        "saniye reddedilebilir (ADR-0003)."])


def fill(ops: list[dict[str, Any]], values: dict[str, Any]) -> list[dict[str, Any]]:
    """Aşamanın ihtiyaç duyduğu değerleri (``verifier``) işlemlere yerleştirir."""
    out = []
    for op in ops:
        op = dict(op)
        if "verifier" in values and op["op"] in ("share_role", "evren_consumer") and op.get("method", "scram") == "scram":
            op["verifier"] = values["verifier"]
        out.append(op)
    return out
