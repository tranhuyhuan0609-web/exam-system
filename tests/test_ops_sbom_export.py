"""GATE-09: CycloneDX SBOM export (backend + frontend) and the licence audit run on what was exported."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.ops import sbom_export

LOCK = {
    "name": "web",
    "lockfileVersion": 3,
    "packages": {
        "": {"name": "web", "version": "0.1.0"},
        "node_modules/next": {"version": "15.0.0", "license": "MIT"},
        "node_modules/@scope/ui": {"version": "1.2.3", "license": "(MIT OR Apache-2.0)"},
        "node_modules/vitest": {"version": "2.0.0", "license": "MIT", "dev": True},
        "node_modules/next/node_modules/semver": {"version": "7.6.0", "license": "ISC"},
        "node_modules/local-pkg": {"resolved": "../pkg", "link": True},
    },
}


def _repo(tmp_path: Path, lock: dict | None = None, requirements: str = "sqlalchemy\n") -> Path:
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package-lock.json").write_text(json.dumps(lock or LOCK), encoding="utf-8")
    (tmp_path / "requirements.txt").write_text(requirements, encoding="utf-8")
    return tmp_path


def test_builtin_frontend_sbom_keeps_runtime_packages_only(tmp_path):
    doc = sbom_export.builtin_frontend_sbom(_repo(tmp_path) / "frontend" / "package-lock.json")
    assert doc["bomFormat"] == "CycloneDX" and doc["specVersion"] == "1.5"
    assert doc["serialNumber"].startswith("urn:uuid:") and doc["metadata"]["component"]["name"] == "web"
    names = {(c["name"], c["version"]) for c in doc["components"]}
    assert names == {("next", "15.0.0"), ("@scope/ui", "1.2.3"), ("semver", "7.6.0")}  # no dev, no link, no root
    ui = next(c for c in doc["components"] if c["name"] == "@scope/ui")
    assert ui["purl"] == "pkg:npm/%40scope/ui@1.2.3"  # purl spec: the scope's "@" is percent-encoded
    assert ui["licenses"] == [{"expression": "(MIT OR Apache-2.0)"}]


def test_lockfile_v1_is_refused(tmp_path):
    path = tmp_path / "package-lock.json"
    path.write_text(json.dumps({"lockfileVersion": 1, "dependencies": {}}), encoding="utf-8")
    with pytest.raises(sbom_export.SbomExportError, match="lockfileVersion"):
        sbom_export.builtin_frontend_sbom(path)


def test_builtin_backend_sbom_covers_the_installed_requirement_closure(tmp_path):
    doc = sbom_export.builtin_backend_sbom(_repo(tmp_path, requirements="sqlalchemy>=2\n"))
    names = {c["name"].lower() for c in doc["components"]}
    assert "sqlalchemy" in names
    assert "typing-extensions" in {n.replace("_", "-") for n in names}  # pulled in by sqlalchemy
    for component in doc["components"]:
        assert component["purl"].startswith("pkg:pypi/") and component["bom-ref"] == component["purl"]


def test_export_writes_both_sboms_and_a_passing_summary(tmp_path):
    root = _repo(tmp_path)
    report = sbom_export.export(tmp_path / "out", backend_tool="builtin", frontend_tool="builtin", root=root)
    assert report["passed"] is True
    assert set(report["sboms"]) == {"backend", "frontend"}
    assert report["sboms"]["frontend"]["components"] == 3
    for name in ("backend.cdx.json", "frontend.cdx.json", "sbom-summary.json"):
        assert (tmp_path / "out" / name).is_file()
    assert json.loads((tmp_path / "out" / "frontend.cdx.json").read_text(encoding="utf-8"))["bomFormat"] == "CycloneDX"


def test_an_agpl_runtime_package_fails_the_export(tmp_path, monkeypatch, capsys):
    lock = json.loads(json.dumps(LOCK))
    lock["packages"]["node_modules/copyleft"] = {"version": "1.0.0", "license": "AGPL-3.0-only"}
    root = _repo(tmp_path, lock)
    report = sbom_export.export(tmp_path / "out", backend_tool="skip", frontend_tool="builtin", root=root)
    assert report["passed"] is False
    assert any("copyleft@1.0.0" in b for b in report["sboms"]["frontend"]["blocking"])

    real_export = sbom_export.export
    monkeypatch.setattr(sbom_export, "export", lambda out, **kw: real_export(out, root=root, **kw))
    assert (
        sbom_export.main(["--out", str(tmp_path / "o2"), "--backend-tool", "skip", "--frontend-tool", "builtin"]) == 1
    )
    assert "AGPL-3.0-only" in capsys.readouterr().out


def test_missing_lockfile_or_tool_is_exit_2(tmp_path, monkeypatch):
    root = tmp_path
    (root / "frontend").mkdir()
    with pytest.raises(sbom_export.SbomExportError, match="no lockfile"):
        sbom_export.frontend_sbom("builtin", root / "frontend")
    monkeypatch.setattr(sbom_export.shutil, "which", lambda name: None)
    with pytest.raises(sbom_export.SbomExportError, match="cyclonedx-py is not installed"):
        sbom_export.backend_sbom("cyclonedx-py", root)

    def broken(out, **kwargs):
        raise sbom_export.SbomExportError("no lockfile")

    monkeypatch.setattr(sbom_export, "export", broken)
    assert sbom_export.main(["--out", str(tmp_path / "o")]) == 2


def test_auto_uses_npm_sbom_read_only_when_npm_exists(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"bomFormat": "CycloneDX", "components": []}))

    monkeypatch.setattr(sbom_export.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(sbom_export.subprocess, "run", fake_run)
    document, tool = sbom_export.frontend_sbom("auto", root / "frontend")
    assert tool == "npm sbom" and document["bomFormat"] == "CycloneDX"
    argv, kwargs = calls[0]
    assert argv[1:] == ["sbom", "--sbom-format", "cyclonedx", "--package-lock-only", "--omit", "dev"]
    assert kwargs["cwd"] == root / "frontend"


def test_a_tool_that_prints_no_cyclonedx_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        sbom_export.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 0, stdout='{"x": 1}')
    )
    with pytest.raises(sbom_export.SbomExportError, match="CycloneDX"):
        sbom_export._run_tool(["npm"], tmp_path)
    monkeypatch.setattr(
        sbom_export.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 3, stdout="", stderr="boom")
    )
    with pytest.raises(sbom_export.SbomExportError, match="exited 3"):
        sbom_export._run_tool(["npm"], tmp_path)
