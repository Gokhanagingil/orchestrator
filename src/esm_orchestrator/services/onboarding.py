"""Katılım analizi: yeni bir uygulama (ör. ITSM, PPM, CRM) ekosisteme nasıl katılır? DBA gerektirmeden ilerlemek için
her gereksinimi **kimin işi olduğu** ve **nasıl giderileceğiyle** birlikte listeler; kurulum betiklerini, ajan ayarını,
pg_hba ve ağ kurallarını üretir. Uygulamanın ajanı katalog gönderdiyse gerçek durumdan otomatik denetler.
"""
from __future__ import annotations

import json
from typing import Any

import yaml

from .. import audit
from ..core import bootstrap, classify, names
from ..core.approvals import Actor
from . import catalog
from .errors import forbidden, invalid, not_found

OWNERS = {
    "app": "Uygulama ekibi",
    "dba": "Veritabanı yöneticisi (bir kez, betikle)",
    "network": "Ağ ekibi",
    "platform": "Platform yöneticisi (orkestratör)",
    "producer": "Üretici uygulamanın sahibi",
    "security": "Güvenlik",
}
STATUS_LABELS = {"ok": "Hazır", "todo": "Yapılacak", "blocker": "Engel", "unknown": "Bilinmiyor"}
MIN_PG = 16


def _item(items: list[dict[str, Any]], iid: str, area: str, title: str, status: str, owner: str, detail: str,
          fix: str = "") -> None:
    items.append({"id": iid, "area": area, "title": title, "status": status, "status_label": STATUS_LABELS[status],
                  "owner": OWNERS[owner], "detail": detail, "fix": fix})


def _clean(answers: dict[str, Any]) -> dict[str, Any]:
    a = dict(answers)
    if not names.is_app_key(a.get("key")):
        raise invalid("Uygulama anahtarı küçük harf, rakam ve alt çizgi olmalı (ör. itsm).")
    roles = set(a.get("roles") or [])
    if not roles or not roles <= {"consumer", "producer"}:
        raise invalid("Uygulama tüketici, üretici ya da ikisi olmalı.")
    for r in a.get("reader_roles") or []:
        if not names.is_ident(r) or r in names.RESERVED_ROLES:
            raise invalid(f"Okuyucu rol adı geçersiz: {r}")
    for e in a.get("envs") or []:
        if not names.is_env_key(e):
            raise invalid(f"Ortam anahtarı geçersiz: {e}")
    for s in a.get("share_schemas") or []:
        if names.share_version(s) is None:
            raise invalid(f"Paylaşım şeması sürüm eki taşımalı (ör. {a['key']}_share_v1): {s}")
    return a


