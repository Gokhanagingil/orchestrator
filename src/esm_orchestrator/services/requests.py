"""Bağlantı talepleri: önizleme, gönderme, dört gözlü karar, geri çekme (ADR-0002, ADR-0006).

Talep gönderildiği anda planı, açıklaması ve onay gereksinimi donar; onaylayan tam olarak gördüğünü onaylar.
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from .. import audit
from ..core import approvals, explain, plan, sqlgen, validate
from ..core.approvals import Actor
from ..core.model import Subscription
from . import catalog, dispatch
from .errors import ServiceError, conflict, forbidden, invalid, not_found

OPEN = ("pending", "approved", "applying")
SPEC_KEYS = ("consumer", "producer", "env", "schema", "selection", "local_schema", "reader_roles", "connection_limit",
             "auth", "purpose", "scope", "fetch_size", "statement_timeout_ms", "cert_paths")
LOCKED_ON_MODIFY = ("consumer", "producer", "env", "schema", "auth")
STATUS_LABELS = {"pending": "Onay bekliyor", "approved": "Onaylandı", "rejected": "Reddedildi", "cancelled": "Geri çekildi",
                 "applying": "Uygulanıyor", "done": "Tamamlandı", "failed": "Başarısız"}


def spec_to_sub(spec: dict[str, Any], version: int) -> Subscription:
    return Subscription(
        consumer=spec["consumer"], producer=spec["producer"], env=spec["env"], schema=spec["schema"], version=version,
        selection={k: list(v) for k, v in (spec.get("selection") or {}).items()},
        local_schema=spec.get("local_schema") or "", reader_roles=list(spec.get("reader_roles") or []),
        connection_limit=int(spec.get("connection_limit", 10)), auth=spec.get("auth", "scram"),
        purpose=spec.get("purpose", ""), scope=dict(spec.get("scope") or {}), fetch_size=int(spec.get("fetch_size", 1000)),
        statement_timeout_ms=int(spec.get("statement_timeout_ms", 15000)), cert_paths=dict(spec.get("cert_paths") or {}))


def sub_to_spec(sub: Subscription) -> dict[str, Any]:
    d = dataclasses.asdict(sub)
    d.pop("version")
    return d


def policy(conn: Any) -> dict[str, bool]:
    row = conn.execute("SELECT value FROM orc.setting WHERE key = 'approval_policy'").fetchone()
    return approvals.normalize_policy(row["value"] if row else None)


@dataclass
class Draft:
    kind: str
    sub: Subscription | None
    previous: Subscription | None = None
    subscription_id: int | None = None
    contract_id: int | None = None
    consumer_instance: int | None = None
    issues: list[validate.Issue] = field(default_factory=list)
    plan: plan.Plan | None = None
    explanation: dict[str, Any] = field(default_factory=dict)
    facts: approvals.RequestFacts | None = None
    requirement: approvals.Requirement | None = None
    emergency: bool = False

    @property
    def ok(self) -> bool:
        return self.plan is not None and not validate.has_errors(self.issues)

    def view(self) -> dict[str, Any]:
        req = self.requirement
        return {
            "kind": self.kind, "kind_label": plan.KIND_LABELS.get(self.kind, self.kind), "ok": self.ok,
            "issues": [dataclasses.asdict(i) for i in self.issues],
            "spec": sub_to_spec(self.sub) if self.sub else None,
            "explanation": self.explanation,
            "approvals": [{"capacity": c, "label": approvals.LABELS[c], "reason": req.reasons.get(c, "")}
                          for c in req.needed] if req else [],
            "distinct_approvers": bool(req and req.distinct),
        }


def _err(code: str, message: str, fld: str = "") -> validate.Issue:
    return validate.Issue(code, "error", message, fld)


def _may_request(who: Actor, kind: str, sub: Subscription) -> bool:
    if "admin" in who.roles:
        return True
    return sub.consumer in who.owns or sub.producer in who.owns


def _with_defaults(spec: dict[str, Any], consumer_row: dict[str, Any] | None) -> dict[str, Any]:
    """Ben olsam: boş bırakılan alanlara güvenli öntanımlılar (yerel şema = üretici adı, okuyucu = uygulamanın rolü)."""
    out = {k: spec[k] for k in SPEC_KEYS if k in spec}
    out.setdefault("local_schema", spec.get("producer", ""))
    if not out.get("reader_roles") and consumer_row:
        out["reader_roles"] = list(consumer_row["reader_roles"])
    out.setdefault("connection_limit", 10)
    out.setdefault("auth", "scram")
    out.setdefault("scope", {})
    out.setdefault("purpose", "")
    return out


def prepare(conn: Any, who: Actor, kind: str, *, spec: dict[str, Any] | None = None, subscription_id: int | None = None,
            emergency: bool = False) -> Draft:
    """Talebi doğrular ve planını üretir; veritabanına yazmaz (önizleme ve gönderme aynı yoldan geçer)."""
    if kind not in plan.KINDS:
        raise invalid("Talep türü create, modify, revoke ya da rotate olmalı.")
    if emergency and kind != "revoke":
        raise invalid("Acil işaret yalnız bağlantı kesmede kullanılır.")
    previous: Subscription | None = None
    sub_row = None
    if kind == "create":
        if not spec:
            raise invalid("Yeni bağlantı için bağlantı tanımı gerekli.")
        missing = [k for k in ("consumer", "producer", "env", "schema") if not spec.get(k)]
        if missing:
            raise invalid(f"Eksik alan: {', '.join(missing)}")
        consumer_row = catalog.find_instance(conn, spec["consumer"], spec["env"])
        new_spec = _with_defaults(spec, consumer_row)
    else:
        if subscription_id is None:
            raise invalid("Bağlantı numarası gerekli.")
        sub_row = conn.execute("SELECT s.*, c.version FROM orc.subscription s JOIN orc.contract c ON c.id = s.contract_id "
                               "WHERE s.id = %s", (subscription_id,)).fetchone()
        if sub_row is None:
            raise not_found("Bağlantı")
        base = sub_row["applied_spec"] or sub_row["spec"]
        previous = spec_to_sub(base, sub_row["version"])
        new_spec = dict(base)
        if kind == "modify":
            if not spec:
                raise invalid("Değişiklik için yeni bağlantı tanımı gerekli.")
            changed_locked = [k for k in LOCKED_ON_MODIFY if k in spec and spec[k] != base.get(k)]
            if changed_locked:
                raise invalid("Bu alanlar değişiklikle değişmez; yeni bağlantı açın: " + ", ".join(changed_locked))
            new_spec.update({k: v for k, v in spec.items() if k in SPEC_KEYS})
        consumer_row = catalog.find_instance(conn, new_spec["consumer"], new_spec["env"])
    producer_row = catalog.find_instance(conn, new_spec["producer"], new_spec["env"])
    contract_row = catalog.find_contract(conn, new_spec["producer"], new_spec["env"], new_spec["schema"])
    contract = catalog.contract_model(contract_row) if contract_row else None
    version = contract.version if contract else (previous.version if previous else 1)
    sub = spec_to_sub(new_spec, version)
    consumer = catalog.instance_model(consumer_row) if consumer_row else None
    producer = catalog.instance_model(producer_row) if producer_row else None
    draft = Draft(kind, sub, previous, subscription_id, contract_row["id"] if contract_row else None,
                  consumer_row["id"] if consumer_row else None, emergency=emergency)

    if not _may_request(who, kind, sub):
        draft.issues.append(_err("permission", "Bu talebi yalnız tüketici ya da üretici uygulamanın sahibi ya da platform "
                                               "yöneticisi açabilir."))
    if kind in ("create", "modify"):
        others = []
        if consumer_row:
            for r in conn.execute("SELECT s.spec, c.version FROM orc.subscription s JOIN orc.contract c ON c.id = s.contract_id "
                                  "WHERE s.consumer_instance = %s AND s.status NOT IN ('revoked', 'draft') "
                                  "AND s.id IS DISTINCT FROM %s", (consumer_row["id"], subscription_id)):
                others.append(spec_to_sub(r["spec"], r["version"]))
        draft.issues += validate.validate(sub, contract, consumer, producer, others)
    if sub_row is not None:
        allowed = {"modify": ("active", "broken"), "revoke": ("active", "broken", "failed"), "rotate": ("active",)}[kind]
        if sub_row["status"] not in allowed:
            draft.issues.append(_err("subscription_status", f"Bağlantının durumu ({sub_row['status']}) bu talebe uygun değil."))
    if kind == "rotate" and sub.auth != "scram":
        draft.issues.append(_err("rotate_cert", "Sertifikalı bağlantının kimliği kurum PKI'siyle yenilenir.", "auth"))

    if not validate.has_errors(draft.issues) and contract and consumer and producer:
        try:
            draft.plan = plan.build(kind, sub, contract, consumer, producer, previous)
        except ValueError as exc:
            draft.issues.append(_err("plan", str(exc)))
        if draft.plan is not None and not draft.plan.phases:
            draft.issues.append(_err("no_change", "Değişiklik yok: bağlantı zaten böyle."))
            draft.plan = None

    names_ = catalog.app_names(conn)
    if draft.plan is not None:
        draft.explanation = {
            "summary": explain.summary(sub, contract, producer, names_, catalog.env_name(conn, sub.env)),
            "plan": explain.plan_text(draft.plan, names_),
            "sql": [{"title": explain.phase_title(i, ph, names_), "app": ph.app,
                     "statements": [s for op in ph.ops for s in sqlgen.preview(op)]}
                    for i, ph in enumerate(draft.plan.phases, 1)],
        }
    personal = bool(contract) and any(
        (o := contract.object(obj)) is not None and (c := o.column(col)) is not None and c.classification == "personal"
        for obj, cols in sub.selection.items() for col in cols)
    draft.facts = approvals.RequestFacts(kind, who.username, sub.producer, sub.consumer,
                                         bool(producer and producer.is_production), personal, emergency,
                                         sub.producer in who.owns)
    draft.requirement = approvals.requirement(draft.facts, policy(conn))
    return draft


def submit(conn: Any, who: Actor, draft: Draft, *, justification: str = "", external_ref: str | None = None) -> int:
    if not draft.ok:
        raise ServiceError(422, "invalid", "Talep doğrulamadan geçmedi.", [dataclasses.asdict(i) for i in draft.issues])
    sub = draft.sub
    if sub is None or draft.plan is None or not draft.facts or not draft.requirement:   # python -O'da da denetlenir
        raise ServiceError(422, "invalid", "Talep eksik: plan ya da onay gereksinimi üretilemedi.")
    spec_json = json.dumps(sub_to_spec(sub), ensure_ascii=False)
    sub_id = draft.subscription_id
    if draft.kind == "create":
        existing = conn.execute("SELECT id, status FROM orc.subscription WHERE consumer_instance = %s AND contract_id = %s "
                                "FOR UPDATE", (draft.consumer_instance, draft.contract_id)).fetchone()
        if existing and existing["status"] not in ("draft", "revoked", "failed"):
            raise conflict("Bu iki uygulama arasında bu sözleşmeyle bir bağlantı zaten var; değişiklik talebi açın.")
        if existing:
            sub_id = existing["id"]
            conn.execute("UPDATE orc.subscription SET spec = %s, status = 'pending', updated_at = now() WHERE id = %s",
                         (spec_json, sub_id))
        else:
            sub_id = conn.execute("INSERT INTO orc.subscription (consumer_instance, contract_id, status, spec, created_by) "
                                  "VALUES (%s, %s, 'pending', %s, %s) RETURNING id",
                                  (draft.consumer_instance, draft.contract_id, spec_json, who.username)).fetchone()["id"]
    plan_json = json.dumps(dataclasses.asdict(draft.plan), ensure_ascii=False)
    req = draft.requirement
    try:
        with conn.transaction():
            rid = conn.execute(
                "INSERT INTO orc.change_request (subscription_id, kind, spec, previous_spec, plan, explanation, requirement, "
                "facts, emergency, justification, external_ref, requested_by) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (sub_id, draft.kind, spec_json,
                 json.dumps(sub_to_spec(draft.previous), ensure_ascii=False) if draft.previous else None, plan_json,
                 json.dumps(draft.explanation, ensure_ascii=False),
                 json.dumps({"needed": req.needed, "reasons": req.reasons, "distinct": req.distinct}, ensure_ascii=False),
                 json.dumps(dataclasses.asdict(draft.facts), ensure_ascii=False), draft.emergency,
                 justification.strip()[:2000], (external_ref or None), who.username)).fetchone()["id"]
    except psycopg.errors.UniqueViolation as exc:
        raise conflict("Bu bağlantı için açık bir talep var; önce onu sonuçlandırın ya da geri çekin.") from exc
    names_ = catalog.app_names(conn)
    audit.record(conn, who.username, "request_created", "request", rid,
                 f"T-{rid}: {plan.KIND_LABELS[draft.kind]} — {names_.get(sub.consumer, sub.consumer)} ← "
                 f"{names_.get(sub.producer, sub.producer)} ({catalog.env_name(conn, sub.env)})",
                 {"subscription_id": sub_id, "kind": draft.kind, "needed": req.needed, "emergency": draft.emergency})
    return rid


_LOAD = "SELECT * FROM orc.change_request WHERE id = %s"
_LOAD_LOCKED = _LOAD + " FOR UPDATE"


def _load(conn: Any, rid: int, lock: bool = False) -> dict[str, Any]:
    row = conn.execute(_LOAD_LOCKED if lock else _LOAD, (rid,)).fetchone()
    if row is None:
        raise not_found("Talep")
    return row


def _requirement(row: dict[str, Any]) -> approvals.Requirement:
    r = row["requirement"]
    return approvals.Requirement(list(r["needed"]), dict(r.get("reasons") or {}), bool(r.get("distinct")))


def _facts(row: dict[str, Any]) -> approvals.RequestFacts:
    return approvals.RequestFacts(**row["facts"])


def _approvals(conn: Any, rid: int) -> list[dict[str, Any]]:
    return conn.execute("SELECT a.*, u.display_name, u.is_demo FROM orc.approval a JOIN orc.user_account u USING (username) "
                        "WHERE request_id = %s ORDER BY a.id", (rid,)).fetchall()


def decide(conn: Any, who: Actor, rid: int, verdict: str, comment: str = "") -> dict[str, Any]:
    """Onay ya da ret. Talep eden karar veremez; kişi sahip olduğu ve eksik kalan sıfatlarla onaylar."""
    if verdict not in ("approve", "reject"):
        raise invalid("Karar approve ya da reject olmalı.")
    row = _load(conn, rid, lock=True)
    if row["status"] != "pending":
        raise conflict(f"Talep artık karar beklemiyor ({STATUS_LABELS.get(row['status'], row['status'])}).")
    facts, req = _facts(row), _requirement(row)
    if who.username == row["requested_by"]:
        raise forbidden("Kendi talebinizi onaylayamazsınız (dört göz).")
    caps = approvals.capacities(who, facts)
    if not caps:
        raise forbidden("Bu talepte onay sıfatınız yok (üretici sahibi, tüketici sahibi ya da güvenlik onaylayıcısı değilsiniz).")
    given = [(a["username"], a["capacity"], a["verdict"]) for a in _approvals(conn, rid)]
    if any(u == who.username for u, _c, _v in given):
        raise conflict("Bu talepte kararınızı zaten verdiniz.")
    if verdict == "reject":
        if len(comment.strip()) < 10:
            raise invalid("Ret gerekçesi en az 10 karakter olmalı; talep eden neyi düzelteceğini bilmeli.")
        fill = [caps[0]]
    else:
        fill = approvals.to_fill(req, given, caps, who.username)
        if not fill:
            raise conflict("Sizin sıfatlarınızla verilecek onay kalmadı.")
    for cap in fill:
        conn.execute("INSERT INTO orc.approval (request_id, username, capacity, verdict, comment) VALUES (%s, %s, %s, %s, %s)",
                     (rid, who.username, cap, verdict, comment.strip()[:2000]))
    given += [(who.username, c, verdict) for c in fill]
    decision = approvals.evaluate(req, given)
    labels = ", ".join(approvals.LABELS[c].lower() for c in fill)
    if decision.rejected_by:
        conn.execute("UPDATE orc.change_request SET status = 'rejected', decided_at = now() WHERE id = %s", (rid,))
        if row["kind"] == "create":
            conn.execute("UPDATE orc.subscription SET status = 'draft', updated_at = now() WHERE id = %s AND status = 'pending'",
                         (row["subscription_id"],))
        audit.record(conn, who.username, "request_rejected", "request", rid, f"T-{rid} reddedildi ({labels})",
                     {"comment": comment.strip()[:500]})
        status = "rejected"
    elif decision.satisfied:
        conn.execute("UPDATE orc.change_request SET status = 'approved', decided_at = now() WHERE id = %s", (rid,))
        audit.record(conn, who.username, "request_approved", "request", rid, f"T-{rid} onaylandı ({labels})",
                     {"capacities": fill})
        started = dispatch.start(conn, rid, who.username)
        status = "applying" if started == "applying" else "approved"
        if started != "applying":
            return {"status": status, "filled": fill, "missing": [], "waiting": started.split(":", 1)[1].split(",")}
    else:
        audit.record(conn, who.username, "approval_given", "request", rid,
                     f"T-{rid}: {labels} onayı verildi; bekleyen: "
                     + ", ".join(approvals.LABELS[c].lower() for c in decision.missing), {"capacities": fill})
        status = "pending"
    return {"status": status, "filled": fill, "missing": decision.missing}


def cancel(conn: Any, who: Actor, rid: int, reason: str = "") -> None:
    row = _load(conn, rid, lock=True)
    if row["requested_by"] != who.username and "admin" not in who.roles:
        raise forbidden("Talebi yalnız açan kişi ya da platform yöneticisi geri çekebilir.")
    if row["status"] not in ("pending", "approved"):
        raise conflict(f"Bu durumdaki talep geri çekilemez ({STATUS_LABELS.get(row['status'], row['status'])}).")
    if row["status"] == "approved" and conn.execute(
            "SELECT 1 FROM orc.job WHERE request_id = %s AND status NOT IN ('waiting', 'cancelled')", (rid,)).fetchone():
        raise conflict("Uygulama başladı; talep geri çekilemez. Gerekirse bağlantıyı kesme talebi açın.")
    conn.execute("UPDATE orc.change_request SET status = 'cancelled', decided_at = coalesce(decided_at, now()) WHERE id = %s",
                 (rid,))
    conn.execute("UPDATE orc.job SET status = 'cancelled' WHERE request_id = %s AND status = 'waiting'", (rid,))
    if row["kind"] == "create":
        conn.execute("UPDATE orc.subscription SET status = 'draft', updated_at = now() WHERE id = %s AND status = 'pending'",
                     (row["subscription_id"],))
    audit.record(conn, who.username, "request_cancelled", "request", rid, f"T-{rid} geri çekildi",
                 {"reason": reason.strip()[:500]})


LIST_SQL = """
SELECT r.id, r.kind, r.status, r.requested_by, r.created_at, r.decided_at, r.emergency, r.external_ref, r.requirement,
       r.facts, r.subscription_id, r.spec->>'consumer' AS consumer, r.spec->>'producer' AS producer, r.spec->>'env' AS env,
       r.spec->>'schema' AS schema_name, u.display_name AS requested_by_name
  FROM orc.change_request r JOIN orc.user_account u ON u.username = r.requested_by
