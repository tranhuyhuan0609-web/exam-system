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
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Protocol

import httpx

from app.config import Settings, get_settings
from app.domain.latex import heal_broken_math_delimiters, heal_physics_and_vectors, repair_latex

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
_AUTH_DEAD = frozenset({401, 403})
_BUSY = frozenset({429, 500, 502, 503, 504})  # the key / model is busy now, it may answer a moment later
# A key that answered 429 (quota) or 503 (overloaded) is tried last for a while, so parallel calls spread over the
# keys that are free instead of all hitting the same one. It is never dropped: when every key is cooling down the
# least recently limited one is tried after a short wait, so no answer is lost to the rotation.
_COOLDOWN_SECONDS = {429: 20.0, 503: 5.0}
_DAILY_COOLDOWN_SECONDS = 1800.0
_DAILY_QUOTA_RE = re.compile(
    r"(?:free_tier_requests|requests\s+per\s+day|per\s*day|PerDay|daily\s+limit|please\s+retry\s+in\s+\d+h)",
    re.IGNORECASE,
)
_COOLDOWN_WAIT_CAP = 1.5
_BUSY_RETRY_SECONDS = 1.5  # the last free key that was busy is retried once after this pause (as before)


def _is_daily_quota_429(response: httpx.Response) -> bool:
    """True when a 429 body explicitly reports an exhausted daily quota (avoids hammering dead keys every call)."""
    try:
        return bool(_DAILY_QUOTA_RE.search(response.text))
    except Exception:
        return False
_POOL_LIMITS = httpx.Limits(max_connections=64, max_keepalive_connections=32)
MIN_SOLVE_CONCURRENCY, MAX_SOLVE_CONCURRENCY = 4, 16
MIN_READ_CONCURRENCY, MAX_READ_CONCURRENCY = 2, 6
MIN_INFLIGHT_REQUESTS, MAX_INFLIGHT_REQUESTS = 8, 16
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
    code_path: str = ""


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
    difficulty_hint: str | None = None  # optional context from source folder (e.g. "VD", "VDC", "NB")
    topic_lock: bool = False  # when True, fall back to the scoped topic subtree root instead of None
    # The caller's own rule says this question computes a value (`gate_rules.is_computation`): its printed key is
    # only published unseen when an independent AI solve agrees with it, so the printed-key fast path is not taken.
    needs_independent_solve: bool = False
    ole_equations: bool = False  # a Word file whose MathType formulas are absent from its text: never "clean"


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
        '- "answer": đáp án em tự giải được: chữ cái A–D, chuỗi 4 ký tự Đ/S cho các ý a–d, một con số, hoặc null;\n'
        '- "difficulty_level": phân loại chính xác mức độ từng câu theo GDPT 2018 (KHÔNG đoán theo tên file): '
        '"NB" (Nhận biết: nhớ công thức/định nghĩa/tính chất SGK, đọc trực tiếp BBT/đồ thị/bảng số liệu, '
        'thế số 1 bước), '
        '"TH" (Thông hiểu: biến đổi 1–2 bước cơ bản, giải PT/BPT/tính toán chuẩn, xét dấu/đơn điệu hàm '
        'tường minh, Đúng/Sai hoặc đếm mệnh đề ở mức trung bình), '
        '"VD" (Vận dụng: phối hợp nhiều bước, bài toán thực tế nhiều dữ kiện, quy hoạch tuyến tính, tìm '
        'tham số m mức vừa, Đúng/Sai có 2+ ý chứng minh/tham số), '
        '"VDC" (Vận dụng cao: biện luận tham số phức tạp, cực trị hàm hợp/hàm ẩn kiểu |f(u(x)+m)| hoặc '
        "f'(g(x)), tối ưu sâu, HSG).\n"
        'Trả về DUY NHẤT một JSON: {"items": [{"index": <số index>, "stem_latex": "...", "options_latex": ["..."], '
        '"answer": "...", "difficulty_level": "NB|TH|VD|VDC"}]}',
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
_CID_GLYPH_RE = re.compile(r"\(cid:\d+\)")
_TRAILING_KEY_TAIL_RE = re.compile(
    r"\n*\s*(?:Đáp\s*(?:án|số)|Kết\s*quả|Trả\s*lời|Hướng\s*dẫn\s*giải|Lời\s*giải)\s*:[\s\S]*$",
    re.IGNORECASE,
)
_LATEX_NUMBERED_COMMAND_RE = re.compile(r"\\[a-zA-Z]+")
_LEADING_Q_LABEL_RE = re.compile(r"^\s*(?:Câu|Bài)\s+\d+\s*[.:]\s*", re.IGNORECASE)
_BLANK_PLACEHOLDER_LAYER_RE = re.compile(r"^[\s.,;…_\\\-/()]+$")


def digits_agree(text_layer: str, latex: str) -> bool:
    """The model's LaTeX holds the same digits as the text layer, whatever their order: a broken text layer keeps the
    digits of a formula (it loses their layout), so a digit that appears or vanishes is a misreading to review.
    Empty scans, bare ellipsis/punctuation placeholders (`'…'`), leading `Câu N.` / `(SGK...)` / `[Mức độ ...]` tags,
    trailing leaked answer keys (`Đáp án: ...`), corrupt `(cid:...)` glyphs, and recovered broken-fraction/formula
    holes are handled without false alarms."""
    raw_layer = text_layer or ""
    if _CID_GLYPH_RE.search(raw_layer):
        return True
    stripped_tail = _TRAILING_KEY_TAIL_RE.sub("", _FIG_TAG_RE.sub(" ", raw_layer))
    cleaned_src = _SOURCE_PREFIX_TAG_RE.sub("", stripped_tail)
    layer_text = _LEADING_Q_LABEL_RE.sub("", cleaned_src).strip()
    if not layer_text or _BLANK_PLACEHOLDER_LAYER_RE.fullmatch(layer_text):
        return True
    cleaned_latex = _LEADING_Q_LABEL_RE.sub("", latex or "")
    layer = sorted(re.findall(r"\d", layer_text))
    read = sorted(re.findall(r"\d", _LATEX_NUMBERED_COMMAND_RE.sub(" ", cleaned_latex)))
    if layer == read:
        return True
    # When the source layer dropped formulas/numerators (`y = .`) or split stacked PDF fractions,
    # Vision recovering all original digits plus the missing ones is valid recovery, not drift.
    # Glyph artefacts (`uuur` arrows, `s i n`, `¡`) garble a formula but keep its digits: they alone never excuse
    # a digit the model added, so they are removed before asking whether the layer lost digits.
    without_glyphs = _TEXT_LAYER_ARTEFACT_RE.sub(" ", layer_text)
    broken_pdf_math = bool(
        _MISSING_FORMULA_HOLE_RE.search(without_glyphs)
        or text_layer_artefacts(without_glyphs)
        or ("\n" in layer_text and looks_mathematical(cleaned_latex))
    )
    if broken_pdf_math and len(read) >= len(layer):
        layer_cnt = Counter(layer)
        read_cnt = Counter(read)
        if all(read_cnt[d] >= cnt for d, cnt in layer_cnt.items()):
            return True
    return False


@dataclass(frozen=True, slots=True)
class SolveResult:
    answer_schema: dict[str, Any] | None  # the C01 answer schema of the item type, None when unresolved
    solved_answer: Any  # "B", {"a": True, ...}, "2.5", or the ESSAY rubric text
    solution_steps: str | None
    difficulty_level: str
    taxonomy_node_id: uuid.UUID | None
    answer_source: str  # EXISTING | AI | NONE
    topic_source: str  # AI | KEYWORD | SCOPE (the only topic of the file) | NONE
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
    # the expression of the chosen solve, kept only when the sandbox reproduced its number (`numeric_check == MATCH`):
    # the gate can check it again against the stored key without another AI call
    numeric_expression: str | None = None
    # the same expression when the sandbox did NOT reproduce the number (MISMATCH or UNVERIFIED:*): never trusted by the
    # gate, kept only so the GATE-08 measurement (`app.cli eval-sympy`) counts every checked solve, not just the matches
    numeric_expression_attempted: str | None = None
    needs_review: bool = False  # the key is the AI's and not safe to publish unseen: a teacher should confirm it

    @property
    def resolved(self) -> bool:
        return self.answer_schema is not None


class NumericChecker(Protocol):
    """`quality.public.verify_numeric_answer`'s shape: (expression, source answer) -> object with `.matches`."""

    def __call__(self, expr: str, source_answer: str) -> Any: ...


async def _pause(seconds: float) -> None:
    """The only wait of the key rotation (tests replace it to prove a free key is used without waiting)."""
    await asyncio.sleep(seconds)


def _key_count(settings: Settings) -> int:
    return len(settings.gemini_api_key_list) or len(settings.groq_api_key_list)


def solve_concurrency(settings: Settings) -> int:
    """Questions solved at once while importing: `AI_SOLVE_CONCURRENCY` when set, else two per key (Gemini keys, or
    Groq keys without Gemini), between 4 and 16. Only the speed changes: every question still gets all its votes."""
    override = int(getattr(settings, "ai_solve_concurrency", 0) or 0)
    if override > 0:
        return override
    return min(MAX_SOLVE_CONCURRENCY, max(MIN_SOLVE_CONCURRENCY, _key_count(settings) * 2))


