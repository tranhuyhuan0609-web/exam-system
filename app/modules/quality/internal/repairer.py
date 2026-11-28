"""Flow 2 of the question pipeline: normalize a raw DRAFT against the Golden Corpus and emit `question.repaired`.

`run_repair` takes one ingested DRAFT version (`question.draft.ingested`), repairs font/LaTeX/control escapes,
strips solution leaks and duplicate option prefixes, filters out non-figure media (`EQUATION_ONLY` /
`TEXT_DUPLICATE`), assigns a SKILL-level taxonomy node when missing or non-SKILL, normalizes `CLUSTER_TRUE_FALSE`
and `DRAG_DROP` (deterministically shuffling `bank` with `Random(stable_code)` and moving `answers` to
`answer_schema["drag_drop_answers"]`), and writes `question.repaired` to the transactional outbox so Flow 3
(`run_gate`) can verify and publish it.
"""

from __future__ import annotations

import copy
import random
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import EVENT_REPAIRED, QuestionRepairedPayload
from app.domain.latex import heal_physics_and_vectors
from app.infrastructure.ai_solver import (
    TaxonomyHint,
    clean_transcription,
    ensure_math_delimiters,
    extract_tf_statements_from_stem,
    keyword_topic,
    normalize_true_false,
)
from app.modules.outbox.public import enqueue
from app.modules.quality.internal.audit_jobs import heal_text
from app.modules.quality.internal.draft_normalizer import strip_stem_noise
from app.modules.questions.public import (
    DRAG_DROP_TAG,
    FORBIDDEN_MEDIA_KINDS,
    SGK_TAG,
    apply_draft_repairs,
    load_gate_snapshot,
    load_golden_exemplars,
    load_skill_taxonomy_hints,
)

REPAIRED: Final = "REPAIRED"
SKIPPED: Final = "SKIPPED"

FLOW2_REPAIR_SYSTEM_PROMPT: Final = (
    "Bạn là Chuyên gia Chuẩn hóa Ngân hàng Câu hỏi THPT Quốc gia (GDPT 2018 - SGK Kết nối tri thức) của H2Edu. "
    "Đối chiếu câu hỏi DRAFT với các câu mẫu GOLDEN EXEMPLARS cùng dạng bài, sửa lỗi font/LaTeX ($...$, \\\\ trong "
    "\\begin{cases}), cắt bỏ phần lộ lời giải (Trả lời:, Hướng dẫn giải), loại bỏ ảnh công thức thừa (EQUATION_ONLY) "
    "và ảnh chụp chữ trùng lặp (TEXT_DUPLICATE), chuẩn hóa dạng bài (SINGLE_CHOICE, CLUSTER_TRUE_FALSE, "
    "SHORT_NUMERIC, ESSAY, DRAG_DROP) và gán đúng node SKILL."
)

