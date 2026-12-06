"""Ajan kaydı ve kimliği. Belirteç bir kez gösterilir; veritabanında yalnız SHA-256 özeti (ADR-0002)."""
from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from typing import Any

from .. import audit
from ..core.approvals import Actor
from . import catalog
from .errors import forbidden, invalid, not_found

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
    conn.execute("INSERT INTO orc.agent (id, instance_id, name, token_hash, token_hint, created_by) "
                 "VALUES (%s, %s, %s, %s, %s, %s)",
                 (agent_id, inst["id"], name or f"{app}-{env}", _h(token), token[-4:], who.username))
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


def authenticate(conn: Any, token: str | None) -> dict[str, Any] | None:
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        return None
    return conn.execute(
        "SELECT a.*, i.app, i.env, i.id AS instance_id, ap.adapter FROM orc.agent a "
        "JOIN orc.app_instance i ON i.id = a.instance_id JOIN orc.app ap ON ap.key = i.app "
        "WHERE a.token_hash = %s AND a.status <> 'revoked'", (_h(token),)).fetchone()


def hello(conn: Any, agent: dict[str, Any], version: str, capabilities: dict[str, Any]) -> None:
    first = agent["status"] == "pending"
    conn.execute("UPDATE orc.agent SET status = 'active', version = %s, capabilities = %s, last_seen_at = now() "
                 "WHERE id = %s", (version[:40], json.dumps(capabilities)[:4000], agent["id"]))
    if first:
        audit.record(conn, f"ajan:{agent['app']}-{agent['env']}", "agent_connected", "agent", str(agent["id"]),
                     f"{agent['app']} · {agent['env']} ajanı ilk kez bağlandı (sürüm {version[:40]})",
                     {"capabilities": capabilities})


def touch(conn: Any, agent: dict[str, Any]) -> None:
    conn.execute("UPDATE orc.agent SET last_seen_at = now() WHERE id = %s", (agent["id"],))


def list_agents(conn: Any) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT a.id, a.name, a.status, a.version, a.last_seen_at, a.created_at, a.created_by, a.token_hint, i.app, i.env, "
        "a.capabilities FROM orc.agent a JOIN orc.app_instance i ON i.id = a.instance_id "
        "WHERE a.status <> 'revoked' ORDER BY i.app, i.env").fetchall()
