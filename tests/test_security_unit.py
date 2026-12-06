"""Kimlik ve güvenlik birimleri: ayarlar, parola, oturum belirteci, hız sınırı, denetim özeti."""
from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from esm_orchestrator import audit
from esm_orchestrator.config import ConfigError, from_env
from esm_orchestrator.security import passwords, sessions
from esm_orchestrator.security.ratelimit import SlidingWindow


def test_production_requires_secret_file_and_https(tmp_path):
    with pytest.raises(ConfigError, match="_FILE"):
        from_env({"ORC_DATABASE_URL": "postgresql://x", "ORC_PUBLIC_URL": "https://orc.kurum.local"})
    secret = tmp_path / "db"
    secret.write_text("postgresql://u:p@h/db\n")
    os.chmod(secret, 0o644)
    with pytest.raises(ConfigError, match="https"):
        from_env({"ORC_DATABASE_URL_FILE": str(secret)})
    with pytest.raises(ConfigError, match="0600"):
        from_env({"ORC_DATABASE_URL_FILE": str(secret), "ORC_PUBLIC_URL": "https://orc.kurum.local"})
    os.chmod(secret, 0o600)
    s = from_env({"ORC_DATABASE_URL_FILE": str(secret), "ORC_PUBLIC_URL": "https://orc.kurum.local"})
    assert s.database_url == "postgresql://u:p@h/db" and s.cookie_name == "__Host-orc_session" and not s.allow_demo
    dev = from_env({"ORC_MODE": "development", "ORC_DATABASE_URL": "postgresql://x"})
    assert dev.allow_demo and dev.cookie_name == "orc_session" and not dev.secure_cookies
    with pytest.raises(ConfigError):
        from_env({"ORC_MODE": "development", "ORC_DATABASE_URL": "x", "ORC_ALLOW_DEMO": "belki"})


def test_password_hash_and_policy():
    h = passwords.hash_password("Çok-güçlü-bir-parola-42")
    assert h.startswith("scrypt$10$8$1$")
    assert passwords.verify_password("Çok-güçlü-bir-parola-42", h)
    assert not passwords.verify_password("yanlis", h)
    assert not passwords.verify_password("x", None)
    assert not passwords.verify_password("x", "bozuk$kayit")
    assert passwords.policy_problems("kisa") and passwords.policy_problems("ayse.yilmaz-parola-2026", "ayse.yilmaz")
    assert passwords.policy_problems("aaaaaaaaaaaaaaa")
    assert passwords.policy_problems("Uzun-ve-karisik-2026!") == []
    g = passwords.generate()
    assert len(g) == 23 and passwords.policy_problems(g) == []


def test_needs_rehash(monkeypatch):
    h = passwords.hash_password("Uzun-ve-karisik-2026!")
    monkeypatch.setattr(passwords, "COST_LOG2", 12)
    assert passwords.needs_rehash(h)


def test_csrf_is_bound_to_session():
    a, b = "token-a" * 5, "token-b" * 5
    assert sessions.csrf_ok(a, sessions.csrf_for(a))
    assert not sessions.csrf_ok(a, sessions.csrf_for(b))
    assert not sessions.csrf_ok(a, None) and not sessions.csrf_ok(a, "")


def test_sliding_window():
    w = SlidingWindow(3, 10)
    assert all(w.allow("ip", now=t) for t in (0, 1, 2))
    assert not w.allow("ip", now=3)
    assert w.allow("ip", now=11)
    assert w.allow("other", now=3)


def test_audit_scrub_and_digest():
    clean = audit.scrub({"password": "x", "nested": {"api_token": "y", "ok": 1}, "list": [{"verifier": "z"}], "app": "grc"})
    assert clean == {"password": "[gizli]", "nested": {"api_token": "[gizli]", "ok": 1}, "list": [{"verifier": "[gizli]"}],
                     "app": "grc"}
    at = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    d1 = audit.digest(audit.GENESIS, at, "a", "login", "user", "a", "Giriş", {})
    assert d1 == audit.digest(audit.GENESIS, at.astimezone(), "a", "login", "user", "a", "Giriş", {})
    assert d1 != audit.digest(audit.GENESIS, at, "a", "login", "user", "a", "Giriş", {"x": 1})
