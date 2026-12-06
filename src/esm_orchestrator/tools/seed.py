"""Örnek veri (geliştirme, tanıtım ve tarayıcı testleri). Uygulama, ortam ve kullanıcılar sentetiktir; sözleşmeler
gerçektir: Evren'in ``share_v1``'i ve GRC'nin önerilen ``grc_share_v1``'i (``tools/contracts.py``). İş verisi yoktur."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ..services import catalog, identity
from .contracts import EVREN_SHARE_V1, GRC_SHARE_V1, View


def _share(schema: str, views: tuple[View, ...]) -> dict[str, Any]:
    return {"schema": schema, "objects": [
        {"name": name, "kind": "view", "description": desc,
         "columns": [{"name": n, "type": t, "description": d, "position": i} for i, (n, t, d) in enumerate(cols, 1)]}
        for name, desc, cols in views]}


def evren_snapshot() -> dict[str, Any]:
    return {"v": 1, "taken_at": datetime.now(UTC).isoformat(), "shares": [_share("share_v1", EVREN_SHARE_V1)]}


def grc_snapshot() -> dict[str, Any]:
    return {"v": 1, "taken_at": datetime.now(UTC).isoformat(), "shares": [_share("grc_share_v1", GRC_SHARE_V1)]}


def seed(conn: Any, passwords: dict[str, str], *, db_host: str = "db.kurum.local") -> None:
    """Uygulamalar, ortam örnekleri, sözleşmeler ve iki kullanıcı (yönetici ve demo onaycı). Yinelenebilir değil: boş
    veritabanında bir kez çalışır."""
    for key, name, adapter, desc in (
            ("evren", "Evren CMDB", "evren", "Yapılandırma yönetimi veritabanı; CI ve destek sonu verisinin sahibi."),
            ("grc", "GRC Platformu", "generic", "Risk, kontrol ve uyum yönetimi."),
            ("itsm", "ITSM", "generic", "Olay, problem ve değişiklik yönetimi (yakında).")):
        catalog.save_app(conn, "kurulum", key=key, name=name, adapter=adapter, description=desc, create=True)
    for env in ("test", "uretim"):
        catalog.save_instance(conn, "kurulum", app="evren", env=env, db_host=f"evren-{env}.{db_host}", db_name="evren",
                              role_prefix="evren_share_")
        catalog.save_instance(conn, "kurulum", app="grc", env=env, db_host=f"grc-{env}.{db_host}", db_name="tedarik",
                              reader_roles=["tedarik_app"])
        catalog.save_instance(conn, "kurulum", app="itsm", env=env, db_host=f"itsm-{env}.{db_host}", db_name="itsm",
                              sslmode="require" if env == "uretim" else "verify-full", reader_roles=["itsm_app"])
        catalog.ingest_snapshot(conn, "kurulum", catalog.find_instance(conn, "evren", env)["id"], evren_snapshot())
        catalog.ingest_snapshot(conn, "kurulum", catalog.find_instance(conn, "grc", env)["id"], grc_snapshot())
    identity.create_user(conn, "kurulum", username="yonetici", display_name="Platform Yöneticisi", roles=["admin"],
                         owns=["grc", "itsm"], password=passwords["yonetici"], must_change=False)
    identity.create_user(conn, "kurulum", username="demo.onayci", display_name="Demo Onaycı",
                         roles=["security_approver"], owns=["evren", "grc", "itsm"], password=passwords["demo.onayci"],
                         must_change=False, is_demo=True)
