"""Pure deterministic scoring functions for THPTQG 2025+ (module C07).

No I/O, no floats in score arithmetic. All monetary/score math uses Decimal.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Literal

from app.contracts.enums import QuestionItemType
from app.contracts.scoring import NumericParsePolicy

TF4_SCORING_MAP: dict[int, Decimal] = {
    0: Decimal("0.00"),
    1: Decimal("0.10"),
    2: Decimal("0.25"),
    3: Decimal("0.50"),
    4: Decimal("1.00"),
}

_THOUSAND_DOT_RE = re.compile(r"^-?\d{1,3}\.\d{3}$")
_PLAIN_DECIMAL_RE = re.compile(r"^-?(?:\d+(?:\.\d*)?|\.\d+)$")
_VALID_OPTION_KEYS = ("A", "B", "C", "D")
_VALID_TF_KEYS: tuple[Literal["a", "b", "c", "d"], ...] = ("a", "b", "c", "d")


@dataclass(frozen=True)
class NumericParseResult:
    """Result of parsing a Part III short-numeric response."""

    value: Decimal | None
    error_code: str | None = None

    @property
    def ok(self) -> bool:
        return self.value is not None and self.error_code is None


@dataclass(frozen=True)
class SingleChoiceAnswerKey:
    correct_key: Literal["A", "B", "C", "D"]


@dataclass(frozen=True)
class ClusterTrueFalseAnswerKey:
    sub_items: Mapping[Literal["a", "b", "c", "d"], bool]


@dataclass(frozen=True)
class ShortNumericAnswerKey:
    target_value: Decimal
    policy: NumericParsePolicy = NumericParsePolicy()


@dataclass(frozen=True)
class MultipleSelectAnswerKey:
    correct_keys: frozenset[str]
    # ALL_OR_NOTHING: the exact set; PER_OPTION (IELTS "Choose TWO"): (right picks - wrong picks) / correct, min 0
    scoring: Literal["ALL_OR_NOTHING", "PER_OPTION"] = "ALL_OR_NOTHING"


@dataclass(frozen=True)
class FillInBlankAnswerKey:
    blanks: Mapping[str, tuple[str, ...]]  # blank number -> accepted answers (spelling variants)
    case_sensitive: bool = False
    max_words: int | None = None
    typo_tolerance: int = 0  # edits allowed on a word of TYPO_MIN_LENGTH+ letters


@dataclass(frozen=True)
class MatchingAnswerKey:
    pairs: Mapping[str, str]  # prompt -> choice


@dataclass(frozen=True)
class SentenceOrderingAnswerKey:
    order: tuple[str, ...]
    scoring: Literal["ALL_OR_NOTHING", "PER_POSITION"] = "ALL_OR_NOTHING"


AnswerKey = (
    SingleChoiceAnswerKey
    | ClusterTrueFalseAnswerKey
    | ShortNumericAnswerKey
    | MultipleSelectAnswerKey
    | FillInBlankAnswerKey
    | MatchingAnswerKey
    | SentenceOrderingAnswerKey
)


@dataclass(frozen=True)
class SingleChoiceResponse:
    selected_key: str | None = None


@dataclass(frozen=True)
class ClusterTrueFalseResponse:
    sub_answers: Mapping[str, bool]


@dataclass(frozen=True)
class ShortNumericResponse:
    text_value: str = ""


@dataclass(frozen=True)
class MultipleSelectResponse:
    selected_keys: frozenset[str] = frozenset()


@dataclass(frozen=True)
class FillInBlankResponse:
    blanks: Mapping[str, str]


@dataclass(frozen=True)
class MatchingResponse:
    pairs: Mapping[str, str]


@dataclass(frozen=True)
class SentenceOrderingResponse:
    order: tuple[str, ...] = ()


StudentResponse = (
    SingleChoiceResponse
    | ClusterTrueFalseResponse
    | ShortNumericResponse
    | MultipleSelectResponse
    | FillInBlankResponse
    | MatchingResponse
    | SentenceOrderingResponse
)


@dataclass(frozen=True)
class GradingItemInput:
    """Input for grading a single exam item deterministically."""

    item_id: str
    item_type: QuestionItemType
    max_points: Decimal
    answer_key: AnswerKey
    student_response: StudentResponse
    option_permutation: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ItemGradeResult:
    """Deterministic grading outcome for a single item."""

    item_id: str
    item_type: QuestionItemType
    earned_points: Decimal
    max_points: Decimal
    is_correct: bool
    status: Literal["GRADED", "REQUIRES_RUBRIC_GRADING"] = "GRADED"
    displayed_key: str | None = None
    canonical_key: str | None = None
    matched_sub_items: int | None = None
    parsed_value: Decimal | None = None
    parse_error: str | None = None


@dataclass(frozen=True)
class AssessmentGradeResult:
    """Aggregated deterministic grading outcome for an entire assessment."""

    total_score: Decimal
    max_score: Decimal
    item_results: tuple[ItemGradeResult, ...]


def parse_short_numeric_vn(
    raw_input: str,
    policy: NumericParsePolicy | None = None,
) -> NumericParseResult:
    """Parse a Vietnamese short-numeric answer according to ``NumericParsePolicy``."""
    active_policy = policy or NumericParsePolicy()
    s = (raw_input or "").strip().replace(" ", "")
    if not s:
        return NumericParseResult(value=None, error_code="EMPTY")

    if len(s) > active_policy.max_chars:
        return NumericParseResult(
            value=None,
            error_code=f"MAX_CHARS_EXCEEDED_LIMIT_{active_policy.max_chars}",
        )

    if s.count(",") + s.count(".") > 1:
        return NumericParseResult(value=None, error_code="AMBIGUOUS_MULTIPLE_SEPARATORS")

    if not active_policy.allow_thousand_sep and _THOUSAND_DOT_RE.match(s):
        return NumericParseResult(
            value=None,
            error_code="THOUSAND_SEPARATOR_NOT_ALLOWED_USE_PLAIN_DIGITS",
        )

    if active_policy.decimal_sep == "COMMA_ONLY" and "." in s:
        return NumericParseResult(value=None, error_code="DISALLOWED_DECIMAL_SEPARATOR")
    if active_policy.decimal_sep == "DOT_ONLY" and "," in s:
        return NumericParseResult(value=None, error_code="DISALLOWED_DECIMAL_SEPARATOR")

    normalized = s.replace(",", ".")
    if not _PLAIN_DECIMAL_RE.fullmatch(normalized):
        return NumericParseResult(value=None, error_code="INVALID_NUMBER_FORMAT")

    try:
        val = Decimal(normalized)
    except InvalidOperation:
        return NumericParseResult(value=None, error_code="INVALID_NUMBER_FORMAT")

    if not val.is_finite():
        return NumericParseResult(value=None, error_code="INVALID_NUMBER_FORMAT")

    return NumericParseResult(value=val, error_code=None)


def grade_item(item: GradingItemInput) -> ItemGradeResult:
    """Grade one THPTQG 2025+ item deterministically using Decimal arithmetic."""
    if item.item_type == QuestionItemType.SINGLE_CHOICE:
        if not isinstance(item.answer_key, SingleChoiceAnswerKey) or not isinstance(
            item.student_response, SingleChoiceResponse
        ):
            raise TypeError("SINGLE_CHOICE requires SingleChoiceAnswerKey and SingleChoiceResponse")

        displayed_key = item.student_response.selected_key
        canonical_key = displayed_key
        if item.option_permutation and displayed_key in _VALID_OPTION_KEYS:
            pos_idx = ord(displayed_key) - ord("A")
            if 0 <= pos_idx < len(item.option_permutation):
                canonical_key = item.option_permutation[pos_idx]

        is_ok = canonical_key == item.answer_key.correct_key
        earned = item.max_points.quantize(Decimal("0.01")) if is_ok else Decimal("0.00")
        return ItemGradeResult(
            item_id=item.item_id,
            item_type=item.item_type,
            earned_points=earned,
            max_points=item.max_points,
            is_correct=is_ok,
            displayed_key=displayed_key,
            canonical_key=canonical_key,
        )

    if item.item_type == QuestionItemType.CLUSTER_TRUE_FALSE:
        if not isinstance(item.answer_key, ClusterTrueFalseAnswerKey) or not isinstance(
            item.student_response, ClusterTrueFalseResponse
        ):
            raise TypeError("CLUSTER_TRUE_FALSE requires ClusterTrueFalseAnswerKey and ClusterTrueFalseResponse")

        correct_map = item.answer_key.sub_items
        student_map = item.student_response.sub_answers
        match_count = sum(
            1 for k in _VALID_TF_KEYS if k in student_map and k in correct_map and student_map[k] == correct_map[k]
        )
        raw_pts = TF4_SCORING_MAP.get(match_count, Decimal("0.00"))
        earned = (raw_pts * item.max_points).quantize(Decimal("0.01"))
        return ItemGradeResult(
            item_id=item.item_id,
            item_type=item.item_type,
            earned_points=earned,
            max_points=item.max_points,
            is_correct=(match_count == len(_VALID_TF_KEYS)),
            matched_sub_items=match_count,
        )

    if item.item_type == QuestionItemType.SHORT_NUMERIC:
        if not isinstance(item.answer_key, ShortNumericAnswerKey) or not isinstance(
            item.student_response, ShortNumericResponse
        ):
            raise TypeError("SHORT_NUMERIC requires ShortNumericAnswerKey and ShortNumericResponse")

        parsed = parse_short_numeric_vn(
            item.student_response.text_value,
            policy=item.answer_key.policy,
        )
        if not parsed.ok or parsed.value is None:
            return ItemGradeResult(
                item_id=item.item_id,
                item_type=item.item_type,
                earned_points=Decimal("0.00"),
                max_points=item.max_points,
                is_correct=False,
                parse_error=parsed.error_code,
            )

        is_ok = abs(parsed.value - item.answer_key.target_value) <= item.answer_key.policy.tolerance
        earned = item.max_points.quantize(Decimal("0.01")) if is_ok else Decimal("0.00")
        return ItemGradeResult(
            item_id=item.item_id,
            item_type=item.item_type,
            earned_points=earned,
            max_points=item.max_points,
            is_correct=is_ok,
            parsed_value=parsed.value,
        )

    language = _grade_language_item(item)
    if language is not None:
        return language

    return ItemGradeResult(
        item_id=item.item_id,
        item_type=item.item_type,
        earned_points=Decimal("0.00"),
        max_points=item.max_points,
        is_correct=False,
        status="REQUIRES_RUBRIC_GRADING",
    )


# --- language items (GĐ 2A): MULTIPLE_SELECT, FILL_IN_BLANK, MATCHING, SENTENCE_ORDERING --------------------------

TYPO_MIN_LENGTH = 5
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_EDGE_PUNCT = " \t\r\n.,;:!?\"'()[]"


def normalize_answer_text(raw: str, *, case_sensitive: bool = False) -> str:
    """The form a typed answer is compared in: Unicode NFC, curly quotes and dashes straightened, whitespace collapsed,
    punctuation around the answer dropped, lower-cased unless the key is case sensitive."""
    text = unicodedata.normalize("NFC", str(raw or "")).translate(_QUOTES)
    text = " ".join(text.split()).strip(_EDGE_PUNCT)
    text = re.sub(r"\s*-\s*", "-", text)  # "well - known" == "well-known"
    return text if case_sensitive else text.casefold()


def _edit_distance_at_most(a: str, b: str, limit: int) -> bool:
    """Levenshtein distance of a and b <= limit (banded, early exit)."""
    if abs(len(a) - len(b)) > limit:
        return False
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, start=1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
        if min(current) > limit:
            return False
        previous = current
    return previous[-1] <= limit


def blank_matches(answer: str, accepted: Sequence[str], key: FillInBlankAnswerKey) -> bool:
    """Is a typed blank one of its accepted answers (after normalisation, within the word limit and the allowed
    typos)? A typo is forgiven only word by word, on words of TYPO_MIN_LENGTH+ letters, and never on a number."""
    given = normalize_answer_text(answer, case_sensitive=key.case_sensitive)
    if not given:
        return False
    if key.max_words is not None and len(given.split()) > key.max_words:
        return False
    for option in accepted:
        expected = normalize_answer_text(option, case_sensitive=key.case_sensitive)
        if given == expected:
            return True
        if key.typo_tolerance <= 0:
            continue
        given_words, expected_words = given.split(), expected.split()
        if len(given_words) != len(expected_words):
            continue
        if all(
            g == e
            or (
                len(e) >= TYPO_MIN_LENGTH
                and not any(ch.isdigit() for ch in e)
                and _edit_distance_at_most(g, e, key.typo_tolerance)
            )
            for g, e in zip(given_words, expected_words, strict=True)
        ):
            return True
    return False


def _partial(item: GradingItemInput, matched: int, total: int) -> ItemGradeResult:
    # multiply first: 3.00 x 1 / 3 is 1.00, where 3.00 x (1 / 3) would round down to 0.99
    earned = ((item.max_points * matched) / total if total else Decimal("0")).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN
    )
    return ItemGradeResult(
        item_id=item.item_id,
        item_type=item.item_type,
        earned_points=earned,
        max_points=item.max_points,
        is_correct=total > 0 and matched == total,
        matched_sub_items=matched,
    )


def _grade_language_item(item: GradingItemInput) -> ItemGradeResult | None:
    key, response = item.answer_key, item.student_response
    if item.item_type == QuestionItemType.MULTIPLE_SELECT:
        if not isinstance(key, MultipleSelectAnswerKey) or not isinstance(response, MultipleSelectResponse):
            raise TypeError("MULTIPLE_SELECT requires MultipleSelectAnswerKey and MultipleSelectResponse")
        picked = frozenset(k.strip().upper() for k in response.selected_keys)
        right = len(picked & key.correct_keys)
        if key.scoring == "PER_OPTION":
            return _partial(item, max(0, right - len(picked - key.correct_keys)), len(key.correct_keys))
        exact = picked == key.correct_keys
        return _partial(item, len(key.correct_keys) if exact else 0, len(key.correct_keys))

    if item.item_type == QuestionItemType.FILL_IN_BLANK:
        if not isinstance(key, FillInBlankAnswerKey) or not isinstance(response, FillInBlankResponse):
            raise TypeError("FILL_IN_BLANK requires FillInBlankAnswerKey and FillInBlankResponse")
        matched = sum(
            1 for n, accepted in key.blanks.items() if blank_matches(response.blanks.get(n, ""), accepted, key)
        )
        return _partial(item, matched, len(key.blanks))

    if item.item_type == QuestionItemType.MATCHING:
        if not isinstance(key, MatchingAnswerKey) or not isinstance(response, MatchingResponse):
            raise TypeError("MATCHING requires MatchingAnswerKey and MatchingResponse")
        matched = sum(
            1 for prompt, choice in key.pairs.items() if str(response.pairs.get(prompt, "")).strip().upper() == choice
        )
        return _partial(item, matched, len(key.pairs))

    if item.item_type == QuestionItemType.SENTENCE_ORDERING:
        if not isinstance(key, SentenceOrderingAnswerKey) or not isinstance(response, SentenceOrderingResponse):
            raise TypeError("SENTENCE_ORDERING requires SentenceOrderingAnswerKey and SentenceOrderingResponse")
        given = tuple(str(k).strip().upper() for k in response.order)
        if key.scoring == "PER_POSITION":
            in_place = sum(1 for i, k in enumerate(key.order) if i < len(given) and given[i] == k)
            return _partial(item, in_place, len(key.order))
        return _partial(item, len(key.order) if given == key.order else 0, len(key.order))
    return None


def grade_assessment(items: Sequence[GradingItemInput]) -> AssessmentGradeResult:
    """Grade all items in an assessment and sum total score using Decimal."""
    results = tuple(grade_item(item) for item in items)
    total_score = sum((r.earned_points for r in results), Decimal("0.00")).quantize(Decimal("0.01"))
    max_score = sum((r.max_points for r in results), Decimal("0.00")).quantize(Decimal("0.01"))
    return AssessmentGradeResult(
        total_score=total_score,
        max_score=max_score,
        item_results=results,
    )
