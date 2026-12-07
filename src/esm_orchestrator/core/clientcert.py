"""Ajan istemci sertifikası (mTLS, ADR-0021): ters vekilin doğruladığı sertifikanın ajanla eşleşmesi.

TLS ters vekilde sonlanır; sertifikayı vekil kurum PKI'sinin **ajanlara ayrılmış CA'sıyla** doğrular (CRL dahil) ve
sonucu iki başlıkla iletir. Orkestratör sertifikayı görmez; yalnız vekilin başlıklarına bakar:

- ``X-ESM-Client-Verify``: nginx ``$ssl_client_verify`` (``SUCCESS``, ``NONE``, ``FAILED:…``)
- ``X-ESM-Client-DN``: nginx ``$ssl_client_s_dn`` (RFC 2253, ör. ``CN=esm-agent.grc.uretim,O=Kurum,C=TR``)

Vekil bu başlıkları her istekte **ezer** (istemcinin gönderdiği aynı adlı başlık geçmez). Güven sınırı
``X-Forwarded-For`` ile aynıdır: orkestratörün dinlediği adrese vekil dışında erişebilen başlığı da taklit edebilir.

Eşleşme kuralı: sertifikanın tek CN'i ``esm-agent.<uygulama>.<ortam>`` olmalıdır. Ad sertifika yenilemesinde değişmez;
parmak izi kaydı tutulmaz, iptal kurum PKI'sinin CRL'iyle vekilde yapılır.
"""
from __future__ import annotations

from dataclasses import dataclass

VERIFY_HEADER = "x-esm-client-verify"
DN_HEADER = "x-esm-client-dn"
MAX_DN = 1024
STATUS_LABELS = {"none": "Sertifika yok", "bound": "Eşleşiyor", "mismatch": "Başka ajanın sertifikası",
                 "invalid": "Geçersiz sertifika"}


def expected_cn(app: str, env: str) -> str:
    return f"esm-agent.{app}.{env}"


def _split(text: str, sep: str) -> list[str] | None:
    """Kaçışlı ayırıcıya (``\\,``) dikkat ederek böler; yarım kaçış biçimsizdir."""
    parts, cur, i = [], [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            if i + 1 >= len(text):
                return None
            cur.append(text[i:i + 2])
            i += 2
            continue
        if ch == sep:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            out.append(value[i + 1])
            i += 2
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def cn_from_dn(dn: str | None) -> str | None:
    """RFC 2253 konu adından tek CN. CN yoksa, birden çoksa ya da ad biçimsizse ``None`` (eşleşme sayılmaz)."""
    if not dn or len(dn) > MAX_DN:
        return None
    rdns = _split(dn, ",")
    if rdns is None:
        return None
    found = []
    for rdn in rdns:
        avas = _split(rdn, "+")
        if avas is None:
            return None
        for ava in avas:
            name, eq, value = ava.partition("=")
            if not eq:
                return None
            if name.strip().upper() == "CN":
                found.append(_unescape(value.strip()))
    return found[0] if len(found) == 1 and found[0] else None


@dataclass(frozen=True)
class Verdict:
    ok: bool
    status: str                   # none | bound | mismatch | invalid
    cn: str | None
    message: str = ""


def check(policy: dict[str, bool], verify: str | None, dn: str | None, app: str, env: str) -> Verdict:
    """Politika: ``bind`` (sunulan sertifika ajanla eşleşmeli) ve ``required`` (sertifika zorunlu; eşleşme de gerekir).
    İkisi kapalıyken de durum kaydedilir: geçişte hangi ajanın hazır olduğu panelde görünür."""
    required = bool(policy.get("required"))
    bind = required or bool(policy.get("bind"))
    verify = (verify or "").strip()
    if verify == "SUCCESS":
        cn = cn_from_dn(dn)
        if cn == expected_cn(app, env):
            return Verdict(True, "bound", cn)
        return Verdict(not bind, "mismatch", cn,
                       f"Sertifikanın adı ({cn or 'okunamadı'}) bu ajanınki değil; beklenen {expected_cn(app, env)}.")
    if verify.startswith("FAILED"):
        return Verdict(not bind, "invalid", None, "Ajan sertifikası ters vekilde doğrulanamadı.")
    return Verdict(not required, "none", None, "Ajan sertifikası zorunlu; ajan sertifikasız bağlandı.")
