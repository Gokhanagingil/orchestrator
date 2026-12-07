"""Ajan ayarı (YAML). Sırlar (orkestratör belirteci, veritabanı adresi, istemci sertifikasının anahtarı) ayrı dosyalardan
okunur; dosya başkalarınca okunabiliyorsa ajan açılmaz. Orkestratörün açık anahtarı ayarda sabitlenir (ilk bağlantıda
güvenme yok)."""
from __future__ import annotations

import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from esm_orchestrator.core import names, signing


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProducerConfig:
    enabled: bool = False
    adapter: str = "generic"                         # generic | evren
    share_schemas: tuple[str, ...] = ()              # izin verilen paylaşım şemaları (glob: grc_share_v*)
    role_prefix: str = names.PRODUCER_ROLE_PREFIX
    login_group: str | None = None                   # pg_hba grubu (+esm_share_login)
    evren_file: str | None = None                    # ajanın sahip olduğu tüketici dosyası (E-F7)
    evren_command: tuple[str, ...] = ()              # Evren aracı; {file} yer tutucusu


@dataclass(frozen=True)
class AgentConfig:
    agent_id: str
    app: str
    env: str
    orchestrator_url: str
    token: str = field(repr=False)
    public_key: Any = field(repr=False)
    database_url: str = field(repr=False)
    state_dir: str
    ca_file: str | None = None
    client_cert_file: str | None = None              # kurum PKI'sinin verdiği ajan sertifikası (ADR-0021)
    client_key_file: str | None = None               # anahtarı; yalnız dosya yolu tutulur, 0600 olmalı
    consumer_enabled: bool = True
    reader_roles: tuple[str, ...] = ()
    producer: ProducerConfig = ProducerConfig()
    poll_seconds: int = 5
    catalog_minutes: int = 15
    usage_seconds: int = 60                          # üreticide kullanım örneği aralığı (ADR-0020)


def _secret(path: str, label: str, strict: bool) -> str:
    p = Path(path)
    try:
        mode = p.stat().st_mode
    except OSError as exc:
        raise ConfigError(f"{label} dosyası okunamadı: {path}") from exc
    if strict and mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{path} başkalarınca okunabiliyor; chmod 600 yapın.")
    value = p.read_text(encoding="utf-8").strip()
    if not value:
        raise ConfigError(f"{path} boş.")
    return value


def _private_file(path: str, label: str, strict: bool) -> str:
    """İçeriği ajanda kalan gizli dosya (istemci anahtarı): yalnız izin ve okunabilirlik denetlenir, yol döner."""
    p = Path(path)
    try:
        mode = p.stat().st_mode
        with p.open("rb"):
            pass
    except OSError as exc:
        raise ConfigError(f"{label} dosyası okunamadı: {path}") from exc
    if strict and mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{path} başkalarınca okunabiliyor; chmod 600 yapın.")
    return str(p)


def _client_cert(orc: dict[str, Any], rel: Any, url: str, strict: bool) -> tuple[str | None, str | None]:
    cert, key = orc.get("client_cert_file"), orc.get("client_key_file")
    if not cert and not key:
        return None, None
    if not cert or not key:
        raise ConfigError("orchestrator.client_cert_file ve orchestrator.client_key_file birlikte verilmeli.")
    if not url.startswith("https://"):
        raise ConfigError("İstemci sertifikası yalnız https:// adresle kullanılır.")
    cert_path = rel(cert)
    if not Path(cert_path).is_file():
        raise ConfigError(f"İstemci sertifikası dosyası okunamadı: {cert_path}")
    return cert_path, _private_file(rel(key), "İstemci anahtarı", strict)


def load(path: str, *, strict_permissions: bool = True) -> AgentConfig:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Ayar dosyası okunamadı: {exc}") from exc
    return from_dict(doc, base=Path(path).parent, strict_permissions=strict_permissions)


def from_dict(doc: dict[str, Any], *, base: Path | None = None, strict_permissions: bool = True) -> AgentConfig:
    def need(d: dict[str, Any], key: str, where: str) -> Any:
        if d.get(key) in (None, ""):
            raise ConfigError(f"Ayarda eksik: {where}{key}")
        return d[key]

    def rel(p: str) -> str:
        return str((base / p) if base and not Path(p).is_absolute() else Path(p))

    orc = need(doc, "orchestrator", "")
    db = need(doc, "database", "")
    url = str(need(orc, "url", "orchestrator.")).rstrip("/")
    local = url.startswith(("http://127.0.0.1", "http://localhost"))
    if not url.startswith("https://") and not local:
        raise ConfigError("orchestrator.url https:// ile başlamalı.")
    app, env = need(doc, "app", ""), need(doc, "env", "")
    if not names.is_app_key(app) or not names.is_env_key(env):
        raise ConfigError("app ya da env geçersiz.")
    cons = doc.get("consumer") or {}
    readers = tuple(cons.get("reader_roles") or ())
    bad = [r for r in readers if not names.is_ident(r) or r in names.RESERVED_ROLES]
    if bad:
        raise ConfigError(f"consumer.reader_roles geçersiz: {', '.join(bad)}")
    prod = doc.get("producer") or {}
    evren = prod.get("evren") or {}
    producer = ProducerConfig(
        enabled=bool(prod.get("enabled", False)), adapter=prod.get("adapter", "generic"),
        share_schemas=tuple(prod.get("share_schemas") or ()), role_prefix=prod.get("role_prefix", names.PRODUCER_ROLE_PREFIX),
        login_group=prod.get("login_group") or None, evren_file=rel(evren["file"]) if evren.get("file") else None,
        evren_command=tuple(evren.get("command") or ()))
    if producer.adapter not in ("generic", "evren"):
        raise ConfigError("producer.adapter generic ya da evren olmalı.")
    if producer.enabled and producer.adapter == "evren" and (not producer.evren_file or not producer.evren_command):
        raise ConfigError("Evren bağdaştırıcısında producer.evren.file ve producer.evren.command gerekli.")
    if producer.login_group and not names.is_ident(producer.login_group):
        raise ConfigError("producer.login_group geçersiz.")
    try:
        public_key = signing.load_public(Path(rel(need(orc, "public_key_file", "orchestrator."))).read_bytes())
    except (OSError, ValueError, signing.SignatureError) as exc:
        raise ConfigError(f"Orkestratör açık anahtarı okunamadı: {exc}") from exc
    intervals = doc.get("intervals") or {}
    usage_seconds = int(intervals.get("usage_seconds", 60))
    if not 10 <= usage_seconds <= 900:
        raise ConfigError("intervals.usage_seconds 10 ile 900 arasında olmalı.")
    client_cert, client_key = _client_cert(orc, rel, url, strict_permissions)
    return AgentConfig(
        agent_id=str(need(doc, "agent_id", "")), app=app, env=env, orchestrator_url=url,
        token=_secret(rel(need(orc, "token_file", "orchestrator.")), "Belirteç", strict_permissions),
        public_key=public_key,
        database_url=_secret(rel(need(db, "url_file", "database.")), "Veritabanı adresi", strict_permissions),
        state_dir=rel(doc.get("state_dir") or "state"), ca_file=rel(orc["ca_file"]) if orc.get("ca_file") else None,
        client_cert_file=client_cert, client_key_file=client_key,
        consumer_enabled=bool(cons.get("enabled", True)), reader_roles=readers, producer=producer,
        poll_seconds=int(intervals.get("poll_seconds", 5)), catalog_minutes=int(intervals.get("catalog_minutes", 15)),
        usage_seconds=usage_seconds)
