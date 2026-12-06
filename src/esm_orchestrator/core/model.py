"""Alan modeli: sözleşme, uygulama örneği, abonelik. Saf veri; doğrulama ``validate``, plan ``plan`` modülündedir."""
from __future__ import annotations

from dataclasses import dataclass, field

AUTH_METHODS = ("scram", "cert")
SSL_MODES = ("disable", "require", "verify-ca", "verify-full")
ADAPTERS = ("generic", "evren")


@dataclass(frozen=True)
class Column:
    name: str
    data_type: str
    description: str = ""
    classification: str = "internal"
    position: int = 0


@dataclass(frozen=True)
class SharedObject:
    name: str
    kind: str = "view"                 # view | table | materialized_view
    description: str = ""
    columns: tuple[Column, ...] = ()

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)


@dataclass(frozen=True)
class Contract:
    """Üreticinin bir ortamdaki paylaşım şeması ve sürümü (ADR-0004)."""
    producer: str
    env: str
    schema: str
    version: int
    objects: tuple[SharedObject, ...] = ()
    status: str = "published"          # draft | published | deprecated | retired

    def object(self, name: str) -> SharedObject | None:
        return next((o for o in self.objects if o.name == name), None)


@dataclass(frozen=True)
class Endpoint:
    host: str
    dbname: str
    port: int = 5432
    sslmode: str = "verify-full"


@dataclass(frozen=True)
class Instance:
    """Uygulama × ortam: veritabanı, ajan ve üretici bağdaştırıcısı."""
    app: str
    env: str
    endpoint: Endpoint
    is_production: bool = False
    adapter: str = "generic"           # üretici tarafı: generic | evren
    role_prefix: str = "esm_share_"    # generic üreticide giriş rolü öneki; Evren: evren_share_
    agent_id: str | None = None


@dataclass
class Subscription:
    """Tüketici × sözleşme × ortam: seçilen görünüm ve sütunlar, yerel şema, okuyucu roller, kimlik doğrulama, amaç."""
    consumer: str
    producer: str
    env: str
    schema: str
    version: int
    selection: dict[str, list[str]] = field(default_factory=dict)   # görünüm → sütunlar (sözleşmedeki sırayla)
    local_schema: str = ""
    reader_roles: list[str] = field(default_factory=list)
    connection_limit: int = 10
    auth: str = "scram"
    purpose: str = ""
    scope: dict = field(default_factory=dict)    # üreticiye özgü satır kapsamı (Evren: classes, customers, retired, provider)
    fetch_size: int = 1000
    statement_timeout_ms: int = 15000
    cert_paths: dict = field(default_factory=dict)   # cert yönteminde: sslcert, sslkey (tüketici sunucusundaki dosya yolu)

    def columns_count(self) -> int:
        return sum(len(v) for v in self.selection.values())
