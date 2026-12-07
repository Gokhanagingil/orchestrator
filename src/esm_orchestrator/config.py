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
    signing_key_next_file: str | None = None    # anahtar yenileme: ajanlara duyurulan sıradaki anahtar (ADR-0013)
    signing_keys_retired: tuple[str, ...] = ()  # ajanların artık güvenmeyeceği eski anahtarların parmak izleri
    breached_passwords_file: str | None = None  # sıralı SHA-1 sızmış parola listesi (ADR-0015)
    # Bildirim kanalları (ADR-0014). Adres ve kullanıcı adı ayardır; parola ve webhook adresi (belirteç taşır) dosyadan.
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_from: str | None = None
    smtp_tls: str = "starttls"                 # starttls | tls | none
    smtp_username: str | None = None
    smtp_password_file: str | None = None
    notify_ca_file: str | None = None           # kurum CA paketi (SMTP ve webhook TLS doğrulaması)
    webhook_url_file: str | None = None
    webhook_format: str = "teams"              # teams | generic
    webhook_secret_file: str | None = None
    notify_interval_seconds: int = 30          # 0: arka plan işçisi kapalı (esm-orchestrator notify run ile çalıştırılır)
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


def _secret_file(path: str, label: str, development: bool) -> str:
    """Sır dosyası: üretim kipinde yalnız sahibince okunabilmeli; boş olamaz. Değer iletiye yazılmaz."""
    p = Path(path)
    try:
        mode = p.stat().st_mode
        value = p.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"{label} okunamadı: {path}") from exc
    if mode & (stat.S_IRWXG | stat.S_IRWXO) and not development:
        raise ConfigError(f"{path} başkalarınca okunabiliyor; izinleri 0600 yapın (chmod 600).")
    if not value:
        raise ConfigError(f"{path} boş.")
    return value


def _read_secret(env: Mapping[str, str], name: str, development: bool) -> str:
    path = env.get(f"{name}_FILE")
    if path:
        return _secret_file(path, f"{name}_FILE", development)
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


def load_signing_keys(settings: Settings) -> tuple[Any, Any, tuple[str, ...]]:
    """(mevcut, sıradaki, emekli parmak izleri). Tutarsız birleşimde sunucu açılmaz: sıradaki anahtar mevcut olmadan
    verilemez ve ondan farklı olmalı; emekli listesinde mevcut ya da sıradaki anahtar bulunamaz."""
    from .core import signing
    if not settings.signing_key_file:
        if settings.signing_key_next_file or settings.signing_keys_retired:
            raise ConfigError("ORC_SIGNING_KEY_NEXT_FILE ve ORC_SIGNING_KEYS_RETIRED, ORC_SIGNING_KEY_FILE olmadan verilemez.")
        return None, None, ()
    current = load_signing_key(settings.signing_key_file, settings.development)
    nxt = load_signing_key(settings.signing_key_next_file, settings.development) if settings.signing_key_next_file else None
    active = {signing.key_fingerprint(current)}
    if nxt is not None:
        if signing.key_fingerprint(nxt) in active:
            raise ConfigError("Sıradaki imza anahtarı mevcut anahtarla aynı.")
        active.add(signing.key_fingerprint(nxt))
    clash = active & set(settings.signing_keys_retired)
    if clash:
        raise ConfigError(f"Emekli listesinde kullanımdaki anahtar var: {', '.join(sorted(clash))}")
    return current, nxt, settings.signing_keys_retired


def load_breached(settings: Settings) -> Any:
    """Sızmış parola listesi (yoksa None). Biçimi bozuk ya da okunamayan liste sunucuyu açtırmaz: yanlış dosya yolu
    denetimin sessizce kapanmasına yol açmasın."""
    if not settings.breached_passwords_file:
        return None
    from .security.breached import BreachedList, BreachedListError
    try:
        return BreachedList(settings.breached_passwords_file)
    except BreachedListError as exc:
        raise ConfigError(f"ORC_BREACHED_PASSWORDS_FILE: {exc}") from exc


