"""Sözleşme sürüm geçiş yardımcısı (ADR-0018).

Üretici kırıcı değişikliği yeni sürüm şemasında yayımlar (``grc_share_v1`` → ``grc_share_v2``). Yardımcı:

- eski sürüme bağlı bağlantıları ve her birinin geçiş aşamasını listeler,
- bağlantı başına sütun eşlemesi çıkarır: aynı ad ve tip kendiliğinden taşınır; kaldırılan, tipi değişen, kişisel veriye
  yükselen ve kısıtlıya alınan sütun işaretlenir,
- yeni sürüm için bir "yeni bağlantı" talebi taslağı üretir (sihirbazı doldurur; talep dört gözden geçer),
- eski sürümün kapanış tarihini tutar.

Yardımcı hiçbir bağlantıyı kendisi açmaz, değiştirmez ya da kesmez (ADR-0009). Bu hangi uygulamanın işi? Sorguları yeni
şemaya **tüketici** taşır; eski şemayı **üretici** kaldırır; orkestratör yolu gösterir ve iki adımı (yeni bağlantı,
eskisinin kesilmesi) dört gözlü talepler olarak yürütür. Kapanış tarihi bir duyurudur, erişim değiştirmez.
"""
from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .. import audit
from ..core import bootstrap, names
from ..core import catalog as core_catalog
from ..core import plan as plan_mod
from ..core.approvals import Actor
from ..core.model import Contract
from . import catalog, usage
from .errors import ServiceError, forbidden, invalid, not_found
from .requests import SPEC_KEYS, spec_to_sub

MIN_NOTICE_DAYS = 90          # tüketicilere en az bu kadar süre (öntanımlı kapanış tarihi de budur)
MAX_NOTICE_DAYS = 730
WARN_DAYS = 60                # kapanışa bu kadar kala öneri uyarıya çıkar ve bildirilir
CRITICAL_DAYS = 14            # bu kadar kala (ya da geçtiyse) kritik
LIVE = ("active", "broken")   # yeni sürüme taşınması gereken bağlantılar

STAGE_LABELS = {"not_started": "Başlamadı", "requested": "Yeni sürüm talebi açık", "parallel": "İki sürüm yan yana",
                "done": "Tamamlandı"}
COLUMN_LABELS = {"same": "Aynen taşınır", "type_changed": "Tipi değişti", "missing": "Yeni sürümde yok",
                 "object_missing": "Görünüm yeni sürümde yok", "restricted": "Kısıtlı: taşınamaz"}
CARRIED = ("same", "type_changed")


def today() -> date:
    return datetime.now(UTC).date()


# ------------------------------------------------------------------------------------------------ sürümler arası ilişki

