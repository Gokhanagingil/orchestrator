"""Öneri motoru, sapma ve etki analizi. Kurallıdır ve açıklanabilir: her öneri neden çıktığını, kimin işi olduğunu ve ne
yapılabileceğini söyler. Öneri bir şey değiştirmez; eylem her zaman dört gözlü bir taleptir (ADR-0001: orkestratör kendi
başına bağlantı açmaz).

Parmak izi aynı kaldıkça öneri tekrar üretilmez; reddedilen öneri aynı parmak iziyle yeniden açılmaz. Koşulu ortadan
kalkan açık öneri kendiliğinden "çözüldü" olur.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import audit
from ..core import catalog as core_catalog
from ..core import names
from ..core import plan as plan_mod
from ..core.approvals import Actor
from . import catalog, governance, migration
from . import usage as usage_mod
from .errors import forbidden, invalid, not_found
from .requests import spec_to_sub

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
KIND_LABELS = {
    "new_columns": "Yeni sütun", "new_object": "Yeni görünüm", "breaking_change": "Kırıcı değişiklik",
    "drift": "Sapma", "credential_age": "Parola yaşı", "health": "Bağlantı sağlığı", "agent_offline": "Ajan",
    "no_agent": "Ajan yok", "tls": "TLS", "failed_request": "Başarısız talep", "waiting_agent": "Ajan bekleniyor",
    "orphan": "Sahipsiz bağlantı", "classification_review": "Veri sınıfı", "demo_account": "Demo hesabı",
    "unused_contract": "Kullanılmayan sözleşme", "agent_token": "Ajan belirteci", "contract_migration": "Sürüm geçişi",
    "idle_subscription": "Okunmayan bağlantı", "agent_cert": "Ajan sertifikası",
}
DEFAULTS = governance.SPECS["insights"].defaults        # eşikler panelden dört gözle değişir (ADR-0011)


@dataclass
class Finding:
    kind: str
    severity: str
    title: str
    body: str
    key: str
    app: str | None = None
    subscription_id: int | None = None
    contract_id: int | None = None
    action: dict[str, Any] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return f"{self.kind}:" + hashlib.sha256(self.key.encode()).hexdigest()[:24]


def settings(conn: Any) -> dict[str, Any]:
    return governance.current(conn, "insights")


def _latest_snapshots(conn: Any, ids: tuple[int, ...] | None = None) -> dict[int, dict[str, Any]]:
    """Her örneğin son katalog görüntüsü: ``{instance_id: {"content": …, "received_at": …}}``."""
    rows = conn.execute("SELECT DISTINCT ON (instance_id) instance_id, content, received_at FROM orc.catalog_snapshot "
                        "WHERE %(all)s OR instance_id = ANY(%(ids)s) ORDER BY instance_id, received_at DESC",
                        {"all": ids is None, "ids": list(ids or ())}).fetchall()
    return {r["instance_id"]: r for r in rows}


def _fresh(snaps: dict[int, dict[str, Any]], instance_id: int, since: Any) -> dict[str, Any] | None:
    """Bağlantının son değişikliğinden sonra alınmış görüntü; daha eskisi sapma için kullanılmaz (yanlış alarm verir)."""
    row = snaps.get(instance_id)
    return row["content"] if row and row["received_at"] >= since else None


def drift(conn: Any, s: dict[str, Any], sub: Any, contract: Any, producer: dict[str, Any] | None,
          snaps: dict[int, dict[str, Any]] | None = None) -> list[core_catalog.Drift]:
    """Onaylı tanım ile tüketici/üreticideki gerçek durum arasındaki fark. ``s``: abonelik satırı (updated_at,
    consumer_instance, producer_instance)."""
    if snaps is None:
        snaps = _latest_snapshots(conn, (s["consumer_instance"], s["producer_instance"]))
    since = s["updated_at"]
    found = core_catalog.consumer_drift(sub, contract, _fresh(snaps, s["consumer_instance"], since), plan_mod.server(sub))
    if producer:
        role = plan_mod.producer_role(sub, catalog.instance_model(producer))
        found += core_catalog.producer_drift(sub, _fresh(snaps, s["producer_instance"], since), role, producer["adapter"])
    return found


def _subscriptions(conn: Any) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT s.*, c.id AS contract_id, c.status AS contract_status, c.instance_id AS producer_instance, "
        "c.schema_name, c.version, c.deprecation_date, ci.app AS consumer_app, ci.env FROM orc.subscription s "
        "JOIN orc.contract c ON c.id = s.contract_id JOIN orc.app_instance ci ON ci.id = s.consumer_instance").fetchall()


def _names(conn: Any) -> dict[str, str]:
    return catalog.app_names(conn)


def _rules_subscriptions(conn: Any, cfg: dict[str, Any], snaps: dict[int, dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    nm = _names(conn)
    en = {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.environment")}
    now = datetime.now(UTC)
    contracts: dict[int, Any] = {}
    successors: dict[int, Any] = {}
    instances = {r["id"]: r for r in catalog.list_instances(conn)}
    measured = usage_mod.load(conn)
    busy = {r["subscription_id"] for r in conn.execute(
        "SELECT DISTINCT subscription_id FROM orc.change_request WHERE status IN ('pending', 'approved', 'applying')")}
    for s in _subscriptions(conn):
        if s["status"] not in ("active", "broken"):
            continue
        spec = s["applied_spec"] or s["spec"]
        sub = spec_to_sub(spec, s["version"])
        if s["contract_id"] not in contracts:
            contracts[s["contract_id"]] = catalog.contract_model(catalog.get_contract(conn, s["contract_id"]))
        contract = contracts[s["contract_id"]]
        who = f"{nm.get(sub.consumer, sub.consumer)} ← {nm.get(sub.producer, sub.producer)} ({en.get(sub.env, sub.env)})"
        sid = s["id"]
        # Sahipsiz: sözleşme emekliye ayrıldı.
        if s["contract_status"] == "retired":
            out.append(Finding("orphan", "critical", f"{who}: üretici paylaşım şemasını kaldırdı",
                               f"{sub.producer} artık {sub.schema} sözleşmesini yayınlamıyor; sorgular hata verir. Ben "
                               "olsam: üretici sahibiyle yeni sürüme (ör. _v2) geçişi planlar, sonra bu bağlantıyı keserdim.",
                               f"orphan:{sid}", sub.consumer, sid, s["contract_id"], {"type": "revoke"}))
            continue
        # Sürüm geçişi (ADR-0018): sözleşmenin yeni sürümü yayımda.
        if s["contract_id"] not in successors:
            successors[s["contract_id"]] = migration.successor(conn, catalog.get_contract(conn, s["contract_id"]))
        cut_suggested = False
        if successors[s["contract_id"]] is not None:
            found = _migration(conn, s, sub, who, successors[s["contract_id"]], nm)
            cut_suggested = any(f.action.get("type") == "revoke" for f in found)
            out += found
        # Okunmayan bağlantı (ADR-0020): kesme önerisi zaten varsa ya da talep açıksa tekrarlanmaz.
        if s["status"] == "active" and sid not in busy and not cut_suggested and sid in measured:
            out += _idle(s, sub, who, usage_mod.brief(conn, s, measured[sid], now), cfg["idle_subscription_days"])
        # Sapma: tüketici ve üreticideki gerçek durum.
        drifts = drift(conn, s, sub, contract, instances.get(s["producer_instance"]), snaps)
        breaking = [d for d in drifts if d.code.startswith("contract_")]
        other = [d for d in drifts if not d.code.startswith("contract_") and d.code != "no_snapshot"]
        if breaking:
            out.append(Finding("breaking_change", "critical", f"{who}: kırıcı sözleşme değişikliği",
                               " ".join(d.message for d in breaking) + " Ben olsam: kaldırılan sütunu bağlantıdan çıkaran "
                               "bir değişiklik talebi açar, tüketici ekibine sorgularını gözden geçirmesini söylerdim.",
                               f"breaking:{sid}:" + "|".join(d.message for d in breaking), sub.consumer, sid,
                               s["contract_id"], {"type": "modify"}))
        if other:
            sev = "critical" if any(d.severity == "error" for d in other) else "warning"
            out.append(Finding("drift", sev, f"{who}: onaylı tanım ile veritabanı ayrışmış",
                               " ".join(d.message for d in other) + " Elle yapılan değişiklik olabilir. Ben olsam: "
                               "değişikliği kimin yaptığını öğrenir, istenen durumu yeniden uygulatırdım (kimlik yenileme "
                               "talebi tanımları da eşitler).", f"drift:{sid}:" + "|".join(d.message for d in other),
                               sub.consumer, sid, s["contract_id"], {"type": "rotate"}))
        # Yeni sütun/görünüm: abone olunan görünüme sonradan eklenenler.
        if contract is not None:
            since = s["created_at"]
            added = conn.execute(
                "SELECT kind, object_name, column_name FROM orc.contract_change WHERE contract_id = %s AND detected_at > %s "
                "AND kind IN ('column_added', 'object_added') ORDER BY id", (s["contract_id"], since)).fetchall()
            new_cols: dict[str, list[str]] = {}
            for ch in added:
                if ch["kind"] == "column_added" and ch["object_name"] in sub.selection:
                    obj = contract.object(ch["object_name"])
                    col = obj.column(ch["column_name"]) if obj else None
                    if col and col.name not in sub.selection[obj.name] and col.classification != "restricted":
                        new_cols.setdefault(obj.name, []).append(col.name)
            if new_cols:
                listed = "; ".join(f"{o}: {', '.join(c)}" for o, c in sorted(new_cols.items()))
                personal = [f"{o}.{c}" for o, cs in new_cols.items() for c in cs
                            if contract.object(o).column(c).classification == "personal"]
                note = (f" Dikkat: {', '.join(personal)} kişisel veri; eklenirse güvenlik onayı ve amaç gerekir."
                        if personal else "")
                out.append(Finding("new_columns", "info", f"{who}: kullandığınız görünüme yeni sütun eklendi",
                                   f"{listed}. Gerekiyorsa tek adımda bağlantıya ekleyebilirsiniz; gerekmiyorsa bu öneriyi "
                                   f"kapatın.{note}", f"newcols:{sid}:{json.dumps(new_cols, sort_keys=True)}",
                                   sub.consumer, sid, s["contract_id"], {"type": "modify", "add": new_cols}))
            new_objs = sorted({ch["object_name"] for ch in added if ch["kind"] == "object_added"
                               and ch["object_name"] not in sub.selection and contract.object(ch["object_name"])})
            if new_objs:
                out.append(Finding("new_object", "info", f"{who}: sözleşmeye yeni görünüm eklendi",
                                   f"{nm.get(sub.producer, sub.producer)} {sub.schema} içinde yeni görünüm yayınladı: "
                                   f"{', '.join(new_objs)}.", f"newobj:{sid}:{','.join(new_objs)}", sub.consumer, sid,
                                   s["contract_id"], {"type": "modify", "objects": new_objs}))
        # Parola yaşı ve sağlık.
        rotated = s["credential_rotated_at"]
        if sub.auth == "scram" and rotated and now - rotated > timedelta(days=cfg["credential_max_age_days"]):
            days = (now - rotated).days
            out.append(Finding("credential_age", "warning", f"{who}: bağlantı parolası {days} gündür değişmedi",
                               f"Kurum politikası {cfg['credential_max_age_days']} gün. Yenileme kesintisizdir; parola "
                               "tüketicide üretilir, kimse görmez.", f"cred:{sid}:{rotated.date()}", sub.consumer, sid,
                               s["contract_id"], {"type": "rotate"}))
        if s["health"] in ("down", "degraded"):
            detail = s["health_detail"] or {}
            out.append(Finding("health", "critical" if s["health"] == "down" else "warning",
                               f"{who}: bağlantı {'çalışmıyor' if s['health'] == 'down' else 'sorunlu'}",
                               (detail.get("label") or "Son yoklama başarısız.") + (
                                   f" ({detail['message']})" if detail.get("message") else ""),
                               f"health:{sid}:{s['health']}:{detail.get('code', '')}", sub.consumer, sid,
                               s["contract_id"]))
    return out


def _idle(s: dict[str, Any], sub: Any, who: str, info: dict[str, Any], threshold: int) -> list[Finding]:
    """Bilgi düzeyi: ölçüm "en az" bilgisidir, karar tüketici sahibinindir. Son okuma parmak izine girer: kapatılan öneri,
    bağlantı yeniden okunup sonra yine boşta kalırsa yeniden açılır."""
    if not usage_mod.idle(info, threshold):
        return []
    since = info["observed_since"]
    if info["state"] == "not_seen":
        title, seen = f"{who}: {info['observed_days']} gündür okuma görülmedi", "hiç okuma görülmedi"
    else:
        title = f"{who}: {info['days']} gündür okunmuyor"
        seen = f"son okuma {info['last_read_at']:%d.%m.%Y}"
    body = (f"Üretici ajanı bu bağlantının oturumlarını {since:%d.%m.%Y} tarihinden beri izliyor; {seen}. Ayda bir "
            "çalışan iş ya da çok kısa süren oturumlar görülmemiş olabilir. Ben olsam: tüketici sahibine sorar, gerçekten "
            "kullanılmıyorsa bağlantıyı keserdim; açık duran erişim gereksiz risktir. Gerekirse yeniden istemek kolaydır.")
    last = info["last_read_at"].date().isoformat() if info.get("last_read_at") else "yok"
    return [Finding("idle_subscription", "info", title, body, f"idle:{s['id']}:{last}", sub.consumer, s["id"],
                    s["contract_id"], {"type": "revoke"})]


def _migration(conn: Any, s: dict[str, Any], sub: Any, who: str, succ: dict[str, Any], nm: dict[str, str]) -> list[Finding]:
    """Eski sürümdeki bağlantı için tek öneri: geçiş başlamadıysa "yeni sürüme geçin", iki sürüm yan yanaysa "eskisini
    kesin". Kapanış tarihi yaklaştıkça önem artar; önem parmak izine girer, böylece kapatılmış bilgi önerisi tarih
    yaklaşınca uyarı olarak yeniden açılır. Yeni sürüm talebi açıksa öneri üretilmez (eylem zaten sürüyor)."""
    succ_sub = migration.successor_subscription(conn, s["consumer_instance"], succ["id"])
    st = migration.stage(s["status"], succ_sub)
    deadline = s["deprecation_date"] if s["contract_status"] == "deprecated" else None
    sev, days = migration.urgency(deadline)
    if deadline is None:
        when = " Üretici henüz kapanış tarihi vermedi."
    elif days is not None and days < 0:
        when = f" Eski sürümün kapanış tarihi ({deadline:%d.%m.%Y}) geçti; üretici şemayı her an kaldırabilir."
    else:
        when = f" Eski sürümün kapanış tarihi {deadline:%d.%m.%Y} ({days} gün kaldı)."
    sid = s["id"]
    if st == "not_started":
        return [Finding("contract_migration", sev, f"{who}: {succ['schema_name']} yayımlandı, yeni sürüme geçin",
                        f"{nm.get(sub.producer, sub.producer)} {sub.schema} yerine {succ['schema_name']} yayımladı.{when} "
                        "Ben olsam: geçiş yardımcısıyla yeni sürüme bağlantı talebi açar (eski bağlantı çalışmaya devam "
                        "eder), tüketici ekibine sorgularını yeni şemaya taşıtır, sonra eski bağlantıyı keserdim.",
                        f"migrate:{sid}:{succ['id']}:{sev}", sub.consumer, sid, s["contract_id"], {"type": "migrate"})]
    if st == "parallel":
        local = (succ_sub["applied_spec"] or succ_sub["spec"]).get("local_schema")
        return [Finding("contract_migration", sev, f"{who}: iki sürüm yan yana, taşıma bitince eski bağlantıyı kesin",
                        f"Yeni sürüm bağlantısı (B-{succ_sub['id']}, yerel şema {local}) çalışıyor.{when} Tüketici "
                        f"sorgularını {local} şemasına taşıdıysa eski bağlantı için kesme talebi açın.",
                        f"migratecut:{sid}:{succ_sub['id']}:{sev}", sub.consumer, sid, s["contract_id"],
                        {"type": "revoke"})]
    return []


def _rules_platform(conn: Any, cfg: dict[str, Any], snaps: dict[int, dict[str, Any]], allow_demo: bool,
                    production: bool) -> list[Finding]:
    out: list[Finding] = []
    nm = _names(conn)
    en = {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.environment")}
    limit = timedelta(minutes=cfg["agent_offline_minutes"])
    now = datetime.now(UTC)
    used = {r["instance_id"] for r in conn.execute(
        "SELECT s.consumer_instance AS instance_id FROM orc.subscription s WHERE s.status NOT IN ('draft', 'revoked') "
        "UNION SELECT c.instance_id FROM orc.subscription s JOIN orc.contract c ON c.id = s.contract_id "
        "WHERE s.status NOT IN ('draft', 'revoked')")}
    for inst in catalog.list_instances(conn):
        label = f"{nm.get(inst['app'], inst['app'])} · {inst['env_name']}"
        if inst["agent_id"] is None:
            if inst["id"] in used:
                out.append(Finding("no_agent", "warning", f"{label}: ajan kayıtlı değil",
                                   "Bu örneğin bağlantıları var ama ajanı yok; onaylanan talepler uygulanamaz. Uygulamalar "
                                   "ekranından ajan kaydedin.", f"noagent:{inst['id']}", inst["app"]))
        else:
            seen = conn.execute("SELECT last_seen_at FROM orc.agent WHERE id = %s", (inst["agent_id"],)).fetchone()
            last = seen["last_seen_at"] if seen else None
            if last is None:
                out.append(Finding("agent_offline", "warning", f"{label}: ajan kaydedildi ama hiç bağlanmadı",
                                   "Ajan sunucusunda `esm-agent check --config …` çalıştırın; çıktı eksikleri gösterir.",
                                   f"agentnew:{inst['agent_id']}", inst["app"]))
            elif now - last > limit:
                out.append(Finding("agent_offline", "warning", f"{label}: ajan {int((now - last).total_seconds() // 60)} "
                                   "dakikadır görünmüyor", "Ajan çalışmıyor ya da orkestratöre ulaşamıyor. Bağlantılar "
                                   "çalışmaya devam eder; yalnız yeni talepler ve sağlık ölçümü durur.",
                                   f"agentoff:{inst['agent_id']}", inst["app"]))
        if inst["is_production"] and inst["sslmode"] in ("require", "prefer"):
            out.append(Finding("tls", "info", f"{label}: TLS sertifikası doğrulanmıyor",
                               f"sslmode={inst['sslmode']}. Ben olsam kurum CA'sıyla verify-full'a geçerdim; araya girme "
                               "saldırısını önler.", f"tls:{inst['id']}:{inst['sslmode']}", inst["app"]))
        snap = (snaps.get(inst["id"]) or {}).get("content") or {}
        if (snap.get("agent_role") or {}).get("superuser"):
            out.append(Finding("agent_offline", "critical", f"{label}: ajan süper kullanıcıyla bağlanıyor",
                               "Ajan rolü gereğinden yetkili (ADR-0002). `esm-agent bootstrap-sql` çıktısındaki rolü "
                               "kullanın.", f"agentsuper:{inst['id']}", inst["app"]))
    out += _rules_agent_tokens(conn, nm, en, now)
    out += _rules_agent_certs(conn, nm, en, now)
    for r in conn.execute("SELECT r.id, r.status, r.spec->>'consumer' AS consumer, r.error FROM orc.change_request r "
                          "WHERE r.status IN ('failed', 'approved') ORDER BY r.id").fetchall():
        if r["status"] == "failed":
            label = (r["error"] or {}).get("label", "bilinmeyen hata")
            out.append(Finding("failed_request", "warning", f"T-{r['id']} başarısız: {label}",
                               "Talep ayrıntısında hangi aşamada durduğu ve nedeni yazıyor; nedeni giderip yeniden "
                               "deneyin.", f"failed:{r['id']}", r["consumer"], action={"type": "open_request",
                                                                                       "request_id": r["id"]}))
        else:
            out.append(Finding("waiting_agent", "warning", f"T-{r['id']} onaylandı, ajan bekleniyor",
                               "Ajan bağlandığında uygulama kendiliğinden başlar.", f"waiting:{r['id']}", r["consumer"],
                               action={"type": "open_request", "request_id": r["id"]}))
    for c in conn.execute(
            "SELECT c.id, c.schema_name, i.app, i.env, c.content, c.first_seen_at FROM orc.contract c JOIN orc.app_instance i "
            "ON i.id = c.instance_id WHERE c.status = 'published'").fetchall():
        where = f"{nm.get(c['app'], c['app'])} · {en.get(c['env'], c['env'])} {c['schema_name']}"
        guessed = [f"{o['name']}.{col['name']}" for o in c["content"].get("objects", []) for col in o["columns"]
                   if col.get("class_source") == "guess" and col["classification"] in ("personal", "restricted")]
        if guessed:
            out.append(Finding("classification_review", "info",
                               f"{where}: {len(guessed)} sütunun veri sınıfı tahmin",
                               "Kişisel ya da kısıtlı sanılan sütunlar: " + ", ".join(guessed[:8])
                               + (" …" if len(guessed) > 8 else "") + ". Üretici sahibi onaylarsa onay süreci doğru işler.",
                               f"class:{c['id']}:{','.join(guessed)}", c["app"], contract_id=c["id"]))
        subs = conn.execute("SELECT 1 FROM orc.subscription WHERE contract_id = %s AND status <> 'revoked' LIMIT 1",
                            (c["id"],)).fetchone()
        if not subs and now - c["first_seen_at"] > timedelta(days=cfg["unused_contract_days"]):
            out.append(Finding("unused_contract", "info", f"{where} kimse tarafından kullanılmıyor",
                               "Yayında ama aboneliği yok. Bilinçliyse sorun değil; değilse "
                               "kaldırmak yüzeyi küçültür.", f"unused:{c['id']}", c["app"], contract_id=c["id"]))
    demos = [r["username"] for r in conn.execute("SELECT username FROM orc.user_account WHERE is_demo AND NOT disabled")]
    if demos and (production or allow_demo):
        out.append(Finding("demo_account", "warning" if production else "info", "Demo onaylayıcı hesabı etkin",
                           f"{', '.join(demos)} dört göz kuralında onaylayıcı. Canlıya geçmeden gerçek güvenlik "
                           "onaylayıcısı tanımlayıp demo hesabını kapatın.", f"demo:{','.join(demos)}"))
    return out


def _rules_agent_tokens(conn: Any, nm: dict[str, str], en: dict[str, str], now: datetime) -> list[Finding]:
    """Ajan belirtecini ömrünün son üçte birinde kendisi yeniler (ADR-0012). Son altıda birine girildiyse yenileme olmamış
    demektir: ajan çalışmıyor, eski sürüm ya da durum dizinine yazamıyor. Süre dolarsa ajan bağlanamaz."""
    out: list[Finding] = []
    for a in conn.execute("SELECT a.id, a.token_issued_at, a.token_expires_at, i.app, i.env FROM orc.agent a "
                          "JOIN orc.app_instance i ON i.id = a.instance_id WHERE a.status <> 'revoked'").fetchall():
        label = f"{nm.get(a['app'], a['app'])} · {en.get(a['env'], a['env'])}"
        issued, expires = a["token_issued_at"], a["token_expires_at"]
        key = f"{a['id']}:{expires.isoformat()}"
        if now >= expires:
            out.append(Finding("agent_token", "critical", f"{label}: ajan belirtecinin süresi doldu",
                               "Ajan orkestratöre bağlanamıyor; onaylanan talepler uygulanmaz, sağlık ölçümü durdu. "
                               "Bağlantılar çalışmaya devam eder. Uygulama sayfasından ajanı yeniden kaydedip yeni "
                               "belirteci ajan sunucusuna yazın.", f"tokendead:{key}", a["app"]))
        elif now >= expires - (expires - issued) / 6:
            days = (expires - now) // timedelta(days=1)
            out.append(Finding("agent_token", "warning",
                               f"{label}: ajan belirteci {f'{days} gün' if days else 'bir günden az'} sonra bitiyor",
                               "Ajan belirtecini ömrünün son üçte birinde kendisi yeniler; bu ajan yenilemedi. Ajan "
                               "çalışmıyor, eski sürüm ya da durum dizinine yazamıyor olabilir: `esm-agent check` çıktısına "
                               "ve ajan günlüğüne bakın. Süre dolarsa yeniden kayıt gerekir.", f"tokenold:{key}", a["app"]))
    return out


CERT_WARN_DAYS, CERT_CRITICAL_DAYS = 30, 7


def _rules_agent_certs(conn: Any, nm: dict[str, str], en: dict[str, str], now: datetime) -> list[Finding]:
    """Ajanın kullandığı istemci sertifikasının bitişi (ADR-0021). Yalnız ters vekilin doğruladığı ve ajana bağlanan
    sertifika için; bitiş tarihi ajanın bildirimidir. Süresi dolan sertifikayı vekil reddeder: ajan bağlanamaz."""
    out: list[Finding] = []
    for a in conn.execute("SELECT a.id, a.capabilities -> 'client_cert' ->> 'not_after' AS not_after, i.app, i.env "
                          "FROM orc.agent a JOIN orc.app_instance i ON i.id = a.instance_id "
                          "WHERE a.status <> 'revoked' AND a.client_cert_status = 'bound'").fetchall():
        try:
            ends = datetime.fromisoformat(a["not_after"]) if a["not_after"] else None
        except ValueError:
            ends = None
        if ends is None or ends.tzinfo is None:
            continue
        days = (ends - now) // timedelta(days=1)
        if days >= CERT_WARN_DAYS:
            continue
        label = f"{nm.get(a['app'], a['app'])} · {en.get(a['env'], a['env'])}"
        title = (f"{label}: ajan sertifikasının süresi doldu" if ends <= now else
                 f"{label}: ajan sertifikası {f'{days} gün' if days else 'bir günden az'} sonra bitiyor")
        out.append(Finding("agent_cert", "critical" if days < CERT_CRITICAL_DAYS else "warning", title,
                           "Süresi dolan sertifikayı ters vekil reddeder; ajan orkestratöre bağlanamaz, onaylanan talepler "
                           "uygulanmaz. Bağlantılar çalışmaya devam eder. Kurum PKI'sinden aynı adla "
                           f"(esm-agent.{a['app']}.{a['env']}) yeni sertifika alıp ajan sunucusunda aynı dosya yoluna "
                           "yazın ve ajanı yeniden başlatın.", f"cert:{a['id']}:{ends.isoformat()}", a["app"]))
    return out


REFRESH_LOCK = 0x45534D4F52430003         # panel istekleri ve bildirim işçisi aynı anda yenilemez (kilitlenme olmasın)


def refresh(conn: Any, *, allow_demo: bool = False, production: bool = False) -> dict[str, int]:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (REFRESH_LOCK,))
    cfg = settings(conn)
    snaps = _latest_snapshots(conn)
    findings = _rules_subscriptions(conn, cfg, snaps) + _rules_platform(conn, cfg, snaps, allow_demo, production)
    current = set()
    for f in findings:
        current.add(f.fingerprint)
        conn.execute(
            "INSERT INTO orc.suggestion (fingerprint, kind, severity, title, body, app, subscription_id, contract_id, "
            "action) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (fingerprint) DO UPDATE SET "
            "severity = EXCLUDED.severity, title = EXCLUDED.title, body = EXCLUDED.body, action = EXCLUDED.action, "
            "status = CASE WHEN orc.suggestion.status = 'resolved' THEN 'open' ELSE orc.suggestion.status END, "
            "updated_at = CASE WHEN orc.suggestion.status = 'resolved' THEN now() ELSE orc.suggestion.updated_at END",
            (f.fingerprint, f.kind, f.severity, f.title[:300], f.body[:2000], f.app, f.subscription_id, f.contract_id,
             json.dumps(f.action)))
    resolved = 0
    for row in conn.execute("SELECT id, fingerprint FROM orc.suggestion WHERE status = 'open'").fetchall():
        if row["fingerprint"] not in current:
            conn.execute("UPDATE orc.suggestion SET status = 'resolved', updated_at = now() WHERE id = %s", (row["id"],))
            resolved += 1
    return {"open": len(current), "resolved": resolved}


def list_suggestions(conn: Any, status: str = "open", app: str | None = None) -> list[dict[str, Any]]:
    if status not in ("open", "accepted", "dismissed", "resolved", "all"):
        raise invalid("Durum geçersiz.")
    rows = conn.execute("SELECT * FROM orc.suggestion WHERE (%(status)s = 'all' OR status = %(status)s) "
                        "AND (%(app)s::text IS NULL OR app = %(app)s) ORDER BY updated_at DESC LIMIT 300",
                        {"status": status, "app": app}).fetchall()
    for r in rows:
        r["kind_label"] = KIND_LABELS.get(r["kind"], r["kind"])
    return sorted(rows, key=lambda r: (SEVERITY_ORDER.get(r["severity"], 9), -r["id"]))


def decide(conn: Any, who: Actor, sid: int, verdict: str, note: str) -> None:
    row = conn.execute("SELECT * FROM orc.suggestion WHERE id = %s FOR UPDATE", (sid,)).fetchone()
    if row is None:
        raise not_found("Öneri")
    if "admin" not in who.roles and (row["app"] is None or row["app"] not in who.owns):
        raise forbidden("Öneriyi platform yöneticisi ya da ilgili uygulamanın sahibi kapatır.")
    if verdict not in ("accepted", "dismissed"):
        raise invalid("Karar accepted ya da dismissed olmalı.")
    if verdict == "dismissed" and len(note.strip()) < 5:
        raise invalid("Öneriyi kapatırken kısa bir gerekçe yazın (aynı öneri bir daha gösterilmez).")
    conn.execute("UPDATE orc.suggestion SET status = %s, decided_by = %s, decision_note = %s, updated_at = now() "
                 "WHERE id = %s", (verdict, who.username, note.strip()[:1000], sid))
    audit.record(conn, who.username, "suggestion_" + verdict, "suggestion", sid,
                 f"Öneri {'kabul edildi' if verdict == 'accepted' else 'kapatıldı'}: {row['title'][:120]}",
                 {"note": note.strip()[:500]})


# --------------------------------------------------------------------------------------------- etki analizi

def usage(conn: Any, contract_id: int) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Sözleşmenin her görünüm/sütununu hangi bağlantı kullanıyor (üretici bir sütunu kaldırmadan önce bakar)."""
    nm = _names(conn)
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for s in conn.execute("SELECT s.id, s.status, s.spec, s.applied_spec, ci.app, ci.env, e.name AS env_name "
                          "FROM orc.subscription s JOIN orc.app_instance ci ON ci.id = s.consumer_instance "
                          "JOIN orc.environment e ON e.key = ci.env WHERE s.contract_id = %s "
                          "AND s.status NOT IN ('draft', 'revoked')", (contract_id,)).fetchall():
        spec = s["applied_spec"] or s["spec"]
        for obj, cols in (spec.get("selection") or {}).items():
            for col in cols:
                out.setdefault(obj, {}).setdefault(col, []).append(
                    {"subscription_id": s["id"], "consumer": s["app"], "consumer_name": nm.get(s["app"], s["app"]),
                     "env": s["env"], "env_name": s["env_name"], "status": s["status"]})
    return out


