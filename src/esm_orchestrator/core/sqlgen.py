"""İşlemden SQL üretimi (ajan çalıştırır, orkestratör önizleme olarak gösterir; ADR-0002).

Tek kaynak: panelde görünen SQL ile ajanın çalıştırdığı SQL aynı işlevden çıkar. Tanımlayıcılar ``sql.Identifier``,
değerler ``sql.Literal`` ile girer; tip adları ``ops`` modülündeki izin listesinden geçmiştir. ``current`` verilirse
(ajanın okuduğu yerel durum) var olan nesne için ALTER üretilir; verilmezse CREATE (önizleme).
"""
from __future__ import annotations

from typing import Any

from psycopg import sql

from . import names

SECRET_PLACEHOLDER = "••••••"  # noqa: S105 - yer tutucu, sır değil


def _opts(pairs: list[tuple[str, str]]) -> sql.Composed:
    return sql.SQL(", ").join(sql.SQL("{} {}").format(sql.SQL(k), sql.Literal(v)) for k, v in pairs)


def server_options(op: dict[str, Any]) -> list[tuple[str, str]]:
    return [("host", op["host"]), ("port", str(op["port"])), ("dbname", op["dbname"]), ("sslmode", op["sslmode"]),
            ("fetch_size", str(op["fetch_size"])), ("connect_timeout", str(op["connect_timeout_s"])),
            ("options", f"-c statement_timeout={op['statement_timeout_ms']}"),
            ("application_name", f"esm-fdw-{op['server'][len(names.SERVER_PREFIX):]}")]


def fdw_server(op: dict[str, Any], current: dict[str, str] | None = None) -> list[sql.Composable]:
    want = server_options(op)
    if current is None:
        return [sql.SQL("CREATE SERVER {} FOREIGN DATA WRAPPER postgres_fdw OPTIONS ({})").format(
            sql.Identifier(op["server"]), _opts(want)),
                sql.SQL("COMMENT ON SERVER {} IS {}").format(sql.Identifier(op["server"]), sql.Literal(names.MANAGED_MARK))]
    changes = []
    for key, value in want:
        if key not in current:
            changes.append(sql.SQL("ADD {} {}").format(sql.SQL(key), sql.Literal(value)))
        elif current[key] != value:
            changes.append(sql.SQL("SET {} {}").format(sql.SQL(key), sql.Literal(value)))
    if not changes:
        return []
    return [sql.SQL("ALTER SERVER {} OPTIONS ({})").format(sql.Identifier(op["server"]), sql.SQL(", ").join(changes))]


def fdw_credential(op: dict[str, Any], password: str | None = None, current: dict[str, str] | None = None
                   ) -> list[sql.Composable]:
    """Kullanıcı eşlemesi. SCRAM: ``password`` ajanın ürettiği parola (önizlemede yer tutucu). Sertifika: dosya yolları."""
    if op["method"] == "scram":
        want = [("user", op["remote_user"]), ("password", password if password is not None else SECRET_PLACEHOLDER)]
    else:
        want = [("user", op["remote_user"]), ("sslcert", op["sslcert"]), ("sslkey", op["sslkey"]),
                ("password_required", "false")]
    target = sql.SQL("FOR {} SERVER {}").format(sql.Identifier(op["local_role"]), sql.Identifier(op["server"]))
    create = sql.SQL("CREATE USER MAPPING {} OPTIONS ({})").format(target, _opts(want))
    if current is None:
        return [create]
    # Var olan eşleme aynı işlemde kaldırılıp yeniden açılır (atomik; açık FDW bağlantıları sürer). Seçenekleri okuyup
    # fark uygulamak mümkün değil: eşlemenin seçeneklerini (parola) sunucu sahibi ajan bile göremez — doğru olan da bu.
    return [sql.SQL("DROP USER MAPPING {}").format(target), create]


def managed_schema(op: dict[str, Any]) -> list[sql.Composable]:
    note = f"{names.MANAGED_MARK} — {op['label']}"
    return [sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(op["schema"])),
            sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(op["schema"]), sql.Literal(note))]