def successor(conn: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    """Aynı üretici örneğinde, aynı taban adlı, daha yüksek sürümlü ve yayımdaki en yeni sözleşme. v1'den v3'e doğrudan
    geçilebilir: arada kalan v2 de kullanımdan kalkıyorsa hedef v3'tür."""
    base = names.share_base(row["schema_name"])
    rows = conn.execute(catalog.CONTRACT_SQL + " WHERE c.instance_id = %s AND c.version > %s AND c.status = 'published' "
                        "ORDER BY c.version DESC", (row["instance_id"], row["version"])).fetchall()
    return next((r for r in rows if names.share_base(r["schema_name"]) == base), None)


def predecessors(conn: Any, row: dict[str, Any]) -> list[dict[str, Any]]:
    """Aynı taban adlı, hâlâ kaldırılmamış eski sürümler ve onlarda kalan etkin bağlantı sayısı."""
    base = names.share_base(row["schema_name"])
    rows = conn.execute(
        catalog.CONTRACT_SQL.replace("SELECT c.*,", "SELECT c.*, (SELECT count(*) FROM orc.subscription s WHERE "
                                     "s.contract_id = c.id AND s.status IN ('active', 'broken')) AS live,")
        + " WHERE c.instance_id = %s AND c.version < %s AND c.status IN ('published', 'deprecated') ORDER BY c.version",
        (row["instance_id"], row["version"])).fetchall()
    return [{"id": r["id"], "schema": r["schema_name"], "version": r["version"], "status": r["status"],
             "deprecation_date": r["deprecation_date"], "live": r["live"]}
            for r in rows if names.share_base(r["schema_name"]) == base]


def next_local_schema(local: str, version: int) -> str:
    """Yeni sürümün tüketicideki yerel şeması: ``grc`` → ``grc_v2``, ``grc_v2`` → ``grc_v3``. Eski şema yerinde kalır;
    iki sürüm yan yana okunur ve tüketici sorgularını kendi hızında taşır."""
    suffix = f"_v{version}"
    base = re.sub(r"_v[0-9]{1,3}$", "", local or "")
    return base[:63 - len(suffix)] + suffix


def urgency(deadline: date | None, on: date | None = None) -> tuple[str, int | None]:
    """Kapanış tarihine göre önem: tarih yoksa ya da uzaksa bilgi, 60 gün kala uyarı, 14 gün kala ya da geçtiyse kritik."""
    if deadline is None:
        return "info", None
    days = (deadline - (on or today())).days
    if days <= CRITICAL_DAYS:
        return "critical", days
    return ("warning" if days <= WARN_DAYS else "info"), days


def successor_subscription(conn: Any, consumer_instance: int, contract_id: int) -> dict[str, Any] | None:
    sub = conn.execute("SELECT id, status, spec, applied_spec FROM orc.subscription WHERE consumer_instance = %s "
                       "AND contract_id = %s", (consumer_instance, contract_id)).fetchone()
    if sub is None:
        return None
    req = conn.execute("SELECT id FROM orc.change_request WHERE subscription_id = %s AND status IN ('pending', "
                       "'approved', 'applying') ORDER BY id DESC LIMIT 1", (sub["id"],)).fetchone()
    return {**sub, "request_id": req["id"] if req else None}


def stage(old_status: str, succ_sub: dict[str, Any] | None) -> str:
    active = succ_sub is not None and succ_sub["status"] in LIVE
    if old_status not in LIVE:
        return "done" if active else "not_started"
    if active:
        return "parallel"
    if succ_sub is not None and (succ_sub["request_id"] or succ_sub["status"] in ("pending", "applying")):
        return "requested"
    return "not_started"


# ------------------------------------------------------------------------------------------------------- sütun eşlemesi

def column_map(old: Contract, new: Contract, selection: dict[str, list[str]]) -> dict[str, Any]:
    """Bağlantının seçtiği her sütunun yeni sürümdeki karşılığı. Yeniden adlandırma tahmin edilmez: ad değiştiyse sütun
    "yeni sürümde yok" görünür ve yeni ad "eklenen sütunlar" arasındadır; eşlemeyi kişi sihirbazda yapar."""
    columns: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    carried: dict[str, list[str]] = {}
    for obj_name, cols in selection.items():
        old_obj, new_obj = old.object(obj_name), new.object(obj_name)
        for col in cols:
            oc = old_obj.column(col) if old_obj else None
            nc = new_obj.column(col) if new_obj else None
            if new_obj is None:
                status = "object_missing"
            elif nc is None:
                status = "missing"
            elif nc.classification == "restricted":
                status = "restricted"
            elif oc is not None and oc.data_type != nc.data_type:
                status = "type_changed"
            else:
                status = "same"
            raised = (nc is not None and nc.classification == "personal"
                      and (oc is None or oc.classification != "personal"))
            columns.append({"object": obj_name, "column": col, "status": status, "label": COLUMN_LABELS[status],
                            "old_type": oc.data_type if oc else "", "new_type": nc.data_type if nc else "",
                            "classification": (nc or oc).classification if (nc or oc) else "",
                            "became_personal": raised})
        if new_obj is not None:
            keep = {c["column"] for c in columns if c["object"] == obj_name and c["status"] in CARRIED}
            ordered = [c.name for c in new_obj.columns if c.name in keep]          # sözleşmedeki sırayla
            if ordered:
                carried[obj_name] = ordered
            for nc in new_obj.columns:
                if nc.name not in cols and (old_obj is None or old_obj.column(nc.name) is None) \
                        and nc.classification != "restricted":
                    added.append({"object": obj_name, "column": nc.name, "type": nc.data_type,
                                  "classification": nc.classification})
    counts: dict[str, int] = {}
    for c in columns:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    counts["became_personal"] = sum(1 for c in columns if c["became_personal"])
    new_objects = [o.name for o in new.objects if old.object(o.name) is None]
    return {"columns": columns, "added": added, "new_objects": new_objects, "carried": carried, "counts": counts}


def draft_spec(spec: dict[str, Any], new_row: dict[str, Any], carried: dict[str, list[str]]) -> dict[str, Any]:
    """Yeni sürüme "yeni bağlantı" talebinin taslağı: amaç, okuyucu roller, satır kapsamı, kimlik doğrulama ve sınırlar
    eskisinden; seçim yalnız taşınabilen sütunlar; yerel şema sürüm ekli yeni bir şema."""
    out = {k: spec[k] for k in SPEC_KEYS if k in spec}
    out.update(schema=new_row["schema_name"], selection=carried,
               local_schema=next_local_schema(spec.get("local_schema") or spec["producer"], new_row["version"]))
    return out


# ------------------------------------------------------------------------------------------------------------ görünümler

def _ref(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"id": row["id"], "schema": row["schema_name"], "version": row["version"], "status": row["status"]}


def _deadline(row: dict[str, Any]) -> dict[str, Any]:
    sev, days = urgency(row["deprecation_date"]) if row["status"] == "deprecated" else ("info", None)
    return {"date": row["deprecation_date"] if row["status"] == "deprecated" else None, "days_left": days,
            "severity": sev, "note": row.get("deprecation_note") or "", "by": row.get("deprecated_by")}


def _live_subscriptions(conn: Any, contract_id: int) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT s.id, s.status, s.health, s.spec, s.applied_spec, s.consumer_instance, ci.app AS consumer, ci.env "
        "FROM orc.subscription s JOIN orc.app_instance ci ON ci.id = s.consumer_instance "
        "WHERE s.contract_id = %s AND s.status IN ('active', 'broken') ORDER BY ci.app, s.id", (contract_id,)).fetchall()


