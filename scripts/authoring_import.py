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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.third_party_scrub import scrub_third_party, strip_fake_image_links  # noqa: E402 (pure)

ITEM_TYPES = ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC")
LEVELS = ("NB", "TH", "VD", "VDC")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,60}$")
CODE_PREFIX = "AUTH-"
# how a variant was made from its source question (the 'multiply one good question' workflow)
VARIANT_KINDS = ("REWORD", "NEW_NUMBERS", "NEW_ANGLE", "NEW_CONTEXT", "HARDER", "EASIER", "TO_TRUE_FALSE",
                 "TO_SHORT_ANSWER", "TO_SINGLE_CHOICE")  # fmt: skip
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


# a variant is a question of its own in the bank: "with the data of the original question" means nothing there
LEANS_ON_SOURCE = re.compile(
    r"\b(?:cau|de|bai)\s+(?:goc|ban dau|tren|vua roi)\b"  # "câu gốc", "đề ban đầu", "bài trên"
    r"|\b(?:gia thiet|du kien|du lieu|so lieu|tinh huong|ham so|bang)\s+(?:\w+\s+){0,3}"
    r"(?:o|cua|trong|nhu)\s+(?:cau|de|bai)\b"
)
# a stem that points at a picture ("như hình vẽ", "đồ thị bên", "hình dưới đây") needs that picture
NEEDS_FIGURE = re.compile(
    r"\b(?:nhu|theo|trong|o|xem)\s+(?:hinh|do thi|so do|bieu do)\b"
    r"|\b(?:hinh|do thi|so do|bieu do)\s+(?:ve\s+)?(?:ben|duoi day|sau|dinh kem|minh hoa)\b"
    r"|\bco do thi (?:nhu|la duong cong)"
)
MAX_FIGURES = 4
FIGURE_RE = re.compile(r"media/[\w.-]+\.(?:png|jpe?g)", re.I)
PAPER_SRC = Path(__file__).resolve().parents[1] / "authoring" / "papers" / "src"
SYSTEM_TENANT = "00000000-0000-0000-0000-000000000000"


def figure_png(drive_file_id: str, rel: str, base: Path | None = None) -> bytes:
    """A picture of the document's src folder as PNG bytes (JPEGs are converted; the asset store keeps PNG)."""
    import pymupdf

    path = (base or PAPER_SRC) / drive_file_id / rel
    pix = pymupdf.Pixmap(str(path))
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    return pix.tobytes("png")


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
    variant_of: str | None = None  # the stable code of the bank question this one was derived from
    variant_kind: str | None = None  # one of VARIANT_KINDS
    figures: list[str] = field(default_factory=list)  # pictures shown with the stem: paths in the paper's src folder
    review_note: str | None = None  # set by scripts/auto_import.py: the gate holds the question for a person
    errors: list[str] = field(default_factory=list)

    @property
    def stable_code(self) -> str:
        return CODE_PREFIX + self.id.upper()

    @property
    def rights(self) -> str | None:
        """ALLOWED_DERIVATIVE for a question modelled on a reference; None: the command's --rights (OWNED)."""
        return "ALLOWED_DERIVATIVE" if self.inspired_by or self.variant_of else None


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
        variant_of=str(raw.get("variant_of") or "").strip() or None,
        variant_kind=str(raw.get("variant_kind") or "").strip().upper() or None,
        figures=[str(f).strip().replace("\\", "/") for f in (raw.get("figures") or []) if str(f).strip()],
        review_note=str(raw["review_note"])[:500] if raw.get("review_note") else None,
    )  # fmt: skip
    if not q.figures and NEEDS_FIGURE.search(_fold(q.stem)):
        q.errors.append("figures: the stem points at a picture (hình vẽ / đồ thị bên…): attach it as figures")
    if len(q.figures) > MAX_FIGURES:
        q.errors.append(f"figures: at most {MAX_FIGURES} pictures")
    for f in q.figures:
        if not FIGURE_RE.fullmatch(f):
            q.errors.append(f"figures: {f!r} must be media/<file>.png|jpg|jpeg from the paper's src folder")
    if (q.variant_of or q.variant_kind) and q.variant_kind not in VARIANT_KINDS:
        q.errors.append(f"variant_kind: one of {', '.join(VARIANT_KINDS)}")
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
        heading = re.sub(r"\s*\(?`[a-z0-9_.\-]+`\)?", "", heading).strip()  # catalog codes are not for learners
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
    if actor is None and operator and str(tenant_id) == "00000000-0000-0000-0000-000000000000":
        # the system tenant has no members: its public catalogue is signed by the H2Edu operator named explicitly
        actor = uuid.UUID(operator)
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
                    text(
                        "SELECT curriculum_node_id FROM taxonomy_mappings WHERE taxonomy_node_id = :n "
                        "ORDER BY mapping_weight DESC NULLS LAST LIMIT 1"
                    ),  # fmt: skip
                    {"n": hint.id},
                )
            ).scalar_one_or_none()
            if cid is not None:
                return cid
        path = path.rsplit(".", 1)[0]
    return None


def letter_balance_warning(answers: list[str]) -> str | None:
    """A warning when the single-choice keys of one file pile up on a letter (students learn to guess it)."""
    keys = [a.strip().upper() for a in answers if a and a.strip().upper() in ("A", "B", "C", "D")]
    if len(keys) < 8:
        return None
    counts = {k: keys.count(k) for k in "ABCD"}
    if max(counts.values()) > 0.45 * len(keys) or min(counts.values()) == 0:
        return f"answer letters unbalanced {counts}: spread the right answer over A, B, C and D"
    return None


def _files(args: argparse.Namespace, pattern: str) -> list[Path]:
    """The authored files of `--dir`; the `_example` files are checked but never stored."""
    files = sorted(p for p in Path(args.dir).glob(f"**/{pattern}") if p.name.upper() not in ("AGENTS.MD", "README.MD"))
    storing = getattr(args, "apply", False) or getattr(args, "build", False)
    return [p for p in files if not (storing and p.name.startswith("_"))]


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
            try:
                keys = [str(json.loads(x).get("answer")) for x in path.read_text(encoding="utf-8").splitlines()
                        if x.strip() and json.loads(x).get("item_type") == "SINGLE_CHOICE"]  # fmt: skip
            except json.JSONDecodeError:
                keys = []
            if warning := letter_balance_warning(keys):
                print(f"  {path.name}: WARNING {warning}")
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
                        **({"needs_review": True, "review_note": q.review_note} if q.review_note else {}),
                    **({"inspired_by": q.inspired_by} if q.inspired_by else {}),
                    **({"variant_of": q.variant_of, "variant_kind": q.variant_kind} if q.variant_of else {}),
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
                await s.execute(
                    text("SELECT 1 FROM content_items WHERE tenant_id = :t AND slug = :s"), {"t": tenant_id, "s": slug}
                )  # fmt: skip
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


