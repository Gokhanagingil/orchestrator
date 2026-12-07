"""Dört gözün işletilebilirliği (Adım 18): ``approvals.blocked`` onay kuralının kendisiyle bütün talep durumlarını dener."""
from __future__ import annotations

from esm_orchestrator.core import approvals as ap
from esm_orchestrator.core.approvals import Actor

INST = {"evren": {"test": False, "uretim": True}, "grc": {"test": False, "uretim": True}}


def person(name: str, roles: tuple[str, ...] = (), owns: tuple[str, ...] = ()) -> Actor:
    return Actor(name, frozenset(roles), frozenset(owns))


def test_healthy_setup_has_no_bottleneck():
    people = [person("yonetici", ("admin",)), person("e.sahip", owns=("evren",)), person("g.sahip", owns=("grc",)),
              person("guvenlik", ("security_approver",))]
    assert ap.blocked(INST, people) == []


def test_app_without_owner_blocks_every_reader():
    people = [person("yonetici", ("admin",)), person("g.sahip", owns=("grc",)), person("guvenlik", ("security_approver",))]
    found = ap.blocked(INST, people)
    assert found and {b.producer for b in found} == {"evren"}
    assert all(ap.PRODUCER_OWNER in b.missing for b in found)
    assert {b.requester for b in found} == {"yonetici", "g.sahip"}          # kim açarsa açsın


def test_sole_owner_gets_second_eye_only_from_security():
    people = [person("g.sahip", ("admin",), ("grc",)), person("e.sahip", owns=("evren",))]
    found = [b for b in ap.blocked(INST, people) if b.producer == "grc" and b.requester == "g.sahip"]
    assert any(b.env == "test" and not b.personal and b.missing == (ap.PRODUCER_OWNER,) for b in found)
    people.append(person("guvenlik", ("security_approver",)))
    assert ap.blocked(INST, people) == []


def test_sole_security_approver_cannot_approve_own_request():
    people = [person("e.sahip", owns=("evren",)), person("g.sahip", owns=("grc",)),
              person("guvenlik", ("security_approver", "admin"))]
    found = ap.blocked(INST, people)
    assert found and {b.requester for b in found} == {"guvenlik"}
    assert all(b.missing == (ap.SECURITY,) for b in found)
    assert not any(b.env == "test" and not b.personal for b in found)    # test ortamında kişisel olmayan talep açık
    people.append(person("guvenlik2", ("security_approver",)))
    assert ap.blocked(INST, people) == []


def test_distinct_policy_needs_separate_people():
    people = [person("e.sahip", ("security_approver",), ("evren",)), person("g.sahip", owns=("grc",))]
    assert [b for b in ap.blocked(INST, people) if b.requester == "g.sahip"] == []
    strict = [b for b in ap.blocked(INST, people, {"distinct_approvers": True}) if b.requester == "g.sahip"]
    assert strict and all(b.missing == () for b in strict)
    # evren: sahip e.sahip + güvenlik e.sahip; grc (sahibi talep ediyor): ikinci göz de güvenlik e.sahip → tek kişi yetmez
    assert {b.producer for b in strict} == {"evren", "grc"}
    assert {(b.env, b.personal) for b in strict} == {("uretim", False), ("uretim", True), ("test", True)}


def test_consumer_owner_on_revoke_policy():
    people = [person("e.sahip", owns=("evren",)), person("g.sahip", owns=("grc",)),
              person("guvenlik", ("security_approver",))]
    found = ap.blocked(INST, people, {"consumer_owner_on_revoke": True})
    assert found and all(b.kind == "revoke" and b.missing == (ap.CONSUMER_OWNER,) for b in found)
    assert {(b.consumer, b.requester) for b in found} == {("grc", "g.sahip"), ("evren", "e.sahip")}


def test_environments_do_not_mix_in_scenarios():
    admin = [person("yonetici", ("admin",))]
    assert ap.blocked({"evren": {"uretim": True}, "grc": {"test": False}}, admin) == []
    assert ap.blocked({"evren": {"test": False}, "grc": {"test": False}}, admin)