def can_set_deadline(who: Actor, row: dict[str, Any]) -> bool:
    return row["app"] in who.owns or "security_approver" in who.roles


def overview(conn: Any, who: Actor, contract_id: int) -> dict[str, Any]:
    """Sözleşme ekranındaki "Sürüm geçişi" bölümü: yeni sürüm, farklar, kapanış tarihi, eski sürümde kalan bağlantılar."""
    row = catalog.get_contract(conn, contract_id)
    succ = successor(conn, row)
    nm = catalog.app_names(conn)
    out: dict[str, Any] = {
        "contract": _ref(row), "successor": _ref(succ), "predecessors": predecessors(conn, row),
        "deadline": _deadline(row), "changes": [], "subscriptions": [],
        "can_set_deadline": can_set_deadline(who, row) and succ is not None and row["status"] in ("published", "deprecated"),
        "min_date": today() + timedelta(days=MIN_NOTICE_DAYS), "max_date": today() + timedelta(days=MAX_NOTICE_DAYS),
        "early_allowed": "security_approver" in who.roles,
        "next_schema": f"{names.share_base(row['schema_name'])}_v{row['version'] + 1}", "share_sql": "",
    }
    adapter = conn.execute("SELECT adapter FROM orc.app WHERE key = %s", (row["app"],)).fetchone()
    if can_set_deadline(who, row) and adapter and adapter["adapter"] != "evren":    # Evren'de yetkiyi Evren aracı verir
        out["share_sql"] = bootstrap.share_schema_sql(out["next_schema"])
    if succ is None:
        return out
    old_c, new_c = catalog.contract_model(row), catalog.contract_model(succ)
    out["changes"] = [{"kind": c.kind, "object": c.object, "column": c.column, "old": c.old, "new": c.new,
                       "breaking": c.breaking, "text": c.text()}
                      for c in core_catalog.diff(old_c, new_c) if c.kind != "described"]
    for s in _live_subscriptions(conn, contract_id):
        spec = s["applied_spec"] or s["spec"]
        mapping = column_map(old_c, new_c, spec.get("selection") or {})
        succ_sub = successor_subscription(conn, s["consumer_instance"], succ["id"])
        st = stage(s["status"], succ_sub)
        out["subscriptions"].append({
            "id": s["id"], "consumer": s["consumer"], "consumer_name": nm.get(s["consumer"], s["consumer"]),
            "env": s["env"], "status": s["status"], "health": s["health"], "local_schema": spec.get("local_schema"),
            "stage": st, "stage_label": STAGE_LABELS[st],
            "successor_subscription_id": succ_sub["id"] if succ_sub and st in ("requested", "parallel") else None,
            "request_id": succ_sub["request_id"] if succ_sub else None, "counts": mapping["counts"],
            # "Taşıma bitti mi?" (ADR-0020): eski bağlantının son okuması; yan yana aşamada yenisininki de.
            "usage": usage.brief(conn, s),
            "successor_usage": usage.brief(conn, succ_sub) if succ_sub and st == "parallel" else None})
        item = out["subscriptions"][-1]
        item["looks_moved"] = looks_moved(item["usage"], item["successor_usage"])
    return out


QUIET_DAYS = 7


