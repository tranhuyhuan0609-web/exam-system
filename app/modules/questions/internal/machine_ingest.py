"""C01 intake of questions found by a machine (A02 crawler, A03 Drive sync, a teacher's PDF in C04).

One path for all of them: the raw question (type, stem, option texts, the key the source printed, if any) is solved
by `app.infrastructure.ai_solver` (answer, worked solution, difficulty, topic), and stored through `ingest_question`
(a DRAFT, deduplicated on the content hash). A question the solver could not give an answer to is not stored: the
reason is returned, so the caller reports it instead of storing a question without a key.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.third_party_scrub import strip_fake_image_links
from app.infrastructure.ai_solver import (
    AiSolver,
    SolveRequest,
    SolveResult,
    TaxonomyHint,
    answer_schema_for,
    clean_transcription,
    digits_agree,
    keyword_topic,
    looks_mathematical,
    solve_concurrency,
    text_is_clean,
    text_layer_artefacts,
)
from app.modules.questions.internal.figures import media_for, store_figure_assets
from app.modules.questions.internal.gate_rules import (
    DRAW_RE,
    has_figure_only_options,
    is_cluster_essay_subparts,
    is_computation,
    is_pure_drawing_task,
)
from app.modules.questions.internal.service import (
    IngestedQuestion,
    OptionInput,
    QuestionConflictError,
    QuestionRecord,
    QuestionValidationFailedError,
    QuestionVersionRecord,
    _answer,
    create_next_version,
    ingest_question,
)
from app.modules.taxonomy.public import list_taxonomy_hints

MACHINE_ITEM_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"})
_CHOICE_KEYS = "ABCDEFGH"


@dataclass(frozen=True, slots=True)
class RawQuestion:
    item_type: str
    stem_text: str
    options: Sequence[str] = ()
    source_answer: Any = None
    points: float = 1.0
    source_label: str | None = None  # "Câu 3", a URL fragment: only for reports
    image_png: bytes | None = None  # the question as printed (page region): the solver reads it as well as the text
    figure_pngs: tuple[bytes, ...] = ()  # its figures, cut from the file: stored with the question and shown with it
    source_solution: str | None = None  # the worked solution the source printed (a site's "Lời giải"), if any
    # a reading made beforehand (`AiSolver.read_many`, or the formulas of a Word file): see `SolveRequest.reading`
    reading: Mapping[str, Any] | None = None
    reading_provider: str | None = None
    ole_equations: bool = False  # DOCX has embedded MathType/OLE objects whose digits never exist in XML text layer


@dataclass(frozen=True, slots=True)
class MachineIngestOutcome:
    raw: RawQuestion
    solve: SolveResult | None
    ingested: IngestedQuestion | None
    skipped_reason: str | None

    @property
    def stored(self) -> bool:
        return self.ingested is not None


def keyed_options(item_type: str, options: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """A..H for a SINGLE_CHOICE, a..d for a CLUSTER_TRUE_FALSE, nothing for the other types."""
    texts = [str(o).strip() for o in options if str(o).strip()]
    if item_type == "SINGLE_CHOICE":
        return tuple(zip(_CHOICE_KEYS, texts[: len(_CHOICE_KEYS)], strict=False))
    if item_type == "CLUSTER_TRUE_FALSE":
        return tuple(zip("abcd", texts[:4], strict=False))
    return ()


async def load_taxonomy_hints(session: AsyncSession, *, root_path: str | None = None) -> tuple[TaxonomyHint, ...]:
    """The topics visible to the tenant, in the shape the solver takes."""
    return tuple(
        TaxonomyHint(id=h.id, code=h.code, name=h.name, aliases=h.aliases, code_path=h.code_path)
        for h in await list_taxonomy_hints(session, root_path=root_path, limit=2000)
    )


def _asset_id_of(provenance: dict[str, Any] | None) -> uuid.UUID | None:
    """`provenance["source_asset_id"]` (the file the question was read from), when it is a valid UUID."""
    try:
        return uuid.UUID(str((provenance or {}).get("source_asset_id")))
    except ValueError:
        return None


def default_numeric_checker() -> Any:
    """`quality.public.verify_numeric_answer` (the SymPy sandbox), imported late: quality imports this module."""
    from app.modules.quality.public import verify_numeric_answer

    return verify_numeric_answer


@dataclass(frozen=True, slots=True)
class PreparedQuestion:
    """A raw question after the solver (no database touched): ready to store, or the reason it cannot be."""

    raw: RawQuestion
    item_type: str
    options: tuple[tuple[str, str], ...]
    solve: SolveResult | None
    skipped_reason: str | None


DEFAULT_SOLVE_CONCURRENCY = 4


_EMBEDDED_MCQ_RESCUE_RE = re.compile(
    r"(?:^|\n)\s*([A-D])\.\s+(.+?)(?=(?:\n\s*[A-D]\.\s+|\Z))",
    re.S,
)
_MATCHING_CUE_RE = re.compile(r"(?:\bCỘT\s+[AB]\b|\bHãy\s+nối\b)", re.IGNORECASE)
_TRIG_EQ_CUE_RE = re.compile(r"(?:\\sin|\\cos|\\tan|\\cot|\bsin\b|\bcos\b|\btan\b|\bcot\b)", re.IGNORECASE)
_SEQUENCE_CUE_RE = re.compile(r"(?:dãy\s+số|u_n|cấp\s+số|giới\s+hạn|số\s+hạng\s+tổng\s+quát)", re.IGNORECASE)
_EXTREMA_CUE_RE = re.compile(r"(?:cực\s+trị|cực\s+đại|cực\s+tiểu)", re.IGNORECASE)
_MONOTONIC_CUE_RE = re.compile(r"(?:đồng\s+biến|nghịch\s+biến|đơn\s+điệu)", re.IGNORECASE)
_QUANTIFIER_CUE_RE = re.compile(r"(?:\\forall|\\exists|\bvới\s+mọi\b|\btồn\s+tại\b)", re.IGNORECASE)


_TRAILING_HOW_MANY_Q_RE = re.compile(
    r"(?:[.?!\"”’\)]\s+|\n)"
    r"((?:Hỏi\s+)?[Cc]ó\s+bao\s+nhiêu\s+[^.?!]*(?:\?|$)|"
    r"Hỏi\s+[^.?!]*(?:\?|$))$",
)
_SOURCE_TAG_ONLY_RE = re.compile(r"^\s*\([^)]{2,25}\)\s*$")


def _rescue_raw_question_shape(raw: RawQuestion) -> RawQuestion:
    """Promote misparsed ESSAY MCQs or CLUSTER_TRUE_FALSE counting questions before solving."""
    kind = raw.item_type.upper()
    if kind == "CLUSTER_TRUE_FALSE" and len(raw.options) == 4:
        last_opt = str(raw.options[3])
        tq_m = _TRAILING_HOW_MANY_Q_RE.search(last_opt)
        if tq_m and "bao nhiêu" in tq_m.group(1).lower():
            trailing_q = tq_m.group(1).strip()
            split_idx = tq_m.start()
            cleaned_d = last_opt[:split_idx].rstrip()
            if split_idx < len(last_opt) and last_opt[split_idx] in '.?!"”’)':
                cleaned_d += last_opt[split_idx]
            cleaned_d = cleaned_d.strip()
            stmts = [str(o).strip() for o in raw.options[:3]] + [cleaned_d]
            stem_lines = [ln for ln in raw.stem_text.splitlines() if ln.strip()]
            existing_body = "\n".join(stem_lines)
            parts = [existing_body]
            for label, st_txt in zip("abcd", stmts, strict=True):
                if not re.search(rf"(?:^|\n)\s*{label}\)", existing_body):
                    parts.append(f"{label}) {st_txt}")
            parts.append(trailing_q)
            return replace(raw, item_type="SHORT_NUMERIC", stem_text="\n".join(p for p in parts if p), options=())
    if kind != "ESSAY" or raw.options or raw.points >= 1.5:
        return raw
    stem_norm = raw.stem_text.strip()
    if not stem_norm or _MATCHING_CUE_RE.search(stem_norm):
        return raw
    flat_lines: list[str] = []
    for raw_ln in stem_norm.splitlines():
        ln = raw_ln.strip()
        if ln.startswith("|") and ln.endswith("|"):
            cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
            if not cells or all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            flat_lines.append(" ".join(cells))
        else:
            flat_lines.append(ln)
    normalized = "\n".join(flat_lines)
    matches = list(_EMBEDDED_MCQ_RESCUE_RE.finditer(normalized))
    if len(matches) < 3:
        return raw
    found: dict[str, str] = {}
    for m in matches:
        key = m.group(1)
        if key not in found:
            found[key] = re.sub(r"\s+", " ", m.group(2)).strip()
    if len(found) < 3 or "A" not in found:
        return raw
    prompt = normalized[: matches[0].start()].strip()
    if len(prompt) < 8:
        return raw
    rescued_opts = tuple(found.get(k, "…") for k in "ABCD")
    return replace(raw, item_type="SINGLE_CHOICE", stem_text=prompt, options=rescued_opts)


def _refine_taxonomy_choice(
    stem_text: str,
    options: Sequence[tuple[str, str]],
    chosen_id: uuid.UUID | None,
    taxonomy_hints: Sequence[TaxonomyHint],
) -> tuple[uuid.UUID | None, str | None]:
    """Keep question topic aligned to actual curriculum concepts inside the available taxonomy hints."""
    if not taxonomy_hints or chosen_id is None:
        return chosen_id, None
    by_id = {h.id: h for h in taxonomy_hints}
    by_path = {(h.code_path or h.code): h for h in taxonomy_hints}
    cur = by_id.get(chosen_id)
    if cur is None:
        return chosen_id, None
    cur_path = cur.code_path or cur.code
    combined = stem_text + " " + " ".join(t for _, t in options)

    # 1. Trigonometry equations never belong inside sequences (`toan_11.c2.b5`)
    if ".toan_11.c2" in cur_path and _TRIG_EQ_CUE_RE.search(combined) and not _SEQUENCE_CUE_RE.search(combined):
        for p, hint in by_path.items():
            if p.endswith(".toan_11.c1.b4"):
                return hint.id, "REFINED_TRIG"

    # 2. Math 12 Chapter 1: separate Monotonicity (`c1.b1`) from Extrema (`c1.b2`)
    if ".toan_12.c1." in cur_path:
        has_extrema = bool(_EXTREMA_CUE_RE.search(combined))
        has_mono = bool(_MONOTONIC_CUE_RE.search(combined))
        if has_extrema and not has_mono and ".c1.b2" not in cur_path:
            b2 = next((h for p, h in by_path.items() if p.endswith(".toan_12.c1.b2")), None)
            if b2 is not None:
                return b2.id, "REFINED_B2"
        if has_mono and not has_extrema and (".c1.b2" in cur_path or "cực trị" in cur.name.lower()):
            b1 = next((h for p, h in by_path.items() if p.endswith(".toan_12.c1.b1")), None)
            if b1 is not None:
                return b1.id, "REFINED_B1"

    # 3. Chapter-level hint (`k12.<subj>.<grade>.cN` with <=4 segments): refine to matching child Lesson if any.
    source_override: str | None = None
    if cur_path.count(".") <= 3:
        descendants = [
            h
            for h in taxonomy_hints
            if (h.code_path or h.code).startswith(f"{cur_path}.") and (h.code_path or h.code).count(".") >= 4
        ]
        if descendants:
            best = keyword_topic(combined, descendants)
            if best is not None:
                cur = best
                cur_path = cur.code_path or cur.code
                chosen_id, source_override = cur.id, "REFINED_LESSON"

    # 4. Lesson-level hint (`count(".") == 4`): refine down to matching child Dạng (`SKILL`) node when present.
    if cur_path.startswith("k12.math.toan_10.c1.b1") and _QUANTIFIER_CUE_RE.search(combined):
        quant_node = by_path.get("k12.math.toan_10.c1.b1.d4")
        if quant_node is not None and quant_node.id != chosen_id:
            return quant_node.id, "REFINED_DANG"
    if cur_path.count(".") == 4:
        mono_only = bool(_MONOTONIC_CUE_RE.search(combined) and not _EXTREMA_CUE_RE.search(combined))
        child_skills = [
            h
            for h in taxonomy_hints
            if (h.code_path or h.code).startswith(f"{cur_path}.")
            and (h.code_path or h.code).count(".") >= 5
            and not (mono_only and "cực trị" in h.name.lower())
        ]
        if child_skills:
            best_skill = keyword_topic(combined, child_skills) or child_skills[0]
            return best_skill.id, "REFINED_DANG"
    return chosen_id, source_override


# the stem points at a picture: when none was cut out of the file, the model must see the printed question instead
_FIGURE_CUE_RE = re.compile(
    r"hình\s+(?:vẽ|bên|dưới|sau)|đồ\s+thị|bảng\s+(?:biến\s+thiên|xét\s+dấu)|sơ\s+đồ|như\s+hình",
    re.IGNORECASE,
)


def _needs_figure_check(raw: RawQuestion) -> bool:
    return not raw.figure_pngs and bool(_FIGURE_CUE_RE.search(raw.stem_text or ""))


def solve_images(raw: RawQuestion, options: Sequence[tuple[str, str]]) -> list[bytes]:
    """The pictures sent with the solve. The question's own picture (`image_png`) is sent only when its text cannot be
    trusted (font debris, a formula outside `$...$`, a Word file of MathType objects) or it refers to a figure that was
    not cut out; otherwise its text says it all and only the figures go along."""
    figures = [img for img in raw.figure_pngs if img]
    if not raw.image_png:
        return figures
    # A reading made beforehand does not settle it: the solve prompt carries the text layer, so a solve without the
    # picture would work from that text.
    text_ok = not raw.ole_equations and all(text_is_clean(t) for t in (raw.stem_text, *(o for _, o in options)))
    if text_ok and not _needs_figure_check(raw):
        return figures
    return [raw.image_png, *figures]


async def solve_raw(
    solver: AiSolver,
    raw: RawQuestion,
    taxonomy_hints: Sequence[TaxonomyHint],
    *,
    difficulty_hint: str | None = None,
    topic_lock: bool = False,
) -> PreparedQuestion:
    """Validate the shape of a raw question and solve it. Pure of the database: call it outside any transaction."""
    raw = _rescue_raw_question_shape(raw)
    item_type = raw.item_type.upper()
    options = keyed_options(item_type, raw.options)
    stem = raw.stem_text.strip()
    reason: str | None = None
    if item_type not in MACHINE_ITEM_TYPES:
        reason = f"UNSUPPORTED_ITEM_TYPE:{item_type}"
    elif not stem or _SOURCE_TAG_ONLY_RE.fullmatch(stem):
        reason = "EMPTY_STEM"
    elif item_type == "SINGLE_CHOICE" and len(options) < 2:
        reason = "SINGLE_CHOICE_NEEDS_TWO_OPTIONS"
    elif item_type == "CLUSTER_TRUE_FALSE" and len(options) != 4:
        reason = "CLUSTER_TRUE_FALSE_NEEDS_FOUR_STATEMENTS"
    if reason is not None:
        return PreparedQuestion(raw, item_type, options, None, reason)
    result = await solver.solve(
        SolveRequest(
            stem_text=stem,
            item_type=item_type,
            options=options,
            existing_answer=raw.source_answer,
            taxonomy_nodes=taxonomy_hints,
            max_points=raw.points,
            images=solve_images(raw, options),
            source_solution=raw.source_solution,
            reading=raw.reading,
            reading_provider=raw.reading_provider,
            difficulty_hint=difficulty_hint,
            topic_lock=topic_lock,
            needs_independent_solve=item_type in ("SINGLE_CHOICE", "SHORT_NUMERIC") and is_computation(stem),
            ole_equations=raw.ole_equations,
        )
    )
    refined_id, refined_src = _refine_taxonomy_choice(stem, options, result.taxonomy_node_id, taxonomy_hints)
    if refined_id != result.taxonomy_node_id and refined_src is not None:
        result = replace(result, taxonomy_node_id=refined_id, topic_source=refined_src)
    return PreparedQuestion(
        raw, item_type, options, result, result.unresolved_reason if result.answer_schema is None else None
    )


def _default_concurrency(solver: AiSolver) -> int:
    settings = getattr(solver, "settings", None)
    return solve_concurrency(settings) if settings is not None else DEFAULT_SOLVE_CONCURRENCY


async def solve_each(
    solver: AiSolver,
    items: Sequence[tuple[RawQuestion, Sequence[TaxonomyHint]]],
    *,
    concurrency: int | None = None,
    difficulty_hint: str | None = None,
    topic_lock: bool = False,
) -> list[PreparedQuestion]:
    """`solve_raw` over many questions, each with its own taxonomy hints, at most `concurrency` at a time (default
    `solve_concurrency(solver.settings)`), results in the order of `items`. Outside any transaction. The calls share
    the solver's connection pool."""
    gate = asyncio.Semaphore(max(1, concurrency if concurrency is not None else _default_concurrency(solver)))

    async def one(raw: RawQuestion, hints: Sequence[TaxonomyHint]) -> PreparedQuestion:
        async with gate:
            return await solve_raw(solver, raw, hints, difficulty_hint=difficulty_hint, topic_lock=topic_lock)

    session = getattr(solver, "session", None)
    if session is None:  # a stand-in solver of a test
        return list(await asyncio.gather(*(one(r, h) for r, h in items)))
    async with session():
        return list(await asyncio.gather(*(one(r, h) for r, h in items)))


