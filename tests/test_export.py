"""Denetim dışa aktarımı (ADR-0017): CSV hücre kaçışı, kişisel veri envanteri (kim, neyi, hangi amaçla, kimin onayıyla,
ne zamandan beri), talep geçmişi, denetim izi, yetki, CSRF, tarih aralığı ve dışa aktarmanın denetim izine düşmesi."""
from __future__ import annotations

import csv
import io
from datetime import UTC, datetime

import pytest

from conftest import requires_pg
from esm_orchestrator.services import export


def _rows(content: bytes) -> list[list[str]]:
    assert content.startswith(b"\xef\xbb\xbf")                           # Excel için BOM
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


def test_cells_are_escaped_against_formula_injection():
    for bad in ("=HYPERLINK(\"http://x\";\"tıkla\")", "+1+1", "-2+3", "@SUM(A1)", "\t=1", "\r=1", "  =1", "\n@x"):
        assert export.cell(bad).startswith("'"), bad
    assert export.cell("Destek sonu riski") == "Destek sonu riski"
    assert export.cell("a=b") == "a=b" and export.cell(42) == "42" and export.cell(None) == ""
    assert export.cell(True) == "Evet" and export.cell(False) == "Hayır"
    assert export.cell(datetime(2026, 12, 7, 1, 2, 3, tzinfo=UTC)) == "2026-12-07 01:02:03 UTC"
    rows = _rows(export.to_csv(["A", "B"], [['çok "tırnaklı"; ayraçlı', "satır\r\nsonu"], ["=1", "-"]]))
    assert rows == [["A", "B"], ['çok "tırnaklı"; ayraçlı', "satır\nsonu"], ["'=1", "'-"]]


def test_column_history_follows_modify_and_revoke():
    def req(i, kind, sel):
        return {"id": i, "kind": kind, "spec": {"selection": sel}, "finished_at": i}

    done = [req(1, "create", {"ci": ["a", "b"]}), req(2, "modify", {"ci": ["a"]}), req(3, "rotate", {"ci": ["a"]}),
            req(4, "modify", {"ci": ["a", "b"]})]
    h = export._column_history(done)
    assert h[("ci", "a")]["id"] == 1 and h[("ci", "b")]["id"] == 4       # b çıkarılıp yeniden eklendi
    h = export._column_history([*done, req(5, "revoke", {"ci": ["a", "b"]}), req(6, "create", {"ci": ["a"]})])
    assert list(h) == [("ci", "a")] and h[("ci", "a")]["id"] == 6


# ------------------------------------------------------------------------------------------- PostgreSQL ile uçtan uca

