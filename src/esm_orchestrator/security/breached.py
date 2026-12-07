"""Sızmış parola denetimi (ASVS 2.1.7; ADR-0015). Dış servise istek yoktur: kurumun indirip sunucuya koyduğu, SHA-1
özetine göre sıralı liste dosyasında ikili arama yapılır.

Biçim: her satırda 40 karakter büyük harfli onaltılık SHA-1 özeti, isteğe bağlı ``:sayı`` eki (Have I Been Pwned
"ordered by hash" biçimi), satır sonu ``\\n`` ya da ``\\r\\n``. Dosya çok büyük olabilir (on gigabaytlar); okunan yalnız
O(log n) satırdır, bellek kullanımı sabittir. Parolanın kendisi ya da özeti günlüğe, hataya ya da başka yere yazılmaz.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import BinaryIO

LINE = re.compile(rb"^[0-9A-F]{40}(:\d+)?\r?\n?$")
SAMPLE_LINES = 200


class BreachedListError(ValueError):
    """Liste dosyası okunamıyor ya da biçimi beklenen gibi değil."""


def _digest(password: str) -> bytes:
    # SHA-1 burada güvenlik özeti değil, listenin anahtar biçimidir (liste SHA-1 ile yayımlanır).
    return hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest().upper().encode("ascii")


def _key_at(f: BinaryIO, pos: int) -> bytes:
    """``pos`` konumunda ya da ondan sonra başlayan ilk tam satırın özeti; dosya sonunda boş."""
    if pos == 0:
        f.seek(0)
    else:
        f.seek(pos - 1)
        f.readline()                           # satırın ortasındaysak bir sonraki satırın başına geç
    return f.readline()[:40]


class BreachedList:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        try:
            self.size = self.path.stat().st_size
            with self.path.open("rb") as f:
                head = [f.readline() for _ in range(SAMPLE_LINES)]
        except OSError as exc:
            raise BreachedListError(f"Sızmış parola listesi okunamadı: {path}") from exc
        head = [ln for ln in head if ln]
        if not head or not all(LINE.match(ln) for ln in head):
            raise BreachedListError("Sızmış parola listesi biçimi beklenen gibi değil: satır başına büyük harfli SHA-1 "
                                    "özeti (isteğe bağlı :sayı).")
        keys = [ln[:40] for ln in head]
        if keys != sorted(keys):
            raise BreachedListError("Sızmış parola listesi özete göre sıralı değil (\"ordered by hash\" sürümünü indirin).")

    def contains(self, password: str) -> bool:
        target = _digest(password)
        try:
            with self.path.open("rb") as f:
                lo, hi = 0, os.fstat(f.fileno()).st_size    # dosya yerinde güncellenmiş olabilir
                while lo < hi:                 # _key_at(p) p ile azalmaz: hedeften küçük olmayan ilk satırı ara
                    mid = (lo + hi) // 2
                    key = _key_at(f, mid)
                    if not key or key >= target:
                        hi = mid
                    else:
                        lo = mid + 1
                return _key_at(f, lo) == target
        except OSError as exc:
            raise BreachedListError("Sızmış parola listesi okunamadı.") from exc