def foreign_table(op: dict[str, Any], current: dict[str, str] | None = None) -> list[sql.Composable]:
    """Yabancı tablo; var olanda sütunlar ALTER ile eşitlenir (bağımlı görünümler korunur)."""
    table = sql.Identifier(op["schema"], op["name"])
    if current is None:
        cols = sql.SQL(", ").join(sql.SQL("{} {}").format(sql.Identifier(c["name"]), sql.SQL(c["type"]))
                                  for c in op["columns"])
        return [sql.SQL("CREATE FOREIGN TABLE {} ({}) SERVER {} OPTIONS (schema_name {}, table_name {})").format(
            table, cols, sql.Identifier(op["server"]), sql.Literal(op["remote_schema"]), sql.Literal(op["remote_name"]))]
    out: list[sql.Composable] = []
    want = {c["name"]: c["type"] for c in op["columns"]}
    for name, typ in want.items():
        if name not in current:
            out.append(sql.SQL("ALTER FOREIGN TABLE {} ADD COLUMN {} {}").format(table, sql.Identifier(name), sql.SQL(typ)))
        elif current[name] != typ:
            out.append(sql.SQL("ALTER FOREIGN TABLE {} ALTER COLUMN {} TYPE {}").format(
                table, sql.Identifier(name), sql.SQL(typ)))
    for name in current:
        if name not in want:
            out.append(sql.SQL("ALTER FOREIGN TABLE {} DROP COLUMN {}").format(table, sql.Identifier(name)))
    return out


def drop_foreign_table(op: dict[str, Any]) -> list[sql.Composable]:
    return [sql.SQL("DROP FOREIGN TABLE IF EXISTS {}").format(sql.Identifier(op["schema"], op["name"]))]


def grant_select(op: dict[str, Any]) -> list[sql.Composable]:
    roles = sql.SQL(", ").join(sql.Identifier(r) for r in op["roles"])
    return [sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(op["schema"]), roles),
            sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(op["schema"], op["table"]), roles)]


def drop_server(op: dict[str, Any]) -> list[sql.Composable]:
    """Kullanıcı eşlemesi ve sunucu kaldırılır; CASCADE yok: sunucuya bağlı yabancı tablo kaldıysa işlem durur (tüketicinin
    kendi görünümleri sessizce silinmez)."""
    return [sql.SQL("DROP USER MAPPING IF EXISTS FOR {} SERVER {}").format(
                sql.Identifier(op["local_role"]), sql.Identifier(op["server"])),
            sql.SQL("DROP SERVER IF EXISTS {}").format(sql.Identifier(op["server"]))]


def probe(op: dict[str, Any]) -> list[sql.Composable]:
    return [sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(op["role"])),
            sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(op["schema"], op["table"]))]


def probe_tag() -> sql.Composable:
    """Yoklamanın üreticideki FDW oturumuna ad verir (PostgreSQL 15+; eskisinde etkisiz yer tutucu). Üreticideki kullanım
    ölçümü bu oturumu okuma saymaz (ADR-0020). Bağlantı açılmadan önce, aynı işlem içinde çalışmalı."""
    return sql.SQL("SELECT set_config('postgres_fdw.application_name', {}, true)").format(
        sql.Literal(names.PROBE_APPLICATION))


def share_role(op: dict[str, Any], exists: bool = False) -> list[sql.Composable]:
    """Tüketici giriş rolü. Var olan rolde ayrıcalık öznitelikleri yazılmaz: PostgreSQL 16 süper kullanıcı olmayan ajana
    ``ALTER ROLE … NOSUPERUSER`` bile yazdırmaz; rolün ayrıcalıksız olduğunu ajanın yerel kuralı önceden denetler."""
    base = "LOGIN NOINHERIT CONNECTION LIMIT {}" if exists else (
        "LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT {}")
    attrs = sql.SQL(base).format(sql.Literal(op["connection_limit"]))
    if op["method"] == "scram":
        password = sql.SQL(" PASSWORD {}").format(sql.Literal(op["verifier"]))
    elif op["method"] == "cert":
        password = sql.SQL(" PASSWORD NULL")
    else:                                    # keep: yalnız bağlantı sınırı ve öznitelikler; parola değişmez
        password = sql.SQL("")
    verb = "ALTER ROLE" if exists else "CREATE ROLE"
    out: list[sql.Composable] = [sql.SQL(verb + " {} {}{}").format(sql.Identifier(op["role"]), attrs, password)]
    if not exists:     # ajanın açtığı rol işaretlenir; işaretsiz role ajan dokunmaz
        out.append(sql.SQL("COMMENT ON ROLE {} IS {}").format(sql.Identifier(op["role"]), sql.Literal(names.MANAGED_MARK)))
    return out


