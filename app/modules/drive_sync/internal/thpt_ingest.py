"""Targeted THPT Google Drive ingestion with deterministic topic lock, CH+DA pairing, and DRAFT hold."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.third_party_scrub import scrub_options, scrub_third_party
from app.infrastructure.ai_solver import (
    READ_BATCH,
    AiSolver,
    ReadItem,
    TaxonomyHint,
    read_concurrency,
    solve_concurrency,
    text_layer_artefacts,
)
from app.modules.content.public import ContentBlockDraft, create_content_item
from app.modules.curriculum.public import (
    get_curriculum_version_by_code,
    list_curriculum_nodes,
    list_mappings_for_curriculum_node,
)
from app.modules.drive_sync.internal.models import SourceConnection
from app.modules.drive_sync.internal.public_drive import (
    DOCX_MIME,
    PDF_MIME,
    PublicDriveClient,
    PublicDriveError,
    infer_mime_from_bytes,
)
from app.modules.drive_sync.internal.study_dang import (
    block_drafts,
    is_skill_node,
    match_dang_sections,
    match_file_dang_hint,
    skill_children,
)
from app.modules.drive_sync.internal.thpt_manifest import (
    ALL_DRIVE_ROOTS,
    ROOT_DRIVE_FOLDER_ID,
    DriveIngestUnit,
    MappedDriveTarget,
    SubjectRootSpec,
    extract_dang_spec,
    plan_ingest_units,
)
from app.modules.ingestion.public import IngestionValidationError, submit_import
from app.modules.parsers.public import (
    convert_office_bytes_to_pdf,
    docx_is_text_only,
    extract_docx_plain_text,
    extract_docx_study_markdown,
    extract_exam_structure_and_pdf_from_asset,
    extract_exam_structure_from_asset,
    has_broken_study_math,
    normalize_document_text,
    read_docx_formulas,
    split_study_guide,
    split_study_guide_by_dang,
)
from app.modules.questions.public import (
    PreparedQuestion,
    RawQuestion,
    load_taxonomy_hints,
    pictures_for,
    solve_each,
    store_prepared,
)
from app.modules.taxonomy.public import create_taxonomy_node, get_node_by_code, normalize_ltree_label
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger(__name__)

MAX_THPT_FILE_BYTES = 40 * 1024 * 1024
_PUBLIC_VAULT_REF = "public://drive/thptqg2026"
_BLANK_OPTION_RE = re.compile(
    r"^(?:[\s.,;…_\\\-/()]+|(?:và|hoặc|[a-h]\)|[\s.,;…_\\\-])+)$",
    re.IGNORECASE,
)
_VISUAL_DIAGRAM_KW_RE = re.compile(
    r"(?:hình\s*(?:vẽ|bên|dưới|trên|sau|nào)|như\s*hình|đồ\s*thị|do thi|"
    r"bảng\s*(?:biến thiên|xét dấu)|bang bien thien|sơ\s*đồ|so do|biểu\s*đồ|"
    r"mạch\s*điện|thí\s*nghiệm|thi nghiem|đường\s*cong|miền\s*nghiệm|miền\s*không|gạch\s*chéo|trên\s*trục)",
    re.IGNORECASE,
)
_SINGLE_OPTION_KEY_RE = re.compile(
    r"^\s*(?:(?:chọn|đáp\s*án|phương\s*án|câu|đúng|là)\s+)*(?:[:\-]\s*)?[A-Ha-h](?:\s*\.)?\s*$",
    re.IGNORECASE,
)
_TF_COMPACT_KEY_RE = re.compile(r"^[ĐSđsTFtf]{4}$")
_MCQ_COMPANION_NAME_RE = re.compile(r"(?:-da-tn\b|_tn\b|dap\s*an\s*trac\s*nghiem)", re.IGNORECASE)


def _is_equation_sized_box(box: dict[str, Any]) -> bool:
    try:
        w = float(box["x1"]) - float(box["x0"])
        h = float(box["y1"]) - float(box["y0"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        (w < 120.0 and h < 70.0)
        or (w < 165.0 and h < 48.0)
        or (h < 52.0 and w / max(h, 1.0) >= 3.5)
    )


def _is_compatible_source_answer(item_type: str, raw_answer: str | None) -> str | None:
    """Reject clearly cross-section / wrong-type paired answers before AI solving."""
    if raw_answer is None:
        return None
    val = str(raw_answer).strip()
    if not val:
        return None
    if item_type == "ESSAY":
        if _SINGLE_OPTION_KEY_RE.fullmatch(val) or _TF_COMPACT_KEY_RE.fullmatch(val):
            return None
        return val
    if item_type == "SINGLE_CHOICE":
        if "\n" in val or len(val) > 32:
            return None
        return val
    if item_type == "CLUSTER_TRUE_FALSE":
        if _SINGLE_OPTION_KEY_RE.fullmatch(val) or len(val) > 48:
            return None
        return val
    if item_type == "SHORT_NUMERIC":
        if _SINGLE_OPTION_KEY_RE.fullmatch(val) or len(val) > 32 or not re.search(r"\d", val):
            return None
        return val
    return val


def _filter_inline_equation_figures(
    figure_pngs: tuple[bytes, ...],
    figure_bboxes: tuple[dict[str, Any], ...],
    stem_text: str,
    options: Sequence[str] = (),
) -> tuple[bytes, ...]:
    """Drop tiny inline MathType equation crops and decorative cliparts on purely textual stems.

    Even when a stem mentions "đồ thị" or "hình vẽ", if at least one diagram-sized figure box is also present
    we drop smaller equation-sized crops (`y = (x+a)/(x+1)`) so they never shadow the real figure as `Hình 1`.
    If a purely textual stem (no visual keyword in stem/options) accidentally captured multiple (>= 2) decorative
    images, drop all of them rather than polluting text-only questions.
    """
    cleaned_stem = re.sub(r"\[\[FIG_P\d+_\d+\]\]", " ", stem_text or "").strip()
    if not figure_pngs or not cleaned_stem:
        return figure_pngs
    combined_text = " ".join([cleaned_stem, *(str(o) for o in options)]).strip()
    has_visual_cue = bool(_VISUAL_DIAGRAM_KW_RE.search(combined_text))
    if not has_visual_cue and len(figure_pngs) >= 2:
        return ()
    has_large_diagram = any(
        not _is_equation_sized_box(figure_bboxes[i])
        for i in range(min(len(figure_pngs), len(figure_bboxes)))
    )
    if has_visual_cue and not has_large_diagram:
        return figure_pngs
    kept: list[bytes] = []
    for idx, png in enumerate(figure_pngs):
        box = figure_bboxes[idx] if idx < len(figure_bboxes) else None
        if box is not None and _is_equation_sized_box(box):
            continue
        if not has_visual_cue and box is not None:
            try:
                if float(box["y1"]) - float(box["y0"]) < 85.0:
                    continue
            except (KeyError, TypeError, ValueError):
                pass
        kept.append(png)
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class ThptUnitOutcome:
    subject_key: str
    drive_file_id: str
    name: str
    taxonomy_code_path: str
    difficulty_hint: str | None
    status: str  # INGESTED | SKIPPED | ERROR
    reason: str | None = None
    companion_file_id: str | None = None
    created_questions: int = 0
    duplicate_questions: int = 0
    unresolved_questions: int = 0
    content_item_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ThptIngestReport:
    subject_key: str
    listed_files: int
    planned_units: int
    skipped_duplicates_or_assets: int
    dry_run: bool
    outcomes: tuple[ThptUnitOutcome, ...] = ()
    stopped_reason: str | None = None

    @property
    def created_questions_total(self) -> int:
        return sum(o.created_questions for o in self.outcomes)

    @property
    def content_items_total(self) -> int:
        return sum(1 for o in self.outcomes if o.content_item_id is not None)

    @property
    def skipped_already_ingested(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "SKIPPED" and o.reason == "ALREADY_INGESTED")

    @property
    def partial_or_failed_units(self) -> int:
        return sum(
            1
            for o in self.outcomes
            if o.status == "ERROR" or (o.status == "INGESTED" and o.unresolved_questions > 0)
        )


@dataclass(slots=True)
class _ScopeMaps:
    hints: tuple[TaxonomyHint, ...]
    taxonomy_by_code: dict[str, uuid.UUID]
    hint_by_id: dict[uuid.UUID, TaxonomyHint]
    curriculum_by_code: dict[tuple[str, str], uuid.UUID]
    curriculum_by_taxonomy: dict[uuid.UUID, uuid.UUID]


def _skill_parent(maps: _ScopeMaps, parent_hint: TaxonomyHint, display: str) -> TaxonomyHint:
    """Route extrema Dạng nodes onto Toán 12 Chương 1 Bài 2 (Cực trị) rather than Bài 1 (Đơn điệu)."""
    if (parent_hint.code_path or parent_hint.code).endswith(".toan_12.c1.b1") and "cực trị" in display.lower():
        sib_b2 = next(
            (h for h in maps.hint_by_id.values() if (h.code_path or h.code).endswith(".toan_12.c1.b2")),
            None,
        )
        if sib_b2 is not None:
            return sib_b2
    return parent_hint


async def _ensure_skill_hints(
    maps: _ScopeMaps,
    *,
    parent_tax_id: uuid.UUID | None,
    parent_curr_id: uuid.UUID | None,
    dang_specs: Sequence[tuple[str, str]],
) -> dict[str, TaxonomyHint]:
    """Ensure `SKILL` child nodes (`Dạng 1`, `Dạng 2`...) exist under `parent_tax_id` in `SYSTEM_PUBLIC`."""
    if parent_tax_id is None or not dang_specs:
        return {}
    parent_hint = maps.hint_by_id.get(parent_tax_id)
    if parent_hint is None:
        return {}
    if re.fullmatch(r"d\d+(?:_\d+)?", (parent_hint.code_path or parent_hint.code).split(".")[-1]):
        return {}
    unique = dict.fromkeys(dang_specs)
    resolved: dict[str, TaxonomyHint] = {}
    missing: list[tuple[str, str, TaxonomyHint]] = []
    for slug, display in unique:
        target_parent = _skill_parent(maps, parent_hint, display)
        code = f"{target_parent.code}.{slug}"
        cpath = f"{target_parent.code_path or target_parent.code}.{normalize_ltree_label(slug)}"
        existing_id = maps.taxonomy_by_code.get(cpath) or maps.taxonomy_by_code.get(code)
        if existing_id and existing_id in maps.hint_by_id:
            resolved[slug] = maps.hint_by_id[existing_id]
        else:
            missing.append((slug, display, target_parent))
    if not missing:
        return resolved

    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as sys_session:
        for slug, display, target_parent in missing:
            code = f"{target_parent.code}.{slug}"[:64]
            cpath = f"{target_parent.code_path or target_parent.code}.{normalize_ltree_label(slug)}"
            node = await get_node_by_code(sys_session, code=code, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
            if node is None:
                node, _ver = await create_taxonomy_node(
                    sys_session,
                    tenant_id=SYSTEM_PUBLIC_TENANT_ID,
                    node_type="SKILL",
                    code=code,
                    name=display[:180],
                    visibility_scope="SYSTEM_PUBLIC",
                    parent_id=target_parent.id,
                    code_path=cpath,
                )
            elif not node.is_active:
                # Inactive SYSTEM_PUBLIC nodes are hidden from tenant sessions by RLS (`is_active IS TRUE`).
                continue
            hint = TaxonomyHint(id=node.id, code=node.code, name=display[:180], code_path=node.code_path)
            maps.taxonomy_by_code[node.code_path] = node.id
            maps.taxonomy_by_code[node.code] = node.id
            maps.hint_by_id[node.id] = hint
            if parent_curr_id is not None:
                maps.curriculum_by_taxonomy.setdefault(node.id, parent_curr_id)
            resolved[slug] = hint
    return resolved


def _slug(name: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFD", name.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(c for c in plain if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60] or "tai-lieu"


_PDFIUM_LOCK = threading.Lock()


def render_study_guide_pages_for_ai(raw_pdf: bytes, *, max_pages: int = 6) -> list[bytes]:
    """Render the opening theory/method/example pages of a PDF study guide at 150 DPI for Vision reading."""
    from app.infrastructure.pdf_engine import PDFEngineAdapter, PDFEngineError, PDFPasswordRequired

    try:
        with _PDFIUM_LOCK, PDFEngineAdapter.open(raw_pdf) as pdf:
            count = min(max_pages, pdf.page_count)
            return [pdf.render_png(i, dpi=150.0) for i in range(count)]
    except (PDFEngineError, PDFPasswordRequired):
        return []


async def extract_study_guide_text_for_ai(
    raw: bytes,
    mime_type: str,
    *,
    filename: str,
    doc_text: str,
    solver: AiSolver | None,
    rendered_pdf: bytes | None = None,
) -> str:
    """Recover full LaTeX formulas via Vision OCR when PDF glyphs or DOCX MathType/OLE equations are missing."""
    if solver is None or not solver.has_vision:
        return doc_text
    if not has_broken_study_math(doc_text, raw_bytes=raw if mime_type == DOCX_MIME else None):
        return doc_text
    pdf_bytes = (
        raw
        if mime_type == PDF_MIME
        else (rendered_pdf or await asyncio.to_thread(convert_office_bytes_to_pdf, raw, filename=filename))
    )
    if not pdf_bytes:
        return doc_text
    page_pngs = await asyncio.to_thread(render_study_guide_pages_for_ai, pdf_bytes)
    if not page_pngs:
        return doc_text
    ai_md = await solver.read_study_guide_pages(page_pngs, title=filename, text_hint=doc_text)
    return ai_md or doc_text


def _doc_text(raw: bytes, mime_type: str, *, max_pages: int = 60) -> str:
    if mime_type == PDF_MIME:
        from app.infrastructure.pdf_engine import PDFEngineAdapter, PDFEngineError, PDFPasswordRequired

        try:
            with _PDFIUM_LOCK, PDFEngineAdapter.open(raw) as pdf:
                text_out = "\n".join(pdf.text(i) for i in range(min(max_pages, pdf.page_count)))
        except (PDFEngineError, PDFPasswordRequired):
            return ""
        return normalize_document_text(text_out)[:100_000]
    md = extract_docx_study_markdown(raw)
    if md:
        return md[:100_000]
    return normalize_document_text(extract_docx_plain_text(raw))[:100_000]


def _study_blocks(text_body: str, *, title: str, source: dict[str, Any]) -> tuple[ContentBlockDraft, ...]:
    blocks = split_study_guide(text_body).blocks if text_body else ()
    return block_drafts(blocks, fallback_text=text_body or title, source=source)


@dataclass(frozen=True, slots=True)
class _TheoryItem:
    """One content item to store for the theory of a file: the lesson's, or one "Dạng" of it on its SKILL node."""

    slug: str
    title: str
    content_type: str | None  # None: decided as before (LESSON under a lesson code, else DOCUMENT)
    taxonomy_node_id: uuid.UUID | None
    blocks: tuple[Any, ...]  # StudyGuideBlock


