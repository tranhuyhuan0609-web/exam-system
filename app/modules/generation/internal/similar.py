"""E03 similar questions: for each slot of a teacher's paper, AI writes a question of the same type, knowledge and
level (other numbers, another context), then the new question is checked with no access to its own key.

Ported from the V1 `app/application/similar.py`. No database here: the caller (C04 `assembly`) reads the paper, runs
this with no transaction open and stores what the teacher approves.

1. `write_similar` sends at most `GROUP_SIZE` source slots per call (prompt below), `variation_count` versions each,
   and reads back stem, options, answer, worked solution, difficulty and topic (one of the given taxonomy hints);
2. `check_variant` verifies each new question independently:
   * SHORT_NUMERIC: the expression the writer gave for its number is evaluated in the SymPy sandbox (`numeric_checker`,
     e.g. `quality.public.verify_numeric_answer`): another number is a dispute;
   * every keyed type: `AiSolver.solve` solves the stem again without the key; another answer is a dispute;
   * a check that cannot run (no provider, no answer) leaves the variant UNVERIFIED, never VERIFIED.
A slot with a figure is not rewritten (a new figure cannot be drawn): the caller keeps the original and flags it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any

from app.infrastructure.ai_solver import AiProviderError, AiSolver, SolveRequest, TaxonomyHint, answer_schema_for

log = logging.getLogger(__name__)

GROUP_SIZE = 3
MAX_VARIATIONS = 3
WRITE_CONCURRENCY = 3
CHECK_CONCURRENCY = 4
NUMERIC_TOLERANCE = Decimal("0.01")
KEYED_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"})
WRITABLE_TYPES = KEYED_TYPES | {"ESSAY"}

VERIFIED = "VERIFIED"
DISPUTED = "DISPUTED"
UNVERIFIED = "UNVERIFIED"

PROMPT = """Bạn là giáo viên ra đề giỏi theo chương trình GDPT 2018. Với MỖI câu hỏi gốc trong JSON dưới đây, hãy viết
{versions} câu hỏi TƯƠNG TỰ (version = 1..{versions}):
- Cùng dạng câu (item_type), cùng kiến thức – kĩ năng, cùng mức độ khó;
  ĐỔI số liệu và/hoặc ngữ cảnh, không chép lại câu gốc.
- Số liệu mới phải cho đáp số hợp lí (đẹp như câu gốc) và đúng thực tế.
- SINGLE_CHOICE: đúng 4 phương án trong "options" (không ghi chữ A. B. C. D.), "answer" là chữ cái đúng A..D;
  phương án nhiễu hợp lí (sai lầm thường gặp); không đặt đáp án đúng cùng một vị trí ở mọi câu.
- CLUSTER_TRUE_FALSE: 4 ý a), b), c), d) trong "options" (không ghi nhãn), "answer" dạng "Đ S Đ S".
- SHORT_NUMERIC: không có options; "answer" là một số (tối đa 4 kí tự kể cả dấu phẩy và dấu trừ, như đề THPT);
  "numeric_expression" là biểu thức SymPy tính ra đáp số đó (vd "Rational(5,2)", "sqrt(2)*3").
- ESSAY: không có options; "answer" là đáp án mẫu kèm thang điểm ngắn.
- Mọi câu đều có "solution_steps": lời giải từng bước, ngắn gọn.
- "difficulty_level" là NB, TH, VD hoặc VDC; "taxonomy_node_id" chọn trong danh sách chủ đề (hoặc null).
- Công thức viết LaTeX trong $...$. Không nhắc tới hình vẽ.
Chủ đề được chọn: {topics}
Trả về DUY NHẤT JSON: {{"items": [{{"ref", "version", "stem", "options", "answer", "numeric_expression",
"solution_steps", "difficulty_level", "taxonomy_node_id"}}, ...]}}, đủ {versions} câu cho mỗi ref.
Câu hỏi gốc: {sources}"""


@dataclass(frozen=True, slots=True)
class SourceSlot:
    """A question of the teacher's paper, as the writer sees it (no figure: those are not rewritten)."""

    ref: int
    item_type: str
    stem_text: str
    options: tuple[str, ...] = ()
    answer: str | None = None  # the paper's key, when it printed one
    max_points: float = 1.0