def _auto(snap: dict[str, Any], roles: set[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Ajanın katalogundan gerçek durum denetimi."""
    items: list[dict[str, Any]] = []
    version = str(snap.get("server_version") or "")
    major = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 0
    _item(items, "auto_pg", "Veritabanı", f"PostgreSQL sürümü: {version or 'bilinmiyor'}",
          "ok" if major >= MIN_PG else "blocker", "dba", "Ajanın ölçtüğü sürüm.",
          "" if major >= MIN_PG else f"PostgreSQL {MIN_PG}+ gerekli (rol üyeliği seçenekleri ve CREATEROLE kuralları).")
    agent = snap.get("agent_role") or {}
    _item(items, "auto_agent_role", "Ajan", f"Ajan rolü: {agent.get('name', '?')}",
          "blocker" if agent.get("superuser") else "ok", "dba",
          "Süper kullanıcı" if agent.get("superuser") else "Süper kullanıcı değil (doğru).",
          "Kurulum betiğindeki esm_agent rolünü kullanın." if agent.get("superuser") else "")
    facts: dict[str, Any] = {"server_version": version, "agent_role": agent}
    if "consumer" in roles:
        fdw = snap.get("fdw") or {}
        _item(items, "auto_fdw", "Tüketici", "postgres_fdw eklentisi", "ok" if fdw.get("installed") else "todo", "dba",
              "Kurulu." if fdw.get("installed") else "Kurulu değil.", "" if fdw.get("installed") else
              "Tüketici kurulum betiğini çalıştırın.")
        facts["managed_schemas"] = fdw.get("managed_schemas") or []
    if "producer" in roles:
        shares = snap.get("shares") or []
        raw_tables, undocumented, personal = [], 0, []
        for sh in shares:
            for obj in sh.get("objects") or []:
                if obj.get("kind") == "table":
                    raw_tables.append(f"{sh['schema']}.{obj['name']}")
                for col in obj.get("columns") or []:
                    undocumented += 0 if col.get("description") else 1
                    if classify.guess(col["name"], col.get("description") or "").classification in ("personal",
                                                                                                    "restricted"):
                        personal.append(f"{obj['name']}.{col['name']}")
        _item(items, "auto_shares", "Üretici", f"Paylaşım şeması: {len(shares)} adet, "
              f"{sum(len(s.get('objects') or []) for s in shares)} görünüm", "ok" if shares else "todo", "app",
              ", ".join(s["schema"] for s in shares) or "Ajan ayarındaki şemalarda nesne bulunamadı.",
              "" if shares else "Paylaşım şemasını (ör. <uygulama>_share_v1) ve görünümleri oluşturun.")
        if raw_tables:
            _item(items, "auto_raw", "Üretici", "Paylaşım şemasında ham tablo var", "todo", "app",
                  ", ".join(raw_tables[:6]), "Ham tablo yerine görünüm yayınlayın: iç şema değişince sözleşme bozulmaz.")
        _item(items, "auto_docs", "Üretici", "Sütun açıklamaları", "ok" if not undocumented else "todo", "app",
              f"{undocumented} sütunun açıklaması yok." if undocumented else "Bütün sütunlar açıklamalı.",
              "COMMENT ON COLUMN ile açıklayın; katalogda ve onay ekranında görünür." if undocumented else "")
        if personal:
            _item(items, "auto_personal", "Güvenlik", "Kişisel olabilecek sütunlar", "todo", "producer",
                  ", ".join(personal[:10]) + (" …" if len(personal) > 10 else ""),
                  "Üretici sahibi katalogda veri sınıfını onaylasın; kişisel veri güvenlik onayı ister.")
        facts["shares"] = [s["schema"] for s in shares]
    return items, facts


def analyze(conn: Any, answers: dict[str, Any], public_url: str) -> dict[str, Any]:
    a = _clean(answers)
    key, name = a["key"], (a.get("name") or a["key"]).strip()
    roles = set(a["roles"])
    readers = list(a.get("reader_roles") or [])
    shares = list(a.get("share_schemas") or [])
    envs = list(a.get("envs") or ["test", "uretim"])
    db_name = a.get("db_name") or key
    items: list[dict[str, Any]] = []
    known = catalog.app_names(conn)

    pg = a.get("pg_version")
    _item(items, "pg_version", "Veritabanı", f"PostgreSQL {MIN_PG} ya da üstü",
          "unknown" if pg is None else ("ok" if int(pg) >= MIN_PG else "blocker"), "dba",
          "Sürüm bildirilmedi." if pg is None else f"Bildirilen sürüm: {pg}.",
          "" if pg is not None and int(pg) >= MIN_PG else "Yükseltme gerekir; ajan PostgreSQL 16 rol kurallarına dayanır.")
    su = a.get("app_role_superuser")
    _item(items, "app_role", "Güvenlik", "Uygulama rolü süper kullanıcı değil",
          "unknown" if su is None else ("blocker" if su else "ok"), "app",
          "Süper kullanıcı her kullanıcı eşlemesini (FDW parolalarını) görür ve değiştirebilir." if su else
          "Uygulama en az yetkili rolle bağlanıyor." if su is False else "Bildirilmedi.",
          "Uygulama için ayrı, en az yetkili bir rol açın; nesnelerin sahibi o olsun." if su or su is None else "")
    _item(items, "owners", "Yönetişim", "Orkestratörde uygulama ve sahipleri tanımlı",
          "ok" if key in known else "todo", "platform",
          "Kayıtlı." if key in known else "Henüz kayıtlı değil.",
          "" if key in known else "Uygulamalar ekranından uygulamayı ve sahiplerini ekleyin (onaylarda sıfat buradan gelir).")
    _item(items, "instances", "Yönetişim", f"Ortam örnekleri ({', '.join(envs)})", "todo", "platform",
          "Her ortam için veritabanı sunucusu, adı ve TLS modu girilir.",
          "Ortamlar karışmaz: test tüketicisi yalnız test üreticisine bağlanır (kapatılamaz kural).")
    _item(items, "agent", "Ajan", "Her ortamda bir esm-agent", "todo", "app",
          "Ajan uygulama veritabanının yanında çalışır; dışarıya yalnız orkestratöre 443 açar.",
          "Panelden ajan kaydedin (belirteç bir kez gösterilir), aşağıdaki ayarı kullanın, `esm-agent check` çalıştırın.")
    _item(items, "net_orc", "Ağ", "Ajan → orkestratör (HTTPS 443)", "unknown" if a.get("network_ok") is None else
          ("ok" if a["network_ok"] else "todo"), "network", f"Hedef: {public_url}",
          "Güvenlik duvarında yalnız bu yönde izin; orkestratör ajana bağlanmaz.")
    tls = a.get("tls") or "verify-full"
    _item(items, "tls", "Güvenlik", "TLS sertifika doğrulaması (verify-full)", "ok" if tls == "verify-full" else "todo",
          "security", f"Seçilen: {tls}.", "" if tls == "verify-full" else "Kurum CA'sı ile verify-full önerilir.")
    if "consumer" in roles:
        wants = [w for w in a.get("wants") or [] if names.is_app_key(w)]
        _item(items, "fdw_ext", "Tüketici", "postgres_fdw eklentisi ve ajan rolü", "todo", "dba",
              "Tek seferlik betik aşağıda (süper kullanıcı bir kez çalıştırır; ajan süper kullanıcı olmaz).")
        _item(items, "readers", "Tüketici", "Okuyucu rol(ler)", "ok" if readers else "todo", "app",
              ", ".join(readers) if readers else "Yabancı tabloları okuyacak uygulama rolü belirtilmedi.",
              "" if readers else "Uygulamanın bağlandığı (süper kullanıcı olmayan) rolü yazın.")
        for w in wants:
            _item(items, f"net_{w}", "Ağ", f"Veritabanı sunucusu → {known.get(w, w)} veritabanı (5432/TLS)", "todo",
                  "network", "FDW bağlantısını tüketici veritabanı sunucusu açar.",
                  "Yalnız bu iki sunucu arasında, yalnız 5432/TLS.")
            _item(items, f"want_{w}", "Bağlantı", f"{known.get(w, w)} verisi için bağlantı talebi", "todo", "app",
                  "Bağlantı sihirbazında sütunları seçin; amaç yazın; dört gözlü onaydan sonra ajanlar uygular.")
    if "producer" in roles:
        _item(items, "share_schema", "Üretici", "Sürümlü paylaşım şeması (yalnız görünümler)",
              "ok" if shares else "todo", "app", ", ".join(shares) if shares else "Belirtilmedi.",
              f"Ör. {key}_share_v1. Ham tablo değil görünüm; kişisel veriyi gerekmedikçe koymayın; sütunları açıklayın.")
        _item(items, "producer_boot", "Üretici", "Ajanın üretici yetkileri ve giriş grubu", "todo", "dba",
              "Ajan yalnız kendi açtığı giriş rollerini yönetir (CREATEROLE) ve yalnız paylaşım şemasında yetki verir.")
        _item(items, "pg_hba", "Ağ", "pg_hba satırı (tüketici ağları, scram-sha-256, hostssl)", "todo", "dba",
              "Grup üyeliğiyle tek satır: yeni tüketici için pg_hba değişmez.")

    yaml_doc: dict[str, Any] = {
        "agent_id": "<panelde ajan kaydında verilir>", "app": key, "env": envs[-1],
        "orchestrator": {"url": public_url, "token_file": "/etc/esm-agent/token",
                         "public_key_file": "/etc/esm-agent/orchestrator.pub", "ca_file": "/etc/esm-agent/kurum-ca.pem"},
        "database": {"url_file": "/etc/esm-agent/database-url"}, "state_dir": "/var/lib/esm-agent",
        "consumer": {"enabled": "consumer" in roles, "reader_roles": readers},
        "producer": {"enabled": "producer" in roles, "adapter": "generic", "share_schemas": shares,
                     "login_group": "esm_share_login"},
        "intervals": {"poll_seconds": 5, "catalog_minutes": 15},
    }
    agent_yaml = ("# esm-agent ayarı. token ve database-url dosyaları 0600 olmalı; ajan aksi hâlde açılmaz.\n"
                  "# database-url örneği: postgresql://esm_agent@<sunucu>:5432/" + db_name + "?sslmode=verify-full\n"
                  + yaml.safe_dump(yaml_doc, allow_unicode=True, sort_keys=False))
    artifacts = {"agent_yaml": agent_yaml,
                 "consumer_sql": bootstrap.consumer_sql(db_name, readers or ["<uygulama_rolü>"]) if "consumer" in roles
                 else "", "producer_sql": bootstrap.producer_sql(db_name, shares or [f"{key}_share_v1"])
                 if "producer" in roles else "",
                 "pg_hba": [f"hostssl {db_name} +esm_share_login <tüketici-ağı/CIDR> scram-sha-256"]
                 if "producer" in roles else [],
                 "firewall": [{"from": f"{name} ajanı", "to": "Orkestratör", "port": "443/TLS"}]
                 + [{"from": f"{name} veritabanı sunucusu", "to": f"{known.get(w, w)} veritabanı", "port": "5432/TLS"}
                    for w in (a.get("wants") or []) if "consumer" in roles]}
    auto: dict[str, Any] | None = None
    inst = conn.execute("SELECT i.id, i.env FROM orc.app_instance i JOIN orc.environment e ON e.key = i.env "
                        "WHERE i.app = %s ORDER BY e.sort DESC LIMIT 1", (key,)).fetchone()
    if inst:
        snap = conn.execute("SELECT content, received_at FROM orc.catalog_snapshot WHERE instance_id = %s "
                            "ORDER BY received_at DESC LIMIT 1", (inst["id"],)).fetchone()
        if snap:
            auto_items, facts = _auto(snap["content"], roles)
            items = auto_items + [i for i in items if i["id"] not in ("pg_version",) or not auto_items]
            auto = {"env": inst["env"], "received_at": snap["received_at"], **facts}
    blockers = sum(1 for i in items if i["status"] == "blocker")
    done = sum(1 for i in items if i["status"] == "ok")
    recs = [
        "Ben olsam ilk ortamı test yapar, bağlantıyı orada uçtan uca görür, sonra üretime aynı tanımla geçerdim.",
        "Uygulamanın kendi sorgularını yabancı tablolara değil kendi görünümlerinize bağlardım: üretici sözleşmesi "
        "değişince tek yerde düzeltirsiniz.",
        "Kişisel veriyi paylaşım şemasına koymadan önce gerçekten gerekip gerekmediğini sorardım (KVKK: amaçla sınırlılık).",
    ]
    if "producer" in roles:
        recs.append("Kırıcı değişikliği yerinde yapmaz, yeni sürüm şemasında (…_v2) yayınlar, eskisini tüketiciler "
                    "geçene kadar yaşatırdım; orkestratörün etki analizi kimin etkileneceğini gösterir.")
    if blockers:
        recs.insert(0, f"Önce {blockers} engeli giderirdim; diğer adımlar onlara bağlı.")
    return {"app": key, "name": name, "roles": sorted(roles), "envs": envs,
            "title": f"{name} katılım analizi", "readiness": round(100 * done / max(len(items), 1)),
            "blockers": blockers, "items": items, "artifacts": artifacts, "recommendations": recs, "auto": auto}


def save(conn: Any, who: Actor, answers: dict[str, Any], report: dict[str, Any]) -> int:
    if "admin" not in who.roles and answers.get("key") not in who.owns:
        raise forbidden("Katılım analizini platform yöneticisi ya da uygulamanın sahibi kaydeder.")
    app = answers["key"] if answers["key"] in catalog.app_names(conn) else None
    oid = conn.execute("INSERT INTO orc.onboarding (app, title, answers, report, created_by) VALUES (%s, %s, %s, %s, %s) "
                       "RETURNING id", (app, report["title"], json.dumps(answers, ensure_ascii=False),
                                        json.dumps(report, ensure_ascii=False, default=str), who.username)
                       ).fetchone()["id"]
    audit.record(conn, who.username, "onboarding_saved", "onboarding", oid,
                 f"{report['title']} kaydedildi (hazırlık %{report['readiness']}, {report['blockers']} engel)")
    return oid


def list_saved(conn: Any) -> list[dict[str, Any]]:
    return conn.execute("SELECT id, app, title, created_by, created_at, report->>'readiness' AS readiness, "
                        "report->>'blockers' AS blockers FROM orc.onboarding ORDER BY id DESC LIMIT 100").fetchall()


def get_saved(conn: Any, oid: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM orc.onboarding WHERE id = %s", (oid,)).fetchone()
    if row is None:
        raise not_found("Katılım analizi")
    return row