def impact(conn: Any, contract_id: int, obj: str, column: str | None = None) -> dict[str, Any]:
    """'Bu görünümü/sütunu kaldırırsam ne olur?' Etkilenen bağlantılar ve güvenli sıra."""
    row = catalog.get_contract(conn, contract_id)
    if not names.is_ident(obj) or (column is not None and not names.is_ident(column)):
        raise invalid("Görünüm ya da sütun adı geçersiz.")
    use = usage(conn, contract_id).get(obj, {})
    affected: dict[int, dict[str, Any]] = {}
    for col, subs in use.items():
        if column is None or col == column:
            for s in subs:
                affected.setdefault(s["subscription_id"], {**s, "columns": []})["columns"].append(col)
    items = sorted(affected.values(), key=lambda a: (a["consumer"], a["env"]))
    target = f"{obj}.{column}" if column else obj
    if not items:
        steps = [f"{target} hiçbir bağlantıda kullanılmıyor; kaldırmak tüketicileri etkilemez. Katalog bir sonraki "
                 "anlık görüntüde değişikliği kaydeder."]
    else:
        steps = [
            f"1. Etkilenen {len(items)} bağlantının sahiplerine haber verin: "
            + ", ".join(f"{a['consumer_name']} ({a['env_name']})" for a in items) + ".",
            f"2. Her biri için {target} öğesini bağlantıdan çıkaran değişiklik talebi açılsın (kesintisiz).",
            "3. Talepler tamamlanınca üreticide kaldırın. Daha güvenlisi: kırıcı değişikliği yeni sürüm şemasında "
            f"(ör. {names.share_base(row['schema_name'])}_v{row['version'] + 1}) yayınlayıp eskisini bir süre yaşatmak.",
        ]
    return {"contract_id": contract_id, "target": target, "affected": items, "breaking": bool(items), "steps": steps}
