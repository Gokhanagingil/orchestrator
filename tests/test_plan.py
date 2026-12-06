"""Abonelik doğrulaması, plan üretimi, onay politikası, açıklamalar ve katalog farkı."""
from __future__ import annotations

import pytest

from esm_orchestrator.core import approvals, catalog, explain, ops, plan, scram, sqlgen, validate
from esm_orchestrator.core.model import Column, Contract, Endpoint, Instance, SharedObject
from fixtures import EVREN, EVREN_CONTRACT, GRC, GRC_TEST, grc_sub

GRC_CONTRACT = Contract("grc", "uretim", "grc_share_v1", 1, (
    SharedObject("risk", "view", "Riskler", (Column("id", "uuid", "", "internal", 1),
                                             Column("title", "text", "", "internal", 2),
                                             Column("owner_email", "text", "", "personal", 3),
                                             Column("score", "integer", "", "internal", 4))),
))
ITSM = Instance("itsm", "uretim", Endpoint("itsm-db.kurum.local", "itsm"), True, "generic", "esm_share_", "a-itsm")


def itsm_sub(**kw):
    base = dict(consumer="itsm", producer="grc", env="uretim", schema="grc_share_v1", version=1,
                selection={"risk": ["id", "title"]}, local_schema="grc", reader_roles=["itsm_app"],
                purpose="Olay kaydında ilgili GRC riskini gösterme (ITSM olay ekranı)", scope={})
    base.update(kw)
    return grc_sub(**base)


# --- doğrulama -------------------------------------------------------------------------------------------------------

def codes(issues):
    return {i.code for i in issues}


def test_valid_subscription_has_no_errors():
    issues = validate.validate(grc_sub(), EVREN_CONTRACT, GRC, EVREN)
    assert not validate.has_errors(issues), issues


def test_env_mix_is_always_an_error():
    issues = validate.validate(grc_sub(), EVREN_CONTRACT, GRC_TEST, EVREN)
    assert "env_mix" in codes(issues) and validate.has_errors(issues)


def test_self_restricted_and_missing():
    contract = Contract("evren", "uretim", "share_v1", 1, (SharedObject("ci", "view", "", (
        Column("sys_id", "text", "", "internal", 1), Column("api_token", "text", "", "restricted", 2))),))
    sub = grc_sub(selection={"ci": ["sys_id", "api_token", "nope"], "ghost": ["x"]})
    c = codes(validate.validate(sub, contract, GRC, EVREN))
    assert {"restricted", "column_missing", "object_missing"} <= c
    assert "self" in codes(validate.validate(grc_sub(producer="grc"), contract, GRC, GRC))


def test_personal_needs_longer_purpose_and_warns():
    sub = grc_sub(selection={"ci": ["sys_id", "owned_by_name"]}, purpose="Risk ekranında CI sahibi gösterimi")
    c = codes(validate.validate(sub, EVREN_CONTRACT, GRC, EVREN))
    assert {"purpose_personal", "personal"} <= c
    sub.purpose = "Risk ekranında CI sahibinin adını gösterme; sorumluya görev atamak için (GRC risk modülü)"
    issues = validate.validate(sub, EVREN_CONTRACT, GRC, EVREN)
    assert not validate.has_errors(issues) and "personal" in codes(issues)


@pytest.mark.parametrize("kw,code", [
    ({"local_schema": "public"}, "local_schema"),
    ({"reader_roles": []}, "reader_roles"),
    ({"reader_roles": ["postgres"]}, "reader_role"),
    ({"connection_limit": 500}, "connection_limit"),
    ({"purpose": "kısa"}, "purpose"),
    ({"auth": "md5"}, "auth"),
    ({"auth": "cert", "cert_paths": {"sslcert": "../x"}}, "cert_paths"),
    ({"scope": {"classes": ["cmdb_ci_server"], "where": "1=1"}}, "scope"),
    ({"selection": {}}, "selection_empty"),
])
def test_validation_errors(kw, code):
    assert code in codes(validate.validate(grc_sub(**kw), EVREN_CONTRACT, GRC, EVREN))