async def _plan_theory_items(
    maps: _ScopeMaps, *, entry_name: str, doc_text: str, slug: str, tax_id: uuid.UUID | None,
    curr_id: uuid.UUID | None,
) -> list[_TheoryItem]:  # fmt: skip
    """The content items of a theory file, their SKILL nodes ensured beforehand (outside the tenant's transaction):

    * a file named after one Dạng ("Bài 04_Dạng 03_Phương trình hypebol_GV.pdf"): one item on that SKILL node;
    * a file of a whole lesson with "Dạng 1", "Dạng 2" sections: one item for the common theory on the lesson node,
      and one LESSON item per Dạng on its SKILL node (matched by title, else by number, else created as `d<k>`);
    * anything else: one item on the lesson node, as before."""
    lesson = maps.hint_by_id.get(tax_id) if tax_id is not None else None
    whole = split_study_guide(doc_text).blocks
    if lesson is None or is_skill_node(lesson):
        return [_TheoryItem(slug, entry_name[:500], None, tax_id, whole)]
    file_dang = extract_dang_spec(entry_name)
    if file_dang is not None:
        skill = match_file_dang_hint(file_dang[1], skill_children(maps.hint_by_id.values(), lesson))
        if skill is None:
            skills = await _ensure_skill_hints(
                maps, parent_tax_id=tax_id, parent_curr_id=curr_id, dang_specs=[file_dang]
            )
            skill = skills.get(file_dang[0])
        return [_TheoryItem(slug, entry_name[:500], None, skill.id if skill else tax_id, whole)]
    sections, _exercises = split_study_guide_by_dang(doc_text)
    matches = match_dang_sections(sections, skill_children(maps.hint_by_id.values(), lesson))
    if not matches:
        return [_TheoryItem(slug, entry_name[:500], None, tax_id, whole)]
    missing = [(f"d{m.section.dang_index}", m.section.dang_title) for m in matches if m.skill is None]
    created = (
        await _ensure_skill_hints(maps, parent_tax_id=tax_id, parent_curr_id=curr_id, dang_specs=missing)
        if missing
        else {}
    )
    items: list[_TheoryItem] = []
    common = next((s for s in sections if s.dang_index is None), None)
    if common is not None and common.blocks:
        items.append(_TheoryItem(slug, entry_name[:500], None, tax_id, common.blocks))
    used_slugs: set[str] = {slug}
    for m in matches:
        skill = m.skill or created.get(f"d{m.section.dang_index}")
        if not m.section.blocks:
            continue
        base_dang_slug = f"{slug}-d{m.section.dang_index}"[:248]
        cand_slug = base_dang_slug
        dup_n = 2
        while cand_slug in used_slugs:
            cand_slug = f"{base_dang_slug[:242]}-{dup_n}"
            dup_n += 1
        used_slugs.add(cand_slug)
        items.append(
            _TheoryItem(
                cand_slug,
                m.section.dang_title[:500],
                "LESSON",
                skill.id if skill is not None else tax_id,
                m.section.blocks,
            )
        )
    return items or [_TheoryItem(slug, entry_name[:500], None, tax_id, whole)]


