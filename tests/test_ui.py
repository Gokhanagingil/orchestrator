"""Arayüz testleri.

1. Statik güvenlik denetimi (her zaman): arayüz kodunda HTML olarak yorumlanan atama, ``eval`` ve satır içi betik/biçim yok;
   dış kaynak yüklenmiyor.
2. Tarayıcı testi (ORC_TEST_PG ve Node + Playwright varsa): taze veritabanı, sentetik tohum, gerçek uvicorn sunucusu;
   ``tests/ui/smoke.mjs`` giriş, gezinme, sihirbaz → talep, demo onaycıyla dört göz, katılım analizi, klavye ve mobil
   taşmayı sınar.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from conftest import requires_pg

WEB = Path(__file__).resolve().parents[1] / "src" / "esm_orchestrator" / "web"
SMOKE = Path(__file__).resolve().parent / "ui" / "smoke.mjs"

FORBIDDEN_JS = [
    (re.compile(r"\.(innerHTML|outerHTML)\b"), "innerHTML/outerHTML"),
    (re.compile(r"insertAdjacentHTML"), "insertAdjacentHTML"),
    (re.compile(r"\beval\s*\("), "eval"),
    (re.compile(r"new\s+Function\s*\("), "new Function"),
    (re.compile(r"document\.write"), "document.write"),
    (re.compile(r"setTimeout\s*\(\s*['\"`]"), "metinle setTimeout"),
    (re.compile(r"\.setAttribute\(\s*['\"]on", ), "olay özniteliği"),
    (re.compile(r"\.style\s*=|\.setAttribute\(\s*['\"]style"), "satır içi biçim"),
    (re.compile(r"https?://(?!127\.0\.0\.1)"), "dış adres"),
    (re.compile(r"\bimport\s*\(\s*[^'\"]"), "değişkenle dinamik import"),
]


def test_ui_has_no_html_sinks_or_inline_code():
    files = sorted((WEB / "static" / "js").glob("*.js"))
    assert files, "arayüz kodu bulunamadı"
    problems = []
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("//", 1)[0] if not line.lstrip().startswith("//") else ""
            for rx, label in FORBIDDEN_JS:
                if rx.search(code):
                    problems.append(f"{f.name}:{n}: {label}")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html):
        problems.append("index.html: satır içi <script>")
    if re.search(r"\sstyle\s*=", html) or "<style" in html:
        problems.append("index.html: satır içi biçim")
    if re.search(r"\son[a-z]+\s*=", html):
        problems.append("index.html: olay özniteliği")
    if re.search(r"(src|href)=\"https?://", html):
        problems.append("index.html: dış kaynak")
    assert not problems, "\n".join(problems)


def test_ui_text_is_turkish_and_keyboard_friendly():
    """Kaba ama yararlı denetim: düğme/başlık metinleri İngilizce kalmamış, tablo satırları klavyeyle açılıyor."""
    js = "\n".join(f.read_text(encoding="utf-8") for f in (WEB / "static" / "js").glob("*.js"))
    for word in ("'Submit'", "'Cancel'", "'Delete'", "'Loading", "'Save'", "'Error'", "'Login'"):
        assert word not in js, f"İngilizce arayüz metni: {word}"
    assert "keydown" in js and "tabindex" in js
    assert 'lang="tr"' in (WEB / "index.html").read_text(encoding="utf-8")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _has_playwright() -> bool:
    """Playwright, test betiğinin dizininden çözülür (tests/ui/node_modules; yoksa NODE_PATH)."""
    if not shutil.which("node"):
        return False
    probe = subprocess.run(["node", "-e", "require('playwright')"], cwd=SMOKE.parent, capture_output=True, timeout=30,
                           check=False)
    return probe.returncode == 0


# CI'da ORC_REQUIRE_BROWSER=1: Playwright kurulamadıysa test sessizce atlanmaz, başarısız olur.
REQUIRE_BROWSER = os.environ.get("ORC_REQUIRE_BROWSER") == "1"


def _seed_version_migration(conn) -> None:
    """Test ortamında GRC grc_share_v2'yi de yayımlar (bir sütun kaldırılmış) ve ITSM'in v1'e etkin bir bağlantısı olur:
    tarayıcı testi sürüm geçişi ekranlarını gezer (ADR-0018). Bağlantı ajan uygulamış gibi yazılır; gerçek akış e2e'de."""
    import copy
    import json

    from esm_orchestrator.services import catalog
    from esm_orchestrator.tools.seed import grc_snapshot

    snap = grc_snapshot()
    v2 = copy.deepcopy(snap["shares"][0])
    v2["schema"] = "grc_share_v2"
    first = v2["objects"][0]
    removed = first["columns"].pop()["name"]
    snap["shares"].append(v2)
    grc_test = catalog.find_instance(conn, "grc", "test")
    catalog.ingest_snapshot(conn, "kurulum", grc_test["id"], snap)
    v1 = catalog.find_contract(conn, "grc", "test", "grc_share_v1")
    obj = next(o for o in v1["content"]["objects"] if o["name"] == first["name"])
    cols = [c["name"] for c in obj["columns"] if c["classification"] == "internal"][:3]
    cols += [removed] if removed not in cols else []
    spec = {"consumer": "itsm", "producer": "grc", "env": "test", "schema": "grc_share_v1",
            "selection": {obj["name"]: cols}, "local_schema": "grc", "reader_roles": ["itsm_app"], "connection_limit": 10,
            "auth": "scram", "purpose": "Olay ekranında ilgili riski göstermek (ITSM olay modülü)", "scope": {}}
    itsm_test = catalog.find_instance(conn, "itsm", "test")
    sid = conn.execute("INSERT INTO orc.subscription (consumer_instance, contract_id, status, spec, applied_spec, health, "
                       "created_by) VALUES (%s, %s, 'active', %s, %s, 'ok', 'kurulum') RETURNING id",
                       (itsm_test["id"], v1["id"], json.dumps(spec), json.dumps(spec))).fetchone()["id"]
    # Kullanım ölçümü (ADR-0020): üretici ajanı 3 gün önce okuma görmüş.
    conn.execute("INSERT INTO orc.subscription_usage (subscription_id, visible, sessions, last_read_at, observed_since) "
                 "VALUES (%s, true, 1, now() - interval '3 days', now() - interval '20 days')", (sid,))
    # Ajan istemci sertifikası (ADR-0021): ITSM test ajanı vekilin doğruladığı, adı eşleşen sertifikayla bağlanıyor.
    import secrets
    import uuid
    conn.execute("INSERT INTO orc.agent (id, instance_id, name, token_hash, token_hint, status, capabilities, created_by, "
                 "last_seen_at, token_issued_at, token_expires_at, client_cert_status, client_cert_cn, client_cert_seen_at) "
                 "VALUES (%s, %s, 'itsm-test', %s, 'abcd', 'active', %s, 'kurulum', now(), now(), now() + interval '90 days', "
                 "'bound', 'esm-agent.itsm.test', now())",
                 (uuid.uuid4(), itsm_test["id"], secrets.token_hex(32),
                  json.dumps({"consumer": True, "client_cert": {"cn": "esm-agent.itsm.test",
                                                                "not_after": "2099-01-01T00:00:00+00:00"}})))


