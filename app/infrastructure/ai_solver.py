"""Shared AI solver: answer, worked solution, difficulty and topic of one question (V11.3, used by A02/A03/C04).

It sits in `app.infrastructure` so every module may call it without crossing a module boundary, and it imports no
module itself: the caller hands it the taxonomy nodes it may choose from (`TaxonomyHint`, e.g. from
`app.modules.taxonomy.public.list_taxonomy_hints`) and, optionally, a numeric cross-check (e.g.
`app.modules.quality.public.verify_numeric_answer`, which evaluates an expression in the isolated SymPy sandbox).

Providers come from `app.config.Settings`, tried in order: Gemini (every key of `gemini_api_key(s)`, every model of
`gemini_models`), Groq (every key of `groq_api_key(s)`), OpenRouter. A key that answers 401/403/429/5xx is skipped
for the next one (rotation); the first well-formed JSON answer wins. Every call has a timeout.

Without a key, or when every provider fails, the solver does not crash and does not invent an answer:
* the topic falls back to a keyword match of the stem against the nodes' names, codes and aliases;
* an answer already given (`existing_answer`, e.g. the key printed in the PDF) is kept when it is valid;
* otherwise `answer_schema` is None and `unresolved_reason` says why, so the caller can refuse the question
  (it never becomes a question without an answer by accident).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Protocol

import httpx

from app.config import Settings, get_settings

log = logging.getLogger(__name__)
_NO_PROVIDER_WARNED = False


def _warn_no_provider_once() -> None:
    """Said once per process: without a key nothing reads the page images, so a PDF's formulas cannot be stored."""
    global _NO_PROVIDER_WARNED
    if not _NO_PROVIDER_WARNED:
        _NO_PROVIDER_WARNED = True
        log.warning(
            "ai_solver: no AI provider is configured (GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY in .env): "
            "questions are not solved and the formulas of PDF papers cannot be read from the page images"
        )

ITEM_TYPES_WITH_KEY = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"})
# A question with no printed key is solved several times independently and the majority wins. Agreement is not proof:
# on a real paper the AI was mostly right on multiple choice but often wrong on true/false and computed numbers, so
# those two types are always flagged for a teacher (see `needs_review`).
VOTING_ITEM_TYPES = frozenset({"CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"})
SHORT_NUMERIC_MAX_CHARS = 4  # the answer boxes of the THPTQG paper
SOLVE_VOTES = 3
DIFFICULTY_LEVELS = ("NB", "TH", "VD", "VDC")
DEFAULT_DIFFICULTY = "TH"
DEFAULT_TIMEOUT_SECONDS = 30.0
_RETRYABLE = frozenset({401, 403, 404, 408, 409, 429, 500, 502, 503, 504})
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?(?:/\d+)?")
_CHOICE = re.compile(r"(?:(?:DAP AN|PHUONG AN|CHON)\s*:?\s*)?([A-H])\s*[.):]?")
_TRUE_MARKS = frozenset({"Đ", "D", "T", "1", "TRUE", "ĐÚNG", "DUNG"})
_FALSE_MARKS = frozenset({"S", "F", "0", "FALSE", "SAI"})


@dataclass(frozen=True, slots=True)
class TaxonomyHint:
    """A topic the solver may choose: its id, code, display name and optional aliases (keyword fallback)."""

    id: uuid.UUID
    code: str
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SolveRequest:
    stem_text: str
    item_type: str
    options: Sequence[tuple[str, str]] = ()  # (key, text): A..D for SINGLE_CHOICE, a..d for CLUSTER_TRUE_FALSE
    existing_answer: Any = None  # the key of the source (PDF answer table, crawled page), when there is one
    taxonomy_nodes: Sequence[TaxonomyHint] = ()
    max_points: float = 1.0  # for an ESSAY rubric
    # PNGs of the question as printed (its page region, then its figures): the model reads formulas and diagrams from
    # them instead of from the PDF's text layer, which scrambles fractions, roots and indices. Gemini only.
    images: Sequence[bytes] = ()
    # the worked solution the source file printed under the question (text layer, formulas may be scrambled)
    source_solution: str | None = None
    # A reading of the printed question made beforehand (`AiSolver.read_many`, many questions in one call, or the
    # formulas of a Word file): {"stem_latex", "options_latex", "answer"}. When the source prints both a key and a
    # worked solution, it stands for the solve and no call is made for this question; its "answer" is still the AI's
    # vote against the printed key (AI_DISAGREES_WITH_SOURCE_KEY).
    reading: Mapping[str, Any] | None = None
    reading_provider: str | None = None


READ_BATCH = 6  # printed questions read in one call: a 22-question paper costs 4 calls instead of 22