"""


def _decorate(conn: Any, who: Actor, row: dict[str, Any], given: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    given = _approvals(conn, row["id"]) if given is None else given
    req = _requirement(row)
    tuples = [(a["username"], a["capacity"], a["verdict"]) for a in given]
    decision = approvals.evaluate(req, tuples)
    caps = approvals.capacities(who, _facts(row))
    decided = any(a["username"] == who.username for a in given)
    can_approve = row["status"] == "pending" and not decided and bool(approvals.to_fill(req, tuples, caps, who.username))
    out = {k: v for k, v in row.items() if k not in ("requirement", "facts")}
    out.update(
        code=f"T-{row['id']}", kind_label=plan.KIND_LABELS.get(row["kind"], row["kind"]),
        status_label=STATUS_LABELS.get(row["status"], row["status"]),
        needed=[{"capacity": c, "label": approvals.LABELS[c], "reason": req.reasons.get(c, ""),
                 "done": c not in decision.missing} for c in req.needed],
        missing=decision.missing, my_capacities=caps,
        can_decide=row["status"] == "pending" and not decided and bool(caps), can_approve=can_approve,
        can_cancel=row["status"] in ("pending", "approved") and (row["requested_by"] == who.username or "admin" in who.roles),
        production=bool(row["facts"].get("production")), personal=bool(row["facts"].get("personal")),
        distinct_approvers=req.distinct)
    return out


def get(conn: Any, who: Actor, rid: int) -> dict[str, Any]:
    row = conn.execute(LIST_SQL.replace("r.subscription_id,", "r.subscription_id, r.spec, r.previous_spec, r.plan, "
                                        "r.explanation, r.justification, r.finished_at, r.error,") + " WHERE r.id = %s",
                       (rid,)).fetchone()
    if row is None:
        raise not_found("Talep")
    given = _approvals(conn, rid)
    out = _decorate(conn, who, row, given)
    out["approvals"] = [{"username": a["username"], "display_name": a["display_name"], "is_demo": a["is_demo"],
                         "capacity": a["capacity"], "capacity_label": approvals.LABELS[a["capacity"]],
                         "verdict": a["verdict"], "comment": a["comment"], "decided_at": a["decided_at"]} for a in given]
    out["jobs"] = dispatch.jobs_view(conn, rid)
    out["can_retry"] = row["status"] == "failed" and (row["requested_by"] == who.username or "admin" in who.roles)
    out["timeline"] = conn.execute("SELECT at, actor, action, summary FROM orc.audit_event WHERE object_type = 'request' "
                                   "AND object_id = %s ORDER BY id", (str(rid),)).fetchall()
    return out


def list_requests(conn: Any, who: Actor, *, status: str | None = None, mine: bool = False, limit: int = 100
                  ) -> list[dict[str, Any]]:
    where, params = [], []
    if status == "open":
        where.append("r.status IN ('pending', 'approved', 'applying')")
    elif status:
        where.append("r.status = %s")
        params.append(status)
    if mine:
        where.append("r.requested_by = %s")
        params.append(who.username)
    sql_ = LIST_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.id DESC LIMIT %s"
    params.append(max(1, min(limit, 500)))
    return [_decorate(conn, who, r) for r in conn.execute(sql_, params).fetchall()]


def inbox(conn: Any, who: Actor) -> list[dict[str, Any]]:
    """Kişinin karar vermesi beklenen talepler (onay kutusu)."""
    return [r for r in list_requests(conn, who, status="pending", limit=500) if r["can_approve"]]
