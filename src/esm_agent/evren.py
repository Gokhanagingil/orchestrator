"""Evren üretici bağdaştırıcısı (ADR-0004 madde 4). Evren'in rollerine ajan dokunmaz: tüketici kaydını Evren'in aracı
uygular. Ajan, orkestratörün yönettiği tüketicileri **kendine ait ayrı bir dosyada** tutar (Evren sahibinin dosyası
değişmez) ve Evren aracını iki dosyayla çalıştırır (E-F1, E-F4, E-F7 yapılmış varsayılır).

Araç başarısız olursa dosya eski hâline döner: istenen durum dosyası ile veritabanı ayrışmaz.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import yaml

from .config import AgentConfig
from .errors import AgentError

HEADER = ("# ESM orkestratörünün yönettiği Evren tüketicileri. Elle düzenlemeyin: esm-agent yazar, Evren aracı uygular.\n"
          "# Evren sahibinin kendi dosyası ayrıdır; bu dosyadan çıkan tüketici kapatılır.\n")
SCOPE_KEYS = ("classes", "customers", "retired", "provider")


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"consumers": []}
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(doc.get("consumers", []), list):
        raise AgentError("adapter", f"{path} biçimi bozuk (consumers listesi yok).")
    return doc


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".esm-", suffix=".yaml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def render(consumers: list[dict[str, Any]]) -> str:
    ordered = sorted(consumers, key=lambda c: c["name"])
    return HEADER + yaml.safe_dump({"consumers": ordered}, allow_unicode=True, sort_keys=False)


def apply_ops(cfg: AgentConfig, ops: list[dict[str, Any]]) -> dict[str, Any]:
    path = Path(cfg.producer.evren_file or "")
    before = path.read_text(encoding="utf-8") if path.exists() else None
    consumers = {c["name"]: c for c in _read(path).get("consumers", [])}
    for op in ops:
        if op["op"] == "evren_consumer":
            entry = dict(consumers.get(op["name"], {"name": op["name"]}))
            entry["description"] = op["description"]
            entry["connection_limit"] = op["connection_limit"]
            for key in SCOPE_KEYS:
                if key in op:
                    entry[key] = op[key]
                else:
                    entry.pop(key, None)
            if "schema" in op:              # v2 ve sonrası: Evren aracı bu şemaya yetki verir (E-F9)
                entry["schema"] = op["schema"]
            else:
                entry.pop("schema", None)
            if op.get("verifier"):
                entry["password_verifier"] = op["verifier"]
            elif "password_verifier" not in entry:
                raise AgentError("adapter", f"{op['name']} için doğrulayıcı yok; önce bağlantı kurulmalı.")
            consumers[op["name"]] = entry
        elif op["op"] == "evren_consumer_remove":
            consumers.pop(op["name"], None)
    _write(path, render(list(consumers.values())))
    argv = [a.replace("{file}", str(path)) for a in cfg.producer.evren_command]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=180, check=False)  # noqa: S603 - ayardaki sabit komut
    except (OSError, subprocess.TimeoutExpired) as exc:
        _restore(path, before)
        raise AgentError("adapter", f"Evren aracı çalıştırılamadı: {type(exc).__name__}") from exc
    if done.returncode != 0:
        _restore(path, before)
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
        raise AgentError("adapter", "Evren aracı hata verdi: " + " | ".join(tail))
    return {"statements": len(ops)}


def _restore(path: Path, before: str | None) -> None:
    if before is None:
        path.unlink(missing_ok=True)
    else:
        _write(path, before)
