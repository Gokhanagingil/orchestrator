"""Sızmış parola denetimi (ASVS 2.1.7, ADR-0015): sıralı SHA-1 listesinde ikili arama, bozuk liste, kapalı başarısızlık."""
from __future__ import annotations

import hashlib
import random

import pytest

from esm_orchestrator.config import ConfigError, Settings, load_breached
from esm_orchestrator.security import passwords
from esm_orchestrator.security.breached import BreachedList, BreachedListError


def sha(p: str) -> str:
    return hashlib.sha1(p.encode("utf-8"), usedforsecurity=False).hexdigest().upper()


def write_list(path, words, *, counts=True, crlf=False, extra=0):
    rng = random.Random(7)
    digests = {sha(w) for w in words} | {f"{rng.getrandbits(160):040X}" for _ in range(extra)}
    end = "\r\n" if crlf else "\n"
    lines = [f"{d}:{rng.randint(1, 99999)}" if counts else d for d in sorted(digests)]
    path.write_text(end.join(lines) + end, encoding="ascii")
    return path


@pytest.mark.parametrize("crlf", [False, True])
@pytest.mark.parametrize("counts", [False, True])
def test_binary_search_matches_set(tmp_path, crlf, counts):
    words = [f"parola-{i}" for i in range(300)]
    lst = BreachedList(str(write_list(tmp_path / "l.txt", words, counts=counts, crlf=crlf, extra=5000)))
    for w in words:
        assert lst.contains(w), w
    for w in ("parola-300", "Kurum-Paneli-Giris-2026!", "", "x" * 256):
        assert not lst.contains(w), w


def test_first_last_and_single_line(tmp_path):
    words = ["a", "b", "c", "d", "e"]
    keys = sorted(sha(w) for w in words)
    first, last = (w for w in words if sha(w) == keys[0]), (w for w in words if sha(w) == keys[-1])
    path = tmp_path / "l.txt"
    path.write_text("\n".join(keys) + "\n")
    lst = BreachedList(str(path))
    assert lst.contains(next(first)) and lst.contains(next(last))
    one = write_list(tmp_path / "one.txt", ["tek-parola"])
    assert BreachedList(str(one)).contains("tek-parola") and not BreachedList(str(one)).contains("baska")
    keys = sorted([sha("x"), sha("zz")])
    (tmp_path / "nonl.txt").write_text(f"{keys[0]}:3\n{keys[1]}:1")      # son satırda satır sonu yok
    lst = BreachedList(str(tmp_path / "nonl.txt"))
    assert lst.contains("x") and lst.contains("zz")
    # Liste yerinde güncellenirse (kurum yeni sürümü indirdi) yeniden başlatmadan yeni satırlar da bulunur.
    lst = BreachedList(str(path))
    write_list(path, words + ["yeni-sizinti"], extra=500)
    assert lst.contains("yeni-sizinti") and lst.contains("a")


def test_bad_lists_are_rejected(tmp_path):
    with pytest.raises(BreachedListError, match="okunamadı"):
        BreachedList(str(tmp_path / "yok.txt"))
    (tmp_path / "bos.txt").write_text("")
    with pytest.raises(BreachedListError, match="biçimi"):
        BreachedList(str(tmp_path / "bos.txt"))
    (tmp_path / "kucuk.txt").write_text(sha("a").lower() + "\n")        # küçük harf: başka biçim (NTLM, kesik liste)
    with pytest.raises(BreachedListError, match="biçimi"):
        BreachedList(str(tmp_path / "kucuk.txt"))
    keys = sorted([sha("a"), sha("b")], reverse=True)
    (tmp_path / "sirasiz.txt").write_text("\n".join(keys) + "\n")
    with pytest.raises(BreachedListError, match="sıralı değil"):
        BreachedList(str(tmp_path / "sirasiz.txt"))


def test_policy_uses_list_and_fails_closed(tmp_path):
    path = write_list(tmp_path / "l.txt", ["Kurum-Paneli-2025!"], extra=100)
    passwords.use_breached_list(BreachedList(str(path)))
    assert passwords.policy_problems("Kurum-Paneli-2025!") == [passwords.BREACHED]
    assert passwords.policy_problems("Baska-Uzun-Bir-Parola-7") == []
    path.unlink()                                                   # liste kayboldu: parola kabul edilmez
    assert passwords.policy_problems("Baska-Uzun-Bir-Parola-7") == [passwords.UNCHECKABLE]
    passwords.use_breached_list(None)
    assert passwords.policy_problems("Kurum-Paneli-2025!") == []    # liste yoksa denetim yapılmaz (check uyarır)


def test_settings_load_breached(tmp_path):
    assert load_breached(Settings(database_url="x")) is None
    with pytest.raises(ConfigError, match="ORC_BREACHED_PASSWORDS_FILE"):
        load_breached(Settings(database_url="x", breached_passwords_file=str(tmp_path / "yok.txt")))
    path = write_list(tmp_path / "l.txt", ["a"])
    assert load_breached(Settings(database_url="x", breached_passwords_file=str(path))).contains("a")


def test_only_hash_prefix_reads_are_logarithmic(tmp_path, monkeypatch):
    """Büyük listede okunan satır sayısı log2(n) mertebesinde: bellek ve süre sabit kalır."""
    path = write_list(tmp_path / "l.txt", ["aranan"], counts=False, extra=20000)
    lst = BreachedList(str(path))
    from esm_orchestrator.security import breached
    calls = 0
    real = breached._key_at

    def counting(f, pos):
        nonlocal calls
        calls += 1
        return real(f, pos)

    monkeypatch.setattr(breached, "_key_at", counting)
    assert lst.contains("aranan")
    assert calls <= 25                                             # 20001 satır, dosya ~840 KB: log2(840000) ≈ 20
