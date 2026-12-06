"""Türkçe metin yardımcıları."""
from __future__ import annotations

_FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"})


def lower_tr(value: str) -> str:
    """Türkçe kurallarla küçük harf: I → ı, İ → i."""
    return value.replace("I", "ı").replace("İ", "i").lower()


def fold(value: str) -> str:
    """Arama ve sınıflama anahtarı: Türkçe küçük harf + aksansız ASCII ("Çağrı" → "cagri", "TELEFON" → "telefon")."""
    return lower_tr(value).translate(_FOLD)


def plural(count: int, word: str) -> str:
    """Türkçede sayıdan sonra ad tekil kalır: "3 sütun"."""
    return f"{count} {word}"


def join_tr(items: list[str], last: str = "ve") -> str:
    """["a", "b", "c"] → "a, b ve c"."""
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + f" {last} " + items[-1]
