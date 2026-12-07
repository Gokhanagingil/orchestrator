"""İzleme (Adım 20, ADR-0025): işçinin nabzı, bildirim kanalının sağlığı, `check --json`."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator import cli  # noqa: E402
from esm_orchestrator.config import Settings, load_channels  # noqa: E402
from esm_orchestrator.services import identity, insights, monitor, notify  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402
from esm_orchestrator.tools.seed import seed  # noqa: E402

PASSWORDS = {"yonetici": "Izleme-Sinamasi-Panel-2026!", "demo.onayci": "Izleme-Sinamasi-Ikinci-2026!"}


@pytest.fixture
def setup(orc_db):
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        seed(conn, PASSWORDS)
        conn.commit()
    pool = make_pool(orc_db, min_size=1, max_size=2)
    s = Settings(database_url=orc_db, mode="development", public_url="https://orc.test", allow_demo=True)
    yield {"url": orc_db, "pool": pool, "s": s, "channels": load_channels(s)}
    pool.close()


def _suggest(conn, kind: str, severity: str, app: str | None, n: int = 1) -> None:
    for i in range(n):
        conn.execute("INSERT INTO orc.suggestion (fingerprint, kind, severity, title, body, app) VALUES (%s, %s, %s, "
                     "'iş verisi içermeyen başlık', 'gövde sütun_adi', %s)", (f"test:{kind}:{app}:{i}", kind, severity, app))


def test_worker_heartbeat_states(setup, monkeypatch):
    pool, s, ch = setup["pool"], setup["s"], setup["channels"]
    with pool.connection() as conn:
        hb = notify.heartbeat(conn, 30)
        assert hb["state"] == "never" and notify.heartbeat_text(hb).startswith("Arka plan işçisi henüz bir tur")
        assert identity.warnings(conn, True, 30) == identity.warnings(conn, True)      # yeni sunucu: uyarı yok
    notify.run_once(pool, s, ch)
    with pool.connection() as conn:
        hb = notify.heartbeat(conn, 30)
        assert hb["state"] == "ok" and hb["age_seconds"] < 60 and hb["limit_seconds"] == 600
        assert notify.heartbeat_text(hb) is None

    def broken(*_a, **_k):
        raise RuntimeError("ayrıntı dışarı çıkmaz: postgresql://x:parola@db")
    monkeypatch.setattr(insights, "refresh", broken)
    with pytest.raises(RuntimeError):
        notify.run_once(pool, s, ch)
    monkeypatch.undo()
    with pool.connection() as conn:
        hb = notify.heartbeat(conn, 30)
        assert hb["state"] == "failing" and hb["last_error"] == "RuntimeError"
        text = notify.heartbeat_text(hb)
        assert text.startswith("Arka plan işçisinin son turu başarısız (RuntimeError; son başarılı tur ")
        assert "parola" not in text
        assert identity.warnings(conn, True, 30)[0] == f"{text} Ayrıntı: Yönetim → Bildirim kanalları."
        assert not any("işçi" in w for w in identity.warnings(conn, True))           # aralık verilmezse bakılmaz
    notify.run_once(pool, s, ch)                                                   # düzelince kendiliğinden kalkar
    with pool.connection() as conn:
        assert notify.heartbeat(conn, 30)["state"] == "ok"
        conn.execute("UPDATE orc.worker_heartbeat SET last_ok_at = now() - interval '11 minutes', "
                     "last_error_at = now() - interval '1 hour'")
        hb = notify.heartbeat(conn, 30)
        assert hb["state"] == "stale"
        assert notify.heartbeat_text(hb) == ("Arka plan işçisi 11 dk tur tamamlamadı: öneriler ve bildirimler "
                                             "güncellenmiyor.")
        assert notify.heartbeat(conn, 300)["state"] == "ok"                        # eşik aralığın üç katı
        assert notify.heartbeat(conn, 0)["limit_seconds"] == 900                   # zamanlayıcıyla: 15 dakika
        conn.rollback()


def test_channel_health(setup):
    with setup["pool"].connection() as conn:
        ins = ("INSERT INTO orc.notification_outbox (channel, kind, severity, title, link, dedupe_key, status, last_error, "
               "created_at, sent_at) VALUES ('webhook', 'test', 'info', 'Deneme', '#/bildirimler', %(k)s, %(s)s, %(e)s, "
               "now() - %(age)s::interval, CASE WHEN %(s)s = 'sent' THEN now() - %(age)s::interval END)")
        conn.execute(ins, {"k": "eski-olu", "s": "dead", "e": "HTTP 500", "age": "3 hours"})
        conn.execute(ins, {"k": "gonderildi", "s": "sent", "e": None, "age": "2 hours"})
        h = notify.channel_health(conn)["webhook"]
        assert not h["failing"] and h["dead"] == 0                                 # sonradan gönderim oldu: kanal çalışıyor
        conn.execute(ins, {"k": "yeni-olu", "s": "dead", "e": "HTTP 502", "age": "10 minutes"})
        conn.execute(ins, {"k": "deneniyor", "s": "pending", "e": "HTTP 503", "age": "5 minutes"})
        h = notify.channel_health(conn)["webhook"]
        assert h["failing"] and (h["dead"], h["retrying"], h["last_error"]) == (1, 1, "HTTP 503")
        ops = monitor.operations(conn, 30, SimpleNamespace(email=None, webhook=object()))
        line = next(x for x in ops["lines"] if x["key"] == "channel_webhook")
        assert line == {"key": "channel_webhook", "level": "warning", "text": "Bildirim gönderilemiyor (webhook): 1 ileti "
                        "yeniden deneniyor, 1 ileti gönderilemedi; son hata: HTTP 503 (Yönetim → Bildirim kanalları)"}
        assert not any(x["key"] == "channel_email" for x in ops["lines"])          # ayarlı olmayan kanala bakılmaz
        assert ops["numbers"]["channels"] == {"webhook": {"failing": True, "pending": 1, "dead": 1}}
        conn.rollback()


def test_operations_read_suggestions_without_business_data(setup):
    with setup["pool"].connection() as conn:
        _suggest(conn, "health", "critical", "grc", 12)
        _suggest(conn, "credential_age", "warning", "evren")
        _suggest(conn, "new_columns", "info", "evren")
        ops = monitor.operations(conn, 30, None)
        crit = [x["text"] for x in ops["lines"] if x["key"] == "suggestion_critical"]
        assert crit[0] == "Kritik öneri: Bağlantı sağlığı · GRC Platformu (Öneriler ekranı)"
        assert len(crit) == 11 and crit[-1] == "… ve 2 kritik öneri daha (Öneriler ekranı)"
        assert ops["numbers"]["suggestions"] == {"critical": 12, "warning": 1}
        assert "sütun_adi" not in json.dumps(ops, ensure_ascii=False)             # başlık ve gövde izlemeye gitmez
        # Gerekçeyle kapatılan öneri sayılmaz: izlemedeki uyarıyı susturmanın yolu (denetim izinde kalır).
        conn.execute("UPDATE orc.suggestion SET status = 'dismissed' WHERE kind = 'credential_age'")
        assert monitor.operations(conn, 30, None)["numbers"]["suggestions"]["warning"] == 0
        conn.rollback()


def test_check_json_for_monitoring(setup, monkeypatch, capsys):
    monkeypatch.setenv("ORC_MODE", "development")
    monkeypatch.setenv("ORC_DATABASE_URL", setup["url"])
    monkeypatch.setenv("ORC_ALLOW_DEMO", "1")
    assert cli.main(["check", "--json"]) == 0
    raw = capsys.readouterr().out
    doc = json.loads(raw)                                                         # çıktının tamamı JSON
    assert doc["exit_code"] == 0 and doc["status"] == "warning" and doc["mode"] == "development"
    keys = [x["key"] for x in doc["items"]]
    for k in ("settings", "migrations", "audit", "four_eyes", "checklist", "worker", "suggestions"):
        assert k in keys
    worker = next(x for x in doc["items"] if x["key"] == "worker")
    assert worker["level"] == "warning" and doc["operations"]["worker"]["state"] == "never"
    assert doc["checklist"]["total"] == 10 and "demo" in doc["checklist"]["missing"]
    assert doc["counts"]["fail"] == 0 and doc["counts"]["critical"] == 0
    assert not any(pw in raw for pw in PASSWORDS.values())
    # Bir işçi turu ve bir kritik öneri: durum kritik olur, çıkış kodu (hazırlık) değişmez.
    notify.run_once(setup["pool"], setup["s"], setup["channels"])
    with setup["pool"].connection() as conn:
        _suggest(conn, "orphan", "critical", "itsm")
        conn.commit()
    assert cli.main(["check", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "critical" and doc["exit_code"] == 0 and doc["counts"]["critical"] >= 1
    assert doc["operations"]["worker"]["state"] == "ok"
    assert {"key": "suggestion_critical", "level": "critical",
            "text": "Kritik öneri: Sahipsiz bağlantı · ITSM (Öneriler ekranı)"} in doc["items"]
    # Metin çıktısı aynı satırları gösterir; kritik satır "!!" ile.
    assert cli.main(["check"]) == 0
    text = capsys.readouterr().out
    assert "!! Kritik öneri: Sahipsiz bağlantı · ITSM (Öneriler ekranı)" in text
    assert "✓ Arka plan işçisi çalışıyor (son tur " in text
    assert text.rstrip().endswith(f"Hazır. İşletimde {doc['counts']['critical']} kritik durum var (!! satırları).")


def test_check_json_when_database_is_unreachable(monkeypatch, capsys):
    monkeypatch.setenv("ORC_MODE", "development")
    monkeypatch.setenv("ORC_DATABASE_URL", "postgresql://orc@127.0.0.1:1/orc?connect_timeout=2")
    assert cli.main(["check", "--json"]) == 2
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "critical" and doc["exit_code"] == 2
    assert doc["items"][-1] == {"key": "database", "level": "fail", "text": "Veritabanına bağlanılamadı: OperationalError"}