def read_concurrency(settings: Settings) -> int:
    """`read_many` batches (up to `READ_BATCH` pictures each, Gemini only) read at once: `AI_READ_CONCURRENCY` when
    set, else one per two Gemini keys, between 2 and 6 (a picture batch is heavy on tokens per minute)."""
    override = int(getattr(settings, "ai_read_concurrency", 0) or 0)
    if override > 0:
        return override
    return min(MAX_READ_CONCURRENCY, max(MIN_READ_CONCURRENCY, len(settings.gemini_api_key_list) // 2))


def inflight_concurrency(settings: Settings) -> int:
    """Max concurrent provider HTTP calls across all parallel `solve`/vote tasks on one `AiSolver`."""
    override = int(getattr(settings, "ai_max_inflight_requests", 0) or 0)
    if override > 0:
        return override
    return min(MAX_INFLIGHT_REQUESTS, max(MIN_INFLIGHT_REQUESTS, _key_count(settings) * 2))


class AiProviderError(RuntimeError):
    """Every configured provider failed (or none is configured)."""


# --- normalisation (pure) ------------------------------------------------------------------------------------------


def _strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


_TOPIC_FILLER_WORDS = frozenset({"dang", "cua", "cac", "bai", "toan"})
_TOPIC_SYNONYMS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (
        frozenset({"min", "max", "gtln", "gtnn"}),
        frozenset({"gtln", "gtnn", "min", "max", "gia", "tri", "lon", "nho", "nhat"}),
    ),
    (frozenset({"lon", "nhat"}), frozenset({"gtln", "gtnn", "min", "max"})),
    (frozenset({"nho", "nhat"}), frozenset({"gtln", "gtnn", "min", "max"})),
    (frozenset({"newton", "niuton"}), frozenset({"newton", "niuton"})),
)


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", _strip_accents(text).lower()) if len(w) >= 3}


def _topic_vocab(node: TaxonomyHint) -> set[str]:
    vocab = _words(" ".join((node.name, node.code.replace("_", " "), *node.aliases))) - _TOPIC_FILLER_WORDS
    expanded = set(vocab)
    for triggers, additions in _TOPIC_SYNONYMS:
        if vocab & triggers:
            expanded.update(additions)
    return expanded


def _score_topic_nodes(stem_text: str, nodes: Sequence[TaxonomyHint]) -> list[tuple[float, TaxonomyHint]]:
    stem = _words(stem_text) - _TOPIC_FILLER_WORDS
    scored: list[tuple[float, TaxonomyHint]] = []
    for node in nodes:
        vocab = _topic_vocab(node)
        if not vocab:
            continue
        overlap = len(stem & vocab)
        if overlap:
            scored.append((overlap / len(vocab), node))
    scored.sort(key=lambda s: s[0], reverse=True)
    return scored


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
        word_norm = re.sub(r"\bĐÚNG\b", "Đ", value.strip().upper())
        word_norm = re.sub(r"\b(?:DUNG|TRUE)\b", "T", word_norm)
        word_norm = re.sub(r"\b(?:SAI|FALSE)\b", "S", word_norm)
        compact = re.sub(r"[\s,;.\-:/|()]+", "", word_norm)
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
        if (
            not rubric
            or re.fullmatch(
                r"(?:(?:chọn|đáp\s*án|phương\s*án|câu|đúng|là)\s+)*(?:[:\-]\s*)?[A-H](?:\s*\.)?",
                rubric,
                re.IGNORECASE,
            )
            or re.search(r"(?:^|\s)A\s*\.\s+\S.+\sB\s*\.\s+\S", rubric, re.DOTALL)
        ):
            return None
        return {"rubric": rubric, "max_points": max(0.25, float(max_points))}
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


def clear_keyword_topic(stem_text: str, nodes: Sequence[TaxonomyHint]) -> TaxonomyHint | None:
    """The single node of `nodes` (or the only node) the stem's words point to without a tie, else None."""
    if len(nodes) == 1:
        return nodes[0]
    scored = _score_topic_nodes(stem_text, nodes)
    if not scored or (len(scored) > 1 and scored[1][0] >= scored[0][0]):
        return None
    return scored[0][1]


FAST_PATH_MIN_SOLUTION_CHARS = 12
FAST_PATH_ITEM_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "ESSAY"})
_PRIVATE_USE_RE = re.compile("[\ue000-\uf8ff\ufffd]")  # Symbol/Wingdings glyphs and replacement marks
_MATH_SEGMENT_RE = re.compile(r"\$\$.*?\$\$|\$[^$]*\$", re.DOTALL)


def text_is_clean(text: str) -> bool:
    """A text that can be stored as it is: no font debris, no formula that fell apart, every `$` paired, and no
    formula left outside `$...$` (a bare `x2 + 1` of a PDF text layer may have lost its exponent)."""
    t = text or ""
    if _PRIVATE_USE_RE.search(t) or text_layer_artefacts(t) or "[[FIG_" in t:
        return False
    if t.replace("\\$", "").count("$") % 2:
        return False
    return not looks_mathematical(_MATH_SEGMENT_RE.sub(" ", t))


def printed_key_fast_path(req: SolveRequest, existing: Mapping[str, Any] | None) -> bool:
    """The source prints a key and a worked solution, and its text is clean: nothing is left to solve or to read."""
    solution = (req.source_solution or "").strip()
    return (
        existing is not None
        and req.reading is None
        and req.item_type in FAST_PATH_ITEM_TYPES
        and not req.needs_independent_solve
        and not req.ole_equations
        and len(solution) >= FAST_PATH_MIN_SOLUTION_CHARS
        and all(text_is_clean(t) for t in (req.stem_text, solution, *(o for _, o in req.options)))
    )


def build_classify_prompt(req: SolveRequest) -> str:
    """The light call of the fast path: the key and the solution are printed, only the topic and the level are asked."""
    options = "\n".join(f"{k}. {t}" for k, t in req.options) or "(không có phương án)"
    topics = "\n".join(f"- {n.id} | {n.code} | {n.name}" for n in req.taxonomy_nodes[:200]) or "(không có danh sách)"
    return (
        "Bạn là giáo viên THPT Việt Nam. Câu hỏi dưới đây đã có đáp án và lời giải in sẵn: KHÔNG giải lại. "
        "Chỉ phân loại chủ đề (dạng) và mức độ GDPT 2018 (NB nhận biết, TH thông hiểu, VD vận dụng, VDC vận dụng "
        "cao), trả về MỘT đối tượng JSON.\n"
        f"Loại câu: {req.item_type}\nĐề bài:\n{req.stem_text}\nPhương án:\n{options}\n"
        f"Lời giải in sẵn:\n{(req.source_solution or '').strip()[:1500]}\n"
        f"Danh sách chủ đề (id | mã | tên):\n{topics}\n"
        'JSON cần có: {"difficulty_level": "NB"|"TH"|"VD"|"VDC", "taxonomy_node_id": "<id trong danh sách hoặc null>"}'
    )


def keyword_topic(stem_text: str, nodes: Sequence[TaxonomyHint]) -> TaxonomyHint | None:
    """The node whose name / code / aliases share the most words with the stem (None when none shares one)."""
    scored = _score_topic_nodes(stem_text, nodes)
    return None if not scored else scored[0][1]


# LaTeX commands that start with a letter JSON also reads as an escape (`\frac` is form feed + "rac"): always LaTeX.
_LATEX_AS_ESCAPE = (
    r"(?:frac|theta|text|tan|times|tau|beta|bar|begin|binom|neq|nabla|rho|right|rm|tilde|triangle|therefore"
    r"|forall|rangle|bigl|bigr|boldsymbol)\b"
)
# Match `\\` pairs first in a single left-to-right pass so valid `\\cdot`/`\\frac` never turn into `\\\cdot`.
_ESCAPE_TOKEN_RE = re.compile(rf'\\\\|\\(?!["\\/bfnrt]|u[0-9a-fA-F]{{4}})|\\(?={_LATEX_AS_ESCAPE})')


def _repair_latex_backslashes(raw: str) -> str:
    return _ESCAPE_TOKEN_RE.sub(lambda m: m.group(0) if m.group(0) == "\\\\" else "\\\\", raw)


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
            '"numeric_expression": "<biểu thức số học/SymPy thuần túy cho ra số đó, KHÔNG dùng Python len/range/for>"'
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
    rubric = (
        "Thang mức độ GDPT 2018 (difficulty_level — đánh giá độc lập theo nội dung TỪNG câu và phương án/ý): "
        "NB = Nhận biết (nhớ định nghĩa/công thức/định luật, đọc trực tiếp khoảng đồng biến/nghịch biến/cực trị/GTLN "
        "từ BBT hoặc đồ thị, nhận diện dạng đồ thị quen thuộc, tìm hình chiếu vuông góc lên trục/mặt phẳng Oxyz, "
        "phủ định đơn giản, thế số 1 phép tính); "
        "TH = Thông hiểu (biến đổi 1–2 bước, xác định dấu hệ số a, b, c, d từ đồ thị/BBT, giải PT/BPT chuẩn SGK, "
        "tính lượng giác/đạo hàm/độ lệch chuẩn nhiều giá trị, đếm/xét mệnh đề cơ bản); "
        "VD = Vận dụng (kết hợp nhiều bước/dữ kiện, bài toán thực tế, quy hoạch tuyến tính GTLN/GTNN, "
        "Đúng/Sai có chứng minh/tham số vừa); "
        "VDC = Vận dụng cao (biện luận tham số phức tạp, cực trị hàm hợp/hàm ẩn kiểu |f(x)+m| hay f'(g(x)), "
        "tối ưu nhiều bước sâu, HSG). "
        "Ví dụ: câu có tham số m trong hàm hợp/giá trị tuyệt đối không bao giờ là NB; câu chỉ đọc BBT hoặc "
        "hình chiếu Oxyz cơ bản là NB.\n"
    )
    return (
        "Bạn là giáo viên THPT Việt Nam, giỏi đúng môn của đề. Giải câu hỏi sau, chỉ trả về MỘT đối tượng JSON, "
        "không giải thích ngoài JSON.\n"
        f"{reading}"
        "Cách giải: tóm tắt dữ kiện, đổi đơn vị về SI, viết công thức, thay số, tính cẩn thận từng phép tính số rồi mới "  # noqa: E501
        "chốt đáp án; với câu trắc nghiệm hãy so kết quả với từng phương án. Công thức trong lời giải đặt trong $...$.\n"  # noqa: E501
        f"{rubric}"
        f"Loại câu: {req.item_type}\nĐề bài:\n{req.stem_text}\nPhương án:\n{options}\n"
        f"{printed_solution}"
        f"Danh sách chủ đề (id | mã | tên):\n{topics}\n"
        "JSON cần có: {"
        f"{transcribe}{shape}, "
        '"solution_steps": "<lời giải chi tiết>", "difficulty_level": "NB"|"TH"|"VD"|"VDC", '
        '"taxonomy_node_id": "<id trong danh sách hoặc null>"}'
    )


