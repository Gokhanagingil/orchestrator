"""Basit, süreç içi kayan pencere sınırlayıcı (giriş denemeleri için IP başına). Hesap kilidi ayrıca veritabanındadır;
birden çok örnekte çalışırken bu sınır örnek başınadır (YOL_HARITASI: paylaşımlı sınır)."""
from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindow:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self._hits) > 10000:          # bellek sınırı: eski anahtarları at
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window][:5000]:
                    del self._hits[k]
            return True
