"""Inventory of the test files: which V1 code each one touches (imports, V1 fixtures, legacy URLs)."""

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])
V1_PREFIXES = (
    "app.routers",
    "app.ai",
    "app.application",
    "app.pipeline",
    "app.models",
    "app.security",
    "app.attempts",
    "app.deps",
    "app.templating",
    "app.scope",
    "app.plans",
    "app.services",
    "app.question_import",
    "app.question_rules",
    "app.import_templates",
    "app.curriculum_data",
    "app.grades_data",
    "app.sections_data",
    "app.demo_data",
    "app.text",
    "app.cli",
    "app.worker",
)
V1_FIXTURES = {"admin_client", "make_user", "db", "admin_csrf"}
URL = re.compile(r"""["'](/(?!api/v1|api/time)[a-z][a-zA-Z0-9_\-/{}.]*)""")


def imports(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            if node.module == "app":
                out |= {f"app.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
    return out


rows = []
for path in sorted(ROOT.glob("tests/**/test_*.py")):
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = imports(tree)
    v1 = sorted({m for m in mods if m.startswith(V1_PREFIXES)})
    v113 = sorted({m.split(".")[2] for m in mods if m.startswith("app.modules.") and len(m.split(".")) > 2})
    kernel = sorted(
        {
            ".".join(m.split(".")[:2])
            for m in mods
            if m.startswith(("app.platform", "app.contracts", "app.infrastructure", "app.domain", "app.ops"))
        }
    )
    local = sorted({m for m in mods if m.startswith("tests.")})
    fixtures = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
            fixtures |= {a.arg for a in node.args.args}
    legacy_urls = sorted({u for u in URL.findall(src) if not u.startswith(("/health", "/tmp", "/c/", "/usr", "/dev"))})
    rows.append(
        {
            "file": str(path.relative_to(ROOT)).replace("\\", "/"),
            "tests": sum(1 for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test")),
            "v1_imports": v1,
            "v113_modules": v113,
            "kernel": kernel,
            "test_helpers": local,
            "v1_fixtures": sorted(fixtures & V1_FIXTURES),
            "legacy_urls": legacy_urls[:12],
            "api_v1": "/api/v1" in src,
        }
    )
json.dump(rows, sys.stdout, ensure_ascii=False, indent=1)
