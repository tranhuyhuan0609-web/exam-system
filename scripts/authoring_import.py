"""Import questions and lessons written outside the app (an AI agent such as Antigravity, or a teacher) - dev tool.

Two authoring workspaces write plain files; this command checks them and files them in the tenant's own bank as
DRAFTs (internal: nothing is published or promoted here; Flow 2 / Flow 3 and the editors take it from there).

    python scripts/authoring_import.py catalog  --subject toan_12 --out authoring/catalog
    python scripts/authoring_import.py questions --dir authoring/questions/out            # check only
    python scripts/authoring_import.py questions --dir authoring/questions/out --apply
    python scripts/authoring_import.py lessons   --dir authoring/lessons/out --apply

Questions: `*.jsonl`, one JSON object per line (see authoring/questions/AGENTS.md):
    {"id": "toan12-c1b1d2-001", "skill": "toan-12.c1.b1.d2", "item_type": "SINGLE_CHOICE",
     "difficulty": "TH", "stem": "...$y=x^3-3x$...", "options": ["...", "...", "...", "..."],
     "answer": "B", "solution": "Bước 1 ...", "sympy": "optional expression equal to a numeric answer"}
Lessons: `*.md` with a front matter (see authoring/lessons/AGENTS.md); `## ` sections become content blocks.

Re-running is safe: a question already in the bank (same content) is reported, a lesson slug already used is skipped.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain.third_party_scrub import scrub_third_party, strip_fake_image_links  # noqa: E402 (pure)

ITEM_TYPES = ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC")
LEVELS = ("NB", "TH", "VD", "VDC")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,60}$")
CODE_PREFIX = "AUTH-"
# lesson `## ` headings -> content block types (accent-insensitive prefixes)
SECTION_BLOCKS = (
    (("cong thuc",), "FORMULA_BOX"),
    (("phuong phap", "cac buoc", "quy trinh"), "METHOD_STEPS"),
    (("vi du", "bai tap mau"), "WORKED_EXAMPLE"),
    (("luu y", "chu y", "meo", "sai lam"), "TIP_WARNING"),
)


def _fold(text: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in plain if unicodedata.category(c) != "Mn").lower().strip()


def _clean(text: str) -> str:
    return scrub_third_party(strip_fake_image_links(text or "")) or ""


@dataclass(slots=True)
class AuthoredQuestion:
    id: str
    skill: str
    item_type: str
    difficulty: str
    stem: str
    options: list[str]
    answer: Any
    solution: str
    sympy: str | None
    errors: list[str] = field(default_factory=list)

    @property
    def stable_code(self) -> str:
        return CODE_PREFIX + self.id.upper()


def parse_question(raw: dict[str, Any]) -> AuthoredQuestion:
    """One authored question with every problem found in it (`errors` empty: ready to store)."""
    q = AuthoredQuestion(
        id=str(raw.get("id") or "").strip().lower(), skill=str(raw.get("skill") or "").strip(),
        item_type=str(raw.get("item_type") or "").strip().upper(),
        difficulty=str(raw.get("difficulty") or "TH").strip().upper(), stem=_clean(str(raw.get("stem") or "")),
        options=[_clean(str(o)) for o in (raw.get("options") or [])], answer=raw.get("answer"),
        solution=_clean(str(raw.get("solution") or "")), sympy=(str(raw["sympy"]).strip() or None)
        if raw.get("sympy") else None,
    )  # fmt: skip
    if not ID_RE.fullmatch(q.id):
        q.errors.append("id: 3-61 chars of a-z 0-9 - _")
    if not q.skill:
        q.errors.append("skill: missing (a dạng code from the catalog, e.g. toan-12.c1.b1.d2)")
    if q.item_type not in ITEM_TYPES:
        q.errors.append(f"item_type: one of {', '.join(ITEM_TYPES)}")
    if q.difficulty not in LEVELS:
        q.errors.append(f"difficulty: one of {', '.join(LEVELS)}")
    if len(q.stem) < 10:
        q.errors.append("stem: empty or too short")
    if q.stem.replace("\\$", "").count("$") % 2:
        q.errors.append("stem: unpaired $")
    want = {"SINGLE_CHOICE": 4, "CLUSTER_TRUE_FALSE": 4, "SHORT_NUMERIC": 0}.get(q.item_type)
    if want is not None and len(q.options) != want:
        q.errors.append(f"options: {want} needed for {q.item_type}, got {len(q.options)}")
    if any(not o for o in q.options):
        q.errors.append("options: an empty option")
    if len(q.solution) < 20:
        q.errors.append("solution: a worked solution is required")
    if not q.errors:
        from app.infrastructure.ai_solver import answer_schema_for

        keys = "abcd" if q.item_type == "CLUSTER_TRUE_FALSE" else "ABCD"
        if answer_schema_for(q.item_type, q.answer, options=list(zip(keys, q.options, strict=False))) is None:
            q.errors.append(f"answer: {q.answer!r} does not fit {q.item_type}")
    return q


@dataclass(slots=True)
class AuthoredLesson:
    id: str
    title: str
    content_type: str
    node: str
    summary: str
    blocks: list[tuple[str, dict[str, Any]]]
    errors: list[str] = field(default_factory=list)


def _block_type(heading: str) -> str:
    folded = _fold(heading)
    for prefixes, block in SECTION_BLOCKS:
        if any(folded.startswith(p) for p in prefixes):
            return block
    return "THEORY_SUMMARY"


def parse_lesson(text: str) -> AuthoredLesson:
    """A lesson file: `---` front matter (id, title, type, node), then `## ` sections, each one content block.

    A `### Lời giải` sub-section inside an example becomes that example's `solution_md`."""
    meta: dict[str, str] = {}
    body = text
    if m := re.match(r"^﻿?---\s*\n(.*?)\n---\s*\n", text, re.DOTALL):
        body = text[m.end() :]
        for line in m.group(1).splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                meta[k.strip().lower()] = v.strip().strip("\"'")
    lesson = AuthoredLesson(
        id=meta.get("id", "").lower(), title=meta.get("title", ""), content_type=meta.get("type", "LESSON").upper(),
        node=meta.get("node", ""), summary=_clean(meta.get("summary", "")), blocks=[],
    )  # fmt: skip
    if not ID_RE.fullmatch(lesson.id):
        lesson.errors.append("id: 3-61 chars of a-z 0-9 - _")
    if len(lesson.title) < 5:
        lesson.errors.append("title: missing")
    if lesson.content_type not in ("LESSON", "DOCUMENT", "ARTICLE"):
        lesson.errors.append("type: LESSON, DOCUMENT or ARTICLE")
    if not lesson.node:
        lesson.errors.append("node: missing (a bài or dạng code from the catalog)")
    sections = re.split(r"(?m)^##\s+(.+?)\s*$", body)
    intro = _clean(sections[0])
    if intro:
        lesson.blocks.append(("THEORY_SUMMARY", {"text": intro}))
    for heading, content in zip(sections[1::2], sections[2::2], strict=False):
        block = _block_type(heading)
        content = content.strip()
        if block == "WORKED_EXAMPLE":
            parts = re.split(r"(?m)^###\s+(?:Lời giải|Giải)\s*:?\s*$", content, maxsplit=1)
            problem, solution = parts[0], (parts[1] if len(parts) > 1 else "")
            payload: dict[str, Any] = {"heading": heading.strip(), "text": _clean(problem)}
            if _clean(solution):
                payload["solution_md"] = _clean(solution)
        else:
            payload = {"heading": heading.strip(), "text": _clean(content)}
        if payload["text"]:
            lesson.blocks.append((block, payload))
    if not lesson.blocks:
        lesson.errors.append("body: no content")
    if not lesson.summary and lesson.blocks:
        first = lesson.blocks[0][1]["text"]
        lesson.summary = first[:480] + ("…" if len(first) > 480 else "")
    return lesson