async def solve_many(
    solver: AiSolver,
    raws: Sequence[RawQuestion],
    taxonomy_hints: Sequence[TaxonomyHint],
    *,
    concurrency: int | None = None,
    difficulty_hint: str | None = None,
    topic_lock: bool = False,
) -> list[PreparedQuestion]:
    """`solve_each` with the same taxonomy hints for every question."""
    return await solve_each(
        solver, [(r, taxonomy_hints) for r in raws],
        concurrency=concurrency, difficulty_hint=difficulty_hint, topic_lock=topic_lock,
    )  # fmt: skip


_BLANK_OPTION_RE = re.compile(
    r"^(?:[\s.,;…_\\\-/()]+|\(\s*(?:\.{2,}|…)\s*\)|(?:và|hoặc|[a-h]\)|[\s.,;…_\\\-])+)$",
    re.IGNORECASE,
)
_VARIATION_TABLE_ARROW_RE = re.compile(r"(?:\\to|\\rightarrow|\\searrow|\\nearrow|->)")
_BBT_CUE_RE = re.compile(r"(?:-\\infty|\+\\infty|f'\s*\(x\)|\\searrow|\\nearrow)")


def _strip_garbled_variation_table(stem: str) -> str:
    """Remove redundant Markdown BBT/BXD tables (garbled `&` or duplicated pipes) when a cropped figure exists."""
    lines = stem.splitlines()
    out: list[str] = []
    block: list[str] = []

    def _flush() -> None:
        if not block:
            return
        joined = "\n".join(block)
        has_amp = any(" & " in ln or "\t&" in ln or "& " in ln for ln in block)
        has_arrow = any(_VARIATION_TABLE_ARROW_RE.search(ln) for ln in block)
        is_bbt_pipe = len(block) >= 3 and _BBT_CUE_RE.search(joined) is not None and (
            "$x$" in joined or "x |" in joined or "| x " in joined
        )
        if not ((has_amp and (has_arrow or len(block) >= 3)) or is_bbt_pipe):
            out.extend(block)
        block.clear()

    for ln in lines:
        if ln.strip().startswith("|"):
            block.append(ln)
        else:
            _flush()
            out.append(ln)
    _flush()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def unreadable_text_layer(
    stem: str, options: Sequence[str], result: SolveResult, *, untrusted: bool = False
) -> str | None:
    """`TEXT_UNREADABLE` / `OPTIONS_UNREADABLE` when the text layer cannot be stored and the model did not read the
    page for it, else None. A question without any formula is fine as text, whatever the file."""

    def needs_reading(text: str) -> bool:
        return text_layer_artefacts(text) or (untrusted and looks_mathematical(text))

    if needs_reading(stem) and not result.stem_latex:
        return "TEXT_UNREADABLE"
    if (
        any(needs_reading(o) or not o.strip() or _BLANK_OPTION_RE.match(o) for o in options)
        and len(result.options_latex) != len(options)
    ):
        return "OPTIONS_UNREADABLE"
    return None


