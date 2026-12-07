"""Sütun veri sınıfı tahmini (ADR-0004). Kurallıdır ve gerekçesini söyler; üretici sahibi panelden düzeltir.

Sınıflar: ``public`` (genel), ``internal`` (iç), ``personal`` (kişisel veri, KVKK/GDPR), ``restricted`` (kısıtlı: sır,
güvenlik açığı; aboneliğe giremez).

Anahtar sözcükler sütun adında bir parçanın başında (``owner_email``, ``telefon_no``), açıklamada bir sözcüğün başında
aranır (Türkçe ekler serbest: "telefonu", "e-posta adresi").
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .text import fold

LABELS = {"public": "Genel", "internal": "İç", "personal": "Kişisel veri", "restricted": "Kısıtlı"}
ORDER = ("public", "internal", "personal", "restricted")
#: Bu sınıflardan düşürme güvenlik onayı ister (ADR-0022): kişisel veri onay ve amaç ister, kısıtlı aboneliğe giremez.
#: Genel ile iç arasında kural farkı yoktur; iç → genel hemen uygulanır.
SENSITIVE = frozenset({"personal", "restricted"})


def lowers(old: str, new: str) -> bool:
    return ORDER.index(new) < ORDER.index(old)


def needs_approval(old: str, new: str) -> bool:
    """Kişisel ya da kısıtlı sınıftan aşağı her değişiklik (hangi kaynaktan gelirse gelsin) dört gözlüdür."""
    return old in SENSITIVE and lowers(old, new)

_RESTRICTED = [
    ("password|parola|sifre|secret|token|apikey|api_key|private_key|privatekey|credential|passwd|hash|salt",
     "sır ya da kimlik bilgisi"),
    ("vulnerab|zafiyet|exposure|maruziyet|cve|exploit", "güvenlik açığı bilgisi (kısıtlı veri)"),
]
_PERSONAL = [
    ("email|e_mail|e_posta|eposta|e-posta|e-mail", "e-posta adresi"),
    ("phone|telefon|gsm|mobile|cep_tel", "telefon numarası"),
    ("tckn|tc_kimlik|tc kimlik|national_id|identity_number|kimlik_no|kimlik numara|ssn|passport|pasaport",
     "kimlik numarası"),
    ("iban|bank_account|hesap_no|card_number|kart_no|kredi kart", "finansal hesap bilgisi"),
    ("birth|dogum|gender|cinsiyet|salary|maas|home_address|ev_adres|ev adres", "kişiye özgü nitelik"),
]
_PERSON_FIELD = "owner|owned_by|managed_by|assigned_to|caller|requested_for|opened_by|user|employee|person|kisi|calisan|manager"
_PERSON_ATTR = "name|ad|adi|entra|object_id|oid|upn|username|kullanici"
# Tek başına kişiyi gösteren adlar (GRC'de "owner", "approver": risk, kontrol ve istisna sahibi kişidir).
_PERSON_REF = ("owned_by|managed_by|assigned_to|caller_id|caller|requested_for|opened_by|closed_by|resolved_by|"
               "owner|approver|approved_by")


@dataclass(frozen=True)
class Guess:
    classification: str
    reason: str


def _in_name(keywords: str, name: str) -> bool:
    return re.search(rf"(?:^|_)(?:{keywords})", name) is not None


def _in_text(keywords: str, text: str) -> bool:
    return re.search(rf"\b(?:{keywords})", text) is not None


def guess(column: str, description: str = "") -> Guess:
    """Sütun adı ve açıklamasından sınıf tahmini.

    >>> guess("owned_by_name").classification
    'personal'
    >>> guess("support_group_name").classification
    'internal'
    """
    name = fold(column)
    text = fold(description or "")
    for keywords, reason in _RESTRICTED:
        if _in_name(keywords, name):
            return Guess("restricted", reason)
    for keywords, reason in _PERSONAL:
        if _in_name(keywords, name) or _in_text(keywords, text):
            return Guess("personal", reason)
    if re.fullmatch(_PERSON_REF, name):
        return Guess("personal", "kişiye başvuru (kullanıcı kaydının kimliği)")
    if _in_name(_PERSON_FIELD, name) and re.search(rf"(?:^|_)(?:{_PERSON_ATTR})(?:_|$)", name):
        return Guess("personal", "kişiyi gösteren alan (ad ya da kimlik)")
    return Guess("internal", "kurum içi iş verisi (öntanımlı)")


def stricter(a: str, b: str) -> str:
    return a if ORDER.index(a) >= ORDER.index(b) else b
