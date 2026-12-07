"""esm-agent: uygulama veritabanının yanında çalışan ajan."""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import __version__


def _agent(path: str):  # noqa: ANN202
    from .config import load
    from .runner import Agent
    cfg = load(path)
    return Agent(cfg, transport_for(cfg))


def transport_for(cfg):  # noqa: ANN001, ANN201
    from .transport import HttpTransport
    pair = (cfg.client_cert_file, cfg.client_key_file) if cfg.client_cert_file else None
    return HttpTransport(cfg.orchestrator_url, cfg.token, cfg.ca_file, client_cert=pair)


def cmd_run(args: argparse.Namespace) -> int:
    _agent(args.config).run_forever()
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    out = _agent(args.config).once(catalog=True)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if all(j["ok"] for j in out["jobs"]) else 1


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Orkestratöre bağlanmadan katalog (kapalı ağda: çıktı orkestratörde `catalog import` ile alınır)."""
    import psycopg
    from psycopg.rows import dict_row

    from .config import load
    from .snapshot import take
    cfg = load(args.config)
    with psycopg.connect(cfg.database_url, row_factory=dict_row) as conn:
        print(json.dumps(take(cfg, conn), ensure_ascii=False, indent=2))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Hazırlık: ayar, veritabanı yetkileri, orkestratöre erişim ve anahtar parmak izi."""
    import psycopg
    from psycopg.rows import dict_row

    from esm_orchestrator.core import signing

    from .config import ConfigError, load
    problems = 0
    try:
        cfg = load(args.config)
        print(f"✓ Ayar okundu: {cfg.app} · {cfg.env}, ajan {cfg.agent_id}")
        print(f"  Orkestratör anahtarı parmak izi: {signing.key_fingerprint(cfg.public_key)} (panelde gösterilenle aynı olmalı)")
    except ConfigError as exc:
        print(f"✗ {exc}")
        return 2
    if cfg.client_cert_file:
        from .certinfo import WARN_DAYS, describe
        info = describe(cfg)
        if info is None:
            print("✗ İstemci sertifikası okunamadı (PEM bekleniyor)")
            problems += 1
        else:
            print(f"✓ İstemci sertifikası: {info['cn'] or 'CN yok'}, {info['not_after'][:10]} tarihine kadar "
                  f"({info['days_left']} gün)")
            if info["cn"] != info["expected_cn"]:
                print(f"✗ Sertifikanın adı {info['expected_cn']} olmalı; orkestratör bu sertifikayı bu ajana bağlamaz")
                problems += 1
            if info["days_left"] < WARN_DAYS:
                print("! Sertifika yakında bitiyor: kurum PKI'sinden yenisini alıp aynı dosya yoluna yazın, ajanı "
                      "yeniden başlatın.")
    try:
        with psycopg.connect(cfg.database_url, row_factory=dict_row, connect_timeout=10) as conn:
            me = conn.execute("SELECT rolsuper, rolcreaterole FROM pg_roles WHERE rolname = current_user").fetchone()
            if me["rolsuper"]:
                print("! Ajan rolü süper kullanıcı: gereğinden fazla yetki (ADR-0002). Kurulum betiğindeki rolü kullanın.")
            if cfg.consumer_enabled:
                ok = conn.execute("SELECT has_foreign_data_wrapper_privilege('postgres_fdw', 'USAGE') AS u, "
                                  "has_database_privilege(current_database(), 'CREATE') AS c").fetchone()
                for flag, label in ((ok["u"], "postgres_fdw kullanım yetkisi"), (ok["c"], "veritabanında CREATE")):
                    print(("✓ " if flag else "✗ ") + label)
                    problems += 0 if flag else 1
            if cfg.producer.enabled and cfg.producer.adapter == "generic" and not me["rolcreaterole"]:
                print("✗ Üretici görevi için CREATEROLE gerekli")
                problems += 1
    except psycopg.Error as exc:
        print(f"✗ Veritabanına bağlanılamadı: {type(exc).__name__}")
        return 2
    try:
        out = _agent(args.config).hello()
        token = out.get("token") or {}
        print("✓ Orkestratöre bağlanıldı ve kayıt doğrulandı")
        if token:
            print(f"  Belirteç {token.get('days_left')} gün daha geçerli; ajan çalışırken kendiliğinden yenilenir.")
        problems += _report_certificate(cfg, out.get("client_cert"))
    except Exception as exc:  # noqa: BLE001
        print(f"✗ Orkestratör: {exc}")
        problems += 1
    return 1 if problems else 0


