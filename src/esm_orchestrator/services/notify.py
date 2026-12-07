"""Bildirimler (ADR-0014). Bildirim bir türetmedir: kaynak her zaman onay kutusu, ayar önerileri ve öneri motorudur.

- ``refresh`` kimin neyi beklediğini hesaplar, yeni konular için panel bildirimi ve giden kutusu kaydı üretir, kapanan
  konuların bildirimini kendiliğinden kapatır. Aynı konu için ikinci bildirim üretilmez (``dedupe_key``).
- ``deliver`` giden kutusunu gönderir: satırı kısa bir süre için kiralar (``SKIP LOCKED``; birden çok sunucu aynı iletiyi
  göndermez), ağ işlemini işlem dışında yapar, başarısızlıkta artan beklemeyle yeniden dener, sonunda "ölü" sayar.
- Bildirim yalnız tür, önem, kısa başlık (talep numarası, uygulama ve ortam adı) ve panel bağlantısı taşır. Talep gerekçesi,
  sütun adı, öneri metni, sır ve iş verisi taşımaz: ayrıntı oturum açınca panelde görünür.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import audit
from ..core import plan as plan_mod
from ..core.approvals import Actor
from ..security import ratelimit
from . import agents, catalog, classes, governance, identity, insights, requests
from .channels import ChannelError, Channels, Message
from .errors import forbidden, invalid

log = logging.getLogger("esm.notify")
LOCK_KEY = 0x45534D4F52430004            # aynı anda tek türetme (birden çok sunucu); 1 göç, 2 denetim izi, 3 öneri
MAX_ATTEMPTS = 8                         # ~1 dk, 2, 4 … 64 dk: yaklaşık iki saat sonra ölü
LEASE = timedelta(minutes=5)
SUGGESTION_KINDS = ("failed_request", "agent_token")   # kritik olmasa da bildirilen öneriler
WARNING_KINDS = ("contract_migration",)                 # uyarı düzeyinden itibaren bildirilenler (kapanış yaklaşıyor)
KIND_LABELS = {"approval": "Onay bekleyen talep", "setting": "Ayar değişikliği", "suggestion": "Öneri",
               "key": "İmza anahtarı", "test": "Deneme", "classification": "Veri sınıfı düşürme"}
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


@dataclass(frozen=True)
class Item:
    kind: str
    severity: str
    title: str
    link: str
    key: str


def _clean(text: str) -> str:
    return _CTRL.sub(" ", text).strip()[:200]


def _actors(conn: Any) -> list[Actor]:
    return [identity.actor(conn, r["username"]) for r in conn.execute(
        "SELECT username FROM orc.user_account WHERE NOT disabled ORDER BY username").fetchall()]


def derive(conn: Any, keys: tuple[str, str | None, tuple[str, ...]] | None = None
           ) -> tuple[dict[str, dict[str, Item]], dict[str, Item]]:
    """(kişi → konu → bildirim, kanal konusu → bildirim). Kişiye: kararını bekleyen talep ve ayar önerisi; yöneticilere ve
    uygulama sahiplerine: kritik öneri, başarısız talep, ajan belirteci; yöneticilere: imza anahtarı yenilemesinde
    sıradaki adımın zamanı (``keys``: mevcut, sıradaki, emekli parmak izleri). Kanala (webhook): hepsinin kişisiz biçimi."""
    apps = catalog.app_names(conn)
    envs = {r["key"]: r["name"] for r in conn.execute("SELECT key, name FROM orc.environment")}
    actors = _actors(conn)
    people: dict[str, dict[str, Item]] = {a.username: {} for a in actors}
    team: dict[str, Item] = {}

    def where(r: dict[str, Any]) -> str:
        return (f"{apps.get(r['consumer'], r['consumer'])} ← {apps.get(r['producer'], r['producer'])} · "
                f"{envs.get(r['env'], r['env'])}")

    for r in conn.execute("SELECT r.id, r.kind, r.spec->>'consumer' AS consumer, r.spec->>'producer' AS producer, "
                          "r.spec->>'env' AS env, (r.facts->>'production')::boolean AS production "
                          "FROM orc.change_request r WHERE r.status = 'pending' ORDER BY r.id").fetchall():
        sev = "warning" if r["production"] else "info"
        label = plan_mod.KIND_LABELS.get(r["kind"], r["kind"])
        team[f"approval:{r['id']}"] = Item("approval", sev, _clean(f"Onay bekleyen talep T-{r['id']}: {label} · {where(r)}"),
                                           f"#/talep/{r['id']}", f"approval:{r['id']}")
    for c in conn.execute("SELECT id, key, relaxes FROM orc.setting_change WHERE status = 'pending' ORDER BY id"):
        label = governance.SPECS[c["key"]].label
        team[f"setting:{c['id']}"] = Item("setting", "warning" if c["relaxes"] else "info",
                                          _clean(f"Onay bekleyen ayar değişikliği: {label}"
                                                 + (" (gevşetme)" if c["relaxes"] else "")),
                                          "#/onay", f"setting:{c['id']}")
    # Sınıf düşürme (ADR-0022): başlıkta sütun adı yok (bildirim ayrıntı taşımaz); uygulama ve ortam yeter.
    for c in conn.execute("SELECT cc.id, i.app, i.env FROM orc.class_change cc JOIN orc.contract k ON k.id = cc.contract_id "
                          "JOIN orc.app_instance i ON i.id = k.instance_id WHERE cc.status = 'pending' ORDER BY cc.id"):
        team[f"classification:{c['id']}"] = Item(
            "classification", "warning", _clean(f"Onay bekleyen veri sınıfı düşürmesi: {apps.get(c['app'], c['app'])} · "
                                                f"{envs.get(c['env'], c['env'])}"), "#/onay", f"classification:{c['id']}")
    for a in actors:
        mine = people[a.username]
        for c in classes.pending_for(conn, a):
            t = team.get(f"classification:{c['id']}")
            if t:
                mine[t.key] = Item(t.kind, t.severity, t.title.replace("Onay bekleyen", "Kararınızı bekleyen", 1),
                                   t.link, t.key)
        for r in requests.inbox(conn, a):
            t = team.get(f"approval:{r['id']}")
            if t:
                mine[t.key] = Item(t.kind, t.severity, t.title.replace("Onay bekleyen talep", "Kararınızı bekleyen talep", 1),
                                   t.link, t.key)
        for c in governance.pending_for(conn, a):
            t = team.get(f"setting:{c['id']}")
            if t:
                mine[t.key] = Item(t.kind, t.severity, t.title.replace("Onay bekleyen", "Kararınızı bekleyen", 1),
                                   t.link, t.key)
    for s in conn.execute("SELECT id, kind, severity, app, action FROM orc.suggestion WHERE status = 'open' AND "
                          "(severity = 'critical' OR kind = ANY(%s) OR (severity = 'warning' AND kind = ANY(%s))) ORDER BY id",
                          (list(SUGGESTION_KINDS), list(WARNING_KINDS))).fetchall():
        scope = apps.get(s["app"], s["app"]) if s["app"] else "Platform"
        label = insights.KIND_LABELS.get(s["kind"], s["kind"])
        rid = (s["action"] or {}).get("request_id")
        link = f"#/talep/{int(rid)}" if isinstance(rid, int) else "#/oneriler"
        item = Item("suggestion", s["severity"],
                    _clean(("Kritik öneri" if s["severity"] == "critical" else "Öneri") + f": {label} · {scope}"),
                    link, f"suggestion:{s['id']}")
        team[item.key] = item
        for a in actors:
            if "admin" in a.roles or (s["app"] and s["app"] in a.owns):
                people[a.username][item.key] = item
    for item in _key_items(conn, keys):
        team[item.key] = item
        for a in actors:
            if "admin" in a.roles:
                people[a.username][item.key] = item
    return people, team


def _key_items(conn: Any, keys: tuple[str, str | None, tuple[str, ...]] | None) -> list[Item]:
    """İmza anahtarı yenilemesi (ADR-0013) yöneticinin elle ilerlettiği bir süreçtir: bekleme bitince haber verilir."""
    if not keys or (keys[1] is None and not keys[2]):
        return []
    r = agents.key_rollout(conn, keys[0], keys[1], keys[2])
    if not r["ready"]:
        return []
    if r["stage"] == "announcing":
        return [Item("key", "info", "İmza anahtarı: bütün bağlı ajanlar sıradaki anahtarı aldı; anahtar değiştirilebilir",
                     "#/yonetim", f"key:announce:{keys[0]}:{keys[1]}")]
    return [Item("key", "info", "İmza anahtarı: ajanlar eski anahtarı bıraktı; eski anahtar dosyası silinebilir",
                 "#/yonetim", f"key:retire:{keys[0]}:{','.join(sorted(keys[2]))}"[:100])]


def refresh(conn: Any, *, email: bool, webhook: bool,
            keys: tuple[str, str | None, tuple[str, ...]] | None = None) -> dict[str, int]:
    """Bildirimleri günceller. ``email``/``webhook``: kanal ayarlı mı (ayarsız kanala giden kutusu kaydı açılmaz)."""
    if not conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY,)).fetchone()["ok"]:
        return {"skipped": 1}
    people, team = derive(conn, keys)
    created = resolved = queued = 0
    for row in conn.execute("SELECT id, username, dedupe_key FROM orc.notification WHERE resolved_at IS NULL "
                            "AND kind <> 'test'").fetchall():
        if row["dedupe_key"] not in people.get(row["username"], {}):
            conn.execute("UPDATE orc.notification SET resolved_at = now() WHERE id = %s", (row["id"],))
            resolved += 1
    prefs = {r["username"]: r for r in conn.execute(
        "SELECT username, email, notify_email FROM orc.user_account WHERE NOT disabled").fetchall()}
    for username, items in people.items():
        for it in items.values():
            new = conn.execute(
                "INSERT INTO orc.notification (username, kind, severity, title, link, dedupe_key) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (username, dedupe_key) DO UPDATE "
                "SET resolved_at = NULL, read_at = NULL, title = EXCLUDED.title, severity = EXCLUDED.severity "
                "WHERE orc.notification.resolved_at IS NOT NULL RETURNING id, (xmax = 0) AS inserted",
                (username, it.kind, it.severity, it.title, it.link, it.key)).fetchone()
            if new is None:
                continue                                   # zaten açık
            created += 1
            p = prefs.get(username) or {}
            if new["inserted"] and email and p.get("email") and p.get("notify_email"):
                # Yeniden açılan konu panelde yeniden görünür ama ikinci e-posta gitmez.
                queued += _enqueue(conn, "email", it, new["id"])
    if webhook:
        for it in team.values():
            queued += _enqueue(conn, "webhook", it, None)
    # Konusu kapanan bekleyen iletiler gönderilmez (karar verildikten sonra "kararınızı bekliyor" iletisi gitmesin).
    conn.execute("UPDATE orc.notification_outbox o SET status = 'skipped', last_error = 'Konu kapandı' "
                 "FROM orc.notification n WHERE o.status = 'pending' AND o.channel = 'email' AND n.id = o.notification_id "
                 "AND n.resolved_at IS NOT NULL")
    conn.execute("UPDATE orc.notification_outbox SET status = 'skipped', last_error = 'Konu kapandı' "
                 "WHERE status = 'pending' AND channel = 'webhook' AND kind <> 'test' AND NOT (dedupe_key = ANY(%s))",
                 (list(team),))
    # Saklama: kapanan ya da okunan bildirim 90 gün, gönderilen ileti 30 gün (denetim izi ayrıdır, oradan silinmez).
    conn.execute("DELETE FROM orc.notification WHERE coalesce(resolved_at, read_at) < now() - interval '90 days'")
    conn.execute("DELETE FROM orc.notification_outbox WHERE status <> 'pending' AND created_at < now() - interval '30 days'")
    return {"created": created, "resolved": resolved, "queued": queued}


_ENQUEUE = {
    "email": "INSERT INTO orc.notification_outbox (channel, notification_id, kind, severity, title, link, dedupe_key) "
             "VALUES ('email', %s, %s, %s, %s, %s, %s) ON CONFLICT (notification_id) WHERE channel = 'email' DO NOTHING "
             "RETURNING id",
    "webhook": "INSERT INTO orc.notification_outbox (channel, notification_id, kind, severity, title, link, dedupe_key) "
               "VALUES ('webhook', %s, %s, %s, %s, %s, %s) ON CONFLICT (dedupe_key) WHERE channel = 'webhook' DO NOTHING "
               "RETURNING id",
}


def _enqueue(conn: Any, channel: str, it: Item, notification_id: int | None) -> int:
    row = conn.execute(_ENQUEUE[channel], (notification_id, it.kind, it.severity, it.title, it.link, it.key)).fetchone()
    return 1 if row else 0


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=min(2 ** (attempts - 1), 64))


def deliver(conn: Any, channels: Channels, public_url: str, *, limit: int = 25,
            only: list[int] | None = None) -> dict[str, int]:
    """Vadesi gelen iletileri gönderir. Kiralama işlemi kısa tutulur; ağ işlemi sırasında açık işlem ve kilit yoktur."""
    rows = conn.execute(
        "SELECT o.id, o.channel, o.kind, o.severity, o.title, o.link, o.dedupe_key, o.attempts, u.email, u.notify_email, "
        "u.disabled FROM orc.notification_outbox o LEFT JOIN orc.notification n ON n.id = o.notification_id "
        "LEFT JOIN orc.user_account u ON u.username = n.username WHERE o.status = 'pending' AND "
        "(CASE WHEN %(only)s::bigint[] IS NULL THEN o.next_attempt_at <= now() ELSE o.id = ANY(%(only)s) END) "
        "ORDER BY o.id LIMIT %(limit)s FOR UPDATE OF o SKIP LOCKED", {"only": only, "limit": limit}).fetchall()
    for r in rows:
        conn.execute("UPDATE orc.notification_outbox SET next_attempt_at = now() + %s WHERE id = %s", (LEASE, r["id"]))
    conn.commit()
    out = {"sent": 0, "failed": 0, "skipped": 0, "dead": 0}
    for r in rows:
        status, error = _send(r, channels, public_url)
        if status == "sent":
            conn.execute("UPDATE orc.notification_outbox SET status = 'sent', sent_at = now(), attempts = attempts + 1, "
                         "last_error = NULL WHERE id = %s", (r["id"],))
            out["sent"] += 1
        elif status == "skipped":
            conn.execute("UPDATE orc.notification_outbox SET status = 'skipped', last_error = %s WHERE id = %s",
                         (error, r["id"]))
            out["skipped"] += 1
        else:
            attempts = r["attempts"] + 1
            dead = attempts >= MAX_ATTEMPTS
            conn.execute("UPDATE orc.notification_outbox SET attempts = %s, last_error = %s, status = %s, "
                         "next_attempt_at = now() + %s WHERE id = %s",
                         (attempts, error, "dead" if dead else "pending", _backoff(attempts), r["id"]))
            out["dead" if dead else "failed"] += 1
            log.warning("Bildirim gönderilemedi (kanal %s, ileti %s, deneme %s): %s", r["channel"], r["id"], attempts,
                        error)
        conn.commit()
    return out


def _send(r: dict[str, Any], channels: Channels, public_url: str) -> tuple[str, str | None]:
    msg = Message(r["kind"], r["severity"], r["title"], f"{public_url}/{r['link']}", r["dedupe_key"])
    try:
        if r["channel"] == "email":
            if channels.email is None:
                return "skipped", "E-posta kanalı ayarlı değil"
            if r["disabled"] or not r["notify_email"] or not r["email"]:
                return "skipped", "Kişi e-posta bildirimini kapattı ya da adresi yok"
            channels.email.send(r["email"], msg)
        else:
            if channels.webhook is None:
                return "skipped", "Webhook kanalı ayarlı değil"
            channels.webhook.send(msg)
    except ChannelError as exc:
        return "error", str(exc)[:300]
    return "sent", None


def key_fingerprints(settings: Any) -> tuple[str, str | None, tuple[str, ...]] | None:
    from ..config import ConfigError, load_signing_keys
    from ..core import signing
    if not settings.signing_key_file:
        return None
    try:
        current, nxt, retired = load_signing_keys(settings)
    except ConfigError:
        return None                                     # sunucu zaten açılmaz; check gösterir
    return (signing.key_fingerprint(current), signing.key_fingerprint(nxt) if nxt is not None else None, retired)


def run_once(pool: Any, settings: Any, channels: Channels) -> dict[str, Any]:
    """Arka plan işçisinin bir turu (ve ``esm-orchestrator notify run``): önerileri ve bildirimleri günceller, gönderir.

    Turun sonucu ``orc.worker_heartbeat`` tablosuna yazılır (ADR-0025): başarı turun sonunda aynı işlemde, hata ayrı bir
    bağlantıyla ve yalnız hata türünün adıyla. Hata yine yükseltilir; çağıran (işçi ya da komut) kendi işini yapar.
    """
    keys = key_fingerprints(settings)
    try:
        with pool.connection() as conn:
            insights.refresh(conn, allow_demo=settings.allow_demo, production=not settings.development)
            conn.commit()
            result: dict[str, Any] = refresh(conn, email=channels.email is not None,
                                             webhook=channels.webhook is not None, keys=keys)
            conn.commit()
            result.update(deliver(conn, channels, settings.public_url))
            result["rate_limit_purged"] = ratelimit.purge(conn)
            conn.execute("INSERT INTO orc.worker_heartbeat (name, last_ok_at) VALUES ('notify', now()) "
                         "ON CONFLICT (name) DO UPDATE SET last_ok_at = EXCLUDED.last_ok_at")
            conn.commit()
    except Exception as exc:
        _record_failure(pool, type(exc).__name__)
        raise
    return result


def _record_failure(pool: Any, error: str) -> None:
    """Başarısız turu yazar; veritabanına ulaşılamıyorsa yazamaz (o durumda `check` de bağlanamaz ve 2 döner)."""
    try:
        with pool.connection() as conn:
            conn.execute("INSERT INTO orc.worker_heartbeat (name, last_error_at, last_error) VALUES ('notify', now(), %s) "
                         "ON CONFLICT (name) DO UPDATE SET last_error_at = EXCLUDED.last_error_at, "
                         "last_error = EXCLUDED.last_error", (error[:80],))
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - asıl hata çağırana gider
        log.warning("İşçi turunun hatası kaydedilemedi: %s", type(exc).__name__)


def heartbeat(conn: Any, interval: int, *, now: datetime | None = None) -> dict[str, Any]:
    """İşçinin durumu (ADR-0025): ``ok``, ``never`` (hiç tur yok), ``failing`` (son tur hatalı) ya da ``stale``.

    Eşik: işçi açıkken aralığın üç katı, en az 10 dakika; kapalıyken (``notify run`` zamanlayıcıyla) 15 dakika.
    """
    row = conn.execute("SELECT last_ok_at, last_error_at, last_error FROM orc.worker_heartbeat WHERE name = 'notify'"
                       ).fetchone() or {"last_ok_at": None, "last_error_at": None, "last_error": None}
    now = now or conn.execute("SELECT now() AS t").fetchone()["t"]
    limit = max(3 * interval, 600) if interval else 900
    ok, err = row["last_ok_at"], row["last_error_at"]
    age = int((now - ok).total_seconds()) if ok else None
    if err is not None and (ok is None or err > ok):
        state = "failing"
    elif ok is None:
        state = "never"
    elif age is not None and age > limit:
        state = "stale"
    else:
        state = "ok"
    return {"state": state, "last_ok_at": ok, "age_seconds": age, "limit_seconds": limit, "last_error_at": err,
            "last_error": row["last_error"] if state == "failing" else None}


def heartbeat_text(hb: dict[str, Any]) -> str | None:
    """Sorun varsa tek cümle (panel uyarısı ve `check`); işçi sağlıklıysa None."""
    if hb["state"] == "ok":
        return None
    if hb["state"] == "never":
        return "Arka plan işçisi henüz bir tur tamamlamadı (sunucu yeni açıldıysa olağandır)."
    if hb["state"] == "failing":
        since = f"; son başarılı tur {ago(hb['age_seconds'])} önce" if hb["age_seconds"] is not None else ""
        return (f"Arka plan işçisinin son turu başarısız ({hb['last_error']}{since}): öneriler ve bildirimler "
                "güncellenmiyor.")
    return (f"Arka plan işçisi {ago(hb['age_seconds'])} tur tamamlamadı: öneriler ve bildirimler güncellenmiyor.")


def ago(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 120:
        return f"{seconds} sn"
    if seconds < 7200:
        return f"{seconds // 60} dk"
    return f"{seconds // 3600} sa"


def channel_health(conn: Any) -> dict[str, dict[str, Any]]:
    """Kanal başına gönderim durumu: yeniden denenen (hatalı) ve son başarılı gönderimden sonra ölen ileti sayısı."""
    rows = conn.execute(
        "SELECT channel, max(sent_at) FILTER (WHERE status = 'sent') AS last_sent, "
        "count(*) FILTER (WHERE status = 'pending' AND last_error IS NOT NULL) AS retrying, "
        "count(*) FILTER (WHERE status = 'pending') AS pending FROM orc.notification_outbox GROUP BY channel").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        dead = conn.execute("SELECT count(*) AS n FROM orc.notification_outbox WHERE channel = %s AND status = 'dead' "
                            "AND created_at > coalesce(%s, '-infinity'::timestamptz)",
                            (r["channel"], r["last_sent"])).fetchone()["n"]
        last = conn.execute("SELECT last_error FROM orc.notification_outbox WHERE channel = %s AND last_error IS NOT NULL "
                            "AND status IN ('pending', 'dead') ORDER BY id DESC LIMIT 1", (r["channel"],)).fetchone()
        out[r["channel"]] = {"last_sent_at": r["last_sent"], "pending": r["pending"], "retrying": r["retrying"],
                             "dead": dead, "failing": bool(r["retrying"] or dead),
                             "last_error": last["last_error"] if last and (r["retrying"] or dead) else None}
    return out


# --------------------------------------------------------------------------------------------- panel ve tercih

def unread(conn: Any, username: str) -> int:
    return conn.execute("SELECT count(*) AS n FROM orc.notification WHERE username = %s AND read_at IS NULL "
                        "AND resolved_at IS NULL", (username,)).fetchone()["n"]


def list_for(conn: Any, username: str) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT id, kind, severity, title, link, created_at, read_at, resolved_at FROM orc.notification "
        "WHERE username = %s ORDER BY (read_at IS NULL AND resolved_at IS NULL) DESC, created_at DESC LIMIT 100",
        (username,)).fetchall()
    for r in rows:
        r["kind_label"] = KIND_LABELS.get(r["kind"], r["kind"])
        r["state"] = "resolved" if r["resolved_at"] else "read" if r["read_at"] else "unread"
    return {"items": rows, "unread": sum(1 for r in rows if r["state"] == "unread")}


def mark_read(conn: Any, who: Actor, ids: list[int] | None) -> int:
    """``ids`` None ise hepsi. Yalnız kişinin kendi bildirimleri."""
    n = conn.execute("UPDATE orc.notification SET read_at = now() WHERE username = %s AND read_at IS NULL "
                     "AND (%s::bigint[] IS NULL OR id = ANY(%s))", (who.username, ids, ids)).rowcount
    if n:
        audit.record(conn, who.username, "notifications_read", "user", who.username, f"{n} bildirim okundu",
                     {"count": n, "all": ids is None})
    return n


def prefs(conn: Any, username: str, channels: Channels) -> dict[str, Any]:
    row = conn.execute("SELECT email, notify_email FROM orc.user_account WHERE username = %s", (username,)).fetchone()
    return {"email": row["email"], "email_enabled": row["notify_email"],
            "email_channel": channels.email is not None, "webhook_channel": channels.webhook is not None}


def set_prefs(conn: Any, who: Actor, email_enabled: bool) -> None:
    old = conn.execute("SELECT notify_email FROM orc.user_account WHERE username = %s FOR UPDATE",
                       (who.username,)).fetchone()["notify_email"]
    if old == email_enabled:
        return
    conn.execute("UPDATE orc.user_account SET notify_email = %s WHERE username = %s", (email_enabled, who.username))
    audit.record(conn, who.username, "notification_prefs_changed", "user", who.username,
                 "E-posta bildirimi " + ("açıldı" if email_enabled else "kapatıldı"), {"email_enabled": email_enabled})


# --------------------------------------------------------------------------------------------- yönetim

def status(conn: Any, channels: Channels, interval: int) -> dict[str, Any]:
    counts = conn.execute("SELECT channel, status, count(*) AS n FROM orc.notification_outbox GROUP BY 1, 2 ORDER BY 1, 2"
                          ).fetchall()
    last = conn.execute("SELECT channel, last_error, attempts, created_at, status FROM orc.notification_outbox "
                        "WHERE last_error IS NOT NULL AND status IN ('pending', 'dead') ORDER BY id DESC LIMIT 5").fetchall()
    sent = conn.execute("SELECT channel, max(sent_at) AS at FROM orc.notification_outbox WHERE status = 'sent' "
                        "GROUP BY 1").fetchall()
    hb = heartbeat(conn, interval)
    return {**channels.describe(), "interval_seconds": interval, "counts": counts, "problems": last,
            "last_sent": {r["channel"]: r["at"] for r in sent},
            "worker": {"state": hb["state"], "ago": ago(hb["age_seconds"]) if hb["age_seconds"] is not None else None,
                       "problem": heartbeat_text(hb)}}


def send_test(conn: Any, who: Actor, channels: Channels, public_url: str) -> dict[str, str]:
    """Yöneticinin kendi panel kutusuna, e-postasına ve kanala deneme bildirimi; sonuç hemen döner."""
    if "admin" not in who.roles:
        raise forbidden("Deneme bildirimini platform yöneticisi gönderir.")
    if channels.email is None and channels.webhook is None:
        raise invalid("Ayarlı bildirim kanalı yok (KURULUM.md §10). Panel bildirimleri kanal olmadan da çalışır.")
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")
    it = Item("test", "info", "Deneme bildirimi: kanal ayarı çalışıyor", "#/bildirimler", f"test:{who.username}:{stamp}")
    nid = conn.execute("INSERT INTO orc.notification (username, kind, severity, title, link, dedupe_key) "
                       "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                       (who.username, it.kind, it.severity, it.title, it.link, it.key)).fetchone()["id"]
    result = {"email": "Ayarlı değil", "webhook": "Ayarlı değil"}
    if channels.email is not None:
        has = conn.execute("SELECT email FROM orc.user_account WHERE username = %s", (who.username,)).fetchone()["email"]
        if has:
            _enqueue(conn, "email", it, nid)
        else:
            result["email"] = "E-posta adresiniz kayıtlı değil (Yönetim → Kullanıcılar)"
    if channels.webhook is not None:
        _enqueue(conn, "webhook", it, None)
    ids = [r["id"] for r in conn.execute("SELECT id FROM orc.notification_outbox WHERE dedupe_key = %s", (it.key,))]
    audit.record(conn, who.username, "notify_test", "notification", nid, "Deneme bildirimi gönderildi",
                 {"email": channels.email is not None, "webhook": channels.webhook is not None})
    conn.commit()
    deliver(conn, channels, public_url, only=ids, limit=len(ids) or 1)
    for r in conn.execute("SELECT channel, status, last_error FROM orc.notification_outbox WHERE dedupe_key = %s",
                          (it.key,)).fetchall():
        result[r["channel"]] = "Gönderildi" if r["status"] == "sent" else f"Gönderilemedi: {r['last_error']}"
    return result