@dataclass(frozen=True, slots=True)
class ReadItem:
    """One printed question to read in a batch (`AiSolver.read_many`)."""

    index: int  # the caller's own number for it, given back with the reading
    item_type: str
    stem_text: str  # the text layer: tells the model which question the picture holds, never trusted for formulas
    option_count: int
    image_png: bytes | None


def build_read_prompt(items: Sequence[ReadItem]) -> str:
    """Ask for the transcription of each pictured question (formulas in LaTeX) and the model's own answer."""
    lines = [
        "Mỗi ảnh đính kèm là MỘT câu hỏi của một đề thi, theo thứ tự ẢNH 1, ẢNH 2, ... Lớp chữ của file PDF "
        "bị lỗi phông ở các công thức (mất số mũ, phân số, căn, vectơ): hãy CHÉP LẠI từ ảnh, không tin lớp chữ.",
        "Với từng ảnh, trả về:",
        '- "stem_latex": đề bài chép từ ảnh, công thức đặt trong $...$ (vectơ \\vec{AB}, tập số \\mathbb{R}), bảng '
        "viết dạng Markdown, bỏ nhãn 'Câu n', không chép các phương án;",
        '- "options_latex": các phương án A, B, C, D (hoặc các ý a, b, c, d) theo thứ tự, không kèm nhãn, công thức '
        "trong $...$; mảng rỗng nếu câu không có phương án;",
        '- "answer": đáp án em tự giải được: chữ cái A–D, chuỗi 4 ký tự Đ/S cho các ý a–d, một con số, hoặc null.',
        'Trả về DUY NHẤT một JSON: {"items": [{"index": <số index>, "stem_latex": "...", "options_latex": ["..."], '
        '"answer": "..."}]}',
        "",
    ]
    for picture, item in enumerate(items, start=1):
        hint = " ".join(item.stem_text.split())[:240]
        lines.append(
            f"ẢNH {picture}: index = {item.index}, dạng {item.item_type}, {item.option_count} phương án/ý. "
            f"Lớp chữ (chỉ để nhận ra câu): {hint}"
        )
    return "\n".join(lines)


_FIG_TAG_RE = re.compile(r"\[\[FIG_[^\]]*\]\]")
_LATEX_NUMBERED_COMMAND_RE = re.compile(r"\\[a-zA-Z]+")


def digits_agree(text_layer: str, latex: str) -> bool:
    """The model's LaTeX holds the same digits as the text layer, whatever their order: a broken text layer keeps the
    digits of a formula (it loses their layout), so a digit that appears or vanishes is a misreading to review."""
    layer_text = _FIG_TAG_RE.sub(" ", text_layer or "")
    if not layer_text.strip():
        return True  # no text layer at all (a scan): nothing to compare with
    layer = sorted(re.findall(r"\d", layer_text))
    read = sorted(re.findall(r"\d", _LATEX_NUMBERED_COMMAND_RE.sub(" ", latex or "")))
    return layer == read


@dataclass(frozen=True, slots=True)
class SolveResult:
    answer_schema: dict[str, Any] | None  # the C01 answer schema of the item type, None when unresolved
    solved_answer: Any  # "B", {"a": True, ...}, "2.5", or the ESSAY rubric text
    solution_steps: str | None
    difficulty_level: str
    taxonomy_node_id: uuid.UUID | None
    answer_source: str  # EXISTING | AI | NONE
    topic_source: str  # AI | KEYWORD | NONE
    provider: str | None = None
    numeric_check: str | None = None  # MATCH | MISMATCH | <error code> | None (not checked)
    answer_conflict: bool = False  # the AI disagreed with the source key (the source key is kept)
    unresolved_reason: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    stem_latex: str | None = None  # the stem read from the image, formulas in $...$
    options_latex: tuple[str, ...] = ()  # the options read from the image, same count and order as the request's
    # How far the key can be trusted: FILE (printed in the source) | AI_CONSENSUS (every independent solve agreed) |
    # AI_MAJORITY | AI_SPLIT (the solves disagreed) | AI_SINGLE (one solve) | NONE.
    key_confidence: str = "NONE"
    key_votes: tuple[str, ...] = ()  # the answer of each independent solve that gave a valid one, for the audit
    needs_review: bool = False  # the key is the AI's and not safe to publish unseen: a teacher should confirm it

    @property
    def resolved(self) -> bool:
        return self.answer_schema is not None


class NumericChecker(Protocol):
    """`quality.public.verify_numeric_answer`'s shape: (expression, source answer) -> object with `.matches`."""

    def __call__(self, expr: str, source_answer: str) -> Any: ...


class AiProviderError(RuntimeError):
    """Every configured provider failed (or none is configured)."""


# --- normalisation (pure) ------------------------------------------------------------------------------------------


def _strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", _strip_accents(text).lower()) if len(w) >= 3}


