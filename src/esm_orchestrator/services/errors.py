"""Servis hataları: HTTP durumu, makine kodu, Türkçe ileti (kullanıcıya gösterilir; iç ayrıntı içermez)."""
from __future__ import annotations

from typing import Any


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def not_found(what: str) -> ServiceError:
    return ServiceError(404, "not_found", f"{what} bulunamadı.")


def forbidden(message: str = "Bu işlem için yetkiniz yok.") -> ServiceError:
    return ServiceError(403, "forbidden", message)


def conflict(message: str) -> ServiceError:
    return ServiceError(409, "conflict", message)


def invalid(message: str, details: Any = None) -> ServiceError:
    return ServiceError(422, "invalid", message, details)
