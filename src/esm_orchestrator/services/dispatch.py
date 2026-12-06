"""Dağıtıcı: onaylanan talebin planını aşama aşama ajanlara iş olarak verir (ADR-0002).

Aşamalar sırayla yürür: bir aşama bitmeden sonraki hazır olmaz. İş, ajan çektiği anda doldurulur (önceki aşamanın
sonucundaki SCRAM doğrulayıcısı) ve Ed25519 ile imzalanır; zarf 15 dakika geçerlidir, ajan iş numarasını bir kez uygular.
Orkestratör geçersiz bir işlemi imzalamaz.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import audit
from ..core import ops as ops_mod
from ..core import plan as plan_mod
from ..core import scram, signing
from ..core.approvals import Actor
from .errors import conflict, forbidden, not_found

JOB_TTL = timedelta(minutes=15)
ERROR_CODES = {"network", "auth", "tls", "pg_hba", "permission", "contract", "timeout", "dependent_objects", "invariant",
               "signature", "replay", "adapter", "plan_invalid", "internal"}
ERROR_LABELS = {
    "network": "Üretici veritabanına ağ üzerinden ulaşılamadı",
    "auth": "Kimlik doğrulama başarısız (parola ya da doğrulayıcı uyuşmuyor)",
    "tls": "TLS/sertifika doğrulaması başarısız",
    "pg_hba": "Üretici veritabanı bu bağlantıya izin vermiyor (pg_hba.conf)",
    "permission": "Yetki yetersiz",
    "contract": "Sözleşme uyuşmuyor (görünüm ya da sütun yok)",
    "timeout": "Zaman aşımı",
    "dependent_objects": "Bağımlı nesne var (tüketicinin kendi görünümü)",
    "invariant": "Ajanın yerel kuralı işlemi reddetti",
    "signature": "İmza doğrulanamadı",
    "replay": "İş daha önce uygulanmış",
    "adapter": "Üretici bağdaştırıcısı (Evren aracı) hata verdi",
    "plan_invalid": "Plan işlemi geçersiz",
    "internal": "Ajanda beklenmeyen hata",
}
_SECRETish = re.compile(r"(password|parola)\s*[=:]\s*\S+", re.I)


def _plan(row: dict[str, Any]) -> dict[str, Any]:
    return row["plan"]


def _instances(conn: Any, req: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """Talebin tüketici ve üretici örnekleri ile canlı ajanları."""
    row = conn.execute(
        "SELECT s.consumer_instance, c.instance_id AS producer_instance FROM orc.subscription s "
        "JOIN orc.contract c ON c.id = s.contract_id WHERE s.id = %s", (req["subscription_id"],)).fetchone()
    out: dict[str, dict[str, Any] | None] = {}
    for side, inst in (("consumer", row["consumer_instance"]), ("producer", row["producer_instance"])):
        out[side] = conn.execute("SELECT a.id, a.status, i.app, i.env FROM orc.agent a JOIN orc.app_instance i "
                                 "ON i.id = a.instance_id WHERE a.instance_id = %s AND a.status <> 'revoked'",
                                 (inst,)).fetchone()
    return out


def start(conn: Any, rid: int, by: str) -> str:
    """Onaylanan talebi uygulamaya başlatır. Ajanlardan biri yoksa talep onaylı bekler (ajan bağlanınca başlar).
    Dönüş: ``applying`` ya da ``waiting_agent``."""
    req = conn.execute("SELECT * FROM orc.change_request WHERE id = %s FOR UPDATE", (rid,)).fetchone()
    if req is None:
        raise not_found("Talep")
    if req["status"] != "approved":
        raise conflict("Yalnız onaylanmış talep uygulanır.")
    agents = _instances(conn, req)
    phases = _plan(req)["phases"]
    missing = sorted({ph["side"] for ph in phases if agents.get(ph["side"]) is None})
    if missing:
        labels = {"consumer": "tüketici", "producer": "üretici"}
        return "waiting_agent:" + ",".join(labels[m] for m in missing)
    if not conn.execute("SELECT 1 FROM orc.job WHERE request_id = %s", (rid,)).fetchone():
        for i, ph in enumerate(phases):
            conn.execute("INSERT INTO orc.job (id, request_id, phase_index, agent_id, side, step, status, ready_at) "
                         "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                         (uuid.uuid4(), rid, i, agents[ph["side"]]["id"], ph["side"], ph["step"],
                          "ready" if i == 0 else "waiting", datetime.now(UTC) if i == 0 else None))
    conn.execute("UPDATE orc.change_request SET status = 'applying' WHERE id = %s", (rid,))
    if req["kind"] == "create":
        conn.execute("UPDATE orc.subscription SET status = 'applying', updated_at = now() WHERE id = %s",
                     (req["subscription_id"],))
    audit.record(conn, by, "request_applying", "request", rid, f"T-{rid} uygulanıyor: {len(phases)} aşama",
                 {"phases": [f"{p['side']}:{p['step']}" for p in phases]})
    return "applying"


def resume_for_instance(conn: Any, instance_id: int, by: str) -> list[int]:
    """Ajan bağlandığında, bu örneği bekleyen onaylı talepleri başlatır."""
    rows = conn.execute(
        "SELECT r.id FROM orc.change_request r JOIN orc.subscription s ON s.id = r.subscription_id "
        "JOIN orc.contract c ON c.id = s.contract_id WHERE r.status = 'approved' "
        "AND (s.consumer_instance = %s OR c.instance_id = %s) ORDER BY r.id", (instance_id, instance_id)).fetchall()
    started = []
    for r in rows:
        if start(conn, r["id"], by) == "applying":
            started.append(r["id"])
    return started


def _values(conn: Any, rid: int) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for r in conn.execute("SELECT result FROM orc.job WHERE request_id = %s AND status = 'succeeded' ORDER BY phase_index",
                          (rid,)):
        if r["result"] and r["result"].get("verifier"):
            values["verifier"] = r["result"]["verifier"]
    return values


def jobs_for(conn: Any, agent: dict[str, Any], key: Any) -> list[dict[str, Any]]:
    """Ajanın hazır işleri, imzalı zarf olarak. Zarf her çekişte taze imzalanır (son geçerlilik 15 dakika)."""
    rows = conn.execute(
        "SELECT j.*, r.plan, r.kind, r.subscription_id FROM orc.job j JOIN orc.change_request r ON r.id = j.request_id "
        "WHERE j.agent_id = %s AND j.status IN ('ready', 'claimed') AND r.status = 'applying' "
        "ORDER BY j.ready_at FOR UPDATE OF j", (agent["id"],)).fetchall()
    out = []
    now = datetime.now(UTC)
    for job in rows:
        phase = job["plan"]["phases"][job["phase_index"]]
        values = _values(conn, job["request_id"]) if phase.get("needs") else {}
        if phase.get("needs") and not all(n in values for n in phase["needs"]):
            _fail(conn, job, "plan_invalid", "Önceki aşamanın sonucu eksik (doğrulayıcı gelmedi).")
            continue
        filled = plan_mod.fill(phase["ops"], values)
        problems = [p for op in filled for p in ops_mod.validate(op)]
        wrong_side = [op["op"] for op in filled if ops_mod.side_of(op) != job["side"]] if not problems else []
        if problems or wrong_side:
            _fail(conn, job, "plan_invalid", "; ".join(problems or [f"yanlış taraf: {', '.join(wrong_side)}"])[:500])
            continue
        payload = {"job_id": str(job["id"]), "request_id": job["request_id"], "agent_id": str(agent["id"]),
                   "app": agent["app"], "env": agent["env"], "kind": job["kind"], "phase_index": job["phase_index"],
                   "side": job["side"], "step": job["step"], "ops": filled,
                   "issued_at": now.isoformat(), "expires_at": (now + JOB_TTL).isoformat()}
        envelope = signing.sign(key, payload)
        conn.execute("UPDATE orc.job SET status = 'claimed', claimed_at = now(), envelope = %s, attempts = attempts + 1 "
                     "WHERE id = %s", (json.dumps(envelope), job["id"]))
        out.append(envelope)
    return out


def _clean_result(result: dict[str, Any] | None) -> dict[str, Any]:
    """Sonuçtan yalnız beklenen alanlar alınır (sır taşıyamaz)."""
    result = result or {}
    out: dict[str, Any] = {}
    if scram.is_verifier(result.get("verifier")):
        out["verifier"] = result["verifier"]
    probe = result.get("probe")
    if isinstance(probe, dict):
        out["probe"] = {"ok": bool(probe.get("ok")), "latency_ms": int(probe.get("latency_ms") or 0)}
    if isinstance(result.get("statements"), int):
        out["statements"] = result["statements"]
    return out


def _clean_message(message: Any) -> str:
    return _SECRETish.sub(r"\1=[gizli]", str(message or ""))[:500]


def report(conn: Any, agent: dict[str, Any], job_id: str, ok: bool, result: dict[str, Any] | None,
           error: dict[str, Any] | None) -> dict[str, Any]:
    """Ajanın iş sonucu. Aynı sonuç ikinci kez gelirse sessizce kabul edilir (ağ kopmasında tekrar)."""
    try:
        uuid.UUID(job_id)
    except ValueError as exc:
        raise not_found("İş") from exc
    job = conn.execute("SELECT j.*, r.kind, r.subscription_id, r.status AS request_status, r.plan FROM orc.job j "
                       "JOIN orc.change_request r ON r.id = j.request_id WHERE j.id = %s FOR UPDATE OF j, r",
                       (job_id,)).fetchone()
    if job is None or str(job["agent_id"]) != str(agent["id"]):
        raise not_found("İş")
    if job["status"] in ("succeeded", "failed"):
        return {"status": job["status"], "duplicate": True}
    if job["status"] not in ("claimed", "ready"):
        raise conflict("İş bu durumda sonuç kabul etmiyor.")
    actor = f"ajan:{agent['app']}-{agent['env']}"
    if not ok:
        err = error or {}
        code = err.get("code") if err.get("code") in ERROR_CODES else "internal"
        _fail(conn, job, code, _clean_message(err.get("message")), actor)
        return {"status": "failed"}
    clean = _clean_result(result)
    if "verifier" in job["plan"]["phases"][job["phase_index"]].get("provides", []) and "verifier" not in clean:
        _fail(conn, job, "plan_invalid", "Aşama doğrulayıcı döndürmedi.", actor)
        return {"status": "failed"}
    conn.execute("UPDATE orc.job SET status = 'succeeded', result = %s, finished_at = now() WHERE id = %s",
                 (json.dumps(clean), job_id))
    if "probe" in clean:
        conn.execute("INSERT INTO orc.probe (subscription_id, ok, latency_ms) VALUES (%s, %s, %s)",
                     (job["subscription_id"], clean["probe"]["ok"], clean["probe"]["latency_ms"]))
    nxt = conn.execute("SELECT id FROM orc.job WHERE request_id = %s AND phase_index = %s",
                       (job["request_id"], job["phase_index"] + 1)).fetchone()
    if nxt:
        conn.execute("UPDATE orc.job SET status = 'ready', ready_at = now() WHERE id = %s", (nxt["id"],))
        return {"status": "succeeded", "next": True}
    _finish(conn, job, actor)
    return {"status": "succeeded", "done": True}


def _finish(conn: Any, job: dict[str, Any], actor: str) -> None:
    rid, kind, sub_id = job["request_id"], job["kind"], job["subscription_id"]
    conn.execute("UPDATE orc.change_request SET status = 'done', finished_at = now() WHERE id = %s", (rid,))
    if kind == "revoke":
        conn.execute("UPDATE orc.subscription SET status = 'revoked', applied_spec = NULL, health = 'unknown', "
                     "updated_at = now() WHERE id = %s", (sub_id,))
    else:
        conn.execute(
            "UPDATE orc.subscription s SET status = 'active', applied_spec = r.spec, health = 'ok', updated_at = now(), "
            "credential_rotated_at = CASE WHEN r.kind IN ('create', 'rotate') THEN now() ELSE s.credential_rotated_at END "
            "FROM orc.change_request r WHERE r.id = %s AND s.id = %s", (rid, sub_id))
    labels = {"create": "bağlantı kuruldu", "modify": "değişiklik uygulandı", "revoke": "bağlantı kesildi",
              "rotate": "kimlik bilgisi yenilendi"}
    audit.record(conn, actor, "request_done", "request", rid, f"T-{rid} tamamlandı: {labels[kind]}")


def _fail(conn: Any, job: dict[str, Any], code: str, message: str, actor: str = "orkestrator") -> None:
    rid, kind, sub_id = job["request_id"], job["kind"], job["subscription_id"]
    conn.execute("UPDATE orc.job SET status = 'failed', error_code = %s, error_message = %s, finished_at = now() "
                 "WHERE id = %s", (code, message, job["id"]))
    conn.execute("UPDATE orc.change_request SET status = 'failed', finished_at = now(), error = %s WHERE id = %s",
                 (json.dumps({"code": code, "label": ERROR_LABELS.get(code, code), "message": message,
                              "phase_index": job["phase_index"], "side": job["side"]}, ensure_ascii=False), rid))
    producer_done = conn.execute("SELECT 1 FROM orc.job WHERE request_id = %s AND side = 'producer' AND status = 'succeeded'",
                                 (rid,)).fetchone() is not None
    if kind == "create":
        status, health = "failed", "down"
    elif kind == "revoke" and producer_done:
        status, health = "revoked", "unknown"      # erişim kapandı; tüketicide temizlik yeniden denenebilir
    elif kind == "rotate" and producer_done:
        status, health = "broken", "down"          # üretici yeni parolada, tüketici eskide: hemen yeniden deneyin
    else:
        status, health = None, "degraded"
    if status:
        conn.execute("UPDATE orc.subscription SET status = %s, health = %s, updated_at = now() WHERE id = %s",
                     (status, health, sub_id))
    else:
        conn.execute("UPDATE orc.subscription SET health = %s, updated_at = now() WHERE id = %s", (health, sub_id))
    audit.record(conn, actor, "request_failed", "request", rid,
                 f"T-{rid} {job['phase_index'] + 1}. aşamada durdu: {ERROR_LABELS.get(code, code)}",
                 {"code": code, "message": message})


def retry(conn: Any, who: Actor, rid: int) -> None:
    """Başarısız aşamayı yeni iş numarasıyla yeniden verir (işlemler yinelenebilir: var olan nesnede yalnız fark)."""
    req = conn.execute("SELECT * FROM orc.change_request WHERE id = %s FOR UPDATE", (rid,)).fetchone()
    if req is None:
        raise not_found("Talep")
    if req["requested_by"] != who.username and "admin" not in who.roles:
        raise forbidden("Yeniden denemeyi talebi açan kişi ya da platform yöneticisi başlatır.")
    if req["status"] != "failed":
        raise conflict("Yalnız başarısız talep yeniden denenir.")
    job = conn.execute("SELECT * FROM orc.job WHERE request_id = %s AND status IN ('failed', 'expired') "
                       "ORDER BY phase_index LIMIT 1", (rid,)).fetchone()
    if job is None:
        raise conflict("Yeniden denenecek aşama yok.")
    conn.execute("UPDATE orc.job SET id = %s, status = 'ready', ready_at = now(), error_code = NULL, error_message = NULL, "
                 "finished_at = NULL, envelope = NULL WHERE id = %s", (uuid.uuid4(), job["id"]))
    conn.execute("UPDATE orc.change_request SET status = 'applying', finished_at = NULL, error = NULL WHERE id = %s", (rid,))
    if req["kind"] == "create":
        conn.execute("UPDATE orc.subscription SET status = 'applying', updated_at = now() WHERE id = %s",
                     (req["subscription_id"],))
    audit.record(conn, who.username, "request_retried", "request", rid,
                 f"T-{rid}: {job['phase_index'] + 1}. aşama yeniden deneniyor")


def jobs_view(conn: Any, rid: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT j.phase_index, j.side, j.step, j.status, j.error_code, j.error_message, j.ready_at, "
                        "j.claimed_at, j.finished_at, j.attempts, i.app FROM orc.job j JOIN orc.agent a ON a.id = j.agent_id "
                        "JOIN orc.app_instance i ON i.id = a.instance_id WHERE j.request_id = %s ORDER BY j.phase_index",
                        (rid,)).fetchall()
    for r in rows:
        r["error_label"] = ERROR_LABELS.get(r["error_code"] or "", None)
    return rows