def looks_moved(old: dict[str, Any], new: dict[str, Any] | None) -> bool:
    """Yan yana aşamada "taşıma bitmiş görünüyor": yeni bağlantı okunuyor, eskisi en az bir haftadır okunmuyor. Yalnız
    yol gösterir; ölçüm "en az" bilgisidir (ADR-0020), eskisini kesme kararı tüketici sahibinindir."""
    if not new or new.get("state") != "seen":
        return False
    if old.get("state") == "not_seen":
        return old.get("observed_days", 0) >= QUIET_DAYS
    return old.get("state") == "seen" and old.get("days", 0) >= QUIET_DAYS and new.get("days", 0) < old["days"]


def for_subscription(conn: Any, sub_id: int) -> dict[str, Any]:
    """Tek bağlantının geçişi: sütun eşlemesi, notlar, sihirbaz taslağı ve aşama. Hiçbir şey yazmaz."""
    s = conn.execute("SELECT s.*, ci.app AS consumer, ci.env FROM orc.subscription s JOIN orc.app_instance ci "
                     "ON ci.id = s.consumer_instance WHERE s.id = %s", (sub_id,)).fetchone()
    if s is None:
        raise not_found("Bağlantı")
    row = catalog.get_contract(conn, s["contract_id"])
    succ = successor(conn, row)
    if succ is None:
        raise ServiceError(404, "no_successor", f"{row['schema_name']} sözleşmesinin yeni sürümü yok; geçiş gerekmiyor.")
    if s["status"] not in LIVE:
        raise invalid("Yalnız etkin bağlantı yeni sürüme taşınır.")
    spec = s["applied_spec"] or s["spec"]
    mapping = column_map(catalog.contract_model(row), catalog.contract_model(succ), spec.get("selection") or {})
    draft = draft_spec(spec, succ, mapping["carried"])
    succ_sub = successor_subscription(conn, s["consumer_instance"], succ["id"])
    st = stage(s["status"], succ_sub)
    cols = mapping["columns"]

    def listed(*statuses: str) -> str:
        return ", ".join(f"{c['object']}.{c['column']}" for c in cols if c["status"] in statuses)

    notes: list[str] = []
    if listed("missing", "object_missing"):
        notes.append(f"Yeni sürümde olmayan sütunlar: {listed('missing', 'object_missing')}. Bu sütunları kullanan "
                     "sorgular değişmeli; ad değiştiyse yeni adı aşağıdaki eklenen sütunlardan seçin.")
    if listed("type_changed"):
        notes.append(f"Tipi değişen sütunlar: {listed('type_changed')}. Taşındı; sorgulardaki karşılaştırma ve "
                     "dönüşümleri gözden geçirin.")
    if listed("restricted"):
        notes.append(f"Yeni sürümde kısıtlı olan sütunlar taşınamaz: {listed('restricted')}.")
    raised = [f"{c['object']}.{c['column']}" for c in cols if c["became_personal"] and c["status"] in CARRIED]
    if raised:
        notes.append(f"Yeni sürümde kişisel veri olan sütunlar: {', '.join(raised)}. Talep güvenlik onayı ister; amaç "
                     "eskisinden alındı, güncel değilse düzeltin.")
    if spec.get("auth") == "cert":
        producer = catalog.find_instance(conn, row["app"], row["env"])
        role = (plan_mod.producer_role(spec_to_sub(draft, succ["version"]), catalog.instance_model(producer))
                if producer else "?")
        notes.append(f"Sertifikalı bağlantı: yeni sürümün giriş rolü {role}. Kurum PKI'sinden bu rol için sertifika "
                     "gerekir; dosya yolları eskisinden alındı, gerekirse değiştirin.")
    if mapping["added"]:
        notes.append("Yeni sürümde eklenen sütunlar taslağa konmadı; gerekiyorsa sihirbazda seçin.")
    return {
        "subscription_id": s["id"], "consumer": s["consumer"], "env": s["env"], "status": s["status"],
        "from": _ref(row), "to": _ref(succ), "deadline": _deadline(row), "stage": st, "stage_label": STAGE_LABELS[st],
        "successor_subscription_id": succ_sub["id"] if succ_sub and st in ("requested", "parallel") else None,
        "request_id": succ_sub["request_id"] if succ_sub else None,
        "columns": cols, "added": mapping["added"], "new_objects": mapping["new_objects"], "counts": mapping["counts"],
        "draft": draft, "notes": notes,
        "steps": [
            f"1. Yeni sürüme yeni bağlantı talebi açın ({succ['schema_name']} → yerel şema {draft['local_schema']}). Eski "
            "bağlantı çalışmaya devam eder.",
            f"2. Tüketici ekibi sorgularını {spec.get('local_schema')} yerine {draft['local_schema']} şemasına taşır ve "
            "dener. Bu tüketicinin işidir; orkestratör sorgulara dokunmaz.",
            "3. Taşıma bitince eski bağlantı için kesme talebi açın. Üretici eski şemayı kapanış tarihinden sonra kaldırır.",
        ],
    }


