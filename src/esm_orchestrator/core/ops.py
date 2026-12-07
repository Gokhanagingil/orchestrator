"""Plan işlemlerinin sözlüğü (orkestratör ile ajan arasındaki ortak sözleşme; ADR-0002).

Orkestratör SQL göndermez: plan bu işlemlerden oluşur. Ajan her işlemi önce ``validate`` ile, sonra kendi yerel
değişmezleriyle denetler, SQL'i ``sqlgen`` ile üretir. Bilinmeyen işlem ya da alan reddedilir.
"""
from __future__ import annotations

import re
from typing import Any

from . import names, scram

CONSUMER = "consumer"
PRODUCER = "producer"

# Yabancı tablo sütun tipi SQL'e tanımlayıcı olarak değil tip adı olarak girer; yalnız bu yerleşik tipler kabul edilir.
_TYPE = re.compile(
    r"^(text|smallint|integer|bigint|boolean|date|uuid|jsonb|json|real|double precision|inet|cidr|interval|bytea|"
    r"timestamp with time zone|timestamp without time zone|time without time zone|time with time zone|"
    r"character varying(\([1-9][0-9]{0,4}\))?|varchar(\([1-9][0-9]{0,4}\))?|character(\([1-9][0-9]{0,4}\))?|"
    r"numeric(\([1-9][0-9]?(,[0-9]{1,2})?\))?)(\[\])?$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_PATH = re.compile(r"^/[A-Za-z0-9._/-]{1,250}$")
_TEXT = re.compile(r"^[^\x00-\x1f\x7f]{0,300}$")

SPEC: dict[str, dict[str, Any]] = {
    # --- tüketici
    "fdw_server": {"side": CONSUMER, "fields": {
        "server": "server", "host": "host", "port": "port", "dbname": "ident_any", "sslmode": "sslmode",
        "fetch_size": "int:10:100000", "statement_timeout_ms": "int:1000:600000", "connect_timeout_s": "int:1:120"}},
    "fdw_credential": {"side": CONSUMER, "fields": {
        "server": "server", "local_role": "role", "remote_user": "role", "method": "enum:scram,cert",
        "stage": "enum:apply,stage,commit", "sslcert?": "path", "sslkey?": "path"}},
    "managed_schema": {"side": CONSUMER, "fields": {"schema": "schema", "label": "text"}},
    "foreign_table": {"side": CONSUMER, "fields": {
        "schema": "schema", "name": "ident", "server": "server", "remote_schema": "ident", "remote_name": "ident",
        "columns": "columns"}},
    "drop_foreign_table": {"side": CONSUMER, "fields": {"schema": "schema", "name": "ident"}},
    "grant_select": {"side": CONSUMER, "fields": {"schema": "schema", "table": "ident", "roles": "roles"}},
    "drop_server": {"side": CONSUMER, "fields": {"server": "server", "local_role": "role"}},
    "probe": {"side": CONSUMER, "fields": {"schema": "schema", "table": "ident", "role": "role"}},
    # --- üretici (genel)
    "share_role": {"side": PRODUCER, "fields": {
        "role": "role", "connection_limit": "int:1:200", "method": "enum:scram,cert,keep", "verifier?": "verifier"}},
    "share_grant": {"side": PRODUCER, "fields": {"role": "role", "schema": "schema", "objects": "objects"}},
    "share_disable": {"side": PRODUCER, "fields": {"role": "role", "schemas": "schemas"}},
    # --- üretici (Evren bağdaştırıcısı: Evren'in kendi aracını sürer; ADR-0004 madde 4)
    "evren_consumer": {"side": PRODUCER, "fields": {
        "name": "app", "description": "text", "classes?": "idents", "customers?": "customers", "retired?": "bool",
        "provider?": "bool", "connection_limit": "int:1:200", "verifier?": "verifier", "schema?": "schema"}},
    "evren_consumer_remove": {"side": PRODUCER, "fields": {"name": "app"}},
}

LABELS = {
    "fdw_server": "Yabancı sunucu tanımı",
    "fdw_credential": "Bağlantı kimlik bilgisi",
    "managed_schema": "Yerel şema",
    "foreign_table": "Yabancı tablo",
    "drop_foreign_table": "Yabancı tabloyu kaldır",
    "grant_select": "Okuma yetkisi",
    "drop_server": "Yabancı sunucuyu kaldır",
    "probe": "Bağlantı yoklaması",
    "share_role": "Tüketici giriş rolü",
    "share_grant": "Sütun düzeyinde okuma yetkisi",
    "share_disable": "Tüketiciyi kapat",
    "evren_consumer": "Evren tüketici kaydı",
    "evren_consumer_remove": "Evren tüketici kaydını kapat",
}


def _check(kind: str, value: Any) -> str | None:  # noqa: PLR0911, PLR0912 - tek yerde, okunur kalsın
    if kind == "ident":
        return None if names.is_ident(value) else "geçersiz ad (küçük harf, rakam, alt çizgi; en çok 63)"
    if kind == "ident_any":
        return None if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,62}", value) else "geçersiz ad"
    if kind == "schema":
        if not names.is_ident(value):
            return "geçersiz şema adı"
        return "ayrılmış şema" if value in names.RESERVED_SCHEMAS else None
    if kind == "role":
        if not names.is_ident(value):
            return "geçersiz rol adı"
        return "ayrılmış rol" if value in names.RESERVED_ROLES else None
    if kind == "roles":
        if not isinstance(value, list) or not 1 <= len(value) <= 10:
            return "1–10 rol olmalı"
        return next((f"{r}: geçersiz rol" for r in value if _check("role", r)), None)
    if kind == "server":
        ok = names.is_ident(value) and value.startswith(names.SERVER_PREFIX)
        return None if ok else f"yabancı sunucu adı {names.SERVER_PREFIX} ile başlamalı"
    if kind == "app":
        return None if names.is_app_key(value) else "geçersiz uygulama anahtarı"
    if kind == "host":
        return None if isinstance(value, str) and _HOST.match(value) else "geçersiz sunucu adresi"
    if kind == "port":
        return None if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535 else "geçersiz port"
    if kind == "sslmode":
        return None if value in ("disable", "require", "verify-ca", "verify-full") else "geçersiz sslmode"
    if kind == "path":
        return None if isinstance(value, str) and _PATH.match(value) and ".." not in value else "geçersiz dosya yolu"
    if kind == "text":
        return None if isinstance(value, str) and _TEXT.match(value) else "geçersiz metin"
    if kind == "bool":
        return None if isinstance(value, bool) else "true ya da false olmalı"
    if kind == "verifier":
        return None if scram.is_verifier(value) else "geçersiz SCRAM doğrulayıcısı"
    if kind == "idents":
        ok = isinstance(value, list) and 0 < len(value) <= 50 and all(names.is_ident(v) for v in value)
        return None if ok else "ad listesi geçersiz"
    if kind == "customers":
        ok = value in ("all", "none") or (isinstance(value, list) and 0 < len(value) <= 500
                                           and all(isinstance(v, str) and _TEXT.match(v) and v for v in value))
        return None if ok else "müşteri kapsamı geçersiz"
    if kind == "schemas":
        ok = isinstance(value, list) and 0 < len(value) <= 20 and all(not _check("schema", v) for v in value)
        return None if ok else "şema listesi geçersiz"
    if kind == "columns":
        if not isinstance(value, list) or not 1 <= len(value) <= 400:
            return "1–400 sütun olmalı"
        seen = set()
        for col in value:
            if not isinstance(col, dict) or set(col) != {"name", "type"}:
                return "sütun {name, type} olmalı"
            if not names.is_ident(col["name"]) or col["name"] in seen:
                return f"{col.get('name')}: geçersiz ya da tekrar eden sütun adı"
            if not isinstance(col["type"], str) or not _TYPE.match(col["type"]):
                return f"{col['name']}: desteklenmeyen tip ({col['type']})"
            seen.add(col["name"])
        return None
    if kind == "objects":
        if not isinstance(value, dict) or not 1 <= len(value) <= 100:
            return "1–100 görünüm olmalı"
        for obj, cols in value.items():
            if not names.is_ident(obj):
                return f"{obj}: geçersiz görünüm adı"
            if not isinstance(cols, list) or not cols or not all(names.is_ident(c) for c in cols):
                return f"{obj}: sütun listesi geçersiz"
        return None
    if kind.startswith("int:"):
        _, lo, hi = kind.split(":")
        ok = isinstance(value, int) and not isinstance(value, bool) and int(lo) <= value <= int(hi)
        return None if ok else f"{lo}–{hi} arasında tam sayı olmalı"
    if kind.startswith("enum:"):
        return None if value in kind[5:].split(",") else f"şunlardan biri olmalı: {kind[5:]}"
    return "bilinmeyen alan türü"