def test_local_schema_conflict_and_tls():
    other = grc_sub(producer="itsm", schema="itsm_share_v1")
    assert "local_schema_taken" in codes(validate.validate(grc_sub(), EVREN_CONTRACT, GRC, EVREN, [other]))
    plain = Instance("evren", "uretim", Endpoint("h", "evren", sslmode="disable"), True, "evren")
    assert "tls" in codes(validate.validate(grc_sub(), EVREN_CONTRACT, GRC, plain))
    weak = Instance("evren", "uretim", Endpoint("h", "evren", sslmode="require"), True, "evren")
    issues = validate.validate(grc_sub(), EVREN_CONTRACT, GRC, weak)
    assert "tls_verify" in codes(issues) and not validate.has_errors(issues)


def test_contract_status():
    draft = Contract("evren", "uretim", "share_v1", 1, EVREN_CONTRACT.objects, "draft")
    assert "contract_status" in codes(validate.validate(grc_sub(), draft, GRC, EVREN))
    assert "contract" in codes(validate.validate(grc_sub(), None, GRC, EVREN))


# --- plan ------------------------------------------------------------------------------------------------------------

def _all_ops_valid(p, verifier=None):
    for phase in p.phases:
        filled = plan.fill(phase.ops, {"verifier": verifier} if verifier and "verifier" in phase.needs else {})
        for op in filled:
            assert ops.validate(op) == [], (op, ops.validate(op))
            assert ops.side_of(op) == phase.side
            assert sqlgen.preview(op)


def test_create_plan_generic_producer():
    p = plan.build("create", itsm_sub(), GRC_CONTRACT, ITSM, GRC)
    assert [(ph.side, ph.step) for ph in p.phases] == [("consumer", "prepare"), ("producer", "apply"),
                                                        ("consumer", "finalize")]
    assert p.phases[0].provides == ["verifier"] and p.phases[1].needs == ["verifier"]
    role, grant = p.phases[1].ops
    assert role["role"] == "esm_share_itsm" and grant["objects"] == {"risk": ["id", "title"]}
    table = next(o for o in p.phases[2].ops if o["op"] == "foreign_table")
    assert table["server"] == "esm_grc_v1" and table["columns"] == [{"name": "id", "type": "uuid"},
                                                                    {"name": "title", "type": "text"}]
    assert p.phases[2].ops[-1]["op"] == "probe"
    _all_ops_valid(p, scram.verifier("x"))


def test_unfilled_scram_role_is_rejected():
    p = plan.build("create", itsm_sub(), GRC_CONTRACT, ITSM, GRC)
    assert any("doğrulayıcı" in e for e in ops.validate(p.phases[1].ops[0]))


def test_create_plan_evren_producer():
    p = plan.build("create", grc_sub(), EVREN_CONTRACT, GRC, EVREN)
    prod = p.phases[1].ops
    assert len(prod) == 1 and prod[0]["op"] == "evren_consumer" and prod[0]["name"] == "grc"
    assert prod[0]["classes"] == ["cmdb_ci_server"] and prod[0]["retired"] is True
    cred = p.phases[0].ops[1]
    assert cred["remote_user"] == "evren_share_grc" and cred["local_role"] == "tedarik_app"
    tables = [o for o in p.phases[2].ops if o["op"] == "foreign_table"]
    assert [t["name"] for t in tables] == ["ci", "ci_support"]
    assert [c["name"] for c in tables[0]["columns"]] == ["sys_id", "name", "retired"]   # sözleşme sırasıyla
    assert any("Evren" in n for n in p.notes)
    _all_ops_valid(p, scram.verifier("x"))


def test_cert_plan_has_no_verifier_flow():
    sub = itsm_sub(auth="cert", cert_paths={"sslcert": "/etc/esm-fdw/itsm.crt", "sslkey": "/etc/esm-fdw/itsm.key"})
    p = plan.build("create", sub, GRC_CONTRACT, ITSM, GRC)
    assert p.phases[0].provides == [] and p.phases[1].needs == []
    assert p.phases[0].ops[1]["sslcert"] == "/etc/esm-fdw/itsm.crt"
    _all_ops_valid(p)


