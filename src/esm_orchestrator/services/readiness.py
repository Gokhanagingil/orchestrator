"""Canlıya hazırlık: dört gözün bugünkü kişilerle işletilebilirliği ve hesap uyarıları (panel, `check`, giriş uyarısı).

Kuralı yeniden yazmaz: ``core.approvals.blocked`` onay kuralının kendisiyle bütün talep durumlarını dener. Demo hesaplar
sayılmaz (canlıda kapalıdır); bir tıkanmayı bugün yalnız demo hesap aşıyorsa satırda ayrıca söylenir.
"""
from __future__ import annotations

from typing import Any

from ..core import approvals
from ..core.approvals import CONSUMER_OWNER, PRODUCER_OWNER, SECURITY, Actor
from . import requests


def _people(conn: Any) -> list[dict[str, Any]]:
    return list(conn.execute(
        "SELECT u.username, u.display_name, u.is_demo, u.must_change_password, u.password_breached, "
        "coalesce((SELECT array_agg(r.role) FROM orc.user_role r WHERE r.username = u.username), '{}') AS roles, "
        "coalesce((SELECT array_agg(o.app) FROM orc.app_owner o WHERE o.username = u.username), '{}') AS owns "
        "FROM orc.user_account u WHERE NOT u.disabled ORDER BY u.username"))


def _instances(conn: Any) -> tuple[dict[str, dict[str, bool]], dict[str, str], dict[str, str]]:
    rows = list(conn.execute(
        "SELECT i.app, a.name AS app_name, i.env, e.name AS env_name, e.is_production FROM orc.app_instance i "
        "JOIN orc.app a ON a.key = i.app JOIN orc.environment e ON e.key = i.env WHERE a.status = 'active'"))
    inst: dict[str, dict[str, bool]] = {}
    for r in rows:
        inst.setdefault(r["app"], {})[r["env"]] = r["is_production"]
    return inst, {r["app"]: r["app_name"] for r in rows}, {r["env"]: r["env_name"] for r in rows}


def _actors(people: list[dict[str, Any]]) -> list[Actor]:
    return [Actor(p["username"], frozenset(p["roles"]), frozenset(p["owns"])) for p in people]


def _causes(found: list[approvals.Blocked], actors: list[Actor]) -> dict[tuple, set[str]]:
    """Tıkanmaları nedenine indirger: (tür, konu) → ortamlar. Konu uygulama ya da kişidir.

    Güvenlik onaylayıcısı hiç yoksa bu, hesap uyarısında bir kez söylenir; burada tekrarlanmaz.
    """
    secs = {a.username for a in actors if "security_approver" in a.roles}
    causes: dict[tuple, set[str]] = {}
    for b in found:
        owners = {a.username for a in actors if b.producer in a.owns}
        keys = []
        if not b.missing:
            keys.append(("distinct", b.producer))
        for need in b.missing:
            if need == SECURITY and secs:
                keys.append(("self_security", b.requester))
            elif need == PRODUCER_OWNER and not owners:
                keys.append(("no_owner", b.producer))
            elif need == PRODUCER_OWNER and b.requester in owners:
                keys.append(("self_owner", b.producer, b.requester))
            elif need == CONSUMER_OWNER:
                keys.append(("consumer_owner", b.consumer))
        for k in keys:
            causes.setdefault(k, set()).add(b.env)
    return causes


