"""Katalog anlık görüntüsü: yalnız şema meta verisi (görünüm/sütun adları, tipler, açıklamalar, yetkiler). İş verisi,
parola ve kullanıcı eşlemesi seçenekleri gönderilmez (CLAUDE.md kural 8)."""
from __future__ import annotations

import fnmatch
import time
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg import sql

from esm_orchestrator.core import names, sqlgen

from .config import AgentConfig
from .errors import classify


def _columns(conn: Any, oid: int) -> list[dict[str, Any]]:
    return [{"name": r["attname"], "type": r["type"], "description": r["note"] or "", "position": r["attnum"]}
            for r in conn.execute(
                "SELECT attname, format_type(atttypid, atttypmod) AS type, col_description(attrelid, attnum) AS note, "
                "attnum FROM pg_attribute WHERE attrelid = %s AND attnum > 0 AND NOT attisdropped ORDER BY attnum", (oid,))]


def _shares(cfg: AgentConfig, conn: Any) -> list[dict[str, Any]]:
    out = []
    for ns in conn.execute("SELECT oid, nspname FROM pg_namespace WHERE nspname !~ '^pg_' ORDER BY nspname").fetchall():
        schema = ns["nspname"]
        if names.share_version(schema) is None or not any(fnmatch.fnmatchcase(schema, p) for p in cfg.producer.share_schemas):
            continue
        objects = []
        for rel in conn.execute("SELECT oid, relname, relkind, obj_description(oid, 'pg_class') AS note FROM pg_class "
                                "WHERE relnamespace = %s AND relkind IN ('v', 'r', 'm', 'p', 'f') ORDER BY relname",
                                (ns["oid"],)):
            kind = {"v": "view", "m": "materialized_view"}.get(rel["relkind"], "table")
            objects.append({"name": rel["relname"], "kind": kind, "description": rel["note"] or "",
                            "columns": _columns(conn, rel["oid"])})
        out.append({"schema": schema, "objects": objects})
    return out


def _share_roles(cfg: AgentConfig, conn: Any) -> list[dict[str, Any]]:
    roles = []
    for r in conn.execute("SELECT rolname, rolcanlogin, rolconnlimit, shobj_description(oid, 'pg_authid') AS note "
                          "FROM pg_roles WHERE starts_with(rolname, %s) ORDER BY rolname", (cfg.producer.role_prefix,)):
        grants: dict[str, dict[str, list[str]]] = {}
        for g in conn.execute("SELECT table_schema, table_name, column_name FROM information_schema.column_privileges "
                              "WHERE grantee = %s AND privilege_type = 'SELECT' ORDER BY 1, 2, 3", (r["rolname"],)):
            grants.setdefault(g["table_schema"], {}).setdefault(g["table_name"], []).append(g["column_name"])
        roles.append({"name": r["rolname"], "login": r["rolcanlogin"], "connection_limit": r["rolconnlimit"],
                      "managed": (r["note"] or "").startswith(names.MANAGED_MARK), "grants": grants})
    return roles


def _fdw(conn: Any) -> dict[str, Any]:
    installed = conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'postgres_fdw'").fetchone() is not None
    servers = [{"name": s["srvname"], "options": dict(o.split("=", 1) for o in (s["srvoptions"] or [])
                                                      if o.split("=", 1)[0] in ("host", "port", "dbname", "sslmode")),
                "managed": (s["note"] or "").startswith(names.MANAGED_MARK)}
               for s in conn.execute("SELECT srvname, srvoptions, obj_description(oid, 'pg_foreign_server') AS note "
                                     "FROM pg_foreign_server ORDER BY srvname")]
    mappings = [{"server": m["srvname"], "role": m["usename"]} for m in conn.execute(
        "SELECT srvname, usename FROM pg_user_mappings ORDER BY 1, 2")]
    tables = []
    for t in conn.execute("SELECT c.oid, n.nspname, c.relname, s.srvname FROM pg_foreign_table ft "
                          "JOIN pg_class c ON c.oid = ft.ftrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                          "JOIN pg_foreign_server s ON s.oid = ft.ftserver ORDER BY 2, 3").fetchall():
        tables.append({"schema": t["nspname"], "name": t["relname"], "server": t["srvname"],
                       "columns": [{"name": c["name"], "type": c["type"]} for c in _columns(conn, t["oid"])]})
    managed = [r["nspname"] for r in conn.execute(
        "SELECT nspname FROM pg_namespace WHERE starts_with(coalesce(obj_description(oid, 'pg_namespace'), ''), %s) "
        "ORDER BY 1", (names.MANAGED_MARK,))]
    return {"installed": installed, "servers": servers, "mappings": mappings, "foreign_tables": tables,
            "managed_schemas": managed}


def health(cfg: AgentConfig, conn: Any, fdw: dict[str, Any]) -> list[dict[str, Any]]:
    """Yönetilen her yabancı sunucu için yoklama: okuyucu rolle ilk yabancı tablodan ``SELECT 1 … LIMIT 1``. Yalnız
    başarı, süre ve hata sınıfı gönderilir; okunan satır gönderilmez (CLAUDE.md kural 8)."""
    managed_servers = {s["name"] for s in fdw.get("servers") or [] if s.get("managed")}
    managed_schemas = set(fdw.get("managed_schemas") or [])
    out = []
    for server in sorted(managed_servers):
        tables = [t for t in fdw.get("foreign_tables") or [] if t["server"] == server and t["schema"] in managed_schemas]
        role = next((m["role"] for m in fdw.get("mappings") or [] if m["server"] == server
                     and m["role"] in cfg.reader_roles), None)
        if not tables or role is None:
            continue
        schema = tables[0]["schema"]
        started = time.monotonic()
        item: dict[str, Any] = {"server": server, "schema": schema}
        try:
            with conn.transaction():
                conn.execute(sqlgen.probe_tag())          # üreticideki kullanım ölçümü yoklamayı saymaz (ADR-0020)
                conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                conn.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(schema, tables[0]["name"])))
            item.update(ok=True, latency_ms=int((time.monotonic() - started) * 1000))
        except psycopg.Error as exc:
            code, message = classify(exc)
            item.update(ok=False, error_code=code, message=message[:300])
        finally:
            conn.execute("RESET ROLE")
        out.append(item)
    return out


def take(cfg: AgentConfig, conn: Any) -> dict[str, Any]:
    me = conn.execute("SELECT current_user AS name, rolsuper, rolcreaterole, rolbypassrls FROM pg_roles "
                      "WHERE rolname = current_user").fetchone()
    snap: dict[str, Any] = {
        "v": 1, "taken_at": datetime.now(UTC).isoformat(),
        "server_version": conn.execute("SHOW server_version").fetchone()["server_version"],
        "database": conn.execute("SELECT current_database() AS d").fetchone()["d"],
        "agent_role": {"name": me["name"], "superuser": me["rolsuper"], "createrole": me["rolcreaterole"],
                       "bypassrls": me["rolbypassrls"]},
    }
    if cfg.consumer_enabled:
        snap["fdw"] = _fdw(conn)
        snap["health"] = health(cfg, conn, snap["fdw"])
    if cfg.producer.enabled:
        snap["shares"] = _shares(cfg, conn) if cfg.producer.adapter == "generic" or cfg.producer.share_schemas else []
        if cfg.producer.adapter == "generic":
            snap["share_roles"] = _share_roles(cfg, conn)
    return snap