_WRAPPED_LITERAL_NEWLINE_SUBITEM_RE = re.compile(r"\$\s*\\n([a-kA-K1-9])\s*\$(?=[.)])")
_LITERAL_NEWLINES_RE = re.compile(
    r"(?:\\n)+(?=[a-kA-K1-9][.)]|[^a-z])"
)  # "\n" written as two characters (including \na., \nb), \ni), \nk)) while preserving \neq \nu \nabla \notin
# Preserve double-backslash row breaks (`\\ 2x` inside `\begin{cases}` / `\begin{matrix}`) while repairing `\ cm`
_SPACE_AFTER_BSLASH_RE = re.compile(r"(?<!\\)\\ (?=[a-hA-H]\)|[a-zA-ZÀ-ỹ0-9(])")
_TRIPLE_BSLASH_CMD_RE = re.compile(r"(?<!\\)\\{3}(?=[A-Za-z])")
_SOURCE_PREFIX_TAG_RE = re.compile(
    r"^\s*(?:"
    r"\(\s*(?:MĐ|Mã\s*đề|Đề|Trích\s*đề|SBT|SGK|CTST|CD|KNTT|THPT|QG|MH|SGD|TN)(?:[^)]{0,60})\)\s*[-–:.]*\s*"
    r"|\[\s*(?:Mức\s*độ|MĐ|NB|TH|VD|VDC|SBT|SGK)[^\]]{0,45}\]\s*[-–:.]*\s*"
    r"|(?:PHẦN\s+[A-Z]\.\s*BÀI\s+TẬP[^\n]{0,80}\n+\s*)?"
    r"(?:DẠNG\s+\d+(?:\.\d+)?\s*[.:]\s*[^\n]{3,90}\n+\s*)"
    r")+",
    re.IGNORECASE,
)
_FIGURE_TAG_RE = re.compile(r"[ \t]*\[\[FIG_P\d+_\d+\]\][ \t]*")
_PICTURE_ENV_RE = re.compile(
    r"\\begin\{(?:tikz)?picture\}(?:\([^)]*\))?(?:[\s\S]*?\\end\{(?:tikz)?picture\})?", re.I
)
_TRAILING_RESULT_RE = re.compile(
    r"\n*\s*(?:(?:Kết\s*quả|Trả\s*lời|Đáp\s*số)\s*:\s*\.{0,5}|DẠNG\s+\d+(?:\.\d+)?\s*[.:]\s*[^\n]{3,100})\s*$",
    re.I,
)
_MATH_HINT_RE = re.compile(r"\\(?:[A-Za-z]+|[{}])|[A-Za-z0-9)}]\s*[_^]\s*[\w{(]")  # `\int`, `\{...\}`, `x^2`
_PROSE_WORD_RE = re.compile(r"[^\W\d_]*[^\x00-\x7f][^\W\d_]*")  # a word with a non-ASCII letter: Vietnamese prose
_DOLLAR_SEGMENT_RE = re.compile(r"\$([^$]+)\$")
_SLASH_DIGIT_RE = re.compile(r"(?<!\\)\\(?=\d)")  # `\6`: a backslash no LaTeX command starts


def _repair_latex_json_escapes(text: str) -> str:
    """Recover LaTeX commands mangled when a model wrote single backslashes in JSON strings."""
    text = _WRAPPED_LITERAL_NEWLINE_SUBITEM_RE.sub(r"\n\1", text)
    text = text.replace("\\\x0c", "\\f").replace("\x0c", "\\f")
    text = text.replace("\\\x08", "\\b").replace("\x08", "\\b")
    text = re.sub(r"\\+\t(?=(?:ext|imes|heta|an|au|op|riangle|ilde|frac|o\b))", r"\\t", text)
    text = re.sub(r"\t(?=(?:ext|imes|heta|an|au|op|riangle|ilde|frac|o\b))", r"\\t", text)
    text = re.sub(r"\\+\r(?=(?:ight|ho|angle))", r"\\r", text)
    text = re.sub(r"\r(?=(?:ight|ho|angle))", r"\\r", text)
    text = re.sub(r"\\+\n(?=(?:rac|orall|rom)\b)", r"\\f", text)
    return re.sub(r"\\[ \t]+(?=(?:text|times|frac|sqrt|left|right)\b)", r"\\", text)


_VIET_WORD_RE = re.compile(r"\b[^\W\d_]*[àáâãèéêìíòóôõùúýăđĩũơư\u1ea0-\u1ef9][^\W\d_]*\b", re.IGNORECASE)
_DISPLAY_MATH_RE = re.compile(r"\$\$[\s\S]+?\$\$")
_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$")
_INLINE_ENV_RE = re.compile(r"\\begin\{([a-zA-Z*]+)\}[\s\S]*?\\end\{\1\}")
_OUTSIDE_TEXT_CMD_RE = re.compile(r"\\text\{([^{}]*)\}")


def _mask_math_spans(text: str, *, pattern: re.Pattern[str] = _MATH_SPAN_RE) -> tuple[str, list[str]]:
    spans: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        spans.append(m.group(0))
        return f"\x00M{len(spans) - 1}\x00"

    return pattern.sub(_stash, text), spans


def _unmask_math_spans(text: str, spans: list[str]) -> str:
    return re.sub(r"\x00M(\d+)\x00", lambda m: spans[int(m.group(1))], text)


def _strip_braced_groups(text: str) -> str:
    """Replace top-level `{...}` groups with spaces of equal span positions or blank placeholders."""
    out: list[str] = []
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in "{}":
            out.append("  " if depth > 0 else text[i : i + 2])
            i += 2
            continue
        if ch == "{":
            depth += 1
            out.append(" ")
        elif ch == "}" and depth > 0:
            depth -= 1
            out.append(" ")
        else:
            out.append(" " if depth > 0 else ch)
        i += 1
    return "".join(out)


def _repair_brace_splitting_dollars(text: str) -> str:
    """Fix `$` inside `{...}` braces (e.g. `\\text{ chia$ hết cho }`) and balance outer `$`."""
    masked, display_spans = _mask_math_spans(text, pattern=_DISPLAY_MATH_RE)
    out: list[str] = []
    in_math = False
    depth = 0
    i = 0
    n = len(masked)
    while i < n:
        ch = masked[i]
        if ch == "\\" and i + 1 < n and masked[i + 1] in ("$", "{", "}"):
            out.append(masked[i : i + 2])
            i += 2
            continue
        if in_math:
            if ch == "{":
                depth += 1
                out.append(ch)
            elif ch == "}" and depth > 0:
                depth -= 1
                out.append(ch)
            elif ch == "$":
                if depth > 0:
                    # Drop premature `$` inside unclosed `{...}` braces so the brace group finishes inside math.
                    i += 1
                    continue
                in_math = False
                out.append(ch)
            else:
                out.append(ch)
        else:
            if ch == "$":
                in_math = True
                depth = 0
            out.append(ch)
        i += 1
    if in_math and depth == 0:
        # Re-close at the end (keeping any single trailing sentence period outside math).
        joined = "".join(out)
        if joined.endswith("."):
            joined = joined[:-1] + "$."
        else:
            joined += "$"
        return _unmask_math_spans(joined, display_spans)
    return _unmask_math_spans("".join(out), display_spans)


def _scan_latex_cmd_end(text: str, start: int) -> int:
    """Given `text[start] == '\\\\'`, return index right after `\\cmd` + optional `[...]` / `{...}` arguments."""
    i = start + 1
    n = len(text)
    while i < n and text[i].isalpha():
        i += 1
    while i < n:
        j = i
        while j < n and text[j] == " ":
            j += 1
        if j < n and text[j] in "{[":
            close_ch = "}" if text[j] == "{" else "]"
            open_ch = text[j]
            depth = 1
            k = j + 1
            while k < n and depth > 0:
                if text[k] == "\\" and k + 1 < n:
                    k += 2
                    continue
                if text[k] == open_ch:
                    depth += 1
                elif text[k] == close_ch:
                    depth -= 1
                k += 1
            i = k
            continue
        break
    return i


_BARE_CMD_RE = re.compile(r"\\(?:[A-Za-z]+)")
_MATH_ANCHOR_RE = re.compile(r"\\[A-Za-z]+|[_^=<>≤≥≠±×÷]|\+\s")
_MATH_OPERAND_RE = re.compile(
    r"^(?:\(?[0-9]+(?:[.,][0-9]+)?\)?|\(?[A-Za-z](?:_[A-Za-z0-9{}]+|[0-9]|'[A-Za-z]?)?\)?|[+\-*/=<>≤≥()]+)$"
)