def four_eyes(conn: Any, allow_demo: bool) -> list[dict[str, Any]]:
    """Dört gözün tıkandığı yerler, nedenine göre birer satır: ne tıkalı, ne yapmalı."""
    inst, app_names, env_names = _instances(conn)
    people = _people(conn)
    real = _actors([p for p in people if not p["is_demo"]])
    policy = requests.policy(conn)
    causes = _causes(approvals.blocked(inst, real, policy), real)
    if not causes:
        return []
    demo_solves: set[tuple] = set()
    if allow_demo and any(p["is_demo"] for p in people):
        everyone = _actors(people)
        demo_solves = set(causes) - set(_causes(approvals.blocked(inst, everyone, policy), everyone))
    secs = [a.username for a in real if "security_approver" in a.roles]

    def where(app: str, envs: set[str]) -> str:
        only = "" if envs >= set(inst.get(app, {})) else f" (yalnız {', '.join(env_names[e] for e in sorted(envs))})"
        return app_names.get(app, app) + only

    out: list[dict[str, Any]] = []
    self_owner: dict[str, list[str]] = {}
    for key, envs in sorted(causes.items()):
        kind, subject = key[0], key[1]
        if kind == "self_owner":
            self_owner.setdefault(key[2], []).append(where(subject, envs))
            continue
        if kind == "no_owner":
            text = (f"{where(subject, envs)}: uygulamanın sahibi yok (demo hesaplar sayılmaz). Bu uygulamanın verisini "
                    "okuyan talepleri onaylayacak kimse yok.")
            fix = "Yönetim → Kullanıcılar'dan uygulamaya sahip atayın."
        elif kind == "self_security":
            text = (f"Tek güvenlik onaylayıcısı {subject}: kendi açtığı üretim ve kişisel veri talepleri onaylanamaz "
                    "(kimse kendi talebini onaylayamaz).")
            fix = "İkinci bir güvenlik onaylayıcısı tanımlayın."
        elif kind == "consumer_owner":
            text = (f"{where(subject, envs)}: politika kesmede tüketici sahibinin de onayını istiyor, ama talep edenden "
                    "başka sahibi yok.")
            fix = "Uygulamaya ikinci bir sahip atayın."
        else:
            text = (f"{where(subject, envs)}: politika her onay sıfatının ayrı kişiden gelmesini istiyor; bazı talepler "
                    "için yeterli onaylayıcı yok.")
            fix = "Bir onaylayıcı daha tanımlayın ya da bu politikayı gözden geçirin (Yönetim → Ayarlar)."
        out.append(_line(text, fix, key in demo_solves))
    for owner, places in sorted(self_owner.items()):
        why = ("ama gerçek güvenlik onaylayıcısı yok" if not secs else
               "ama tek güvenlik onaylayıcısı da kendisi")
        text = (f"{', '.join(places)}: tek sahibi {owner}. {owner} talep açınca ikinci göz güvenlik onaylayıcısından gelir, "
                f"{why}; bu talepler onaylanamaz.")
        solved = all(k in demo_solves for k in causes if k[0] == "self_owner" and k[2] == owner)
        out.append(_line(text, "İkinci bir sahip ya da güvenlik onaylayıcısı tanımlayın.", solved))
    return out


def _line(text: str, fix: str, demo_only: bool) -> dict[str, Any]:
    return {"text": text, "fix": fix, "demo_only": demo_only,
            "demo_note": "Bugün yalnız demo hesap aşıyor; canlıda demo hesaplar kapalıdır." if demo_only else ""}


def accounts(conn: Any, allow_demo: bool) -> list[dict[str, str]]:
    """Hesap uyarıları: gerçek güvenlik onaylayıcısı, demo hesaplar, yönetici ve onaylayıcı parolaları, tek yönetici."""
    people = _people(conn)
    real = [p for p in people if not p["is_demo"]]
    out = []
    sec_real = [p for p in real if "security_approver" in p["roles"]]
    sec_demo = [p["username"] for p in people if p["is_demo"] and "security_approver" in p["roles"]]
    if not sec_real:
        text = ("Güvenlik onaylayıcısı tanımlı değil: üretim ve kişisel veri talepleri onaylanamaz." if not sec_demo else
                f"Güvenlik onaylayıcısı yalnız demo hesap ({', '.join(sec_demo)}): canlıda demo hesaplar kapalıdır; "
                "üretim ve kişisel veri talepleri onaylanamaz.")
        out.append({"kind": "security", "text": text,
                    "fix": "Yönetim → Kullanıcı ekle: gerçek bir kişiye Güvenlik onaylayıcısı rolü verin."})
    demos = [p["username"] for p in people if p["is_demo"]]
    if demos and allow_demo:
        out.append({"kind": "demo",
                    "text": f"Demo hesabı etkin ({', '.join(demos)}). Canlı kullanımdan önce kapatın ya da gerçek "
                            "onaylayıcı tanımlayın.",
                    "fix": "Yönetim → Kullanıcılar → Kapat; üretimde ORC_ALLOW_DEMO kapalı kalır."})
    admins = [p for p in real if "admin" in p["roles"]]
    for p in real:
        if p["must_change_password"] and ({"admin", "security_approver"} & set(p["roles"])):
            role = "platform yöneticisi" if "admin" in p["roles"] else "güvenlik onaylayıcısı"
            why = "parolası sızmış parola listesinde görüldü" if p["password_breached"] else "ilk parolasını değiştirmedi"
            out.append({"kind": "password", "text": f"{p['display_name']} ({p['username']}, {role}) {why}.",
                        "fix": "Kişi bir sonraki girişte parolasını değiştirir; kullanılmayan hesabı kapatın."})
    if len(admins) == 1:
        out.append({"kind": "admin",
                    "text": f"Tek platform yöneticisi var ({admins[0]['username']}): kişi yokken kullanıcı ve sahiplik "
                            "işleri durur.",
                    "fix": "İkinci bir platform yöneticisi tanımlayın."})
    return out