def _norm_label(label: str | None, fallback_idx: int) -> str:
    if label:
        digits = re.search(r"\d+", label)
        if digits:
            return digits.group(0).lstrip("0") or "0"
    return str(fallback_idx)


async def ensure_public_drive_connection(
    session: AsyncSession, *, tenant_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Return `(connection_id, source_id, rights_status)` creating the public `@thptqg2026` source if missing."""
    conn = (
        await session.execute(
            select(SourceConnection).where(
                SourceConnection.tenant_id == tenant_id,
                SourceConnection.secret_vault_ref == _PUBLIC_VAULT_REF,
                SourceConnection.status == "CONNECTED",
            )
        )
    ).scalar_one_or_none()
    if conn is not None:
        rights = (
            await session.execute(
                text("SELECT rights_status FROM sources WHERE id = :s AND tenant_id = :t"),
                {"s": conn.source_id, "t": tenant_id},
            )
        ).scalar_one()
        return conn.id, conn.source_id, str(rights)

    source_row = (
        await session.execute(
            text(
                "SELECT id, rights_status FROM sources "
                "WHERE tenant_id = :t AND source_type = 'GOOGLE_DRIVE' AND base_uri = :uri LIMIT 1"
            ),
            {"t": tenant_id, "uri": f"https://drive.google.com/drive/folders/{ROOT_DRIVE_FOLDER_ID}"},
        )
    ).one_or_none()
    if source_row is None:
        source_id = (
            await session.execute(
                text(
                    "INSERT INTO sources (tenant_id, source_type, name, base_uri, rights_status, policy_status) "
                    "VALUES (:t, 'GOOGLE_DRIVE', 'Tailieu @thptqg2026', :uri, 'PENDING_REVIEW', 'ACTIVE') "
                    "RETURNING id"
                ),
                {"t": tenant_id, "uri": f"https://drive.google.com/drive/folders/{ROOT_DRIVE_FOLDER_ID}"},
            )
        ).scalar_one()
        rights = "PENDING_REVIEW"
    else:
        source_id, rights = source_row.id, str(source_row.rights_status)

    conn_id = (
        await session.execute(
            text(
                "INSERT INTO source_connections "
                "(tenant_id, source_id, provider, secret_vault_ref, granted_scopes, status) "
                "VALUES (:t, :s, 'GOOGLE_DRIVE', :vault, ARRAY['service_account.folder']::varchar(120)[], 'CONNECTED') "
                "RETURNING id"
            ),
            {"t": tenant_id, "s": source_id, "vault": _PUBLIC_VAULT_REF},
        )
    ).scalar_one()
    return conn_id, source_id, rights


async def _load_scope_maps(session: AsyncSession, version_codes: Sequence[str]) -> _ScopeMaps:
    hints = await load_taxonomy_hints(session)
    taxonomy_by_code = {(h.code_path or h.code): h.id for h in hints}
    curriculum_by_code: dict[tuple[str, str], uuid.UUID] = {}
    curriculum_by_taxonomy: dict[uuid.UUID, uuid.UUID] = {}

    for vcode in dict.fromkeys(version_codes):
        cv = await get_curriculum_version_by_code(session, code=vcode, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
        if cv is None:
            continue
        nodes = await list_curriculum_nodes(session, cv.id)
        for node in nodes:
            curriculum_by_code[(vcode, node.code)] = node.id
            mappings = await list_mappings_for_curriculum_node(session, node.id)
            for m in mappings:
                curriculum_by_taxonomy.setdefault(m.taxonomy_node_id, node.id)
    return _ScopeMaps(
        hints=hints,
        taxonomy_by_code=taxonomy_by_code,
        hint_by_id={h.id: h for h in hints},
        curriculum_by_code=curriculum_by_code,
        curriculum_by_taxonomy=curriculum_by_taxonomy,
    )


def _resolve_target_ids(
    maps: _ScopeMaps, target: MappedDriveTarget, *, filename: str = ""
) -> tuple[tuple[TaxonomyHint, ...], uuid.UUID | None, uuid.UUID | None]:
    """Scope hints to `target.taxonomy_code_path`, exposing sibling lessons for mixed chapters/files."""
    prefix = target.taxonomy_code_path
    while prefix:
        norm_fn = _slug(filename) if filename else ""
        # Mixed "Đơn điệu và cực trị" files land on b1 in manifest; expose chapter siblings so
        # `_refine_taxonomy_choice` and AiSolver can separate Cực trị (b2) from Đơn điệu (b1).
        solve_prefix = (
            "k12.math.toan_12.c1"
            if prefix == "k12.math.toan_12.c1.b1" and "cuc-tri" in norm_fn
            else prefix
        )
        scoped = tuple(
            h
            for h in maps.hints
            if (h.code_path or h.code) == solve_prefix or (h.code_path or h.code).startswith(f"{solve_prefix}.")
        )
        if scoped:
            tax_id = maps.taxonomy_by_code.get(prefix) or scoped[0].id
            if prefix.startswith("k12.math.toan_11.c2"):
                trig_id = maps.taxonomy_by_code.get("k12.math.toan_11.c1.b4")
                if trig_id and trig_id in maps.hint_by_id:
                    scoped = (*scoped, maps.hint_by_id[trig_id])
            curr_id: uuid.UUID | None = None
            if target.curriculum_node_code:
                curr_id = maps.curriculum_by_code.get((target.curriculum_version_code, target.curriculum_node_code))
            if curr_id is None:
                curr_id = maps.curriculum_by_taxonomy.get(tax_id)
            return scoped, tax_id, curr_id
        if "." not in prefix:
            break
        prefix = prefix.rsplit(".", 1)[0]
    return (), None, None


def _attach_companion_solutions(
    primary_drafts: list[Any], companion_raw: bytes, companion_mime: str, companion_name: str
) -> dict[str, tuple[str | None, str | None]]:
    """Extract `{norm_label: (answer, solution_text)}` from `-DA-TN` / `_HDG` companion files."""
    try:
        comp_art = extract_exam_structure_from_asset(
            mime_type=companion_mime, filename=companion_name, raw_bytes=companion_raw
        )
    except Exception as exc:
        log.warning("companion parse failed (%s): %s", companion_name, exc)
        return {}
    comp_drafts = [q for sec in comp_art.sections for q in sec.questions]
    by_label: dict[str, tuple[str | None, str | None]] = {}
    for idx, cq in enumerate(comp_drafts, start=1):
        lbl = _norm_label(cq.original_question_label, idx)
        sol = (cq.solution_md or "").strip() or None
        if not sol and cq.paired_answer and cq.stem_md:
            sol = cq.stem_md.strip()[:2000]
        by_label[lbl] = (cq.paired_answer, sol)
    return by_label


_Q_SUFFIX_RE = re.compile(r"-Q(\d{3})(?:-[A-Za-z0-9]+)?$")


def _parse_existing_q_indices(codes: Sequence[str]) -> set[int]:
    out: set[int] = set()
    for code in codes:
        m = _Q_SUFFIX_RE.search(code or "")
        if m:
            out.add(int(m.group(1)))
    return out


def _wants_theory(*, doc_role: str, doc_text: str, total_extracted: int) -> bool:
    """True only when a Drive unit should persist study-guide `content_items`."""
    if doc_role == "THEORY":
        return True
    if doc_role == "HYBRID" and doc_text:
        guide = split_study_guide(doc_text)
        if guide.has_theory and sum(len(b.text) for b in guide.blocks) >= 180:
            return True
    return total_extracted == 0 and bool(doc_text.strip())


async def _load_drive_completion_state(
    tenant_id: uuid.UUID,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Return `(complete_drive_file_ids, theory_required_file_ids, existing_content_slugs)`."""
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT replace(external_id, 'gdrive:', '') AS fid, "
                    "COALESCE((inferred_metadata_json->>'want_theory')::boolean, false) AS need_theory "
                    "FROM source_documents "
                    "WHERE tenant_id = :t AND external_id LIKE 'gdrive:%' "
                    "AND COALESCE((inferred_metadata_json->>'thpt_complete')::boolean, false) IS TRUE"
                ),
                {"t": tenant_id},
            )
        ).all()
        slugs = (
            await session.execute(
                text("SELECT slug FROM content_items WHERE tenant_id = :t AND slug LIKE 'gdrive-%'"),
                {"t": tenant_id},
            )
        ).scalars().all()
        # papers an author already transcribed (scripts/authoring_import.py papers: `AUTH-P-<drive id>-Qnnn`)
        authored = (
            await session.execute(
                text(
                    "SELECT DISTINCT substring(stable_code from 'AUTH-P-(.+)-Q[0-9]{3}') FROM questions "
                    "WHERE tenant_id = :t AND stable_code LIKE 'AUTH-P-%'"
                ),
                {"t": tenant_id},
            )
        ).scalars().all()
    complete_ids = frozenset(str(fid) for fid, _ in rows if fid) | frozenset(str(f) for f in authored if f)
    theory_ids = frozenset(str(fid) for fid, need in rows if fid and need)
    return complete_ids, theory_ids, frozenset(str(s) for s in slugs if s)


