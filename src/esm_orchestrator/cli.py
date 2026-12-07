"""Komut satırı: kurulum ve işletim (göç, kullanıcı, demo hesabı, katalog içe aktarma, denetim izi, hazırlık, sunucu).

Parolalar ekrana yazılmaz: etkileşimli sorulur ya da ``--out`` ile yalnız sahibinin okuyabileceği dosyaya (0600) yazılır.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__

DEMO_USERNAME = "demo.onayci"


def _actor() -> str:
    try:
        return "cli:" + getpass.getuser()
    except Exception:  # noqa: BLE001 - kullanıcı adı alınamazsa da işlem sürer
        return "cli"


def _settings() -> Any:
    from .config import from_env
    return from_env()


def _use_breached_list() -> None:
    """Parola belirleyen komutlar sunucuyla aynı sızmış parola listesini kullanır (ADR-0015)."""
    from .config import load_breached
    from .security import passwords
    passwords.use_breached_list(load_breached(_settings()))


def _connect() -> Any:
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(_settings().database_url, row_factory=dict_row, application_name="esm-orchestrator-cli")


def _write_secret(path: str, content: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(p, 0o600)


def cmd_migrate(_args: argparse.Namespace) -> int:
    from .store import migrate
    with _connect() as conn:
        done = migrate.apply(conn)
    print("Uygulanan göçler: " + (", ".join(done) if done else "yok (şema güncel)"))
    return 0


def _read_password(args: argparse.Namespace) -> str | None:
    if args.password_file:
        return Path(args.password_file).read_text(encoding="utf-8").strip()
    if args.generate:
        return None
    first = getpass.getpass("Parola: ")
    if getpass.getpass("Parola (tekrar): ") != first:
        raise SystemExit("Parolalar aynı değil.")
    return first


def cmd_user_create(args: argparse.Namespace) -> int:
    from .services import identity
    if args.generate and not args.out:
        raise SystemExit("--generate ile --out DOSYA verin (parola ekrana yazılmaz).")
    _use_breached_list()
    password = _read_password(args)
    with _connect() as conn:
        generated = identity.create_user(conn, _actor(), username=args.username, display_name=args.display_name,
                                         email=args.email, roles=args.role or [], owns=args.owns or [], password=password,
                                         must_change=not args.no_change_required)
    if generated:
        _write_secret(args.out, f"{args.username}\n{generated}\n")
        print(f"{args.username} eklendi. Tek kullanımlık parola {args.out} dosyasında (0600); ilk girişte değiştirilir.")
    else:
        print(f"{args.username} eklendi.")
    return 0


def cmd_demo_account(args: argparse.Namespace) -> int:
    """Dört göz denemeleri için demo onaylayıcı: güvenlik onaylayıcısı + bütün uygulamaların sahibi, demo işaretli."""
    from .security import passwords
    from .services import identity
    _use_breached_list()
    password = passwords.generate()
    with _connect() as conn:
        apps = [r["key"] for r in conn.execute("SELECT key FROM orc.app ORDER BY key")]
        exists = conn.execute("SELECT 1 FROM orc.user_account WHERE username = %s", (args.username,)).fetchone()
        if exists:
            identity.update_user(conn, _actor(), args.username, roles=["security_approver"], owns=apps, disabled=False)
            identity.set_password(conn, _actor(), args.username, password)
            verb = "güncellendi"
        else:
            identity.create_user(conn, _actor(), username=args.username, display_name="Demo Onaycı",
                                 roles=["security_approver"], owns=apps, password=password, must_change=False,
                                 is_demo=True)
            verb = "eklendi"
    _write_secret(args.out, f"{args.username}\n{password}\n")
    print(f"Demo onaylayıcı {args.username} {verb}: güvenlik onaylayıcısı, sahibi olduğu uygulamalar: "
          f"{', '.join(apps) or '(henüz uygulama yok)'}. Parola {args.out} dosyasında (0600).")
    print("Üretim kipinde demo hesabı ancak ORC_ALLOW_DEMO=1 ile giriş yapabilir; panel bunu uyarı olarak gösterir.")
    return 0


def cmd_catalog_import(args: argparse.Namespace) -> int:
    from .services import catalog
    snap = json.loads(Path(args.file).read_text(encoding="utf-8"))
    with _connect() as conn:
        inst = catalog.find_instance(conn, args.app, args.env)
        if inst is None:
            raise SystemExit(f"{args.app} · {args.env} için kayıtlı veritabanı yok.")
        summary = catalog.ingest_snapshot(conn, _actor(), inst["id"], snap)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_audit_verify(_args: argparse.Namespace) -> int:
    from . import audit
    with _connect() as conn:
        result = audit.verify(conn)
    if result["ok"]:
        print(f"Denetim izi sağlam: {result['count']} kayıt.")
        return 0
    print(f"Denetim izi KIRIK: {result['broken_at']} numaralı kayıtta zincir bozuluyor.", file=sys.stderr)
    return 2


def _db_transport_note(database_url: str) -> str | None:
    from .services.readiness import db_transport_note
    return db_transport_note(database_url)


def cmd_check(_args: argparse.Namespace) -> int:
    """Hazırlık denetimi (kurulumdan sonra ve her güncellemede): ayarlar, imza anahtarı, veritabanı, göçler, yönetici,
    denetim izi ve kurulum uyarıları. Çıkış kodu: 0 hazır, 1 eksik var, 2 açılamaz."""
    from . import audit
    from .config import ConfigError, load_breached, load_channels, load_signing_keys
    from .core import signing
    from .services import agents, readiness
    from .store import migrate
    problems = 0

    def bad(text: str) -> None:
        nonlocal problems
        problems += 1
        print(f"✗ {text}")

    try:
        s = _settings()
        print(f"✓ Ayarlar okundu (kip: {s.mode}, adres: {s.public_url})")
    except Exception as exc:  # noqa: BLE001
        print(f"✗ Ayarlar: {exc}")
        return 2
    keys: tuple = (None, None, ())
    if s.signing_key_file:
        try:
            keys = load_signing_keys(s)
            print(f"✓ Plan imza anahtarı (parmak izi {signing.key_fingerprint(keys[0])}; ajan ayarındakiyle aynı olmalı)")
            if keys[1] is not None:
                print(f"  Sıradaki anahtar duyuruluyor: {signing.key_fingerprint(keys[1])}")
            if keys[2]:
                print(f"  Emekli anahtarlar: {', '.join(keys[2])}")
        except ConfigError as exc:
            bad(f"İmza anahtarı: {exc}")
    elif s.development:
        print("! İmza anahtarı yok (ORC_SIGNING_KEY_FILE): planlar imzalanmaz, ajanlar uygulamaz.")
    else:
        bad("İmza anahtarı yok (ORC_SIGNING_KEY_FILE): esm-orchestrator keygen --out /yol/signing.key")
    breached_ok, channels = False, None
    try:
        breached = load_breached(s)
        breached_ok = breached is not None
        if breached is None:
            print("! Sızmış parola listesi yok (ORC_BREACHED_PASSWORDS_FILE): yeni parolalar bilinen sızıntılara karşı "
                  "denetlenmiyor (ASVS 2.1.7; KURULUM.md §10).")
        else:
            print(f"✓ Sızmış parola listesi ({breached.size // 1_000_000} MB, dış servise istek yok)")
    except ConfigError as exc:
        bad(str(exc))
    try:
        channels = load_channels(s)
        ch = channels.describe()
        on = [n for n, k in (("e-posta", "email"), ("webhook", "webhook")) if ch[k]["configured"]]
        print(f"✓ Bildirim kanalları: {', '.join(on)}" if on else
              "! Bildirim kanalı yok: bildirimler yalnız panelde görünür (e-posta/Teams için KURULUM.md §10).")
        if not s.notify_interval_seconds:
            print("! Bildirim işçisi kapalı (ORC_NOTIFY_INTERVAL_SECONDS=0): esm-orchestrator notify run zamanlayıcıyla "
                  "çalışmalı.")
    except ConfigError as exc:
        bad(f"Bildirim kanalı: {exc}")
    if s.allow_demo and not s.development:
        print("! ORC_ALLOW_DEMO açık: üretim kipinde demo hesapları giriş yapabilir. Canlıdan önce kapatın.")
    note = _db_transport_note(s.database_url)
    if note:
        print(f"! {note}")
    try:
        with _connect() as conn:
            st = migrate.status(conn)
            if conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()["rolsuper"]:
                print("! Orkestratörün veritabanı rolü süper kullanıcı. Yalnız kendi veritabanının sahibi olan bir rol "
                      "yeterli (en az yetki).")
            if st["pending"]:
                bad(f"Bekleyen göç: {', '.join(st['pending'])} (esm-orchestrator migrate)")
            else:
                print("✓ Veritabanı şeması güncel")
                admins = conn.execute("SELECT count(*) AS n FROM orc.user_role WHERE role = 'admin'").fetchone()["n"]
                if not admins:
                    bad("Platform yöneticisi yok (esm-orchestrator user create … --role admin)")
                if keys[1] is not None or keys[2]:
                    r = agents.key_rollout(conn, signing.key_fingerprint(keys[0]),
                                           signing.key_fingerprint(keys[1]) if keys[1] is not None else None, keys[2])
                    done = r["active"] - r["waiting"]
                    if r["stage"] == "announcing":
                        print(f"{'✓' if r['ready'] else '!'} Anahtar yenileme: {done}/{r['active']} bağlı ajan sıradaki "
                              "anahtarı aldı" + (" — anahtar değiştirilebilir (KURULUM.md §9, 3. adım)"
                                                 if r["ready"] else ""))
                    else:
                        print(f"{'✓' if r['ready'] else '!'} Anahtar yenileme: {done}/{r['active']} bağlı ajan emekli "
                              "anahtarı bıraktı")
                chain = audit.verify(conn)
                if chain["ok"]:
                    print(f"✓ Denetim izi sağlam ({chain['count']} kayıt)")
                else:
                    bad(f"Denetim izi kırık: {chain['broken_at']} numaralı kayıt (esm-orchestrator audit verify)")
                ready = readiness.report(conn, s.allow_demo, s=s, signing_key=keys[0], signing_retired=keys[2],
                                         channels=channels, breached=breached_ok)
                for x in ready["accounts"]:
                    print(f"! {x['text']} → {x['fix']}")
                for x in ready["four_eyes"]:
                    note = f" {x['demo_note']}" if x["demo_note"] else ""
                    print(f"! Dört göz: {x['text']}{note} → {x['fix']}")
                if not ready["four_eyes"]:
                    print("✓ Dört göz bütün uygulamalarda işliyor (demo hesaplar sayılmadan)")
                items = ready["checklist"]
                done = sum(x["status"] == "ok" for x in items)
                print(f"{'✓' if done == len(items) - 1 else '!'} Üretim kontrol listesi: {done}/{len(items) - 1} tamam "
                      "(Yönetim → Canlıya hazırlık)")
                # Liste çıkış kodunu değiştirmez (ADR-0024 madde 7); ✗ yalnız `check`'i düşüren satırlardadır.
                for x in items:
                    if x["status"] == "missing":
                        print(f"  - Eksik: {x['label']}: {x['detail']} → {x['fix']}")
                    elif x["status"] == "manual" and x["key"] != "manual":
                        print(f"  - Elle: {x['label']}: {x['detail']} → {x['fix']}")
                print(f"  Elle doğrulanır: {readiness.MANUAL}")
    except Exception as exc:  # noqa: BLE001
        print(f"✗ Veritabanına bağlanılamadı: {type(exc).__name__}")
        return 2
    print("Hazır." if not problems else f"{problems} eksik var; yukarıdaki ✗ satırlarını giderin.")
    return 1 if problems else 0


def cmd_keygen(args: argparse.Namespace) -> int:
    """Plan imza anahtarı (Ed25519). Gizli anahtar 0600 dosyaya; açık anahtar ajanlara dağıtılır."""
    from .core import signing
    if Path(args.out).exists() and args.if_missing:
        from .config import load_signing_key
        key = load_signing_key(args.out, development=False)
        print(f"İmza anahtarı zaten var: {args.out}. Parmak izi: {signing.key_fingerprint(key)}")
        return 0
    if Path(args.out).exists() and not args.force:
        raise SystemExit(f"{args.out} zaten var (--force ile üzerine yazılır; ajanlardaki açık anahtar da değişmeli).")
    key = signing.new_private_key()
    _write_secret(args.out, signing.private_pem(key).decode("ascii"))
    pub = Path(args.out).with_suffix(".pub")
    pub.write_bytes(signing.public_pem(key))
    print(f"İmza anahtarı: {args.out} (0600). Açık anahtar: {pub}. Parmak izi: {signing.key_fingerprint(key)}")
    return 0


def cmd_notify_run(_args: argparse.Namespace) -> int:
    """Bildirim turu (ADR-0014). Sunucunun arka plan işçisi kapalıysa (ORC_NOTIFY_INTERVAL_SECONDS=0) zamanlayıcıyla
    çalıştırılır. Sır ve adres yazdırmaz; yalnız sayılar."""
    from .config import load_channels
    from .services import notify
    from .store.db import make_pool
    s = _settings()
    pool = make_pool(s.database_url, min_size=1, max_size=1)
    try:
        r = notify.run_once(pool, s, load_channels(s))
    finally:
        pool.close()
    print(f"Bildirim: {r.get('created', 0)} yeni, {r.get('resolved', 0)} kapandı, {r.get('queued', 0)} kuyruğa alındı; "
          f"{r.get('sent', 0)} gönderildi, {r.get('failed', 0)} yeniden denenecek, {r.get('dead', 0)} gönderilemedi.")
    return 1 if r.get("dead") else 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import proxy
    from .api.app import create_app
    app = create_app(_settings())
    # Vekil başlıkları (X-Forwarded-*, ajan sertifikası) yalnız güvenilen adresten: proxy.wrap (ADR-0021).
    uvicorn.run(proxy.wrap(app, args.forwarded_allow_ips), host=args.host, port=args.port, proxy_headers=False,
                server_header=False, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="esm-orchestrator", description="ESM Orkestratör yönetim komutları")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="veritabanı göçlerini uygula").set_defaults(fn=cmd_migrate)
    sub.add_parser("check", help="hazırlık denetimi").set_defaults(fn=cmd_check)
    nt = sub.add_parser("notify", help="bildirimler").add_subparsers(dest="ncmd", required=True)
    nt.add_parser("run", help="bir bildirim turu (işçi kapalıysa zamanlayıcıyla)").set_defaults(fn=cmd_notify_run)

    u = sub.add_parser("user", help="kullanıcı işlemleri").add_subparsers(dest="ucmd", required=True)
    uc = u.add_parser("create", help="kullanıcı ekle")
    uc.add_argument("username")
    uc.add_argument("--display-name", required=True)
    uc.add_argument("--email")
    uc.add_argument("--role", action="append", choices=["admin", "security_approver", "auditor", "viewer"])
    uc.add_argument("--owns", action="append", help="sahibi olduğu uygulama anahtarı (tekrarlanabilir)")
    uc.add_argument("--password-file", help="parolayı bu dosyadan oku")
    uc.add_argument("--generate", action="store_true", help="tek kullanımlık parola üret (--out ile)")
    uc.add_argument("--out", help="üretilen parolanın yazılacağı dosya (0600)")
    uc.add_argument("--no-change-required", action="store_true", help="ilk girişte parola değiştirme zorunlu olmasın")
    uc.set_defaults(fn=cmd_user_create)

    d = sub.add_parser("demo-account", help="dört göz denemeleri için demo onaylayıcı hesabı")
    d.add_argument("--username", default=DEMO_USERNAME)
    d.add_argument("--out", required=True, help="parolanın yazılacağı dosya (0600)")
    d.set_defaults(fn=cmd_demo_account)

    c = sub.add_parser("catalog", help="katalog işlemleri").add_subparsers(dest="ccmd", required=True)
    ci = c.add_parser("import", help="ajan katalogunu dosyadan içe aktar (ajan kurulmadan önce)")
    ci.add_argument("--app", required=True)
    ci.add_argument("--env", required=True)
    ci.add_argument("--file", required=True)
    ci.set_defaults(fn=cmd_catalog_import)

    a = sub.add_parser("audit", help="denetim izi").add_subparsers(dest="acmd", required=True)
    a.add_parser("verify", help="zinciri doğrula").set_defaults(fn=cmd_audit_verify)

    k = sub.add_parser("keygen", help="plan imza anahtarı üret (Ed25519)")
    k.add_argument("--out", required=True, help="gizli anahtar dosyası (0600); açık anahtar .pub uzantısıyla yanına")
    kx = k.add_mutually_exclusive_group()
    kx.add_argument("--force", action="store_true", help="var olanın üzerine yaz (ajanlardaki açık anahtar da değişmeli)")
    kx.add_argument("--if-missing", action="store_true", help="anahtar varsa dokunma (kurulum betikleri için)")
    k.set_defaults(fn=cmd_keygen)

    s = sub.add_parser("serve", help="web sunucusunu başlat")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8095)
    s.add_argument("--forwarded-allow-ips", default="127.0.0.1",
                   help="X-Forwarded-For'a ve ajan sertifikası başlıklarına güvenilecek ters vekil adresleri")
    s.set_defaults(fn=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except Exception as exc:  # noqa: BLE001 - kullanıcıya iz değil ileti göster
        from .config import ConfigError
        from .services.errors import ServiceError
        if isinstance(exc, ServiceError | ConfigError):
            print(f"Hata: {getattr(exc, 'message', exc)}", file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
