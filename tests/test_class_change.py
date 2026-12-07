"""Veri sınıfı düşürmenin dört gözü (ADR-0022), PostgreSQL ile.

- Panelden düşürme öneri olur; karar verilene kadar eski (sıkı) sınıf geçerlidir. Yeni talep de eski sınıfla
  değerlendirilir.
- Kararı yalnız güvenlik onaylayıcısı verir, öneren veremez; veritabanı kısıtı da korur.
- Sıkılaştırma ve iç → genel hemen uygulanır. Sınıf doğrudan değişirse bekleyen öneri eskir.
- Katalogdan gelen düşüşler (üreticinin beyanı, tahmin, yeni sürüm şeması) mandala takılır. Kaynak geri dönerse öneri
  eskir; reddedilen öneri aynı beyanla yeniden açılmaz.
- Onay kutusu, bildirim, denetim izi.
"""
from __future__ import annotations

import copy
import json

import pytest

from conftest import requires_pg
from test_api import ADMIN_PW, BASE, DEMO_PW, SPEC, client, login, seed, snapshot

pytestmark = requires_pg
psycopg = pytest.importorskip("psycopg")

from psycopg.rows import dict_row  # noqa: E402

from esm_orchestrator.config import Settings  # noqa: E402
from esm_orchestrator.core import classify  # noqa: E402
from esm_orchestrator.services import catalog, classes, identity, notify  # noqa: E402
from esm_orchestrator.services.errors import ServiceError  # noqa: E402
from esm_orchestrator.store.db import make_pool  # noqa: E402

SEC_PW = "Ikinci-Onayci-Hesabi-2026!"
URL = "/api/contracts/{cid}/columns/ci/{col}/classification"


@pytest.fixture
def env(orc_db):
    seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    yield {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url=BASE, allow_demo=True)}
    pool.close()


def _db(env):
    return psycopg.connect(env["url"], row_factory=dict_row)


def _security_approver(env) -> None:
    with _db(env) as conn:
        identity.create_user(conn, "kurulum", username="guvenlik", display_name="Güvenlik", roles=["security_approver"],
                             password=SEC_PW, must_change=False)


def _contract_id(env, schema="share_v1", e="uretim") -> int:
    with _db(env) as conn:
        return catalog.find_contract(conn, "evren", e, schema)["id"]


def _column(c, cid, col="owned_by_name"):
    detail = c.get(f"/api/contracts/{cid}").json()
    return next(x for o in detail["content"]["objects"] for x in o["columns"] if x["name"] == col), detail


def _ingest(env, snap, e="uretim"):
    with _db(env) as conn:
        return catalog.ingest_snapshot(conn, "ajan", catalog.find_instance(conn, "evren", e)["id"], snap)


def _declare(snap, schema="share_v1", **classes_):
    """Üreticinin beyanı: sütun → sınıf (Evren E-F6). ``None`` beyanı kaldırır (tahmine döner)."""
    snap = copy.deepcopy(snap)
    for share in snap["shares"]:
        if share["schema"] != schema:
            continue
        for obj in share["objects"]:
            for col in obj["columns"]:
                if col["name"] in classes_:
                    if classes_[col["name"]] is None:
                        col.pop("classification", None)
                    else:
                        col["classification"] = classes_[col["name"]]
    return snap


def _changes(env, cid):
    with _db(env) as conn:
        return conn.execute("SELECT * FROM orc.class_change WHERE contract_id = %s ORDER BY id", (cid,)).fetchall()


def _actions(env):
    with _db(env) as conn:
        return [r["action"] for r in conn.execute("SELECT action FROM orc.audit_event ORDER BY id").fetchall()]


# ------------------------------------------------------------------------------------------- panelden düşürme

