"""Ajan kaydı ve kimliği. Belirteç bir kez gösterilir; veritabanında yalnız SHA-256 özeti (ADR-0002).

Belirteç süreli ve kendiliğinden yenilenir (ADR-0012): süresinin son üçte birinde ajan yeni belirteç ister; yeni belirteç
ajan onu ilk kullandığında asıl belirteç olur, o ana kadar eskisi geçerlidir (yenileme yarıda kalırsa ajan kilitlenmez).
Süresi dolan belirteç reddedilir; ajan panelden yeniden kaydedilir.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import audit
from ..core import clientcert
from ..core.approvals import Actor
from . import catalog, governance
from .errors import forbidden, invalid, not_found

log = logging.getLogger("esm_orchestrator")

TOKEN_PREFIX = "esmag_"  # noqa: S105 - önek, sır değil


def _h(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def register(conn: Any, who: Actor, app: str, env: str, name: str = "") -> dict[str, Any]:
    """Uygulama örneğine ajan kaydeder; varsa eski ajan iptal edilir. Belirteç yalnız bu yanıtta görünür."""
    if "admin" not in who.roles and app not in who.owns:
        raise forbidden("Ajanı platform yöneticisi ya da uygulamanın sahibi kaydeder.")
    inst = catalog.find_instance(conn, app, env)
    if inst is None:
        raise not_found("Uygulama örneği (önce veritabanı bilgisini girin)")
    if name and not 1 <= len(name) <= 80:
        raise invalid("Ajan adı 1–80 karakter olmalı.")
    old = conn.execute("UPDATE orc.agent SET status = 'revoked', revoked_at = now() WHERE instance_id = %s "
                       "AND status <> 'revoked' RETURNING id", (inst["id"],)).fetchall()
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    agent_id = uuid.uuid4()
    days = lifetime_days(conn)
    conn.execute("INSERT INTO orc.agent (id, instance_id, name, token_hash, token_hint, created_by, token_issued_at, "
                 "token_expires_at) VALUES (%s, %s, %s, %s, %s, %s, now(), now() + make_interval(days => %s))",
                 (agent_id, inst["id"], name or f"{app}-{env}", _h(token), token[-4:], who.username, days))
    audit.record(conn, who.username, "agent_registered", "agent", str(agent_id),
                 f"{app} · {env} için ajan kaydedildi" + (" (önceki ajan iptal edildi)" if old else ""),
                 {"instance_id": inst["id"], "revoked": [str(r["id"]) for r in old]})
    return {"agent_id": str(agent_id), "token": token, "instance_id": inst["id"], "app": app, "env": env,
            "adapter": inst["adapter"]}


def revoke(conn: Any, who: Actor, agent_id: str) -> None:
    row = conn.execute("SELECT a.*, i.app, i.env FROM orc.agent a JOIN orc.app_instance i ON i.id = a.instance_id "
                       "WHERE a.id = %s", (agent_id,)).fetchone()
    if row is None:
        raise not_found("Ajan")
    if "admin" not in who.roles and row["app"] not in who.owns:
        raise forbidden()
    conn.execute("UPDATE orc.agent SET status = 'revoked', revoked_at = now() WHERE id = %s", (agent_id,))
    audit.record(conn, who.username, "agent_revoked", "agent", agent_id, f"{row['app']} · {row['env']} ajanı iptal edildi")


def lifetime_days(conn: Any) -> int:
    return int(governance.current(conn, "agent_token")["lifetime_days"])


_AGENT = ("SELECT a.*, i.app, i.env, i.id AS instance_id, ap.adapter FROM orc.agent a "
          "JOIN orc.app_instance i ON i.id = a.instance_id JOIN orc.app ap ON ap.key = i.app ")


def authenticate(conn: Any, token: str | None) -> dict[str, Any] | None:
    """Belirteci doğrular. Yenilemede verilen yeni belirteç ilk kullanıldığında asıl belirteç olur (eskisi o anda
    geçersizleşir). Süresi dolmuş belirteçte satır döner; çağıran ``expired`` ile reddeder."""
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        return None
    digest = _h(token)
    row = conn.execute(_AGENT + "WHERE (a.token_hash = %(h)s OR a.next_token_hash = %(h)s) AND a.status <> 'revoked'",
                       {"h": digest}).fetchone()
    if row is None or row["token_hash"] == digest:
        return row
    # Eşzamanlı iki istek aynı yeni belirteçle gelirse yalnız biri terfi ettirir; öteki terfi etmiş satırı okur.
    promoted = conn.execute(
        "UPDATE orc.agent SET token_hash = next_token_hash, token_hint = %s, token_issued_at = next_token_issued_at, "
        "token_expires_at = next_token_issued_at + make_interval(days => %s), next_token_hash = NULL, "
        "next_token_issued_at = NULL, token_rotations = token_rotations + 1 WHERE id = %s AND next_token_hash = %s",
        (token[-4:], lifetime_days(conn), row["id"], digest)).rowcount
    row = conn.execute(_AGENT + "WHERE a.id = %s AND a.token_hash = %s AND a.status <> 'revoked'",
                       (row["id"], digest)).fetchone()
    if not promoted or row is None:
        return row
    audit.record(conn, f"ajan:{row['app']}-{row['env']}", "agent_token_rotated", "agent", str(row["id"]),
                 f"{row['app']} · {row['env']} ajanının belirteci yenilendi (eski belirteç geçersiz)",
                 {"expires_at": row["token_expires_at"].isoformat(), "rotations": row["token_rotations"]})
    return row


def expired(agent: dict[str, Any], now: datetime | None = None) -> bool:
    return (now or datetime.now(UTC)) >= agent["token_expires_at"]


def token_status(agent: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Ajana ve panele: bitiş zamanı ve yenileme zamanı geldi mi (ömrün son üçte biri)."""
    now = now or datetime.now(UTC)
    issued, expires = agent["token_issued_at"], agent["token_expires_at"]
    renew_at = issued + (expires - issued) * 2 / 3
    return {"expires_at": expires.isoformat(), "renew": now >= renew_at,
            "days_left": max(0, (expires - now) // timedelta(days=1))}


def issue_next_token(conn: Any, agent: dict[str, Any]) -> dict[str, Any]:
    """Yenileme: yeni belirteç yalnız bu yanıtta görünür; ajan onu kalıcı olarak kaydedip kullandığında asıl belirteç olur.
    Tekrar çağrılırsa (ajan yanıtı kaydedemediyse) bekleyen belirteç yenisiyle değişir."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    replaced = agent["next_token_hash"] is not None
    conn.execute("UPDATE orc.agent SET next_token_hash = %s, next_token_issued_at = now() WHERE id = %s",
                 (_h(token), agent["id"]))
    audit.record(conn, f"ajan:{agent['app']}-{agent['env']}", "agent_token_requested", "agent", str(agent["id"]),
                 f"{agent['app']} · {agent['env']} ajanı yeni belirteç istedi"
                 + (" (kullanılmamış önceki istek geçersiz)" if replaced else ""), {"replaced_unused": replaced})
    return {"token": token, "lifetime_days": lifetime_days(conn)}


def key_rollout(conn: Any, current: str | None, nxt: str | None, retired: tuple[str, ...] | list[str]) -> dict[str, Any]:
    """İmza anahtarı yenilemesinin ilerleyişi (ADR-0013): bağlı her ajan hangi anahtarlara güveniyor (ajan her merhabada
    bildirir). Aşamalar: steady (yenileme yok) · announcing (sıradaki anahtar duyuruldu; herkes alınca değiştirilir) ·
    retiring (anahtar değişti; eski anahtar ajanlardan düşürülüyor)."""
    rows = conn.execute(
        "SELECT a.id, a.name, a.status, a.last_seen_at, a.capabilities, i.app, i.env FROM orc.agent a "
        "JOIN orc.app_instance i ON i.id = a.instance_id WHERE a.status <> 'revoked' ORDER BY i.app, i.env").fetchall()
    items = []
    for r in rows:
        reported = (r["capabilities"] or {}).get("trusted_keys")
        trusted = set(reported) if isinstance(reported, list) else set()
        items.append({"id": str(r["id"]), "name": r["name"], "app": r["app"], "env": r["env"], "status": r["status"],
                      "last_seen_at": r["last_seen_at"], "reports": isinstance(reported, list),
                      "trusts_current": current in trusted, "trusts_next": bool(nxt) and nxt in trusted,
                      "still_trusts_retired": sorted(trusted & set(retired))})
    active = [i for i in items if i["status"] == "active"]
    if nxt:
        stage, waiting = "announcing", [i for i in active if not i["trusts_next"]]
    elif retired:
        stage, waiting = "retiring", [i for i in active if i["still_trusts_retired"] or not i["reports"]]
    else:
        stage, waiting = "steady", []
    return {"stage": stage, "current": current, "next": nxt, "retired": sorted(retired), "agents": items,
            "active": len(active), "waiting": len(waiting), "ready": stage != "steady" and not waiting}


def hello(conn: Any, agent: dict[str, Any], version: str, capabilities: dict[str, Any]) -> None:
    first = agent["status"] == "pending"
    conn.execute("UPDATE orc.agent SET status = 'active', version = %s, capabilities = %s, last_seen_at = now() "
                 "WHERE id = %s", (version[:40], json.dumps(capabilities)[:4000], agent["id"]))
    if first:
        audit.record(conn, f"ajan:{agent['app']}-{agent['env']}", "agent_connected", "agent", str(agent["id"]),
                     f"{agent['app']} · {agent['env']} ajanı ilk kez bağlandı (sürüm {version[:40]})",
                     {"capabilities": capabilities})


def note_certificate(conn: Any, agent: dict[str, Any], verdict: Any, *, rejected: bool = False) -> None:
    """Son görülen istemci sertifikası durumu (ADR-0021). Yalnız değişince yazılır ve denetim izine düşer (her istekte
    yazmaz); ret, durum aynı kalsa da bir saatte bir tazelenir."""
    changed = (agent.get("client_cert_status"), agent.get("client_cert_cn")) != (verdict.status, verdict.cn)
    seen = agent.get("client_cert_seen_at")
    if not changed and seen is not None and datetime.now(UTC) - seen < timedelta(hours=1):
        return
    conn.execute("UPDATE orc.agent SET client_cert_status = %s, client_cert_cn = %s, client_cert_seen_at = now() "
                 "WHERE id = %s", (verdict.status, (verdict.cn or "")[:200] or None, agent["id"]))
    if changed or rejected:
        who = f"ajan:{agent['app']}-{agent['env']}"
        label = clientcert.STATUS_LABELS[verdict.status] + (f" ({verdict.cn})" if verdict.cn else "")
        if rejected:
            log.warning("ajan isteği reddedildi: %s · %s, sertifika durumu %s", agent["app"], agent["env"], verdict.status)
        if changed:
            audit.record(conn, who, "agent_certificate_rejected" if rejected else "agent_certificate_changed", "agent",
                         str(agent["id"]), f"{agent['app']} · {agent['env']} ajanı: {label}"
                         + (" — istek reddedildi" if rejected else ""),
                         {"status": verdict.status, "cn": verdict.cn, "rejected": rejected})


def touch(conn: Any, agent: dict[str, Any]) -> None:
    conn.execute("UPDATE orc.agent SET last_seen_at = now() WHERE id = %s", (agent["id"],))


def list_agents(conn: Any) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT a.id, a.name, a.status, a.version, a.last_seen_at, a.created_at, a.created_by, a.token_hint, i.app, i.env, "
        "a.capabilities, a.token_issued_at, a.token_expires_at, a.token_rotations, a.client_cert_status, "
        "a.client_cert_cn, a.client_cert_seen_at, "
        "greatest(0, floor(extract(epoch FROM a.token_expires_at - now()) / 86400))::int AS token_days_left "
        "FROM orc.agent a JOIN orc.app_instance i ON i.id = a.instance_id "
        "WHERE a.status <> 'revoked' ORDER BY i.app, i.env").fetchall()