def db_transport_note(database_url: str) -> str | None:
    """Orkestratörün veritabanı bağlantısındaki TLS ayarına bakar (adres yazdırılmaz; içinde parola olabilir)."""
    from psycopg.conninfo import conninfo_to_dict
    try:
        info = conninfo_to_dict(database_url)
    except Exception:  # noqa: BLE001 - biçim hatasını bağlantı denemesi zaten bildirir
        return None
    host = str(info.get("host") or "")
    if not host or host.startswith("/") or host in ("localhost", "127.0.0.1", "::1"):
        return None
    if info.get("sslmode") != "verify-full":
        return (f"Veritabanı bağlantısı sunucu sertifikasını doğrulamıyor (sslmode={info.get('sslmode') or 'prefer'}). "
                "Ayrı sunucuda sslmode=verify-full önerilir; aynı makinedeki iç ağda (compose) kabul edilebilir.")
    return None


MANUAL = ("Yedek pilotta bir kez geri yüklendi; imza anahtarının yedeği kasada; ajan durum dizinleri kalıcı ve yedekli; "
          "güvenlik duvarı KURULUM §7'deki kadar dar; sürümün SBOM'u kurumun açık yönetimine alındı.")


def _item(key: str, label: str, status: str, detail: str, fix: str = "") -> dict[str, str]:
    return {"key": key, "label": label, "status": status, "detail": detail, "fix": fix if status != "ok" else ""}


