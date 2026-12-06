"""Yerel geliştirme sunucusu: ``python -m esm_orchestrator.tools.dev`` → http://127.0.0.1:8095

PostgreSQL yönetici adresi ``ORC_DEV_PG`` ortam değişkeninden okunur (ör. postgresql://postgres:…@127.0.0.1/postgres).
``esm_orc_dev`` veritabanını açar, göçleri uygular, sentetik örnek veriyi bir kez yükler. Parolalar ve imza anahtarı
``.dev/`` altında 0600 dosyalara yazılır (depoya girmez); ekrana parola yazılmaz.
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DEV_DIR = Path(".dev")
DB_NAME = "esm_orc_dev"


def _write_secret(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(content)


def prepare(admin_url: str, db_name: str = DB_NAME) -> tuple[str, Path]:
    import psycopg
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from psycopg.rows import dict_row

    from ..store import migrate
    from .seed import seed

    parts = urlsplit(admin_url)
    url = urlunsplit(parts._replace(path="/" + db_name))
    with psycopg.connect(admin_url, autocommit=True) as admin:
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone():
            admin.execute(f'CREATE DATABASE "{db_name}"')
    key_file = DEV_DIR / "signing.pem"
    if not key_file.exists():
        key = Ed25519PrivateKey.generate()
        _write_secret(key_file, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
    with psycopg.connect(url, row_factory=dict_row) as conn:
        migrate.apply(conn)
        if not conn.execute("SELECT 1 FROM orc.user_account LIMIT 1").fetchone():
            passwords = {u: secrets.token_urlsafe(12) + "-Gel1" for u in ("yonetici", "demo.onayci")}
            seed(conn, passwords)
            _write_secret(DEV_DIR / "parolalar.txt", "".join(f"{u}: {p}\n" for u, p in passwords.items()).encode())
            conn.commit()
    return url, key_file


def main() -> int:
    admin_url = os.environ.get("ORC_DEV_PG")
    if not admin_url:
        print("ORC_DEV_PG ortam değişkenini PostgreSQL yönetici adresiyle verin "
              "(ör. postgresql://postgres:PAROLA@127.0.0.1:5432/postgres).", file=sys.stderr)
        return 2
    import uvicorn

    from ..api.app import create_app
    from ..config import Settings
    port = int(os.environ.get("ORC_DEV_PORT", "8095"))
    url, key_file = prepare(admin_url)
    settings = Settings(database_url=url, mode="development", public_url=f"http://127.0.0.1:{port}", allow_demo=True,
                        signing_key_file=str(key_file))
    print(f"Panel: http://127.0.0.1:{port}  ·  giriş bilgileri: {DEV_DIR / 'parolalar.txt'} (0600)", file=sys.stderr)
    uvicorn.run(create_app(settings), host="127.0.0.1", port=port, server_header=False, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
