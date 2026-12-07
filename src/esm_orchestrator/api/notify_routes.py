"""Bildirim uçları (ADR-0014): kişinin panel kutusu ve tercihi; yöneticinin kanal durumu ve deneme bildirimi."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from ..services import notify
from . import schemas
from .deps import Ctx, auth

router = APIRouter(prefix="/api")


@router.get("/notifications")
def notifications(ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return notify.list_for(ctx.conn, ctx.username)


@router.post("/notifications/read")
def notifications_read(body: schemas.NotificationsReadIn, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return {"read": notify.mark_read(ctx.conn, ctx.actor, body.ids), "unread": notify.unread(ctx.conn, ctx.username)}


@router.get("/me/notifications")
def my_prefs(request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    return notify.prefs(ctx.conn, ctx.username, request.app.state.channels)


@router.put("/me/notifications")
def set_my_prefs(body: schemas.NotificationPrefsIn, request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    notify.set_prefs(ctx.conn, ctx.actor, body.email_enabled)
    return notify.prefs(ctx.conn, ctx.username, request.app.state.channels)


@router.get("/notify/status")
def channel_status(request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    return notify.status(ctx.conn, request.app.state.channels, ctx.settings.notify_interval_seconds)


@router.post("/notify/test")
def channel_test(request: Request, ctx: Ctx = Depends(auth)) -> dict[str, Any]:
    ctx.require("admin")
    return {"result": notify.send_test(ctx.conn, ctx.actor, request.app.state.channels, ctx.settings.public_url)}