@dataclass(frozen=True, slots=True)
class SimilarVariant:
    ref: int
    version: int
    item_type: str
    stem_text: str
    options: tuple[tuple[str, str], ...]
    answer_schema: dict[str, Any] | None
    solution_steps: str | None
    difficulty_level: str
    taxonomy_node_id: uuid.UUID | None
    numeric_expression: str | None = None
    provider: str | None = None
    verification_flag: str = UNVERIFIED
    dispute_reasons: tuple[str, ...] = ()
    checker_answer: dict[str, Any] | None = None  # what the independent solve found
    numeric_check: str | None = None  # MATCH | MISMATCH | UNVERIFIED:<why> | None
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _keys(item_type: str, count: int) -> str:
    return "abcd"[:count] if item_type == "CLUSTER_TRUE_FALSE" else "ABCDEFGH"[:count]


def _strip_label(text: str) -> str:
    return re.sub(r"^\s*(?:[A-Ha-h]\s*[.)]|\(?[a-d]\))\s*", "", str(text)).strip()


def _source_json(slot: SourceSlot) -> dict[str, Any]:
    out: dict[str, Any] = {"ref": slot.ref, "item_type": slot.item_type, "stem": slot.stem_text}
    if slot.options:
        out["options"] = list(slot.options)
    if slot.answer:
        out["answer"] = slot.answer
    return out


def _variant_from(raw: Any, slot: SourceSlot, versions: int, nodes: dict[str, TaxonomyHint], provider: str) -> Any:
    if not isinstance(raw, dict):
        return None
    try:
        version = int(raw.get("version", 1))
    except (TypeError, ValueError):
        return None
    if not 1 <= version <= versions or not str(raw.get("stem") or "").strip():
        return None
    texts = [_strip_label(o) for o in (raw.get("options") or []) if str(o).strip()][:4]  # a THPT paper: 4 options
    if slot.item_type in ("SHORT_NUMERIC", "ESSAY"):
        texts = []
    options = tuple(zip(_keys(slot.item_type, len(texts)), texts, strict=True))
    schema = answer_schema_for(slot.item_type, raw.get("answer"), options=options, max_points=slot.max_points)
    level = str(raw.get("difficulty_level") or "").upper()
    node = nodes.get(str(raw.get("taxonomy_node_id")))
    expression = raw.get("numeric_expression")
    steps = raw.get("solution_steps")
    return SimilarVariant(
        ref=slot.ref,
        version=version,
        item_type=slot.item_type,
        stem_text=str(raw["stem"]).strip(),
        options=options,
        answer_schema=schema,
        solution_steps=str(steps).strip() if isinstance(steps, str) and steps.strip() else None,
        difficulty_level=level if level in ("NB", "TH", "VD", "VDC") else "TH",
        taxonomy_node_id=None if node is None else node.id,
        numeric_expression=str(expression).strip() if isinstance(expression, str) and expression.strip() else None,
        provider=provider,
        warnings=() if schema is not None else ("WRITER_ANSWER_UNREADABLE",),
    )


async def _write_group(
    solver: AiSolver, group: Sequence[SourceSlot], versions: int, hints: Sequence[TaxonomyHint]
) -> list[SimilarVariant]:
    topics = json.dumps([{"id": str(h.id), "code": h.code, "name": h.name} for h in hints[:200]], ensure_ascii=False)
    prompt = PROMPT.format(
        versions=versions, topics=topics, sources=json.dumps([_source_json(s) for s in group], ensure_ascii=False)
    )
    try:
        parsed, provider = await solver.ask_json(prompt)
    except AiProviderError as exc:
        log.warning("similar questions: every provider failed: %s", exc)
        return []
    by_ref = {s.ref: s for s in group}
    nodes = {str(h.id): h for h in hints}
    out: list[SimilarVariant] = []
    seen: set[tuple[int, int]] = set()
    for raw in parsed.get("items") or []:
        try:
            slot = by_ref.get(int(raw.get("ref")))
        except (TypeError, ValueError, AttributeError):
            continue
        if slot is None:
            continue
        variant = _variant_from(raw, slot, versions, nodes, provider)
        if variant is not None and (variant.ref, variant.version) not in seen:
            seen.add((variant.ref, variant.version))
            out.append(variant)
    return out