def brief(conn: Any, sub_row: dict[str, Any]) -> dict[str, Any] | None:
    """Bağlantı ekranındaki şerit için kısa özet (yeni sürüm yoksa None)."""
    if sub_row["status"] not in LIVE:
        return None
    row = catalog.get_contract(conn, sub_row["contract_id"])
    succ = successor(conn, row)
    if succ is None:
        return None
    succ_sub = successor_subscription(conn, sub_row["consumer_instance"], succ["id"])
    st = stage(sub_row["status"], succ_sub)
    return {"from": _ref(row), "to": _ref(succ), "deadline": _deadline(row), "stage": st, "stage_label": STAGE_LABELS[st],
            "successor_subscription_id": succ_sub["id"] if succ_sub and st in ("requested", "parallel") else None,
            "request_id": succ_sub["request_id"] if succ_sub else None}


# ------------------------------------------------------------------------------------------------------ kapanış tarihi

def set_deadline(conn: Any, who: Actor, contract_id: int, when: date | None, note: str = "") -> dict[str, Any]:
    """Eski sürümün kapanış tarihi. Üretici sahibi en az 90 gün sonrasını verir; daha erkenini yalnız güvenlik onaylayıcısı
    gerekçeyle verir (ör. güvenlik açığı). Tarih erişim değiştirmez: bağlantıyı kesen yine dört gözlü taleptir; şemayı
    kaldıran üreticidir. ``when=None`` kapanışı geri alır."""
    row = conn.execute("SELECT c.*, i.app, i.env FROM orc.contract c JOIN orc.app_instance i ON i.id = c.instance_id "
                       "WHERE c.id = %s FOR UPDATE OF c", (contract_id,)).fetchone()
    if row is None:
        raise not_found("Sözleşme")
    if not can_set_deadline(who, row):
        raise forbidden("Kapanış tarihini üretici uygulamanın sahibi ya da güvenlik onaylayıcısı verir.")
    if row["status"] not in ("published", "deprecated"):
        raise invalid("Kaldırılmış sözleşmeye kapanış tarihi verilemez.")
    note = " ".join(note.split())[:500]
    if when is None:
        if row["status"] != "deprecated":
            raise invalid("Bu sözleşmenin kapanış tarihi yok.")
        conn.execute("UPDATE orc.contract SET status = 'published', deprecation_date = NULL, deprecation_note = '', "
                     "deprecated_by = NULL WHERE id = %s", (contract_id,))
        audit.record(conn, who.username, "contract_undeprecated", "contract", contract_id,
                     f"{row['schema_name']} için kapanış tarihi kaldırıldı", {"previous": _iso(row["deprecation_date"]),
                                                                              "note": note})
        return {"status": "published", "date": None}
    succ = successor(conn, row)
    if succ is None:
        raise invalid(f"Önce yeni sürüm yayımlanmalı (ör. {names.share_base(row['schema_name'])}_v{row['version'] + 1}). "
                      "Tüketicilerin geçeceği sürüm yokken kapanış tarihi verilemez.")
    now = today()
    earliest = now + timedelta(days=MIN_NOTICE_DAYS)
    if when < now:
        raise invalid("Kapanış tarihi geçmişte olamaz.")
    if when > now + timedelta(days=MAX_NOTICE_DAYS):
        raise invalid("Kapanış tarihi en geç iki yıl sonrası olabilir.")
    early = when < earliest
    if early and "security_approver" not in who.roles:
        raise invalid(f"Kapanış tarihi en erken {earliest:%d.%m.%Y} olabilir: tüketicilere en az {MIN_NOTICE_DAYS} gün. "
                      "Daha erkenini yalnız güvenlik onaylayıcısı, gerekçeyle verir.")
    if early and len(note) < 10:
        raise invalid("Erken kapanış için gerekçe yazın (en az 10 karakter); tüketicilere gösterilir.")
    conn.execute("UPDATE orc.contract SET status = 'deprecated', deprecation_date = %s, deprecation_note = %s, "
                 "deprecated_by = %s WHERE id = %s", (when, note, who.username, contract_id))
    audit.record(conn, who.username, "contract_deprecated", "contract", contract_id,
                 f"{row['schema_name']} kapanış tarihi {when:%d.%m.%Y} (yeni sürüm {succ['schema_name']})"
                 + (" — erken kapanış" if early else ""),
                 {"date": when.isoformat(), "previous": _iso(row["deprecation_date"]), "successor": succ["schema_name"],
                  "early": early, "note": note})
    return {"status": "deprecated", "date": when}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None
