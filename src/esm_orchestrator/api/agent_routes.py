"""Ajan API'si (/agent/v1). Kimlik: kayıtta bir kez verilen taşıyıcı belirteç. Ajan çeker; orkestratör ajana bağlanmaz.

Ajan yalnız şema meta verisi (katalog), iş sonucu (SCRAM doğrulayıcısı, sayılar) ve sağlık ölçümü gönderir; iş verisi ve
sır göndermez (CLAUDE.md kural 4 ve 8).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from ..core import signing
from ..services import agents, catalog, dispatch
from ..services.errors import ServiceError
from .deps import get_conn

router = APIRouter(prefix="/agent/v1")


class AgentCtx:
    def __init__(self, conn: Any, agent: dict[str, Any]) -> None:
        self.conn, self.agent = conn, agent

    @property
    def actor(self) -> str:
        return f"ajan:{self.agent['app']}-{self.agent['env']}"


def agent_auth(request: Request, conn: Any = Depends(get_conn)) -> AgentCtx:
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else None
    agent = agents.authenticate(conn, token)
    if agent is None:
        raise ServiceError(401, "agent_unauthenticated", "Ajan belirteci geçersiz ya da iptal edilmiş.")
    if agents.expired(agent):
        raise ServiceError(401, "agent_token_expired",
                           "Ajan belirtecinin süresi doldu (ajan zamanında yenileyemedi). Panelden ajanı yeniden kaydedin.")
    return AgentCtx(conn, agent)


def _key(request: Request) -> Any:
    key = request.app.state.signing_key
    if key is None:
        raise ServiceError(503, "no_signing_key", "Orkestratörde imza anahtarı tanımlı değil (ORC_SIGNING_KEY_FILE).")
    return key


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HelloIn(Strict):
    version: str = Field(max_length=40)
    capabilities: dict[str, Any] = Field(default_factory=dict)


class ErrorIn(Strict):
    code: str = Field(max_length=40)
    message: str = Field(default="", max_length=2000)


class ResultIn(Strict):
    ok: bool
    result: dict[str, Any] | None = None
    error: ErrorIn | None = None


class CatalogIn(Strict):
    snapshot: dict[str, Any]


@router.get("/public-key")
def public_key(request: Request) -> dict[str, Any]:
    key = _key(request)
    return {"public_key": signing.public_pem(key).decode("ascii"), "fingerprint": signing.key_fingerprint(key)}


@router.post("/hello")
def hello(body: HelloIn, request: Request, ctx: AgentCtx = Depends(agent_auth)) -> dict[str, Any]:
    agents.hello(ctx.conn, ctx.agent, body.version, body.capabilities)
    started = dispatch.resume_for_instance(ctx.conn, ctx.agent["instance_id"], ctx.actor)
    key = request.app.state.signing_key
    return {"agent_id": str(ctx.agent["id"]), "app": ctx.agent["app"], "env": ctx.agent["env"],
            "adapter": ctx.agent["adapter"], "started_requests": started,
            "key_fingerprint": signing.key_fingerprint(key) if key is not None else None,
            "token": agents.token_status(ctx.agent), "trust": _trust(request, ctx)}


def _trust(request: Request, ctx: AgentCtx) -> dict[str, Any] | None:
    """Güven bildirimi (ADR-0013): mevcut anahtarla imzalı; hangi anahtarlara güvenileceği ve hangilerinin emekli olduğu."""
    key, nxt = request.app.state.signing_key, request.app.state.signing_next
    if key is None:
        return None
    return signing.trust_statement(key, agent_id=str(ctx.agent["id"]), app=ctx.agent["app"], env=ctx.agent["env"],
                                   keys=[key] + ([nxt] if nxt is not None else []),
                                   retired=list(request.app.state.signing_retired))


@router.post("/token/rotate")
def rotate_token(ctx: AgentCtx = Depends(agent_auth)) -> dict[str, Any]:
    """Ajan belirtecini kendisi yeniler (ADR-0012). Yeni belirteç ajan onu ilk kullandığında geçerli olur."""
    return agents.issue_next_token(ctx.conn, ctx.agent)


@router.get("/jobs")
def jobs(request: Request, ctx: AgentCtx = Depends(agent_auth)) -> dict[str, Any]:
    agents.touch(ctx.conn, ctx.agent)
    return {"jobs": dispatch.jobs_for(ctx.conn, ctx.agent, _key(request))}


@router.post("/jobs/{job_id}/result")
def job_result(job_id: str, body: ResultIn, ctx: AgentCtx = Depends(agent_auth)) -> dict[str, Any]:
    return dispatch.report(ctx.conn, ctx.agent, job_id, body.ok, body.result,
                           body.error.model_dump() if body.error else None)


@router.post("/catalog")
def post_catalog(body: CatalogIn, ctx: AgentCtx = Depends(agent_auth)) -> dict[str, Any]:
    agents.touch(ctx.conn, ctx.agent)
    return catalog.ingest_snapshot(ctx.conn, ctx.actor, ctx.agent["instance_id"], body.snapshot)
