"""Denetim dışa aktarımı (ADR-0017): KVKK kişisel veri envanteri, talep ve onay geçmişi, denetim izi — CSV.

Dışa aktarılan yalnız orkestratörün kendi kaydıdır: bağlantı, sütun adı ve sınıfı, amaç, onaylar, denetim olayları.
İş verisi orkestratörde yoktur (ADR-0001); sır ve parola özeti hiçbir rapora girmez. Her dışa aktarma denetim izine
düşer. Hücreler formül enjeksiyonuna karşı kaçışlanır (elektronik tablo ``=``, ``+``, ``-``, ``@`` ile başlayan hücreyi
formül sayar).
"""
from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from .. import audit
from ..core import approvals
from ..core import plan as plan_mod
from ..core.classify import LABELS as CLASS_LABELS
from . import catalog, classes, requests
from .errors import invalid

REPORTS = {
    "kisisel-veri": "Kişisel veri envanteri",
    "talepler": "Talep ve onay geçmişi",
    "denetim-izi": "Denetim izi",
}
MAX_ROWS = 50_000
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
SOURCE_LABELS = {"owner": "Üretici sahibinin kararı", "producer": "Üreticinin beyanı", "guess": "Orkestratörün tahmini",
                 "held": "Önceki sınıf korunuyor (kaynak daha düşük bildiriyor; düşürme onayda ya da reddedildi)"}
SUB_STATUS = {"active": "Etkin", "broken": "Sözleşme kırık", "failed": "Son değişiklik başarısız", "applying": "Uygulanıyor",
              "pending": "Onay bekliyor", "draft": "Taslak", "revoked": "Kesildi"}
HEALTH = {"ok": "Sağlıklı", "degraded": "Sorunlu", "down": "Çalışmıyor", "unknown": "Bilinmiyor"}


