"""Deterministic LaTeX/text normalizer, damage detector, and item-type coercion (Flow 2).

Handles:
1. Mangled JSON control chars (`\\x0c`, `\\t`, `\\x08`, `\\r`), wrapped sub-items (`$\\na$.`, `$\\nb$.`,
   `$\\ni$)`, `\\na.`, `\\nb)`) without corrupting valid LaTeX commands (`\\nu`, `\\neq`, `\\nabla`, `\\notin`),
   and missing `\\\\` inside `\\begin{cases|array|matrix|aligned}` environments.
2. Stripping leaked source prefixes (`Bài 1:`, `Câu 1.`, `(SBT - CTST)`, `(SGK - KNTT)`, ...) and trailing
   worked-solution/answer spoilers (`Trả lời:...`, `Lời giải:...`, `Hướng dẫn giải...`).
3. Damage detection for unrepairable drafts (`plot_graph`, `solution_as_stem`, `missing_or_corrupt_diagram`).
4. Type repair & `DRAG_DROP` schema conversion (`FILL_BLANK` with strict one-`{{blank}}`-per-slot splitting
   `a1, a2...` & `len(bank) >= 4` distractors, `MATCHING`, and `CLUSTER_TRUE_FALSE` recovery).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domain.latex import heal_physics_and_vectors, repair_latex

_PREFIX_PATTERNS = (
    re.compile(r"^\s*(?:Bài|Câu|Question)\s*\d+\s*[:.)-]?\s*", re.IGNORECASE),
    re.compile(
        r"^\s*[\[(]\s*(?:SBT|SGK|CD|CTST|KNTT|THPTQG|ĐGNL|ĐGTD|HSG|Đề\s+tham\s+khảo)"
        r"(?:\s*[-–/]\s*[A-Za-z0-9À-ỹ\s]+)?\s*[\])]\s*[:.-]?\s*",
        re.IGNORECASE,
    ),
)

_TRAILING_SOLUTION_RE = re.compile(
    r"(?:^|\n)\s*(?:Trả\s+lời|Lời\s+giải|Hướng\s+dẫn\s+giải(?:\s+chi\s+tiết)?|Đáp\s+án(?:\s+đúng)?)"
    r"\s*(?::|\.(?=\s|$))[\s\S]*$",
    re.IGNORECASE,
)

# Real ASCII control bytes caused when an LLM or JSON loader unescaped single-backslash LaTeX.
_CONTROL_LATEX_RE = (
    (re.compile(r"\\?\x0c"), r"\\f"),
    (re.compile(r"\\?\x08"), r"\\b"),
    (
        re.compile(r"\\?\t(?=(?:ext|imes|heta|an|au|op|riangle|ilde|frac|o\b|extbf|extit|extrm))"),
        r"\\t",
    ),
    (re.compile(r"\\?\r(?=(?:ight|ho|angle))"), r"\\r"),
    (re.compile(r"\\?\n(?=(?:rac|orall|rom)\b)"), r"\\f"),
)

# Sub-items written as `$\na$.`, `$\nb$.`, `$\ni$)`, `\na.`, `\nb)` etc. without touching \nu, \neq, \nabla, \notin.
_DOLLAR_SUBITEM_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s.;:,]))\$\\n([a-dA-D]|iv|iii|ii|i|v)\$\s*([.)])"
)
_REAL_NL_DOLLAR_SUBITEM_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s.;:,]))\$\n([a-dA-D]|iv|iii|ii|i|v)\$\s*([.)])"
)
_LITERAL_SUBITEM_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s.;:,]))\\n([a-dA-D])\s*([.)])"
)

_MULTILINE_ENV_RE = re.compile(
    r"(\\begin\{(cases|array|matrix|pmatrix|bmatrix|vmatrix|aligned)\}(?:\[[^\]]*\])?(?:\{[^}]*\})?)"
    r"([\s\S]*?)"
    r"(\\end\{\2\})"
)

_PLOT_GRAPH_RE = re.compile(
    r"(?:hãy\s+)?vẽ\s+(?:đồ\s+thị(?:\s+của)?\s+hàm\s+số|bảng\s+biến\s+thiên(?:\s+và\s+vẽ\s+đồ\s+thị)?|hệ\s+trục\s+tọa\s+độ)",
    re.IGNORECASE,
)
_SOLUTION_ONLY_HEAD_RE = re.compile(
    r"^\s*(?:Lời\s+giải|Hướng\s+dẫn\s+giải|Giải\s*:|Ta\s+có\s+như\s+sau)\s*[:.]",
    re.IGNORECASE,
)
_REQUIRES_DIAGRAM_RE = re.compile(
    r"(?:hình\s+(?:bên|sau|vẽ\s+(?:bên|dưới\s+đây|trên|sau))|như\s+hình\s+vẽ|"
    r"(?:đồ\s+thị|bảng\s+biến\s+thiên|bảng\s+xét\s+dấu)\s+(?:hình\s+)?(?:bên|sau|dưới\s+đây))",
    re.IGNORECASE,
)

_BLANK_TOKEN_RE = re.compile(r"\{\{\s*blank\s*\}\}|_{3,}|\.{4,}|…{2,}")
_FILL_CUE_RE = re.compile(
    r"(?:điền\s+(?:từ|cụm\s+từ|số|giá\s+trị|vào\s+chỗ\s+trống)|\{\{\s*blank\s*\}\}|_{3,}|\.{4,})",
    re.IGNORECASE,
)
_MATCHING_CUE_RE = re.compile(
    r"(?:cột\s*A[\s\S]*cột\s*B|hãy\s+(?:nối|ghép)|nối\s+mỗi\s+(?:ý|mục|phương\s+án)\s+ở\s+cột)",
    re.IGNORECASE,
)
_SUBSTATEMENT_LINE_RE = re.compile(r"(?:^|\n)\s*([a-dA-D])\s*[).]\s+(.+?)(?=(?:\n\s*[a-dA-D]\s*[).])|\Z)", re.DOTALL)
_DEFAULT_DISTRACTORS = ("0", "1", "không xác định", "vô nghiệm", "đồng biến", "nghịch biến", "tất cả các giá trị")


def _fix_env_linebreaks(body: str) -> str:
    """Ensure rows inside multi-line LaTeX environments (`cases`, `array`, `matrix`, `aligned`) end with `\\\\`."""
    if "\n" not in body:
        return body
    raw_lines = body.split("\n")
    non_empty_indices = [idx for idx, line in enumerate(raw_lines) if line.strip()]
    if len(non_empty_indices) <= 1:
        return body
    last_idx = non_empty_indices[-1]
    out: list[str] = []
    for idx, line in enumerate(raw_lines):
        stripped = line.rstrip()
        if idx in non_empty_indices and idx != last_idx and stripped and stripped != r"\hline":
            if stripped.endswith("\\\\"):
                out.append(stripped)
            elif stripped.endswith("\\"):
                out.append(stripped + "\\")
            else:
                out.append(stripped + r" \\")
        else:
            out.append(line)
    return "\n".join(out)


def strip_stem_noise(text: str) -> tuple[str, bool]:
    """Strip leading numbering/source tags and trailing answer spoilers; returns `(cleaned, was_solution_only)`."""
    cleaned = text.strip()
    changed = True
    while changed and cleaned:
        changed = False
        for pat in _PREFIX_PATTERNS:
            nxt = pat.sub("", cleaned, count=1).lstrip()
            if nxt != cleaned:
                cleaned = nxt
                changed = True

    if _SOLUTION_ONLY_HEAD_RE.match(cleaned):
        return cleaned, True

    without_trailing = _TRAILING_SOLUTION_RE.sub("", cleaned).strip()
    if without_trailing != cleaned:
        if len(without_trailing) < 10:
            return cleaned, True
        cleaned = without_trailing
    return cleaned, False


def normalize_latex_and_subitems(text: str) -> str:
    """Clean control characters, wrapped sub-item newlines, environment `\\\\`, and call `repair_latex`."""
    if not text:
        return ""
    out = text
    for pat, repl in _CONTROL_LATEX_RE:
        out = pat.sub(repl, out)
    out = _DOLLAR_SUBITEM_RE.sub(r"\n\1\2", out)
    out = _REAL_NL_DOLLAR_SUBITEM_RE.sub(r"\n\1\2", out)
    out = _LITERAL_SUBITEM_RE.sub(r"\n\1\2", out)
    out = _MULTILINE_ENV_RE.sub(lambda m: f"{m.group(1)}{_fix_env_linebreaks(m.group(3))}{m.group(4)}", out)
    out = repair_latex(out)
    out = heal_physics_and_vectors(out)
    out = re.sub(r"\b(được)\s+\1\b", r"\1", out, flags=re.IGNORECASE)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def repair_stem_and_options(
    stem_text: str,
    options: Sequence[tuple[str, str]] = (),
) -> tuple[str, tuple[tuple[str, str], ...], bool]:
    """Run deterministic prefix/spoiler stripping + LaTeX cleanup across stem and options."""
    stripped_stem, is_solution_only = strip_stem_noise(stem_text)
    clean_stem = normalize_latex_and_subitems(stripped_stem)
    clean_opts = tuple((str(k).strip(), normalize_latex_and_subitems(str(v))) for k, v in options)
    return clean_stem, clean_opts, is_solution_only


def detect_damage_reason(
    *,
    stem_text: str,
    item_type: str,
    options: Sequence[tuple[str, str]],
    was_solution_only: bool,
    valid_media_count: int,
    had_defective_image: bool,
) -> str | None:
    """Return archive reason code (`plot_graph`, `solution_as_stem`, `missing_or_corrupt_diagram`) or None."""
    if was_solution_only or not stem_text.strip() or len(stem_text.strip()) < 8:
        return "solution_as_stem"
    if had_defective_image and valid_media_count == 0:
        return "missing_or_corrupt_diagram"
    if valid_media_count == 0 and _REQUIRES_DIAGRAM_RE.search(stem_text):
        return "missing_or_corrupt_diagram"
    if not options and item_type != "ESSAY" and _PLOT_GRAPH_RE.search(stem_text):
        return "plot_graph"
    if not options and _PLOT_GRAPH_RE.search(stem_text) and len(stem_text) < 220:
        return "plot_graph"
    return None


@dataclass(frozen=True, slots=True)
class DragDropBuildResult:
    stem_text: str
    drag_drop: dict[str, Any]
    answer_schema: dict[str, Any]
    exam_framework_tags: tuple[str, ...]


def _split_sentence_blanks(key_prefix: str, sentence: str) -> list[dict[str, str]]:
    """Split a sentence containing N>=1 blank placeholders into N slots (`a1, a2, ...`), each with one `{{blank}}`."""
    matches = list(_BLANK_TOKEN_RE.finditer(sentence))
    if not matches:
        return []
    if len(matches) == 1:
        m = matches[0]
        prompt = f"{sentence[:m.start()]}{{{{blank}}}}{sentence[m.end():]}".strip()
        return [{"key": key_prefix, "prompt": prompt}]
    slots: list[dict[str, str]] = []
    for idx, _active in enumerate(matches, start=1):
        parts: list[str] = []
        cursor = 0
        for j, m in enumerate(matches, start=1):
            parts.append(sentence[cursor : m.start()])
            parts.append("{{blank}}" if j == idx else "......")
            cursor = m.end()
        parts.append(sentence[cursor:])
        slots.append({"key": f"{key_prefix}{idx}", "prompt": "".join(parts).strip()})
    return slots


def build_drag_drop_payload(
    *,
    kind: str,
    stem_text: str,
    slots: Sequence[Mapping[str, Any]],
    answers: Mapping[str, Any],
    bank: Sequence[str] = (),
    existing_tags: Sequence[str] = (),
    max_points: float = 1.0,
) -> DragDropBuildResult:
    """Build valid Flow 2 `DRAG_DROP` payload separating UI `stem_json['drag_drop']` from `answer_schema`."""
    kind_norm = "MATCHING" if str(kind).upper() == "MATCHING" else "FILL_BLANK"
    expanded_slots: list[dict[str, str]] = []
    remapped_answers: dict[str, str] = {}

    raw_answer_list = [str(v).strip() for v in answers.values() if str(v).strip()]
    for idx, slot in enumerate(slots, start=1):
        raw_key = str(slot.get("key") or chr(ord("a") + idx - 1)).strip()
        prompt = normalize_latex_and_subitems(str(slot.get("prompt") or "").strip())
        if kind_norm == "FILL_BLANK":
            sub_slots = _split_sentence_blanks(raw_key, prompt)
            if not sub_slots:
                sub_slots = [{"key": raw_key, "prompt": f"{prompt} {{{{blank}}}}".strip()}]
        else:
            sub_slots = [{"key": raw_key, "prompt": prompt}]

        if len(sub_slots) == 1:
            sk = sub_slots[0]["key"]
            ans_val = str(answers.get(raw_key) or answers.get(sk) or "").strip()
            if not ans_val and idx - 1 < len(raw_answer_list):
                ans_val = raw_answer_list[idx - 1]
            expanded_slots.append(sub_slots[0])
            if ans_val:
                remapped_answers[sk] = ans_val
        else:
            raw_ans = answers.get(raw_key)
            if isinstance(raw_ans, (list, tuple)):
                split_vals = [str(x).strip() for x in raw_ans]
            else:
                split_vals = [str(answers.get(s["key"], "")).strip() for s in sub_slots]
            for j, sub in enumerate(sub_slots):
                expanded_slots.append(sub)
                val = split_vals[j] if j < len(split_vals) and split_vals[j] else ""
                if not val and raw_key in answers and isinstance(answers[raw_key], str) and j == 0:
                    val = answers[raw_key].strip()
                if val:
                    remapped_answers[sub["key"]] = val

    # Ensure bank includes all right answers + distractors, and when len(slots) <= 2 guarantee len(bank) >= 4.
    merged_bank = list(dict.fromkeys([*(remapped_answers.values()), *(str(b).strip() for b in bank if str(b).strip())]))
    if len(expanded_slots) <= 2 or len(merged_bank) < 4:
        for filler in _DEFAULT_DISTRACTORS:
            if len(merged_bank) >= max(4, len(expanded_slots) + 2):
                break
            if filler not in merged_bank:
                merged_bank.append(filler)

    tags = tuple(dict.fromkeys([*(str(t).strip() for t in existing_tags if str(t).strip()), "DRAG_DROP"]))
    rubric_parts = [f"{k} -> {v}" for k, v in remapped_answers.items()]
    answer_schema = {
        "rubric": f"Đáp án kéo thả đúng: {'; '.join(rubric_parts) or 'Xem drag_drop_answers'}",
        "max_points": float(max_points) if max_points and max_points > 0 else 1.0,
        "drag_drop_answers": remapped_answers,
    }
    drag_drop = {
        "kind": kind_norm,
        "bank": merged_bank,
        "slots": expanded_slots,
    }
    return DragDropBuildResult(
        stem_text=stem_text,
        drag_drop=drag_drop,
        answer_schema=answer_schema,
        exam_framework_tags=tags,
    )


def infer_drag_drop_from_text(
    *,
    stem_text: str,
    existing_tags: Sequence[str] = (),
    answer_schema: Mapping[str, Any] = (),
) -> DragDropBuildResult | None:
    """Deterministic fallback converter when stem text clearly holds fill-in-blanks or matching pairs."""
    if _MATCHING_CUE_RE.search(stem_text):
        sub_matches = list(_SUBSTATEMENT_LINE_RE.finditer(stem_text))
        if len(sub_matches) >= 2:
            slots = [{"key": m.group(1).lower(), "prompt": m.group(2).strip()} for m in sub_matches]
            existing_ans = (
                dict(answer_schema.get("drag_drop_answers") or {})
                if isinstance(answer_schema, Mapping)
                else {}
            )
            return build_drag_drop_payload(
                kind="MATCHING",
                stem_text=stem_text[: sub_matches[0].start()].strip() or stem_text,
                slots=slots,
                answers=existing_ans,
                existing_tags=existing_tags,
                max_points=float(answer_schema.get("max_points", 1.0)) if isinstance(answer_schema, Mapping) else 1.0,
            )

    if _FILL_CUE_RE.search(stem_text) and _BLANK_TOKEN_RE.search(stem_text):
        sub_matches = list(_SUBSTATEMENT_LINE_RE.finditer(stem_text))
        if sub_matches:
            slots = [{"key": m.group(1).lower(), "prompt": m.group(2).strip()} for m in sub_matches]
            clean_head = stem_text[: sub_matches[0].start()].strip() or "Điền từ/cụm từ thích hợp vào chỗ trống:"
        else:
            slots = [{"key": "a", "prompt": stem_text}]
            clean_head = "Điền từ/cụm từ thích hợp vào chỗ trống:"
        existing_ans = dict(answer_schema.get("drag_drop_answers") or {}) if isinstance(answer_schema, Mapping) else {}
        return build_drag_drop_payload(
            kind="FILL_BLANK",
            stem_text=clean_head,
            slots=slots,
            answers=existing_ans,
            existing_tags=existing_tags,
            max_points=float(answer_schema.get("max_points", 1.0)) if isinstance(answer_schema, Mapping) else 1.0,
        )
    return None


def extract_cluster_tf_statements(stem_text: str) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    """Detect inline `a) ... b) ... c) ... d) ...` statements inside a stem misclassified as ESSAY/SINGLE_CHOICE."""
    matches = list(_SUBSTATEMENT_LINE_RE.finditer(stem_text))
    keys = [m.group(1).lower() for m in matches]
    if len(matches) == 4 and keys == ["a", "b", "c", "d"]:
        lead = stem_text[: matches[0].start()].strip()
        if lead:
            return lead, tuple((m.group(1).lower(), m.group(2).strip()) for m in matches)
    return None