def test_modify_adds_then_removes_without_gap():
    old = itsm_sub(selection={"risk": ["id", "title"]})
    new = itsm_sub(selection={"risk": ["id", "score"]}, connection_limit=20)
    p = plan.build("modify", new, GRC_CONTRACT, ITSM, GRC, previous=old)
    steps = [(ph.side, ph.step) for ph in p.phases]
    assert steps == [("producer", "apply"), ("consumer", "apply"), ("producer", "finalize")]
    first = {o["op"]: o for o in p.phases[0].ops}
    assert first["share_role"]["method"] == "keep" and first["share_role"]["connection_limit"] == 20
    assert first["share_grant"]["objects"] == {"risk": ["id", "score", "title"]}      # geçişte birleşim
    assert p.phases[2].ops[0]["objects"] == {"risk": ["id", "score"]}                 # sonunda yalnız yeni
    table = next(o for o in p.phases[1].ops if o["op"] == "foreign_table")
    assert [c["name"] for c in table["columns"]] == ["id", "score"]
    _all_ops_valid(p)


def test_modify_drop_object_and_noop():
    old = grc_sub()
    new = grc_sub(selection={"ci": ["sys_id", "name", "retired"]})
    p = plan.build("modify", new, EVREN_CONTRACT, GRC, EVREN, previous=old)
    assert [(ph.side, ph.step) for ph in p.phases] == [("consumer", "apply")]
    assert p.phases[0].ops[0] == {"op": "drop_foreign_table", "schema": "evren", "name": "ci_support"}
    assert plan.build("modify", grc_sub(), EVREN_CONTRACT, GRC, EVREN, previous=grc_sub()).phases == []
    with pytest.raises(ValueError):
        plan.build("modify", grc_sub(), EVREN_CONTRACT, GRC, EVREN)


def test_modify_evren_scope_change_keeps_password():
    new = grc_sub(scope={"classes": ["cmdb_ci_server", "cmdb_ci_database"], "retired": False})
    p = plan.build("modify", new, EVREN_CONTRACT, GRC, EVREN, previous=grc_sub())
    assert len(p.phases) == 1 and "verifier" not in p.phases[0].ops[0]
    _all_ops_valid(p)


def test_revoke_producer_first():
    p = plan.build("revoke", itsm_sub(), GRC_CONTRACT, ITSM, GRC)
    assert p.phases[0].side == "producer" and p.phases[0].ops[0]["op"] == "share_disable"
    assert p.phases[1].ops[-1] == {"op": "drop_server", "server": "esm_grc_v1", "local_role": "itsm_app"}
    ev = plan.build("revoke", grc_sub(), EVREN_CONTRACT, GRC, EVREN)
    assert ev.phases[0].ops == [{"op": "evren_consumer_remove", "name": "grc"}]
    _all_ops_valid(p)
    _all_ops_valid(ev)


def test_rotate():
    p = plan.build("rotate", itsm_sub(), GRC_CONTRACT, ITSM, GRC)
    assert p.phases[0].ops[0]["stage"] == "stage" and p.phases[2].ops[0]["stage"] == "commit"
    assert [o["op"] for o in p.phases[1].ops] == ["share_role"]
    _all_ops_valid(p, scram.verifier("x"))
    with pytest.raises(ValueError):
        plan.build("rotate", itsm_sub(auth="cert", cert_paths={"sslcert": "/a", "sslkey": "/b"}), GRC_CONTRACT, ITSM, GRC)
    with pytest.raises(ValueError):
        plan.build("drop_everything", itsm_sub(), GRC_CONTRACT, ITSM, GRC)


# --- onaylar ---------------------------------------------------------------------------------------------------------

def facts(**kw):
    base = dict(kind="create", requester="ayse", producer="evren", consumer="grc", production=True, personal=False)
    base.update(kw)
    return approvals.RequestFacts(**base)


def test_requirement_matrix():
    assert approvals.requirement(facts()).needed == ["producer_owner", "security"]
    assert approvals.requirement(facts(production=False)).needed == ["producer_owner"]
    req = approvals.requirement(facts(production=False, personal=True))
    assert req.needed == ["producer_owner", "security"] and req.reasons["security"] == "kişisel veri"
    assert "üretim ortamı; kişisel veri" == approvals.requirement(facts(personal=True)).reasons["security"]
    assert approvals.requirement(facts(kind="revoke")).needed == ["producer_owner"]


