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


def report(conn: Any, allow_demo: bool) -> dict[str, Any]:
    eyes = four_eyes(conn, allow_demo)
    acc = accounts(conn, allow_demo)
    return {"four_eyes": eyes, "accounts": acc, "ok": not eyes and not acc}