async def store_prepared(
    session: AsyncSession,
    *,
    prepared: PreparedQuestion,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    stable_code: str,
    rights_status: str = "PENDING_REVIEW",
    exam_framework_tags: Sequence[str] = ("SGK_KNTT",),
    provenance: dict[str, Any] | None = None,
    untrusted_text_layer: bool = False,
    curriculum_node_id: uuid.UUID | None = None,
    curriculum_by_taxonomy: Mapping[uuid.UUID, uuid.UUID] | None = None,
) -> MachineIngestOutcome:
    """Store a solved question as a DRAFT of the tenant's bank (or find the identical one): the short DB step.

    Fail-closed on a broken text layer: a question whose text shows the marks of a formula that fell apart, or that
    holds a formula in a file the caller found broken (`untrusted_text_layer`), is stored only with the model's
    reading of the page; without it the outcome is `TEXT_UNREADABLE` / `OPTIONS_UNREADABLE` and nothing is stored."""
    result = prepared.solve
    if prepared.skipped_reason is not None or result is None or result.answer_schema is None:
        return MachineIngestOutcome(prepared.raw, result, None, prepared.skipped_reason or "NO_ANSWER")
    source_stem = prepared.raw.stem_text.strip()
    source_options = [t for _, t in prepared.options]
    if unreadable := unreadable_text_layer(source_stem, source_options, result, untrusted=untrusted_text_layer):
        return MachineIngestOutcome(prepared.raw, result, None, unreadable)
    # What is stored is the model's reading of the printed question when it is complete (formulas as LaTeX), else the
    # text layer; the identity (dedup hash) stays that of the text layer, so the same file read again is the same
    # question.
    # no `[[FIG_..]]` tags and no made-up `![](https://…)` links: figures are media
    stem = strip_fake_image_links(result.stem_latex) or clean_transcription(source_stem)
    option_texts = (
        [strip_fake_image_links(t) or "" for t in result.options_latex]
        if len(result.options_latex) == len(source_options)
        else [clean_transcription(t) for t in source_options]
    )
    options = tuple(OptionInput(key=k, text=t) for (k, _), t in zip(prepared.options, option_texts, strict=True))
    # post-check of the model's reading: the digits of the text layer survive a broken layout, so a reading that
    # gains or loses a digit is kept but sent to a human (needs_review), never trusted silently
    misread: list[str] = []
    # In DOCX files carrying MathType OLE objects (`ole_equations=True`), formulas without plain-text digits
    # emit zero digits (or placeholders) in XML text; Vision reading real numbers there is recovery, not drift.
    ole_stem_no_digits = prepared.raw.ole_equations and not re.search(
        r"\d", re.sub(r"\[\[FIG_[^\]]*\]\]", " ", source_stem)
    )
    has_figures = bool(prepared.raw.figure_pngs)
    stacked_tail_re = re.compile(r"(?:\n|\s)\d{1,2}(?:[ \t]+\d{1,2}){2,}[ \t]*$")
    clean_src_for_digits = re.sub(
        r"(?:\n*\s*(?:\d+\s*\.\s*)?Câu\s+trắc\s+nghiệm\s+(?:trả\s+lời\s+ngắn|đúng\s+sai|nhiều\s+phương\s+án)[\s\S]*$)",
        "",
        _strip_garbled_variation_table(source_stem) if has_figures else source_stem,
        flags=re.IGNORECASE,
    )
    # Only consider trailing standalone number/option-fragment lines as leaked fraction tails when NOT a
    # statistics/sequence data prompt (where the final line IS the dataset itself, e.g. "3 4 6 7 8 9 10 12").
    _STATS_OR_DATA_PROMPT_RE = re.compile(
        r"(?:mẫu\s+số\s+liệu|tứ\s+phân\s+vị|trung\s+(?:bình|vị)|dãy\s+số|số\s+liệu|bảng\s+(?:sau|thống\s+kê)|điểm\s+(?:thi|số))",
        re.IGNORECASE,
    )
    is_data_list_prompt = bool(_STATS_OR_DATA_PROMPT_RE.search(clean_src_for_digits))
    clean_src_trimmed = clean_src_for_digits
    if source_options and not is_data_list_prompt:
        # Strip trailing leaked fraction numerators ("\n1", "\n25") or first-row option formulas ("\nx = 3+4t...")
        clean_src_trimmed = re.sub(
            r"(?:\r?\n)\s*(?:\d{1,2}(?:[ \t]+\d{1,2}){2,}|\d{1,3}|(?:[xy]\s*=|[a-zA-Z]\s*[<>≤≥])\s*[^\n]*)\s*$",
            "",
            clean_src_trimmed,
        ).strip()
    skip_bbt_digits = bool(
        has_figures and re.search(r"bảng\s+(?:biến\s+thiên|xét\s+dấu)", stem, re.IGNORECASE)
    )
    tf_moved_from_stem = bool(
        prepared.item_type == "CLUSTER_TRUE_FALSE"
        and not source_options
        and result.options_latex
    )
    stem_target_for_digits = (
        f"{result.stem_latex} {' '.join(result.options_latex)}"
        if result.stem_latex and tf_moved_from_stem
        else (result.stem_latex or "")
    )
    ole_or_fig_missing_math = (
        prepared.raw.ole_equations
        or (has_figures and bool(re.search(r"\[\[FIG_[^\]]*\]\]", source_stem)))
    )
    stem_digits_ok = (
        digits_agree(clean_src_for_digits, stem_target_for_digits)
        or (clean_src_trimmed != clean_src_for_digits and digits_agree(clean_src_trimmed, stem_target_for_digits))
    )
    if (
        result.stem_latex
        and not ole_stem_no_digits
        and not skip_bbt_digits
        and not stem_digits_ok
        and not (
            ole_or_fig_missing_math
            and len(re.findall(r"\d", stem_target_for_digits)) >= len(re.findall(r"\d", clean_src_for_digits))
        )
    ):
        misread.append("TRANSCRIPTION_DIGITS_DIFFER:STEM")
    src_opts_have_stacked_digits = bool(
        source_options
        and (
            clean_src_trimmed != clean_src_for_digits
            or any(
                stacked_tail_re.search(o) or _BLANK_OPTION_RE.match(o) or "\n" in o
                for o in source_options
            )
        )
    )
    combined_opts_match = bool(
        len(result.options_latex) == len(source_options)
        and digits_agree(
            re.sub(r"\[\[FIG_[^\]]*\]\]", " ", " ".join(source_options)),
            " ".join(result.options_latex),
        )
    )
    combined_opts_fraction_recovery = bool(
        len(result.options_latex) == len(source_options)
        and (
            untrusted_text_layer
            or src_opts_have_stacked_digits
            or (result.answer_source == "EXISTING" and not result.answer_conflict and bool(result.key_votes))
        )
        and any(_BLANK_OPTION_RE.match(o) or text_layer_artefacts(o) or "\n" in o for o in source_options)
        and any(
            tok in read
            for read in result.options_latex
            for tok in ("\\frac", "\\dfrac", "\\begin{cases}", "\\begin{array}", "\\left[")
        )
    )
    if (
        len(result.options_latex) == len(source_options)
        and not combined_opts_match
        and not combined_opts_fraction_recovery
        and any(
            not (
                (prepared.raw.ole_equations or (has_figures and bool(re.search(r"\[\[FIG_[^\]]*\]\]", source_stem))))
                and len(re.findall(r"\d", read)) >= len(re.findall(r"\d", src))
                and (
                    bool(re.search(r"\d", src))
                    or len(src.strip()) <= 18
                    or bool(re.search(r"[=<>+\-*/^()\[\]{}_]|…|\[\[FIG_", src))
                    or text_layer_artefacts(src)
                )
            )
            and not (
                untrusted_text_layer
                and not digits_agree(src, read)
                and len(re.findall(r"\d", read)) >= len(re.findall(r"\d", src))
                and ("=" in src or "\\frac" in read or "\\dfrac" in read)
            )
            and not digits_agree(src, read)
            for src, read in zip(source_options, result.options_latex, strict=True)
        )
    ):
        misread.append("TRANSCRIPTION_DIGITS_DIFFER:OPTIONS")
    if prepared.item_type in ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE") and len(options) >= 2:
        norm_opts = [re.sub(r"[\s$]+", "", opt.text).lower() for opt in options]
        if len(set(norm_opts)) < len(norm_opts):
            misread.append("DUPLICATE_OPTIONS")
    # Drop cropped option figures (e.g. 4 BBT choices) when Vision already transcribed
    # all blank options into text/tables.
    drop_option_figures = (
        prepared.item_type == "SINGLE_CHOICE"
        and bool(prepared.raw.figure_pngs)
        and source_options
        and all(_BLANK_OPTION_RE.match(o) for o in source_options)
        and len(result.options_latex) == len(source_options)
        and not re.search(r"như\s+hình|hình\s+(?:bên|vẽ|dưới|sau)|đồ\s+thị\s+nào\s+như", stem, re.IGNORECASE)
    )
    figure_ids = (
        await store_figure_assets(session, tenant_id=tenant_id, pngs=prepared.raw.figure_pngs)
        if prepared.raw.figure_pngs and not drop_option_figures
        else []
    )
    if is_pure_drawing_task(stem) or (prepared.item_type == "ESSAY" and bool(DRAW_RE.search(stem))):
        return MachineIngestOutcome(prepared.raw, result, None, "DRAWING_TASK")
    if (
        (
            not figure_ids
            and not options
            and prepared.item_type in ("ESSAY", "SHORT_NUMERIC")
            and len(stem) < 180
            and stem.rstrip().endswith(":")
            and not re.search(r"(?:^|\n)\s*[a-d1-9][\.)]", stem)
        )
        or (
            not figure_ids
            and options
            and all(
                re.fullmatch(
                    r"\s*\$?\s*[A-Da-d](?:[\s.;,]|\\[;, ])*(?:\\l?dots|\\cdots|\.\.\.|…)?\s*\$?\s*",
                    o.text,
                )
                for o in options
            )
        )
        or has_figure_only_options([o.text for o in options], has_media=bool(figure_ids))
        or (prepared.item_type == "CLUSTER_TRUE_FALSE" and is_cluster_essay_subparts(stem))
        or any(text_layer_artefacts(t) for t in (stem, *(o.text for o in options)))
        or re.search(
            r"chưa có nội dung cụ thể|chưa có nội dung trong ảnh|"
            r"không có nội dung trong ảnh|thiếu nội dung (?:câu hỏi|trong ảnh)|"
            r"không đủ dữ liệu|câu hỏi không hiển thị|không có thông tin hàm số|"
            r"hình ảnh không khả dụng|chỉ hiển thị A\.\s*[….]",
            "\n".join(
                str(x or "")
                for x in (
                    stem,
                    result.solution_steps,
                    result.answer_schema.get("rubric") if isinstance(result.answer_schema, Mapping) else "",
                )
            ),
            re.IGNORECASE,
        )
    ):
        return MachineIngestOutcome(prepared.raw, result, None, "TEXT_UNREADABLE")
    if figure_ids:
        stem = _strip_garbled_variation_table(stem)
    rationale: dict[str, Any] = {
        "solution_steps": result.solution_steps or prepared.raw.source_solution,
        "answer_source": result.answer_source,
        "topic_source": result.topic_source,
        "ai_solved": result.answer_source == "AI",
        "solver_provider": result.provider,
        "numeric_check": result.numeric_check,
        **({"numeric_expression": result.numeric_expression} if result.numeric_expression else {}),
        **(
            {"numeric_expression_attempted": result.numeric_expression_attempted}
            if getattr(result, "numeric_expression_attempted", None)
            else {}
        ),
        "warnings": list(result.warnings) + misread,
        "read_from_image": bool(result.stem_latex),
        "key_confidence": result.key_confidence,
        "key_votes": list(result.key_votes),
        "needs_review": result.needs_review or bool(misread),
        "figure_count": len(figure_ids),
        **({"source_text": source_stem} if stem != source_stem else {}),
        **({"provenance": provenance} if provenance else {}),
    }
    resolved_curriculum_id = (
        (curriculum_by_taxonomy or {}).get(result.taxonomy_node_id)
        if result.taxonomy_node_id is not None
        else None
    ) or curriculum_node_id
    last_conflict = "STABLE_CODE_TAKEN"
    for attempt_code in (stable_code, f"{stable_code[:80]}-{uuid.uuid4().hex[:6].upper()}"):
        try:
            ingested = await ingest_question(
                session,
                tenant_id=tenant_id,
                created_by=created_by,
                stable_code=attempt_code,
                item_type=prepared.item_type,
                stem_text=stem,
                answer_schema=result.answer_schema,
                options=options,
                difficulty_level=result.difficulty_level,
                rationale=rationale,
                primary_taxonomy_node_id=result.taxonomy_node_id,
                curriculum_node_id=resolved_curriculum_id,
                exam_framework_tags=exam_framework_tags,
                rights_status=rights_status,
                figure_asset_ids=figure_ids,
                stem_media=media_for(figure_ids),
                source_stem_text=source_stem,
                source_option_texts=source_options,
                source_asset_id=_asset_id_of(provenance),
            )
            return MachineIngestOutcome(prepared.raw, result, ingested, None)
        except QuestionValidationFailedError as exc:
            return MachineIngestOutcome(prepared.raw, result, None, f"INVALID_QUESTION:{exc.code}")
        except QuestionConflictError as exc:
            if exc.code == "STABLE_CODE_TAKEN":
                last_conflict = exc.code
                continue
            return MachineIngestOutcome(prepared.raw, result, None, f"CONFLICT:{exc.code}")
    return MachineIngestOutcome(prepared.raw, result, None, f"CONFLICT:{last_conflict}")