def test_requester_cannot_approve():
    f = facts()
    ayse = approvals.Actor("ayse", frozenset({"security_approver"}), frozenset({"evren"}))
    assert approvals.capacities(ayse, f) == []
    mehmet = approvals.Actor("mehmet", frozenset({"security_approver"}), frozenset({"evren"}))
    assert approvals.capacities(mehmet, f) == ["producer_owner", "security"]


def test_four_eyes_default_one_approver_may_hold_both_capacities():
    req = approvals.requirement(facts())
    assert req.distinct is False
    both = [("mehmet", "producer_owner", "approve"), ("mehmet", "security", "approve")]
    assert approvals.evaluate(req, both).satisfied
    assert approvals.to_fill(req, [], ["producer_owner", "security"], "mehmet") == ["producer_owner", "security"]


def test_distinct_approvers_policy():
    req = approvals.requirement(facts(), {"distinct_approvers": True})
    both = [("mehmet", "producer_owner", "approve"), ("mehmet", "security", "approve")]
    assert not approvals.evaluate(req, both).satisfied
    ok = approvals.evaluate(req, [("mehmet", "producer_owner", "approve"), ("zeynep", "security", "approve")])
    assert ok.satisfied and ok.missing == []
    assert approvals.to_fill(req, [], ["producer_owner", "security"], "mehmet") == ["producer_owner"]
    assert approvals.to_fill(req, both[:1], ["producer_owner", "security"], "mehmet") == []
    with pytest.raises(ValueError):
        approvals.normalize_policy({"distinct_approvers": "evet"})
    with pytest.raises(ValueError):
        approvals.normalize_policy({"allow_self_approval": True})


def test_reject_wins_and_owner_requester_substitution():
    req = approvals.requirement(facts())
    d = approvals.evaluate(req, [("mehmet", "producer_owner", "approve"), ("zeynep", "security", "reject")])
    assert not d.satisfied and d.rejected_by == "zeynep"
    f = facts(requester="mehmet", requester_owns_producer=True)
    zeynep = approvals.Actor("zeynep", frozenset({"security_approver"}))
    assert approvals.capacities(zeynep, f) == ["security", "producer_owner"]
    req = approvals.requirement(f, {"distinct_approvers": True})
    assert not approvals.evaluate(req, [("zeynep", "producer_owner", "approve"), ("zeynep", "security", "approve")]).satisfied
    assert approvals.evaluate(approvals.requirement(f), [("zeynep", "producer_owner", "approve"),
                                                         ("zeynep", "security", "approve")]).satisfied


def test_revoke_by_consumer_owner():
    f = facts(kind="revoke")
    grc_owner = approvals.Actor("ali", owns=frozenset({"grc"}))
    assert "producer_owner" in approvals.capacities(grc_owner, f)


# --- açıklamalar -----------------------------------------------------------------------------------------------------

NAMES = {"evren": "Evren CMDB", "grc": "GRC Platformu", "itsm": "ITSM"}


def test_summary_is_plain_turkish():
    lines = explain.summary(grc_sub(), EVREN_CONTRACT, EVREN, NAMES)
    text = "\n".join(lines)
    assert lines[0].startswith("GRC Platformu, Evren CMDB uygulamasının share_v1 sözleşmesinden 2 görünümde 6 sütunu")
    assert "Orkestratör parolayı hiç görmez" in text and "cmdb_ci_server (alt sınıflarıyla)" in text
    assert "evren.ci ve evren.ci_support" in text
    personal = explain.summary(grc_sub(selection={"ci": ["owned_by_name"]}), EVREN_CONTRACT, EVREN, NAMES)
    assert any(line.startswith("Dikkat: ci.owned_by_name (kişisel veri)") for line in personal)


def test_plan_text_covers_every_op():
    for kind, sub, contract, cons, prod in [("create", grc_sub(), EVREN_CONTRACT, GRC, EVREN),
                                            ("create", itsm_sub(), GRC_CONTRACT, ITSM, GRC),
                                            ("revoke", itsm_sub(), GRC_CONTRACT, ITSM, GRC),
                                            ("rotate", itsm_sub(), GRC_CONTRACT, ITSM, GRC)]:
        shown = explain.plan_text(plan.build(kind, sub, contract, cons, prod), NAMES)
        assert shown["title"] == plan.KIND_LABELS[kind]
        for phase in shown["phases"]:
            assert phase["title"][0].isdigit()
            for step in phase["steps"]:
                assert step and not step.startswith(("fdw_", "share_", "evren_")), step


