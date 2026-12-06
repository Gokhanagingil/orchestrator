"""Abonelik doğrulaması (ADR-0004, ADR-0006). Sonuç: kod, önem, alan ve Türkçe ileti. Hata varsa talep gönderilemez."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import names
from .model import AUTH_METHODS, Contract, Instance, Subscription
from .ops import _TYPE

MIN_PURPOSE = 20
PERSONAL_PURPOSE = 40


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str        # error | warning
    message: str
    field: str = ""


def _err(code: str, message: str, field: str = "") -> Issue:
    return Issue(code, "error", message, field)


def _warn(code: str, message: str, field: str = "") -> Issue:
    return Issue(code, "warning", message, field)


def validate(sub: Subscription, contract: Contract | None, consumer: Instance | None, producer: Instance | None,
             others: list[Subscription] | None = None) -> list[Issue]:
    """Aboneliği sözleşme ve örneklere karşı denetler. ``others``: aynı tüketici örneğindeki öteki etkin abonelikler."""
    out: list[Issue] = []
    if not names.is_app_key(sub.consumer) or not names.is_app_key(sub.producer):
        out.append(_err("app_key", "Uygulama anahtarı geçersiz."))
    if sub.consumer == sub.producer:
        out.append(_err("self", "Bir uygulama kendi verisine FDW ile bağlanmaz; kendi veritabanını doğrudan okur."))
    if consumer is None:
        out.append(_err("consumer_instance", f"{sub.consumer} uygulamasının {sub.env} ortamında kayıtlı veritabanı yok.",
                        "consumer"))
    if producer is None:
        out.append(_err("producer_instance", f"{sub.producer} uygulamasının {sub.env} ortamında kayıtlı veritabanı yok.",
                        "producer"))
    if consumer and producer and consumer.env != producer.env:     # ADR-0006: panelden kapatılamaz
        out.append(_err("env_mix", "Test ve üretim karışmaz: tüketici ve üretici aynı ortamda olmalı.", "env"))
    if consumer and producer and consumer.is_production != producer.is_production:
        out.append(_err("env_mix", "Üretim bayrağı farklı iki ortam bağlanamaz.", "env"))
    if contract is None:
        out.append(_err("contract", "Sözleşme bulunamadı; üretici paylaşım şemasını yayınlamamış olabilir.", "schema"))
        return out
    if contract.status not in ("published", "deprecated"):
        out.append(_err("contract_status", f"Sözleşme yayında değil (durum: {contract.status}).", "schema"))
    if contract.status == "deprecated":
        out.append(_warn("contract_deprecated", f"{contract.schema} kullanımdan kalkıyor; yeni bağlantı için yeni sürümü "
                         "seçin.", "schema"))
    if not sub.selection:
        out.append(_err("selection_empty", "En az bir görünüm ve sütun seçin.", "selection"))
    personal: list[str] = []
    for obj_name, cols in sub.selection.items():
        obj = contract.object(obj_name)
        if obj is None:
            out.append(_err("object_missing", f"{obj_name}: sözleşmede böyle bir görünüm yok.", "selection"))
            continue
        if not cols:
            out.append(_err("columns_empty", f"{obj_name}: en az bir sütun seçin.", "selection"))
        if len(set(cols)) != len(cols):
            out.append(_err("columns_dup", f"{obj_name}: aynı sütun iki kez seçilmiş.", "selection"))
        for col_name in cols:
            col = obj.column(col_name)
            if col is None:
                out.append(_err("column_missing", f"{obj_name}.{col_name}: sözleşmede yok.", "selection"))
                continue
            if col.classification == "restricted":
                out.append(_err("restricted", f"{obj_name}.{col_name}: kısıtlı veri FDW ile paylaşılmaz.", "selection"))
            elif col.classification == "personal":
                personal.append(f"{obj_name}.{col_name}")
            if not _TYPE.match(col.data_type):
                out.append(_err("type", f"{obj_name}.{col_name}: tip ({col.data_type}) PostgreSQL'in yerleşik tipi değil; "
                                "üretici sözleşmede yerleşik tip kullanmalı.", "selection"))
    purpose = (sub.purpose or "").strip()
    if len(purpose) < MIN_PURPOSE:
        out.append(_err("purpose", f"Amaç en az {MIN_PURPOSE} karakter olmalı: hangi ekran ya da süreç, ne için okuyor?",
                        "purpose"))
    elif personal and len(purpose) < PERSONAL_PURPOSE:
        out.append(_err("purpose_personal", "Kişisel veri seçildi; amaç daha ayrıntılı olmalı "
                        f"(en az {PERSONAL_PURPOSE} karakter, KVKK ölçülülük ilkesi).", "purpose"))
    if personal:
        out.append(_warn("personal", "Kişisel veri: " + ", ".join(personal[:6]) + (" …" if len(personal) > 6 else "")
                         + ". Güvenlik onayı gerekir.", "selection"))
    if not names.is_ident(sub.local_schema) or sub.local_schema in names.RESERVED_SCHEMAS:
        out.append(_err("local_schema", "Yerel şema adı geçersiz (küçük harf, rakam, alt çizgi; public olamaz).",
                        "local_schema"))
    for other in others or []:
        if other.local_schema == sub.local_schema and (other.producer, other.schema) != (sub.producer, sub.schema):
            out.append(_err("local_schema_taken", f"{sub.local_schema} şeması bu uygulamada başka bir bağlantıda "
                            f"({other.producer}.{other.schema}) kullanılıyor.", "local_schema"))
    if not sub.reader_roles:
        out.append(_err("reader_roles", "Yabancı tabloları okuyacak uygulama rolünü girin (ör. tedarik_app).",
                        "reader_roles"))
    for role in sub.reader_roles:
        if not names.is_ident(role) or role in names.RESERVED_ROLES:
            out.append(_err("reader_role", f"{role}: geçersiz ya da ayrılmış rol.", "reader_roles"))
    if not 1 <= sub.connection_limit <= 200:
        out.append(_err("connection_limit", "Bağlantı sınırı 1–200 olmalı.", "connection_limit"))
    if sub.auth not in AUTH_METHODS:
        out.append(_err("auth", "Kimlik doğrulama yöntemi scram ya da cert olmalı.", "auth"))
    if sub.auth == "cert":
        paths = sub.cert_paths or {}
        bad = [k for k in ("sslcert", "sslkey") if not re.fullmatch(r"/[A-Za-z0-9._/-]{1,250}", str(paths.get(k, "")))
               or ".." in str(paths.get(k, ""))]
        if bad:
            out.append(_err("cert_paths", "Sertifika yönteminde tüketici sunucusundaki sertifika ve anahtar dosya yolları "
                            "gerekli.", "cert_paths"))
        out.append(_warn("cert_superuser", "Sertifika yöntemi tüketici veritabanında süper kullanıcı işlemi ister "
                         "(ADR-0003); ajan yerel bağlantısı süper kullanıcı değilse iş DBA'ya düşer.", "auth"))
    if producer and producer.adapter == "evren" and sub.scope:
        allowed = {"classes", "customers", "retired", "provider"}
        extra = sorted(set(sub.scope) - allowed)
        if extra:
            out.append(_err("scope", f"Evren kapsamında bilinmeyen alan: {', '.join(extra)}", "scope"))
    if producer and producer.endpoint.sslmode in ("disable",):
        out.append(_err("tls", "Üretici bağlantısında TLS kapalı; FDW bağlantısı şifresiz olamaz.", "producer"))
    elif producer and producer.is_production and producer.endpoint.sslmode == "require":
        out.append(_warn("tls_verify", "Üretimde sertifika doğrulanmıyor (sslmode=require); verify-full önerilir.",
                         "producer"))
    return out


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