def checklist(conn: Any, s: Any, *, signing_key: Any, signing_retired: tuple | list, channels: Any,
              breached: bool, eyes_ok: bool) -> list[dict[str, str]]:
    """Üretim kontrol listesi (YOL_HARITASI §2): orkestratörün kendi verisinden ve ayarından türetilir.

    Durum: ``ok`` tamam, ``missing`` eksik, ``manual`` orkestratörün göremediği ve elle doğrulanan.
    """
    out = []
    https = str(s.public_url).startswith("https://")
    out.append(_item("mode", "Üretim kipi ve HTTPS adresi", "ok" if not s.development and https else "missing",
                     f"Kip: {s.mode}; adres {'https' if https else 'https değil'}.",
                     "ORC_MODE=production ve ORC_PUBLIC_URL=https://… (KURULUM §3)."))
    out.append(_item("people", "Dört göz işliyor, hesap uyarısı yok", "ok" if eyes_ok else "missing",
                     "Bütün talepler gerçek kişilerle onaylanabiliyor." if eyes_ok else "Yukarıdaki satırlara bakın.",
                     "Yukarıdaki \"Ne yapmalı\" önerilerini uygulayın."))
    demos = [r["username"] for r in conn.execute("SELECT username FROM orc.user_account WHERE is_demo AND NOT disabled")]
    demo_ok = not s.allow_demo and not demos
    out.append(_item("demo", "Demo hesaplar kapalı", "ok" if demo_ok else "missing",
                     ("Demo hesap yok ya da kapalı." if demo_ok else
                      "; ".join(x for x in ("ORC_ALLOW_DEMO açık" if s.allow_demo else "",
                                            f"etkin demo hesap: {', '.join(demos)}" if demos else "") if x) + "."),
                     "ORC_ALLOW_DEMO=0 ve Yönetim → Kullanıcılar → Kapat."))
    weak = [f"{r['app_name']} ({r['env_name']}): {r['sslmode']}" for r in conn.execute(
        "SELECT a.name AS app_name, e.name AS env_name, i.sslmode FROM orc.app_instance i JOIN orc.app a ON a.key = i.app "
        "JOIN orc.environment e ON e.key = i.env WHERE i.sslmode <> 'verify-full' ORDER BY a.name, e.sort")]
    out.append(_item("fdw_tls", "FDW bağlantılarında sunucu sertifikası doğrulanıyor (verify-full)",
                     "missing" if weak else "ok", "; ".join(weak) + "." if weak else "Bütün veritabanı kayıtları verify-full.",
                     "Uygulamalar → veritabanı kaydı: sslmode verify-full (DBA sertifikayı kurum CA'sıyla imzalar)."))
    note = db_transport_note(s.database_url)
    out.append(_item("db_tls", "Orkestratörün veritabanı bağlantısı", "manual" if note else "ok",
                     note or "Yerel ya da verify-full.", "Ayrı sunucuda sslmode=verify-full (KURULUM §3)."))
    if signing_key is None:
        out.append(_item("signing", "İmza anahtarı tanımlı ve yenilemesi denendi", "missing", "İmza anahtarı yok.",
                         "esm-orchestrator keygen ve ORC_SIGNING_KEY_FILE (KURULUM §3)."))
    else:
        out.append(_item("signing", "İmza anahtarı tanımlı ve yenilemesi denendi", "ok" if signing_retired else "manual",
                         "En az bir yenileme yapılmış (emekli anahtar var)." if signing_retired else
                         "Anahtar tanımlı; emekli anahtar yok, yenileme denenmemiş görünüyor.",
                         "Pilotta bir kez yenileyin (KURULUM §9); on dakikalık iştir."))
    out.append(_item("breached", "Sızmış parola listesi yerinde", "ok" if breached else "missing",
                     "Liste yüklü." if breached else "Liste yok; yeni parolalar sızıntılara karşı denetlenmiyor.",
                     "ORC_BREACHED_PASSWORDS_FILE (KURULUM §10)."))
    configured = channels is not None and (channels.email is not None or channels.webhook is not None)
    tested = conn.execute("SELECT max(sent_at) AS at FROM orc.notification_outbox WHERE kind = 'test' AND status = 'sent'"
                          ).fetchone()["at"]
    out.append(_item("notify", "Bildirim kanalı bağlı ve deneme bildirimi geçti",
                     "ok" if configured and tested else "missing",
                     ("Kanal yok; bildirimler yalnız panelde." if not configured else
                      "Deneme bildirimi gönderilmemiş ya da ulaşmamış." if not tested else
                      f"Son başarılı deneme: {tested:%d.%m.%Y}."),
                     "Kanalı ayarlayın (KURULUM §10), sonra Yönetim → Bildirim kanalları → Deneme bildirimi."))
    ag = conn.execute("SELECT count(*) FILTER (WHERE status = 'active' AND last_seen_at > now() - interval '20 minutes') "
                      "AS online, count(*) FILTER (WHERE status <> 'revoked') AS total FROM orc.agent").fetchone()
    agents_ok = ag["total"] > 0 and ag["online"] == ag["total"]
    out.append(_item("agents", "Bütün ajanlar bağlı", "ok" if agents_ok else "missing",
                     f"{ag['online']}/{ag['total']} ajan son 20 dakikada bağlandı." if ag["total"] else "Kayıtlı ajan yok.",
                     "Ajanlar ekranından bağlanmayanlara bakın; `esm-agent check` (KURULUM §6)."))
    kvkk = conn.execute("SELECT max(at) AS at FROM orc.audit_event WHERE action = 'audit_exported' "
                        "AND object_id = 'kisisel-veri'").fetchone()["at"]
    out.append(_item("kvkk", "KVKK kişisel veri envanteri dışa aktarıldı", "ok" if kvkk else "missing",
                     f"Son dışa aktarma: {kvkk:%d.%m.%Y}." if kvkk else "Henüz dışa aktarılmadı.",
                     "Denetim izi → Dışa aktar → Kişisel veri envanteri; veri sorumlusunun envanterine ekleyin."))
    out.append(_item("manual", "Orkestratörün göremedikleri", "manual", MANUAL, "Canlıdan önce elle doğrulayın."))
    return out


def report(conn: Any, allow_demo: bool, **state: Any) -> dict[str, Any]:
    """``state`` verilirse (uygulama ya da `check`) üretim kontrol listesi de eklenir."""
    eyes = four_eyes(conn, allow_demo)
    acc = accounts(conn, allow_demo)
    out: dict[str, Any] = {"four_eyes": eyes, "accounts": acc, "ok": not eyes and not acc}
    if state:
        out["checklist"] = checklist(conn, eyes_ok=out["ok"], **state)
    return out
