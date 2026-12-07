"""Ajanın yerel değişmezleri (ADR-0002). İmzalı plan bile bunları aşamaz: ele geçmiş bir orkestratör ajanın sınırları
dışında bir şey yaptıramaz.

- Tüketici: yalnız ``esm_`` önekli ve ajanın işaretlediği yabancı sunucular, yalnız işaretli (yönetilen) şemalar, yalnız
  ayarda izin verilen okuyucu rollere eşleme ve okuma yetkisi; var olan normal tabloya dokunulmaz.
- Üretici: yalnız ayardaki önekli ve ajanın işaretlediği giriş rolleri; ayrıcalıklı role dokunulmaz; yalnız ayarda
  izin verilen paylaşım şemaları; yetki yalnız SELECT (SQL şablonu başka yetki üretmez). Ajanın kendisi giriş rolüne
  INHERIT (16+'da SET FALSE) üye olur: yalnız oturum zamanlarını görmek için (ADR-0020); yeni yetki kazanmaz.
- Ortam ve uygulama, ajanın kendi ayarıyla aynı olmalı.
"""
from __future__ import annotations

import fnmatch
from typing import Any

from esm_orchestrator.core import names

from . import localdb
from .config import AgentConfig
from .errors import AgentError

CONSUMER_OPS = {"fdw_server", "fdw_credential", "managed_schema", "foreign_table", "drop_foreign_table", "grant_select",
                "drop_server", "probe"}
GENERIC_PRODUCER_OPS = {"share_role", "share_grant", "share_disable"}
EVREN_OPS = {"evren_consumer", "evren_consumer_remove"}


def _deny(message: str) -> AgentError:
    return AgentError("invariant", message)


def check_envelope(cfg: AgentConfig, payload: dict[str, Any]) -> None:
    # Aynı anahtarla imzalanan güven bildirimi iş yerine geçemez (ve tersi: bkz. keys.apply_statement).
    if payload.get("kind") == "trust" or not isinstance(payload.get("job_id"), str) \
            or not isinstance(payload.get("ops"), list):
        raise _deny("Zarf bir iş değil.")
    if payload.get("app") != cfg.app or payload.get("env") != cfg.env:
        raise _deny(f"İş başka bir uygulama ya da ortam için ({payload.get('app')} · {payload.get('env')}).")


def check_side(cfg: AgentConfig, op: dict[str, Any]) -> None:
    kind = op["op"]
    if kind in CONSUMER_OPS and not cfg.consumer_enabled:
        raise _deny("Bu ajanda tüketici görevi kapalı.")
    if kind in GENERIC_PRODUCER_OPS | EVREN_OPS and not cfg.producer.enabled:
        raise _deny("Bu ajanda üretici görevi kapalı.")
    if kind in GENERIC_PRODUCER_OPS and cfg.producer.adapter != "generic":
        raise _deny("Bu üretici Evren bağdaştırıcısıyla çalışır; genel rol işlemi kabul edilmez.")
    if kind in EVREN_OPS and cfg.producer.adapter != "evren":
        raise _deny("Evren işlemi yalnız Evren bağdaştırıcılı ajanda uygulanır.")


def _managed_schema(conn: Any, schema: str) -> None:
    info = localdb.schema(conn, schema)
    if not info["exists"]:
        raise _deny(f"{schema} şeması yok.")
    if not info["managed"]:
        raise _deny(f"{schema} şemasını orkestratör yönetmiyor; içine dokunulmaz.")


def _reader(cfg: AgentConfig, role: str) -> None:
    if role not in cfg.reader_roles:
        raise _deny(f"{role} rolü ajan ayarındaki okuyucu rollerde yok.")


def _share_schema(cfg: AgentConfig, schema: str) -> None:
    if names.share_version(schema) is None or not any(fnmatch.fnmatchcase(schema, p) for p in cfg.producer.share_schemas):
        raise _deny(f"{schema} ajan ayarında izin verilen paylaşım şemalarından değil.")


def _share_role(cfg: AgentConfig, conn: Any, role: str, must_exist: bool) -> dict[str, Any]:
    if not role.startswith(cfg.producer.role_prefix):
        raise _deny(f"{role} rolü {cfg.producer.role_prefix} önekiyle başlamıyor.")
    info = localdb.role(conn, role)
    if info["exists"] and (info["privileged"] or not info["managed"]):
        raise _deny(f"{role} rolünü ajan açmamış ya da ayrıcalıklı; dokunulmaz.")
    if must_exist and not info["exists"]:
        raise _deny(f"{role} rolü yok.")
    return info


def check_op(cfg: AgentConfig, conn: Any, op: dict[str, Any]) -> None:
    """İşlem uygulanmadan hemen önce (aynı işlem içinde, önceki işlemlerin etkisi görünürken) çağrılır."""
    kind = op["op"]
    if kind in ("fdw_server", "drop_server"):
        srv = localdb.server(conn, op["server"])
        if srv is not None and not srv["managed"]:
            raise _deny(f"{op['server']} sunucusunu ajan açmamış; dokunulmaz.")
        if kind == "drop_server":
            _reader(cfg, op["local_role"])
    elif kind == "fdw_credential":
        _reader(cfg, op["local_role"])
        srv = localdb.server(conn, op["server"])
        if srv is None or not srv["managed"]:
            raise _deny(f"{op['server']} yönetilen bir yabancı sunucu değil.")
    elif kind == "managed_schema":
        info = localdb.schema(conn, op["schema"])
        if info["exists"] and not info["managed"]:
            raise _deny(f"{op['schema']} şeması uygulamanın kendi şeması; orkestratör başka bir yerel şema adı kullanmalı.")
    elif kind in ("foreign_table", "drop_foreign_table", "grant_select", "probe"):
        _managed_schema(conn, op["schema"])
        name = op.get("name") or op.get("table")
        rel = localdb.relation(conn, op["schema"], name)
        if rel is not None and (rel["relkind"] != "f" or not (rel["server"] or "").startswith(names.SERVER_PREFIX)):
            raise _deny(f"{op['schema']}.{name} yönetilen bir yabancı tablo değil; dokunulmaz.")
        if kind == "foreign_table":
            srv = localdb.server(conn, op["server"])
            if srv is None or not srv["managed"]:
                raise _deny(f"{op['server']} yönetilen bir yabancı sunucu değil.")
        if kind == "grant_select":
            for r in op["roles"]:
                _reader(cfg, r)
        if kind == "probe":
            _reader(cfg, op["role"])
    elif kind == "share_role":
        _share_role(cfg, conn, op["role"], must_exist=False)
    elif kind == "share_grant":
        _share_role(cfg, conn, op["role"], must_exist=True)
        _share_schema(cfg, op["schema"])
    elif kind == "share_disable":
        _share_role(cfg, conn, op["role"], must_exist=False)
        for s in op["schemas"]:
            _share_schema(cfg, s)
