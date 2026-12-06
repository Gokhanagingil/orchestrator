"""Sade Türkçe açıklamalar: abonelik özeti, plan adımları, işlem cümleleri. Ekranda, onay kutusunda ve denetim izinde
aynı metin kullanılır; DBA olmayan biri ne olacağını buradan anlar."""
from __future__ import annotations

from typing import Any

from .classify import LABELS as CLASS_LABELS
from .model import Contract, Instance, Subscription
from .plan import KIND_LABELS, Phase, Plan
from .text import join_tr

STEP_LABELS = {"prepare": "hazırlık", "apply": "uygulama", "finalize": "tamamlama"}
SIDE_LABELS = {"consumer": "tüketici", "producer": "üretici"}


def scope_text(scope: dict[str, Any]) -> str:
    """Evren kapsamının cümlesi (Evren'in kendi scope_text'iyle aynı anlam)."""
    if not scope:
        return "Evren'in öntanımlı kapsamı: bütün sınıflar, sağlayıcının ve bütün müşterilerin CI'ları, emekliler dahil."
    classes = scope.get("classes")
    cls = "bütün CI sınıfları" if not classes else join_tr(list(classes)) + " (alt sınıflarıyla)"
    who = []
    if scope.get("provider", True):
        who.append("sağlayıcının kendi CI'ları")
    customers = scope.get("customers", "all")
    if customers == "all":
        who.append("bütün müşterilerin CI'ları")
    elif isinstance(customers, list) and customers:
        who.append("şu müşterilerin CI'ları: " + join_tr(customers[:5]) + (" …" if len(customers) > 5 else ""))
    retired = "emekli CI'lar dahil" if scope.get("retired", True) else "emekli CI'lar hariç"
    return f"Satır kapsamı: {cls}; {join_tr(who) if who else 'hiçbir CI'}; {retired}."


def summary(sub: Subscription, contract: Contract | None, producer: Instance | None, names: dict[str, str],
            env_name: str | None = None) -> list[str]:
    """Aboneliğin sade özeti (paragraflar). ``names``: uygulama anahtarı → görünen ad; ``env_name``: ortamın görünen adı."""
    cons, prod = names.get(sub.consumer, sub.consumer), names.get(sub.producer, sub.producer)
    objs = sorted(sub.selection)
    lines = [f"{cons}, {prod} uygulamasının {sub.schema} sözleşmesinden {len(objs)} görünümde "
             f"{sub.columns_count()} sütunu salt okunur okuyacak ({env_name or sub.env} ortamı)."]
    parts = [f"{o} ({', '.join(sub.selection[o][:8])}{' …' if len(sub.selection[o]) > 8 else ''})" for o in objs]
    if parts:
        lines.append("Okunacaklar: " + "; ".join(parts) + ".")
    if contract:
        flagged = []
        for o in objs:
            obj = contract.object(o)
            for c in sub.selection[o]:
                col = obj.column(c) if obj else None
                if col and col.classification in ("personal", "restricted"):
                    flagged.append(f"{o}.{c} ({CLASS_LABELS[col.classification].lower()})")
        if flagged:
            lines.append("Dikkat: " + join_tr(flagged[:8]) + (" …" if len(flagged) > 8 else "") + ".")
    if sub.auth == "scram":
        lines.append(f"Kimlik doğrulama: parola {cons} veritabanında üretilir ve orada kalır; üreticiye yalnız tek yönlü "
                     "doğrulayıcısı (SCRAM) gider. Orkestratör parolayı hiç görmez.")
    else:
        lines.append("Kimlik doğrulama: kurum sertifikası. Tüketici veritabanında bir kez süper kullanıcı işlemi gerekir.")
    if producer:
        ep = producer.endpoint
        lines.append(f"Bağlantı {cons} veritabanından {ep.host}:{ep.port}/{ep.dbname} adresine TLS ({ep.sslmode}) ile kurulur;"
                     f" en çok {sub.connection_limit} eşzamanlı bağlantı, sorgu başına en çok "
                     f"{sub.statement_timeout_ms // 1000} saniye.")
    tables = join_tr([f"{sub.local_schema}.{o}" for o in objs[:6]]) + (" …" if len(objs) > 6 else "")
    lines.append(f"{cons} tarafında tablolar {tables} adıyla görünür; okuyabilen rol: {join_tr(sub.reader_roles)}.")
    if producer and producer.adapter == "evren":
        lines.append(scope_text(sub.scope))
    lines.append(f"Amaç: {sub.purpose.strip()}")
    return lines


