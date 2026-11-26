"""GATE-09: export CycloneDX 1.5 SBOMs of the release (backend + frontend) and run the ADR-010 licence audit on them.

    python -m app.ops.sbom_export --out dist/sbom            # backend.cdx.json, frontend.cdx.json, sbom-summary.json

Backend: `cyclonedx-py requirements` when that tool is installed (`--backend-tool cyclonedx-py`), otherwise the
built-in generator: the closure of `requirements.txt` over the installed distributions (optional extras excluded),
with the licence each one declares and a `pkg:pypi` purl.

Frontend: `npm sbom --sbom-format cyclonedx --package-lock-only --omit dev`, run inside `frontend/` (read-only: the
lockfile is read, nothing is installed or written there); without npm, the built-in reader of
`frontend/package-lock.json` (runtime packages only, licence as declared in the lockfile).

Every SBOM goes through `audit_cyclonedx_sbom` (AGPL / SSPL and the ADR-010 banned packages block). Exit 0: no
blocking finding; 1: a blocking licence; 2: an SBOM could not be produced.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.ops.release_readiness import ROOT, installed_sbom, requirements_closure
from app.ops.sbom_license_audit import SbomAuditReport, audit_cyclonedx_sbom

SPEC_VERSION = "1.5"
TOOL_NAME = "app.ops.sbom_export"


class SbomExportError(RuntimeError):
    """An SBOM could not be produced."""


def _document(name: str, components: list[dict[str, Any]], tool: str) -> dict[str, Any]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "tools": [{"vendor": "ulp", "name": tool}],
            "component": {"type": "application", "name": name, "bom-ref": name},
        },
        "components": components,
    }


def _pypi_purl(name: str, version: str) -> str:
    return f"pkg:pypi/{quote(name.lower().replace('_', '-'), safe='')}@{quote(version, safe='')}"


def builtin_backend_sbom(root: Path = ROOT) -> dict[str, Any]:
    lines = (root / "requirements.txt").read_text(encoding="utf-8").splitlines()
    inventory = installed_sbom(requirements_closure(lines))
    components = []
    for entry in sorted(inventory["components"], key=lambda c: c["name"].lower()):
        purl = _pypi_purl(entry["name"], entry["version"])
        components.append({"type": "library", "bom-ref": purl, "purl": purl, **entry})
    return _document("exam-system-backend", components, TOOL_NAME)


def _npm_purl(name: str, version: str) -> str:
    return f"pkg:npm/{quote(name, safe='/')}@{quote(version, safe='')}"


def builtin_frontend_sbom(lockfile: Path) -> dict[str, Any]:
    """Runtime packages of an npm v2/v3 lockfile (`packages` map; `dev` packages left out)."""
    data = json.loads(lockfile.read_text(encoding="utf-8"))
    packages = data.get("packages")
    if not isinstance(packages, dict):
        raise SbomExportError(f"{lockfile.name}: lockfileVersion 2 or 3 expected (no `packages` map)")
    components: dict[str, dict[str, Any]] = {}
    for path, meta in packages.items():
        if not path or not isinstance(meta, dict) or meta.get("dev") or meta.get("link"):
            continue
        name = meta.get("name") or path.rsplit("node_modules/", 1)[-1]
        version = str(meta.get("version") or "")
        if not name or not version:
            continue
        purl = _npm_purl(name, version)
        entry: dict[str, Any] = {"type": "library", "bom-ref": purl, "purl": purl, "name": name, "version": version}
        licence = meta.get("license")
        if isinstance(licence, str) and licence.strip():
            entry["licenses"] = [{"expression": licence.strip()}]
        components.setdefault(purl, entry)
    root_name = str(data.get("name") or "exam-system-frontend")
    return _document(root_name, [components[k] for k in sorted(components)], TOOL_NAME)


def _run_tool(argv: list[str], cwd: Path) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False
    )
    if done.returncode != 0:
        raise SbomExportError(f"{argv[0]} exited {done.returncode}: {(done.stderr or done.stdout).strip()[-300:]}")
    try:
        document = json.loads(done.stdout)
    except ValueError as exc:
        raise SbomExportError(f"{argv[0]} did not print a JSON SBOM") from exc
    if not isinstance(document, dict) or document.get("bomFormat") != "CycloneDX":
        raise SbomExportError(f"{argv[0]} did not print a CycloneDX document")
    return document


def backend_sbom(tool: str, root: Path = ROOT) -> tuple[dict[str, Any], str]:
    found = shutil.which("cyclonedx-py")
    if tool == "cyclonedx-py" or (tool == "auto" and found):
        if not found:
            raise SbomExportError("cyclonedx-py is not installed (pip install cyclonedx-bom)")
        argv = [found, "requirements", str(root / "requirements.txt"), "--output-format", "JSON",
                "--spec-version", SPEC_VERSION]  # fmt: skip
        return _run_tool(argv, root), "cyclonedx-py"
    return builtin_backend_sbom(root), "builtin"


def frontend_sbom(tool: str, frontend: Path) -> tuple[dict[str, Any], str]:
    lockfile = frontend / "package-lock.json"
    if not lockfile.is_file():
        raise SbomExportError(f"no lockfile at {lockfile}")
    found = shutil.which("npm")
    if tool == "npm" or (tool == "auto" and found):
        if not found:
            raise SbomExportError("npm is not installed")
        argv = [found, "sbom", "--sbom-format", "cyclonedx", "--package-lock-only", "--omit", "dev"]
        return _run_tool(argv, frontend), "npm sbom"
    return builtin_frontend_sbom(lockfile), "builtin"


def _summary(audit: SbomAuditReport, tool: str, path: Path) -> dict[str, Any]:
    return {
        "file": str(path),
        "tool": tool,
        "components": audit.scanned_components,
        "blocking": [f"{v.package_name}@{v.version}: {v.license_id} ({v.reason})" for v in audit.blocking_violations],
        "warnings": [f"{v.package_name}@{v.version}: {v.license_id}" for v in audit.warnings],
        "passed": audit.passed,
    }


def export(out: Path, *, backend_tool: str = "auto", frontend_tool: str = "auto", root: Path = ROOT) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"generated_at": datetime.now(UTC).isoformat(), "sboms": {}}
    producers = {
        "backend": lambda: backend_sbom(backend_tool, root),
        "frontend": lambda: frontend_sbom(frontend_tool, root / "frontend"),
    }
    for name, produce in producers.items():
        if (name == "backend" and backend_tool == "skip") or (name == "frontend" and frontend_tool == "skip"):
            continue
        document, tool = produce()
        path = out / f"{name}.cdx.json"
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        report["sboms"][name] = _summary(audit_cyclonedx_sbom(document), tool, path)
    report["passed"] = all(s["passed"] for s in report["sboms"].values())
    (out / "sbom-summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Export CycloneDX SBOMs (GATE-09) and audit their licences.")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "sbom")
    parser.add_argument("--backend-tool", choices=("auto", "cyclonedx-py", "builtin", "skip"), default="auto")
    parser.add_argument("--frontend-tool", choices=("auto", "npm", "builtin", "skip"), default="auto")
    args = parser.parse_args(argv)
    try:
        report = export(args.out, backend_tool=args.backend_tool, frontend_tool=args.frontend_tool)
    except (SbomExportError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