@requires_pg
def test_exports_end_to_end(orc_db):
    psycopg = pytest.importorskip("psycopg")
    from psycopg.rows import dict_row

    from esm_orchestrator.config import Settings
    from esm_orchestrator.store.db import make_pool
    from test_api import ADMIN_PW, DEMO_PW, SPEC, VIEW_PW, client, login, seed

    seed(orc_db)
    pool = make_pool(orc_db, min_size=1, max_size=4)
    env = {"url": orc_db, "pool": pool,
           "settings": Settings(database_url=orc_db, mode="development", public_url="https://orc.test", allow_demo=True)}
    try:
        admin, demo, viewer = client(env), client(env), client(env)
        login(admin, "yonetici", ADMIN_PW)
        login(demo, "demo.onayci", DEMO_PW)
        login(viewer, "izleyici", VIEW_PW)

        spec = dict(SPEC, selection={"ci": ["sys_id", "name", "owned_by_name"], "ci_support": ["sys_id"]})
        r = admin.post("/api/requests", json={"kind": "create", "spec": spec,
                                              "justification": "=HYPERLINK(\"http://kotu.example\";\"tikla\")"})
        assert r.status_code == 201, r.text
        rid = r.json()["id"]
        assert demo.post(f"/api/requests/{rid}/decision", json={"verdict": "approve", "comment": "Uygun"}).status_code == 200
        sub_id = admin.get(f"/api/requests/{rid}").json()["subscription_id"]
        with psycopg.connect(orc_db) as conn:                 # ajan uygulamış gibi (gerçek akış: test_agent_e2e)
            conn.execute("UPDATE orc.change_request SET status = 'done', finished_at = now() WHERE id = %s", (rid,))
            conn.execute("UPDATE orc.subscription SET status = 'active', applied_spec = spec, health = 'ok' "
                         "WHERE id = %s", (sub_id,))
        with psycopg.connect(orc_db) as conn:
            contract_id = conn.execute("SELECT contract_id FROM orc.subscription WHERE id = %s", (sub_id,)).fetchone()[0]
        # Abonelikten sonra bir sütun kısıtlıya alınır: envanterde işaretli görünmeli.
        assert demo.put(f"/api/contracts/{contract_id}/columns/ci/name/classification",
                        json={"classification": "restricted", "note": "deneme"}).status_code == 200
        # Bekleyen sınıf düşürmesi (ADR-0022): karar verilene kadar sütun envanterde kişisel kalır, öneri görünür.
        r = demo.put(f"/api/contracts/{contract_id}/columns/ci/owned_by_name/classification",
                     json={"classification": "internal", "note": "Takma ad taşıyor artık"})
        assert r.status_code == 200 and r.json()["status"] == "pending"

        # Yetki ve CSRF
        assert viewer.post("/api/export/kisisel-veri", json={}).status_code == 403
        no_csrf = client(env)
        login(no_csrf, "yonetici", ADMIN_PW)
        no_csrf.headers.pop("X-CSRF-Token")
        assert no_csrf.post("/api/export/kisisel-veri", json={}).status_code == 403

        # Kişisel veri envanteri
        r = admin.post("/api/export/kisisel-veri", json={})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert r.headers["cache-control"] == "no-store" and r.headers["x-esm-rows"] == "2"
        assert r.headers["content-disposition"].startswith('attachment; filename="esm-kisisel-veri-')
        rows = _rows(r.content)
        assert rows[0] == export.PERSONAL_HEADER
        by_col = {row[6]: dict(zip(rows[0], row, strict=True)) for row in rows[1:]}
        assert set(by_col) == {"owned_by_name", "name"}
        owner = by_col["owned_by_name"]
        assert owner["Tüketici uygulama"] == "GRC Platformu" and owner["Üretici uygulama"] == "Evren CMDB"
        assert owner["Veri sınıfı"] == "Kişisel veri — düşürme önerisi: → İç (güvenlik onayı bekliyor)"
        assert owner["Amaç"] == SPEC["purpose"]
        assert owner["Erişimi açan talep"] == f"T-{rid}" and owner["Erişim başlangıcı"].endswith("UTC")
        assert "Demo Onaycı (demo.onayci; " in owner["Onaylayanlar"] and "demo hesap" in owner["Onaylayanlar"]
        assert owner["Okuyabilen roller (tüketicide)"] == "tedarik_app" and owner["Bağlantı durumu"] == "Etkin"
        assert "kısıtlıya alındı" in by_col["name"]["Veri sınıfı"]
        assert by_col["name"]["Sınıfın kaynağı"] == "Üretici sahibinin kararı"
        assert admin.post("/api/export/kisisel-veri", json={"start": "2026-01-01"}).status_code == 422

        # Talep geçmişi: formül kaçışı, tarih aralığı
        r = admin.post("/api/export/talepler", json={})
        rows = _rows(r.content)
        assert rows[0] == export.REQUEST_HEADER and len(rows) == 2
        req = dict(zip(rows[0], rows[1], strict=True))
        assert req["Gerekçe"].startswith("'=HYPERLINK") and req["Durum"] == "Tamamlandı"
        assert req["Kişisel veri"] == "Evet" and req["Seçilen sütunlar"] == "4"
        assert "onay" in req["Kararlar"] and req["Talep eden"] == "Yönetici (yonetici)"
        assert len(_rows(admin.post("/api/export/talepler", json={"start": "2099-01-01"}).content)) == 1
        assert admin.post("/api/export/talepler", json={"start": "2026-12-08", "end": "2026-12-01"}).status_code == 422
        assert admin.post("/api/export/baska", json={}).status_code == 422
        assert admin.post("/api/export/talepler", json={"start": "dun"}).status_code == 422

        # Denetim izi: önceki dışa aktarmalar görünür, sır yok
        r = demo.post("/api/export/denetim-izi", json={})
        rows = _rows(r.content)
        assert rows[0] == export.AUDIT_HEADER
        actions = [row[4] for row in rows[1:]]
        assert actions.count("audit_exported") == 3 and "request_approved" in actions   # reddedilenler sayılmaz
        everything = b"".join(admin.post(f"/api/export/{k}", json={}).content for k in ("talepler", "kisisel-veri"))
        everything += r.content
        for secret in (b"scrypt$", b"SCRAM-SHA-256$", ADMIN_PW.encode(), DEMO_PW.encode(), b"password_hash"):
            assert secret not in everything
        with psycopg.connect(orc_db, row_factory=dict_row) as conn:
            ev = conn.execute("SELECT actor, object_id, detail FROM orc.audit_event WHERE action = 'audit_exported' "
                              "ORDER BY id").fetchall()
        assert [(e["actor"], e["object_id"]) for e in ev][:3] == [
            ("yonetici", "kisisel-veri"), ("yonetici", "talepler"), ("yonetici", "talepler")]
        assert ev[0]["detail"]["rows"] == 2 and ev[2]["detail"]["from"] == "2099-01-01"
    finally:
        pool.close()