# ---------------------------------------------------------------------------------------------------- database ---


async def _context(tenant_slug: str, operator: str | None) -> tuple[uuid.UUID, uuid.UUID | None]:
    from app.cli import _operator_user, _tenant_id_by_slug

    tenant_id = await _tenant_id_by_slug(tenant_slug)
    if tenant_id is None:
        raise SystemExit(f"NO_SUCH_TENANT {tenant_slug!r}")
    actor = await _operator_user(tenant_id, uuid.UUID(operator) if operator else None)
    return tenant_id, actor


async def _nodes(session: Any) -> dict[str, Any]:
    from app.modules.taxonomy.public import list_taxonomy_hints

    out: dict[str, Any] = {}
    for root in ("k12",):
        for h in await list_taxonomy_hints(session, root_path=root, limit=2000):
            out[h.code] = out[h.code_path] = h
    if len(out) < 4000:  # list_taxonomy_hints caps at 2000 rows: walk the subjects one by one
        for subject in {h.code_path.split(".")[1] for h in list(out.values()) if h.code_path.count(".") >= 1}:
            for h in await list_taxonomy_hints(session, root_path=f"k12.{subject}", limit=2000):
                out[h.code] = out[h.code_path] = h
    return out


async def _curriculum_of(session: Any, node: Any, nodes: dict[str, Any]) -> uuid.UUID | None:
    from sqlalchemy import text

    path = node.code_path
    while path.count(".") >= 3:
        hint = nodes.get(path)
        if hint is not None:
            cid = (
                await session.execute(
                    text("SELECT curriculum_node_id FROM taxonomy_mappings WHERE taxonomy_node_id = :n "
                         "ORDER BY mapping_weight DESC NULLS LAST LIMIT 1"),  # fmt: skip
                    {"n": hint.id},
                )
            ).scalar_one_or_none()
            if cid is not None:
                return cid
        path = path.rsplit(".", 1)[0]
    return None