def test_owner_downgrade_waits_for_security_approval(env):
    _security_approver(env)
    cid = _contract_id(env)
    url = URL.format(cid=cid, col="owned_by_name")
    demo, admin, sec = client(env), client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)                   # Evren sahibi ve güvenlik onaylayıcısı (demo)
    login(admin, "yonetici", ADMIN_PW)                    # yönetici, güvenlik onaylayıcısı değil
    login(sec, "guvenlik", SEC_PW)

    # Gerekçesiz ya da kısa gerekçeli düşürme alınmaz; aynı sınıf "değişiklik yok".
    assert demo.put(url, json={"classification": "internal"}).status_code == 422
    assert demo.put(url, json={"classification": "internal", "note": "kısa"}).status_code == 422
    r = demo.put(url, json={"classification": "personal", "note": "aynı sınıf"})
    assert r.status_code == 422 and "zaten" in r.json()["error"]["message"]

    r = demo.put(url, json={"classification": "internal", "note": "Ad alanı artık takma ad taşıyor (E-F6)"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "pending" and body["change"]["can_withdraw"] and not body["change"]["can_decide"]
    change_id = body["change"]["id"]

    # Karar verilene kadar eski sınıf: sözleşme kişisel kalır, yeni talep güvenlik onayı ister.
    col, detail = _column(demo, cid)
    assert col["classification"] == "personal"
    assert [(c["column"], c["status"], c["new"]) for c in detail["class_changes"]] == [("owned_by_name", "pending",
                                                                                        "internal")]
    spec = dict(SPEC, selection={"ci": ["sys_id", "owned_by_name"]})
    prev = admin.post("/api/requests/preview", json={"kind": "create", "spec": spec}).json()
    assert "security" in [a["capacity"] for a in prev["approvals"]]

    # İkinci öneri açılmaz; öneren ve güvenlik onaylayıcısı olmayan karar veremez.
    r = demo.put(url, json={"classification": "public", "note": "Bir de genel yapalım diyelim"})
    assert r.status_code == 409
    assert demo.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "approve"}).status_code == 403
    assert admin.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "approve"}).status_code == 403
    assert admin.post(f"/api/class-changes/{change_id}/withdraw").status_code == 403

    # Onay kutusu ve bildirim: güvenlik onaylayıcısına; önerene ve yöneticiye değil. Başlıkta sütun adı yok.
    assert [c["id"] for c in sec.get("/api/inbox").json()["classes"]] == [change_id]
    assert demo.get("/api/inbox").json()["classes"] == [] and admin.get("/api/inbox").json()["classes"] == []
    with _db(env) as conn:
        people, team = notify.derive(conn)
    key = f"classification:{change_id}"
    assert key in people["guvenlik"] and key not in people["demo.onayci"] and key not in people["yonetici"]
    assert "owned_by_name" not in team[key].title and team[key].title.startswith("Onay bekleyen veri sınıfı düşürmesi")
    assert people["guvenlik"][key].title.startswith("Kararınızı bekleyen")

    # Ret gerekçe ister; onay uygular ve sahip kararı olarak kalıcı olur.
    assert sec.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "reject", "note": "x"}).status_code == 422
    r = sec.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "approve", "note": "E-F6 ile uyumlu"})
    assert r.status_code == 200 and r.json()["status"] == "applied" and r.json()["decided_by"] == "guvenlik"
    col, detail = _column(demo, cid)
    assert col["classification"] == "internal" and col["class_source"] == "owner"
    assert "guvenlik" in col["class_reason"] and detail["class_changes"] == []
    assert sec.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "approve"}).status_code == 409
    _ingest(env, snapshot())                                  # yeni katalog tahmine dönmez
    col, _ = _column(demo, cid)
    assert col["classification"] == "internal"
    with _db(env) as conn:
        override = conn.execute("SELECT classification, set_by FROM orc.column_class WHERE column_name = 'owned_by_name'"
                                ).fetchone()
    assert override == {"classification": "internal", "set_by": "demo.onayci"}
    acts = _actions(env)
    assert acts.index("class_change_proposed") < acts.index("class_change_applied")

    # Dört göz veritabanında da: öneren kendi önerisini "uygulandı" yapamaz.
    with _db(env) as conn:
        conn.execute("INSERT INTO orc.class_change (contract_id, object_name, column_name, old_class, new_class, source, "
                     "proposed_by) VALUES (%s, 'ci', 'name', 'personal', 'internal', 'owner', 'demo.onayci')", (cid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE orc.class_change SET status = 'applied', decided_by = 'demo.onayci', decided_at = now() "
                         "WHERE column_name = 'name'")
    with _db(env) as conn, pytest.raises(psycopg.errors.CheckViolation):     # yükseltme "düşürme" diye kaydedilemez
        conn.execute("INSERT INTO orc.class_change (contract_id, object_name, column_name, old_class, new_class, source, "
                     "proposed_by) VALUES (%s, 'ci', 'name', 'personal', 'personal', 'owner', 'x')", (cid,))


def test_tightening_is_immediate_and_supersedes_pending(env):
    _security_approver(env)
    cid = _contract_id(env)
    demo, sec = client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)
    login(sec, "guvenlik", SEC_PW)
    url = URL.format(cid=cid, col="owned_by_name")
    change_id = demo.put(url, json={"classification": "internal", "note": "Takma ad taşıyor artık"}).json()["change"]["id"]

    # Sıkılaştırma onay beklemez; bekleyen düşürme eskir.
    r = demo.put(url, json={"classification": "restricted", "note": "Hukuk görüşü"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    col, detail = _column(demo, cid)
    assert col["classification"] == "restricted" and detail["class_changes"] == []
    assert _changes(env, cid)[0]["status"] == "stale"
    assert sec.post(f"/api/class-changes/{change_id}/decision", json={"verdict": "approve"}).status_code == 409

    # İç → genel kural farkı taşımaz: hemen uygulanır.
    r = demo.put(URL.format(cid=cid, col="name"), json={"classification": "public"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert _column(demo, cid, "name")[0]["classification"] == "public"


def test_withdraw_and_stale_on_decision(env):
    _security_approver(env)
    cid = _contract_id(env)
    demo, sec = client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)
    login(sec, "guvenlik", SEC_PW)
    url = URL.format(cid=cid, col="owned_by_name")
    first = demo.put(url, json={"classification": "internal", "note": "Takma ad taşıyor artık"}).json()["change"]["id"]
    assert sec.post(f"/api/class-changes/{first}/withdraw").status_code == 403        # yalnız öneren
    r = demo.post(f"/api/class-changes/{first}/withdraw")
    assert r.status_code == 200 and r.json()["status"] == "withdrawn"
    assert sec.post(f"/api/class-changes/{first}/decision", json={"verdict": "approve"}).status_code == 409
    assert "class_change_withdrawn" in _actions(env)

    # Öneriden sonra üretici sütunu kısıtlı beyan eder: onay uygulanmaz, "eskidi" olur.
    second = demo.put(url, json={"classification": "internal", "note": "Takma ad taşıyor artık"}).json()["change"]["id"]
    _ingest(env, _declare(snapshot(), owned_by_name="restricted"))
    r = sec.post(f"/api/class-changes/{second}/decision", json={"verdict": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "stale"
    assert _column(demo, cid)[0]["classification"] == "restricted"


# ----------------------------------------------------------------------------------- katalogdan gelen düşüşler (mandal)

def test_producer_declaration_downgrade_is_held(env):
    _security_approver(env)
    cid = _contract_id(env)
    demo, sec = client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)
    login(sec, "guvenlik", SEC_PW)

    summary = _ingest(env, _declare(snapshot(), owned_by_name="internal"))
    assert summary["held"] == 1
    col, detail = _column(demo, cid)
    assert col["classification"] == "personal" and col["class_source"] == "held"
    assert "güvenlik onayı bekliyor" in col["class_reason"]
    (ch,) = detail["class_changes"]
    assert (ch["source"], ch["proposed_by"], ch["new"]) == ("producer", "katalog:evren-uretim", "internal")
    assert ch["can_decide"] is True                                # demo da güvenlik onaylayıcısı ve önermedi

    _ingest(env, _declare(snapshot(), owned_by_name="internal"))   # aynı beyan: yinelenmez
    assert [c["status"] for c in _changes(env, cid)] == ["pending"]
    _ingest(env, _declare(snapshot(), owned_by_name="public"))     # başka sınıf: eskisi eskir, yenisi açılır
    assert [(c["status"], c["new_class"]) for c in _changes(env, cid)] == [("stale", "internal"), ("pending", "public")]
    _ingest(env, snapshot())                                       # kaynak geri döndü (tahmin: kişisel)
    assert [c["status"] for c in _changes(env, cid)] == ["stale", "stale"]
    col, _ = _column(demo, cid)
    assert (col["classification"], col["class_source"]) == ("personal", "guess")
    assert "class_change_stale" in _actions(env)

    # Reddedilen beyan aynı kaldıkça yeniden açılmaz; sözleşme eski sınıfta kalır.
    _ingest(env, _declare(snapshot(), owned_by_name="internal"))
    pending = _changes(env, cid)[-1]
    assert sec.post(f"/api/class-changes/{pending['id']}/decision",
                    json={"verdict": "reject", "note": "Adlar hâlâ gerçek kişi"}).json()["status"] == "rejected"
    summary = _ingest(env, _declare(snapshot(), owned_by_name="internal"))
    assert summary["held"] == 1 and [c["status"] for c in _changes(env, cid)][-1] == "rejected"
    col, detail = _column(demo, cid)
    assert col["classification"] == "personal" and "reddedildi" in col["class_reason"]
    assert [c["status"] for c in detail["class_changes"]] == ["rejected"]

    # Başka bir beyan yeni öneridir; onaylanınca üreticinin beyanı geçer ve sonraki katalogda kalır.
    _ingest(env, _declare(snapshot(), owned_by_name="public"))
    pending = _changes(env, cid)[-1]
    assert pending["status"] == "pending" and pending["new_class"] == "public"
    assert sec.post(f"/api/class-changes/{pending['id']}/decision", json={"verdict": "approve"}).json()["status"] == "applied"
    _ingest(env, _declare(snapshot(), owned_by_name="public"))
    col, detail = _column(demo, cid)
    assert (col["classification"], col["class_source"]) == ("public", "producer") and detail["class_changes"] == []
    with _db(env) as conn:                                          # katalog önerisi sahip kararı yazmaz
        assert conn.execute("SELECT count(*) AS n FROM orc.column_class").fetchone()["n"] == 0


def test_guess_downgrade_from_description_is_held(env):
    cid = _contract_id(env)
    assert classify.guess("contact", "Sorumlunun e-posta adresi").classification == "personal"
    assert classify.guess("contact", "Destek grubu").classification == "internal"

    def with_contact(desc):
        snap = snapshot(extra_cols=[("contact", "text")])
        for obj in snap["shares"][0]["objects"]:
            for col in obj["columns"]:
                if col["name"] == "contact":
                    col["description"] = desc
        return snap

    _ingest(env, with_contact("Sorumlunun e-posta adresi"))
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    assert _column(demo, cid, "contact")[0]["classification"] == "personal"
    assert _ingest(env, with_contact("Destek grubu"))["held"] == 1
    col, detail = _column(demo, cid, "contact")
    assert (col["classification"], col["class_source"]) == ("personal", "held")
    assert [(c["column"], c["source"]) for c in detail["class_changes"]] == [("contact", "guess")]


def test_new_version_inherits_previous_class(env):
    """share_v2 aynı sütunu daha düşük sınıfla getirirse önceki sürümün sınıfı tabandır."""
    snap = snapshot()
    v2 = copy.deepcopy(snap["shares"][0])
    v2["schema"] = "share_v2"
    snap["shares"].append(v2)
    summary = _ingest(env, _declare(snap, schema="share_v2", owned_by_name="internal"))
    assert summary["new"] == ["share_v2"] and summary["held"] == 1
    cid2 = _contract_id(env, "share_v2")
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    col, detail = _column(demo, cid2)
    assert (col["classification"], col["class_source"]) == ("personal", "held")
    assert detail["class_changes"][0]["source"] == "producer"
    # Test ortamı ayrı sözleşmedir; üretimdeki karar ona taşınmaz (ortamlar karışmaz).
    assert _column(demo, _contract_id(env, e="test"))[0]["classification"] == "personal"


def test_service_guards(env):
    """Servis katmanı da korur: yükseltme öneri olamaz, katalog önerisi kişinin bekleyen önerisini ezmez."""
    cid = _contract_id(env)
    with _db(env) as conn:
        with pytest.raises(ServiceError):
            classes.propose(conn, contract_id=cid, obj="ci", column="name", old="internal", new="personal",
                            source="owner", by="demo.onayci")
    with _db(env) as conn:
        first = classes.propose(conn, contract_id=cid, obj="ci", column="owned_by_name", old="personal", new="internal",
                                source="owner", by="demo.onayci", note="Takma ad taşıyor")
        assert classes.propose(conn, contract_id=cid, obj="ci", column="owned_by_name", old="personal", new="public",
                               source="producer", by=classes.catalog_actor("evren", "uretim")) is None
        rows = conn.execute("SELECT id, status FROM orc.class_change WHERE contract_id = %s", (cid,)).fetchall()
    assert rows == [{"id": first["id"], "status": "pending"}]


# ------------------------------------------------------------------------------- sahip kararının tabanı (ADR-0023)

def _override(env, col="owned_by_name"):
    with _db(env) as conn:
        return conn.execute("SELECT classification, basis, set_by FROM orc.column_class WHERE column_name = %s",
                            (col,)).fetchone()


def test_owner_decision_keeps_basis_and_yields_to_stricter_source(env):
    _security_approver(env)
    cid = _contract_id(env)
    demo, sec = client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)
    login(sec, "guvenlik", SEC_PW)

    # Onaylı düşürme (tahmin kişisel → sahip İç): kaynak aynı kaldıkça geçerli.
    change = demo.put(URL.format(cid=cid, col="owned_by_name"),
                      json={"classification": "internal", "note": "Takma ad taşıyor artık"}).json()["change"]
    assert sec.post(f"/api/class-changes/{change['id']}/decision", json={"verdict": "approve"}).json()["status"] == "applied"
    assert _override(env) == {"classification": "internal", "basis": "personal", "set_by": "demo.onayci"}
    col, _ = _column(demo, cid)
    assert (col["classification"], col["class_source"], col["source_class"]) == ("internal", "owner", "personal")
    _ingest(env, snapshot())
    assert _column(demo, cid)[0]["classification"] == "internal"
    _ingest(env, _declare(snapshot(), owned_by_name="public"))         # kaynak düştü: sahip kararı yine geçerli
    assert _column(demo, cid)[0]["classification"] == "internal"

    # Kaynak tabandan farklı ve sahip kararından sıkı bir sınıf bildirir: sıkılaştırma hemen, karar kalkar.
    summary = _ingest(env, _declare(snapshot(), owned_by_name="restricted"))
    col, _ = _column(demo, cid)
    assert (col["classification"], col["class_source"]) == ("restricted", "producer")
    assert "sahip kararı (İç) kalktı" in col["class_reason"] and summary["held"] == 0
    assert _override(env) is None
    with _db(env) as conn:
        ev = conn.execute("SELECT actor, summary, detail FROM orc.audit_event WHERE "
                          "action = 'classification_override_superseded'").fetchone()
    assert ev["actor"] == "ajan" and ev["detail"]["basis"] == "personal" and ev["detail"]["source_class"] == "restricted"

    # Kaynak geri düşerse kişisel/kısıtlıdan düşüş yine mandala takılır (ADR-0022).
    assert _ingest(env, snapshot())["held"] == 1
    assert _column(demo, cid)[0]["classification"] == "restricted"


def test_choosing_source_class_removes_owner_decision(env):
    _security_approver(env)
    cid = _contract_id(env)
    demo, sec = client(env), client(env)
    login(demo, "demo.onayci", DEMO_PW)
    login(sec, "guvenlik", SEC_PW)

    # İç → genel hemen; kaynak (tahmin: iç) taban. Sonra kaynak kişisel bildirir: karar kalkar.
    assert demo.put(URL.format(cid=cid, col="name"), json={"classification": "public"}).json()["status"] == "applied"
    assert _override(env, "name") == {"classification": "public", "basis": "internal", "set_by": "demo.onayci"}
    demo.put(URL.format(cid=cid, col="name"), json={"classification": "internal"})          # kaynağa dönüş
    assert _override(env, "name") is None
    col, _ = _column(demo, cid, "name")
    assert (col["classification"], col["class_source"]) == ("internal", "guess") and "kaynağa dönüldü" in col["class_reason"]

    # Sıkılaştırılmış karardan kaynağa dönüş düşürmedir: onay ister, onaylanınca karar silinir.
    url = URL.format(cid=cid, col="owned_by_name")
    assert demo.put(url, json={"classification": "restricted", "note": "Hukuk görüşü"}).json()["status"] == "applied"
    assert _override(env)["basis"] == "personal"
    change = demo.put(url, json={"classification": "personal", "note": "Hukuk görüşü geri alındı"}).json()["change"]
    assert _override(env)["classification"] == "restricted"
    assert sec.post(f"/api/class-changes/{change['id']}/decision", json={"verdict": "approve"}).json()["status"] == "applied"
    assert _override(env) is None
    col, _ = _column(demo, cid)
    assert (col["classification"], col["class_source"]) == ("personal", "guess")


def test_legacy_owner_decision_gets_basis_and_invalid_declaration_is_rejected(env):
    cid = _contract_id(env)
    with _db(env) as conn:                                     # Adım 17'den önceki karar: tabanı yok
        inst = catalog.find_instance(conn, "evren", "uretim")
        conn.execute("INSERT INTO orc.column_class (instance_id, schema_name, object_name, column_name, classification, "
                     "set_by) VALUES (%s, 'share_v1', 'ci', 'owned_by_name', 'internal', 'eski')", (inst["id"],))
        content = conn.execute("SELECT content FROM orc.contract WHERE id = %s", (cid,)).fetchone()["content"]
        classes._target(content, "ci", "owned_by_name").update(classification="internal", class_source="owner")
        conn.execute("UPDATE orc.contract SET content = %s WHERE id = %s", (json.dumps(content), cid))
    _ingest(env, snapshot())
    assert _override(env) == {"classification": "internal", "basis": "personal", "set_by": "eski"}
    demo = client(env)
    login(demo, "demo.onayci", DEMO_PW)
    assert _column(demo, cid)[0]["classification"] == "internal"          # yükseltme anında davranış değişmez
    _ingest(env, _declare(snapshot(), owned_by_name="restricted"))
    assert _column(demo, cid)[0]["classification"] == "restricted" and _override(env) is None

    with pytest.raises(ServiceError, match="Geçersiz veri sınıfı"):
        _ingest(env, _declare(snapshot(), owned_by_name="gizli"))
