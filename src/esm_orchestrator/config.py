"""Çalışma ayarları. Sırlar (veritabanı adresi) dosyadan okunur: ``ORC_DATABASE_URL_FILE``. Ortam değişkeninden doğrudan
okuma yalnız geliştirme kipinde kabul edilir (CLAUDE.md güvenlik kuralı)."""
from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(RuntimeError):
    """Ayar eksik ya da güvensiz."""


@dataclass(frozen=True)
class Settings:
    database_url: str
    mode: str = "production"                   # production | development
    public_url: str = "http://127.0.0.1:8095"
    session_idle_minutes: int = 30
    session_max_hours: int = 12
    allow_demo: bool = False
    signing_key_file: str | None = None
    max_body_bytes: int = 1_000_000
    login_attempts_per_ip: int = 20            # pencere başına
    login_window_seconds: int = 300
    lockout_threshold: int = 5                 # art arda hatalı giriş
    lockout_minutes: int = 15

    @property
    def development(self) -> bool:
        return self.mode == "development"

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def cookie_name(self) -> str:
        # __Host- öneki: yalnız HTTPS, yalnız bu ana makine, yol "/" (alt alan adından çerez enjeksiyonu yok)
        return "__Host-orc_session" if self.secure_cookies else "orc_session"


def _read_secret(env: Mapping[str, str], name: str, development: bool) -> str:
    path = env.get(f"{name}_FILE")
    if path:
        p = Path(path)
        try:
            mode = p.stat().st_mode
        except OSError as exc:
            raise ConfigError(f"{name}_FILE okunamadı: {path}") from exc
        if mode & (stat.S_IRWXG | stat.S_IRWXO) and not development:
            raise ConfigError(f"{path} başkalarınca okunabiliyor; izinleri 0600 yapın (chmod 600).")
        value = p.read_text(encoding="utf-8").strip()
        if not value:
            raise ConfigError(f"{path} boş.")
        return value
    if env.get(name):
        if not development:
            raise ConfigError(f"{name} ortam değişkeniyle verilmez; sırrı dosyaya yazıp {name}_FILE ile gösterin.")
        return env[name]
    raise ConfigError(f"{name}_FILE gerekli (veritabanı bağlantı adresinin bulunduğu dosya).")


def load_signing_key(path: str, development: bool) -> Any:
    """Plan imza anahtarı (Ed25519 gizli anahtar). Üretim kipinde dosya yalnız sahibince okunabilmeli; aksi hâlde sunucu
    açılmaz (veritabanı adresiyle aynı kural)."""
    from .core import signing
    p = Path(path)
    try:
        mode = p.stat().st_mode
        pem = p.read_bytes()
    except OSError as exc:
        raise ConfigError(f"İmza anahtarı okunamadı: {path}") from exc
    if mode & (stat.S_IRWXG | stat.S_IRWXO) and not development:
        raise ConfigError(f"{path} başkalarınca okunabiliyor; izinleri 0600 yapın (chmod 600).")
    try:
        return signing.load_private(pem)
    except ValueError as exc:                   # SignatureError de ValueError'dır
        raise ConfigError(f"{path} geçerli bir Ed25519 gizli anahtarı değil.") from exc


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    if raw.lower() in ("1", "true", "evet", "yes", "on"):
        return True
    if raw.lower() in ("0", "false", "hayir", "hayır", "no", "off"):
        return False
    raise ConfigError(f"{name}: 1 ya da 0 olmalı")


def _int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = env.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name}: tam sayı olmalı") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name}: {lo}–{hi} arasında olmalı")
    return value


def from_env(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    mode = env.get("ORC_MODE", "production")
    if mode not in ("production", "development"):
        raise ConfigError("ORC_MODE: production ya da development")
    development = mode == "development"
    public_url = env.get("ORC_PUBLIC_URL", "http://127.0.0.1:8095").rstrip("/")
    if not development and not public_url.startswith("https://"):
        raise ConfigError("Üretim kipinde ORC_PUBLIC_URL https:// ile başlamalı (çerezler yalnız TLS üzerinden).")
    return Settings(
        database_url=_read_secret(env, "ORC_DATABASE_URL", development),
        mode=mode,
        public_url=public_url,
        session_idle_minutes=_int(env, "ORC_SESSION_IDLE_MINUTES", 30, 5, 480),
        session_max_hours=_int(env, "ORC_SESSION_MAX_HOURS", 12, 1, 24),
        allow_demo=_flag(env, "ORC_ALLOW_DEMO", development),
        signing_key_file=env.get("ORC_SIGNING_KEY_FILE") or None,
        lockout_threshold=_int(env, "ORC_LOCKOUT_THRESHOLD", 5, 3, 20),
        lockout_minutes=_int(env, "ORC_LOCKOUT_MINUTES", 15, 1, 1440),
    )
