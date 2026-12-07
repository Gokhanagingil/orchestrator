"""Paylaşımlı deneme sınırı (ADR-0016). Sayaç PostgreSQL'dedir; birden çok orkestratör örneği aynı sınırı uygular.

Kova (token bucket) mantığı, satır başına tek zaman damgasıyla (GCRA): başta ``limit`` deneme hakkı vardır; her
``window / limit`` saniyede bir hak geri gelir. Uzun dönemde pencere başına en çok ``limit`` deneme geçer. Karar tek
SQL deyimindedir (``INSERT … ON CONFLICT DO UPDATE … WHERE``); satır kilidi aynı anahtardaki eşzamanlı istekleri
sıraya koyar, iki örnek aynı hakkı iki kez kullanamaz.
"""
from __future__ import annotations

import ipaddress
import math
from datetime import timedelta
from typing import Any

SCOPES = ("login", "password_change")

_HIT = ("INSERT INTO orc.rate_limit AS r (scope, key, tat) VALUES (%(scope)s, %(key)s, now() + %(step)s) "
        "ON CONFLICT (scope, key) DO UPDATE SET tat = greatest(r.tat, now()) + %(step)s "
        "WHERE greatest(r.tat, now()) - now() <= %(burst)s "
        "RETURNING tat")
_WAIT = ("SELECT extract(epoch FROM greatest(tat, now()) - now() - %(burst)s) AS wait "
         "FROM orc.rate_limit WHERE scope = %(scope)s AND key = %(key)s")


def client_key(ip: str) -> str:
    """İstemci adresinden sınır anahtarı. IPv6'da /64 ağı tek istemci sayılır (bir saldırgan bütün /64'ü kullanabilir);
    IPv4 eşlemeli IPv6 adresi IPv4'e çevrilir. Çözülemeyen değer olduğu gibi (kısaltılarak) kullanılır."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return (ip or "bilinmiyor").strip()[:64] or "bilinmiyor"
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def hit(conn: Any, scope: str, key: str, *, limit: int, window_seconds: int) -> int | None:
    """Bir deneme say. İzin varsa None, yoksa yeniden denemeden önce beklenecek saniye (en az 1).

    Çağıranın işlemi içinde çalışır: istek kaydedilince (commit) sayılır. Reddedilen deneme hakkı tüketmez, bekleme
    süresini uzatmaz. Sınıra dayanan biri her ``window / limit`` saniyede bir deneme yapabilir, fazlasını değil.
    """
    if scope not in SCOPES:
        raise ValueError(f"bilinmeyen kapsam: {scope}")
    if limit < 1 or window_seconds < 1:
        raise ValueError("limit ve pencere pozitif olmalı")
    step = timedelta(seconds=window_seconds / limit)
    params = {"scope": scope, "key": key[:100], "step": step, "burst": timedelta(seconds=window_seconds) - step}
    if conn.execute(_HIT, params).fetchone() is not None:
        return None
    row = conn.execute(_WAIT, params).fetchone()
    wait = float(row["wait"]) if row and row["wait"] is not None else 1.0
    return max(1, math.ceil(wait))


def purge(conn: Any) -> int:
    """Hakkı tamamen dolmuş satırları sil (durumu yeni anahtarla aynı). Arka plan işçisi her turda çağırır."""
    return conn.execute("DELETE FROM orc.rate_limit WHERE tat < now()").rowcount