async def write_similar(
    solver: AiSolver, slots: Sequence[SourceSlot], *, variation_count: int, hints: Sequence[TaxonomyHint] = ()
) -> list[SimilarVariant]:
    """New questions for the writable slots (`GROUP_SIZE` per AI call, a few calls at a time)."""
    versions = max(1, min(int(variation_count), MAX_VARIATIONS))
    usable = [s for s in slots if s.item_type in WRITABLE_TYPES]
    groups = [usable[i : i + GROUP_SIZE] for i in range(0, len(usable), GROUP_SIZE)]
    gate = asyncio.Semaphore(WRITE_CONCURRENCY)

    async def one(group: Sequence[SourceSlot]) -> list[SimilarVariant]:
        async with gate:
            return await _write_group(solver, group, versions, hints)

    results = await asyncio.gather(*(one(g) for g in groups))
    return [v for chunk in results for v in chunk]


def _number(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return None


def same_answer(item_type: str, first: dict[str, Any] | None, second: dict[str, Any] | None) -> bool | None:
    """Whether two answer schemas agree (numbers within `NUMERIC_TOLERANCE`); None when one is missing."""
    if not first or not second:
        return None
    if item_type == "SHORT_NUMERIC":
        a, b = _number(first.get("value")), _number(second.get("value"))
        if a is None or b is None:
            return first.get("value") == second.get("value")
        return abs(a - b) <= NUMERIC_TOLERANCE
    if item_type == "SINGLE_CHOICE":
        return str(first.get("correct_option", "")).upper() == str(second.get("correct_option", "")).upper()
    if item_type == "CLUSTER_TRUE_FALSE":
        return dict(first.get("statements") or {}) == dict(second.get("statements") or {})
    return None


def _sympy(numeric_checker: Callable[[str, str], Any] | None, variant: SimilarVariant) -> str | None:
    if variant.item_type != "SHORT_NUMERIC" or variant.answer_schema is None:
        return None
    if numeric_checker is None or not variant.numeric_expression:
        return "UNVERIFIED:NO_EXPRESSION" if numeric_checker is not None else None
    try:
        check = numeric_checker(variant.numeric_expression, str(variant.answer_schema["value"]))
    except Exception as exc:  # the checker is the caller's: a failure is reported, never raised
        return f"UNVERIFIED:CHECK_ERROR_{type(exc).__name__}"
    if getattr(check, "matches", False):
        return "MATCH"
    error = getattr(check, "error", None)
    return "MISMATCH" if error in (None, "MISMATCH") else f"UNVERIFIED:{error}"


async def check_variant(
    solver: AiSolver, variant: SimilarVariant, *, numeric_checker: Callable[[str, str], Any] | None = None
) -> SimilarVariant:
    """The variant with its verification flag (see the module docstring); the solver never sees the variant's key."""
    if variant.item_type not in KEYED_TYPES:
        return replace(variant, verification_flag=UNVERIFIED, dispute_reasons=("ESSAY_NOT_AUTO_CHECKED",))
    if variant.answer_schema is None:
        return replace(variant, verification_flag=DISPUTED, dispute_reasons=("WRITER_ANSWER_UNREADABLE",))
    reasons: list[str] = []
    numeric = await asyncio.to_thread(_sympy, numeric_checker, variant)
    if numeric == "MISMATCH":
        reasons.append("SYMPY_MISMATCH")
    result = await solver.solve(
        SolveRequest(stem_text=variant.stem_text, item_type=variant.item_type, options=variant.options)
    )
    agree = same_answer(variant.item_type, variant.answer_schema, result.answer_schema)
    if agree is False:
        reasons.append("INDEPENDENT_SOLVE_DISAGREES")
    if reasons:
        flag = DISPUTED
    elif agree is True and (variant.item_type != "SHORT_NUMERIC" or numeric in ("MATCH", None)):
        flag = VERIFIED
    else:
        flag = UNVERIFIED
        reasons.append("CHECK_DID_NOT_RUN" if agree is None else f"NUMERIC_{numeric}")
    return replace(
        variant,
        verification_flag=flag,
        dispute_reasons=tuple(reasons),
        checker_answer=result.answer_schema,
        numeric_check=numeric,
    )


async def check_variants(
    solver: AiSolver, variants: Sequence[SimilarVariant], *, numeric_checker: Callable[[str, str], Any] | None = None
) -> list[SimilarVariant]:
    gate = asyncio.Semaphore(CHECK_CONCURRENCY)

    async def one(v: SimilarVariant) -> SimilarVariant:
        async with gate:
            return await check_variant(solver, v, numeric_checker=numeric_checker)

    return list(await asyncio.gather(*(one(v) for v in variants)))
