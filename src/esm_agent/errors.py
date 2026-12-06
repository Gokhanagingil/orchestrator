"""Hata sınıflandırma: veritabanı ve FDW hatalarını orkestratörün anladığı kodlara çevirir (sır ve iç ayrıntı içermez)."""
from __future__ import annotations

import re

import psycopg


class AgentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


_PW = re.compile(r"(password|parola)\s*[=:]\s*\S+", re.I)


def _short(text: str) -> str:
    first = " ".join(str(text).split())
    return _PW.sub(r"\1=[gizli]", first)[:400]


def classify(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, AgentError):
        return exc.code, _short(exc.message)
    if isinstance(exc, psycopg.Error):
        state = getattr(exc, "sqlstate", None) or ""
        msg = str(exc)
        low = msg.lower()
        if "password authentication failed" in low or state in ("28P01", "28000"):
            code = "auth"
        elif "no pg_hba.conf entry" in low:
            code = "pg_hba"
        elif "certificate" in low or ("ssl" in low and ("verify" in low or "handshake" in low)):
            code = "tls"
        elif state.startswith("08") or "could not connect" in low or "connection refused" in low:
            code = "network"
        elif state == "42501":
            code = "permission"
        elif state in ("42P01", "42703", "42883", "42704"):
            code = "contract"
        elif state == "57014":
            code = "timeout"
        elif state == "2BP01":
            code = "dependent_objects"
        else:
            code = "internal"
        return code, _short(msg)
    return "internal", type(exc).__name__
