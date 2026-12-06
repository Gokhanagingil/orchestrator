"""Orkestratörün kendi veritabanı bağlantı havuzu (uygulama veritabanlarına bağlanılmaz; ADR-0002)."""
from __future__ import annotations

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def make_pool(url: str, *, min_size: int = 1, max_size: int = 10, open_now: bool = True) -> ConnectionPool:
    return ConnectionPool(url, min_size=min_size, max_size=max_size, open=open_now, name="orc",
                          kwargs={"row_factory": dict_row, "application_name": "esm-orchestrator",
                                  "options": "-c statement_timeout=15000 -c idle_in_transaction_session_timeout=60000",
                                  "connect_timeout": 10})
