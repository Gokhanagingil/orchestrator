"""Paylaşımlı deneme sınırı (ADR-0016, PostgreSQL): iki orkestratör örneği aynı sayacı kullanır, eşzamanlı istekte hak
iki kez kullanılmaz, hak zamanla geri gelir, eski satır temizlenir, parola değiştirme denemesi de sınırlıdır."""
from __future__ import annotations

import threading

import pytest

from conftest import requires_pg

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from fastapi.testclient import TestClient  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.api.app import create_app  # noqa: E402
from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.security import ratelimit  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402
from test_api import ADMIN_PW, BASE, login, seed  # noqa: E402


@pytest.fixture
def two_instances(orc_db):
    """Aynı veritabanına bağlı iki ayrı orkestratör örneği (ayrı bağlantı havuzları, ayrı uygulama nesneleri)."""
    seed(orc_db)
    pools = [make_pool(orc_db, min_size=1, max_size=4) for _ in range(2)]
    settings = Settings(database_url=orc_db, mode="development", public_url=BASE, allow_demo=True,
                        login_attempts_per_ip=4, login_window_seconds=300, lockout_threshold=3, lockout_minutes=15,
                        notify_interval_seconds=0)
    clients = [TestClient(create_app(settings, p), base_url=BASE) for p in pools]
    yield {"url": orc_db, "clients": clients, "pools": pools}
    for p in pools:
        p.close()


def _attempt(c: TestClient):
    return c.post("/api/session", json={"username": "olmayan.kisi", "password": "yanlis-parola"})


def test_login_limit_is_shared_between_instances(two_instances):
    a, b = two_instances["clients"]
    codes = [_attempt(c).status_code for c in (a, b, a, b)]
    assert codes == [401, 401, 401, 401]                       # sınır 4: iki örnek toplam 4 deneme
    for c in (a, b):                                           # beşinci deneme hangi örneğe gelirse gelsin reddedilir
        r = _attempt(c)
        assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(r.headers["Retry-After"]) <= 75          # 300 sn / 4 = 75 sn'de bir hak geri gelir
    # Doğru parola da aynı istemciden reddedilir (sınır kimlik doğrulamadan önce).
    assert a.post("/api/session", json={"username": "yonetici", "password": ADMIN_PW}).status_code == 429
    with psycopg.connect(two_instances["url"], row_factory=dict_row) as conn:
        rows = conn.execute("SELECT scope, key FROM orc.rate_limit").fetchall()
        failed = conn.execute("SELECT count(*) AS n FROM orc.audit_event WHERE action = 'login_failed'").fetchone()
    assert rows == [{"scope": "login", "key": "testclient"}]
    assert failed["n"] == 4                                    # reddedilen istek kimlik doğrulamaya hiç ulaşmadı


def test_right_returns_with_time_and_purge(two_instances):
    a, _b = two_instances["clients"]
    url = two_instances["url"]
    for _ in range(4):
        _attempt(a)
    assert _attempt(a).status_code == 429
    with psycopg.connect(url) as conn:                         # 80 sn geçmiş gibi: bir hak geri geldi, iki değil
        conn.execute("UPDATE orc.rate_limit SET tat = tat - interval '80 seconds'")
    assert _attempt(a).status_code == 401
    assert _attempt(a).status_code == 429
    with psycopg.connect(url, row_factory=dict_row) as conn:
        conn.execute("INSERT INTO orc.rate_limit (scope, key, tat) VALUES ('login', '10.9.9.9', now() - interval '1 s')")
        assert ratelimit.purge(conn) == 1                       # yalnız hakkı dolmuş satır silinir
        assert conn.execute("SELECT key FROM orc.rate_limit").fetchall() == [{"key": "testclient"}]


def test_concurrent_hits_never_exceed_limit(two_instances):
    """İki havuzdan aynı anda 40 deneme: tam olarak sınır kadar geçer (satır kilidi, tek deyimde karar)."""
    pools = two_instances["pools"]
    allowed: list[bool] = []
    lock = threading.Lock()
    start = threading.Barrier(8)

    def worker(i: int) -> None:
        start.wait()
        for _ in range(5):
            with pools[i % 2].connection() as conn:
                ok = ratelimit.hit(conn, "login", "10.0.0.7", limit=6, window_seconds=600) is None
            with lock:
                allowed.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(allowed) == 40 and sum(allowed) == 6


def test_password_change_attempts_are_limited_per_user(two_instances):
    a, b = two_instances["clients"]
    login(a, "yonetici", ADMIN_PW)
    login(b, "yonetici", ADMIN_PW)
    body = {"current": "tahmin-edilen-parola", "new": "Yepyeni-Guclu-Parola-2026!"}
    codes = [c.post("/api/session/password", json=body).status_code for c in (a, b, a)]
    assert codes == [400, 400, 400]                            # eşik 3: hatalı deneme sayıldı (işlem kaydedildi)
    r = b.post("/api/session/password", json={**body, "current": ADMIN_PW})
    assert r.status_code == 429 and "Retry-After" in r.headers  # doğru parola da sınırdan sonra reddedilir
    with psycopg.connect(two_instances["url"], row_factory=dict_row) as conn:
        events = conn.execute("SELECT actor, detail FROM orc.audit_event WHERE action = 'password_change_failed'"
                              ).fetchall()
        key = conn.execute("SELECT key FROM orc.rate_limit WHERE scope = 'password_change'").fetchone()
    assert len(events) == 3 and all(e["actor"] == "yonetici" for e in events)
    assert "tahmin" not in str(events)                         # parola izde yok
    assert key == {"key": "yonetici"}