async def solve_and_ingest(
    session: AsyncSession,
    *,
    solver: AiSolver,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    stable_code: str,
    raw: RawQuestion,
    taxonomy_hints: Sequence[TaxonomyHint],
    rights_status: str = "PENDING_REVIEW",
    exam_framework_tags: Sequence[str] = ("SGK_KNTT",),
    provenance: dict[str, Any] | None = None,
) -> MachineIngestOutcome:
    """Solve then store, in one call (a script or test with no transaction to protect; routes use the two steps)."""
    prepared = await solve_raw(solver, raw, taxonomy_hints)
    return await store_prepared(
        session, prepared=prepared, tenant_id=tenant_id, created_by=created_by, stable_code=stable_code,
        rights_status=rights_status, exam_framework_tags=exam_framework_tags, provenance=provenance,
    )  # fmt: skip


async def fork_with_file_key(
    session: AsyncSession,
    *,
    question: QuestionRecord,
    version: QuestionVersionRecord,
    raw: RawQuestion,
    created_by: uuid.UUID,
) -> uuid.UUID | None:
    """A question the bank already holds, met again in a file that prints its key: when the file's key differs from
    the stored one, fork the next version (a draft) carrying the file's key and return its id; None when the keys
    agree, the file has no usable key, or the question cannot be forked. The frozen version stays for the papers
    that already use it. The file's key wins over a key the AI once gave: the teacher's file is the authority."""
    item_type = raw.item_type.upper()
    if item_type not in ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC") or raw.source_answer in (None, ""):
        return None
    file_schema = answer_schema_for(
        item_type, raw.source_answer, options=keyed_options(item_type, raw.options), max_points=raw.points
    )
    if file_schema is None:
        return None
    stored = await _answer(session, version.id)
    if dict(stored.answer_schema) == file_schema:
        return None
    try:
        forked = await create_next_version(
            session,
            question.id,
            created_by=created_by,
            change_reason="Đáp án theo file giáo viên tải lên, khác đáp án đã lưu",
            answer_schema=file_schema,
            rationale={
                **dict(stored.rationale_json or {}),
                "answer_source": "EXISTING",
                "ai_solved": False,
                "previous_key": dict(stored.answer_schema),
            },
        )
    except (QuestionConflictError, QuestionValidationFailedError):
        return None
    return forked.id


async def stored_key_review(session: AsyncSession, version_id: uuid.UUID) -> dict[str, Any]:
    """Where the stored key of a question version came from and whether it still needs a teacher's eyes."""
    rationale = dict((await _answer(session, version_id)).rationale_json or {})
    source = "AI" if rationale.get("ai_solved") else str(rationale.get("answer_source") or "EXISTING")
    confidence = str(rationale.get("key_confidence") or ("FILE" if source == "EXISTING" else "AI_SINGLE"))
    return {"source": source, "confidence": confidence, "needs_review": bool(rationale.get("needs_review"))}
