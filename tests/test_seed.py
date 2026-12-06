"""Tohum sözleşmeleri: Evren'in gerçek share_v1'i ile aynı yapı, yalnız izinli tipler, kişisel sütunlar tahminde
işaretleniyor. (Evren deposuna çalışırken bağımlı değil; sözleşme değişirse ajan katalogu esas alınır.)"""
from __future__ import annotations

from esm_orchestrator.core import classify, names
from esm_orchestrator.core.ops import _TYPE
from esm_orchestrator.tools.contracts import EVREN_SHARE_V1, GRC_SHARE_V1
from esm_orchestrator.tools.seed import evren_snapshot, grc_snapshot

# Evren evren_core/share.py VIEWS (06.12.2026)
EVREN_VIEWS = ("ci", "ci_support", "ci_redirect", "ci_relation", "ci_class", "choice", "consumer", "contract")


def test_evren_contract_matches_real_share_v1():
    assert tuple(v for v, _, _ in EVREN_SHARE_V1) == EVREN_VIEWS
    ci = {c: t for c, t, _ in dict((v, cols) for v, _, cols in EVREN_SHARE_V1)["ci"]}
    assert len(ci) == 51 and list(ci)[:3] == ["sys_id", "name", "sys_class_name"]
    assert ci["retired"] == "boolean" and ci["operational_status"] == "smallint" and ci["owned_by_entra_id"] == "uuid"
    assert ci["sys_updated_on"] == "timestamp with time zone" and "busines_criticality" in ci   # SN yazımı korunur


def test_contract_types_names_and_descriptions():
    for schema, views in (("share_v1", EVREN_SHARE_V1), ("grc_share_v1", GRC_SHARE_V1)):
        assert names.share_version(schema) == 1
        for view, desc, cols in views:
            assert names.is_ident(view) and desc
            seen = set()
            for col, typ, text in cols:
                assert names.is_ident(col) and col not in seen, (view, col)
                assert _TYPE.match(typ), (view, col, typ)
                assert text, f"{view}.{col} açıklamasız"
                seen.add(col)


def test_personal_columns_are_flagged_and_grc_share_leaves_out_restricted():
    flagged = {f"{v}.{c}" for v, _, cols in EVREN_SHARE_V1 for c, _, d in cols
               if classify.guess(c, d).classification in ("personal", "restricted")}
    assert {"ci.owned_by_name", "ci.managed_by_name"} <= flagged
    grc_cols = {c for _, _, cols in GRC_SHARE_V1 for c, _, _ in cols}
    assert not {"tax_id", "email", "phone"} & grc_cols                   # GRC önerisi: vergi kimliği ve iletişim yok


def test_snapshots_have_agent_shape():
    for snap, schema in ((evren_snapshot(), "share_v1"), (grc_snapshot(), "grc_share_v1")):
        share = snap["shares"][0]
        assert snap["v"] == 1 and share["schema"] == schema
        assert all(o["kind"] == "view" and o["columns"][0]["position"] == 1 for o in share["objects"])
