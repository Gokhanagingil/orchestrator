"""İstek gövdeleri. Bilinmeyen alan reddedilir; uzunluklar sınırlıdır (OWASP ASVS 5.1)."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

APP = r"^[a-z][a-z0-9_]{1,30}$"
IDENT = r"^[a-z_][a-z0-9_]{0,62}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=4000, populate_by_name=True)


class LoginIn(Strict):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordIn(Strict):
    current: str = Field(min_length=1, max_length=256)
    new: str = Field(min_length=1, max_length=256)


class UserIn(Strict):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,63}$")
    display_name: str = Field(min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=200)
    roles: list[str] = Field(default_factory=list, max_length=4)
    owns: list[str] = Field(default_factory=list, max_length=50)


class UserPatch(Strict):
    display_name: str | None = Field(default=None, max_length=120)
    roles: list[str] | None = Field(default=None, max_length=4)
    owns: list[str] | None = Field(default=None, max_length=50)
    disabled: bool | None = None
    email: str | None = Field(default=None, max_length=200)      # boş metin: adresi sil


class NotificationsReadIn(Strict):
    ids: list[int] | None = Field(default=None, max_length=100)   # verilmezse hepsi


class NotificationPrefsIn(Strict):
    email_enabled: bool


class ExportIn(Strict):
    start: date | None = None          # talep ve denetim izi raporlarında, gün dahil
    end: date | None = None


class AppIn(Strict):
    key: str = Field(pattern=APP)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=1000)
    status: Literal["planned", "active", "retired"] = "active"
    owner_group: str = Field(default="", max_length=120)
    adapter: Literal["generic", "evren"] = "generic"
    repo_url: str | None = Field(default=None, max_length=210)


class AppPatch(Strict):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=1000)
    status: Literal["planned", "active", "retired"] = "active"
    owner_group: str = Field(default="", max_length=120)
    adapter: Literal["generic", "evren"] = "generic"
    repo_url: str | None = Field(default=None, max_length=210)


class InstanceIn(Strict):
    db_host: str = Field(min_length=1, max_length=253)
    db_name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,62}$")
    db_port: int = Field(default=5432, ge=1, le=65535)
    sslmode: Literal["disable", "require", "verify-ca", "verify-full"] = "verify-full"
    role_prefix: str = Field(default="esm_share_", pattern=r"^[a-z][a-z0-9_]{1,30}_$")
    reader_roles: list[str] = Field(default_factory=list, max_length=10)
    notes: str = Field(default="", max_length=2000)


class ClassificationIn(Strict):
    classification: Literal["public", "internal", "personal", "restricted"]
    note: str = Field(default="", max_length=500)


class DeprecationIn(Strict):
    until: date | None = None          # kapanış tarihi; boş: kaldır (ADR-0018)
    note: str = Field(default="", max_length=500)


class SpecIn(Strict):
    """Bağlantı tanımı. Boş bırakılan yerel şema ve okuyucu roller güvenli öntanımlılarla dolar."""
    consumer: str | None = Field(default=None, pattern=APP)
    producer: str | None = Field(default=None, pattern=APP)
    env: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,20}$")
    schema_: str | None = Field(default=None, alias="schema", pattern=IDENT)
    selection: dict[str, list[str]] | None = Field(default=None, max_length=100)
    local_schema: str | None = Field(default=None, max_length=63)
    reader_roles: list[str] | None = Field(default=None, max_length=10)
    connection_limit: int | None = Field(default=None, ge=1, le=200)
    auth: Literal["scram", "cert"] | None = None
    purpose: str | None = Field(default=None, max_length=1000)
    scope: dict[str, Any] | None = None
    fetch_size: int | None = Field(default=None, ge=10, le=100000)
    statement_timeout_ms: int | None = Field(default=None, ge=1000, le=600000)
    cert_paths: dict[str, str] | None = None

    def as_spec(self) -> dict[str, Any]:
        data = self.model_dump(by_alias=True, exclude_none=True)
        return data


class RequestIn(Strict):
    kind: Literal["create", "modify", "revoke", "rotate"]
    spec: SpecIn | None = None
    subscription_id: int | None = Field(default=None, ge=1)
    emergency: bool = False
    justification: str = Field(default="", max_length=2000)
    external_ref: str | None = Field(default=None, max_length=60)


class DecisionIn(Strict):
    verdict: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=2000)


class CancelIn(Strict):
    reason: str = Field(default="", max_length=500)


class SettingChangeIn(Strict):
    value: dict[str, bool | int]
    reason: str = Field(min_length=10, max_length=500)


class SettingDecisionIn(Strict):
    verdict: Literal["approve", "reject"]
    note: str = Field(default="", max_length=500)


class SuggestionDecisionIn(Strict):
    verdict: Literal["accepted", "dismissed"]
    note: str = Field(default="", max_length=1000)


class OnboardingIn(Strict):
    """Yeni uygulamanın katılım soruları. Bilinmeyenler boş bırakılır; analiz "bilinmiyor" diye işaretler."""
    key: str = Field(pattern=APP)
    name: str = Field(default="", max_length=120)
    roles: list[Literal["consumer", "producer"]] = Field(min_length=1, max_length=2)
    envs: list[str] = Field(default_factory=lambda: ["test", "uretim"], max_length=6)
    db_name: str | None = Field(default=None, pattern=IDENT)
    pg_version: int | None = Field(default=None, ge=9, le=40)
    app_role_superuser: bool | None = None
    reader_roles: list[str] = Field(default_factory=list, max_length=10)
    share_schemas: list[str] = Field(default_factory=list, max_length=10)
    wants: list[str] = Field(default_factory=list, max_length=10)
    network_ok: bool | None = None
    tls: Literal["verify-full", "verify-ca", "require"] = "verify-full"