def _report_certificate(cfg, seen) -> int:  # noqa: ANN001
    """Orkestratörün sertifikayı nasıl gördüğü (ADR-0021). Sunulduğu hâlde "yok" görünüyorsa ters vekil iletmiyor ya da
    ajan, sertifika istemeyen dinleyiciye bağlanıyor."""
    if not seen:
        return 0
    mode = "zorunlu" if seen.get("required") else "eşleşmeli" if seen.get("bind") else "kapalı"
    print(f"  Orkestratörün gördüğü sertifika: {seen.get('label')}" + (f" ({seen['cn']})" if seen.get("cn") else "")
          + f"; mTLS ayarı: {mode}")
    if cfg.client_cert_file and seen.get("status") == "none":
        print("! Sertifika sunuluyor ama orkestratöre ulaşmıyor: orchestrator.url ajan dinleyicisini (sertifika isteyen "
              "nginx sunucusu) göstermeli; vekil X-ESM-Client-Verify ve X-ESM-Client-DN başlıklarını yazmalı (KURULUM §6).")
        return 1
    if seen.get("status") == "mismatch":
        print(f"✗ Sertifikanın adı {seen.get('expected_cn')} olmalı")
        return 1
    return 0


def cmd_bootstrap(args: argparse.Namespace) -> int:
    from esm_orchestrator.core import names

    from .bootstrap import consumer_sql, producer_sql, share_schema_sql
    if args.side == "share-schema":             # yeni sözleşme sürümü: yalnız bu şema için ajan yetkisi (ADR-0018)
        schemas = args.share_schema or []
        if not schemas or any(names.share_version(s) is None for s in schemas):
            print("hata: --share-schema sürüm ekli paylaşım şeması olmalı (ör. grc_share_v2)", file=sys.stderr)
            return 2
        print("".join(share_schema_sql(s, args.agent_role, args.schema_owner) for s in schemas))
        return 0
    if not args.database:
        print("hata: --database gerekli", file=sys.stderr)
        return 2
    if args.side == "consumer":
        print(consumer_sql(args.database, args.reader_role or [], args.agent_role))
    else:
        print(producer_sql(args.database, args.share_schema or [], agent_role=args.agent_role,
                           schema_owner=args.schema_owner))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    p = argparse.ArgumentParser(prog="esm-agent", description="ESM ajanı")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, text in (("run", cmd_run, "sürekli çalış"), ("once", cmd_once, "bir tur çalış ve çık"),
                           ("snapshot", cmd_snapshot, "katalogu yazdır (orkestratörsüz)"),
                           ("check", cmd_check, "hazırlık denetimi")):
        sp = sub.add_parser(name, help=text)
        sp.add_argument("--config", required=True)
        sp.set_defaults(fn=fn)
    b = sub.add_parser("bootstrap-sql", help="tek seferlik veritabanı kurulum betiği")
    b.add_argument("side", choices=["consumer", "producer", "share-schema"],
                   help="share-schema: yeni sürüm paylaşım şeması için yalnız ajan yetkisi")
    b.add_argument("--database")
    b.add_argument("--reader-role", action="append")
    b.add_argument("--share-schema", action="append")
    b.add_argument("--agent-role", default="esm_agent")
    b.add_argument("--schema-owner", default="<paylaşım şemasının sahibi>")
    b.set_defaults(fn=cmd_bootstrap)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