# ------------------------------------------------------------------------------------------------------ papers ---

DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,60}$")


@dataclass(slots=True)
class TranscribedPaper:
    drive_file_id: str
    drive_file_name: str
    exam_root: str
    exam: Any  # ExamName
    questions: list[tuple[int, AuthoredQuestion]]
    variants: list[tuple[int, int, AuthoredQuestion]] = field(default_factory=list)  # (question no, k, variant)
    errors: list[str] = field(default_factory=list)

    def stable_code(self, number: int) -> str:
        return f"AUTH-P-{self.drive_file_id}-Q{number:03d}"

    def variant_code(self, number: int, k: int) -> str:
        """`AUTH-V-…`: never matched by the paper's own `AUTH-P-<id>-Q%` codes when the paper is rebuilt."""
        return f"AUTH-V-{self.drive_file_id}-Q{number:03d}-V{k}"


def _missing_figures(drive_file_id: str, figures: list[str], base: Path | None = None) -> list[str]:
    folder = (base or PAPER_SRC) / drive_file_id
    return [f"figures: {f} not found in {folder.as_posix()}/" for f in figures
            if FIGURE_RE.fullmatch(f) and not (folder / f).is_file()]  # fmt: skip


def parse_paper(raw: dict[str, Any]) -> TranscribedPaper:
    """A school / Sở / Bộ paper transcribed in full from the Drive: its file, its exam bank and every question in
    the printed order (each one checked like an authored question)."""
    from app.modules.drive_sync.internal.exam_naming import parse_exam_name
    from app.modules.drive_sync.internal.thpt_manifest import THPT_EXAM_ROOTS

    paper = TranscribedPaper(
        drive_file_id=str(raw.get("drive_file_id") or "").strip(),
        drive_file_name=str(raw.get("drive_file_name") or "").strip(),
        exam_root=str(raw.get("exam_root") or "").strip().upper(), exam=None, questions=[],
    )  # fmt: skip
    if not DRIVE_ID_RE.fullmatch(paper.drive_file_id):
        paper.errors.append("drive_file_id: the id in the file's Drive link (…/file/d/<id>/view)")
    spec = THPT_EXAM_ROOTS.get(paper.exam_root)
    if spec is None:
        paper.errors.append(f"exam_root: one of {', '.join(THPT_EXAM_ROOTS)}")
    elif not paper.drive_file_name:
        paper.errors.append("drive_file_name: the file name as shown on the Drive")
    else:
        paper.exam = parse_exam_name(
            paper.drive_file_name, subject_label=spec.subject_label, default_year=spec.exam_year or 2025,
            default_kind=spec.exam_default_kind, school_folder=spec.school_folder,
        )  # fmt: skip
        if paper.exam is None:
            paper.errors.append("drive_file_name: not an exam paper (matrix, cover, note…)")
        elif not paper.exam.public_eligible:
            paper.errors.append(
                f"not a school / Sở paper ({paper.exam.kind}, {paper.exam.source_class}): review sets go through "
                "'questions' with inspired_by"
            )
    items = raw.get("questions") or []
    if not isinstance(items, list) or len(items) < 5:
        paper.errors.append("questions: the whole paper (at least 5 questions)")
        return paper
    seen: set[int] = set()
    for item in items:
        number = int(item.get("number") or 0) if isinstance(item, dict) else 0
        if number < 1 or number in seen:
            paper.errors.append(f"questions: number {number} missing or repeated")
            continue
        seen.add(number)
        q = parse_question({**item, "id": f"paper-q{number:03d}"})
        q.errors += _missing_figures(paper.drive_file_id, q.figures)
        if q.errors:
            paper.errors.append(f"Câu {number}: " + "; ".join(q.errors))
        paper.questions.append((number, q))
        for k, var in enumerate(item.get("variants") or [], start=1):
            var = var if isinstance(var, dict) else {}
            v = parse_question({"skill": q.skill, **var, "id": f"paper-q{number:03d}-v{k}",
                                "variant_of": f"Câu {number}", "variant_kind": var.get("kind")})  # fmt: skip
            v.errors += _missing_figures(paper.drive_file_id, v.figures)
            if LEANS_ON_SOURCE.search(_fold(v.stem)):
                v.errors.append("the variant must stand alone: copy the data instead of 'câu gốc / câu trên / đề gốc'")
            if _fold(v.stem) == _fold(q.stem):
                v.errors.append("same stem as the source question")
            if v.errors:
                paper.errors.append(f"Câu {number} biến thể {k}: " + "; ".join(v.errors))
            paper.variants.append((number, k, v))
    if seen and sorted(seen) != list(range(1, max(seen) + 1)):
        paper.errors.append("questions: numbers must run 1..N without gaps")
    return paper


def _paper_key(exam: Any) -> str:
    """Same paper whatever the file is called: the school (accents, "Trường THPT" and the province dropped), the
    sitting (no "Lần" = 1) and the paper number. A "Mã đề" is the same paper shuffled, so it does not count."""
    school = _fold(exam.organizer or exam.title)
    school = re.sub(r"\b(truong|thpt|so gd ?dt|so giao duc( va dao tao)?)\b", " ", school)
    if exam.province:
        school = school.replace(_fold(exam.province), " ")
    school = re.sub(r"[^a-z0-9]+", "", school)
    return f"{exam.year}|{exam.subject_label}|{school}|{exam.attempt or 1}|{exam.paper_no or 1}"