def op_text(op: dict[str, Any]) -> str:
    """Tek işlemin cümlesi."""
    k = op["op"]
    if k == "fdw_server":
        return f"{op['host']}:{op['port']}/{op['dbname']} için yabancı sunucu tanımı ({op['server']}, TLS {op['sslmode']})."
    if k == "fdw_credential":
        if op["method"] == "cert":
            return f"{op['local_role']} rolü için sertifikalı bağlantı bilgisi ({op['remote_user']} olarak)."
        return {"apply": f"{op['local_role']} rolü için bağlantı parolası üretilir ve kaydedilir; "
                         "yalnız doğrulayıcısı gönderilir.",
                "stage": "Yeni parola üretilir ve bekletilir; yalnız doğrulayıcısı gönderilir.",
                "commit": "Bekletilen yeni parola bağlantı bilgisine yazılır."}[op["stage"]]
    if k == "managed_schema":
        return f"{op['schema']} şeması (orkestratörün yönettiği şema olarak işaretlenir)."
    if k == "foreign_table":
        return (f"{op['schema']}.{op['name']} yabancı tablosu: {len(op['columns'])} sütun "
                f"({op['remote_schema']}.{op['remote_name']}).")
    if k == "drop_foreign_table":
        return f"{op['schema']}.{op['name']} yabancı tablosu kaldırılır."
    if k == "grant_select":
        return f"{join_tr(op['roles'])} rolüne {op['schema']}.{op['table']} için okuma yetkisi."
    if k == "drop_server":
        return f"{op['server']} yabancı sunucusu ve bağlantı bilgisi kaldırılır."
    if k == "probe":
        return f"Yoklama: {op['role']} rolüyle {op['schema']}.{op['table']} okunabiliyor mu?"
    if k == "share_role":
        if op["method"] == "keep":
            return f"{op['role']} giriş rolünün bağlantı sınırı {op['connection_limit']} olur."
        how = "doğrulayıcıyla" if op["method"] == "scram" else "sertifikayla (parolasız)"
        return f"{op['role']} giriş rolü {how}; en çok {op['connection_limit']} bağlantı, hiçbir ayrıcalık yok."
    if k == "share_grant":
        n = sum(len(c) for c in op["objects"].values())
        return f"{op['role']} rolüne {op['schema']} şemasında {len(op['objects'])} görünümde {n} sütun için okuma yetkisi " \
               "(öncekiler kaldırılıp yalnız bunlar verilir)."
    if k == "share_disable":
        return f"{op['role']} rolünün girişi kapanır ve okuma yetkileri kaldırılır."
    if k == "evren_consumer":
        return f"Evren'in tüketici kaydında '{op['name']}' eklenir ya da güncellenir; Evren'in aracı uygular."
    if k == "evren_consumer_remove":
        return f"Evren'in tüketici kaydından '{op['name']}' çıkarılır; giriş kapanır, satırlar anında kesilir."
    return k


def phase_title(index: int, phase: Phase, names: dict[str, str]) -> str:
    app = names.get(phase.app, phase.app)
    return f"{index}. {app} tarafında {STEP_LABELS.get(phase.step, phase.step)} ({SIDE_LABELS[phase.side]})"


def plan_text(plan: Plan, names: dict[str, str]) -> dict[str, Any]:
    """Planın ekranda gösterilecek biçimi: başlık, aşamalar ve cümleleri, notlar."""
    return {"title": KIND_LABELS[plan.kind],
            "phases": [{"title": phase_title(i, ph, names), "side": ph.side, "app": ph.app, "step": ph.step,
                        "steps": [op_text(op) for op in ph.ops]} for i, ph in enumerate(plan.phases, 1)],
            "notes": plan.notes}
