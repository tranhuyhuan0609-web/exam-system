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
    inspired_by: str | None = None  # the reference it was modelled on (a Drive file / bank question): derivative
    errors: list[str] = field(default_factory=list)

    @property
    def stable_code(self) -> str:
        return CODE_PREFIX + self.id.upper()

    @property
    def rights(self) -> str | None:
        """ALLOWED_DERIVATIVE for a question modelled on a reference; None: the command's --rights (OWNED)."""
        return "ALLOWED_DERIVATIVE" if self.inspired_by else None


def parse_question(raw: dict[str, Any]) -> AuthoredQuestion:
    """One authored question with every problem found in it (`errors` empty: ready to store)."""
    q = AuthoredQuestion(
        id=str(raw.get("id") or "").strip().lower(), skill=str(raw.get("skill") or "").strip(),
        item_type=str(raw.get("item_type") or "").strip().upper(),
        difficulty=str(raw.get("difficulty") or "TH").strip().upper(), stem=_clean(str(raw.get("stem") or "")),
        options=[_clean(str(o)) for o in (raw.get("options") or [])], answer=raw.get("answer"),
        solution=_clean(str(raw.get("solution") or "")), sympy=(str(raw["sympy"]).strip() or None)
        if raw.get("sympy") else None, inspired_by=str(raw["inspired_by"]).strip()[:300] or None
        if raw.get("inspired_by") else None,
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
    inspired_by: str | None = None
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
        inspired_by=meta.get("inspired_by") or None,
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
                    **({"inspired_by": q.inspired_by} if q.inspired_by else {}),
                }  # fmt: skip
                ingested = await ingest_question(
                    s, tenant_id=tenant_id, created_by=actor, stable_code=q.stable_code, item_type=q.item_type,
                    stem_text=q.stem, answer_schema=answer_schema_for(q.item_type, q.answer, options=list(options)),
                    options=tuple(OptionInput(key=k, text=t) for k, t in options), difficulty_level=q.difficulty,
                    rationale=rationale, primary_taxonomy_node_id=node.id,
                    curriculum_node_id=await _curriculum_of(s, node, nodes), rights_status=q.rights or args.rights,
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
            source = {"authoring_tool": args.tool, "file": path.name,
                      **({"inspired_by": lesson.inspired_by} if lesson.inspired_by else {})}  # fmt: skip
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
                visibility_scope="TENANT_PRIVATE",
                rights_status="ALLOWED_DERIVATIVE" if lesson.inspired_by else args.rights,
            )  # fmt: skip
            totals["stored"] += 1
    print(json.dumps({"mode": "apply" if args.apply else "check", "files": len(files), **totals}, ensure_ascii=False))
    return 1 if totals["errors"] and not args.apply else 0


# ------------------------------------------------------------------------------------------------------ skills ---


@dataclass(slots=True)
class ProposedSkills:
    lesson: str
    skills: list[tuple[str, str]]  # (slug dN, "Dạng N: …")
    errors: list[str] = field(default_factory=list)


def parse_skills(raw: dict[str, Any]) -> ProposedSkills:
    """`{"lesson": "hoa-hoc-12.c1.b1", "skills": [{"name": "Nhận biết ester…"}, …]}`: the dạng of one bài, numbered
    in order (`d1`, `d2`…) and named `Dạng N: …` the way the existing trees are."""
    out = ProposedSkills(lesson=str(raw.get("lesson") or "").strip(), skills=[])
    items = raw.get("skills") or []
    if not out.lesson:
        out.errors.append("lesson: missing (a bài code from the catalog)")
    if not isinstance(items, list) or not 2 <= len(items) <= 12:
        out.errors.append("skills: 2 to 12 dạng per bài")
        return out
    seen: set[str] = set()
    for n, item in enumerate(items, start=1):
        name = str((item or {}).get("name") if isinstance(item, dict) else item or "").strip()
        name = re.sub(r"^\s*D[ạa]ng\s*\d+\s*[:.\-–]\s*", "", name, flags=re.IGNORECASE)
        if len(name) < 8:
            out.errors.append(f"skills[{n}]: name too short")
            continue
        if _fold(name) in seen:
            out.errors.append(f"skills[{n}]: duplicate of an earlier dạng")
            continue
        seen.add(_fold(name))
        out.skills.append((f"d{n}", f"Dạng {n}: {name}"[:180]))
    return out