def _files(args: argparse.Namespace, pattern: str) -> list[Path]:
    """The authored files of `--dir`; the `_example` files are checked but never stored."""
    files = sorted(p for p in Path(args.dir).glob(f"**/{pattern}") if p.name.upper() not in ("AGENTS.MD", "README.MD"))
    return [p for p in files if not (args.apply and p.name.startswith("_"))]


async def run_catalog(args: argparse.Namespace) -> int:
    from app.platform.tenancy import tenant_transaction

    tenant_id, _ = await _context(args.tenant, None)
    async with tenant_transaction(tenant_id) as s:
        nodes = await _nodes(s)
    root = next((h for h in nodes.values() if h.code_path.endswith("." + args.subject)), None)
    if root is None:
        raise SystemExit(f"NO_SUCH_SUBJECT {args.subject!r} (e.g. toan_12, vat_li_11, hoa_hoc_10)")
    rows = sorted({h.code_path: h for h in nodes.values() if h.code_path.startswith(root.code_path + ".")}.values(),
                  key=lambda h: [int(x[1:]) if x[1:].isdigit() else 0 for x in h.code_path.split(".")[3:]])  # fmt: skip
    lines = [f"# Danh mục bài & dạng – {root.name}", "", f"Gốc: `{root.code_path}`", "",
             "Dùng **mã ở cột Mã** cho trường `skill` (câu hỏi) hoặc `node` (bài giảng).", ""]  # fmt: skip
    for h in rows:
        depth = h.code_path.count(".") - root.code_path.count(".")
        lines.append(f"{'  ' * (depth - 1)}- `{h.code}` — {h.name} ({h.node_type})")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{args.subject}.md"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{target}: {len(rows)} nodes")
    return 0


async def run_questions(args: argparse.Namespace) -> int:
    from app.modules.questions.public import OptionInput, ingest_question, keyed_options
    from app.platform.tenancy import DbRole, tenant_transaction

    files = _files(args, "*.jsonl")
    tenant_id, actor = await _context(args.tenant, args.operator_user_id)
    if args.apply and actor is None:
        raise SystemExit("NO_OPERATOR_USER")
    totals = {"ok": 0, "errors": 0, "stored": 0, "duplicate": 0}
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
        nodes = await _nodes(s)
        for path in files:
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                where = f"{path.name}:{n}"
                try:
                    q = parse_question(json.loads(line))
                except json.JSONDecodeError as exc:
                    print(f"  {where}: invalid JSON ({exc.msg})")
                    totals["errors"] += 1
                    continue
                node = nodes.get(q.skill)
                if node is None and not q.errors:
                    q.errors.append(f"skill: {q.skill!r} is not in the catalog")
                if q.errors:
                    print(f"  {where} [{q.id or '?'}]: " + "; ".join(q.errors))
                    totals["errors"] += 1
                    continue
                totals["ok"] += 1
                if not args.apply:
                    continue
                from app.infrastructure.ai_solver import answer_schema_for

                options = keyed_options(q.item_type, q.options)
                rationale: dict[str, Any] = {
                    "answer_source": "AUTHORED", "explanation_md": q.solution, "authoring_tool": args.tool,
                    **({"numeric_expression": q.sympy} if q.sympy else {}),
                }  # fmt: skip
                ingested = await ingest_question(
                    s, tenant_id=tenant_id, created_by=actor, stable_code=q.stable_code, item_type=q.item_type,
                    stem_text=q.stem, answer_schema=answer_schema_for(q.item_type, q.answer, options=list(options)),
                    options=tuple(OptionInput(key=k, text=t) for k, t in options), difficulty_level=q.difficulty,
                    rationale=rationale, primary_taxonomy_node_id=node.id,
                    curriculum_node_id=await _curriculum_of(s, node, nodes), rights_status=args.rights,
                    correlation_id=f"authoring-{q.id}",
                )  # fmt: skip
                totals["stored" if ingested.created else "duplicate"] += 1
    print(json.dumps({"mode": "apply" if args.apply else "check", "files": len(files), **totals}, ensure_ascii=False))
    return 1 if totals["errors"] and not args.apply else 0