@requires_pg
@pytest.mark.skipif(not REQUIRE_BROWSER and not _has_playwright(),
                    reason="Node ya da Playwright yok (tarayıcı testi atlandı; cd tests/ui && npm ci)")
def test_browser_smoke(orc_db, tmp_path):
    assert _has_playwright(), "ORC_REQUIRE_BROWSER=1 ama Playwright yok: cd tests/ui && npm ci && npx playwright install"
    import psycopg
    import uvicorn
    from psycopg.rows import dict_row

    from esm_orchestrator.api.app import create_app
    from esm_orchestrator.config import Settings
    from esm_orchestrator.tools.seed import seed

    passwords = {u: secrets.token_urlsafe(12) + "-Gel1" for u in ("yonetici", "demo.onayci")}
    with psycopg.connect(orc_db, row_factory=dict_row) as conn:
        seed(conn, passwords)
        _seed_version_migration(conn)
        conn.commit()

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    settings = Settings(database_url=orc_db, mode="development", public_url=base, allow_demo=True,
                        notify_interval_seconds=2)               # bildirim işçisi testte sık çalışsın
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started, "sunucu başlamadı"
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "BASE": base,
               "ADMIN_PW": passwords["yonetici"], "DEMO_PW": passwords["demo.onayci"]}
        for key in ("NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH", "SHOT_DIR"):
            if key in os.environ:
                env[key] = os.environ[key]
        run = subprocess.run(["node", str(SMOKE)], env=env, capture_output=True, text=True, timeout=300, check=False)
        output = run.stdout + run.stderr
        assert run.returncode == 0, output
        assert "TAMAM" in run.stdout
        for secret in passwords.values():
            assert secret not in output, "parola test çıktısına sızdı"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