async def _stamp_source_doc_completion(
    session: AsyncSession,
    *,
    source_doc_id: uuid.UUID | None,
    metadata: dict[str, Any],
) -> None:
    if source_doc_id is None:
        return
    await session.execute(
        text(
            "UPDATE source_documents SET inferred_metadata_json = "
            "COALESCE(inferred_metadata_json, '{}'::jsonb) || CAST(:meta AS jsonb) WHERE id = :sd_id"
        ),
        {"sd_id": source_doc_id, "meta": json.dumps(metadata)},
    )


async def _prepare_unit(
    unit: DriveIngestUnit,
    *,
    client: PublicDriveClient,
    solver: AiSolver,
    maps: _ScopeMaps,
    tenant_id: uuid.UUID,
    max_questions_per_file: int | None = None,
    complete_file_ids: frozenset[str] = frozenset(),
    theory_file_ids: frozenset[str] = frozenset(),
    existing_slugs: frozenset[str] = frozenset(),
) -> tuple[
    bytes,
    bytes | None,
    str,
    str,
    list[tuple[int, PreparedQuestion]],
    str,
    uuid.UUID | None,
    uuid.UUID | None,
    bool,
    int,
    int,
] | ThptUnitOutcome:
    """Download, deduplicate, extract text/questions + visual LaTeX readings, and solve with strict topic lock."""
    entry = unit.primary
    target = unit.target
    slug = f"gdrive-{_slug(entry.name)}-{entry.id[:8].lower()}"
    if entry.id in complete_file_ids and (entry.id not in theory_file_ids or slug in existing_slugs):
        return ThptUnitOutcome(
            target.subject_key,
            entry.id,
            entry.name,
            target.taxonomy_code_path,
            target.difficulty_hint,
            "SKIPPED",
            "ALREADY_INGESTED",
        )
    try:
        raw = await client.download(entry.id, max_bytes=MAX_THPT_FILE_BYTES)
    except PublicDriveError as exc:
        return ThptUnitOutcome(
            target.subject_key,
            entry.id,
            entry.name,
            target.taxonomy_code_path,
            target.difficulty_hint,
            "ERROR",
            exc.code,
        )
    sha256 = hashlib.sha256(raw).hexdigest()
    mime = infer_mime_from_bytes(raw, entry.name)
    if mime not in (PDF_MIME, DOCX_MIME):
        return ThptUnitOutcome(
            target.subject_key,
            entry.id,
            entry.name,
            target.taxonomy_code_path,
            target.difficulty_hint,
            "SKIPPED",
            f"UNSUPPORTED_MIME:{mime}",
        )

    # Short dedup read: skip immediately only when previous run finished cleanly (`thpt_complete = true`).
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        existing_row = (
            await session.execute(
                text(
                    "SELECT dv.id AS dv_id, sd.id AS sd_id, sd.inferred_metadata_json AS meta "
                    "FROM document_versions dv JOIN source_documents sd ON sd.id = dv.source_document_id "
                    "WHERE dv.checksum_sha256 = :s AND dv.tenant_id = :t LIMIT 1"
                ),
                {"s": sha256, "t": tenant_id},
            )
        ).mappings().first()
        existing_content = (
            await session.execute(
                text("SELECT id FROM content_items WHERE tenant_id = :t AND slug = :slug LIMIT 1"),
                {"t": tenant_id, "slug": slug},
            )
        ).scalar_one_or_none()
        existing_codes = (
            (
                await session.execute(
                    text("SELECT stable_code FROM questions WHERE tenant_id = :t AND stable_code LIKE :pfx"),
                    {"t": tenant_id, "pfx": f"GDRIVE-{entry.id[:12]}-Q%"},
                )
            )
            .scalars()
            .all()
            if existing_row is not None
            else ()
        )
    existing_dv = existing_row["dv_id"] if existing_row is not None else None
    existing_sd = existing_row["sd_id"] if existing_row is not None else None
    existing_meta = (existing_row["meta"] or {}) if existing_row is not None else {}
    if (
        existing_dv is not None
        and existing_meta.get("thpt_complete") is True
        and (not existing_meta.get("want_theory") or existing_content is not None)
    ):
        return ThptUnitOutcome(
            target.subject_key,
            entry.id,
            entry.name,
            target.taxonomy_code_path,
            target.difficulty_hint,
            "SKIPPED",
            "ALREADY_INGESTED",
            content_item_id=existing_content,
        )
    done_indices = _parse_existing_q_indices(existing_codes)

    ext = ".pdf" if mime == PDF_MIME else ".docx"
    safe_filename = f"{_slug(entry.name)}{ext}"
    doc_text = await asyncio.to_thread(_doc_text, raw, mime)

    def _extract_sync() -> tuple[
        list[Any], list[tuple[bytes | None, tuple[bytes, ...]]], dict[int, dict[str, Any]], bool, bytes | None
    ]:
        if mime == DOCX_MIME and docx_is_text_only(raw):
            art = extract_exam_structure_from_asset(mime_type=mime, filename=safe_filename, raw_bytes=raw)
            rendered_office_pdf = None
        else:
            art, rendered_office_pdf = extract_exam_structure_and_pdf_from_asset(
                mime_type=mime,
                filename=safe_filename,
                raw_bytes=raw,
            )
        drafts = [q for sec in art.sections for q in sec.questions]
        if max_questions_per_file and len(drafts) > max_questions_per_file:
            drafts = drafts[:max_questions_per_file]
        docx_has_ole = mime == DOCX_MIME and b"oleObject" in raw
        docx_needs_visual = mime == DOCX_MIME and (
            docx_has_ole
            or any(
                bool(q.figure_bboxes)
                or text_layer_artefacts(q.stem_md)
                or any(text_layer_artefacts(o) or _BLANK_OPTION_RE.match(o) for o in q.options_md)
                or q.item_type == "CLUSTER_TRUE_FALSE"
                for q in drafts
            )
        )
        render_pdf = raw if mime == PDF_MIME else rendered_office_pdf
        if drafts and docx_needs_visual and render_pdf is None:
            render_pdf = convert_office_bytes_to_pdf(raw, filename=safe_filename)
        pics = pictures_for(render_pdf, drafts) if render_pdf is not None else [(None, ())] * len(drafts)
        omml_readings: dict[tuple[str, int], dict[str, Any]] = {}
        if mime == DOCX_MIME and not docx_has_ole and drafts:
            try:
                docx_res = read_docx_formulas(raw)
                for key_pair, dr in (docx_res or {}).items():
                    omml_readings[key_pair] = {
                        "stem_latex": dr.stem_latex,
                        "options_latex": list(dr.options_latex),
                    }
            except Exception:
                omml_readings = {}
        return drafts, pics, omml_readings, docx_has_ole, render_pdf if mime == DOCX_MIME else None

    drafts, pics, omml_readings, docx_has_ole, pdf_fallback = await asyncio.to_thread(_extract_sync)

    # Companion (-DA-TN / _HDG) download & pairing outside any DB transaction.
    companion_map: dict[str, tuple[str | None, str | None]] = {}
    if unit.solution_companion is not None and drafts:
        try:
            comp_raw = await client.download(unit.solution_companion.id, max_bytes=MAX_THPT_FILE_BYTES)
            comp_mime = infer_mime_from_bytes(comp_raw, unit.solution_companion.name)
            if comp_mime in (PDF_MIME, DOCX_MIME):
                comp_name = f"{_slug(unit.solution_companion.name)}{'.pdf' if comp_mime == PDF_MIME else '.docx'}"
                companion_map = await asyncio.to_thread(
                    _attach_companion_solutions, drafts, comp_raw, comp_mime, comp_name
                )
        except PublicDriveError as exc:
            log.warning("companion download skipped (%s): %s", unit.solution_companion.id, exc)

    companion_is_mcq_key = bool(
        unit.solution_companion is not None and _MCQ_COMPANION_NAME_RE.search(unit.solution_companion.name)
    )
    raw_questions: list[RawQuestion] = []
    broken_count = 0
    for idx, (q, (image, figures)) in enumerate(zip(drafts, pics, strict=True), start=1):
        lbl = _norm_label(q.original_question_label, idx)
        comp_ans, comp_sol = companion_map.get(lbl, (None, None))
        if companion_is_mcq_key and q.item_type == "ESSAY":
            comp_ans, comp_sol = None, None
        raw_src_ans = q.paired_answer if q.paired_answer is not None else comp_ans
        source_ans = _is_compatible_source_answer(q.item_type, raw_src_ans)
        source_sol = q.solution_md or comp_sol
        # Also filter out multi-figure decorative cliparts immediately on non-visual stems.
        figures = _filter_inline_equation_figures(figures, q.figure_bboxes or (), q.stem_md, q.options_md)
        has_bad_text = (
            text_layer_artefacts(q.stem_md)
            or any(text_layer_artefacts(o) for o in q.options_md)
            or "[[FIG_" in q.stem_md
            or docx_has_ole
            or len(q.stem_md.strip()) < 25
        )
        if has_bad_text:
            broken_count += 1
        reading = omml_readings.get((getattr(q, "section_code", "") or "", q.question_no)) or omml_readings.get(
            ("", q.question_no)
        )
        raw_questions.append(
            RawQuestion(
                item_type=q.item_type,
                stem_text=q.stem_md,
                options=q.options_md,
                source_answer=source_ans,
                points=q.points,
                source_label=q.original_question_label,
                image_png=image,
                figure_pngs=figures,
                source_solution=source_sol,
                reading=reading,
                reading_provider="docx-omml" if reading else None,
                ole_equations=docx_has_ole,
            )
        )

    # Batch Vision reading when formulas need visual transcription & Gemini Vision is available.
    if solver.has_vision and raw_questions and (broken_count > 0 or mime == PDF_MIME):
        read_candidates: list[ReadItem] = []
        for idx, rq in enumerate(raw_questions):
            if (idx + 1) in done_indices or rq.reading is not None or rq.image_png is None:
                continue
            if (
                docx_has_ole
                or text_layer_artefacts(rq.stem_text)
                or any(text_layer_artefacts(o) or not o.strip() or _BLANK_OPTION_RE.match(o) for o in rq.options)
                or "[[FIG_" in rq.stem_text
                or (rq.item_type == "CLUSTER_TRUE_FALSE" and not any("$" in o for o in rq.options))
            ):
                read_candidates.append(
                    ReadItem(
                        index=idx,
                        item_type=rq.item_type,
                        stem_text=rq.stem_text,
                        option_count=len(rq.options),
                        image_png=rq.image_png,
                    )
                )
        if read_candidates:
            batches = [read_candidates[i : i + READ_BATCH] for i in range(0, len(read_candidates), READ_BATCH)]
            # Bounded by the number of Gemini keys (RPM quotas are per key), see `read_concurrency`.
            sem = asyncio.Semaphore(read_concurrency(solver.settings))

            async def _read_batch(b: list[ReadItem]) -> dict[int, tuple[dict[str, Any], str]]:
                async with sem:
                    return await solver.read_many(b)

            results = await asyncio.gather(*(_read_batch(b) for b in batches), return_exceptions=True)
            merged_readings: dict[int, tuple[dict[str, Any], str]] = {}
            for res in results:
                if isinstance(res, dict):
                    merged_readings.update(res)
            updated: list[RawQuestion] = []
            for idx, rq in enumerate(raw_questions):
                fig_bboxes = drafts[idx].figure_bboxes if idx < len(drafts) else ()
                if idx in merged_readings:
                    rd, prov = merged_readings[idx]
                    read_stem = rd.get("stem_latex") if isinstance(rd.get("stem_latex"), str) else ""
                    filtered_figs = (
                        _filter_inline_equation_figures(rq.figure_pngs, fig_bboxes, read_stem, rq.options)
                        if read_stem
                        else rq.figure_pngs
                    )
                    updated.append(
                        RawQuestion(
                            item_type=rq.item_type,
                            stem_text=rq.stem_text,
                            options=rq.options,
                            source_answer=rq.source_answer,
                            points=rq.points,
                            source_label=rq.source_label,
                            image_png=rq.image_png,
                            figure_pngs=filtered_figs,
                            source_solution=rq.source_solution,
                            reading=rd,
                            reading_provider=prov,
                            ole_equations=rq.ole_equations,
                        )
                    )
                else:
                    filtered_figs = _filter_inline_equation_figures(
                        rq.figure_pngs, fig_bboxes, rq.stem_text, rq.options
                    )
                    if filtered_figs != rq.figure_pngs:
                        updated.append(
                            RawQuestion(
                                item_type=rq.item_type,
                                stem_text=rq.stem_text,
                                options=rq.options,
                                source_answer=rq.source_answer,
                                points=rq.points,
                                source_label=rq.source_label,
                                image_png=rq.image_png,
                                figure_pngs=filtered_figs,
                                source_solution=rq.source_solution,
                                reading=rq.reading,
                                reading_provider=rq.reading_provider,
                                ole_equations=rq.ole_equations,
                            )
                        )
                    else:
                        updated.append(rq)
            raw_questions = updated

    # H2Edu's bank keeps no third-party marks in learner-facing text (the source stays in the provenance).
    raw_questions = [
        dataclasses.replace(
            rq, stem_text=scrub_third_party(rq.stem_text) or "", options=scrub_options(list(rq.options)),
            source_solution=scrub_third_party(rq.source_solution),
        )  # fmt: skip
        for rq in raw_questions
    ]
    scoped_hints, tax_id, curr_id = _resolve_target_ids(maps, target, filename=entry.name)
    should_solve_questions = bool(raw_questions) and (
        target.doc_role in ("QUESTIONS", "HYBRID", "ANSWER_KEY")
        or any(rq.options or rq.source_answer for rq in raw_questions)
    )
    pending_indices = (
        [i for i in range(len(raw_questions)) if (i + 1) not in done_indices]
        if should_solve_questions
        else []
    )
    want_theory_here = _wants_theory(
        doc_role=target.doc_role, doc_text=doc_text, total_extracted=len(raw_questions)
    )
    if (
        existing_dv is not None
        and not pending_indices
        and (not want_theory_here or existing_content is not None)
    ):
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            await _stamp_source_doc_completion(
                session,
                source_doc_id=existing_sd,
                metadata={
                    "thpt_complete": True,
                    "want_theory": want_theory_here,
                    "expected_questions": len(raw_questions),
                    "stored_questions": len(done_indices),
                    "unresolved_questions": 0,
                    "drive_file_id": entry.id,
                },
            )
        return ThptUnitOutcome(
            target.subject_key,
            entry.id,
            entry.name,
            target.taxonomy_code_path,
            target.difficulty_hint,
            "SKIPPED",
            "ALREADY_INGESTED",
            content_item_id=existing_content,
        )

    prepared_pairs: list[tuple[int, PreparedQuestion]] = []
    if pending_indices:
        # Resolve optional per-question `Dạng 1, 2, 3...` SKILL sub-topics under the lesson node.
        file_dang = extract_dang_spec(entry.name)
        q_dangs: list[tuple[str, str] | None] = [
            extract_dang_spec(getattr(d, "subtopic_title", None)) or file_dang for d in drafts
        ]
        skill_hints: dict[str, TaxonomyHint] = {}
        pending_dangs = [q_dangs[i] for i in pending_indices]
        valid_dangs = [ds for ds in pending_dangs if ds is not None]
        if valid_dangs and tax_id is not None:
            skill_hints = await _ensure_skill_hints(
                maps, parent_tax_id=tax_id, parent_curr_id=curr_id, dang_specs=valid_dangs
            )

        solved_pending = await _solve_by_dang(
            solver,
            [raw_questions[i] for i in pending_indices],
            pending_dangs,
            skill_hints,
            scoped_hints,
            difficulty_hint=target.difficulty_hint,
        )
        prepared_pairs = [(i + 1, pq) for i, pq in zip(pending_indices, solved_pending, strict=True)]

    untrusted_layer = mime == PDF_MIME and any(
        text_layer_artefacts(rq.stem_text) or any(text_layer_artefacts(o) for o in rq.options)
        for rq in raw_questions
    )
    return (
        raw,
        pdf_fallback,
        sha256,
        mime,
        prepared_pairs,
        doc_text,
        tax_id,
        curr_id,
        untrusted_layer,
        len(done_indices),
        len(raw_questions),
    )


