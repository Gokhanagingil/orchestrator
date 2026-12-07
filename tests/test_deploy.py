"""Kurulum paketi (deploy/): imaj, compose, ajan birimi ve örnek ayar. Bu dosyalar kodla birlikte değişir; kuralları
(özetle sabit imaj, hash'li bağımlılık, root olmayan kullanıcı, kısık yetki, sırsız ayar) burada denetlenir."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

import pytest
import yaml

from esm_agent import config as agent_config
from esm_orchestrator import cli
from esm_orchestrator.config import ConfigError, load_signing_key

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"


def test_dockerfile_is_pinned_hashed_and_non_root():
    text = (DEPLOY / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG PYTHON_IMAGE=python:3\.12[\w.-]*@sha256:[0-9a-f]{64}$", text, re.M)
    installs = [ln for ln in text.splitlines() if "pip install" in ln and "--no-deps" not in ln]
    assert installs and all("--require-hashes" in ln for ln in installs)
    assert "--no-build-isolation" in text                       # derlemede kilitsiz setuptools inmez
    assert re.search(r"^USER 10001:10001$", text, re.M)
    assert "ORC_DATABASE_URL=" not in text and "PASSWORD" not in text


def test_compose_services_are_hardened_and_secretless():
    doc = yaml.safe_load((DEPLOY / "compose.yaml").read_text(encoding="utf-8"))
    for name, svc in doc["services"].items():
        assert "no-new-privileges:true" in svc.get("security_opt", []), name
        assert svc.get("cap_drop") == ["ALL"], name
        image = svc["image"]
        assert image.startswith("esm-orchestrator:") or re.search(r"@sha256:[0-9a-f]{64}$", image), name
        env = svc.get("environment") or {}
        for key in env:
            assert not re.search(r"PASSWORD$|_URL$|TOKEN", key) or key in ("ORC_PUBLIC_URL",), (name, key)
    orc = doc["services"]["orchestrator"]
    assert orc["read_only"] and all(p.startswith("127.0.0.1:") for p in orc["ports"])
    assert doc["networks"]["backend"]["internal"] is True
    assert "ports" not in doc["services"]["db"]
    assert doc["services"]["db"]["networks"] == ["backend"]
    # İmza anahtarı yenileme .env ile yapılır (ADR-0013); prepare yalnız öntanımlı adla ve yoksa anahtar üretir, böylece
    # yanlış yazılmış bir ad sessizce yeni anahtar üretmez.
    env = doc["x-orc-env"]
    assert env["ORC_SIGNING_KEY_FILE"] == "/var/lib/esm/keys/${ORC_SIGNING_KEY:-signing.key}"
    assert {"ORC_SIGNING_KEY_NEXT_FILE", "ORC_SIGNING_KEYS_RETIRED"} <= set(env)
    # Bildirim ve sızmış parola listesi (ADR-0014, ADR-0015): sırlar kurum dizinindeki dosyalardan, salt okunur.
    for key in ("ORC_SMTP_PASSWORD_FILE", "ORC_WEBHOOK_URL_FILE", "ORC_WEBHOOK_SECRET_FILE", "ORC_BREACHED_PASSWORDS_FILE"):
        assert env[key].startswith("${") and "/etc/esm/kurum/" in env[key], key
    assert "./kurum:/etc/esm/kurum:ro" in orc["volumes"]
    prepare = " ".join(doc["services"]["prepare"]["entrypoint"])
    assert 'if [ "$$ORC_SIGNING_KEY_FILE" = /var/lib/esm/keys/signing.key ]; then esm-orchestrator keygen --if-missing' \
        in prepare


def test_db_init_creates_non_superuser_without_secret_in_argv():
    text = (DEPLOY / "db-init" / "10-orc-role.sh").read_text(encoding="utf-8")
    assert "\\set pw `cat /run/esm-secrets/orc_db_password`" in text
    assert "SUPERUSER" not in text and "CREATE ROLE orc LOGIN PASSWORD :'pw'" in text
    assert "\nset " not in text                                  # giriş betiği "source" eder


def test_secrets_init_prints_no_values():
    text = (DEPLOY / "init" / "secrets.sh").read_text(encoding="utf-8")
    assert "umask 077" in text and "chmod 0600" in text
    echoes = [ln for ln in text.splitlines() if ln.strip().startswith("echo")]
    assert echoes and all("$" not in ln for ln in echoes)


@pytest.mark.parametrize(("path", "user"), [("agent/esm-agent@.service", "esm-agent"), ("esm-orchestrator.service", "esm")])
def test_systemd_units_are_sandboxed(path, user):
    unit = (DEPLOY / path).read_text(encoding="utf-8")
    for line in (f"User={user}\n", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes",
                 "CapabilityBoundingSet=\n", "PrivateTmp=yes", "UMask=0077",
                 "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX", "SystemCallFilter=~@privileged @resources"):
        assert line in unit, line
    assert "PASSWORD" not in unit and "ORC_DATABASE_URL=" not in unit       # sır birim dosyasına yazılmaz


def test_sample_agent_config_loads(tmp_path):
    from esm_orchestrator.core import signing
    doc = yaml.safe_load((DEPLOY / "agent" / "agent.ornek.yaml").read_text(encoding="utf-8"))
    key = signing.new_private_key()
    files = {"token_file": "esm_agt_deneme", "url_file": "postgresql://esm_agent@db/grc?sslmode=verify-full"}
    for name, value in files.items():
        p = tmp_path / name
        p.write_text(value)
        p.chmod(0o600)
    (tmp_path / "orchestrator.pub").write_bytes(signing.public_pem(key))
    doc["orchestrator"].update(token_file=str(tmp_path / "token_file"), public_key_file=str(tmp_path / "orchestrator.pub"))
    doc["database"]["url_file"] = str(tmp_path / "url_file")
    cfg = agent_config.from_dict(doc)
    assert cfg.app == "grc" and cfg.env == "test" and cfg.producer.enabled and cfg.consumer_enabled
    assert cfg.orchestrator_url.startswith("https://") and cfg.producer.share_schemas == ("grc_share_v*",)


def test_requirements_are_fully_hashed():
    for f in sorted((ROOT / "requirements").glob("*.txt")):
        lines = f.read_text(encoding="utf-8").splitlines()
        pins = [i for i, ln in enumerate(lines) if re.match(r"^[A-Za-z0-9_.\-\[\]]+==", ln)]
        assert pins, f.name
        for i in pins:
            assert lines[i].endswith("\\") and "--hash=sha256:" in lines[i + 1], (f.name, lines[i])


def test_keygen_if_missing_keeps_key(tmp_path, capsys):
    out = tmp_path / "keys" / "signing.key"
    assert cli.main(["keygen", "--out", str(out)]) == 0
    first = out.read_bytes()
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert cli.main(["keygen", "--out", str(out), "--if-missing"]) == 0
    assert out.read_bytes() == first and "zaten var" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["keygen", "--out", str(out)])                 # --force ya da --if-missing olmadan dokunmaz


def test_signing_key_permissions_enforced_in_production(tmp_path):
    out = tmp_path / "signing.key"
    assert cli.main(["keygen", "--out", str(out)]) == 0
    assert load_signing_key(str(out), development=False)
    out.chmod(0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load_signing_key(str(out), development=False)
    assert load_signing_key(str(out), development=True)          # geliştirme kipinde yalnız uyarı yok sayılır
    (tmp_path / "bozuk.key").write_text("anahtar değil")
    (tmp_path / "bozuk.key").chmod(0o600)
    with pytest.raises(ConfigError, match="Ed25519"):
        load_signing_key(str(tmp_path / "bozuk.key"), development=False)


@pytest.mark.parametrize(("url", "warn"), [
    ("postgresql://orc:x@127.0.0.1:5432/orc", False),
    ("postgresql://orc@/orc?host=/var/run/postgresql", False),
    ("postgresql://orc:x@db.kurum.example:5432/orc?sslmode=verify-full", False),
    ("postgresql://orc:x@db.kurum.example:5432/orc?sslmode=require", True),
    ("host=db.kurum.example dbname=orc user=orc", True),
])
def test_db_transport_note(url, warn):
    note = cli._db_transport_note(url)
    assert bool(note) is warn
    assert note is None or "x@" not in note                     # adres (parola) iletiye girmez


def test_workflow_actions_are_pinned_and_do_not_persist_credentials():
    """GitHub eylemleri tam commit özetiyle sabit (CLAUDE.md); checkout git kimliğini diskte bırakmaz."""
    for wf_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf_path.read_text(encoding="utf-8")
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)
        assert uses, wf_path
        bad = [u for u in uses if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u)]
        assert not bad, f"{wf_path.name}: özetle sabitlenmemiş eylem {bad}"
        for job in yaml.safe_load(text)["jobs"].values():
            for st in job.get("steps", []):
                if str(st.get("uses", "")).startswith("actions/checkout@"):
                    assert (st.get("with") or {}).get("persist-credentials") is False, wf_path.name
