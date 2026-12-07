"""SBOM üreticisi (ADR-0019): kilit dosyasıyla bire bir bileşenler, özetler, bağımlılık ağacı, taban imaj, yeniden
üretilebilirlik. CycloneDX 1.5 şemasına uygunluk geliştirmede şema doğrulayıcısıyla denetlendi; CI çıktıyı iş yapıtı
olarak saklar."""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("esm_sbom", ROOT / "tools" / "sbom.py")
sbom = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sbom)


def _pins(path: Path) -> dict[str, str]:
    return {sbom.normalize(m[1]): m[2] for m in re.finditer(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", path.read_text(),
                                                            re.M)}


def test_components_match_the_lock_files_with_hashes():
    bom = sbom.build(commit="abc123", epoch=0)
    assert bom["bomFormat"] == "CycloneDX" and bom["specVersion"] == "1.5"
    required = {c["name"]: c for c in bom["components"] if c.get("scope") == "required"}
    excluded = {c["name"]: c for c in bom["components"] if c.get("scope") == "excluded"}
    assert {n: c["version"] for n, c in required.items()} == _pins(ROOT / "requirements" / "app.txt")
    assert {n: c["version"] for n, c in excluded.items()} == _pins(ROOT / "requirements" / "build.txt")
    lock = (ROOT / "requirements" / "app.txt").read_text()
    for c in required.values():
        assert c["purl"] == f"pkg:pypi/{c['name']}@{c['version']}" and c["hashes"]
        assert all(h["alg"] == "SHA-256" and f"sha256:{h['content']}" in lock for h in c["hashes"])
    image = next(c for c in bom["components"] if c["type"] == "container")
    digest = re.search(r"ARG PYTHON_IMAGE=\S+@sha256:([0-9a-f]{64})", (ROOT / "deploy" / "Dockerfile").read_text())[1]
    assert image["hashes"] == [{"alg": "SHA-256", "content": digest}] and digest in image["purl"]


def test_dependency_graph_is_closed_and_rooted_at_the_app():
    bom = sbom.build(commit="abc123", epoch=0)
    me = bom["metadata"]["component"]["bom-ref"]
    refs = {c["bom-ref"] for c in bom["components"]} | {me}
    graph = {d["ref"]: d["dependsOn"] for d in bom["dependencies"]}
    assert all(ref in refs for ref in graph) and all(ch in refs for chs in graph.values() for ch in chs)
    direct = {re.sub(r"\[.*\]", "", line).strip() for line in (ROOT / "requirements" / "app.in").read_text().splitlines()
              if line.strip() and not line.startswith("#")}
    assert {r.split("/")[1].split("@")[0] for r in graph[me]} == {sbom.normalize(d) for d in direct}
    reachable, todo = set(), [me]
    while todo:                                           # her çalışma zamanı paketi uygulamadan erişilebilir
        for ch in graph.get(todo.pop(), []):
            if ch not in reachable:
                reachable.add(ch)
                todo.append(ch)
    assert reachable == {c["bom-ref"] for c in bom["components"] if c.get("scope") == "required"}


def test_output_is_reproducible_and_main_writes_the_file(tmp_path, monkeypatch):
    a, b = sbom.build(commit="abc123", epoch=1765000000), sbom.build(commit="abc123", epoch=1765000000)
    assert a == b and a["metadata"]["timestamp"] == "2025-12-06T05:46:40Z"
    assert sbom.build(commit="def456", epoch=1765000000)["serialNumber"] != a["serialNumber"]
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1765000000")
    out = tmp_path / "sbom.cdx.json"
    assert sbom.main(["--output", str(out), "--commit", "abc123"]) == 0
    assert json.loads(out.read_text()) == a


def test_lock_without_hashes_or_unpinned_image_is_rejected():
    with pytest.raises(ValueError, match="özet yok"):
        sbom.parse_lock("fastapi==1.0\n    # via -r app.in\n")
    with pytest.raises(ValueError, match="özetle sabitlenmemiş"):
        sbom.base_image("ARG PYTHON_IMAGE=python:3.12-slim\n")
    parsed = sbom.parse_lock("A_b==1.0 \\\n    --hash=sha256:" + "0" * 64 + "\n    # via\n    #   x\n    #   -r app.in\n")
    assert parsed["a-b"]["via"] == ["x", "@app"]