def test_scope_text_default():
    assert "öntanımlı" in explain.scope_text({})
    assert "emekli CI'lar hariç" in explain.scope_text({"retired": False, "customers": ["Acme"]})


# --- katalog ---------------------------------------------------------------------------------------------------------

SNAP = {"v": 1, "shares": [{"schema": "grc_share_v1", "objects": [
    {"name": "risk", "kind": "view", "description": "Riskler", "columns": [
        {"name": "title", "type": "text", "position": 2},
        {"name": "id", "type": "uuid", "position": 1},
        {"name": "owner_email", "type": "text", "position": 3},
        {"name": "api_token", "type": "text", "position": 4}]}]}]}


def test_contracts_from_snapshot_classifies_and_orders():
    [c] = catalog.contracts_from_snapshot("grc", "uretim", SNAP)
    assert c.version == 1 and c.schema == "grc_share_v1"
    risk = c.object("risk")
    assert [col.name for col in risk.columns] == ["id", "title", "owner_email", "api_token"]
    assert risk.column("owner_email").classification == "personal"
    assert risk.column("api_token").classification == "restricted"
    [o] = catalog.contracts_from_snapshot("grc", "uretim", SNAP, {("grc_share_v1", "risk", "owner_email"): "internal"})
    assert o.object("risk").column("owner_email").classification == "internal"


def test_diff_breaking_and_additive():
    old = GRC_CONTRACT
    new = Contract("grc", "uretim", "grc_share_v1", 1, (
        SharedObject("risk", "view", "", (Column("id", "uuid", "", "internal", 1), Column("title", "text", "x", "internal", 2),
                                          Column("score", "numeric", "", "internal", 4),
                                          Column("due_date", "date", "", "internal", 5))),
        SharedObject("control", "view", "", (Column("id", "uuid"),))))
    changes = catalog.diff(old, new)
    kinds = [(c.kind, c.object, c.column) for c in changes]
    assert ("object_added", "control", "") in kinds and ("column_added", "risk", "due_date") in kinds
    assert ("column_removed", "risk", "owner_email") in kinds and ("type_changed", "risk", "score") in kinds
    assert ("described", "risk", "title") in kinds
    assert {c.kind for c in changes if c.breaking} == {"column_removed", "type_changed"}
    assert all(c.text() for c in changes)
    assert catalog.diff(None, new) == []


def test_consumer_drift():
    sub = grc_sub()
    server = plan.server(sub)
    snap = {"fdw": {"servers": [{"name": server}], "foreign_tables": [
        {"schema": "evren", "name": "ci", "columns": [{"name": n, "type": "text"}
                                                      for n in ("sys_id", "name", "retired", "ip_address")]}]}}
    codes_ = {d.code for d in catalog.consumer_drift(sub, EVREN_CONTRACT, snap, server)}
    assert {"table_missing", "columns_extra", "type_mismatch"} <= codes_
    assert "server_missing" not in codes_
    assert catalog.consumer_drift(sub, EVREN_CONTRACT, None, server)[0].code == "no_snapshot"
    shrunk = Contract("evren", "uretim", "share_v1", 1, (EVREN_CONTRACT.objects[0],))
    assert "contract_object_gone" in {d.code for d in catalog.consumer_drift(sub, shrunk, snap, server)}


def test_producer_drift():
    sub = itsm_sub()
    snap = {"share_roles": [{"name": "esm_share_itsm", "login": True, "connection_limit": 10,
                             "grants": {"grc_share_v1": {"risk": ["id", "title", "owner_email"], "control": ["id"]}}}]}
    codes_ = [d.code for d in catalog.producer_drift(sub, snap, "esm_share_itsm", "generic")]
    assert codes_.count("grant_extra") == 2
    assert catalog.producer_drift(sub, {"share_roles": []}, "esm_share_itsm", "generic")[0].code == "role_missing"
    assert catalog.producer_drift(sub, snap, "x", "evren") == []