def share_role_observer(role: str, server_version: int) -> list[sql.Composable]:
    """Ajanı giriş rolüne üye yapar ki rolün oturumlarının zamanlarını ``pg_stat_activity``'de görebilsin (kullanım ölçümü,
    ADR-0020). Rolün yetkisi yalnız paylaşım görünümlerinde SELECT'tir; ajan bunları zaten verendir, yeni yetki kazanmaz.
    PostgreSQL 16+'da ``SET FALSE``: ajan rolün kimliğine bürünemez. Önceki sürümlerde üyelik ajan rolünün INHERIT
    özniteliğine bağlıdır."""
    if server_version >= 160000:
        return [sql.SQL("GRANT {} TO CURRENT_USER WITH INHERIT TRUE, SET FALSE").format(sql.Identifier(role))]
    return [sql.SQL("GRANT {} TO CURRENT_USER").format(sql.Identifier(role))]


def share_login_group(role: str, group: str) -> list[sql.Composable]:
    """Giriş rolünü pg_hba grubuna ekler (``hostssl … +esm_share_login …`` satırı bir kez yazılır)."""
    return [sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(role))]


def share_grant(op: dict[str, Any]) -> list[sql.Composable]:
    """İstenen durum: rolün şemadaki bütün okuma yetkileri kaldırılır, yalnız seçilen sütunlar verilir (tek işlemde)."""
    schema, role = sql.Identifier(op["schema"]), sql.Identifier(op["role"])
    out: list[sql.Composable] = [sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(schema, role),
                                 sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role)]
    for obj, cols in sorted(op["objects"].items()):
        out.append(sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(c) for c in cols), sql.Identifier(op["schema"], obj), role))
    return out


def share_disable(op: dict[str, Any]) -> list[sql.Composable]:
    role = sql.Identifier(op["role"])
    out: list[sql.Composable] = [sql.SQL("ALTER ROLE {} NOLOGIN").format(role)]
    for schema in op["schemas"]:
        out += [sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(sql.Identifier(schema), role),
                sql.SQL("REVOKE USAGE ON SCHEMA {} FROM {}").format(sql.Identifier(schema), role)]
    return out


_SQL_OPS = {"fdw_server": fdw_server, "fdw_credential": fdw_credential, "managed_schema": managed_schema,
            "foreign_table": foreign_table, "drop_foreign_table": drop_foreign_table, "grant_select": grant_select,
            "drop_server": drop_server, "probe": probe, "share_role": share_role, "share_grant": share_grant,
            "share_disable": share_disable}


def preview(op: dict[str, Any]) -> list[str]:
    """Panelde gösterilecek SQL (yeni kurulum varsayımıyla; sır yer tutucuyla). Evren işlemleri SQL değil araç çağrısıdır."""
    kind = op["op"]
    if kind == "fdw_credential" and op.get("stage") == "stage":
        return ["-- Yeni parola ajanda üretilir ve bekletilir; veritabanında değişiklik yok (yalnız doğrulayıcı gönderilir)"]
    if kind == "fdw_credential" and op.get("stage") == "commit":
        return [s.as_string(None) for s in fdw_credential(op, password=SECRET_PLACEHOLDER, current={})]
    if kind == "evren_consumer":
        return [f"-- Evren aracı: share-consumers dosyasında '{op['name']}' tüketicisi eklenir/güncellenir, "
                "ardından: evren share-consumers apply --file <dosya> --by esm-orchestrator"]
    if kind == "evren_consumer_remove":
        return [f"-- Evren aracı: '{op['name']}' tüketicisi dosyadan çıkarılır ve kapatılır (giriş kapanır)"]
    if kind == "share_role" and op["method"] == "scram":    # doğrulayıcı henüz yoksa da (onaydan önce) aynı görünüm
        return [s.as_string(None) for s in share_role(dict(op, verifier="SCRAM-SHA-256$…"))]
    return [s.as_string(None) for s in _SQL_OPS[kind](op)]
