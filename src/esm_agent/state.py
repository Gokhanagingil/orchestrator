"""Ajanın yerel durumu (SQLite, 0600): uygulanan iş numaraları (tekrar koruması) ve yenilemede bekletilen parola.

Bekletilen parola, kimlik yenilemenin "hazırlık" ile "tamamlama" aşamaları arasında yalnız bu dosyada durur (aynı
sunucudaki veritabanı da parolayı kullanıcı eşlemesinde tutar); tamamlamada silinir.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any


class State:
    def __init__(self, directory: str) -> None:
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        path = d / "state.db"
        new = not path.exists()
        self.db = sqlite3.connect(path, isolation_level=None)
        if new:
            os.chmod(path, 0o600)
        self.db.execute("CREATE TABLE IF NOT EXISTS applied (job_id TEXT PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, "
                        "ok INTEGER NOT NULL, result TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS staged (key TEXT PRIMARY KEY, password TEXT NOT NULL, "
                        "at TEXT DEFAULT CURRENT_TIMESTAMP)")

    def applied(self, job_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT ok, result FROM applied WHERE job_id = ?", (job_id,)).fetchone()
        return {"ok": bool(row[0]), **json.loads(row[1])} if row else None

    def record(self, job_id: str, ok: bool, result: dict[str, Any]) -> None:
        self.db.execute("INSERT OR REPLACE INTO applied (job_id, ok, result) VALUES (?, ?, ?)",
                        (job_id, int(ok), json.dumps(result)))

    def stage(self, key: str, password: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO staged (key, password) VALUES (?, ?)", (key, password))

    def staged(self, key: str) -> str | None:
        row = self.db.execute("SELECT password FROM staged WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def drop_staged(self, key: str) -> None:
        self.db.execute("DELETE FROM staged WHERE key = ?", (key,))

    def close(self) -> None:
        self.db.close()
