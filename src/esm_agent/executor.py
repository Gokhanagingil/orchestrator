"""İş yürütücü: imzayı ve tekrarı denetler, işlemleri yerel değişmezlerden geçirir, SQL'i ortak şablonlardan üretir ve
aşamayı **tek veritabanı işleminde** uygular (hata olursa hiçbiri kalmaz). Var olan nesnede yalnız fark uygulanır; böylece
iş yeniden denenebilir."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from esm_orchestrator.core import ops as ops_mod
from esm_orchestrator.core import scram, signing, sqlgen

from . import evren, invariants, keys, localdb
from .config import AgentConfig
from .errors import AgentError, classify
from .state import State


def verify(cfg: AgentConfig, envelope: dict[str, Any], state: State | None = None) -> dict[str, Any]:
    """İmza güvenilen anahtarlardan biriyle (ayardaki + güven bildirimiyle öğrenilen − emekli; ADR-0013)."""
    try:
        payload, _signer = signing.verify_any(keys.trusted(cfg, state), envelope, agent_id=cfg.agent_id)
    except signing.SignatureError as exc:
        raise AgentError("signature", str(exc)) from exc
    invariants.check_envelope(cfg, payload)
    return payload


def run_job(cfg: AgentConfig, connect: Callable[[], Any], state: State, envelope: dict[str, Any]
            ) -> tuple[str, dict[str, Any]]:
    """Dönüş: (iş numarası, sonuç). Aynı iş ikinci kez gelirse saklı sonuç döner, yeniden uygulanmaz."""
    payload = verify(cfg, envelope, state)
    job_id = payload["job_id"]
    previous = state.applied(job_id)
    if previous is not None:      # aynı iş yeniden geldi (sonuç bildirilememişti): uygulanmaz, ilk sonuç yinelenir
        if previous.pop("ok"):
            return job_id, previous
        err = previous.get("error") or {}
        raise AgentError(err.get("code", "replay"), err.get("message", "Bu iş daha önce denendi ve başarısız oldu."))
    ops = payload["ops"]
    for op in ops:
        problems = ops_mod.validate(op)
        if problems:
            raise AgentError("plan_invalid", "; ".join(problems))
        invariants.check_side(cfg, op)
    try:
        if all(op["op"] in invariants.EVREN_OPS for op in ops):
            result = evren.apply_ops(cfg, ops)
        else:
            result = _run_sql(cfg, connect, state, ops)
    except Exception as exc:
        code, message = classify(exc)
        state.record(job_id, False, {"error": {"code": code, "message": message}})
        raise
    state.record(job_id, True, result)
    return job_id, result


def _run_sql(cfg: AgentConfig, connect: Callable[[], Any], state: State, ops: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {"statements": 0}
    after_commit: list[Callable[[], None]] = []
    with connect() as conn:
        with conn.transaction():
            for op in ops:
                invariants.check_op(cfg, conn, op)
                stmts, extra, post = _render(cfg, conn, state, op)
                for stmt in stmts:
                    conn.execute(stmt)
                result["statements"] += len(stmts)
                if op["op"] == "probe":
                    started = time.monotonic()
                    conn.execute(sqlgen.probe_tag())
                    conn.execute(sqlgen.probe(op)[1])
                    conn.execute("RESET ROLE")
                    extra = {"probe": {"ok": True, "latency_ms": int((time.monotonic() - started) * 1000)}}
                result.update(extra)
                if post:
                    after_commit.append(post)
    for fn in after_commit:
        fn()
    return result


def _render(cfg: AgentConfig, conn: Any, state: State, op: dict[str, Any]
            ) -> tuple[list[Any], dict[str, Any], Callable[[], None] | None]:
    """İşlemin SQL'i (var olan duruma göre), sonuca eklenecekler ve işlem kaydedildikten sonra yapılacak iş."""
    kind = op["op"]
    if kind == "fdw_server":
        srv = localdb.server(conn, op["server"])
        return sqlgen.fdw_server(op, srv["options"] if srv else None), {}, None
    if kind == "fdw_credential":
        current = localdb.user_mapping(conn, op["server"], op["local_role"])
        if op["method"] == "cert":
            return sqlgen.fdw_credential(op, current=current), {}, None
        key = f"{op['server']}:{op['local_role']}"
        if op["stage"] == "commit":
            password = state.staged(key)
            if password is None:
                raise AgentError("invariant", "Bekletilen yeni parola yok; yenileme baştan başlatılmalı.")
            if current is None:
                raise AgentError("invariant", "Yenilenecek kullanıcı eşlemesi yok.")
            stmts = sqlgen.fdw_credential(op, password=password, current=current)
            return stmts, {}, lambda: state.drop_staged(key)
        password = scram.new_password()
        verifier = scram.verifier(password)
        if op["stage"] == "stage":
            state.stage(key, password)
            return [], {"verifier": verifier}, None
        return sqlgen.fdw_credential(op, password=password, current=current), {"verifier": verifier}, None
    if kind == "managed_schema":
        return sqlgen.managed_schema(op), {}, None
    if kind == "foreign_table":
        rel = localdb.relation(conn, op["schema"], op["name"])
        return sqlgen.foreign_table(op, rel["columns"] if rel else None), {}, None
    if kind == "probe":
        return sqlgen.probe(op)[:1], {}, None          # SET LOCAL ROLE; okuma ayrıca ölçülür
    if kind == "share_role":
        info = localdb.role(conn, op["role"])
        stmts = list(sqlgen.share_role(op, exists=info["exists"]))
        group = cfg.producer.login_group
        if group and not (info["exists"] and localdb.is_member(conn, op["role"], group)):
            stmts += sqlgen.share_login_group(op["role"], group)
        if not (info["exists"] and localdb.observes(conn, op["role"])):     # kullanım ölçümü (ADR-0020)
            stmts += sqlgen.share_role_observer(op["role"], conn.info.server_version)
        return stmts, {}, None
    simple = {"drop_foreign_table": sqlgen.drop_foreign_table, "grant_select": sqlgen.grant_select,
              "drop_server": sqlgen.drop_server, "share_grant": sqlgen.share_grant, "share_disable": sqlgen.share_disable}
    if kind in simple:
        return simple[kind](op), {}, None
    raise AgentError("plan_invalid", f"Bu ajan {kind} işlemini SQL ile uygulamaz.")