async def run_skills(args: argparse.Namespace) -> int:
    """Create the proposed SKILL (dạng) nodes under their bài in the shared taxonomy, the way the Drive ingest does.
    A bài that already has dạng keeps them: only names not there yet are added, numbered after the last one."""
    from app.modules.taxonomy.public import create_taxonomy_node, get_node_by_code, normalize_ltree_label
    from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
    from app.platform.tenancy import DbRole, tenant_transaction

    files = _files(args, "*.json")
    tenant_id, _ = await _context(args.tenant, None)
    async with tenant_transaction(tenant_id) as s:
        nodes = await _nodes(s)
    totals = {"ok": 0, "errors": 0, "created": 0, "kept_existing": 0}
    for path in files:
        try:
            proposal = parse_skills(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as exc:
            print(f"  {path.name}: invalid JSON ({exc.msg})")
            totals["errors"] += 1
            continue
        lesson = nodes.get(proposal.lesson)
        if lesson is None and not proposal.errors:
            proposal.errors.append(f"lesson: {proposal.lesson!r} is not in the catalog")
        elif lesson is not None and re.fullmatch(r"d\d+", lesson.code_path.rsplit(".", 1)[-1]):
            proposal.errors.append("lesson: give the bài code, not a dạng")
        if proposal.errors:
            print(f"  {path.name}: " + "; ".join(proposal.errors))
            totals["errors"] += 1
            continue
        totals["ok"] += 1
        existing = {h.code_path: h for h in nodes.values() if h.code_path.startswith(lesson.code_path + ".")
                    and h.code_path.count(".") == lesson.code_path.count(".") + 1}  # fmt: skip
        have = {_fold(re.sub(r"^D[ạa]ng\s*\d+\s*:\s*", "", h.name)) for h in existing.values()}
        last = max((int(p.rsplit(".d", 1)[1]) for p in existing if re.search(r"\.d\d+$", p)), default=0)
        todo = [(slug, name) for slug, name in proposal.skills if _fold(name.split(":", 1)[1].strip()) not in have]
        totals["kept_existing"] += len(proposal.skills) - len(todo)
        if not args.apply or not todo:
            print(f"  {path.name}: {proposal.lesson} -> {len(todo)} new dạng" + ("" if args.apply else " (check)"))
            continue
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as sys_s:
            for k, (_slug, name) in enumerate(todo, start=last + 1):
                slug = f"d{k}"
                label = re.sub(r"^Dạng\s*\d+", f"Dạng {k}", name)
                code = f"{lesson.code}.{slug}"[:64]
                if await get_node_by_code(sys_s, code=code, tenant_id=SYSTEM_PUBLIC_TENANT_ID) is not None:
                    continue
                await create_taxonomy_node(
                    sys_s, tenant_id=SYSTEM_PUBLIC_TENANT_ID, node_type="SKILL", code=code, name=label,
                    visibility_scope="SYSTEM_PUBLIC", parent_id=lesson.id,
                    code_path=f"{lesson.code_path}.{normalize_ltree_label(slug)}",
                )  # fmt: skip
                totals["created"] += 1
                print(f"  + {code}  {label}")
    print(json.dumps({"mode": "apply" if args.apply else "check", "files": len(files), **totals}, ensure_ascii=False))
    return 1 if totals["errors"] and not args.apply else 0


# --------------------------------------------------------------------------------------------------- reference ---


def _answer_text(item_type: str, schema: dict[str, Any] | None) -> str:
    if not schema:
        return "?"
    if item_type == "CLUSTER_TRUE_FALSE":
        st = schema.get("statements") or {}
        return "".join("Đ" if st.get(k) else "S" for k in "abcd")
    return str(schema.get("correct_option") or schema.get("value") or "?")


async def run_reference(args: argparse.Namespace) -> int:
    """A study pack for the authors of one bài / dạng: what the bank already holds (coverage), a spread of its
    questions with keys, the Drive files they came from and the lessons already written. Third-party material: the
    pack is written under authoring/reference/ (git-ignored) and is for inspiration only."""
    from sqlalchemy import text

    from app.platform.tenancy import DbRole, tenant_transaction

    tenant_id, _ = await _context(args.tenant, None)
    async with tenant_transaction(tenant_id) as s:
        nodes = await _nodes(s)
        root = nodes.get(args.node)
        if root is None:
            raise SystemExit(f"NO_SUCH_NODE {args.node!r} (see authoring/catalog)")
        rows = (
            await s.execute(
                text(
                    "SELECT q.stable_code, q.item_type, q.difficulty_level, q.publication_status, n.code AS skill, "
                    "  v.id AS vid, v.stem_json->>'text' AS stem, v.options_json AS options "
                    "FROM questions q JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id "
                    "JOIN LATERAL (SELECT * FROM question_versions v WHERE v.question_id = q.id "
                    "              ORDER BY v.version_no DESC LIMIT 1) v ON true "
                    "WHERE n.code_path <@ CAST(:p AS ltree) AND q.publication_status <> 'ARCHIVED'"
                ),
                {"p": root.code_path},
            )
        ).all()
        lessons = (
            await s.execute(
                text(
                    "SELECT DISTINCT cv.title FROM content_items i "
                    "JOIN taxonomy_nodes n ON n.id = i.primary_taxonomy_node_id "
                    "JOIN content_versions cv ON cv.content_item_id = i.id "
                    "WHERE n.code_path <@ CAST(:p AS ltree) AND i.publication_status <> 'ARCHIVED' LIMIT 60"
                ),
                {"p": root.code_path},
            )
        ).scalars().all()
        prefixes = sorted({r.stable_code.split("-")[1] for r in rows if r.stable_code.startswith("GDRIVE-")})
        files = (
            await s.execute(
                text(
                    "SELECT DISTINCT title, substring(external_id from 8) AS fid FROM source_documents "
                    "WHERE external_id LIKE 'gdrive:%' AND substring(external_id from 8 for 12) = ANY(:p)"
                ),
                {"p": prefixes},
            )
        ).all() if prefixes else []
    # coverage: dạng x item type x level
    cov: dict[str, dict[str, int]] = {}
    for r in rows:
        c = cov.setdefault(r.skill, {})
        for key in (r.item_type, r.difficulty_level, "AUTH" if r.stable_code.startswith("AUTH-") else "BANK"):
            c[key] = c.get(key, 0) + 1
    # a spread of samples: round-robin over (dạng, item type), published ones first
    buckets: dict[tuple[str, str], list[Any]] = {}
    for r in sorted(rows, key=lambda r: (r.publication_status != "PUBLISHED", r.stable_code)):
        if not r.stable_code.startswith("AUTH-") and (r.stem or "").strip():
            buckets.setdefault((r.skill, r.item_type), []).append(r)
    samples: list[Any] = []
    while len(samples) < args.samples and any(buckets.values()):
        for key in list(buckets):
            if buckets[key] and len(samples) < args.samples:
                samples.append(buckets[key].pop(0))
    keys: dict[Any, Any] = {}
    if samples:
        async with tenant_transaction(tenant_id, role=DbRole.WORKER_GRADING) as g:
            keys = dict(
                (
                    await g.execute(
                        text("SELECT question_version_id, answer_schema FROM question_version_answers "
                             "WHERE question_version_id = ANY(:ids)"),  # fmt: skip
                        {"ids": [r.vid for r in samples]},
                    )
                ).all()
            )
    children = sorted((h for h in {h.code_path: h for h in nodes.values()}.values()
                       if h.code_path.startswith(root.code_path + ".")), key=lambda h: h.code_path)  # fmt: skip
    md = [f"# Tư liệu tham khảo – {root.name}", "", f"Mã: `{root.code}` · {len(rows)} câu trong kho · "
          f"{len(lessons)} bài giảng · {len(files)} file Drive nguồn", "",
          "> Tư liệu của bên thứ ba: **chỉ để tham khảo** cách ra đề, dạng bài, độ khó. "
          "Không chép; viết câu mới.", ""]  # fmt: skip
    md += ["## Dạng và độ phủ hiện tại", "", "| Mã | Tên | Tổng | Phần I | Đ/S | TLN | NB | TH | VD | VDC | Đã soạn |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for h in [root, *children]:
        c = cov.get(h.code, {})
        md.append(
            f"| `{h.code}` | {h.name} | {c.get('BANK', 0) + c.get('AUTH', 0)} | {c.get('SINGLE_CHOICE', 0)} | "
            f"{c.get('CLUSTER_TRUE_FALSE', 0)} | {c.get('SHORT_NUMERIC', 0)} | {c.get('NB', 0)} | {c.get('TH', 0)} | "
            f"{c.get('VD', 0)} | {c.get('VDC', 0)} | {c.get('AUTH', 0)} |"
        )
    if not children:
        md += ["", "_Bài này chưa có dạng: đề xuất dạng trước (authoring/skills, xem AGENTS.md)._"]
    md += ["", f"## {len(samples)} câu mẫu (rải đều theo dạng và loại câu)", ""]
    for n, r in enumerate(samples, start=1):
        opts = r.options or []
        md.append(f"**{n}.** `{r.skill}` · {r.item_type} · {r.difficulty_level} · ref `{r.stable_code}`")
        md.append("")
        md.append((r.stem or "").strip())
        for o in opts:
            md.append(f"- {o.get('key')}. {o.get('text')}")
        md.append(f"\nĐáp án: **{_answer_text(r.item_type, keys.get(r.vid))}**\n")
    md += ["## File Drive nguồn (mở bằng trình duyệt để xem thêm)", ""]
    md += [f"- {t} — https://drive.google.com/file/d/{fid}/view" for t, fid in files[:80]] or ["_(chưa có)_"]
    from app.modules.drive_sync.public import ALL_DRIVE_ROOTS

    folders = [
        spec for spec in ALL_DRIVE_ROOTS.values()
        if root.code_path == spec.taxonomy_root or root.code_path.startswith(spec.taxonomy_root + ".")
    ]  # fmt: skip
    md += ["", "## Thư mục Drive của môn (tìm thêm chuyên đề, đề thi, bài tập theo bài này)", ""]
    md += [f"- {spec.label} — https://drive.google.com/drive/folders/{spec.folder_id}" for spec in folders] or [
        "_(chưa khai báo)_"
    ]
    md += ["", "## Bài giảng đã có (đừng viết trùng)", ""]
    md += [f"- {t}" for t in lessons] or ["_(chưa có)_"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{root.code}.md"
    target.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{target}: {len(rows)} questions, {len(samples)} samples, {len(files)} Drive files, {len(lessons)} lessons")
    return 0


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
    sk = sub.add_parser("skills", help="check (and with --apply create) the dạng proposed for a bài")
    sk.add_argument("--dir", default="authoring/skills/out")
    sk.add_argument("--apply", action="store_true", help="create the SKILL nodes (default: check only)")
    rf = sub.add_parser("reference", help="write the study pack (coverage, samples, Drive files) of a bài / dạng")
    rf.add_argument("--node", required=True, help="a bài or dạng code from the catalog")
    rf.add_argument("--samples", type=int, default=30)
    rf.add_argument("--out", default="authoring/reference")
    for q in (sub.choices["questions"], sub.choices["lessons"], c, sk, rf):
        q.add_argument("--tenant", default="h2edu-demo")
        q.add_argument("--operator-user-id")
    args = p.parse_args(argv)
    runner = {"catalog": run_catalog, "questions": run_questions, "lessons": run_lessons, "skills": run_skills,
              "reference": run_reference}[args.cmd]  # fmt: skip
    return asyncio.run(runner(args))


if __name__ == "__main__":
    raise SystemExit(main())