def normalize_numeric(value: Any) -> str | None:
    """'2,5' / 2.5 / ' -3 ' -> '2.5' / '-3'; None when it is not one number."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        text = repr(value) if isinstance(value, float) else str(value)
    else:
        text = str(value).strip()
    match = _NUMBER.fullmatch(text.replace(" ", ""))
    return None if match is None else match.group(0).replace(",", ".")


def fit_to_answer_boxes(number: str | None, max_chars: int = SHORT_NUMERIC_MAX_CHARS) -> str | None:
    """A computed `421.97` has to fit the four answer boxes: it is rounded (half up) to as many decimals as fit, `422`.
    A number that cannot fit even as an integer is None; a fraction is left as it is."""
    if number is None or "/" in number or len(number) <= max_chars:
        return number
    if "." not in number:
        return None
    try:
        value = Decimal(number)
    except InvalidOperation:
        return None
    for places in range(max(0, max_chars - len(str(int(abs(value)))) - (2 if value < 0 else 1)), -1, -1):
        text = format(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        if len(text) <= max_chars:
            return text
    return None


def normalize_true_false(value: Any) -> dict[str, bool] | None:
    """'ĐSĐS' / 'TFTF' / ['Đ','S',..] / {'a': True, ...} -> {'a': True, 'b': False, ...}; None when not 4 marks."""
    if isinstance(value, Mapping):
        out: dict[str, bool] = {}
        for key in "abcd":
            raw = value.get(key, value.get(key.upper()))
            if isinstance(raw, bool):
                out[key] = raw
            elif isinstance(raw, str) and raw.strip().upper() in _TRUE_MARKS | _FALSE_MARKS:
                out[key] = raw.strip().upper() in _TRUE_MARKS
            else:
                return None
        return out
    if isinstance(value, (list, tuple)):
        marks = [str(v).strip().upper() for v in value]
    elif isinstance(value, str):
        compact = re.sub(r"[\s,;.\-:/|()]+", "", value.strip().upper())
        labelled = re.fullmatch(r"A(.)B(.)C(.)D(.)", compact)  # "a) Đ b) S c) Đ d) S" -> "ĐSĐS"
        marks = list(labelled.groups()) if labelled else list(compact)
    else:
        return None
    if len(marks) != 4 or any(m not in _TRUE_MARKS | _FALSE_MARKS for m in marks):
        return None
    return {key: mark in _TRUE_MARKS for key, mark in zip("abcd", marks, strict=True)}


def answer_schema_for(
    item_type: str, answer: Any, *, options: Sequence[tuple[str, str]] = (), max_points: float = 1.0
) -> dict[str, Any] | None:
    """The C01 answer schema of `answer` for the item type, or None when the answer does not fit it."""
    if answer is None:
        return None
    if item_type == "SINGLE_CHOICE":
        keys = {k.upper() for k, _ in options} or {"A", "B", "C", "D"}
        match = _CHOICE.fullmatch(_strip_accents(str(answer)).strip().upper())
        letter = None if match is None else match.group(1)
        return {"correct_option": letter} if letter in keys else None
    if item_type == "CLUSTER_TRUE_FALSE":
        statements = normalize_true_false(answer)
        return None if statements is None else {"statements": statements}
    if item_type == "SHORT_NUMERIC":
        number = fit_to_answer_boxes(normalize_numeric(answer))
        return None if number is None else {"value": number}
    if item_type == "ESSAY":
        rubric = str(answer).strip()
        return {"rubric": rubric, "max_points": max(0.25, float(max_points))} if rubric else None
    return None


def _canonical_key(schema: Mapping[str, Any] | None) -> str:
    """One comparable string per candidate key: `C`, `ĐSĐĐ`, `0.97` (numbers compared to 6 significant digits)."""
    if schema is None:
        return ""
    if "correct_option" in schema:
        return str(schema["correct_option"])
    if "statements" in schema:
        statements = schema["statements"]
        return "".join("Đ" if statements.get(k) else "S" for k in "abcd")
    if "value" in schema:
        try:
            return f"{float(str(schema['value']).replace(',', '.')):.6g}"
        except ValueError:
            return str(schema["value"])
    return json.dumps(schema, sort_keys=True, ensure_ascii=False)


def keyword_topic(stem_text: str, nodes: Sequence[TaxonomyHint]) -> TaxonomyHint | None:
    """The node whose name / code / aliases share the most words with the stem (None when none shares one)."""
    stem = _words(stem_text)
    best: tuple[float, TaxonomyHint] | None = None
    for node in nodes:
        vocab = _words(" ".join((node.name, node.code.replace("_", " "), *node.aliases)))
        if not vocab:
            continue
        overlap = len(stem & vocab)
        if overlap == 0:
            continue
        score = overlap / len(vocab)
        if best is None or score > best[0]:
            best = (score, node)
    return None if best is None else best[1]


_BAD_ESCAPE = re.compile(r'\\(?!["\\/bfnrtu])')
# LaTeX commands that start with a letter JSON also reads as an escape (`\frac` is form feed + "rac"): always LaTeX.
_LATEX_AS_ESCAPE = re.compile(
    r"\\(?=(?:frac|theta|text|tan|times|tau|beta|bar|begin|binom|neq|nabla|rho|right|rm|tilde|triangle|therefore"
    r"|forall|rangle|bigl|bigr|boldsymbol)\b)"
)


def _repair_latex_backslashes(raw: str) -> str:
    return _BAD_ESCAPE.sub(r"\\\\", _LATEX_AS_ESCAPE.sub(r"\\\\", raw))


def _parse_json_object(text: str) -> dict[str, Any] | None:
    """The first JSON object in a model's answer. Models often leave LaTeX backslashes (`\frac`, `\alpha`) unescaped
    inside strings, which is invalid JSON: a second try doubles every backslash that starts no valid escape."""
    fence = re.search(r"\{.*\}", text.strip(), flags=re.DOTALL)
    if fence is None:
        return None
    for candidate in (_repair_latex_backslashes(fence.group(0)), fence.group(0)):
        try:
            parsed = json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            continue
        return parsed if isinstance(parsed, dict) else None
    return None


def build_prompt(req: SolveRequest) -> str:
    options = "\n".join(f"{k}. {t}" for k, t in req.options) or "(không có phương án)"
    topics = "\n".join(f"- {n.id} | {n.code} | {n.name}" for n in req.taxonomy_nodes[:200]) or "(không có danh sách)"
    shape = {
        "SINGLE_CHOICE": '"answer": "A"|"B"|"C"|"D"',
        "CLUSTER_TRUE_FALSE": '"answer": {"a": true, "b": false, "c": true, "d": false}',
        "SHORT_NUMERIC": (
            '"answer": "<một số, dấu chấm thập phân, đã làm tròn ĐÚNG theo yêu cầu của đề, tối đa 4 ký tự>", '
            '"numeric_expression": "<biểu thức SymPy cho ra số đó>"'
        ),
        "ESSAY": '"answer": "<hướng dẫn chấm ngắn gọn>"',
    }.get(req.item_type, '"answer": null')
    seen = bool(req.images)
    reading = (
        "Ảnh đính kèm là bản chụp câu hỏi và hình vẽ của nó; văn bản bên dưới được trích từ PDF nên công thức có thể bị "  # noqa: E501
        "lẫn (phân số, căn, chỉ số). Khi văn bản và ảnh khác nhau, tin ảnh. Đọc cả hình vẽ, đồ thị, sơ đồ khi giải.\n"
        if seen
        else ""
    )
    transcribe = (
        '"stem_latex": "<đề bài chép lại từ ảnh, công thức Toán/Lý/Hoá đặt trong $...$, bỏ nhãn \'Câu n\', không chép '
        "hình, không giải. Xuống dòng bằng ký tự xuống dòng của JSON. Bảng số liệu (tần số, nhóm số liệu) chép dạng "
        "bảng Markdown; BẢNG BIẾN THIÊN và BẢNG XÉT DẤU thì KHÔNG chép (hình đã đính kèm), chỉ giữ câu dẫn như "
        '\'có bảng biến thiên như hình vẽ\'>", '
        '"options_latex": ["<từng phương án, bỏ nhãn A. B. C. D., đúng thứ tự, MỌI công thức đặt trong $...$ '
        'kể cả khi cả phương án là một công thức>"], '
        if seen
        else ""
    )
    printed_solution = (
        "Lời giải in sẵn trong file của đề (văn bản PDF có thể lẫn công thức). Đây là lời giải của tác giả đề: "
        "với câu Đúng/Sai, mỗi ý a), b), c), d) hãy chốt Đúng hay Sai theo ĐÚNG kết luận trong lời giải này "
        "(kể cả khi một con số trong lời giải có vẻ gõ nhầm); chỉ tự giải lại những ý lời giải không nêu "
        f"kết luận:\n{req.source_solution.strip()[:2500]}\n"
        if req.source_solution and req.source_solution.strip()
        else ""
    )
    return (
        "Bạn là giáo viên THPT Việt Nam, giỏi đúng môn của đề. Giải câu hỏi sau, chỉ trả về MỘT đối tượng JSON, "
        "không giải thích ngoài JSON.\n"
        f"{reading}"
        "Cách giải: tóm tắt dữ kiện, đổi đơn vị về SI, viết công thức, thay số, tính cẩn thận từng phép tính số rồi mới "  # noqa: E501
        "chốt đáp án; với câu trắc nghiệm hãy so kết quả với từng phương án. Công thức trong lời giải đặt trong $...$.\n"  # noqa: E501
        f"Loại câu: {req.item_type}\nĐề bài:\n{req.stem_text}\nPhương án:\n{options}\n"
        f"{printed_solution}"
        f"Danh sách chủ đề (id | mã | tên):\n{topics}\n"
        "JSON cần có: {"
        f"{transcribe}{shape}, "
        '"solution_steps": "<lời giải chi tiết>", "difficulty_level": "NB"|"TH"|"VD"|"VDC", '
        '"taxonomy_node_id": "<id trong danh sách hoặc null>"}'
    )


_LITERAL_NEWLINES_RE = re.compile(r"(?:\\n)+(?![a-z])")  # "\n" written as two characters, but not LaTeX \neq \nu \nabla
_FIGURE_TAG_RE = re.compile(r"[ \t]*\[\[FIG_P\d+_\d+\]\][ \t]*")
_MATH_HINT_RE = re.compile(r"\\[A-Za-z]+|[A-Za-z0-9)}]\s*[_^]\s*[\w{(]")  # `\int`, `\pi`, `u_1`, `x^2`
_PROSE_WORD_RE = re.compile(r"[^\W\d_]*[^\x00-\x7f][^\W\d_]*")  # a word with a non-ASCII letter: Vietnamese prose
_DOLLAR_SEGMENT_RE = re.compile(r"\$([^$]+)\$")
_SLASH_DIGIT_RE = re.compile(r"(?<!\\)\\(?=\d)")  # `\6`: a backslash no LaTeX command starts


def unwrap_prose_math(text: str) -> str:
    """`$Năng lượng còn lại$` is a sentence the model put in math mode (the spaces would vanish): drop its `$`."""

    def repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        if len(_PROSE_WORD_RE.findall(inner)) >= 2 and not _MATH_HINT_RE.search(inner):
            return inner
        return m.group(0)

    return _DOLLAR_SEGMENT_RE.sub(repl, text)


def clean_transcription(text: str) -> str:
    """A model's transcription made storable: newlines written as two characters (backslash, n) become real ones, the
    `[[FIG_P1_0]]` placeholders of the PDF reader (the figure is shown as media next to the text) are removed, a stray
    backslash before a digit is dropped, and a sentence the model put between dollar signs leaves math mode."""
    text = _LITERAL_NEWLINES_RE.sub(lambda m: "\n" * min(2, len(m.group(0)) // 2), text)
    text = _SLASH_DIGIT_RE.sub("", text)
    return unwrap_prose_math(_FIGURE_TAG_RE.sub(" ", text)).strip()


# What a MathType / Equation Editor formula leaves in a PDF's text layer: the vector arrow as "uuur" / "uuuur", the
# Symbol-font letters ℝ / ℤ as "¡" / "¢", private-use glyphs, and function names spelt one letter at a time.
_TEXT_LAYER_ARTEFACT_RE = re.compile(
    r"(?<![^\W\d_])u{2,}r{1,2}(?![^\W\d_])"
    r"|(?<![^\W\d_])u[A-Z]{0,2}(?:\s+u[A-Z]{0,2}){1,3}\s*r"  # the arrow woven into the name: "uA u urB", "uD u uC r"
    r"|(?<![^\W\d_])(?:s i n|c o s|t a n|c o t|l o g)(?![^\W\d_])"
    r"|[¡¢-]"
)
# A text that holds a formula: an operator, a relation, a root, an integral, or digits split by a space ("5 2 x 2").
_MATHEMATICAL_RE = re.compile(r"[=<>≤≥≠∫√π∞±×÷^]|\d\s+\d|[+\-−]\s*\d|\d\s*[+\-−]")


def text_layer_artefacts(text: str) -> bool:
    """The text layer of this question shows the marks of a formula that fell apart (see `_TEXT_LAYER_ARTEFACT_RE`).
    Such a file's formulas lost their exponents, fractions and roots everywhere, even where nothing looks odd
    ("5 2 x 2 + 5 x + 4 = 2 5" for 5^{2x²+5x+4} = 25): only the model's reading of the page can be stored."""
    return bool(_TEXT_LAYER_ARTEFACT_RE.search(text or ""))


