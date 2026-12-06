"""Sentetik örnek veri (geliştirme, tanıtım ve tarayıcı testleri). Gerçek kurum verisi değildir; sütunlar Evren
`share_v1` ve olası `grc_share_v1` sözleşmelerinin yapısını örnekler."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ..services import catalog, identity


def _obj(name: str, description: str, cols: list[tuple[str, str, str]]) -> dict[str, Any]:
    return {"name": name, "kind": "view", "description": description,
            "columns": [{"name": n, "type": t, "description": d, "position": i} for i, (n, t, d) in enumerate(cols, 1)]}


def evren_snapshot() -> dict[str, Any]:
    return {"v": 1, "taken_at": datetime.now(UTC).isoformat(), "shares": [{"schema": "share_v1", "objects": [
        _obj("ci", "Yapılandırma öğeleri (sunucu, veritabanı, uygulama…)", [
            ("sys_id", "text", "CI kimliği"), ("name", "text", "CI adı"), ("sys_class_name", "text", "CI sınıfı"),
            ("operational_status", "text", "İşletim durumu"), ("retired", "boolean", "Emekli mi"),
            ("environment", "text", "Ortam (üretim, test…)"), ("ip_address", "text", "IP adresi"),
            ("fqdn", "text", "Tam alan adı"), ("os", "text", "İşletim sistemi"), ("os_version", "text", "İS sürümü"),
            ("support_group", "text", "Destek grubu"), ("owned_by_name", "text", "Sahibinin adı"),
            ("updated_at", "timestamp with time zone", "Son güncelleme")]),
        _obj("ci_support", "Destek sonu tarihleri", [
            ("sys_id", "text", "CI kimliği"), ("os_end_of_support", "date", "İşletim sistemi destek sonu"),
            ("hardware_end_of_support", "date", "Donanım destek sonu"), ("state", "text", "Durum")]),
        _obj("ci_relation", "CI ilişkileri", [
            ("parent", "text", "Üst CI"), ("child", "text", "Alt CI"), ("type", "text", "İlişki türü")]),
    ]}]}


def grc_snapshot() -> dict[str, Any]:
    return {"v": 1, "taken_at": datetime.now(UTC).isoformat(), "shares": [{"schema": "grc_share_v1", "objects": [
        _obj("risk", "Risk kayıtları (özet)", [
            ("risk_id", "text", "Risk kimliği"), ("title", "text", "Risk başlığı"), ("severity", "text", "Önem derecesi"),
            ("status", "text", "Durum"), ("ci_sys_id", "text", "Etkilenen CI"),
            ("owner_email", "text", "Risk sahibinin e-postası"),
            ("updated_at", "timestamp with time zone", "Son güncelleme")]),
        _obj("control", "Kontroller", [
            ("control_id", "text", "Kontrol kimliği"), ("name", "text", "Kontrol adı"), ("framework", "text", "Çerçeve"),
            ("status", "text", "Durum")]),
    ]}]}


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
