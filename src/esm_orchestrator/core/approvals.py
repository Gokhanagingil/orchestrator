"""Onay politikası ve dört göz (ADR-0006).

Gereksinim talepten hesaplanır: hangi rollerden onay gerekiyor. Karar: verilen onaylar gereksinimi karşılıyor mu, bir
kişi bu talebi onaylayabilir mi. Talep eden hiçbir koşulda kendi talebini onaylayamaz (panelden kapatılamaz).
"""
from __future__ import annotations

from dataclasses import dataclass, field

PRODUCER_OWNER = "producer_owner"
CONSUMER_OWNER = "consumer_owner"
SECURITY = "security"
LABELS = {PRODUCER_OWNER: "Üretici uygulama sahibi", CONSUMER_OWNER: "Tüketici uygulama sahibi",
          SECURITY: "Güvenlik onaylayıcısı"}

DEFAULT_POLICY = {
    "producer_owner_always": True,      # her talepte üretici sahibi
    "security_on_production": True,     # üretim ortamında güvenlik onaylayıcısı
    "security_on_personal": True,       # kişisel veri sınıfında güvenlik onaylayıcısı
    "consumer_owner_on_revoke": False,  # kesmede tüketici sahibinin de onayı (öntanımlı: üretici ya da tüketici yeter)
}


@dataclass(frozen=True)
class RequestFacts:
    kind: str                     # create | modify | revoke | rotate
    requester: str
    producer: str
    consumer: str
    production: bool
    personal: bool
    emergency: bool = False
    requester_owns_producer: bool = False   # talep eden üretici sahibiyse güvenlik onaylayıcısı onun yerine onaylar


@dataclass(frozen=True)
class Actor:
    username: str
    roles: frozenset[str] = frozenset()          # platform rolleri: admin, security_approver, auditor, viewer
    owns: frozenset[str] = frozenset()           # sahibi olduğu uygulamalar


@dataclass
class Requirement:
    needed: list[str]                             # karşılanması gereken onay rolleri (her biri bir kez)
    reasons: dict[str, str] = field(default_factory=dict)


def requirement(facts: RequestFacts, policy: dict | None = None) -> Requirement:
    p = {**DEFAULT_POLICY, **(policy or {})}
    needed: list[str] = []
    reasons: dict[str, str] = {}
    if facts.kind == "revoke":
        # Kesmede erişimi kapatan taraflardan biri yeter; acil kesmede tek onay, sonradan gözden geçirme.
        needed.append(PRODUCER_OWNER)
        reasons[PRODUCER_OWNER] = "bağlantıyı kesme (üretici ya da tüketici sahibi)"
        if p["consumer_owner_on_revoke"] and not facts.emergency:
            needed.append(CONSUMER_OWNER)
            reasons[CONSUMER_OWNER] = "politika: kesmede tüketici sahibi de onaylar"
        return Requirement(needed, reasons)
    if p["producer_owner_always"]:
        needed.append(PRODUCER_OWNER)
        reasons[PRODUCER_OWNER] = "verinin sahibi olan uygulama"
    if facts.production and p["security_on_production"]:
        needed.append(SECURITY)
        reasons[SECURITY] = "üretim ortamı"
    if facts.personal and p["security_on_personal"]:
        if SECURITY not in needed:
            needed.append(SECURITY)
        reasons[SECURITY] = (reasons.get(SECURITY, "") + ("; " if SECURITY in reasons else "")
                             + "kişisel veri").lstrip("; ")
    if not needed:
        needed.append(PRODUCER_OWNER)
        reasons[PRODUCER_OWNER] = "en az bir onay"
    return Requirement(needed, reasons)


def capacities(actor: Actor, facts: RequestFacts) -> list[str]:
    """Kişinin bu talepte hangi sıfatlarla onay verebileceği. Talep eden için boş liste (dört göz)."""
    if actor.username == facts.requester:
        return []
    out = []
    revoke_owner = facts.kind == "revoke" and (facts.consumer in actor.owns or facts.producer in actor.owns)
    if facts.producer in actor.owns or revoke_owner:
        out.append(PRODUCER_OWNER)
    if facts.consumer in actor.owns:
        out.append(CONSUMER_OWNER)
    if "security_approver" in actor.roles:
        out.append(SECURITY)
        if facts.requester_owns_producer and PRODUCER_OWNER not in out:
            out.append(PRODUCER_OWNER)      # ADR-0006 madde 4: sahibin kendisi talep ettiyse ikinci göz güvenlikten
    return out


@dataclass
class Decision:
    satisfied: bool
    missing: list[str]
    rejected_by: str | None = None


def evaluate(req: Requirement, approvals: list[tuple[str, str, str]]) -> Decision:
    """``approvals``: (kullanıcı, sıfat, karar: approve|reject). Bir ret talebi düşürür. Aynı kişi iki sıfatı birden
    karşılayamaz: dört göz kişi sayısıyla da sağlanır (her gereksinim farklı bir kişiden)."""
    for user, _cap, verdict in approvals:
        if verdict == "reject":
            return Decision(False, list(req.needed), rejected_by=user)
    used_people: set[str] = set()
    missing = []
    for need in req.needed:
        match = next((u for u, cap, v in approvals if cap == need and v == "approve" and u not in used_people), None)
        if match is None:
            missing.append(need)
        else:
            used_people.add(match)
    return Decision(not missing, missing)
