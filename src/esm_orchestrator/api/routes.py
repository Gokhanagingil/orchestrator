"""API uç noktaları. Her yazan uç: oturum + CSRF + köken + yetki + denetim izi (servis katmanında)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from .. import __version__, audit
from ..core import approvals
from ..security import ratelimit, sessions
from ..services import agents, catalog, classes, dispatch, export, governance, identity, migration, readiness, requests, usage
from ..services.errors import ServiceError, forbidden, not_found
from . import schemas
from .deps import Ctx, auth, check_origin, client_ip, get_conn, settings

router = APIRouter(prefix="/api")


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


# ---------------------------------------------------------------------------------------------------- sağlık

@router.get("/health")
def health(conn: Any = Depends(get_conn)) -> dict[str, Any]:
    conn.execute("SELECT 1")
    return {"status": "ok", "version": __version__}


# ---------------------------------------------------------------------------------------------------- oturum

def _session_view(ctx_conn: Any, username: str, token: str, s: Any) -> dict[str, Any]:
    me = identity.profile(ctx_conn, username)
    out = {"user": me, "csrf": sessions.csrf_for(token), "mode": s.mode,
           "idle_minutes": s.session_idle_minutes, "version": __version__}
    if "admin" in me["roles"] or "security_approver" in me["roles"]:
        out["warnings"] = identity.warnings(ctx_conn, s.allow_demo, s.notify_interval_seconds)
    return out


@router.post("/session")
def login(body: schemas.LoginIn, request: Request, response: Response, conn: Any = Depends(get_conn)) -> Any:
    s = settings(request)
    check_origin(request, s)
    ip = client_ip(request)
    wait = ratelimit.hit(conn, "login", ratelimit.client_key(ip), limit=s.login_attempts_per_ip,
                         window_seconds=s.login_window_seconds)
    if wait is not None:
        return _too_many(wait, "Çok fazla giriş denemesi. Birkaç dakika sonra yeniden deneyin.")
    result = identity.login(conn, body.username, body.password, client_ip=ip, allow_demo=s.allow_demo,
                            threshold=s.lockout_threshold, lockout_minutes=s.lockout_minutes)
    if not result.ok:
        message = ("Demo hesapları bu kurulumda kapalı." if result.reason == "demo_disabled"
                   else "Kullanıcı adı ya da parola hatalı (çok sayıda hatalı denemede hesap bir süre kilitlenir).")
        return JSONResponse(status_code=401, content=error_body("login_failed", message))
    old = request.cookies.get(s.cookie_name)
    if old:
        sessions.destroy(conn, old)
    user = result.user
    if user is None:                                    # python -O'da da denetlenir
        return JSONResponse(status_code=401, content=error_body("login_failed", "Giriş başarısız."))
    token = sessions.create(conn, user["username"], user["session_version"], max_hours=s.session_max_hours,
                            client_ip=ip, user_agent=request.headers.get("user-agent", ""))
    _set_cookie(response, s, token)
    return _session_view(conn, user["username"], token, s)


def _too_many(wait: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=429, content=error_body("rate_limited", message), headers={"Retry-After": str(wait)})


def _set_cookie(response: Response, s: Any, token: str) -> None:
    response.set_cookie(s.cookie_name, token, max_age=s.session_max_hours * 3600, path="/", secure=s.secure_cookies,
                        httponly=True, samesite="strict")


@router.get("/session")
def session_info(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return _session_view(ctx.conn, ctx.username, ctx.token, ctx.settings)


@router.delete("/session")
def logout(response: Response, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    sessions.destroy(ctx.conn, ctx.token)
    audit.record(ctx.conn, ctx.username, "logout", "user", ctx.username, "Çıkış")
    response.delete_cookie(ctx.settings.cookie_name, path="/", secure=ctx.settings.secure_cookies, httponly=True,
                           samesite="strict")
    return {"ok": True}


@router.post("/session/password")
def change_password(body: schemas.PasswordIn, request: Request, response: Response, ctx: Ctx = Depends(auth)) -> Any:
    # Ele geçirilmiş oturumla şu anki parolanın denenmesine karşı: kullanıcı başına, bütün örneklerde ortak sınır.
    s = ctx.settings
    wait = ratelimit.hit(ctx.conn, "password_change", ctx.username, limit=s.lockout_threshold,
                         window_seconds=s.lockout_minutes * 60)
    if wait is not None:
        return _too_many(wait, "Çok fazla parola değiştirme denemesi. Biraz sonra yeniden deneyin.")
    try:
        identity.set_password(ctx.conn, ctx.username, ctx.username, body.new, current=body.current)
    except ServiceError as exc:
        if exc.code != "wrong_password":
            raise
        # Hata yanıtı döndürülür, istisna değil: işlem kaydedilsin ki deneme sayılsın ve iz kalsın.
        audit.record(ctx.conn, ctx.username, "password_change_failed", "user", ctx.username,
                     "Parola değiştirme: şu anki parola hatalı", {"ip": ctx.ip})
        return JSONResponse(status_code=exc.status, content=error_body(exc.code, exc.message))
    # Parola değişince bütün oturumlar düşer; bu tarayıcıya yeni oturum açılır (oturum sabitlemeye karşı yeni belirteç).
    user = ctx.conn.execute("SELECT session_version FROM orc.user_account WHERE username = %s", (ctx.username,)).fetchone()
    sessions.destroy_all(ctx.conn, ctx.username)
    token = sessions.create(ctx.conn, ctx.username, user["session_version"], max_hours=ctx.settings.session_max_hours,
                            client_ip=ctx.ip, user_agent=request.headers.get("user-agent", ""))
    _set_cookie(response, ctx.settings, token)
    return _session_view(ctx.conn, ctx.username, token, ctx.settings)


# ---------------------------------------------------------------------------------------------------- kullanıcılar

@router.get("/users")
def users(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin", "auditor")
    return {"items": identity.list_users(ctx.conn), "roles": identity.ROLE_LABELS}


@router.get("/readiness")
def readiness_report(request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Canlıya hazırlık: dört gözün bugünkü kişilerle işletilebilirliği ve hesap uyarıları (yalnız okur)."""
    ctx.require("admin", "security_approver", "auditor")
    from ..security import passwords
    s, st = settings(request), request.app.state
    return readiness.report(ctx.conn, s.allow_demo, s=s, signing_key=st.signing_key, signing_retired=st.signing_retired,
                            channels=st.channels, breached=passwords.breached_list_active())


