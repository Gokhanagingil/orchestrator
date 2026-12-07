"""Ajanın kendi veritabanındaki durumu okuma (yinelenebilirlik ve yerel değişmezler için). Yalnız katalog sorguları."""
from __future__ import annotations

from typing import Any

from esm_orchestrator.core import names


def _opts(arr: list[str] | None) -> dict[str, str]:
    return dict(o.split("=", 1) for o in (arr or []))


def server(conn: Any, name: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT srvoptions, obj_description(oid, 'pg_foreign_server') AS note FROM pg_foreign_server "
                       "WHERE srvname = %s", (name,)).fetchone()
    if row is None:
        return None
    return {"options": _opts(row["srvoptions"]), "managed": (row["note"] or "").startswith(names.MANAGED_MARK)}


def user_mapping(conn: Any, server_name: str, role: str) -> dict[str, str] | None:
    row = conn.execute("SELECT umoptions FROM pg_user_mappings WHERE srvname = %s AND usename = %s",
                       (server_name, role)).fetchone()
    return None if row is None else _opts(row["umoptions"])


def schema(conn: Any, name: str) -> dict[str, Any]:
    row = conn.execute("SELECT obj_description(oid, 'pg_namespace') AS note FROM pg_namespace WHERE nspname = %s",
                       (name,)).fetchone()
    return {"exists": row is not None, "managed": bool(row) and (row["note"] or "").startswith(names.MANAGED_MARK)}


def relation(conn: Any, schema_name: str, name: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT c.oid, c.relkind, s.srvname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_foreign_table ft ON ft.ftrelid = c.oid LEFT JOIN pg_foreign_server s ON s.oid = ft.ftserver "
        "WHERE n.nspname = %s AND c.relname = %s", (schema_name, name)).fetchone()
    if row is None:
        return None
    cols = {r["attname"]: r["type"] for r in conn.execute(
        "SELECT attname, format_type(atttypid, atttypmod) AS type FROM pg_attribute WHERE attrelid = %s AND attnum > 0 "
        "AND NOT attisdropped ORDER BY attnum", (row["oid"],))}
    return {"relkind": row["relkind"], "server": row["srvname"], "columns": cols}


def role(conn: Any, name: str) -> dict[str, Any]:
    row = conn.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication, rolcanlogin, "
                       "shobj_description(oid, 'pg_authid') AS note FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    if row is None:
        return {"exists": False}
    privileged = any(row[k] for k in ("rolsuper", "rolcreaterole", "rolcreatedb", "rolbypassrls", "rolreplication"))
    return {"exists": True, "privileged": privileged, "login": row["rolcanlogin"],
            "managed": (row["note"] or "").startswith(names.MANAGED_MARK)}


def observes(conn: Any, role: str) -> bool:
    """Ajan rolün yetkilerini SET ROLE olmadan kullanabiliyor mu (oturum zamanlarını görmek için yeterli; ADR-0020)."""
    row = conn.execute("SELECT pg_has_role(%s, 'USAGE') AS u", (role,)).fetchone()
    return bool(row["u"])


def is_member(conn: Any, member: str, group: str) -> bool:
    row = conn.execute("SELECT pg_has_role(%s, %s, 'MEMBER') AS m", (member, group)).fetchone()
    return bool(row["m"])
