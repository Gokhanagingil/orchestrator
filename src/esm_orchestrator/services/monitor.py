"""İzleme (ADR-0025): `check`'in işletim bölümü. Yeni kural yazmaz; var olan türetmeleri okur.

- **İşçi:** öneri motoru ve bildirimler arka plan işçisinin turlarıyla güncellenir; işçi durursa hepsi sessizce eskir.
- **Öneriler:** öneri motorunun açık kritik ve uyarı önerileri (bağlantı sağlığı, ajan, belirteç, kırıcı değişiklik …).
  Gerekçeyle kapatılan öneri sayılmaz; izlemedeki uyarıyı susturmanın yolu da budur (denetim izinde kalır).
- **Bildirim kanalı:** giden kutusunda yeniden denenen ya da son başarılı gönderimden sonra ölen ileti. Kanal bozulunca
  kimse haberdar olmaz; izleme sistemi ikinci kanaldır.

Metinler bildirimlerle aynı ilkeyle yazılır (ADR-0014): öneri türü ve uygulama adı, sütun adı ve iş verisi yok.
"""
from __future__ import annotations

from typing import Any

from . import catalog, insights, notify

MAX_LISTED = 10                               # kritik öneriler tek tek yazılır; fazlası sayıyla


def operations(conn: Any, interval: int, channels: Any) -> dict[str, Any]:
    """İşletim satırları (anahtar, düzey: ok/warning/critical, metin) ve izleme sistemine sayılar."""
    lines: list[dict[str, str]] = []

    def line(key: str, level: str, text: str) -> None:
        lines.append({"key": key, "level": level, "text": text})

    hb = notify.heartbeat(conn, interval)
    problem = notify.heartbeat_text(hb)
    if problem is None:
        line("worker", "ok", f"Arka plan işçisi çalışıyor (son tur {notify.ago(hb['age_seconds'])} önce)")
    else:
        line("worker", "warning" if hb["state"] == "never" else "critical", problem)

    apps = catalog.app_names(conn)
    rows = conn.execute("SELECT kind, severity, app FROM orc.suggestion WHERE status = 'open' "
                        "AND severity IN ('critical', 'warning') ORDER BY id").fetchall()
    critical = [r for r in rows if r["severity"] == "critical"]
    warning = len(rows) - len(critical)
    for r in critical[:MAX_LISTED]:
        scope = apps.get(r["app"], r["app"]) if r["app"] else "Platform"
        line("suggestion_critical", "critical",
             f"Kritik öneri: {insights.KIND_LABELS.get(r['kind'], r['kind'])} · {scope} (Öneriler ekranı)")
    if len(critical) > MAX_LISTED:
        line("suggestion_critical", "critical", f"… ve {len(critical) - MAX_LISTED} kritik öneri daha (Öneriler ekranı)")
    if warning:
        line("suggestion_warning", "warning", f"{warning} açık uyarı önerisi (Öneriler ekranı; gerekçeyle kapatılabilir)")
    if not rows:
        line("suggestions", "ok", "Açık kritik ya da uyarı önerisi yok")

    health = notify.channel_health(conn)
    names = {"email": "e-posta", "webhook": "webhook"}
    configured = [k for k in ("email", "webhook") if channels is not None and getattr(channels, k) is not None]
    for ch in configured:
        h = health.get(ch)
        if h and h["failing"]:
            parts = [f"{h['retrying']} ileti yeniden deneniyor" if h["retrying"] else "",
                     f"{h['dead']} ileti gönderilemedi" if h["dead"] else ""]
            last = f"; son hata: {h['last_error']}" if h["last_error"] else ""
            line(f"channel_{ch}", "warning", f"Bildirim gönderilemiyor ({names[ch]}): "
                 f"{', '.join(p for p in parts if p)}{last} (Yönetim → Bildirim kanalları)")
        else:
            line(f"channel_{ch}", "ok", f"Bildirim gönderimi ({names[ch]}) sorunsuz")

    ag = conn.execute("SELECT count(*) FILTER (WHERE status = 'active' AND last_seen_at > now() - interval '20 minutes') "
                      "AS online, count(*) FILTER (WHERE status <> 'revoked') AS total FROM orc.agent").fetchone()
    numbers = {
        "worker": {"state": hb["state"], "age_seconds": hb["age_seconds"], "limit_seconds": hb["limit_seconds"],
                   "last_error": hb["last_error"]},
        "suggestions": {"critical": len(critical), "warning": warning},
        "channels": {ch: {"failing": health.get(ch, {}).get("failing", False),
                          "pending": health.get(ch, {}).get("pending", 0), "dead": health.get(ch, {}).get("dead", 0)}
                     for ch in configured},
        "agents": {"online": ag["online"], "total": ag["total"]},
    }
    return {"lines": lines, "numbers": numbers}