async def run_lessons(args: argparse.Namespace) -> int:
    from sqlalchemy import text

    from app.modules.content.public import ContentBlockDraft, ContentBlockType, create_content_item
    from app.platform.tenancy import DbRole, tenant_transaction

    files = _files(args, "*.md")
    tenant_id, actor = await _context(args.tenant, args.operator_user_id)
    if args.apply and actor is None:
        raise SystemExit("NO_OPERATOR_USER")
    totals = {"ok": 0, "errors": 0, "stored": 0, "skipped_existing": 0}
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
        nodes = await _nodes(s)
        for path in files:
            lesson = parse_lesson(path.read_text(encoding="utf-8"))
            node = nodes.get(lesson.node)
            if node is None and not lesson.errors:
                lesson.errors.append(f"node: {lesson.node!r} is not in the catalog")
            if lesson.errors:
                print(f"  {path.name}: " + "; ".join(lesson.errors))
                totals["errors"] += 1
                continue
            totals["ok"] += 1
            if not args.apply:
                continue
            slug = f"auth-{lesson.id}"
            exists = (
                await s.execute(text("SELECT 1 FROM content_items WHERE tenant_id = :t AND slug = :s"),
                                {"t": tenant_id, "s": slug})  # fmt: skip
            ).first()
            if exists:
                totals["skipped_existing"] += 1
                continue
            source = {"authoring_tool": args.tool, "file": path.name}
            await create_content_item(
                s, tenant_id=tenant_id, created_by=actor, content_type=lesson.content_type, slug=slug,
                title=lesson.title[:255], summary_md=lesson.summary,
                blocks=tuple(
                    ContentBlockDraft(
                        block_order=n, block_type=ContentBlockType(b), payload_json={**p, "source": source}
                    )
                    for n, (b, p) in enumerate(lesson.blocks)
                ),
                curriculum_node_id=await _curriculum_of(s, node, nodes), primary_taxonomy_node_id=node.id,
                visibility_scope="TENANT_PRIVATE", rights_status=args.rights,
            )  # fmt: skip
            totals["stored"] += 1
    print(json.dumps({"mode": "apply" if args.apply else "check", "files": len(files), **totals}, ensure_ascii=False))
    return 1 if totals["errors"] and not args.apply else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("catalog", help="write the lesson / dạng codes of one subject for the authors")
    c.add_argument("--subject", required=True, help="e.g. toan_12, vat_li_11, hoa_hoc_10, lich_su_12")
    c.add_argument("--out", default="authoring/catalog")
    for name in ("questions", "lessons"):
        q = sub.add_parser(name, help=f"check (and with --apply store) authored {name}")
        q.add_argument("--dir", required=True)
        q.add_argument("--apply", action="store_true", help="store DRAFTs (default: check only)")
        q.add_argument("--rights", default="OWNED", choices=("OWNED", "PENDING_REVIEW"),
                       help="OWNED for content written from scratch (default)")  # fmt: skip
        q.add_argument("--tool", default="antigravity", help="recorded as the authoring tool")
    for q in (sub.choices["questions"], sub.choices["lessons"], c):
        q.add_argument("--tenant", default="h2edu-demo")
        q.add_argument("--operator-user-id")
    args = p.parse_args(argv)
    runner = {"catalog": run_catalog, "questions": run_questions, "lessons": run_lessons}[args.cmd]
    return asyncio.run(runner(args))


if __name__ == "__main__":
    raise SystemExit(main())