async def _solve_by_dang(
    solver: AiSolver,
    raw_questions: Sequence[RawQuestion],
    q_dangs: Sequence[tuple[str, str] | None],
    skill_hints: Mapping[str, TaxonomyHint],
    scoped_hints: Sequence[TaxonomyHint],
    *,
    difficulty_hint: str | None,
) -> list[PreparedQuestion]:
    """Solve every question of a file at once under one concurrency limit, each with the hints of its own `Dạng`
    (the SKILL node only) or the file's scoped hints when it has none; results in the order of `raw_questions`."""
    def hints_for(idx: int) -> Sequence[TaxonomyHint]:
        ds = q_dangs[idx] if idx < len(q_dangs) else None
        key = ds[0] if ds and ds[0] in skill_hints else None
        return (skill_hints[key],) if key is not None else scoped_hints

    return await solve_each(
        solver,
        [(rq, hints_for(i)) for i, rq in enumerate(raw_questions)],
        concurrency=solve_concurrency(solver.settings),
        difficulty_hint=difficulty_hint,
        topic_lock=True,
    )


async def ingest_thpt_subject(
    *,
    subject_key: str,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    solver: AiSolver,
    max_units: int | None = None,
    max_new_units: int | None = None,
    max_questions_per_file: int | None = None,
    max_depth: int = 6,
    list_limit: int = 5000,
    dry_run: bool = False,
    rights_status: str = "PENDING_REVIEW",
    transport: Any = None,
    doc_roles: Sequence[str] | None = None,
    school_only: bool = False,
    stop_on_quota_exhaustion: bool = False,
    deadline_monotonic: float | None = None,
) -> ThptIngestReport:
    """Walk one THPT subject folder tree on public Drive, plan deduplicated pairs, and ingest as DRAFT."""
    if subject_key not in ALL_DRIVE_ROOTS:
        raise ValueError(f"Unknown subject_key {subject_key!r}; expected one of {tuple(ALL_DRIVE_ROOTS)}")
    spec: SubjectRootSpec = ALL_DRIVE_ROOTS[subject_key]
    client = PublicDriveClient(transport=transport)
    entries = await client.list_folder(
        spec.folder_id,
        folder_path=f"/{spec.key}",
        recursive=True,
        max_depth=max_depth,
        limit=list_limit,
    )
    units, skipped = plan_ingest_units(spec, entries)
    if doc_roles:
        allowed = frozenset(doc_roles)
        units = [u for u in units if u.target.doc_role in allowed]
    if school_only:  # exam banks: only the school / So / Bo papers (public-eligible); review sets are authored instead
        units = [u for u in units if u.target.exam is not None and u.target.exam.public_eligible]
    if max_units is not None:
        units = units[:max_units]

    if dry_run:
        return ThptIngestReport(
            subject_key=subject_key,
            listed_files=len(entries),
            planned_units=len(units),
            skipped_duplicates_or_assets=len(skipped),
            dry_run=True,
            outcomes=tuple(
                ThptUnitOutcome(
                    subject_key=subject_key,
                    drive_file_id=u.primary.id,
                    name=u.primary.name,
                    taxonomy_code_path=u.target.taxonomy_code_path,
                    difficulty_hint=u.target.difficulty_hint,
                    status="DRY_RUN",
                    reason=(
                        f"{u.target.doc_role} | {u.target.exam.source_class} | {u.target.exam.title}"
                        if u.target.exam is not None
                        else u.target.doc_role
                    ),
                    companion_file_id=u.solution_companion.id if u.solution_companion else None,
                )
                for u in units
            ),
        )

    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        _conn_id, source_id, _source_rights = await ensure_public_drive_connection(session, tenant_id=tenant_id)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as sys_session:
        maps = await _load_scope_maps(sys_session, [spec.curriculum_version_code])
    complete_file_ids, theory_file_ids, existing_slugs = await _load_drive_completion_state(tenant_id)

    outcomes: list[ThptUnitOutcome] = []
    new_units_processed = 0
    consecutive_all_failed = 0
    stopped_reason: str | None = None
    for unit in units:
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            stopped_reason = "TIME_BUDGET"
            break
        prep = await _prepare_unit(
            unit,
            client=client,
            solver=solver,
            maps=maps,
            tenant_id=tenant_id,
            max_questions_per_file=max_questions_per_file,
            complete_file_ids=complete_file_ids,
            theory_file_ids=theory_file_ids,
            existing_slugs=existing_slugs,
        )
        if isinstance(prep, ThptUnitOutcome):
            outcomes.append(prep)
            if prep.reason != "ALREADY_INGESTED":
                new_units_processed += 1
                if max_new_units is not None and new_units_processed >= max_new_units:
                    stopped_reason = "MAX_NEW_UNITS"
                    break
            continue

        (
            raw,
            pdf_fallback,
            _sha256,
            mime,
            prepared_pairs,
            doc_text,
            tax_id,
            curr_id,
            untrusted_layer,
            already_done_count,
            total_extracted,
        ) = prep
        entry = unit.primary
        target = unit.target
        ext = ".pdf" if mime == PDF_MIME else ".docx"
        slug = f"gdrive-{_slug(entry.name)}-{entry.id[:8].lower()}"
        exam = target.exam
        doc_title = (exam.title if exam is not None else entry.name)[:255]
        want_theory = exam is None and _wants_theory(
            doc_role=target.doc_role, doc_text=doc_text, total_extracted=total_extracted
        )

        created_q = 0
        dup_q = 0
        unresolved_q = 0
        content_item_id: uuid.UUID | None = None
        theory_text = (
            await extract_study_guide_text_for_ai(
                raw,
                mime,
                filename=entry.name,
                doc_text=doc_text,
                solver=solver,
                rendered_pdf=pdf_fallback,
            )
            if want_theory
            else doc_text
        )
        theory_items = (
            await _plan_theory_items(
                maps, entry_name=entry.name, doc_text=theory_text, slug=slug, tax_id=tax_id, curr_id=curr_id
            )
            if want_theory and theory_text.strip()
            else []
        )

        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            try:
                registered = await submit_import(
                    session,
                    tenant_id=tenant_id,
                    raw_stream=raw,
                    filename=f"{_slug(entry.name)}{ext}",
                    job_type="DRIVE_SYNC",
                    source_id=source_id,
                    external_id=f"gdrive:{entry.id}",
                    title=doc_title,
                )
                dv_id = registered.document_version.id
            except IngestionValidationError as exc:
                if mime == DOCX_MIME and "too many entries" in str(exc).lower() and pdf_fallback:
                    try:
                        registered = await submit_import(
                            session,
                            tenant_id=tenant_id,
                            raw_stream=pdf_fallback,
                            filename=f"{_slug(entry.name)}.pdf",
                            job_type="DRIVE_SYNC",
                            source_id=source_id,
                            external_id=f"gdrive:{entry.id}",
                            title=doc_title,
                        )
                        dv_id = registered.document_version.id
                    except IngestionValidationError as exc2:
                        outcomes.append(
                            ThptUnitOutcome(
                                subject_key,
                                entry.id,
                                entry.name,
                                target.taxonomy_code_path,
                                target.difficulty_hint,
                                "SKIPPED",
                                f"INVALID_FILE:{exc2}"[:160],
                            )
                        )
                        continue
                else:
                    outcomes.append(
                        ThptUnitOutcome(
                            subject_key,
                            entry.id,
                            entry.name,
                            target.taxonomy_code_path,
                            target.difficulty_hint,
                            "SKIPPED",
                            f"INVALID_FILE:{exc}"[:160],
                        )
                    )
                    continue

            source_ref = {
                "drive_file_id": entry.id,
                "document_version_id": str(dv_id),
                "folder_path": entry.folder_path,
            }
            for item in theory_items:
                existing_slug = (
                    await session.execute(
                        text("SELECT id FROM content_items WHERE tenant_id = :t AND slug = :s LIMIT 1"),
                        {"t": tenant_id, "s": item.slug},
                    )
                ).scalar_one_or_none()
                if existing_slug is not None:
                    content_item_id = content_item_id or existing_slug
                    continue
                content_type = item.content_type or (
                    "LESSON"
                    if (target.curriculum_node_code and ".b" in target.curriculum_node_code)
                    else "DOCUMENT"
                )
                body_text = "\n\n".join(b.text for b in item.blocks) or doc_text
                content, _ver = await create_content_item(
                    session,
                    tenant_id=tenant_id,
                    created_by=created_by,
                    content_type=content_type,
                    slug=item.slug,
                    curriculum_node_id=curr_id,
                    primary_taxonomy_node_id=item.taxonomy_node_id,
                    title=item.title,
                    summary_md=(body_text[:480] + "…") if len(body_text) > 480 else body_text,
                    blocks=block_drafts(item.blocks, fallback_text=doc_text or entry.name, source=source_ref),
                    rights_status=rights_status,
                )
                content_item_id = content_item_id or content.id

            for n, pq in prepared_pairs:
                res = await store_prepared(
                    session,
                    prepared=pq,
                    tenant_id=tenant_id,
                    created_by=created_by,
                    stable_code=f"GDRIVE-{entry.id[:12]}-Q{n:03d}",
                    rights_status=rights_status,
                    curriculum_node_id=curr_id,
                    curriculum_by_taxonomy=maps.curriculum_by_taxonomy,
                    untrusted_text_layer=untrusted_layer,
                    provenance={
                        "drive_file_id": entry.id,
                        "companion_file_id": unit.solution_companion.id if unit.solution_companion else None,
                        "document_version_id": str(dv_id),
                        "folder_path": entry.folder_path,
                        "taxonomy_code_path": target.taxonomy_code_path,
                        "label": pq.raw.source_label,
                        **(
                            {"exam_title": exam.title, "exam_slug": exam.slug, "exam_question_no": n,
                             "source_class": exam.source_class}  # fmt: skip
                            if exam is not None
                            else {}
                        ),
                    },
                )
                if res.ingested is None:
                    unresolved_q += 1
                elif res.ingested.created:
                    created_q += 1
                else:
                    dup_q += 1

            is_file_complete = unresolved_q == 0 and (not want_theory or content_item_id is not None)
            await _stamp_source_doc_completion(
                session,
                source_doc_id=registered.document_version.source_document_id,
                metadata={
                    "thpt_complete": is_file_complete,
                    "want_theory": want_theory,
                    "expected_questions": total_extracted,
                    "stored_questions": already_done_count + created_q + dup_q,
                    "unresolved_questions": unresolved_q,
                    "drive_file_id": entry.id,
                    **(
                        {"exam": exam.as_metadata(), "subject_key": subject_key, "source_filename": entry.name}
                        if exam is not None
                        else {}
                    ),
                },
            )

        outcomes.append(
            ThptUnitOutcome(
                subject_key=subject_key,
                drive_file_id=entry.id,
                name=entry.name,
                taxonomy_code_path=target.taxonomy_code_path,
                difficulty_hint=target.difficulty_hint,
                status="INGESTED",
                companion_file_id=unit.solution_companion.id if unit.solution_companion else None,
                created_questions=created_q,
                duplicate_questions=dup_q,
                unresolved_questions=unresolved_q,
                content_item_id=content_item_id,
            )
        )
        new_units_processed += 1
        quota_429_q = sum(
            1
            for _, pq in prepared_pairs
            if "429" in str(pq.skipped_reason or "")
            or "429" in str(getattr(pq.solve, "unresolved_reason", None) or "")
        )
        ai_ok_q = sum(
            1
            for _, pq in prepared_pairs
            if pq.solve is not None and pq.solve.answer_schema is not None and pq.solve.answer_source == "AI"
        )
        all_failed_unit = len(prepared_pairs) >= 4 and created_q == 0 and dup_q == 0 and unresolved_q >= 4
        quota_stalled_unit = quota_429_q >= 3 and ai_ok_q == 0
        if all_failed_unit or quota_stalled_unit:
            consecutive_all_failed += 1
        else:
            consecutive_all_failed = 0
        if stop_on_quota_exhaustion and consecutive_all_failed >= 2:
            stopped_reason = "QUOTA_EXHAUSTED"
            break
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            stopped_reason = "TIME_BUDGET"
            break
        if max_new_units is not None and new_units_processed >= max_new_units:
            stopped_reason = "MAX_NEW_UNITS"
            break

    return ThptIngestReport(
        subject_key=subject_key,
        listed_files=len(entries),
        planned_units=len(units),
        skipped_duplicates_or_assets=len(skipped),
        dry_run=False,
        outcomes=tuple(outcomes),
        stopped_reason=stopped_reason,
    )