def _transcribed_titles(out_dir: Path) -> set[str]:
    """The titles of the papers already transcribed in this checkout's and the sibling checkout's out*/ folders."""
    papers_dirs = {out_dir.parent, ROOT.parent / "exam-authoring" / "authoring" / "papers",
                   ROOT.parent / "exam-gemini" / "authoring" / "papers"}  # fmt: skip
    titles: set[str] = set()
    for papers in papers_dirs:
        for path in papers.glob("out*/*.json"):
            if path.name.startswith("_"):
                continue
            try:
                paper = parse_paper(json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                continue
            if paper.exam is not None:
                titles.add(_paper_key(paper.exam))
    return titles


async def run_papers_todo(args: argparse.Namespace) -> int:
    """The school / Sở papers of one exam bank that nobody has ingested or transcribed yet, for the authors."""
    from app.modules.drive_sync.internal.public_drive import PublicDriveClient
    from app.modules.drive_sync.internal.thpt_ingest import _load_drive_completion_state
    from app.modules.drive_sync.internal.thpt_manifest import THPT_EXAM_ROOTS, plan_ingest_units

    spec = THPT_EXAM_ROOTS.get(args.exam_root.upper())
    if spec is None:
        raise SystemExit(f"exam_root: one of {', '.join(THPT_EXAM_ROOTS)}")
    tenant_id, _ = await _context(args.tenant, None)
    entries = await PublicDriveClient().list_folder(spec.folder_id, folder_path=f"/{spec.key}", recursive=True,
                                                    max_depth=6, limit=5000)  # fmt: skip
    units, _ = plan_ingest_units(spec, entries)
    from sqlalchemy import text

    from app.platform.tenancy import tenant_transaction

    complete, _, _ = await _load_drive_completion_state(tenant_id)
    async with tenant_transaction(tenant_id) as s:  # also the papers the harvest has started: it finishes them
        started = set((await s.execute(text("SELECT replace(external_id, 'gdrive:', '') FROM source_documents "
                                            "WHERE tenant_id = :t AND external_id LIKE 'gdrive:%'"),
                                       {"t": tenant_id})).scalars())  # fmt: skip
    # one paper often sits on the Drive as two or three files (with and without a code suffix, "MD19-…"): a paper
    # is done when any file of the same title is in the bank or transcribed in either checkout
    done_titles = {_paper_key(u.target.exam) for u in units if u.target.exam is not None
                   and (u.primary.id in complete or u.primary.id in started)}  # fmt: skip
    done_titles |= _transcribed_titles(Path(args.dir))
    todo, seen = [], set(done_titles)
    for u in units:
        if u.target.exam is None or not u.target.exam.public_eligible:
            continue
        if u.primary.id in complete or u.primary.id in started or _paper_key(u.target.exam) in seen:
            continue
        seen.add(_paper_key(u.target.exam))
        todo.append(u)
    todo.reverse()  # the daily harvest works from the top of the plan: the authors take it from the other end
    lines = [
        f"# Đề trường/sở chưa có trong kho – {spec.label} ({len(todo)} đề)",
        "",
        f'Ghi vào file JSON: "exam_root": "{spec.key}", "drive_file_id" và "drive_file_name" đúng như dưới.',
        "",
    ]
    for u in todo[: args.limit]:
        e = u.primary
        lines.append(f"- **{u.target.exam.title}**")
        lines.append(f"  - drive_file_name: `{e.name}`")
        lines.append(f"  - drive_file_id: `{e.id}` — https://drive.google.com/file/d/{e.id}/view")
        if u.solution_companion:
            lines.append(f"  - đáp án / lời giải: https://drive.google.com/file/d/{u.solution_companion.id}/view")
    out = Path(args.dir).parent / f"todo_{spec.key}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{out}: {len(todo)} papers to do (listed {min(len(todo), args.limit)})")
    return 0


# ------------------------------------------------------------------------------------------------------ topics ---

TOPIC_SRC = Path(__file__).resolve().parents[1] / "authoring" / "topics" / "src"