_LEADING_LABEL_RE: Final = re.compile(
    r"^\s*(?:Câu|Bài)\s+\d+(?:\s*\([^)]{1,30}\)\s*[.:]?|\s*[.:])\s+",
    re.IGNORECASE,
)
_LEAK_TAIL_RE: Final = re.compile(
    r"\n*\s*(?:Trả\s*lời\s*:|Hướng\s*dẫn\s*giải|Lời\s*giải\s*:)\s*[\s\S]*$",
    re.IGNORECASE,
)
_FAKE_IMG_NOTE_RE: Final = re.compile(
    r"\n*\s*(?:\[IMG#\d+\]|\((?:Ảnh|Hình\s+ảnh)\s+bảng[^)]*\))\s*\n*",
    re.IGNORECASE,
)
# also the `$...$` a model sometimes wraps around it (`$![](https://…)$`), else two stray `$` lines are left
_EXTERNAL_MD_IMG_RE: Final = re.compile(
    r"\n*\$?\s*!\[[^\]]*\]\(\s*(?:https?:)?//[^)]+\)\s*\$?\n*",
    re.IGNORECASE,
)
# a line holding nothing but `$` / `$$`: what an older cut of the pattern above left behind
_LONE_DOLLAR_LINE_RE: Final = re.compile(r"(?m)^[ \t]*\${1,2}[ \t]*$\n?")
_SINGLE_PIPE_LINE_RE: Final = re.compile(r"(?m)^\|([^|\n]+(?:\|[^|\n]+){2,})\|\s*$")
_MD_TABLE_SEP_RE: Final = re.compile(r"\|?\s*:?-{2,}:?\s*\|")
_PIPE_LINE_RE: Final = re.compile(r"(?m)^[^\n]*\|[^\n]*\|[^\n]*$")
_BARE_POLY_OPTION_RE: Final = re.compile(
    r"^\s*([yfgh](?:\([xt]\))?)\s*=\s*([-+−\s0-9xt^]+?)(\s*[.,;]?)\s*$"
)
_BARE_POLY_SUP_RE: Final = re.compile(r"(?<![A-Za-z0-9_^])([xt])([2-9])\b")
_TF_RUBRIC_LINE_RE: Final = re.compile(
    r"(?m)^\s*([a-dA-D])\s*[.)]\s*(Đúng|Sai|Đ|S|True|False)(?=\s*(?:$|[;\n,.]|[-–]))",
    re.IGNORECASE,
)
_ENV_BLOCK_RE: Final = re.compile(
    r"(\\begin\{(?:cases|array|matrix|pmatrix|bmatrix|align\*?|aligned)\}[\s\S]*?"
    r"\\end\{(?:cases|array|matrix|pmatrix|bmatrix|align\*?|aligned)\})"
)
_OPTION_LETTER_PREFIX_RE: Final = re.compile(r"^\s*(?:\([A-Da-d]\)|[A-Da-d]\s*[.):])\s+")


@dataclass(frozen=True, slots=True)
class RepairOutcome:
    verdict: str
    version_id: uuid.UUID
    repair_codes: tuple[str, ...] = ()
    exemplar_codes: tuple[str, ...] = ()


def _restore_env_row_breaks(text: str) -> str:
    if "\\begin{" not in text:
        return text
    return _ENV_BLOCK_RE.sub(lambda m: re.sub(r"(?<!\\)\\(?=\s)", r"\\\\", m.group(1)), text)


def _split_pipe_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [part.strip() for part in stripped.split("|")]


def _repair_markdown_tables(text: str) -> str:
    """Repair Markdown pipe tables missing dividers, stray `$|$`, or mismatched header column counts."""
    # Clean malformed literal pipe-in-math cells such as `| $|$` at row end inside tables.
    cleaned = re.sub(r"(?m)(^\|[^\n]*)\|\s*\$\|\$\s*$", r"\1|   |", text)

    lines = cleaned.splitlines()
    out: list[str] = []
    idx = 0
    while idx < len(lines):
        if not _PIPE_LINE_RE.match(lines[idx]):
            out.append(lines[idx])
            idx += 1
            continue

        block: list[str] = []
        while idx < len(lines) and _PIPE_LINE_RE.match(lines[idx]):
            block.append(lines[idx])
            idx += 1

        if len(block) == 1:
            cells = [c for c in _split_pipe_cells(block[0]) if c]
            if len(cells) >= 3 and block[0].strip().startswith("|") and block[0].strip().endswith("|"):
                header = "| " + " | ".join(cells) + " |"
                sep = "| " + " | ".join("---" for _ in cells) + " |"
                if out and out[-1].strip():
                    out.append("")
                out.extend((header, sep, ""))
            else:
                out.append(block[0])
            continue

        row0 = _split_pipe_cells(block[0])
        has_sep = len(block) >= 2 and bool(_MD_TABLE_SEP_RE.search(block[1]))
        if not has_sep:
            if len(row0) >= 3 and block[0].strip().startswith("|"):
                sep = "| " + " | ".join("---" for _ in row0) + " |"
                if out and out[-1].strip():
                    out.append("")
                out.append(block[0])
                out.append(sep)
                out.extend(block[1:])
            else:
                out.extend(block)
            continue

        sep_cells = _split_pipe_cells(block[1])
        body_counts = [len(_split_pipe_cells(ln)) for ln in block[2:]]
        target_cols = len(sep_cells)
        if body_counts and len(set(body_counts)) == 1 and body_counts[0] == target_cols and len(row0) < target_cols:
            padded = row0 + [""] * (target_cols - len(row0))
            block[0] = "| " + " | ".join(padded) + " |"
        out.extend(block)

    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def _normalize_bare_poly_option(text: str) -> str:
    """Convert flattened polynomial option strings like `y = x3 −3x+1.` into `$y = x^3 - 3x + 1$.`."""
    if "$" in text:
        return text
    m = _BARE_POLY_OPTION_RE.match(text)
    if m is None or not _BARE_POLY_SUP_RE.search(m.group(2)):
        return text
    lhs, rhs, trail = m.group(1), m.group(2), m.group(3).strip()
    norm_rhs = _BARE_POLY_SUP_RE.sub(r"\1^\2", rhs.replace("−", "-"))
    norm_rhs = re.sub(r"\s*([+-])\s*", r" \1 ", norm_rhs).strip()
    if norm_rhs.startswith("- "):
        norm_rhs = "-" + norm_rhs[2:]
    return f"${lhs} = {norm_rhs}${trail}"


