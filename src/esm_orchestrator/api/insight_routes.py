"""Genel bakış, öneriler, etki analizi, sapma ve katılım analizi uçları."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from ..services import catalog, governance, insights, notify, onboarding, requests
from ..services.errors import not_found
from . import schemas
from .deps import Ctx, auth

router = APIRouter(prefix="/api")


def _refresh(ctx: Ctx) -> None:
    insights.refresh(ctx.conn, allow_demo=ctx.settings.allow_demo, production=not ctx.settings.development)


@router.get("/overview")
def overview(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Ana sayfa: sayılar, sağlık, onay kutusu, öneriler (önce kritik), ajanlar, son olaylar."""
    _refresh(ctx)
    c = ctx.conn
    subs = c.execute("SELECT status, health, count(*) AS n FROM orc.subscription GROUP BY 1, 2").fetchall()
    agents = c.execute("SELECT count(*) FILTER (WHERE status = 'active' AND last_seen_at > now() - interval '20 minutes') "
                       "AS online, count(*) FILTER (WHERE status <> 'revoked') AS total FROM orc.agent").fetchone()
    open_req = c.execute("SELECT count(*) AS n FROM orc.change_request WHERE status IN ('pending', 'approved', 'applying')"
                         ).fetchone()["n"]
    recent = c.execute("SELECT at, actor, action, summary FROM orc.audit_event WHERE action NOT IN ('login', "
                       "'catalog_ingested', 'agent_hello') ORDER BY id DESC LIMIT 8").fetchall()
    sugg = insights.list_suggestions(c)
    return {
        "subscriptions": {
            "active": sum(r["n"] for r in subs if r["status"] == "active"),
            "problem": sum(r["n"] for r in subs if r["status"] in ("broken", "failed")
                           or (r["status"] == "active" and r["health"] in ("down", "degraded"))),
            "in_progress": sum(r["n"] for r in subs if r["status"] in ("pending", "applying")),
        },
        "agents": agents, "open_requests": open_req,
        "inbox": len(requests.inbox(c, ctx.actor)) + len(governance.pending_for(c, ctx.actor)),
        "notifications": notify.unread(c, ctx.username),
        "apps": len(catalog.list_apps(c)), "contracts": len(catalog.list_contracts(c)),
        "suggestions": {"critical": sum(1 for s in sugg if s["severity"] == "critical"),
                        "warning": sum(1 for s in sugg if s["severity"] == "warning"),
                        "info": sum(1 for s in sugg if s["severity"] == "info"), "top": sugg[:6]},
        "recent": recent,
    }


@router.get("/suggestions")
def suggestions(status: str = Query(default="open", max_length=12), app: str | None = Query(default=None, max_length=31),
                ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    _refresh(ctx)
    return {"items": insights.list_suggestions(ctx.conn, status, app), "kinds": insights.KIND_LABELS}


@router.post("/suggestions/{sid}/decision")
def suggestion_decision(sid: int, body: schemas.SuggestionDecisionIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    insights.decide(ctx.conn, ctx.actor, sid, body.verdict, body.note)
    return {"ok": True}


@router.get("/contracts/{contract_id}/usage")
def contract_usage(contract_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    catalog.get_contract(ctx.conn, contract_id)
    return {"usage": insights.usage(ctx.conn, contract_id)}


@router.get("/contracts/{contract_id}/impact")
def contract_impact(contract_id: int, object: str = Query(max_length=63),  # noqa: A002 - sorgu parametresi adı
                    column: str | None = Query(default=None, max_length=63), ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return insights.impact(ctx.conn, contract_id, object, column)


@router.get("/subscriptions/{sub_id}/health")
def subscription_health(sub_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Son yoklamalar ve sapma (onaylı tanım ile tüketici/üreticideki gerçek durum)."""
    c = ctx.conn
    s = c.execute("SELECT s.*, c.version, c.instance_id AS producer_instance FROM orc.subscription s "
                  "JOIN orc.contract c ON c.id = s.contract_id WHERE s.id = %s", (sub_id,)).fetchone()
    if s is None:
        raise not_found("Bağlantı")
    probes = c.execute("SELECT at, ok, latency_ms, error_class, message FROM orc.probe WHERE subscription_id = %s "
                       "ORDER BY at DESC LIMIT 30", (sub_id,)).fetchall()
    drift: list[dict[str, Any]] = []
    if s["applied_spec"] and s["status"] in ("active", "broken"):
        sub = requests.spec_to_sub(s["applied_spec"], s["version"])
        contract = catalog.contract_model(catalog.get_contract(c, s["contract_id"]))
        prod = c.execute(catalog.INSTANCE_SQL + " WHERE i.id = %s", (s["producer_instance"],)).fetchone()
        drift = [{"code": d.code, "message": d.message, "severity": d.severity}
                 for d in insights.drift(c, s, sub, contract, prod)]
    return {"health": s["health"], "detail": s["health_detail"], "probes": probes, "drift": drift,
            "credential_rotated_at": s["credential_rotated_at"]}


@router.post("/onboarding/analyze")
def onboarding_analyze(body: schemas.OnboardingIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return onboarding.analyze(ctx.conn, body.model_dump(), ctx.settings.public_url)


@router.post("/onboarding", status_code=201)
def onboarding_save(body: schemas.OnboardingIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    answers = body.model_dump()
    report = onboarding.analyze(ctx.conn, answers, ctx.settings.public_url)
    return {"id": onboarding.save(ctx.conn, ctx.actor, answers, report), "report": report}


@router.get("/onboarding")
def onboarding_list(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": onboarding.list_saved(ctx.conn)}


@router.get("/onboarding/{oid}")
def onboarding_get(oid: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return onboarding.get_saved(ctx.conn, oid)