def cell(value: Any) -> str:
    """Hücre metni. Formül gibi başlayan değerin önüne kesme işareti konur (OWASP CSV injection önerisi)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Evet" if value else "Hayır"
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    text = value if isinstance(value, str) else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Baştaki boşluk ve satır sonundan sonra gelen formül de kaçışlanır (bazı uygulamalar baştaki boşluğu atar).
    return "'" + text if text.startswith(FORMULA_START) or text.lstrip().startswith(FORMULA_START) else text


def to_csv(header: list[str], rows: list[list[Any]]) -> bytes:
    """UTF-8 (BOM'lu, Excel Türkçe karakterleri doğru gösterir), ``;`` ayraçlı, her hücre tırnaklı."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow([cell(h) for h in header])
    writer.writerows([cell(v) for v in row] for row in rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _range(start: date | None, end: date | None) -> tuple[datetime | None, datetime | None]:
    if start and end and start > end:
        raise invalid("Başlangıç tarihi bitişten sonra olamaz.")
    lo = datetime.combine(start, time.min, UTC) if start else None
    hi = datetime.combine(end, time.min, UTC) + timedelta(days=1) if end else None    # bitiş günü dahil
    return lo, hi


# ---------------------------------------------------------------------------------------------- kişisel veri envanteri

PERSONAL_HEADER = ["Tüketici uygulama", "Üretici uygulama", "Ortam", "Paylaşım şeması", "Sözleşme sürümü", "Nesne",
                   "Sütun", "Veri sınıfı", "Sınıfın kaynağı", "Amaç", "Okuyabilen roller (tüketicide)",
                   "Erişim başlangıcı", "Erişimi açan talep", "Onaylayanlar", "Bağlantı durumu", "Sağlık", "Bağlantı no"]


def _column_history(done: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Tamamlanmış taleplerden her sütunun erişime hangi taleple girdiğini bul (kesme ve çıkarma sıfırlar)."""
    since: dict[tuple[str, str], dict[str, Any]] = {}
    for r in done:
        if r["kind"] == "revoke":
            since.clear()
            continue
        selected = {(o, c) for o, cols in (r["spec"].get("selection") or {}).items() for c in cols}
        for key in list(since):
            if key not in selected:
                del since[key]
        for key in selected:
            since.setdefault(key, r)
    return since


def personal_inventory(conn: Any) -> tuple[list[str], list[list[Any]]]:
    """Bugün açık bağlantılarda kişisel (ve sonradan kısıtlıya alınmış) her sütun: kim, neyi, hangi amaçla, kimin
    onayıyla, ne zamandan beri okuyor. Ölçüt son uygulanan durumdur (``applied_spec``), istenen değil. Onay bekleyen
    sınıf düşürmesi (ADR-0022) satırda görünür; karar verilene kadar sütun envanterde kalır."""
    names = catalog.app_names(conn)
    lowering = classes.pending_by_column(conn)
    envs = {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.environment")}
    subs = conn.execute(
        "SELECT s.id, s.status, s.health, s.applied_spec, ci.app AS consumer FROM orc.subscription s "
        "JOIN orc.app_instance ci ON ci.id = s.consumer_instance "
        "WHERE s.applied_spec IS NOT NULL ORDER BY ci.app, s.id").fetchall()
    out: list[list[Any]] = []
    for s in subs:
        spec = s["applied_spec"]
        contract_row = catalog.find_contract(conn, spec["producer"], spec["env"], spec["schema"])
        if contract_row is None:
            continue
        contract = catalog.contract_model(contract_row)
        source = {(o["name"], c["name"]): c.get("class_source", "")
                  for o in contract_row["content"].get("objects", []) for c in o.get("columns", [])}
        done = conn.execute("SELECT id, kind, spec, finished_at FROM orc.change_request WHERE subscription_id = %s "
                            "AND status = 'done' ORDER BY finished_at, id", (s["id"],)).fetchall()
        history = _column_history(done)
        approvers = _approvers(conn, [r["id"] for r in history.values()])
        for obj_name, cols in sorted((spec.get("selection") or {}).items()):
            obj = contract.object(obj_name)
            for col_name in cols:
                col = obj.column(col_name) if obj else None
                if col is None or col.classification not in ("personal", "restricted"):
                    continue
                req = history.get((obj_name, col_name))
                down = lowering.get((contract_row["id"], obj_name, col_name))
                out.append([
                    names.get(s["consumer"], s["consumer"]), names.get(spec["producer"], spec["producer"]),
                    envs.get(spec["env"], spec["env"]), spec["schema"], contract.version, obj_name, col_name,
                    CLASS_LABELS.get(col.classification, col.classification)
                    + (" (abonelikten sonra kısıtlıya alındı)" if col.classification == "restricted" else "")
                    + (f" — düşürme önerisi: → {CLASS_LABELS.get(down['new_class'], down['new_class'])} "
                       "(güvenlik onayı bekliyor)" if down else ""),
                    SOURCE_LABELS.get(source.get((obj_name, col_name), ""), ""), spec.get("purpose", ""),
                    ", ".join(spec.get("reader_roles") or []),
                    req["finished_at"] if req else None, f"T-{req['id']}" if req else "",
                    approvers.get(req["id"], "") if req else "",
                    SUB_STATUS.get(s["status"], s["status"]), HEALTH.get(s["health"], s["health"]), s["id"]])
    return PERSONAL_HEADER, out


def _approvers(conn: Any, request_ids: list[int]) -> dict[int, str]:
    if not request_ids:
        return {}
    rows = conn.execute(
        "SELECT a.request_id, a.username, a.capacity, a.verdict, a.decided_at, u.display_name, u.is_demo "
        "FROM orc.approval a JOIN orc.user_account u USING (username) WHERE a.request_id = ANY(%s) "
        "ORDER BY a.request_id, a.id", (sorted(set(request_ids)),)).fetchall()
    out: dict[int, list[str]] = {}
    for a in rows:
        verdict = "onay" if a["verdict"] == "approve" else "ret"
        demo = ", demo hesap" if a["is_demo"] else ""
        out.setdefault(a["request_id"], []).append(
            f"{a['display_name']} ({a['username']}; {approvals.LABELS.get(a['capacity'], a['capacity'])}; {verdict}{demo}; "
            f"{cell(a['decided_at'])})")
    return {k: " | ".join(v) for k, v in out.items()}


# ---------------------------------------------------------------------------------------------- talep ve onay geçmişi

REQUEST_HEADER = ["Talep", "Tür", "Durum", "Tüketici uygulama", "Üretici uygulama", "Ortam", "Paylaşım şeması",
                  "Talep eden", "Talep tarihi", "Karar tarihi", "Bitiş tarihi", "Üretim", "Kişisel veri", "Acil",
                  "Seçilen sütunlar", "Amaç", "Gerekçe", "Dış kayıt", "Kararlar", "Bağlantı no"]


def request_history(conn: Any, start: date | None, end: date | None) -> tuple[list[str], list[list[Any]]]:
    lo, hi = _range(start, end)
    names = catalog.app_names(conn)
    envs = {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.environment")}
    rows = conn.execute(
        "SELECT r.*, u.display_name FROM orc.change_request r LEFT JOIN orc.user_account u ON u.username = r.requested_by "
        "WHERE (%(lo)s::timestamptz IS NULL OR r.created_at >= %(lo)s) "
        "AND (%(hi)s::timestamptz IS NULL OR r.created_at < %(hi)s) ORDER BY r.id LIMIT %(max)s",
        {"lo": lo, "hi": hi, "max": MAX_ROWS}).fetchall()
    decisions = _approvers(conn, [r["id"] for r in rows])
    out = []
    for r in rows:
        spec, facts = r["spec"], r["facts"] or {}
        columns = sum(len(v) for v in (spec.get("selection") or {}).values())
        out.append([
            f"T-{r['id']}", plan_mod.KIND_LABELS.get(r["kind"], r["kind"]),
            requests.STATUS_LABELS.get(r["status"], r["status"]),
            names.get(spec.get("consumer", ""), spec.get("consumer", "")),
            names.get(spec.get("producer", ""), spec.get("producer", "")), envs.get(spec.get("env", ""), spec.get("env", "")),
            spec.get("schema", ""), f"{r['display_name'] or r['requested_by']} ({r['requested_by']})", r["created_at"],
            r["decided_at"], r["finished_at"], bool(facts.get("production")), bool(facts.get("personal")), r["emergency"],
            columns, spec.get("purpose", ""), r["justification"], r["external_ref"] or "", decisions.get(r["id"], ""),
            r["subscription_id"]])
    return REQUEST_HEADER, out


# ---------------------------------------------------------------------------------------------- denetim izi

AUDIT_HEADER = ["No", "Zaman", "Kim", "İşlem", "İşlem kodu", "Nesne türü", "Nesne", "Özet", "Ayrıntı (JSON)", "Özet zinciri"]


def audit_trail(conn: Any, start: date | None, end: date | None) -> tuple[list[str], list[list[Any]]]:
    """Zincir ``esm-orchestrator audit verify`` ile doğrulanır; dosyadaki özet zinciri karşılaştırma içindir."""
    lo, hi = _range(start, end)
    rows = conn.execute(
        "SELECT id, at, actor, action, object_type, object_id, summary, detail, hash FROM orc.audit_event "
        "WHERE (%(lo)s::timestamptz IS NULL OR at >= %(lo)s) AND (%(hi)s::timestamptz IS NULL OR at < %(hi)s) "
        "ORDER BY id LIMIT %(max)s", {"lo": lo, "hi": hi, "max": MAX_ROWS}).fetchall()
    return AUDIT_HEADER, [[r["id"], r["at"], r["actor"], audit.ACTION_LABELS.get(r["action"], r["action"]), r["action"],
                           r["object_type"], r["object_id"], r["summary"],
                           json.dumps(r["detail"], ensure_ascii=False, sort_keys=True), r["hash"]] for r in rows]


# ---------------------------------------------------------------------------------------------- giriş noktası

def build(conn: Any, who: str, report: str, *, start: date | None = None, end: date | None = None
          ) -> tuple[str, bytes, int]:
    """Raporu üret, dışa aktarmayı denetim izine yaz. (dosya adı, içerik, satır sayısı) döndürür."""
    if report not in REPORTS:
        raise invalid("Bilinmeyen rapor.")
    if report == "kisisel-veri":
        if start or end:
            raise invalid("Kişisel veri envanteri bugünkü durumu gösterir; tarih aralığı verilmez.")
        header, rows = personal_inventory(conn)
    elif report == "talepler":
        header, rows = request_history(conn, start, end)
    else:
        header, rows = audit_trail(conn, start, end)
    # Kayıt, raporun içeriğinden sonra yazılır: denetim izi raporu kendi dışa aktarma kaydını içermez.
    audit.record(conn, who, "audit_exported", "export", report, f"{REPORTS[report]} dışa aktarıldı ({len(rows)} satır)",
                 {"report": report, "rows": len(rows), "from": start.isoformat() if start else None,
                  "to": end.isoformat() if end else None, "truncated": len(rows) >= MAX_ROWS})
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    return f"esm-{report}-{today}.csv", to_csv(header, rows), len(rows)