def _extract_tf_table_from_stem(stem: str) -> tuple[str, tuple[str, str, str, str]] | None:
    """Extract 4 a/b/c/d statements embedded as a `| | Phát biểu | Đúng | Sai |` Markdown table inside an ESSAY stem."""
    lines = stem.splitlines()
    tbl_start: int | None = None
    tbl_end: int | None = None
    rows: list[str] = []
    for idx, ln in enumerate(lines):
        if ln.strip().startswith("|") and re.search(r"phát\s*biểu|mệnh\s*đề|khẳng\s*định", ln, re.IGNORECASE):
            tbl_start = idx
            rows = []
            j = idx + 1
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = _split_pipe_cells(lines[j])
                if not any(_MD_TABLE_SEP_RE.search(f"|{c}|") for c in cells if c):
                    rows.append(lines[j])
                j += 1
            tbl_end = j
            break
    if tbl_start is None or tbl_end is None:
        return None
    by_key: dict[str, str] = {}
    for ln in rows:
        cells = _split_pipe_cells(ln)
        if len(cells) >= 2 and re.fullmatch(r"[a-dA-D][.)]?", cells[0]):
            k = cells[0][0].lower()
            stmt = cells[1].strip()
            if stmt:
                by_key[k] = stmt
    if set(by_key) != {"a", "b", "c", "d"}:
        return None
    kept_lines = lines[:tbl_start] + lines[tbl_end:]
    clean_stem = re.sub(r"\n{3,}", "\n\n", "\n".join(kept_lines)).strip()
    if len(clean_stem) < 8:
        return None
    return clean_stem, (by_key["a"], by_key["b"], by_key["c"], by_key["d"])


def _extract_tf_from_rubric(rubric: Any) -> dict[str, bool] | None:
    if not isinstance(rubric, str) or not rubric.strip():
        return None
    direct = normalize_true_false(rubric)
    if direct is not None:
        return direct
    verdicts: dict[str, bool] = {}
    for m in _TF_RUBRIC_LINE_RE.finditer(rubric):
        key = m.group(1).lower()
        verdicts[key] = m.group(2).strip().upper() in ("ĐÚNG", "Đ", "TRUE")
    if set(verdicts) == {"a", "b", "c", "d"}:
        return {k: verdicts[k] for k in "abcd"}
    return None