@router.post("/users", status_code=201)
def create_user(body: schemas.UserIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    password = identity.create_user(ctx.conn, ctx.username, username=body.username, display_name=body.display_name,
                                    email=body.email, roles=body.roles, owns=body.owns)
    return {"username": body.username, "one_time_password": password,
            "note": "Bu parola yalnız bir kez gösterilir; kullanıcı ilk girişte değiştirir."}


@router.patch("/users/{username}")
def update_user(username: str, body: schemas.UserPatch, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    identity.update_user(ctx.conn, ctx.username, username, display_name=body.display_name, roles=body.roles,
                         owns=body.owns, disabled=body.disabled, email=body.email)
    return {"ok": True}


@router.post("/users/{username}/reset-password")
def reset_password(username: str, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    if username == ctx.username:
        raise forbidden("Kendi parolanızı Hesabım ekranından değiştirin.")
    return {"one_time_password": identity.reset_password(ctx.conn, ctx.username, username),
            "note": "Bu parola yalnız bir kez gösterilir; kullanıcının açık oturumları kapandı."}


# ---------------------------------------------------------------------------------------------------- katalog

@router.get("/environments")
def environments(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": catalog.list_environments(ctx.conn)}


@router.get("/apps")
def apps(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": catalog.list_apps(ctx.conn)}


@router.post("/apps", status_code=201)
def create_app(body: schemas.AppIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    catalog.save_app(ctx.conn, ctx.username, create=True, **body.model_dump())
    return {"key": body.key}


@router.get("/apps/{key}")
def app_detail(key: str, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    app = catalog.get_app(ctx.conn, key)
    return {"app": app, "instances": catalog.list_instances(ctx.conn, key),
            "contracts": [_contract_summary(c) for c in catalog.list_contracts(ctx.conn, app=key)]}


@router.put("/apps/{key}")
def update_app(key: str, body: schemas.AppPatch, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    if "admin" not in ctx.actor.roles and key not in ctx.actor.owns:
        raise forbidden("Uygulamayı platform yöneticisi ya da sahibi düzenler.")
    catalog.save_app(ctx.conn, ctx.username, key=key, create=False, **body.model_dump())
    return {"ok": True}


@router.put("/apps/{key}/instances/{env}")
def save_instance(key: str, env: str, body: schemas.InstanceIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    if "admin" not in ctx.actor.roles and key not in ctx.actor.owns:
        raise forbidden("Veritabanı bilgisini platform yöneticisi ya da uygulama sahibi girer.")
    return {"id": catalog.save_instance(ctx.conn, ctx.username, app=key, env=env, **body.model_dump())}


def _contract_summary(row: dict[str, Any]) -> dict[str, Any]:
    objs = row["content"].get("objects", [])
    classes: dict[str, int] = {}
    for o in objs:
        for c in o["columns"]:
            classes[c["classification"]] = classes.get(c["classification"], 0) + 1
    return {"id": row["id"], "app": row["app"], "env": row["env"], "schema": row["schema_name"], "version": row["version"],
            "status": row["status"], "objects": len(objs), "columns": sum(len(o["columns"]) for o in objs),
            "classes": classes, "last_seen_at": row["last_seen_at"],
            "deprecation_date": row["deprecation_date"] if row["status"] == "deprecated" else None}


@router.get("/contracts")
def contracts(app: str | None = None, env: str | None = None, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": [_contract_summary(c) for c in catalog.list_contracts(ctx.conn, app, env)]}


@router.get("/contracts/{contract_id}")
def contract_detail(contract_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    row = catalog.get_contract(ctx.conn, contract_id)
    changes = ctx.conn.execute("SELECT detected_at, kind, object_name, column_name, old_value, new_value, breaking "
                               "FROM orc.contract_change WHERE contract_id = %s ORDER BY id DESC LIMIT 200",
                               (contract_id,)).fetchall()
    return {**_contract_summary(row), "description": row["description"], "content": row["content"], "changes": changes,
            "can_classify": row["app"] in ctx.actor.owns or "security_approver" in ctx.actor.roles,
            "class_changes": classes.for_contract(ctx.conn, ctx.actor, contract_id)}


@router.put("/contracts/{contract_id}/columns/{obj}/{column}/classification")
def set_classification(contract_id: int, obj: str, column: str, body: schemas.ClassificationIn,
                       ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Sıkılaştırma hemen uygulanır; kişisel/kısıtlı sınıftan düşürme güvenlik onayı bekler (ADR-0022)."""
    return catalog.set_classification(ctx.conn, ctx.actor, contract_id, obj, column, body.classification, body.note)


@router.post("/class-changes/{change_id}/decision")
def decide_class_change(change_id: int, body: schemas.SettingDecisionIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return classes.decide(ctx.conn, ctx.actor, change_id, body.verdict, body.note, is_demo=bool(ctx.user.get("is_demo")))


@router.post("/class-changes/{change_id}/withdraw")
def withdraw_class_change(change_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return classes.withdraw(ctx.conn, ctx.actor, change_id)


@router.get("/contracts/{contract_id}/migration")
def contract_migration(contract_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Sürüm geçişi: yeni sürüm, farklar, kapanış tarihi ve eski sürümde kalan bağlantılar (salt okunur; ADR-0018)."""
    return migration.overview(ctx.conn, ctx.actor, contract_id)


@router.put("/contracts/{contract_id}/deprecation")
def set_deprecation(contract_id: int, body: schemas.DeprecationIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return migration.set_deadline(ctx.conn, ctx.actor, contract_id, body.until, body.note)


@router.get("/subscriptions")
def subscriptions(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    rows = ctx.conn.execute(
        "SELECT s.id, s.status, s.health, s.created_at, s.updated_at, s.spec->>'consumer' AS consumer, "
        "s.spec->>'producer' AS producer, s.spec->>'env' AS env, s.spec->>'schema' AS schema_name, "
        "(SELECT count(*) FROM jsonb_each(s.spec->'selection')) AS objects FROM orc.subscription s ORDER BY s.id").fetchall()
    return {"items": rows}


@router.get("/subscriptions/{sub_id}")
def subscription_detail(sub_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    row = ctx.conn.execute("SELECT * FROM orc.subscription WHERE id = %s", (sub_id,)).fetchone()
    if row is None:
        raise not_found("Bağlantı")
    history = ctx.conn.execute("SELECT id, kind, status, requested_by, created_at FROM orc.change_request "
                               "WHERE subscription_id = %s ORDER BY id DESC", (sub_id,)).fetchall()
    return {**row, "requests": history, "migration": migration.brief(ctx.conn, row), "usage": usage.brief(ctx.conn, row)}


@router.get("/subscriptions/{sub_id}/migration")
def subscription_migration(sub_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Tek bağlantının yeni sürüme geçişi: sütun eşlemesi, notlar ve sihirbaz taslağı. Hiçbir şey yazmaz."""
    return migration.for_subscription(ctx.conn, sub_id)


# ---------------------------------------------------------------------------------------------------- talepler

def _draft(ctx: Ctx, body: schemas.RequestIn) -> requests.Draft:
    return requests.prepare(ctx.conn, ctx.actor, body.kind, spec=body.spec.as_spec() if body.spec else None,
                            subscription_id=body.subscription_id, emergency=body.emergency)


@router.post("/requests/preview")
def preview_request(body: schemas.RequestIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Gönderilmeden önce: doğrulama, sade özet, plan adımları, SQL önizlemesi ve gerekecek onaylar."""
    return _draft(ctx, body).view()


@router.post("/requests", status_code=201)
def create_request(body: schemas.RequestIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    draft = _draft(ctx, body)
    rid = requests.submit(ctx.conn, ctx.actor, draft, justification=body.justification, external_ref=body.external_ref)
    return {"id": rid, "code": f"T-{rid}"}


@router.get("/requests")
def list_requests(status: str | None = Query(default=None, max_length=20), mine: bool = False,
                  ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": requests.list_requests(ctx.conn, ctx.actor, status=status, mine=mine)}


@router.get("/requests/{rid}")
def request_detail(rid: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return requests.get(ctx.conn, ctx.actor, rid)


@router.post("/requests/{rid}/decision")
def decide(rid: int, body: schemas.DecisionIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return requests.decide(ctx.conn, ctx.actor, rid, body.verdict, body.comment)


@router.post("/requests/{rid}/cancel")
def cancel(rid: int, body: schemas.CancelIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    requests.cancel(ctx.conn, ctx.actor, rid, body.reason)
    return {"ok": True}


@router.post("/requests/{rid}/retry")
def retry(rid: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    dispatch.retry(ctx.conn, ctx.actor, rid)
    return {"ok": True}


@router.post("/requests/{rid}/apply")
def apply_now(rid: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """Onaylı ama ajan beklediği için başlamamış talebi yeniden dener."""
    row = requests.get(ctx.conn, ctx.actor, rid)
    if row["requested_by"] != ctx.username and "admin" not in ctx.actor.roles:
        raise forbidden()
    return {"state": dispatch.start(ctx.conn, rid, ctx.username)}


# ---------------------------------------------------------------------------------------------------- ajanlar

@router.get("/agents")
def list_agents(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": agents.list_agents(ctx.conn), "mtls": governance.current(ctx.conn, "agent_mtls")}


@router.post("/apps/{key}/instances/{env}/agent", status_code=201)
def register_agent(key: str, env: str, request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    out = agents.register(ctx.conn, ctx.actor, key, env)
    signing_key = request.app.state.signing_key
    if signing_key is not None:
        from ..core import signing
        out["orchestrator_public_key"] = signing.public_pem(signing_key).decode("ascii")
        out["key_fingerprint"] = signing.key_fingerprint(signing_key)
    out["note"] = "Belirteç yalnız bir kez gösterilir; ajan sunucusunda 0600 izinli dosyaya yazın."
    return out


@router.get("/signing-keys")
def signing_keys(request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    """İmza anahtarı ve yenilemenin ilerleyişi (ADR-0013). Yalnız açık anahtar parmak izleri; gizli anahtar hiç dönmez."""
    from ..core import signing
    st = request.app.state
    fp = (lambda k: signing.key_fingerprint(k) if k is not None else None)  # noqa: E731
    if st.signing_key is None:
        return {"configured": False}
    return {"configured": True, **agents.key_rollout(ctx.conn, fp(st.signing_key), fp(st.signing_next), st.signing_retired)}


@router.delete("/agents/{agent_id}")
def revoke_agent(agent_id: str, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    agents.revoke(ctx.conn, ctx.actor, agent_id)
    return {"ok": True}


@router.get("/inbox")
def inbox(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"items": requests.inbox(ctx.conn, ctx.actor), "settings": governance.pending_for(ctx.conn, ctx.actor),
            "classes": classes.pending_for(ctx.conn, ctx.actor)}


@router.get("/policy")
def get_policy(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    p = requests.policy(ctx.conn)
    return {"policy": p, "labels": approvals.POLICY_LABELS}


# ---------------------------------------------------------------------------------------------------- ayarlar (dört göz)

@router.get("/settings")
def settings_overview(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return governance.overview(ctx.conn, ctx.actor)


@router.post("/settings/{key}/changes", status_code=201)
def propose_setting(key: str, body: schemas.SettingChangeIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return governance.propose(ctx.conn, ctx.actor, key, body.value, body.reason)


@router.post("/settings/changes/{change_id}/decision")
def decide_setting(change_id: int, body: schemas.SettingDecisionIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return governance.decide(ctx.conn, ctx.actor, change_id, body.verdict, body.note, is_demo=bool(ctx.user.get("is_demo")))


@router.post("/settings/changes/{change_id}/withdraw")
def withdraw_setting(change_id: int, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return governance.withdraw(ctx.conn, ctx.actor, change_id)


# ---------------------------------------------------------------------------------------------------- denetim izi

AUDIT_ROLES = ("admin", "auditor", "security_approver")


@router.get("/audit")
def audit_list(object_type: str | None = Query(default=None, max_length=30),
               object_id: str | None = Query(default=None, max_length=60),
               actor: str | None = Query(default=None, max_length=64), before: int | None = None,
               limit: int = Query(default=100, ge=1, le=500), ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require(*AUDIT_ROLES)
    rows = ctx.conn.execute(
        "SELECT id, at, actor, action, object_type, object_id, summary, detail FROM orc.audit_event "
        "WHERE (%(ot)s::text IS NULL OR object_type = %(ot)s) AND (%(oi)s::text IS NULL OR object_id = %(oi)s) "
        "AND (%(actor)s::text IS NULL OR actor = %(actor)s) AND (%(before)s::bigint IS NULL OR id < %(before)s) "
        "ORDER BY id DESC LIMIT %(limit)s",
        {"ot": object_type or None, "oi": object_id or None, "actor": actor or None, "before": before or None,
         "limit": limit}).fetchall()
    for r in rows:
        r["action_label"] = audit.ACTION_LABELS.get(r["action"], r["action"])
    return {"items": rows}


@router.get("/audit/verify")
def audit_verify(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require(*AUDIT_ROLES)
    return audit.verify(ctx.conn)


@router.post("/export/{report}")
def export_report(report: str, body: schemas.ExportIn, ctx: Ctx = Depends(auth)) -> Response:
    """CSV dışa aktarımı (ADR-0017). POST: dışa aktarma denetim izine yazılır, CSRF ister."""
    ctx.require(*AUDIT_ROLES)
    name, content, rows = export.build(ctx.conn, ctx.username, report, start=body.start, end=body.end)
    return Response(content, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store",
        "X-ESM-Rows": str(rows), "X-ESM-Truncated": "1" if rows >= export.MAX_ROWS else "0"})