def _tokenize_outside_math(line: str) -> list[str]:
    """Split an unmasked line into tokens keeping brace-balanced `\\cmd{...}` groups intact."""
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] in " \t":
            j = i
            while j < n and line[j] in " \t":
                j += 1
            tokens.append(line[i:j])
            i = j
            continue
        start = i
        while i < n and line[i] not in " \t":
            if line[i] == "\\":
                i = _scan_latex_cmd_end(line, i)
            elif line[i] == "{":
                depth = 1
                i += 1
                while i < n and depth > 0:
                    if line[i] == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if line[i] == "{":
                        depth += 1
                    elif line[i] == "}":
                        depth -= 1
                    i += 1
            else:
                i += 1
        tokens.append(line[start:i])
    return tokens


def _strip_edge_punct(tok: str) -> tuple[str, str, str]:
    """Split `(leading_open_paren, core, trailing_punct)` cleanly while keeping balanced `(...)` intact."""
    lead = ""
    while tok.startswith("(") and tok.count("(") > tok.count(")"):
        lead += "("
        tok = tok[1:]
    trail = ""
    while tok and tok[-1] in ".,;:!?)":
        if tok[-1] == ")" and tok.count("(") >= tok.count(")"):
            break
        trail = tok[-1] + trail
        tok = tok[:-1]
    return lead, tok, trail


def _is_math_token(tok: str, *, active: bool) -> bool:
    if "\x00M" in tok:
        return False
    _lead, core, _trail = _strip_edge_punct(tok)
    if not core:
        return False
    if "\\" in core or "^" in core or "_" in core or any(c in core for c in "=<>≤≥±×÷"):
        return True
    if active and _MATH_OPERAND_RE.fullmatch(core):
        return True
    return False


def _is_left_operand(tok: str) -> bool:
    if "\x00M" in tok or not tok.strip():
        return False
    _lead, core, trail = _strip_edge_punct(tok)
    if trail or not core:
        return False
    return bool(_MATH_OPERAND_RE.fullmatch(core))


def _wrap_bare_latex_outside_math(text: str) -> str:
    """Wrap any bare LaTeX formulas (`\\begin{cases}...\\end{cases}`, `\\frac{a}{b}`, `\\varphi = 20^\\circ`,
    `P = \\tan a + \\cot a`, `356 \\le N \\le 365`, `a^\\circ`) that sit outside `$...$` delimiters."""
    if not text:
        return text
    masked, spans = _mask_math_spans(text)

    # 1. Multi-token environments like `\begin{cases}...\end{cases}` outside math.
    def _wrap_env(m: re.Match[str]) -> str:
        spans.append(f"${m.group(0)}$")
        return f"\x00M{len(spans) - 1}\x00"

    masked = _INLINE_ENV_RE.sub(_wrap_env, masked)

    # 2. Unwrap stray `\text{...}` sitting outside math delimiters so plain Vietnamese renders normally.
    masked = _OUTSIDE_TEXT_CMD_RE.sub(lambda m: m.group(1), masked)

    if "\\" not in masked and "^" not in masked and "_" not in masked:
        return _unmask_math_spans(masked, spans)

    # 3. Line-by-line brace-aware token grouping around LaTeX commands, subscripts/superscripts, and relations.
    rebuilt_lines: list[str] = []
    for line in masked.split("\n"):
        if "\\" not in line and "^" not in line and "_" not in line:
            rebuilt_lines.append(line)
            continue
        toks = _tokenize_outside_math(line)
        out_toks: list[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if not _is_math_token(t, active=False):
                out_toks.append(t)
                i += 1
                continue
            # Pull in immediate left operand + space (e.g. "356 \le", "P = \tan") when non-punctuation.
            lead_prefix = ""
            if len(out_toks) >= 2 and out_toks[-1].isspace() and _is_left_operand(out_toks[-2]):
                # Pull multiple left operands/operators if chained (e.g. "P", " ", "=")
                pulled: list[str] = []
                while len(out_toks) >= 2 and out_toks[-1].isspace() and _is_left_operand(out_toks[-2]):
                    sp = out_toks.pop()
                    op = out_toks.pop()
                    pulled = [op, sp] + pulled
                if pulled:
                    lead_l, core_l, _ = _strip_edge_punct(pulled[0])
                    pulled[0] = core_l
                    lead_prefix = lead_l
                    chunk_parts = pulled + [t]
                else:
                    chunk_parts = [t]
            else:
                chunk_parts = [t]
            i += 1
            # Extend right across space + math/operand tokens (stopping before sentence punctuation or prose).
            while i < len(toks):
                if toks[i].isspace():
                    if i + 1 < len(toks) and _is_math_token(toks[i + 1], active=True):
                        chunk_parts.append(toks[i])
                        chunk_parts.append(toks[i + 1])
                        nxt_trail = _strip_edge_punct(toks[i + 1])[2]
                        i += 2
                        if nxt_trail:
                            break
                        continue
                    break
                elif _is_math_token(toks[i], active=True):
                    chunk_parts.append(toks[i])
                    nxt_trail = _strip_edge_punct(toks[i])[2]
                    i += 1
                    if nxt_trail:
                        break
                else:
                    break

            joined = "".join(chunk_parts)
            # Strip trailing punctuation from the last token and unbalanced leading '(' from the first.
            l_p, core, r_p = _strip_edge_punct(joined)
            prefix = lead_prefix + l_p
            if core and _MATH_HINT_RE.search(core):
                out_toks.append(f"{prefix}${core}${r_p}")
            else:
                out_toks.append(f"{lead_prefix}{joined}")
        rebuilt_lines.append("".join(out_toks))

    return _unmask_math_spans("\n".join(rebuilt_lines), spans)


def unwrap_prose_math(text: str) -> str:
    """Drop `$...$` around pure Vietnamese prose and repair swallowed Vietnamese sentences inside `$...$`."""
    masked, display_spans = _mask_math_spans(text, pattern=_DISPLAY_MATH_RE)

    def repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        outside_text = _OUTSIDE_TEXT_CMD_RE.sub(" ", inner)
        if len(_PROSE_WORD_RE.findall(outside_text)) >= 2 and not _MATH_HINT_RE.search(outside_text):
            return inner
        viet = list(_VIET_WORD_RE.finditer(outside_text))
        if len(viet) >= 3 or (len(viet) >= 2 and "\\text" not in inner):
            # Pure trailing prose split when no `\text{...}` is sitting inside `$...$`.
            if "\\text" not in inner:
                split_at = viet[0].start()
                head = inner[:split_at].rstrip()
                tail = inner[split_at:].strip()
                if head and not re.search(r"[\\^_{}=<>+\-*/]", tail):
                    return f"${head}$ {tail}"
            # Swallowed prose with math interspersed:
            # drop accidental outer `$...$` and wrap only actual math expressions.
            return _wrap_bare_latex_outside_math(inner)
        return m.group(0)

    repaired = _DOLLAR_SEGMENT_RE.sub(repl, masked)
    return _unmask_math_spans(repaired, display_spans)


_ANY_MATH_SPAN_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$)"
)
_RAW_DECIMAL_COMMA_RE = re.compile(r"(?<!\{)(\d+),(\d+)")


def _brace_decimal_commas_in_math(text: str) -> str:
    """Wrap Vietnamese decimal commas (`$78,71$` -> `$78{,}71$`) inside math spans so KaTeX renders without gaps."""
    return _ANY_MATH_SPAN_RE.sub(lambda m: _RAW_DECIMAL_COMMA_RE.sub(r"\1{,}\2", m.group(0)), text)


