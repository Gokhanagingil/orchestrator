"""Gezilebilir tanıtım sürümünü üretir: gerçek arayüz + gerçek sunucudan kaydedilmiş yanıtlar (sentetik veri).

Ne yapar:
1. Geçici bir veritabanı açar, göçleri ve sentetik tohumu (`tools.seed`, test sürüm geçişi tohumu) uygular.
2. Gerçek sunucuyu yerelde çalıştırır; tarayıcı testini (`tests/ui/smoke.mjs`) koşar ki denetim izi, bildirim ve
   geçmiş dolu olsun; sonra `crawl.mjs` iki kullanıcıyla (yonetici, demo.onayci) bütün ekranları gezip okumaları kaydeder.
3. Veritabanını siler. Kayıtta sır aranır (parolalar, özetler, anahtarlar); CSRF belirteci boşaltılır.
4. Çıktı klasörüne `index.html`, `data.json`, `static/` yazar. Klasör herhangi bir statik sunucuda ya da claude.ai
   artifact olarak açılır; `/api/` istekleri `demo.js` tarafından kayıttan yanıtlanır, yazmalar reddedilir.

Kullanım (PostgreSQL, Node ve Playwright gerekir; tarayıcı testinin ortamıyla aynı):
    ORC_TEST_PG=postgresql://postgres:...@127.0.0.1:5432/postgres .venv/bin/python tools/demo/build.py ÇIKTI_KLASÖRÜ

Ürün imajına girmez; yalnız tanıtım içindir.
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "tests"), str(REPO / "src")]

import psycopg  # noqa: E402
import uvicorn  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.api.app import create_app  # noqa: E402
from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.store import migrate  # noqa: E402
from esm_orchestrator.tools.seed import seed  # noqa: E402
from test_ui import _free_port, _seed_version_migration  # noqa: E402

USERS = ("yonetici", "demo.onayci")


def record(admin_url: str, out: Path) -> tuple[dict, list[str]]:
    """Taze veritabanında sunucuyu çalıştırır, ekranları gezer.

    Kaydı ({kullanıcı: {"YÖNTEM yol": {s, b}}}) ve sır taramasında aranacak parolaları döner.
    """
    name = "orc_demo_" + secrets.token_hex(4)
    with psycopg.connect(admin_url, autocommit=True) as a:
        a.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = admin_url.rsplit("/", 1)[0] + "/" + name
    server = None
    try:
        with psycopg.connect(url) as conn:
            migrate.apply(conn)
        pw = {u: secrets.token_urlsafe(12) + "-Gel1" for u in USERS}
        with psycopg.connect(url, row_factory=dict_row) as conn:
            seed(conn, pw)
            _seed_version_migration(conn)
            conn.commit()
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        settings = Settings(database_url=url, mode="development", public_url=base, allow_demo=True,
                            notify_interval_seconds=2)
        server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        while not server.started:
            time.sleep(0.1)
        node = shutil.which("node")
        if not node:
            sys.exit("node bulunamadı (tarayıcı testinin ortamı gerekir).")
        keep = ("PATH", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH")
        env = {**{k: os.environ[k] for k in keep if k in os.environ}, "HOME": tempfile.gettempdir(), "BASE": base,
               "ADMIN_PW": pw["yonetici"], "DEMO_PW": pw["demo.onayci"]}
        # Yalnız depodaki iki betik çalışır; argümanlar dışarıdan gelmez.
        run = subprocess.run([node, str(REPO / "tests/ui/smoke.mjs")], env=env,  # noqa: S603
                             capture_output=True, text=True, timeout=600)
        if run.returncode:
            sys.exit(f"tarayıcı testi başarısız:\n{run.stdout[-1500:]}\n{run.stderr[-1500:]}")
        time.sleep(3)  # bildirim işçisi bir tur dönsün
        raw = out / "kayit.json"
        run = subprocess.run([node, str(HERE / "crawl.mjs")], env={**env, "OUT": str(raw)},  # noqa: S603
                             capture_output=True, text=True, timeout=900)
        if run.returncode:
            sys.exit(f"gezinti kaydı başarısız:\n{run.stdout[-1500:]}\n{run.stderr[-1500:]}")
        print(run.stdout.strip())
        rec = json.loads(raw.read_text(encoding="utf-8"))
        raw.unlink()
        return rec, list(pw.values())
    finally:
        if server:
            server.should_exit = True
        with psycopg.connect(admin_url, autocommit=True) as a:
            a.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def scrub(rec: dict) -> list[str]:
    """Oturum yanıtlarındaki CSRF belirtecini boşaltır; boşaltılan değerleri döner (sır taramasında aranır)."""
    gone = []
    for store in rec.values():
        for hit in store.values():
            body = hit.get("b")
            if isinstance(body, dict) and isinstance(body.get("csrf"), str):
                gone.append(body["csrf"])
                body["csrf"] = "tanitim"
    return gone


def assemble(rec: dict, out: Path) -> Path:
    """Kaydı ve arayüz dosyalarını çıktı klasörüne yazar."""
    rows = [{"u": u, "k": k, "s": v["s"], "b": v["b"]} for u, store in rec.items() for k, v in store.items()]
    data = "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n]\n"
    (out / "data.json").write_text(data, encoding="utf-8")
    static = REPO / "src/esm_orchestrator/web/static"
    shutil.copytree(static, out / "static", dirs_exist_ok=True)
    shutil.copy(HERE / "demo.js", out / "static/demo.js")
    shutil.copy(HERE / "demo.css", out / "static/demo.css")
    shutil.copy(HERE / "index.html", out / "index.html")
    return out / "data.json"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    admin_url = os.environ.get("ORC_TEST_PG")
    if not admin_url:
        sys.exit("ORC_TEST_PG gerekli (geçici veritabanı açabilen bağlantı).")
    out = Path(sys.argv[1]).resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f"Çıktı klasörü boş olmalı: {out}")
    out.mkdir(parents=True, exist_ok=True)
    rec, passwords = record(admin_url, out)
    tokens = scrub(rec)
    data = assemble(rec, out).read_text(encoding="utf-8")
    for needle in (*passwords, *tokens, "scrypt$", "SCRAM-SHA-256$", "password_hash", "BEGIN PRIVATE"):
        if needle in data:
            shutil.rmtree(out)
            sys.exit(f"Kayıtta sır bulundu ({needle[:6]}…); çıktı silindi.")
    print(f"Tanıtım hazır: {out} ({len(data) // 1024} KB kayıt, {sum(len(s) for s in rec.values())} yanıt)")


if __name__ == "__main__":
    main()