def load_channels(settings: Settings) -> Any:
    """Bildirim kanalları (ADR-0014). Verilmeyen kanal kapalıdır; yarım ya da güvensiz ayarda sunucu açılmaz."""
    from urllib.parse import urlsplit

    from .services.channels import EMAIL, LOCAL_HOSTS, Channels, EmailChannel, WebhookChannel
    dev = settings.development
    email = webhook = None
    if settings.smtp_host:
        tls = settings.smtp_tls
        if tls not in ("starttls", "tls", "none"):
            raise ConfigError("ORC_SMTP_TLS: starttls, tls ya da none olmalı.")
        if tls == "none" and settings.smtp_host not in LOCAL_HOSTS:
            raise ConfigError("ORC_SMTP_TLS=none yalnız aynı makinedeki e-posta aktarıcısıyla (127.0.0.1) kullanılabilir.")
        if not settings.smtp_from or not EMAIL.match(settings.smtp_from):
            raise ConfigError("ORC_SMTP_FROM gerekli ve geçerli bir e-posta adresi olmalı "
                              "(örnek: esm-orkestrator@kurum.example).")
        if bool(settings.smtp_username) != bool(settings.smtp_password_file):
            raise ConfigError("ORC_SMTP_USERNAME ile ORC_SMTP_PASSWORD_FILE birlikte verilir.")
        if settings.smtp_username and tls == "none":
            raise ConfigError("SMTP parolası şifresiz bağlantıda gönderilmez; ORC_SMTP_TLS=starttls ya da tls kullanın.")
        password = (_secret_file(settings.smtp_password_file, "ORC_SMTP_PASSWORD_FILE", dev)
                    if settings.smtp_password_file else None)
        port = settings.smtp_port or {"starttls": 587, "tls": 465, "none": 25}[tls]
        email = EmailChannel(settings.smtp_host, port, settings.smtp_from, tls, settings.smtp_username, password,
                             settings.notify_ca_file)
    elif settings.smtp_password_file or settings.smtp_username:
        raise ConfigError("SMTP kullanıcı adı ya da parolası verilmiş ama ORC_SMTP_HOST yok.")
    if settings.webhook_url_file:
        if settings.webhook_format not in ("teams", "generic"):
            raise ConfigError("ORC_WEBHOOK_FORMAT: teams ya da generic olmalı.")
        url = _secret_file(settings.webhook_url_file, "ORC_WEBHOOK_URL_FILE", dev)
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise ConfigError("Webhook adresi https:// ile başlamalı (kullanıcı adı/parola adreste olmaz).")
        if settings.webhook_secret_file and settings.webhook_format != "generic":
            raise ConfigError("ORC_WEBHOOK_SECRET_FILE yalnız ORC_WEBHOOK_FORMAT=generic ile kullanılır.")
        secret = (_secret_file(settings.webhook_secret_file, "ORC_WEBHOOK_SECRET_FILE", dev).encode("utf-8")
                  if settings.webhook_secret_file else None)
        if secret is not None and len(secret) < 32:
            raise ConfigError("Webhook imza sırrı en az 32 karakter olmalı (openssl rand -hex 32).")
        webhook = WebhookChannel(url, settings.webhook_format, secret, settings.notify_ca_file)
    elif settings.webhook_secret_file:
        raise ConfigError("ORC_WEBHOOK_SECRET_FILE verilmiş ama ORC_WEBHOOK_URL_FILE yok.")
    return Channels(email, webhook)


def _fingerprints(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    from .core import signing
    items = tuple(sorted({x.strip().lower() for x in (env.get(name) or "").split(",") if x.strip()}))
    bad = [x for x in items if not signing.FINGERPRINT_RE.match(x)]
    if bad:
        raise ConfigError(f"{name}: parmak izi biçimi abcd:ef01:2345:6789 olmalı ({', '.join(bad)})")
    if len(items) > signing.MAX_RETIRED_KEYS:
        raise ConfigError(f"{name}: en çok {signing.MAX_RETIRED_KEYS} parmak izi")
    return items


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


def _interval(env: Mapping[str, str]) -> int:
    value = _int(env, "ORC_NOTIFY_INTERVAL_SECONDS", 30, 0, 3600)
    if 0 < value < 10:
        raise ConfigError("ORC_NOTIFY_INTERVAL_SECONDS: 0 (kapalı) ya da 10–3600 olmalı.")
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
        signing_key_next_file=env.get("ORC_SIGNING_KEY_NEXT_FILE") or None,
        signing_keys_retired=_fingerprints(env, "ORC_SIGNING_KEYS_RETIRED"),
        breached_passwords_file=env.get("ORC_BREACHED_PASSWORDS_FILE") or None,
        smtp_host=env.get("ORC_SMTP_HOST") or None,
        smtp_port=_int(env, "ORC_SMTP_PORT", 0, 0, 65535) or None,
        smtp_from=env.get("ORC_SMTP_FROM") or None,
        smtp_tls=env.get("ORC_SMTP_TLS") or "starttls",
        smtp_username=env.get("ORC_SMTP_USERNAME") or None,
        smtp_password_file=env.get("ORC_SMTP_PASSWORD_FILE") or None,
        notify_ca_file=env.get("ORC_NOTIFY_CA_FILE") or None,
        webhook_url_file=env.get("ORC_WEBHOOK_URL_FILE") or None,
        webhook_format=env.get("ORC_WEBHOOK_FORMAT") or "teams",
        webhook_secret_file=env.get("ORC_WEBHOOK_SECRET_FILE") or None,
        notify_interval_seconds=_interval(env),
        lockout_threshold=_int(env, "ORC_LOCKOUT_THRESHOLD", 5, 3, 20),
        lockout_minutes=_int(env, "ORC_LOCKOUT_MINUTES", 15, 1, 1440),
        login_attempts_per_ip=_int(env, "ORC_LOGIN_ATTEMPTS_PER_IP", 20, 5, 1000),
        login_window_seconds=_int(env, "ORC_LOGIN_WINDOW_SECONDS", 300, 60, 3600),
    )