def clean_transcription(text: str, *, strip_source_tag: bool = True) -> str:
    """A model's transcription made storable: broken JSON LaTeX escapes (\\f/\\t/\\b/\\r), `\\"` inside `\\text`, and
    literal \\n newlines are repaired, `[[FIG_P1_0]]` placeholders, `(MĐ ...)` / `(SGK ...)` tags, `\\begin{picture}`
    stubs and trailing blank `Kết quả:` labels are stripped, stray backslashes before digits drop, prose inside
    `$...$` leaves math mode, bare formulas outside math mode receive `$...$` delimiters, and decimal commas inside
    math receive `{,}` braces."""
    text = (text or "").replace("\x00", "")
    text = _repair_latex_json_escapes(text)
    text = _TRIPLE_BSLASH_CMD_RE.sub(r"\\", text)
    text = re.sub(r'\\(?=")', "", text)
    text = _LITERAL_NEWLINES_RE.sub(lambda m: "\n" * min(2, len(m.group(0)) // 2), text)
    text = _SPACE_AFTER_BSLASH_RE.sub(" ", text)
    text = _PICTURE_ENV_RE.sub("", text)
    text = _SLASH_DIGIT_RE.sub("", text)
    text = _TRAILING_RESULT_RE.sub("", _FIGURE_TAG_RE.sub(" ", text))
    if strip_source_tag:
        text = _SOURCE_PREFIX_TAG_RE.sub("", text)
    text = heal_broken_math_delimiters(text)
    text = _repair_brace_splitting_dollars(text)
    text = unwrap_prose_math(text)
    text = _wrap_bare_latex_outside_math(text)
    text = heal_physics_and_vectors(text)
    text = _brace_decimal_commas_in_math(text)
    return text.strip()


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
# Signals an OLE/MathType formula vanished silently in plain-text/PDF extraction.
_MISSING_FORMULA_HOLE_RE = re.compile(
    r"(?:\b(?:phương\s+trình|bất\s+phương\s+trình|hệ\s+phương\s+trình|biểu\s+thức"
    r"|hàm\s+số|đoạn|khoảng|tại\s+điểm|thuộc|thoả\s+mãn|thỏa\s+mãn"
    r"|tốc\s+độ\s+góc|tần\s+số\s+góc|vận\s+tốc|gia\s+tốc|tần\s+số|chu\s+kì|bước\s+sóng|cường\s+độ)\s+[.,](?:\s|$)"
    r"|:\s*[.,]\s*(?:\s|$)"
    r"|=\s*(?:[.,](?:\s|$)|(?:đồng|nghịch|có|trên|với|là)\b)"
    r"|(?:Cho|Xét|Tìm|Tính|Khai\s+triển|tồn\s+tại|với\s+mọi|xác\s+định\s+bởi|như\s+sau)\s+[.,;?!](?:\s|$)"
    r"|,\s*,"
    r"|:\s*(?:[a-h]\)\s*){1,6}$"
    r"|\b(?:của|với|tại)\s+:\s*$"
    r"|\b(?:của|chứa|lũy\s+thừa\s+của|hệ\s+số\s+của)\s+(?:của|là|bằng|lớn\s+hơn|nhỏ\s+hơn|trong\s+khai\s+triển)\b"
    r"|\bcó\s+cách\s*[.,]"
    r"|^\s*(?:Giải\s+(?:các|mỗi)?\s*(?:bất\s+)?phương\s+trình\s+sau|Chứng\s+minh\s+rằng|Rút\s+gọn\s+biểu\s+thức|Tính)\s*:\s*(?:\.{2,})?\s*$"
    r"|\b(?:trên|trong|đoạn|khoảng|bằng|tại(?:\s+điểm)?|thuộc)\s{2,}(?:và|thì|nên|khi|để|[.,])"
    r"|\b(?:t́m|dăy|th́|Hăy|măn)\b"
    r"|\b(?:nghịch\s+biến\s+trên|đồng\s+biến\s+trên|đồng\s+biến\s+trên\s+và"
    r"|nghịch\s+biến\s+trên\s+và|tại\s+điểm|hàm\s+số\s+bằng|độ\s+dài\s+đoạn"
    r"|thỏa\s+mãn\s+thì)\s*[.,;]?\s*$"
    r"|[fg]\s*\(\s*[xt]\s*\)\s*=\s*(?:\\l?dots|\\cdots|\.\.\.|…)"
    r"|=\s*(?:\\l?dots|\\cdots|\.\.\.|…)(?:\s|$|[.,;?!])"
    r"|^\s*(?:Khai\s+triển\s+biểu\s+thức|Tìm\s+\S.*?\bđể)\s*\$?\s*(?:\\l?dots|\\cdots|\.\.\.|…)\s*\$?\s*$"
    r"|^\s*(?:Tính|Tìm|Giải|Cho|Rút\s+gọn)\s*:?\s*(?:[a-d]\)\s*[;,]?\s*)+$)",
    re.IGNORECASE,
)


_VALID_LATEX_N_CMDS = frozenset({
    "ne", "neq", "ni", "notin", "not", "nu", "nabla", "natural", "neg", "newline",
    "nexists", "ngeq", "ngeqq", "nleqslant", "nless", "ngtr", "nmid", "nparallel",
    "nsim", "ncong", "nsubseteq", "nsupseteq", "normalsize", "noindent",
    "nolimits", "nonumber", "notag", "nrightarrow", "nleftarrow", "nLeftrightarrow",
    "nRightarrow", "nLeftarrow", "ntriangleleft", "ntriangleright", "nwarrow",
    "nearrow", "num",
})
_LITERAL_BSLASH_N_WORD_RE = re.compile(r"(?<!\\)\\n([A-Za-z]{2,})")
_OCR_GIBBERISH_RE = re.compile(
    r"(?:\b(?:bi[ée]t|todn|toén|téng|duge|huong\s+din)\b|\{[0-9]q\}\*2|¥[a-z=])",
    re.IGNORECASE,
)
_GLUED_TRIG_NO_MATH_RE = re.compile(r"\b[A-Za-z]*(?:sin|cos|tan|cot)[A-Z]\b")
_UNFORMATTED_POWER_RE = re.compile(r"[yfgh](?:\([xt]\))?\s*=\s*[-+−\s\d]*[xt][2-9]\b")
_EMPTY_SUBITEM_RE = re.compile(r"(?m)^\s*[a-dA-D]\s*[).]\s*[.,;:?!]*\s*$")
_DROPPED_MID_FORMULA_SENSITIVE_RE = re.compile(
    r"(?:\b(?:được\s+)?xác\s+định\s+bằng\s+(?=[A-ZÀ-Ỹ][^\W\d_]{2,}\b)"
    r"|,\s+là\s+một\s+(?:điểm|số|hàm\s+số|đường\s+thẳng|mặt\s+phẳng|vectơ|hằng\s+số)\b)"
)
_INCOMPLETE_COLON_STEM_RE = re.compile(
    r"(?:chứng\s+minh|chứng\s+tỏ|rút\s+gọn|giải\s+phương\s+trình)\s*:\s*$",
    re.IGNORECASE,
)


def has_ocr_or_escape_artefacts(text: str) -> bool:
    """True when text contains corrupted literal `\\n<word>` OCR fragments or garbled Vietnamese OCR tokens."""
    t = text or ""
    if _OCR_GIBBERISH_RE.search(t):
        return True
    return any(("n" + m.group(1)) not in _VALID_LATEX_N_CMDS for m in _LITERAL_BSLASH_N_WORD_RE.finditer(t))


def text_layer_artefacts(text: str) -> bool:
    """True when the text layer fell apart (`_TEXT_LAYER_ARTEFACT_RE`, stacked fraction dumps, or un-delimited trig)."""
    t = text or ""
    if (
        _TEXT_LAYER_ARTEFACT_RE.search(t)
        or _MISSING_FORMULA_HOLE_RE.search(t)
        or _DROPPED_MID_FORMULA_SENSITIVE_RE.search(t)
        or _INCOMPLETE_COLON_STEM_RE.search(t.strip())
        or _EMPTY_SUBITEM_RE.search(t)
        or has_ocr_or_escape_artefacts(t)
    ):
        return True
    if re.search(r"(?:^|\s)\d(?:[ \t]+\d){2,}(?:[ \t]*$|\r?\n)", t):
        return True
    return "$" not in t and bool(_GLUED_TRIG_NO_MATH_RE.search(t) or _UNFORMATTED_POWER_RE.search(t))


def looks_mathematical(text: str) -> bool:
    """The text holds a formula, so a broken text layer would show it wrong."""
    return bool(_MATHEMATICAL_RE.search(text or ""))


def ensure_math_delimiters(option: str) -> str:
    """An option the model left as bare LaTeX (an integral, `u_1 = 2; d = 2`) is wrapped in dollar signs, so it
    renders as maths. In a statement that starts with a formula and goes on in words (`M(t) = M_0 t + C với C là ...`)
    only the formula is wrapped (never splitting inside `{...}` braces like `\\text{...}`); any trailing bare LaTeX
    formulas outside existing `$...$` are also wrapped."""
    option = _TRIPLE_BSLASH_CMD_RE.sub(r"\\", _repair_latex_json_escapes(option))
    option = heal_broken_math_delimiters(option)
    option = _repair_brace_splitting_dollars(re.sub(r'\\(?=")', "", option))
    option = unwrap_prose_math(option)
    if "$" in option:
        return _wrap_bare_latex_outside_math(option)
    if not _MATH_HINT_RE.search(option):
        return option
    prose = _PROSE_WORD_RE.search(_strip_braced_groups(option))
    if prose is None:
        return f"${option}$"
    head = option[: prose.start()].rstrip()
    tail = option[prose.start() :]
    if head and _MATH_HINT_RE.search(head):
        return f"${head}$ {_wrap_bare_latex_outside_math(tail)}"
    return _wrap_bare_latex_outside_math(option)


_TF_STEM_INLINE_RE = re.compile(
    r"(?:^|\n)\s*a\)\s*(.+?)\n+\s*b\)\s*(.+?)\n+\s*c\)\s*(.+?)\n+\s*d\)\s*(.+?)\s*$",
    re.DOTALL,
)
_TF_BOILERPLATE_TAIL_RE = re.compile(
    r"\n+\s*(?:Khẳng\s+định\s+Đúng\s+hay\s+Sai\s+cho\s+mỗi\s+ý[^\n]*|Mệnh\s+đề\s*\|[^\n]*)\s*$",
    re.IGNORECASE,
)
_TF_TABLE_BLOCK_RE = re.compile(
    r"\n*\s*\|[^\n]*(?:Khẳng\s+định|Mệnh\s+đề)[^\n]*\|(?:\n\s*\|[^\n]*\|)+",
    re.IGNORECASE,
)


_TF_VERDICT_PREFIX_RE = re.compile(r"^\s*(?:Đúng|Sai)\s*[\.:]", re.IGNORECASE)


def extract_tf_statements_from_stem(stem: str) -> tuple[str, tuple[str, str, str, str]] | None:
    """Split embedded `a) ... b) ... c) ... d) ...` statements out of a CLUSTER_TRUE_FALSE stem."""
    m = _TF_STEM_INLINE_RE.search(stem)
    if m is None:
        return None
    opts = tuple(re.sub(r"\s+", " ", m.group(i)).strip() for i in range(1, 5))
    if not all(opts):
        return None
    if any(re.search(r"(?:^|\s)[e-h]\)\s+", o) for o in opts) or all(_TF_VERDICT_PREFIX_RE.match(o) for o in opts):
        return None
    clean_stem = _TF_BOILERPLATE_TAIL_RE.sub("", stem[: m.start()].rstrip()).strip()
    if len(clean_stem) < 8:
        clean_stem = stem[: m.start()].strip()
    return clean_stem, opts  # type: ignore[return-value]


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
        if isinstance(raw_options, list) and len(raw_options) == len(req.options):
            cleaned = [
                ensure_math_delimiters(
                    clean_transcription(re.sub(r"^\s*[A-Ha-h][.)]\s+", "", str(o)), strip_source_tag=False)
                )
                for o in raw_options
            ]
            norm = [re.sub(r"[\s$]+", "", o).lower() for o in cleaned]
            # Reject hallucinated duplicate MCQ/TF options when distinct choices were transcribed identically.
            if all(cleaned) and (len(cleaned) < 2 or len(set(norm)) == len(norm)):
                options = tuple(cleaned)
    if req.item_type == "CLUSTER_TRUE_FALSE":
        stripped_table_stem = _TF_TABLE_BLOCK_RE.sub("", stem_text).strip()
        if len(stripped_table_stem) >= 8:
            stem_text = stripped_table_stem
        extracted = extract_tf_statements_from_stem(stem_text)
        if extracted is not None:
            stem_text, tf_opts = extracted
            if not options:
                options = tuple(ensure_math_delimiters(o) for o in tf_opts)
    return stem_text, options


# --- the solver------------------------------------------------------------------------------------------------------


def _gemini_thinking_config(raw: str) -> dict[str, Any] | None:
    """Build Gemini `thinkingConfig` for Vision/OCR from `GEMINI_EXTRACT_THINKING` ('0', 'minimal', ...)."""
    val = (raw or "").strip()
    if not val:
        return None
    if val.isdigit():
        return {"thinkingBudget": int(val)}
    return {"thinkingLevel": val.lower()}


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
        self.clock: Callable[[], float] = time.monotonic
        # key rotation: where the next call starts in each (provider, model) pool, and until when a key that
        # answered 429/503 is tried last
        self._next_key: dict[tuple[str, str], int] = {}
        self._cooling_until: dict[tuple[str, str, str], float] = {}
        self._dead_keys: set[tuple[str, str]] = set()
        self._provider_next_at: dict[str, float] = {}
        self._pace_locks: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}
        # one connection pool shared by the calls made inside `session()` (keep-alive, TLS once per host)
        self._sessions = 0
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._inflight_sem: asyncio.Semaphore | None = None
        self._inflight_loop: asyncio.AbstractEventLoop | None = None

    # --- connection pool -------------------------------------------------------------------------------------------

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AiSolver]:
        """Share one `httpx.AsyncClient` between the calls made inside (nested and overlapping sessions are fine);
        it is closed when the last one ends. Outside a session every call opens its own client, as before."""
        self._sessions += 1
        try:
            yield self
        finally:
            self._sessions -= 1
            if self._sessions <= 0:
                self._sessions = 0
                await self.aclose()

    async def aclose(self) -> None:
        client, loop = self._client, self._client_loop
        self._client, self._client_loop = None, None
        if client is None or client.is_closed:
            return
        try:
            same_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            same_loop = False
        if same_loop:
            await client.aclose()
        # a client made on another (finished) event loop cannot be closed from here: it is just dropped

    def _shared_client(self) -> httpx.AsyncClient | None:
        if self._sessions <= 0:
            return None
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(transport=self.transport, timeout=self.timeout, limits=_POOL_LIMITS)
            self._client_loop = loop
        return self._client

    @asynccontextmanager
    async def _client_scope(self) -> AsyncIterator[httpx.AsyncClient]:
        shared = self._shared_client()
        if shared is not None:
            yield shared
            return
        async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as client:
            yield client

    def _inflight_gate(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._inflight_sem is None or self._inflight_loop is not loop:
            self._inflight_sem = asyncio.Semaphore(max(1, inflight_concurrency(self.settings)))
            self._inflight_loop = loop
        return self._inflight_sem

    # --- key rotation ----------------------------------------------------------------------------------------------

    def _cooldown_left(self, provider: str, model: str, key: str) -> float:
        return self._cooling_until.get((provider, model, key), 0.0) - self.clock()

    def _key_order(self, provider: str, model: str, keys: Sequence[str]) -> list[str]:
        """Round-robin start (each call begins one key further), excluding dead 401/403 keys, cooling keys last."""
        live = [k for k in keys if (provider, k) not in self._dead_keys]
        if not live:
            return []
        pool = (provider, model)
        start = self._next_key.get(pool, 0) % len(live)
        self._next_key[pool] = start + 1
        rotated = [*live[start:], *live[:start]]
        ready = [k for k in rotated if self._cooldown_left(provider, model, k) <= 0]
        cooling = sorted(
            (k for k in rotated if self._cooldown_left(provider, model, k) > 0),
            key=lambda k: self._cooldown_left(provider, model, k),
        )
        return ready + cooling

    def _note_status(self, provider: str, model: str, key: str, response: httpx.Response) -> bool:
        if response.status_code == 429 and _is_daily_quota_429(response):
            self._cooling_until[(provider, model, key)] = self.clock() + _DAILY_COOLDOWN_SECONDS
            return True
        cooldown = _COOLDOWN_SECONDS.get(response.status_code)
        if cooldown is not None:
            self._cooling_until[(provider, model, key)] = self.clock() + cooldown
        return False

    async def _pace_wait(self, provider: str, min_interval: float) -> None:
        if min_interval <= 0:
            return
        loop = asyncio.get_running_loop()
        entry = self._pace_locks.get(provider)
        if entry is None or entry[0] is not loop:
            entry = (loop, asyncio.Lock())
            self._pace_locks[provider] = entry
        async with entry[1]:
            wait = self._provider_next_at.get(provider, 0.0) - self.clock()
            if wait > 0:
                await _pause(wait)
            self._provider_next_at[provider] = self.clock() + min_interval

    async def _over_keys(
        self,
        provider: str,
        model: str,
        keys: Sequence[str],
        send: Callable[[str], Awaitable[httpx.Response]],
        accept: Callable[[httpx.Response], tuple[str, str] | str],
        *,
        label: str,
        retry_last_busy: bool,
        min_interval: float = 0.0,
    ) -> tuple[tuple[str, str] | None, str | None]:
        """Try live keys of one pool in `_key_order` until one gives an answer `accept` takes: (answer, None), else
        (None, last error). Keys returning 401/403 are marked dead for this session; busy keys (429/5xx) cool down
        briefly (or longer when daily RPD is exhausted). All provider HTTP sends pass through `_inflight_gate()`."""
        order = self._key_order(provider, model, keys)
        if not order:
            return None, f"{label}: all keys invalid (401/403)" if keys else None
        soonest_wait = self._cooldown_left(provider, model, order[0])
        if soonest_wait >= 60.0:
            return None, f"{label}: HTTP 429 (daily quota cooling)"
        last: str | None = None
        if soonest_wait > 0:
            await _pause(min(soonest_wait, _COOLDOWN_WAIT_CAP))  # the first key is the soonest free: all are cooling
        busy: list[str] = []
        daily_busy: set[str] = set()
        gate = self._inflight_gate()
        for second_try in (False, True):
            if second_try:
                short_busy = [k for k in busy if k not in daily_busy]
                if not (retry_last_busy and short_busy):
                    break
                await _pause(_BUSY_RETRY_SECONDS)
            for key in ([k for k in busy if k not in daily_busy] if second_try else order):
                if (provider, key) in self._dead_keys:
                    continue
                if not second_try and self._cooldown_left(provider, model, key) >= 60.0:
                    last = last or f"{label}: HTTP 429 (daily quota cooling)"
                    continue
                if min_interval > 0:
                    await self._pace_wait(provider, min_interval)
                async with gate:
                    response = await send(key)
                if response.status_code in _AUTH_DEAD:
                    self._dead_keys.add((provider, key))
                    log.warning(
                        "ai_solver: %s key ...%s returned %s; marked dead for this session",
                        provider,
                        key[-4:],
                        response.status_code,
                    )
                    last = f"{label}: HTTP {response.status_code}"
                    continue
                if response.status_code in _BUSY:
                    if self._note_status(provider, model, key, response):
                        daily_busy.add(key)
                    if not second_try:
                        busy.append(key)
                if response.status_code in _RETRYABLE:
                    last = f"{label}: HTTP {response.status_code}"
                    continue
                response.raise_for_status()
                outcome = accept(response)
                if isinstance(outcome, str):
                    last = outcome
                    continue
                self._cooling_until.pop((provider, model, key), None)
                return outcome, None
        return None, last

    @property
    def has_provider(self) -> bool:
        s = self.settings
        return bool(
            s.gemini_api_key_list
            or s.groq_api_key_list
            or (s.openrouter_api_key and (s.openrouter_model_list or s.openrouter_vision_model_list))
            or s.extra_providers
        )

    @property
    def has_vision(self) -> bool:
        """A provider that reads images (Gemini, or configured Vision fallback): reads broken PDFs and figures."""
        s = self.settings
        return bool(
            s.gemini_api_key_list
            or (s.openrouter_api_key and s.openrouter_vision_model_list)
            or any(p.vision_models for p in s.extra_providers)
        )

    async def read_many(self, items: Sequence[ReadItem]) -> dict[int, tuple[dict[str, Any], str]]:
        """Read several printed questions in one call per `READ_BATCH` pictures: for each `ReadItem.index`, the model's
        {"stem_latex", "options_latex", "answer"} and the model that read it. A batch that fails is left out (those
        questions are solved one by one as before); nothing is raised. Gemini only, as it is the one that sees."""
        if not self.has_vision:
            return {}
        out: dict[int, tuple[dict[str, Any], str]] = {}
        usable = [i for i in items if i.image_png]
        batches = [usable[start : start + READ_BATCH] for start in range(0, len(usable), READ_BATCH)]
        gate = asyncio.Semaphore(read_concurrency(self.settings))

        async def read_batch(client: httpx.AsyncClient, batch: list[ReadItem]) -> dict[int, tuple[dict[str, Any], str]]:
            async with gate:
                try:
                    parsed, model = await self._ask_on_client(
                        client, build_read_prompt(batch), [i.image_png for i in batch], max_images=len(batch),
                        timeout=self.timeout * 2,
                    )  # fmt: skip
                except (AiProviderError, httpx.HTTPError) as exc:
                    log.warning("ai_solver: reading %s questions at once failed: %s", len(batch), exc)
                    return {}
            by_index = {i.index for i in batch}
            found: dict[int, tuple[dict[str, Any], str]] = {}
            for entry in parsed.get("items") or []:
                if not isinstance(entry, Mapping):
                    continue
                try:
                    index = int(entry.get("index"))
                except (TypeError, ValueError):
                    continue
                if index in by_index and isinstance(entry.get("stem_latex"), str):
                    found[index] = (
                        {k: entry.get(k) for k in ("stem_latex", "options_latex", "answer", "difficulty_level")},
                        model,
                    )
            return found

        async with self.session(), self._client_scope() as client:
            for found in await asyncio.gather(*(read_batch(client, b) for b in batches)):
                out.update(found)  # batches are disjoint and merged in order: the same result as one by one
        return out

    async def read_study_guide_pages(
        self, page_pngs: Sequence[bytes], *, title: str = "", text_hint: str = ""
    ) -> str | None:
        """Transcribe PDF study-guide pages (theory, formulas, method, notes, and first solved examples) via Vision
        into Markdown with `$...$` KaTeX math so shattered PDF text layers read verbatim like the original document."""
        if not self.has_vision or not page_pngs:
            return None
        imgs = [p for p in page_pngs if p][:4]
        if not imgs:
            return None
        prompt_parts = [
            "Bạn là biên tập viên Toán / Vật lí THPT Việt Nam. Đọc CẨN THẬN các trang tài liệu đính kèm và chuyển "
            "toàn bộ phần học liệu lý thuyết, công thức, phân dạng & phương pháp giải, chú ý, cùng các ví dụ minh họa "
            "(kèm lời giải chi tiết có trong ảnh, tối đa 3 ví dụ/bài tập mẫu có lời giải đầu tiên) thành văn bản "
            "Markdown chuẩn xác.\n"
            "Yêu cầu BẮT BUỘC:\n"
            "1. Bám sát NGUYÊN VĂN và ĐẦY ĐỦ chi tiết trong file (KHÔNG tóm tắt chung chung, KHÔNG bịa thêm).\n"
            "2. MỌI biểu thức toán/lí (phân số, căn thức, vectơ, hệ phương trình, trị tuyệt đối, góc, log, tích phân) "
            "viết bằng LaTeX sạch trong `$...$` hoặc `$$...$$`.\n"
            "3. Giữ rõ cấu trúc tiêu đề trên từng dòng để hệ thống tách khối:\n"
            "   - `A. TÓM TẮT LÝ THUYẾT:` (hoặc tên phần trong ảnh)\n"
            "   - `Dạng 1: <tên dạng>` (nếu file có chia dạng)\n"
            "   - `Công thức:` (nếu có khung công thức)\n"
            "   - `Phương pháp giải:` (ghi đầy đủ từng bước)\n"
            "   - `Chú ý:` / `Nhận xét:`\n"
            "   - `Ví dụ 1:` (chép đề) followed by `Lời giải:` (chép đầy đủ các bước giải).\n"
            "4. Bỏ số trang, header tên giáo viên/SĐT quảng cáo.\n"
            'Trả về DUY NHẤT JSON: {"markdown": "<toàn bộ nội dung Markdown>"}',
        ]
        if title:
            prompt_parts.append(f"\nTên tài liệu: {title[:200]}")
        if text_hint.strip():
            prompt_parts.append(f"\nLớp chữ tham khảo (có thể bị vỡ công thức):\n{text_hint.strip()[:1200]}")
        prompt = "\n".join(prompt_parts)
        try:
            async with self._client_scope() as client:
                parsed, _model = await self._ask_on_client(
                    client, prompt, imgs, max_images=len(imgs), timeout=self.timeout * 2
                )
        except (AiProviderError, httpx.HTTPError) as exc:
            log.warning("ai_solver: study guide vision read failed (%s): %s", title[:60], exc)
            return None
        md = parsed.get("markdown") if isinstance(parsed, Mapping) else None
        if not isinstance(md, str) or len(md.strip()) < 120:
            return None
        cleaned = clean_transcription(md, strip_source_tag=False)
        repaired = repair_latex(cleaned) or cleaned
        return heal_physics_and_vectors(repaired).strip()

    async def _gemini(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        images: Sequence[bytes] = (),
        max_images: int = 4,
        *,
        timeout: float | None = None,
    ) -> tuple[str, str]:
        parts: list[dict[str, Any]] = [{"text": prompt}] + [
            {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(img).decode("ascii")}}
            for img in images[:max_images]
        ]
        gen_config: dict[str, Any] = {"temperature": 0.1, "responseMimeType": "application/json"}
        if images and (tc := _gemini_thinking_config(self.settings.gemini_extract_thinking)) is not None:
            gen_config["thinkingConfig"] = tc
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_config,
        }
        last: str = "no Gemini key"
        for model in self.settings.gemini_model_list or ["gemini-3-flash-preview"]:
            url = _GEMINI_URL.format(model=model)

            async def send(key: str, url: str = url) -> httpx.Response:
                return await client.post(
                    url, params={"key": key}, json=body, timeout=timeout if timeout is not None else self.timeout
                )

            def accept(response: httpx.Response, model: str = model) -> tuple[str, str] | str:
                payload = response.json()
                cands = payload.get("candidates") if isinstance(payload, Mapping) else None
                cand0 = cands[0] if isinstance(cands, Sequence) and cands and isinstance(cands[0], Mapping) else None
                content = cand0.get("content") if cand0 is not None else None
                res_parts = content.get("parts") if isinstance(content, Mapping) else None
                if not isinstance(res_parts, Sequence) or not res_parts:
                    finish = cand0.get("finishReason", "empty") if cand0 is not None else "no-candidates"
                    return f"gemini {model}: empty response ({finish})"
                text_out = "".join(p.get("text", "") for p in res_parts if isinstance(p, Mapping))
                if not text_out.strip():
                    return f"gemini {model}: blank response"
                return text_out, f"gemini:{model}"

            try:
                answer, error = await self._over_keys(
                    "gemini", model, self.settings.gemini_api_key_list, send, accept,
                    label=f"gemini {model}", retry_last_busy=True,
                )  # fmt: skip
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last = f"gemini {model}: {type(exc).__name__}"
                continue
            if answer is not None:
                return answer
            last = error or last
        raise AiProviderError(last)

    async def _openai_compatible(
        self,
        client: httpx.AsyncClient,
        *,
        name: str,
        base_url: str,
        keys: Sequence[str],
        models: Sequence[str],
        prompt: str,
        images: Sequence[bytes] = (),
        max_images: int = 4,
        auth: str = "bearer",
        timeout: float | None = None,
        min_interval: float = 0.0,
    ) -> tuple[str, str]:
        url = f"{base_url.rstrip('/')}/chat/completions"
        content: str | list[dict[str, Any]] = prompt
        if images:
            content = [{"type": "text", "text": prompt}] + [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{base64.b64encode(img).decode('ascii')}"},
                }
                for img in images[:max_images]
            ]
        last: str = f"no {name} model"
        for model in models:
            body = {"model": model, "temperature": 0.1, "messages": [{"role": "user", "content": content}]}

            async def send(key: str, body: dict[str, Any] = body) -> httpx.Response:
                headers = {"api-key": key} if auth == "api-key" else {"Authorization": f"Bearer {key}"}
                return await client.post(
                    url, headers=headers, json=body, timeout=timeout if timeout is not None else self.timeout
                )

            def accept(response: httpx.Response, model: str = model) -> tuple[str, str] | str:
                payload = response.json()
                choices = payload.get("choices") if isinstance(payload, Mapping) else None
                first = choices[0] if isinstance(choices, Sequence) and choices else None
                msg = first.get("message") if isinstance(first, Mapping) else None
                text_out = msg.get("content") if isinstance(msg, Mapping) else None
                if not isinstance(text_out, str) or not text_out.strip():
                    return f"{name} {model}: empty response"
                return text_out, f"{name}:{model}"

            answer, error = await self._over_keys(
                name, model, keys, send, accept, label=f"{name} {model}", retry_last_busy=False,
                min_interval=min_interval,
            )  # fmt: skip
            if answer is not None:
                return answer
            last = error or last
        raise AiProviderError(last)

    def _build_attempts(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        images: Sequence[bytes] = (),
        *,
        max_images: int = 4,
        timeout: float | None = None,
    ) -> list[Callable[[], Any]]:
        s = self.settings
        attempts: list[Callable[[], Any]] = []

        def gemini_attempt() -> Any:
            return self._gemini(client, prompt, images, max_images=max_images, timeout=timeout)

        if images:
            if s.gemini_api_key_list:
                attempts.append(gemini_attempt)
            for p in s.extra_providers:
                if p.vision_models:
                    attempts.append(
                        lambda p=p: self._openai_compatible(
                            client, name=p.name, base_url=p.base_url, keys=[p.api_key], models=p.vision_models,
                            prompt=prompt, images=images, max_images=max_images, auth=p.auth, timeout=timeout,
                        )
                    )  # fmt: skip
            if s.openrouter_api_key and s.openrouter_vision_model_list:
                attempts.append(
                    lambda: self._openai_compatible(
                        client, name="openrouter", base_url=s.openrouter_base_url, keys=[s.openrouter_api_key],
                        models=s.openrouter_vision_model_list, prompt=prompt, images=images, max_images=max_images,
                        timeout=timeout, min_interval=s.openrouter_min_interval,
                    )
                )  # fmt: skip
            return attempts

        text_attempts: list[Callable[[], Any]] = []
        if s.groq_api_key_list and s.groq_model_list:
            text_attempts.append(
                lambda: self._openai_compatible(
                    client, name="groq", base_url=s.groq_base_url, keys=s.groq_api_key_list, models=s.groq_model_list,
                    prompt=prompt, timeout=timeout,
                )
            )  # fmt: skip
        for p in s.extra_providers:
            if p.models:
                text_attempts.append(
                    lambda p=p: self._openai_compatible(
                        client, name=p.name, base_url=p.base_url, keys=[p.api_key], models=p.models, prompt=prompt,
                        auth=p.auth, timeout=timeout,
                    )
                )  # fmt: skip
        if s.openrouter_api_key and s.openrouter_model_list:
            text_attempts.append(
                lambda: self._openai_compatible(
                    client, name="openrouter", base_url=s.openrouter_base_url, keys=[s.openrouter_api_key],
                    models=s.openrouter_model_list, prompt=prompt, timeout=timeout,
                    min_interval=s.openrouter_min_interval,
                )
            )  # fmt: skip

        if s.ai_text_providers_first:
            attempts.extend(text_attempts)
            if s.gemini_api_key_list:
                attempts.append(gemini_attempt)
        else:
            if s.gemini_api_key_list:
                attempts.append(gemini_attempt)
            attempts.extend(text_attempts)
        return attempts

    async def _ask_on_client(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        images: Sequence[bytes] = (),
        *,
        max_images: int = 4,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], str]:
        failures: list[str] = []
        for attempt in self._build_attempts(client, prompt, images, max_images=max_images, timeout=timeout):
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

    async def _ask(self, prompt: str, images: Sequence[bytes] = ()) -> tuple[dict[str, Any], str]:
        timeout = self.timeout * 2 if images else None
        async with self._client_scope() as client:
            return await self._ask_on_client(client, prompt, images, timeout=timeout)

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

    async def _fast_path_sample(self, req: SolveRequest) -> tuple[dict[str, Any], str, str | None]:
        """The sample of a question whose key and solution are printed: the solution as the steps; the topic and the
        level without any call when the file settles them, else from one light text-only call."""
        sample: dict[str, Any] = {"solution_steps": repair_latex(req.source_solution or "")}
        hint = (req.difficulty_hint or "").strip().upper()
        topic = clear_keyword_topic(req.stem_text, req.taxonomy_nodes) if req.taxonomy_nodes else None
        if topic is not None:
            sample["taxonomy_node_id"] = str(topic.id)
            sample["topic_source"] = "SCOPE" if len(req.taxonomy_nodes) == 1 else "KEYWORD"
        settled = (topic is not None or not req.taxonomy_nodes) and hint in DIFFICULTY_LEVELS
        if settled or not self.has_provider:
            return sample, "source-file", None
        try:
            parsed, provider = await self._ask(build_classify_prompt(req))
        except AiProviderError as exc:
            log.warning("ai_solver: the light classification failed: %s", exc)
            return sample, "source-file", None  # the key is printed: a missing topic falls back to the keywords
        for key in ("taxonomy_node_id", "difficulty_level"):
            if parsed.get(key) is not None and not (key == "taxonomy_node_id" and topic is not None):
                sample[key] = parsed[key]
        return sample, provider, None

    async def _solve_adaptively(
        self, req: SolveRequest, max_votes: int, samples: list[tuple[dict[str, Any], str]]
    ) -> tuple[int, str | None]:
        """Independent solves until the key is settled, at most `max_votes`; appends to `samples`, returns how many
        solves were made and the last provider error.

        * a computed number: one solve first; it stands alone when its own expression reproduces it in the sandbox
          (`MATCH`), else a second, and a third only when the two disagree;
        * multiple choice / true-false: two solves at once; a third only when they disagree.
        A key that holds a strict majority of `max_votes` cannot be outvoted, so stopping there changes no result."""
        prompt = build_prompt(req)
        error: str | None = None
        made = 0
        keys: list[str] = []
        sandbox_proved = False

        async def one_solve() -> tuple[dict[str, Any], str] | str:
            try:
                return await self._ask(prompt, req.images)
            except AiProviderError as exc:
                return str(exc)

        first = 1 if req.item_type == "SHORT_NUMERIC" or max_votes == 1 else min(2, max_votes)
        batch = first
        while batch > 0:
            for outcome in await asyncio.gather(*(one_solve() for _ in range(batch))):
                made += 1
                if isinstance(outcome, str):
                    error = outcome
                    log.warning("ai_solver: every provider failed: %s", outcome)
                    continue
                samples.append(outcome)
                schema = answer_schema_for(
                    req.item_type, outcome[0].get("answer"), options=req.options, max_points=req.max_points
                )
                if schema is None:
                    continue
                check = self._check_numeric(outcome[0], schema["value"]) if req.item_type == "SHORT_NUMERIC" else None
                if check == "MISMATCH":
                    continue  # dropped later as well: it is no vote
                keys.append(_canonical_key(schema))
                sandbox_proved = sandbox_proved or check == "MATCH"
            if made >= max_votes:
                break
            top = Counter(keys).most_common(1)[0][1] if keys else 0
            if top * 2 > max_votes:
                break  # a strict majority already: the remaining solves could not change the key
            if req.item_type == "SHORT_NUMERIC" and made == 1 and sandbox_proved:
                break  # the sandbox reproduced the number from the solve's own expression
            batch = 1
        return made, error

    async def solve(self, req: SolveRequest) -> SolveResult:
        nodes_by_id = {str(n.id): n for n in req.taxonomy_nodes}
        existing = answer_schema_for(req.item_type, req.existing_answer, options=req.options, max_points=req.max_points)
        warnings: list[str] = []
        if req.existing_answer not in (None, "") and existing is None:
            warnings.append("SOURCE_ANSWER_UNPARSEABLE")

        provider: str | None = None
        ai_error: str | None = None
        max_votes = self.votes if existing is None and req.item_type in ITEM_TYPES_WITH_KEY else 1
        votes = 0  # the independent solves actually made (adaptive: see `_solve_adaptively`)
        samples: list[tuple[dict[str, Any], str]] = []
        if req.reading is not None and existing is not None and (req.source_solution or "").strip():
            # the key and the solution are printed, the page was read beforehand: that reading is the one "solve"
            samples.append((dict(req.reading), req.reading_provider or "reading"))
            votes = 1
        elif printed_key_fast_path(req, existing):
            # The key and the worked solution are printed and the text is clean: nothing is solved again. Its sample
            # carries no "answer", so it is never counted as an AI vote that corroborates the printed key.
            sample, sample_provider, ai_error = await self._fast_path_sample(req)
            samples.append((sample, sample_provider))
            votes = 1
        elif self.has_provider:
            votes, ai_error = await self._solve_adaptively(req, max_votes, samples)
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
            topic_id = nodes_by_id[str(parsed["taxonomy_node_id"])].id
            topic_source = "SCOPE" if parsed.get("topic_source") == "SCOPE" else "AI"
            if parsed.get("topic_source") == "KEYWORD":
                topic_source = "KEYWORD"
        else:
            guess = keyword_topic(req.stem_text, req.taxonomy_nodes)
            if guess is not None:
                topic_id, topic_source = guess.id, "KEYWORD"
            elif req.topic_lock and req.taxonomy_nodes:
                # Never leave the mapped chapter/lesson subtree when topic_lock is enabled.
                anchor = min(req.taxonomy_nodes, key=lambda n: (n.code.count("."), len(n.code), n.code))
                topic_id, topic_source = anchor.id, "LOCKED"

        difficulty = DEFAULT_DIFFICULTY
        if req.difficulty_hint and req.difficulty_hint.strip().upper() in DIFFICULTY_LEVELS:
            difficulty = req.difficulty_hint.strip().upper()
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
        raw_expression = parsed.get("numeric_expression") if parsed is not None else None
        expression = raw_expression.strip() if isinstance(raw_expression, str) and raw_expression.strip() else None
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
            numeric_expression=expression if numeric_check == "MATCH" else None,
            numeric_expression_attempted=expression if numeric_check not in (None, "MATCH") else None,
            answer_conflict=conflict,
            unresolved_reason=unresolved,
            warnings=tuple(warnings),
            stem_latex=stem_latex,
            options_latex=options_latex,
            key_confidence=confidence,
            key_votes=key_votes,
            needs_review=needs_review,
        )