def _normalize_body_text(raw: str) -> str:
    text = heal_text(raw or "")
    text = clean_transcription(text)
    text = heal_physics_and_vectors(text)
    text = re.sub(r"\b(được)\s+\1\b", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\\mum\b", r"\\mu\\text{m}", text)
    text = _EXTERNAL_MD_IMG_RE.sub("\n", text)
    text = _repair_markdown_tables(text)
    return _restore_env_row_breaks(text)


def clean_stem_text(raw: str) -> str:
    stripped, _ = strip_stem_noise(raw or "")
    text = _normalize_body_text(stripped)
    text = _FAKE_IMG_NOTE_RE.sub("\n", text)
    text = _LEAK_TAIL_RE.sub("", text)
    text = _LEADING_LABEL_RE.sub("", text.strip())
    text, _ = strip_stem_noise(text)
    text = _LONE_DOLLAR_LINE_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_option_text(raw: str) -> str:
    text = _normalize_body_text(raw)
    text = _OPTION_LETTER_PREFIX_RE.sub("", text.strip())
    text = _normalize_bare_poly_option(text.strip())
    return text.strip()


def clean_rubric_text(raw: str) -> str:
    """Normalize rubric font/LaTeX while preserving multi-part `a)`, `b)` labels."""
    text = _normalize_body_text(raw)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _normalize_drag_drop(
    stable_code: str,
    stem_text: str,
    raw_dd: Mapping[str, Any],
    answer_schema: Mapping[str, Any],
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    dd = copy.deepcopy(dict(raw_dd))
    kind = str(dd.get("kind") or "FILL_BLANK")
    slots_in = [dict(s) for s in (dd.get("slots") or ()) if isinstance(s, Mapping)]
    bank = [clean_option_text(str(b)) for b in (dd.get("bank") or ()) if isinstance(b, str)]

    leaked_answers = dd.pop("answers", None)
    existing_answers = answer_schema.get("drag_drop_answers")
    raw_answers = existing_answers if isinstance(existing_answers, Mapping) else (
        leaked_answers if isinstance(leaked_answers, Mapping) else {}
    )
    clean_answers = {str(k): clean_option_text(str(v)) for k, v in raw_answers.items()}

    clean_slots = []
    for sl in slots_in:
        key = str(sl.get("key", "")).strip()
        prompt = clean_option_text(str(sl.get("prompt", "")))
        prompt = re.sub(rf"^{re.escape(key)}[.)]\s+", "", prompt)
        clean_slots.append({"key": key, "prompt": prompt})

    needed = Counter(clean_answers.values())
    have = Counter(bank)
    for chip, count in needed.items():
        while have[chip] < count:
            bank.append(chip)
            have[chip] += 1

    if kind == "FILL_BLANK":
        distractors = ("vận động", "tương tác", "biến đổi", "thực nghiệm")
        for d in distractors:
            if len(bank) >= 3:
                break
            if d not in bank:
                bank.append(d)

    rng = random.Random(stable_code)
    rng.shuffle(bank)

    safe_stem = stem_text.replace("{{blank}}", "......")
    if not safe_stem:
        safe_stem = (
            "Hãy nối các nội dung ở Cột A với nội dung tương ứng ở Cột B:"
            if kind == "MATCHING"
            else "Kéo thả các từ khóa thích hợp vào chỗ trống:"
        )

    rubric = str(answer_schema.get("rubric") or "").strip()
    if not rubric and clean_answers:
        summary = "; ".join(f"{k}: {v}" for k, v in clean_answers.items())
        rubric = f"Đáp án kéo thả đúng: {summary}"

    new_answer = {
        "rubric": rubric or "Hoàn thành đúng các vị trí kéo thả.",
        "max_points": float(answer_schema.get("max_points", 0.25) or 0.25),
        "drag_drop_answers": clean_answers,
    }
    return safe_stem, {"kind": kind, "bank": bank, "slots": clean_slots}, new_answer


async def run_repair(
    session: AsyncSession,
    *,
    version_id: uuid.UUID,
    skill_hints: Sequence[TaxonomyHint] | None = None,
    independent_expression: str | None = None,
    correlation_id: str | None = None,
    causation_id: uuid.UUID | None = None,
) -> RepairOutcome:
    """Normalize one ingested draft version and announce `question.repaired` on the outbox."""
    snapshot = await load_gate_snapshot(session, version_id)
    if snapshot is None:
        return RepairOutcome(SKIPPED, version_id, ("VERSION_NOT_FOUND",))
    if snapshot.is_immutable or snapshot.publication_status != "DRAFT":
        return RepairOutcome(SKIPPED, version_id, ("ALREADY_PUBLISHED_OR_FROZEN",))

    repair_codes: list[str] = []

    # 1. Stem & option text normalization
    new_stem = clean_stem_text(snapshot.stem_text)
    if new_stem != snapshot.stem_text:
        repair_codes.append("HEALED_STEM_TEXT")

    item_type = snapshot.item_type
    raw_opts = [dict(o) for o in snapshot.options_json]
    answer_schema = dict(snapshot.answer_schema)

    # Detect CLUSTER_TRUE_FALSE misclassified as SINGLE_CHOICE/ESSAY
    if item_type != "CLUSTER_TRUE_FALSE" and len(raw_opts) == 4:
        keys_lower = tuple(str(o.get("key", "")).lower() for o in raw_opts)
        tf = normalize_true_false(answer_schema.get("statements") or answer_schema)
        if keys_lower == ("a", "b", "c", "d") and tf is not None:
            item_type = "CLUSTER_TRUE_FALSE"
            answer_schema = {"statements": tf}
            repair_codes.append("CONVERTED_TO_CLUSTER_TRUE_FALSE")
    elif (
        item_type == "ESSAY"
        and not raw_opts
        and DRAG_DROP_TAG not in snapshot.exam_framework_tags
        and snapshot.drag_drop is None
    ):
        tf = _extract_tf_from_rubric(answer_schema.get("rubric") or answer_schema)
        extracted = extract_tf_statements_from_stem(new_stem) or _extract_tf_table_from_stem(new_stem)
        if tf is not None and extracted is not None:
            clean_tf_stem, tf_texts = extracted
            new_stem = clean_tf_stem
            raw_opts = [
                {"key": k, "text": ensure_math_delimiters(txt)}
                for k, txt in zip("abcd", tf_texts, strict=True)
            ]
            item_type = "CLUSTER_TRUE_FALSE"
            answer_schema = {"statements": tf}
            repair_codes.append("CONVERTED_TO_CLUSTER_TRUE_FALSE")

    expected_keys = (
        ("A", "B", "C", "D")
        if item_type == "SINGLE_CHOICE"
        else (("a", "b", "c", "d") if item_type == "CLUSTER_TRUE_FALSE" else ())
    )
    new_opts: list[dict[str, str]] = []
    if expected_keys and len(raw_opts) == 4:
        for idx, opt in enumerate(raw_opts):
            cleaned_opt = clean_option_text(str(opt.get("text", "")))
            new_opts.append({"key": expected_keys[idx], "text": cleaned_opt})
        if tuple(new_opts) != tuple({"key": str(o.get("key", "")), "text": str(o.get("text", ""))} for o in raw_opts):
            repair_codes.append("HEALED_OPTIONS")
    elif item_type in ("SHORT_NUMERIC", "ESSAY"):
        if raw_opts:
            repair_codes.append("STRIPPED_STRAY_OPTIONS")
        new_opts = []
    else:
        new_opts = [{"key": str(o.get("key", "")), "text": clean_option_text(str(o.get("text", "")))} for o in raw_opts]

    # 2. Filter spurious media (EQUATION_ONLY, TEXT_DUPLICATE, DEFECTIVE_IMAGE)
    raw_media = [dict(m) for m in (snapshot.stem_json.get("media") or ()) if isinstance(m, Mapping)]
    kept_media: list[dict[str, Any]] = []
    for m in raw_media:
        kinds = {str(m.get(k, "")).upper() for k in ("kind", "role", "classification", "tag")}
        if kinds & (FORBIDDEN_MEDIA_KINDS | {"DEFECTIVE_IMAGE"}):
            repair_codes.append("STRIPPED_NON_FIGURE_MEDIA")
            continue
        m_clean = {k: v for k, v in m.items() if k not in ("kind", "role", "classification", "tag")}
        m_clean["alt"] = f"Hình {len(kept_media) + 1}"
        kept_media.append(m_clean)

    # 3. Taxonomy SKILL repair + Golden Corpus exemplar lookup
    tax_id = snapshot.taxonomy_node_id
    if tax_id is None or snapshot.taxonomy_node_type != "SKILL":
        hints = (
            list(skill_hints)
            if skill_hints is not None
            else await load_skill_taxonomy_hints(session, parent_node_id=tax_id)
        )
        matched = keyword_topic(new_stem, hints)
        if matched is not None:
            tax_id = matched.id
            repair_codes.append("ASSIGNED_SKILL_TAXONOMY")
        elif hints:
            tax_id = hints[0].id
            repair_codes.append("FALLBACK_SKILL_TAXONOMY")

    exemplars = await load_golden_exemplars(
        session, snapshot.tenant_id, taxonomy_node_id=tax_id, item_type=item_type, limit=3
    )
    exemplar_codes = tuple(str(e["stable_code"]) for e in exemplars)

    # 4. Tags & Drag-Drop normalization
    tags = list(dict.fromkeys(snapshot.exam_framework_tags))
    if SGK_TAG not in tags:
        tags.insert(0, SGK_TAG)
        repair_codes.append("ADDED_SGK_TAG")

    new_stem_json: dict[str, Any] = {"text": new_stem}
    if kept_media:
        new_stem_json["media"] = kept_media

    if snapshot.drag_drop is not None or DRAG_DROP_TAG in tags:
        item_type = "ESSAY"
        if DRAG_DROP_TAG not in tags:
            tags.append(DRAG_DROP_TAG)
        dd_stem, dd_spec, dd_ans = _normalize_drag_drop(
            snapshot.stable_code,
            new_stem,
            snapshot.drag_drop or {},
            answer_schema,
        )
        new_stem_json["text"] = dd_stem
        new_stem_json["drag_drop"] = dd_spec
        answer_schema = dd_ans
        repair_codes.append("NORMALIZED_DRAG_DROP")

    if "rubric" in answer_schema and isinstance(answer_schema["rubric"], str):
        cleaned_rubric = clean_rubric_text(answer_schema["rubric"])
        if cleaned_rubric != answer_schema["rubric"]:
            answer_schema["rubric"] = cleaned_rubric
            repair_codes.append("HEALED_RUBRIC")

    # 5. Persist repairs into the mutable DRAFT
    await apply_draft_repairs(
        session,
        snapshot,
        item_type=item_type,
        taxonomy_node_id=tax_id,
        exam_framework_tags=tags,
        stem_json=new_stem_json,
        options_json=new_opts,
        answer_schema=answer_schema,
    )

    expr = independent_expression
    if not expr and isinstance(snapshot.rationale.get("numeric_expression"), str):
        expr = str(snapshot.rationale["numeric_expression"])

    payload = QuestionRepairedPayload(
        tenant_id=snapshot.tenant_id,
        question_id=snapshot.question_id,
        version_id=snapshot.version_id,
        stable_code=snapshot.stable_code,
        repair_codes=tuple(dict.fromkeys(repair_codes)),
        independent_expression=expr,
    )
    await enqueue(
        session,
        EventEnvelopeContract(
            event_type=EVENT_REPAIRED,
            tenant_id=snapshot.tenant_id,
            aggregate_type="question",
            aggregate_id=snapshot.question_id,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=payload.model_dump(mode="json"),
        ),
    )
    return RepairOutcome(
        REPAIRED,
        snapshot.version_id,
        tuple(dict.fromkeys(repair_codes)),
        exemplar_codes,
    )