@dataclass(slots=True)
class TranscribedTopicDoc:
    drive_file_id: str
    root: str
    questions: list[tuple[int, AuthoredQuestion]]
    variants: list[tuple[int, int, AuthoredQuestion]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    complete: bool = False  # the author copied the document to its last question

    @property
    def base(self) -> Path:
        return TOPIC_SRC / self.root

    def stable_code(self, number: int) -> str:
        return f"AUTH-T-{self.drive_file_id}-Q{number:03d}"

    def variant_code(self, number: int, k: int) -> str:
        return f"AUTH-V-{self.drive_file_id}-Q{number:03d}-V{k}"


def parse_topic_doc(raw: dict[str, Any]) -> TranscribedTopicDoc:
    """A topic document of the Drive (chuyên đề, dạng: authoring/topics/src/<ROOT>/<id>/) transcribed question by
    question, each with its variants, checked like a transcribed paper (no paper structure to respect)."""
    doc = TranscribedTopicDoc(
        drive_file_id=str(raw.get("drive_file_id") or "").strip(),
        root=str(raw.get("root") or "").strip().upper(),
        questions=[],
        complete=raw.get("complete") is True,
    )
    if not DRIVE_ID_RE.fullmatch(doc.drive_file_id):
        doc.errors.append("drive_file_id: the id of the fetched document (authoring/topics/src/<ROOT>/<id>/)")
    elif not doc.drive_file_id.startswith("EXAMPLE_ONLY") and not (doc.base / doc.drive_file_id).is_dir():
        doc.errors.append(f"root/drive_file_id: authoring/topics/src/{doc.root}/{doc.drive_file_id}/ was not fetched")
    items = raw.get("questions") or []
    if not isinstance(items, list) or not items:
        doc.errors.append("questions: at least one question")
        return doc
    seen: set[int] = set()
    for item in items:
        number = int(item.get("number") or 0) if isinstance(item, dict) else 0
        if number < 1 or number in seen:
            doc.errors.append(f"questions: number {number} missing or repeated")
            continue
        seen.add(number)
        q = parse_question({**item, "id": f"topic-q{number:03d}"})
        q.errors += _missing_figures(doc.drive_file_id, q.figures, doc.base)
        if q.errors:
            doc.errors.append(f"Câu {number}: " + "; ".join(q.errors))
        doc.questions.append((number, q))
        for k, var in enumerate(item.get("variants") or [], start=1):
            var = var if isinstance(var, dict) else {}
            v = parse_question(
                {
                    "skill": q.skill,
                    **var,
                    "id": f"topic-q{number:03d}-v{k}",
                    "variant_of": f"Câu {number}",
                    "variant_kind": var.get("kind"),
                }
            )
            v.errors += _missing_figures(doc.drive_file_id, v.figures, doc.base)
            if LEANS_ON_SOURCE.search(_fold(v.stem)):
                v.errors.append("the variant must stand alone: copy the data instead of 'câu gốc / câu trên / đề gốc'")
            if _fold(v.stem) == _fold(q.stem):
                v.errors.append("same stem as the source question")
            if v.errors:
                doc.errors.append(f"Câu {number} biến thể {k}: " + "; ".join(v.errors))
            doc.variants.append((number, k, v))
    return doc


async def run_topics(args: argparse.Namespace) -> int:
    """Store transcribed topic documents: each question as it is in the document (ALLOWED_DERIVATIVE: the Drive's
    documents are public; in the system tenant they join the public bank) and its variants (always internal)."""
    from app.infrastructure.ai_solver import answer_schema_for
    from app.modules.questions.public import OptionInput, ingest_question, keyed_options, media_for
    from app.platform.tenancy import DbRole, tenant_transaction

    tenant_id, actor = await _context(args.tenant, args.operator_user_id)
    if args.apply and actor is None:
        raise SystemExit("NO_OPERATOR_USER")
    public = str(tenant_id) == SYSTEM_TENANT
    totals = {"ok": 0, "errors": 0, "stored": 0, "variants_stored": 0, "duplicate": 0}
    docs: list[TranscribedTopicDoc] = []
    for path in _files(args, "*.json"):
        try:
            doc = parse_topic_doc(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as exc:
            print(f"  {path.name}: invalid JSON ({exc.msg})")
            totals["errors"] += 1
            continue
        if doc.errors:
            print(f"  {path.name}: " + " | ".join(doc.errors[:8]))
            totals["errors"] += 1
            continue
        totals["ok"] += 1
        docs.append(doc)
        state = "" if doc.complete else '  CHƯA XONG: chép tiếp đến câu cuối rồi thêm "complete": true'
        print(f"  {path.name}: {doc.root} ({len(doc.questions)} câu + {len(doc.variants)} biến thể){state}")
        made = [str(v.answer) for _, _, v in doc.variants if v.item_type == "SINGLE_CHOICE"]
        if warning := letter_balance_warning(made):
            print(f"    WARNING variants: {warning}")
    if not args.apply:
        print(json.dumps({"mode": "check", **totals}))
        return 0 if totals["errors"] == 0 else 1
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
        nodes = await _nodes(s)
        for doc in docs:
            if not doc.complete:
                print(f"  {doc.drive_file_id}: not complete yet - skipped (store whole documents only)")
                continue
            pieces: list[tuple[int, int | None, AuthoredQuestion]] = [(n, None, q) for n, q in doc.questions]
            if not args.originals_only:
                pieces += [(n, k, v) for n, k, v in doc.variants]
            for number, k, q in pieces:
                node = nodes.get(q.skill)
                if node is None:
                    print(f"  {doc.drive_file_id} Câu {number}: skill {q.skill!r} not in the catalog")
                    totals["errors"] += 1
                    continue
                options = keyed_options(q.item_type, q.options)
                rationale = {
                    "answer_source": "AUTHORED",
                    "explanation_md": q.solution,
                    "authoring_tool": args.tool,
                    "drive_file_id": doc.drive_file_id,
                    "topic_root": doc.root,
                    **({"variant_of": doc.stable_code(number), "variant_kind": q.variant_kind} if k else {}),
                    **({"numeric_expression": q.sympy} if q.sympy else {}),
                    **({"needs_review": True, "review_note": q.review_note} if q.review_note else {}),
                }
                figure_ids = await _store_figures(s, tenant_id, doc.drive_file_id, q.figures, doc.base)
                ingested = await ingest_question(
                    s,
                    tenant_id=tenant_id,
                    created_by=actor,
                    stable_code=doc.variant_code(number, k) if k else doc.stable_code(number),
                    item_type=q.item_type,
                    stem_text=q.stem,
                    figure_asset_ids=figure_ids,
                    stem_media=media_for(figure_ids),
                    # the document's own questions are public material; variants stay internal
                    visibility_scope="SYSTEM_PUBLIC" if public and not k else "TENANT_PRIVATE",
                    answer_schema=answer_schema_for(q.item_type, q.answer, options=list(options)),
                    options=tuple(OptionInput(key=k2, text=t) for k2, t in options),
                    difficulty_level=q.difficulty,
                    rationale=rationale,
                    primary_taxonomy_node_id=node.id,
                    curriculum_node_id=await _curriculum_of(s, node, nodes),
                    rights_status="ALLOWED_DERIVATIVE",
                    correlation_id=f"authoring-topic-{doc.drive_file_id}",
                )
                totals[("variants_stored" if k else "stored") if ingested.created else "duplicate"] += 1
    print(json.dumps({"mode": "apply", **totals}))
    return 0 if totals["errors"] == 0 else 1


async def _store_figures(
    session: Any, tenant_id: uuid.UUID, drive_file_id: str, figures: list[str], base: Path | None = None
) -> list[Any]:
    """The question's pictures as tenant-private FIGURE_CROP assets (the same picture twice is one asset)."""
    if not figures:
        return []
    from app.modules.questions.public import store_figure_assets

    pngs = [figure_png(drive_file_id, f, base) for f in figures]
    return await store_figure_assets(
        session, tenant_id=tenant_id, pngs=pngs, correlation_id=f"authoring-paper-{drive_file_id}"
    )


async def run_papers(args: argparse.Namespace) -> int:
    """Store transcribed papers (their questions, DRAFT, ALLOWED_DERIVATIVE: school papers are cleared for the
    public catalogue) or, with --build, rebuild each paper whose questions Flow 3 published as a named exam."""
    from sqlalchemy import text

    from app.modules.questions.public import OptionInput, ingest_question, keyed_options, media_for
    from app.platform.tenancy import DbRole, tenant_transaction

    files = _files(args, "*.json")
    if args.todo:
        return await run_papers_todo(args)
    tenant_id, actor = await _context(args.tenant, args.operator_user_id)
    if (args.apply or args.build) and actor is None:
        raise SystemExit("NO_OPERATOR_USER")
    totals = {"ok": 0, "errors": 0, "stored": 0, "variants_stored": 0, "duplicate": 0, "built": 0, "not_ready": 0}
    papers: list[TranscribedPaper] = []
    for path in files:
        try:
            paper = parse_paper(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as exc:
            print(f"  {path.name}: invalid JSON ({exc.msg})")
            totals["errors"] += 1
            continue
        if paper.errors:
            print(f"  {path.name}: " + " | ".join(paper.errors[:8]))
            totals["errors"] += 1
            continue
        async with tenant_transaction(tenant_id) as s:
            harvested = (
                await s.execute(
                    text("SELECT 1 FROM source_documents WHERE tenant_id = :t AND external_id = :e"),
                    {"t": tenant_id, "e": f"gdrive:{paper.drive_file_id}"},
                )
            ).first()
        if harvested:
            print(f"  {path.name}: the Drive harvest has this paper (done or in progress) - skipped, pick another")
            totals["skipped_harvested"] = totals.get("skipped_harvested", 0) + 1
            continue
        totals["ok"] += 1
        papers.append(paper)
        counts = f"{len(paper.questions)} câu + {len(paper.variants)} biến thể"
        print(f"  {path.name}: {paper.exam.title} ({counts})")
        made = [str(v.answer) for _, _, v in paper.variants if v.item_type == "SINGLE_CHOICE"]
        if warning := letter_balance_warning(made):
            print(f"    WARNING variants: {warning}")
    if args.apply:
        from app.infrastructure.ai_solver import answer_schema_for

        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
            nodes = await _nodes(s)
            for paper in papers:
                for number, q in paper.questions:
                    node = nodes.get(q.skill)
                    if node is None:
                        print(f"  {paper.drive_file_name} Câu {number}: skill {q.skill!r} not in the catalog")
                        totals["errors"] += 1
                        continue
                    options = keyed_options(q.item_type, q.options)
                    rationale = {
                        "answer_source": "AUTHORED", "key_source": "PRINTED_ON_PAPER", "explanation_md": q.solution,
                        "authoring_tool": args.tool,
                        "drive_file_id": paper.drive_file_id, "exam": paper.exam.as_metadata(),
                        "exam_question_no": number, **({"numeric_expression": q.sympy} if q.sympy else {}),
                        **({"needs_review": True, "review_note": q.review_note} if q.review_note else {}),
                    }  # fmt: skip
                    figure_ids = await _store_figures(s, tenant_id, paper.drive_file_id, q.figures)
                    ingested = await ingest_question(
                        s, tenant_id=tenant_id, created_by=actor, stable_code=paper.stable_code(number),
                        item_type=q.item_type, stem_text=q.stem,
                        figure_asset_ids=figure_ids, stem_media=media_for(figure_ids),
                        visibility_scope="SYSTEM_PUBLIC" if str(tenant_id) == SYSTEM_TENANT else "TENANT_PRIVATE",
                        answer_schema=answer_schema_for(q.item_type, q.answer, options=list(options)),
                        options=tuple(OptionInput(key=k, text=t) for k, t in options), difficulty_level=q.difficulty,
                        rationale=rationale, primary_taxonomy_node_id=node.id,
                        curriculum_node_id=await _curriculum_of(s, node, nodes), rights_status="ALLOWED_DERIVATIVE",
                        correlation_id=f"authoring-paper-{paper.drive_file_id}",
                    )  # fmt: skip
                    totals["stored" if ingested.created else "duplicate"] += 1
                for number, k, v in [] if args.originals_only else paper.variants:
                    node = nodes.get(v.skill)
                    if node is None:
                        print(f"  {paper.drive_file_name} Câu {number} bt {k}: skill {v.skill!r} not in the catalog")
                        totals["errors"] += 1
                        continue
                    options = keyed_options(v.item_type, v.options)
                    rationale = {
                        "answer_source": "AUTHORED", "explanation_md": v.solution, "authoring_tool": args.tool,
                        "variant_of": paper.stable_code(number), "variant_kind": v.variant_kind,
                        "drive_file_id": paper.drive_file_id, **({"numeric_expression": v.sympy} if v.sympy else {}),
                    }  # fmt: skip
                    figure_ids = await _store_figures(s, tenant_id, paper.drive_file_id, v.figures)
                    ingested = await ingest_question(
                        s, tenant_id=tenant_id, created_by=actor, stable_code=paper.variant_code(number, k),
                        item_type=v.item_type, stem_text=v.stem,
                        figure_asset_ids=figure_ids, stem_media=media_for(figure_ids),
                        visibility_scope="TENANT_PRIVATE",  # variants stay internal (antigravity-authoring policy)
                        answer_schema=answer_schema_for(v.item_type, v.answer, options=list(options)),
                        options=tuple(OptionInput(key=k2, text=t) for k2, t in options), difficulty_level=v.difficulty,
                        rationale=rationale, primary_taxonomy_node_id=node.id,
                        curriculum_node_id=await _curriculum_of(s, node, nodes), rights_status="ALLOWED_DERIVATIVE",
                        correlation_id=f"authoring-paper-{paper.drive_file_id}",
                    )  # fmt: skip
                    totals["variants_stored" if ingested.created else "duplicate"] += 1
    if args.build:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import build_drive_exams as bde

        from app.modules.assembly.public import assemble_from_question_versions, create_assessment, publish_assessment
        from app.modules.drive_sync.public import THPT_EXAM_ROOTS

        for paper in papers:
            spec = THPT_EXAM_ROOTS[paper.exam_root]
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
                taken = set((await s.execute(text("SELECT slug FROM assessments WHERE tenant_id = :t AND slug "
                                                  "IS NOT NULL"), {"t": tenant_id})).scalars())  # fmt: skip
                if paper.exam.slug in taken:
                    continue  # built before
                rows = (
                    await s.execute(
                        text(
                            "SELECT stable_code, current_version_id, item_type, "
                            "  (publication_status = 'PUBLISHED' AND verification_status = 'VERIFIED') AS ok "
                            "FROM questions WHERE tenant_id = :t AND stable_code LIKE :p "
                            "AND current_version_id IS NOT NULL"
                        ),
                        {"t": tenant_id, "p": f"AUTH-P-{paper.drive_file_id}-Q%"},
                    )
                ).all()
                bank = [bde.BankQuestion(int(re.search(r"-Q(\d{3})", r.stable_code).group(1)), r.current_version_id,
                                         r.item_type, bool(r.ok)) for r in rows]  # fmt: skip
                plan = bde.plan_paper(
                    source_document_id=uuid.uuid4(), exam=paper.exam.as_metadata(), subject_code=spec.subject_code,
                    questions=bank, expected=len(paper.questions), min_ratio=args.min_ratio, min_questions=5,
                )  # fmt: skip
                if plan.skipped_reason:
                    print(f"  not ready: {paper.exam.title}: {plan.skipped_reason}")
                    totals["not_ready"] += 1
                    continue
                created = await create_assessment(
                    s, tenant_id=tenant_id, title=plan.title, subject_code=spec.subject_code, grade_band="GRADE_12",
                    exam_type_code="THPT_MOCK", access_tier="FREE", rights_status="ALLOWED_DERIVATIVE",
                    # a school / Sở paper in the system tenant is the public catalogue (the rights policy allows it)
                    visibility_scope="SYSTEM_PUBLIC" if str(tenant_id) == str(SYSTEM_TENANT) else "TENANT_PRIVATE",
                )  # fmt: skip
                await s.execute(text("UPDATE assessments SET slug = :s WHERE id = :id"),
                                {"s": paper.exam.slug, "id": created.id})  # fmt: skip
                await assemble_from_question_versions(
                    s, created.id, items=plan.items, framework_code=bde.FRAMEWORK_CODE,
                    random_seed=int(uuid.uuid5(uuid.NAMESPACE_URL, paper.exam.slug).hex[:8], 16),
                    duration_seconds=bde.DURATION_MINUTES.get(spec.subject_code, bde.DEFAULT_DURATION_MINUTES) * 60,
                    snapshot_framework_code=bde.SNAPSHOT_FRAMEWORK_CODE,
                )  # fmt: skip
                await publish_assessment(s, created.id, published_by=actor, correlation_id=f"paper:{paper.exam.slug}")
                totals["built"] += 1
                print(f"  built: {plan.title}")
    mode = "build" if args.build else ("apply" if args.apply else "check")
    print(json.dumps({"mode": mode, "files": len(files), **totals}, ensure_ascii=False))
    return 1 if totals["errors"] and not (args.apply or args.build) else 0


# ------------------------------------------------------------------------------------------------------ review ---

REVIEW_VERDICTS = ("OK", "FIX", "REJECT", "SKIP")


@dataclass(slots=True)
class ReviewVerdict:
    code: str
    verdict: str
    fixed: AuthoredQuestion | None  # the corrected question (OK / FIX), checked like an authored one
    note: str
    errors: list[str] = field(default_factory=list)


def parse_review(raw: dict[str, Any], original: dict[str, Any] | None) -> ReviewVerdict:
    """One reviewer verdict on a held-back bank question. OK / FIX carry the whole (possibly corrected) question;
    fields left out keep the exported values."""
    out = ReviewVerdict(code=str(raw.get("code") or "").strip(), verdict=str(raw.get("verdict") or "").strip().upper(),
                        fixed=None, note=str(raw.get("note") or "")[:500])  # fmt: skip
    if out.verdict not in REVIEW_VERDICTS:
        out.errors.append(f"verdict: one of {', '.join(REVIEW_VERDICTS)}")
    if original is None:
        out.errors.append(f"code: {out.code!r} was not in the exported batch")
        return out
    if out.verdict in ("REJECT", "SKIP"):
        if not out.note:
            out.errors.append("note: say why")
        return out
    merged = {k: raw.get(k, original.get(k)) for k in ("skill", "item_type", "difficulty", "stem", "options",
                                                      "answer", "solution", "sympy")}  # fmt: skip
    q = parse_question({**merged, "id": "review-" + re.sub(r"[^a-z0-9]+", "-", out.code.lower())[:50]})
    out.fixed = q
    out.errors += q.errors
    return out


def _source_link(rationale: dict[str, Any]) -> str | None:
    """`Câu 5 – https://drive.google.com/file/d/<id>/view`: where the reviewer sees the printed question and figure."""
    prov = rationale.get("provenance") or {}
    fid = prov.get("drive_file_id") or rationale.get("drive_file_id")
    if not fid:
        return None
    label = prov.get("label") or (f"Câu {rationale['exam_question_no']}" if rationale.get("exam_question_no") else "")
    return f"{label} – https://drive.google.com/file/d/{fid}/view".lstrip(" –")


async def _held_questions(
    s: Any, tenant_id: uuid.UUID, limit: int, reason: str | None, include_crawled: bool = False
) -> list[dict[str, Any]]:
    """Drafts the gate sent to review, or DISPUTED ones. Web-crawled questions (CRW-*, other sites' content) are
    left out unless asked: only the Drive bank and our own authoring are in the publishing policy."""
    from sqlalchemy import text

    rows = (
        await s.execute(
            text(
                "WITH held AS ("
                "  SELECT DISTINCT ON (e.aggregate_id) e.aggregate_id AS qid, e.payload_json->'reason_codes' AS codes "
                "  FROM outbox_events e WHERE e.tenant_id = :t AND e.event_type = 'question.review.required' "
                "  ORDER BY e.aggregate_id, e.created_at DESC) "
                "SELECT q.id, q.stable_code, q.item_type, q.difficulty_level, n.code AS skill, n.node_type, "
                "  v.id AS vid, v.stem_json, v.options_json, a.answer_schema, a.rationale_json, "
                "  COALESCE(h.codes, '[\"DISPUTED\"]'::jsonb) AS codes "
                "FROM questions q LEFT JOIN held h ON h.qid = q.id "
                "LEFT JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id "
                "JOIN LATERAL (SELECT * FROM question_versions v WHERE v.question_id = q.id "
                "              ORDER BY v.version_no DESC LIMIT 1) v ON true "
                "LEFT JOIN question_version_answers a ON a.question_version_id = v.id "
                "WHERE q.tenant_id = :t AND q.publication_status = 'DRAFT' "
                "AND (h.qid IS NOT NULL OR q.verification_status = 'DISPUTED') "
                "AND (CAST(:r AS text) IS NULL OR h.codes ? :r) "
                "AND (:crawled OR q.stable_code NOT LIKE 'CRW-%') "
                "ORDER BY q.stable_code LIMIT :n"
            ),
            {"t": tenant_id, "n": limit, "r": reason, "crawled": include_crawled},
        )
    ).all()
    out = []
    for r in rows:
        rat = r.rationale_json or {}
        keys = "abcd" if r.item_type == "CLUSTER_TRUE_FALSE" else "ABCDEFGH"
        out.append({
            "code": r.stable_code, "reasons": list(r.codes or []), "skill": r.skill, "item_type": r.item_type,
            "difficulty": r.difficulty_level, "stem": (r.stem_json or {}).get("text", ""),
            "has_figure": bool((r.stem_json or {}).get("media")),
            "options": [o.get("text", "") for o in (r.options_json or [])],
            "answer": _answer_text(r.item_type, r.answer_schema) if r.answer_schema else None,
            "solution": rat.get("explanation_md") or rat.get("summary_md") or rat.get("solution_steps") or "",
            "ai_votes": rat.get("key_votes"), "key_confidence": rat.get("key_confidence"),
            "warnings": rat.get("warnings"), "source": _source_link(rat),
            "_keys": keys,
        })  # fmt: skip
    return out


async def run_review(args: argparse.Namespace) -> int:
    """Export the questions the Flow 3 gate held back for a reviewer (Antigravity), or apply the verdicts: the
    corrected question is written back to its draft, the review is recorded in its rationale and the gate is run
    again (a computed key must still match its `sympy` expression in the sandbox, fail-closed)."""
    from sqlalchemy import text

    from app.platform.tenancy import DbRole, tenant_transaction

    tenant_id, actor = await _context(args.tenant, args.operator_user_id)
    batch_dir = Path(args.dir)
    if args.export:
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
            held = await _held_questions(s, tenant_id, args.limit, args.reason, args.include_crawled)
        in_dir = batch_dir.parent / "in"
        in_dir.mkdir(parents=True, exist_ok=True)
        name = f"batch-{uuid.uuid4().hex[:6]}.jsonl"
        (in_dir / name).write_text("".join(json.dumps({k: v for k, v in h.items() if k != "_keys"}, ensure_ascii=False)
                                           + "\n" for h in held), encoding="utf-8")  # fmt: skip
        from collections import Counter

        print(f"{in_dir / name}: {len(held)} held-back questions; reasons "
              f"{dict(Counter(r for h in held for r in h['reasons']))}")  # fmt: skip
        return 0

    exported = {}
    for f in sorted((batch_dir.parent / "in").glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                exported[d["code"]] = d
    totals = {"ok": 0, "errors": 0, "published": 0, "held_again": 0, "rejected": 0, "skipped": 0}
    verdicts = []
    for path in _files(args, "*.jsonl"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"  {path.name}:{n}: invalid JSON ({exc.msg}, column {exc.colno})")
                totals["errors"] += 1
                continue
            v = parse_review(raw, exported.get(str(raw.get("code") or "").strip()))
            if v.errors:
                print(f"  {path.name}:{n} [{v.code}]: " + "; ".join(v.errors))
                totals["errors"] += 1
                continue
            totals["ok"] += 1
            verdicts.append(v)
    if not args.apply:
        print(json.dumps({"mode": "check", **totals}, ensure_ascii=False))
        return 1 if totals["errors"] else 0
    if actor is None:
        raise SystemExit("NO_OPERATOR_USER")

    from app.infrastructure.ai_solver import answer_schema_for
    from app.modules.quality.public import run_gate
    from app.modules.questions.public import apply_repaired_draft, keyed_options, load_published_fingerprints

    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as s:
        nodes = await _nodes(s)
        fingerprints = await load_published_fingerprints(s, tenant_id)
        for v in verdicts:
            row = (
                await s.execute(
                    text("SELECT q.id, v.id AS vid, v.stem_json, a.rationale_json FROM questions q "
                         "JOIN LATERAL (SELECT * FROM question_versions v WHERE v.question_id = q.id "
                         "              ORDER BY v.version_no DESC LIMIT 1) v ON true "
                         "LEFT JOIN question_version_answers a ON a.question_version_id = v.id "
                         "WHERE q.tenant_id = :t AND q.stable_code = :c AND q.publication_status = 'DRAFT'"),
                    {"t": tenant_id, "c": v.code},
                )
            ).first()  # fmt: skip
            if row is None:
                print(f"  {v.code}: no longer a draft - skipped")
                totals["skipped"] += 1
                continue
            if v.verdict == "SKIP":
                totals["skipped"] += 1
                continue
            if v.verdict == "REJECT":
                await s.execute(text("UPDATE questions SET publication_status = 'ARCHIVED' WHERE id = :id"),
                                {"id": row.id})  # fmt: skip
                totals["rejected"] += 1
                continue
            q = v.fixed
            node = nodes.get(q.skill)
            options = keyed_options(q.item_type, q.options)
            rationale = {k: val for k, val in (row.rationale_json or {}).items()
                         if k not in ("needs_review", "answer_conflict", "numeric_check")}  # fmt: skip
            rationale.update({
                "explanation_md": q.solution, "key_review": {"by": args.tool, "verdict": v.verdict, "note": v.note},
                **({"numeric_expression": q.sympy} if q.sympy else {}),
                        **({"needs_review": True, "review_note": q.review_note} if q.review_note else {}),
            })  # fmt: skip
            await apply_repaired_draft(
                s, question_id=row.id, version_id=row.vid, item_type=q.item_type,
                primary_taxonomy_node_id=node.id if node is not None else None, difficulty_level=q.difficulty,
                stem_json={**(row.stem_json or {}), "text": q.stem}, options=list(options),
                answer_schema=answer_schema_for(q.item_type, q.answer, options=list(options)),
                rationale_json=rationale, change_reason=f"reviewed by {args.tool}: {v.verdict} {v.note}"[:500],
            )  # fmt: skip
            outcome = await run_gate(
                s, version_id=row.vid, approved_by=actor, published_fingerprints=fingerprints,
                independent_expression=q.sympy, correlation_id=f"review-{v.code}",
            )  # fmt: skip
            if outcome.verdict == "PUBLISHED":
                totals["published"] += 1
            else:
                totals["held_again"] += 1
                print(f"  {v.code}: still {outcome.verdict} {','.join(outcome.codes)}")
    print(json.dumps({"mode": "apply", **totals}, ensure_ascii=False))
    return 0


# ------------------------------------------------------------------------------------------------------ status ---


async def run_status(args: argparse.Namespace) -> int:
    """How the authored content is doing: questions by source and pipeline state, why the gate held some back,
    variants by kind, lessons, and the papers ready to build. Read-only."""
    from collections import Counter

    from sqlalchemy import text

    from app.platform.tenancy import tenant_transaction

    tenant_id, _ = await _context(args.tenant, None)
    async with tenant_transaction(tenant_id) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT q.id, q.stable_code, q.publication_status AS pub, q.verification_status AS ver, "
                    "  q.item_type, q.difficulty_level AS lvl, q.created_at "
                    "FROM questions q WHERE q.tenant_id = :t AND q.stable_code LIKE 'AUTH-%' "
                    "AND q.created_at >= now() - make_interval(days => :d) AND q.stable_code NOT LIKE '%EXAMPLE%'"
                ),
                {"t": tenant_id, "d": args.days},
            )
        ).all()
        held = (
            (
                await s.execute(
                    text(
                        "SELECT aggregate_id, payload_json->'reason_codes' AS codes FROM outbox_events "
                        "WHERE tenant_id = :t AND event_type IN ('question.quarantined', 'question.review.required') "
                        "AND aggregate_id = ANY(:ids)"
                    ),
                    {"t": tenant_id, "ids": [r.id for r in rows]},
                )
            ).all()
            if rows
            else []
        )
        lessons = (
            await s.execute(
                text(
                    "SELECT publication_status, count(*) FROM content_items WHERE tenant_id = :t "
                    "AND slug LIKE 'auth-%' AND slug NOT LIKE '%example%' GROUP BY 1"
                ),  # fmt: skip
                {"t": tenant_id},
            )
        ).all()

    def source(code: str) -> str:
        return "paper" if code.startswith("AUTH-P-") else "variant" if code.startswith("AUTH-V-") else "authored"

    by_source: dict[str, Counter[str]] = {}
    for r in rows:
        by_source.setdefault(source(r.stable_code), Counter())[f"{r.pub}/{r.ver}"] += 1
    codes = Counter(str(c) for h in held for c in (h.codes or ()))
    held_codes = {h.aggregate_id: list(h.codes or ()) for h in held}
    papers = Counter(r.stable_code.split("-Q")[0] for r in rows if r.stable_code.startswith("AUTH-P-"))
    ready = Counter(
        r.stable_code.split("-Q")[0] for r in rows
        if r.stable_code.startswith("AUTH-P-") and r.pub == "PUBLISHED" and r.ver == "VERIFIED"
    )  # fmt: skip
    print(f"Authored content, last {args.days} days ({args.tenant}): {len(rows)} questions")
    for src, c in sorted(by_source.items()):
        total = sum(c.values())
        published = sum(n for k, n in c.items() if k.startswith("PUBLISHED"))
        print(f"  {src:9} {total:5}  published {published} ({published * 100 // max(total, 1)}%)  {dict(c)}")
    print("  levels:", dict(Counter(r.lvl for r in rows)), " types:", dict(Counter(r.item_type for r in rows)))
    if codes:
        print("  held back by the gate:", dict(codes.most_common()))
        for r in [r for r in rows if r.id in held_codes][: args.show]:
            print(f"    {r.stable_code}: {', '.join(map(str, held_codes[r.id]))}")
    for code, n in sorted(papers.items()):
        print(f"  paper {code[7:]}: {ready.get(code, 0)}/{n} published" + ("  -> ready for --build"
              if ready.get(code, 0) >= 0.9 * n else ""))  # fmt: skip
    print("  lessons:", {str(k): v for k, v in lessons} or "none")
    return 0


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
            (
                await s.execute(
                    text(
                        "SELECT DISTINCT cv.title FROM content_items i "
                        "JOIN taxonomy_nodes n ON n.id = i.primary_taxonomy_node_id "
                        "JOIN content_versions cv ON cv.content_item_id = i.id "
                        "WHERE n.code_path <@ CAST(:p AS ltree) AND i.publication_status <> 'ARCHIVED' LIMIT 60"
                    ),
                    {"p": root.code_path},
                )
            )
            .scalars()
            .all()
        )
        prefixes = sorted({r.stable_code.split("-")[1] for r in rows if r.stable_code.startswith("GDRIVE-")})
        files = (
            (
                await s.execute(
                    text(
                        "SELECT DISTINCT title, substring(external_id from 8) AS fid FROM source_documents "
                        "WHERE external_id LIKE 'gdrive:%' AND substring(external_id from 8 for 12) = ANY(:p)"
                    ),
                    {"p": prefixes},
                )
            ).all()
            if prefixes
            else []
        )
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
                        text(
                            "SELECT question_version_id, answer_schema FROM question_version_answers "
                            "WHERE question_version_id = ANY(:ids)"
                        ),  # fmt: skip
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
    pp = sub.add_parser("papers", help="check / store (--apply) / rebuild (--build) transcribed school papers")
    pp.add_argument("--dir", default="authoring/papers/out")
    pp.add_argument("--apply", action="store_true", help="store the questions as DRAFTs")
    pp.add_argument("--build", action="store_true", help="rebuild papers whose questions are published as exams")
    pp.add_argument(
        "--originals-only",
        action="store_true",
        help="store only the paper's own questions, not the variants (the public catalogue: --tenant system-public)",
    )
    pp.add_argument("--min-ratio", type=float, default=0.9, help="published share of a paper needed to build it")
    pp.add_argument("--tool", default="antigravity")
    pp.add_argument("--todo", action="store_true", help="list the school papers of --exam-root not in the bank yet")
    pp.add_argument("--exam-root", default="EXAM25_MATH", help="with --todo: e.g. EXAM25_MATH, EXAM25_HIST")
    pp.add_argument("--limit", type=int, default=60, help="with --todo: papers listed")
    tp = sub.add_parser("topics", help="check / store (--apply) transcribed topic documents (chuyên đề, dạng)")
    tp.add_argument("--dir", default="authoring/topics/out")
    tp.add_argument("--apply", action="store_true", help="store the questions as DRAFTs")
    tp.add_argument("--originals-only", action="store_true", help="the document's questions only, not variants")
    tp.add_argument("--tool", default="antigravity")
    rv = sub.add_parser("review", help="export held-back bank questions for review, or check / apply the verdicts")
    rv.add_argument("--dir", default="authoring/review/out", help="the verdict files (exports go to ../in)")
    rv.add_argument("--export", action="store_true", help="write a batch of held-back questions to review/in")
    rv.add_argument("--limit", type=int, default=100, help="with --export: questions per batch")
    rv.add_argument("--reason", help="with --export: only this gate code, e.g. KEY_NEEDS_REVIEW")
    rv.add_argument("--apply", action="store_true", help="write the fixes and run the gate again")
    rv.add_argument("--include-crawled", action="store_true", help="with --export: also CRW-* web-crawled drafts")
    rv.add_argument("--tool", default="antigravity")
    st = sub.add_parser("status", help="how the authored content is doing (read-only)")
    st.add_argument("--days", type=int, default=30)
    st.add_argument("--show", type=int, default=15, help="held-back questions listed")
    sk = sub.add_parser("skills", help="check (and with --apply create) the dạng proposed for a bài")
    sk.add_argument("--dir", default="authoring/skills/out")
    sk.add_argument("--apply", action="store_true", help="create the SKILL nodes (default: check only)")
    rf = sub.add_parser("reference", help="write the study pack (coverage, samples, Drive files) of a bài / dạng")
    rf.add_argument("--node", required=True, help="a bài or dạng code from the catalog")
    rf.add_argument("--samples", type=int, default=30)
    rf.add_argument("--out", default="authoring/reference")
    for q in (sub.choices["questions"], sub.choices["lessons"], c, sk, rf, pp, tp, st, rv):
        q.add_argument("--tenant", default="h2edu-demo")
        q.add_argument("--operator-user-id")
    args = p.parse_args(argv)
    runner = {"catalog": run_catalog, "questions": run_questions, "lessons": run_lessons, "skills": run_skills,
              "papers": run_papers, "topics": run_topics, "reference": run_reference,
              "status": run_status, "review": run_review}[args.cmd]  # fmt: skip
    return asyncio.run(runner(args))


if __name__ == "__main__":
    raise SystemExit(main())
