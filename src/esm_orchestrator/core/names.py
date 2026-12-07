"""Ad kuralları: uygulama anahtarı, PostgreSQL tanımlayıcıları ve ajanın yönettiği nesnelerin önekleri.

Tanımlayıcılar SQL'e yalnız ``psycopg.sql.Identifier`` ile girer; bu modül ondan önce biçimi doğrular. Kural dar tutulur
(küçük harf, rakam, alt çizgi): tırnak gerektiren ad kabul edilmez, böylece önizlemedeki SQL ile çalışan SQL aynı görünür.
"""
from __future__ import annotations

import re

APP_KEY = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
ENV_KEY = re.compile(r"^[a-z][a-z0-9_]{1,20}$")
SHARE_SCHEMA = re.compile(r"^(?P<base>[a-z][a-z0-9_]{0,40})_v(?P<version>[1-9][0-9]{0,2})$")

#: Ajanın üreticide açtığı giriş rollerinin öneki (genel bağdaştırıcı; Evren kendi önekini kullanır: evren_share_).
PRODUCER_ROLE_PREFIX = "esm_share_"
#: Evren aracının açtığı giriş rollerinin öneki (E-F1).
EVREN_ROLE_PREFIX = "evren_share_"
#: Ajanın kendi yoklamalarında üreticiye giden FDW oturumunun adı (``postgres_fdw.application_name``, PostgreSQL 15+).
#: Üreticideki kullanım ölçümü bu oturumları saymaz (ADR-0020).
PROBE_APPLICATION = "esm-agent-yoklama"
#: Tüketicide ajanın açtığı yabancı sunucuların öneki.
SERVER_PREFIX = "esm_"
#: Yönetilen şemaların açıklamasındaki işaret (ajan yalnız bu işaretli şemalarda yabancı tablo açar ya da siler).
MANAGED_MARK = "esm-orchestrator:managed"

RESERVED_SCHEMAS = frozenset({"public", "information_schema", "pg_catalog", "pg_toast"})
#: PostgreSQL'in ayrılmış ya da tehlikeli rolleri: hiçbir planda hedef olamaz.
RESERVED_ROLES = frozenset({"postgres", "public", "pg_database_owner", "pg_read_all_data", "pg_write_all_data"})


def is_ident(value: object) -> bool:
    return isinstance(value, str) and bool(IDENT.match(value)) and not value.startswith("pg_")


def is_app_key(value: object) -> bool:
    return isinstance(value, str) and bool(APP_KEY.match(value))


def is_env_key(value: object) -> bool:
    return isinstance(value, str) and bool(ENV_KEY.match(value))


def share_version(schema: str) -> int | None:
    """``share_v1`` → 1; sürüm ekli değilse None."""
    m = SHARE_SCHEMA.match(schema or "")
    return int(m.group("version")) if m else None


def share_base(schema: str) -> str:
    m = SHARE_SCHEMA.match(schema or "")
    return m.group("base") if m else schema


def versioned(consumer_key: str, version: int = 1) -> str:
    """Tüketicinin bir sözleşme sürümündeki kimliği: v1'de yalın anahtar (geriye uyum), sonrakilerde ``grc_v2``.
    Aynı tüketici iki sürüme yan yana bağlanırken rol, Evren tüketici kaydı ve parola ayrı kalır (ADR-0018)."""
    return consumer_key if version <= 1 else f"{consumer_key}_v{version}"


def producer_role(consumer_key: str, prefix: str = PRODUCER_ROLE_PREFIX, version: int = 1) -> str:
    return f"{prefix}{versioned(consumer_key, version)}"


def server_name(producer_key: str, version: int) -> str:
    """Tüketicideki yabancı sunucu: üretici ve sözleşme sürümü başına bir tane (``esm_evren_v1``)."""
    return f"{SERVER_PREFIX}{producer_key}_v{version}"
