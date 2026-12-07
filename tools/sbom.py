"""CycloneDX 1.5 SBOM (yazılım malzeme listesi), hash ile kilitli bağımlılık dosyalarından ve Dockerfile'dan (ADR-0019).

Yalnız standart kitaplık: yeni araç ya da bağımlılık yok. Kaynaklar:

- ``requirements/app.txt``: imajdaki çalışma zamanı paketleri (sürüm, izin verilen dağıtımların SHA-256 özetleri) ve
  ``# via`` satırlarından bağımlılık ağacı. ``-r app.in`` ile gelenler uygulamanın doğrudan bağımlılığıdır.
- ``requirements/build.txt``: yalnız imaj derlenirken kullanılan araçlar (``scope: excluded``; imaja girmez).
- ``deploy/Dockerfile``: özetle sabitlenmiş taban imaj (``container`` bileşeni). Taban imajın içindeki işletim sistemi
  paketleri burada **sayılmaz**; o, imaj taraması ister (bkz. ADR-0019, proje sahibinin kararı).

Çıktı yeniden üretilebilir: aynı girdiler ve aynı ``SOURCE_DATE_EPOCH`` aynı dosyayı verir (seri numarası içerikten
türetilir). Kullanım::

    python tools/sbom.py --output sbom.cdx.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/Gokhanagingil/orchestrator"
_PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s\\;]+)")
_HASH = re.compile(r"--hash=sha256:(?P<h>[0-9a-f]{64})")
_IMAGE = re.compile(r"^ARG PYTHON_IMAGE=(?P<repo>[a-z0-9./-]+):(?P<tag>[A-Za-z0-9._-]+)@sha256:(?P<digest>[0-9a-f]{64})$", re.M)


def normalize(name: str) -> str:
    """PEP 503 adı (purl için)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text: str) -> dict[str, dict[str, Any]]:
    """``uv pip compile --generate-hashes`` çıktısı: paket → sürüm, özetler, kimden geldiği (``# via``)."""
    out: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] | None = None
    via_block = False
    for raw in text.splitlines():
        line = raw.strip()
        m = _PIN.match(raw)
        if m:
            current = {"name": normalize(m["name"]), "version": m["version"], "hashes": [], "via": []}
            out[current["name"]] = current
            via_block = False
            current["hashes"] += _HASH.findall(raw)
            continue
        if current is None:
            continue
        current["hashes"] += _HASH.findall(line)
        if line.startswith("# via"):
            rest = line[len("# via"):].strip()
            via_block = not rest
            if rest:
                current["via"].append(rest)
        elif via_block and line.startswith("#   "):
            current["via"].append(line[4:].strip())
        elif not line.startswith("#"):
            via_block = False
    for pkg in out.values():
        pkg["via"] = ["@app" if v.startswith("-r ") else normalize(v) for v in pkg["via"]]
        if not pkg["hashes"]:
            raise ValueError(f"{pkg['name']}: özet yok (dosya --generate-hashes ile üretilmeli)")
    return out


def purl(pkg: dict[str, Any]) -> str:
    return f"pkg:pypi/{pkg['name']}@{pkg['version']}"


def project_version(pyproject: str) -> str:
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    if not m:
        raise ValueError("pyproject.toml: sürüm bulunamadı")
    return m.group(1)


def base_image(dockerfile: str) -> dict[str, Any]:
    m = _IMAGE.search(dockerfile)
    if not m:
        raise ValueError("Dockerfile: taban imaj özetle sabitlenmemiş (ARG PYTHON_IMAGE=…@sha256:…)")
    repo = m["repo"] if "/" in m["repo"] else f"library/{m['repo']}"
    ref = f"pkg:docker/{repo}@sha256%3A{m['digest']}?tag={m['tag']}"
    return {"type": "container", "bom-ref": ref, "name": m["repo"], "version": m["tag"], "purl": ref,
            "hashes": [{"alg": "SHA-256", "content": m["digest"]}],
            "description": "Taban imaj (özetle sabit). İçindeki işletim sistemi paketleri bu listede sayılmaz."}


def build(root: Path = ROOT, *, commit: str | None = None, epoch: int | None = None) -> dict[str, Any]:
    app = parse_lock((root / "requirements" / "app.txt").read_text(encoding="utf-8"))
    tools = parse_lock((root / "requirements" / "build.txt").read_text(encoding="utf-8"))
    version = project_version((root / "pyproject.toml").read_text(encoding="utf-8"))
    image = base_image((root / "deploy" / "Dockerfile").read_text(encoding="utf-8"))
    me = f"pkg:github/gokhanagingil/orchestrator@{commit or version}"

    def component(pkg: dict[str, Any], scope: str) -> dict[str, Any]:
        return {"type": "library", "bom-ref": purl(pkg) if scope == "required" else f"{purl(pkg)}#derleme",
                "name": pkg["name"], "version": pkg["version"], "scope": scope, "purl": purl(pkg),
                "hashes": [{"alg": "SHA-256", "content": h} for h in sorted(set(pkg["hashes"]))]}

    components = [component(p, "required") for p in sorted(app.values(), key=lambda p: p["name"])]
    components += [component(p, "excluded") for p in sorted(tools.values(), key=lambda p: p["name"])]
    components.append(image)
    deps: dict[str, set[str]] = {me: set()}
    for pkg in app.values():
        deps.setdefault(purl(pkg), set())
        for parent in pkg["via"]:
            if parent == "@app":
                deps[me].add(purl(pkg))
            elif parent in app:
                deps.setdefault(purl(app[parent]), set()).add(purl(pkg))
    dependencies = [{"ref": ref, "dependsOn": sorted(children)} for ref, children in sorted(deps.items())]
    when = datetime.fromtimestamp(epoch, UTC) if epoch is not None else datetime.now(UTC).replace(microsecond=0)
    bom: dict[str, Any] = {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "metadata": {
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": [{"vendor": "esm-orchestrator", "name": "tools/sbom.py", "version": version}],
            "component": {"type": "application", "bom-ref": me, "name": "esm-orchestrator", "version": version,
                          "purl": me, "externalReferences": [{"type": "vcs", "url": REPO_URL}],
                          "properties": [{"name": "esm:git_commit", "value": commit or ""},
                                         {"name": "esm:base_image", "value": image["purl"]}]},
        },
        "components": components, "dependencies": dependencies,
    }
    digest = hashlib.sha256(json.dumps(bom, sort_keys=True).encode()).hexdigest()
    bom["serialNumber"] = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{REPO_URL}#sbom-{digest}')}"
    return bom


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CycloneDX 1.5 SBOM üretir (hash ile kilitli bağımlılıklardan).")
    ap.add_argument("--output", "-o", default="-", help="dosya yolu; '-' standart çıktı")
    ap.add_argument("--commit", default=os.environ.get("GITHUB_SHA"), help="git işlemesi (öntanımlı GITHUB_SHA)")
    args = ap.parse_args(argv)
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    bom = build(commit=args.commit, epoch=int(epoch) if epoch else None)
    text = json.dumps(bom, ensure_ascii=False, indent=2) + "\n"
    if args.output == "-":
        sys.stdout.write(text)
    else:
        Path(args.output).write_text(text, encoding="utf-8")
        required = sum(1 for c in bom["components"] if c.get("scope") == "required")
        print(f"SBOM yazıldı: {args.output} ({required} çalışma zamanı paketi, {len(bom['components'])} bileşen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