def looks_mathematical(text: str) -> bool:
    """The text holds a formula, so a broken text layer would show it wrong."""
    return bool(_MATHEMATICAL_RE.search(text or ""))


def ensure_math_delimiters(option: str) -> str:
    """An option the model left as bare LaTeX (an integral, `u_1 = 2; d = 2`) is wrapped in dollar signs, so it
    renders as maths. In a statement that starts with a formula and goes on in words (`M(t) = M_0 t + C với C là ...`)
    only the formula is wrapped; a plain sentence is left alone."""
    option = unwrap_prose_math(option)
    if "$" in option or not _MATH_HINT_RE.search(option):
        return option
    prose = _PROSE_WORD_RE.search(option)
    if prose is None:
        return f"${option}$"
    head = option[: prose.start()].rstrip()
    if head and _MATH_HINT_RE.search(head):
        return f"${head}$ {option[prose.start():]}"
    return option


def _read_transcription(parsed: Mapping[str, Any] | None, req: SolveRequest) -> tuple[str | None, tuple[str, ...]]:
    """The model's reading of the image: used only when it is complete (a stem, and as many options as the request
    has), never half of it. Labels a model copies ("A.") are dropped."""
    if parsed is None:
        return None, ()
    stem = parsed.get("stem_latex")
    stem_text = clean_transcription(stem) if isinstance(stem, str) else ""
    if len(stem_text) < max(8, len(req.stem_text.strip()) // 4):
        return None, ()  # shorter than a quarter of the text layer: the model cut it, do not trust it
    raw_options = parsed.get("options_latex")
    options: tuple[str, ...] = ()
    if req.options:
        if not isinstance(raw_options, list) or len(raw_options) != len(req.options):
            return stem_text, ()
        cleaned = [
            ensure_math_delimiters(clean_transcription(re.sub(r"^\s*[A-Ha-h][.)]\s+", "", str(o)))) for o in raw_options
        ]
        options = tuple(cleaned) if all(cleaned) else ()
    return stem_text, options


# --- the solver------------------------------------------------------------------------------------------------------


class AiSolver:
    """Solve questions with the configured providers; `transport` lets tests (or a proxy) replace the network."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        numeric_checker: NumericChecker | Callable[[str, str], Any] | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        votes: int = SOLVE_VOTES,
    ) -> None:
        self.votes = max(1, votes)  # independent solves of a question that has no printed key
        self.settings = settings or get_settings()
        self.transport = transport
        self.numeric_checker = numeric_checker
        self.timeout = timeout_seconds

    @property
    def has_provider(self) -> bool:
        s = self.settings
        return bool(s.gemini_api_key_list or s.groq_api_key_list or (s.openrouter_api_key and s.openrouter_model))

    @property
    def has_vision(self) -> bool:
        """A provider that reads images (Gemini): only it can read a page whose text layer is broken."""
        return bool(self.settings.gemini_api_key_list)

    async def read_many(self, items: Sequence[ReadItem]) -> dict[int, tuple[dict[str, Any], str]]:
        """Read several printed questions in one call per `READ_BATCH` pictures: for each `ReadItem.index`, the model's
        {"stem_latex", "options_latex", "answer"} and the model that read it. A batch that fails is left out (those
        questions are solved one by one as before); nothing is raised. Gemini only, as it is the one that sees."""
        if not self.has_vision:
            return {}
        out: dict[int, tuple[dict[str, Any], str]] = {}
        usable = [i for i in items if i.image_png]
        async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout * 2) as client:
            for start in range(0, len(usable), READ_BATCH):
                batch = usable[start : start + READ_BATCH]
                try:
                    text, model = await self._gemini(
                        client, build_read_prompt(batch), [i.image_png for i in batch], max_images=len(batch)
                    )
                except (AiProviderError, httpx.HTTPError) as exc:
                    log.warning("ai_solver: reading %s questions at once failed: %s", len(batch), exc)
                    continue
                parsed = _parse_json_object(text) or {}
                by_index = {i.index for i in batch}
                for entry in parsed.get("items") or []:
                    if not isinstance(entry, Mapping):
                        continue
                    try:
                        index = int(entry.get("index"))
                    except (TypeError, ValueError):
                        continue
                    if index in by_index and isinstance(entry.get("stem_latex"), str):
                        out[index] = ({k: entry.get(k) for k in ("stem_latex", "options_latex", "answer")}, model)
        return out

    async def _gemini(
        self, client: httpx.AsyncClient, prompt: str, images: Sequence[bytes] = (), max_images: int = 4
    ) -> tuple[str, str]:
        parts: list[dict[str, Any]] = [{"text": prompt}] + [
            {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(img).decode("ascii")}}
            for img in images[:max_images]
        ]
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }
        last: str = "no Gemini key"
        for model in self.settings.gemini_model_list or ["gemini-3.5-flash-lite"]:
            for key in self.settings.gemini_api_key_list:
                response = await client.post(_GEMINI_URL.format(model=model), params={"key": key}, json=body)
                if response.status_code in _RETRYABLE:
                    last = f"gemini {model}: HTTP {response.status_code}"
                    continue
                response.raise_for_status()
                parts = response.json()["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts), f"gemini:{model}"
        raise AiProviderError(last)

    async def _openai_compatible(
        self, client: httpx.AsyncClient, *, name: str, base_url: str, keys: Sequence[str], model: str, prompt: str
    ) -> tuple[str, str]:
        last = f"no {name} key"
        for key in keys:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "temperature": 0.1, "messages": [{"role": "user", "content": prompt}]},
            )
            if response.status_code in _RETRYABLE:
                last = f"{name}: HTTP {response.status_code}"
                continue
            response.raise_for_status()
            return str(response.json()["choices"][0]["message"]["content"]), f"{name}:{model}"
        raise AiProviderError(last)

    async def _ask(self, prompt: str, images: Sequence[bytes] = ()) -> tuple[dict[str, Any], str]:
        s = self.settings
        failures: list[str] = []
        async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as client:
            attempts: list[Callable[[], Any]] = []
            if s.gemini_api_key_list:
                attempts.append(lambda: self._gemini(client, prompt, images))
            if s.groq_api_key_list:
                attempts.append(
                    lambda: self._openai_compatible(
                        client, name="groq", base_url=s.groq_base_url, keys=s.groq_api_key_list, model=s.groq_model,
                        prompt=prompt,
                    )
                )  # fmt: skip
            if s.openrouter_api_key and s.openrouter_model:
                attempts.append(
                    lambda: self._openai_compatible(
                        client, name="openrouter", base_url=s.openrouter_base_url, keys=[s.openrouter_api_key],
                        model=s.openrouter_model.split(",")[0].strip(), prompt=prompt,
                    )
                )  # fmt: skip
            for attempt in attempts:
                try:
                    text, provider = await attempt()
                except (AiProviderError, httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                    failures.append(f"{type(exc).__name__}: {exc}"[:200])
                    continue
                parsed = _parse_json_object(text)
                if parsed is None:
                    failures.append(f"{provider}: answer is not a JSON object")
                    continue
                return parsed, provider
        raise AiProviderError("; ".join(failures) or "no AI provider is configured")

    async def ask_json(self, prompt: str, images: Sequence[bytes] = ()) -> tuple[dict[str, Any], str]:
        """One JSON object from the configured providers (same rotation and timeouts as `solve`), with the provider
        that answered. For callers with their own prompt (similar questions, essay grading); raises
        `AiProviderError` when no provider is configured or none gave a JSON object. Never call it inside a DB
        transaction."""
        if not self.has_provider:
            raise AiProviderError("no AI provider is configured")
        return await self._ask(prompt, images)

    def _check_numeric(self, parsed: Mapping[str, Any], value: str | None) -> str | None:
        expr = parsed.get("numeric_expression")
        if self.numeric_checker is None or value is None or not isinstance(expr, str) or not expr.strip():
            return None
        try:
            check = self.numeric_checker(expr, value)
        except Exception as exc:  # the checker is the caller's: a failure is reported, never raised
            return f"UNVERIFIED:CHECK_ERROR_{type(exc).__name__}"
        if getattr(check, "matches", False):
            return "MATCH"
        error = getattr(check, "error", None)
        # Only a number the sandbox computed differently is a mismatch. A check that could not run (no sandbox on
        # this platform, a timeout, an expression it cannot read) proves nothing either way: the answer is kept,
        # flagged `UNVERIFIED`, and the caller's review decides.
        return "MISMATCH" if error in (None, "MISMATCH") else f"UNVERIFIED:{error}"

    async def solve(self, req: SolveRequest) -> SolveResult:
        nodes_by_id = {str(n.id): n for n in req.taxonomy_nodes}
        existing = answer_schema_for(req.item_type, req.existing_answer, options=req.options, max_points=req.max_points)
        warnings: list[str] = []
        if req.existing_answer not in (None, "") and existing is None:
            warnings.append("SOURCE_ANSWER_UNPARSEABLE")

        provider: str | None = None
        ai_error: str | None = None
        votes = self.votes if existing is None and req.item_type in ITEM_TYPES_WITH_KEY else 1
        samples: list[tuple[dict[str, Any], str]] = []
        if req.reading is not None and existing is not None and (req.source_solution or "").strip():
            # the key and the solution are printed, the page was read beforehand: that reading is the one "solve"
            samples.append((dict(req.reading), req.reading_provider or "reading"))
        elif self.has_provider:
            prompt = build_prompt(req)

            async def one_solve() -> tuple[dict[str, Any], str] | str:
                try:
                    return await self._ask(prompt, req.images)
                except AiProviderError as exc:
                    return str(exc)

            for outcome in await asyncio.gather(*(one_solve() for _ in range(votes))):
                if isinstance(outcome, str):
                    ai_error = outcome
                    log.warning("ai_solver: every provider failed: %s", outcome)
                else:
                    samples.append(outcome)
        else:
            ai_error = "no AI provider is configured"
            _warn_no_provider_once()

        # each independent solve gives one candidate key (a number its own expression does not reproduce is dropped)
        candidates: list[tuple[dict[str, Any] | None, dict[str, Any], str, str | None]] = []
        for sample, sample_provider in samples:
            sample_schema = answer_schema_for(
                req.item_type, sample.get("answer"), options=req.options, max_points=req.max_points
            )
            sample_check = None
            if req.item_type == "SHORT_NUMERIC" and sample_schema is not None:
                sample_check = self._check_numeric(sample, sample_schema["value"])
                if sample_check not in (None, "MATCH"):
                    warnings.append(f"NUMERIC_CHECK_{sample_check}")
                    if sample_check == "MISMATCH":
                        sample_schema = None
            candidates.append((sample_schema, sample, sample_provider, sample_check))

        tally = Counter(_canonical_key(c[0]) for c in candidates if c[0] is not None)
        ai_schema: dict[str, Any] | None = None
        numeric_check = None
        parsed: dict[str, Any] | None = samples[0][0] if samples else None
        if tally:
            winner, top = tally.most_common(1)[0]
            chosen = next(c for c in candidates if c[0] is not None and _canonical_key(c[0]) == winner)
            ai_schema, parsed, provider, numeric_check = chosen
            valid = sum(tally.values())
            if votes == 1:
                confidence = "AI_SINGLE"
            elif top == votes:
                confidence = "AI_CONSENSUS"
            elif top >= 2 and top * 2 > valid:
                confidence = "AI_MAJORITY"
            else:
                confidence = "AI_SPLIT"
            if votes > 1 and top < valid:
                warnings.append(f"AI_SOLVES_DISAGREE:{'|'.join(sorted(tally))}")
        else:
            confidence = "NONE"
            provider = samples[0][1] if samples else None
        key_votes = tuple(_canonical_key(c[0]) for c in candidates if c[0] is not None)

        conflict = existing is not None and ai_schema is not None and existing != ai_schema
        if conflict:
            warnings.append("AI_DISAGREES_WITH_SOURCE_KEY")
        if existing is not None:
            schema, answer_source, confidence = existing, "EXISTING", "FILE"
        elif ai_schema is not None:
            schema, answer_source = ai_schema, "AI"
        else:
            schema, answer_source = None, "NONE"
        # Measured on a real paper: the solves agreed and were wrong on 4 of 9 wrong true/false and numeric keys. So an
        # AI key for those two types always goes to a teacher; a multiple-choice key only when the solves split.
        needs_review = (
            answer_source == "AI"
            and (
                req.item_type in VOTING_ITEM_TYPES
                or confidence == "AI_SPLIT"
                or numeric_check not in (None, "MATCH")
            )
        ) or conflict  # the printed key still wins, but a teacher looks at it (an underline can be the wrong option)

        topic_id: uuid.UUID | None = None
        topic_source = "NONE"
        if parsed is not None and str(parsed.get("taxonomy_node_id")) in nodes_by_id:
            topic_id, topic_source = nodes_by_id[str(parsed["taxonomy_node_id"])].id, "AI"
        else:
            guess = keyword_topic(req.stem_text, req.taxonomy_nodes)
            if guess is not None:
                topic_id, topic_source = guess.id, "KEYWORD"

        difficulty = DEFAULT_DIFFICULTY
        if parsed is not None and str(parsed.get("difficulty_level", "")).upper() in DIFFICULTY_LEVELS:
            difficulty = str(parsed["difficulty_level"]).upper()
        steps = parsed.get("solution_steps") if parsed is not None else None
        stem_latex, options_latex = None, ()
        if req.images or req.reading is not None:  # the reading made beforehand, else the first complete solve
            readings = [(dict(req.reading), None)] if req.reading is not None else []
            for sample, _ in readings + ([(parsed, None)] if parsed is not None else []) + samples:
                stem_latex, options_latex = _read_transcription(sample, req)
                if stem_latex:
                    break

        unresolved = None
        if schema is None and req.item_type in ITEM_TYPES_WITH_KEY | {"ESSAY"}:
            unresolved = "NO_ANSWER: the source has no usable key and the AI gave no valid answer" + (
                f" ({ai_error})" if ai_error else ""
            )
        solved: Any = None
        if schema is not None:
            solved = (
                schema.get("correct_option") or schema.get("statements") or schema.get("value") or schema.get("rubric")
            )
        return SolveResult(
            answer_schema=schema,
            solved_answer=solved,
            solution_steps=str(steps).strip() if isinstance(steps, str) and steps.strip() else None,
            difficulty_level=difficulty,
            taxonomy_node_id=topic_id,
            answer_source=answer_source,
            topic_source=topic_source,
            provider=provider,
            numeric_check=numeric_check,
            answer_conflict=conflict,
            unresolved_reason=unresolved,
            warnings=tuple(warnings),
            stem_latex=stem_latex,
            options_latex=options_latex,
            key_confidence=confidence,
            key_votes=key_votes,
            needs_review=needs_review,
        )