def validate(op: Any) -> list[str]:
    """Bir işlemi sözlüğe göre denetler; hata iletileri Türkçe. Boş liste: geçerli."""
    if not isinstance(op, dict) or not isinstance(op.get("op"), str):
        return ["işlem bir sözlük olmalı ve 'op' alanı taşımalı"]
    spec = SPEC.get(op["op"])
    if spec is None:
        return [f"bilinmeyen işlem: {op['op']}"]
    errs: list[str] = []
    allowed = {k.rstrip("?") for k in spec["fields"]} | {"op"}
    extra = sorted(set(op) - allowed)
    if extra:
        errs.append(f"{op['op']}: bilinmeyen alan: {', '.join(extra)}")
    for key, kind in spec["fields"].items():
        optional = key.endswith("?")
        key = key.rstrip("?")
        if key not in op:
            if not optional:
                errs.append(f"{op['op']}: {key} eksik")
            continue
        problem = _check(kind, op[key])
        if problem:
            errs.append(f"{op['op']}.{key}: {problem}")
    if op["op"] == "fdw_credential" and not errs:
        if op["method"] == "cert" and (op["stage"] != "apply" or not op.get("sslcert") or not op.get("sslkey")):
            errs.append("fdw_credential: sertifika yönteminde stage=apply, sslcert ve sslkey gerekli")
        if op["method"] == "scram" and ("sslcert" in op or "sslkey" in op):
            errs.append("fdw_credential: SCRAM yönteminde sertifika yolu verilmez")
    if op["op"] == "share_role" and not errs and op["method"] == "scram" and "verifier" not in op:
        errs.append("share_role: SCRAM yönteminde doğrulayıcı gerekli")
    if op["op"] == "share_role" and not errs and op["method"] != "scram" and "verifier" in op:
        errs.append("share_role: doğrulayıcı yalnız SCRAM yönteminde verilir")
    return errs


def side_of(op: dict[str, Any]) -> str:
    return SPEC[op["op"]]["side"]
