"""C01 typed validation for the exam item formats (6 THPTQG + 3 language, GĐ 2A) & immutable versions."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any


class QuestionItemType(StrEnum):
    """Exact DDL CHECK values for `questions.item_type`."""

    SINGLE_CHOICE = "SINGLE_CHOICE"
    MULTIPLE_SELECT = "MULTIPLE_SELECT"
    CLUSTER_TRUE_FALSE = "CLUSTER_TRUE_FALSE"
    SHORT_NUMERIC = "SHORT_NUMERIC"
    ESSAY = "ESSAY"
    GROUP_STEM = "GROUP_STEM"
    FILL_IN_BLANK = "FILL_IN_BLANK"  # one or several blanks, each with its accepted spellings
    MATCHING = "MATCHING"  # prompts matched to options (an option may serve several prompts)
    SENTENCE_ORDERING = "SENTENCE_ORDERING"  # put the segments in order


class DifficultyLevel(StrEnum):
    """Exact DDL CHECK values for `questions.difficulty_level`."""

    NB = "NB"
    TH = "TH"
    VD = "VD"
    VDC = "VDC"


class StimulusType(StrEnum):
    """Exact DDL CHECK values for `question_stimuli.stimulus_type`."""

    READING_PASSAGE = "READING_PASSAGE"
    EXPERIMENT_CONTEXT = "EXPERIMENT_CONTEXT"
    DATA_TABLE = "DATA_TABLE"
    SHARED_FIGURE = "SHARED_FIGURE"
    AUDIO_CLIP = "AUDIO_CLIP"


class QuestionAuthoringError(ValueError):
    """Raised when typed authoring validation or immutability rules are violated."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class QuestionOptionDraft:
    label: str
    content_text: str


@dataclass(frozen=True, slots=True)
class QuestionDraft:
    item_type: QuestionItemType
    difficulty_level: DifficultyLevel
    stem_text: str
    options: tuple[QuestionOptionDraft, ...] = ()
    answer_schema: Mapping[str, Any] = field(default_factory=dict)
    stimulus_id: str | None = None
    max_short_numeric_chars: int = 4


@dataclass(frozen=True, slots=True)
class QuestionVersionState:
    question_id: str
    tenant_id: str
    version_no: int
    draft: QuestionDraft
    content_hash: str
    is_immutable: bool = False
    change_reason: str | None = None
    created_by: str | None = None
    approved_by: str | None = None


def _plain(value: Any) -> Any:
    """Convert nested mappings/sequences into plain JSON-able dict/list values (a detached copy)."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_plain(v) for v in value]
        return sorted(items, key=repr) if isinstance(value, (set, frozenset)) else items
    return value


def _freeze(value: Any) -> Any:
    """Deep-freeze nested mappings/sequences: mappings become read-only proxies, sequences tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def _compute_draft_hash(draft: QuestionDraft) -> str:
    canonical = {
        "item_type": str(draft.item_type),
        "difficulty_level": str(draft.difficulty_level),
        "stem_text": draft.stem_text.strip(),
        "options": [{"label": o.label.strip(), "content_text": o.content_text.strip()} for o in draft.options],
        "answer_schema": _plain(draft.answer_schema),
        "stimulus_id": draft.stimulus_id,
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _option_labels(options: Sequence[QuestionOptionDraft]) -> list[str]:
    seen: set[str] = set()
    labels: list[str] = []
    for opt in options:
        lbl = opt.label.strip()
        if not lbl:
            raise QuestionAuthoringError("EMPTY_OPTION_LABEL", "Option label must be non-empty")
        if not opt.content_text.strip():
            raise QuestionAuthoringError("EMPTY_OPTION_CONTENT", f"Option {lbl!r} content must be non-empty")
        if lbl in seen:
            raise QuestionAuthoringError("DUPLICATE_OPTION_LABEL", f"Duplicate option label {lbl!r}")
        seen.add(lbl)
        labels.append(lbl)
    return labels


_NUMERIC_RE = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")
# "1.000" / "12,345": one to three leading digits then exactly three decimals can be read as a thousands group.
_AMBIGUOUS_GROUPING_RE = re.compile(r"-?[1-9][0-9]{0,2}[.,][0-9]{3}")


def _validate_short_numeric(answer_schema: Mapping[str, Any], *, max_chars: int) -> None:
    raw_val = answer_schema.get("value")
    if raw_val is None or isinstance(raw_val, bool) or not str(raw_val).strip():
        raise QuestionAuthoringError("MISSING_NUMERIC_ANSWER", "SHORT_NUMERIC requires answer_schema['value']")
    val_str = str(raw_val).strip()
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise QuestionAuthoringError("INVALID_NUMERIC_LIMIT", "max_short_numeric_chars must be a positive integer")
    if len(val_str) > max_chars:
        raise QuestionAuthoringError(
            "NUMERIC_ANSWER_TOO_LONG",
            f"SHORT_NUMERIC answer {val_str!r} exceeds THPTQG limit ({max_chars} chars)",
        )
    if not _NUMERIC_RE.fullmatch(val_str):
        raise QuestionAuthoringError(
            "INVALID_NUMERIC_ANSWER",
            f"SHORT_NUMERIC answer {val_str!r} is not a plain decimal number",
        )
    if _AMBIGUOUS_GROUPING_RE.fullmatch(val_str):
        raise QuestionAuthoringError(
            "AMBIGUOUS_DECIMAL_SEPARATOR",
            f"{val_str!r} can be read as a thousands group or as a decimal; write it unambiguously",
        )


def validate_question_draft(draft: QuestionDraft) -> None:
    """Validate structure and answer schema completeness for all 6 V11.3 item types."""
    if not draft.stem_text or not draft.stem_text.strip():
        raise QuestionAuthoringError("MISSING_STEM", "Question stem_text must be non-empty")

    if draft.difficulty_level not in set(DifficultyLevel) or not isinstance(draft.difficulty_level, DifficultyLevel):
        raise QuestionAuthoringError("INVALID_DIFFICULTY", "difficulty_level must be NB, TH, VD or VDC")

    item_type = draft.item_type

    if item_type == QuestionItemType.SINGLE_CHOICE:
        labels = _option_labels(draft.options)
        if len(labels) < 2:
            raise QuestionAuthoringError("INSUFFICIENT_OPTIONS", "SINGLE_CHOICE requires at least 2 options")
        correct = draft.answer_schema.get("correct_option")
        if not isinstance(correct, str) or correct not in labels:
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY",
                f"SINGLE_CHOICE correct_option {correct!r} must match one of {labels}",
            )
        return

    if item_type == QuestionItemType.MULTIPLE_SELECT:
        labels = _option_labels(draft.options)
        if len(labels) < 2:
            raise QuestionAuthoringError("INSUFFICIENT_OPTIONS", "MULTIPLE_SELECT requires at least 2 options")
        _require_letter_sequence(labels, item_type)
        scoring = draft.answer_schema.get("scoring", "ALL_OR_NOTHING")
        if scoring not in MULTI_SCORING_RULES:
            raise QuestionAuthoringError(
                "INVALID_SCORING", f"MULTIPLE_SELECT scoring must be one of {MULTI_SCORING_RULES}"
            )
        correct_list = draft.answer_schema.get("correct_options")
        if not isinstance(correct_list, (list, tuple)) or len(correct_list) == 0:
            raise QuestionAuthoringError("INVALID_ANSWER_KEY", "MULTIPLE_SELECT requires non-empty correct_options")
        if not all(isinstance(c, str) and c in labels for c in correct_list):
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY",
                f"Every correct_options entry must match {labels}",
            )
        if len(set(correct_list)) != len(correct_list):
            raise QuestionAuthoringError(
                "DUPLICATE_CORRECT_OPTION",
                "MULTIPLE_SELECT correct_options must not repeat an option",
            )
        return

    if item_type == QuestionItemType.CLUSTER_TRUE_FALSE:
        labels = _option_labels(draft.options)
        if len(labels) != 4 or set(labels) != {"a", "b", "c", "d"}:
            raise QuestionAuthoringError(
                "INVALID_CLUSTER_TF_OPTIONS",
                "CLUSTER_TRUE_FALSE requires exactly 4 sub-statements (a, b, c, d)",
            )
        booleans = draft.answer_schema.get("statements")
        if not isinstance(booleans, Mapping) or set(booleans.keys()) != set(labels):
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY",
                "CLUSTER_TRUE_FALSE requires boolean truth values for all 4 statements",
            )
        if not all(isinstance(v, bool) for v in booleans.values()):
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY",
                "CLUSTER_TRUE_FALSE answer_schema['statements'] values must all be booleans",
            )
        return

    if item_type == QuestionItemType.SHORT_NUMERIC:
        _validate_short_numeric(draft.answer_schema, max_chars=draft.max_short_numeric_chars)
        return

    if item_type == QuestionItemType.ESSAY:
        rubric = draft.answer_schema.get("rubric")
        max_points = draft.answer_schema.get("max_points")
        if not rubric or not str(rubric).strip():
            raise QuestionAuthoringError("MISSING_ESSAY_RUBRIC", "ESSAY requires answer_schema['rubric']")
        if (
            not isinstance(max_points, (int, float, Decimal))
            or isinstance(max_points, bool)
            or not math.isfinite(max_points)
            or max_points <= 0
        ):
            raise QuestionAuthoringError("INVALID_ESSAY_POINTS", "ESSAY requires finite positive max_points")
        traits = draft.answer_schema.get("rubric_traits")
        if traits is not None:
            _validate_rubric_traits(traits)
        return

    if item_type == QuestionItemType.GROUP_STEM:
        if not draft.stimulus_id or not draft.stimulus_id.strip():
            raise QuestionAuthoringError("MISSING_STIMULUS_ID", "GROUP_STEM requires a linked stimulus_id")
        child_ids = draft.answer_schema.get("child_question_ids")
        if not isinstance(child_ids, (list, tuple)) or len(child_ids) < 2:
            raise QuestionAuthoringError(
                "INSUFFICIENT_GROUP_CHILDREN",
                "GROUP_STEM requires at least 2 child_question_ids",
            )
        if not all(isinstance(c, str) and c.strip() for c in child_ids) or len(set(child_ids)) != len(child_ids):
            raise QuestionAuthoringError(
                "INVALID_GROUP_CHILDREN",
                "child_question_ids must be unique non-empty strings",
            )
        return

    if item_type == QuestionItemType.FILL_IN_BLANK:
        _validate_fill_in_blank(draft)
        return

    if item_type == QuestionItemType.MATCHING:
        _validate_matching(draft)
        return

    if item_type == QuestionItemType.SENTENCE_ORDERING:
        labels = _option_labels(draft.options)
        if len(labels) < 3:
            raise QuestionAuthoringError("INSUFFICIENT_OPTIONS", "SENTENCE_ORDERING requires at least 3 segments")
        _require_letter_sequence(labels, item_type)
        order = draft.answer_schema.get("order")
        complete = isinstance(order, (list, tuple)) and len(order) == len(labels)
        if not complete or sorted(map(str, order)) != sorted(labels):
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY", f"SENTENCE_ORDERING answer_schema['order'] must list every segment once: {labels}"
            )
        # the segments are shown in their authored order: written already in the right order, they give it away
        if list(order) == labels:
            raise QuestionAuthoringError(
                "ORDER_NOT_SCRAMBLED", "SENTENCE_ORDERING segments must be entered scrambled, not in the answer order"
            )
        scoring = draft.answer_schema.get("scoring", "ALL_OR_NOTHING")
        if scoring not in ORDERING_SCORING_RULES:
            raise QuestionAuthoringError(
                "INVALID_SCORING", f"SENTENCE_ORDERING scoring must be one of {ORDERING_SCORING_RULES}"
            )
        return

    raise QuestionAuthoringError("UNSUPPORTED_ITEM_TYPE", f"Unsupported item_type: {item_type}")


# --- the language item types (GĐ 2A) ------------------------------------------------------------------------------

MULTI_SCORING_RULES = ("ALL_OR_NOTHING", "PER_OPTION")
ORDERING_SCORING_RULES = ("ALL_OR_NOTHING", "PER_POSITION")
MAX_BLANKS = 30
MAX_ACCEPTED_PER_BLANK = 20
MAX_TYPO_TOLERANCE = 2
BLANK_MARKER_RE = re.compile(r"\[\[(\d{1,2})\]\]")


MAX_TRANSCRIPT_SEGMENTS = 1000
MAX_SEGMENT_CHARS = 2000


def audio_asset_ids(body: Mapping[str, Any]) -> list[str]:
    """The audio assets of a stimulus body: `media` entries `{"type": "audio", "asset_id": ...}`."""
    media = body.get("media")
    if not isinstance(media, (list, tuple)):
        return []
    return [
        str(m["asset_id"])
        for m in media
        if isinstance(m, Mapping) and m.get("type") == "audio" and isinstance(m.get("asset_id"), str)
    ]


def validate_stimulus_fields(
    stimulus_type: str, body: Mapping[str, Any], transcript: Mapping[str, Any] | None, max_plays: int | None
) -> None:
    """A stimulus is well formed: its type is known; an AUDIO_CLIP names its audio in `body.media`, may limit how
    often it is played (1..10) and may carry a timed transcript `{"segments": [{"start": s, "end": s, "speaker":
    "...", "text": "..."}]}` (starts in order, each end after its start). No other stimulus has a transcript or a
    play limit."""
    if stimulus_type not in set(StimulusType):
        raise QuestionAuthoringError("INVALID_STIMULUS_TYPE", f"unknown stimulus_type {stimulus_type!r}")
    if stimulus_type != StimulusType.AUDIO_CLIP:
        if transcript is not None or max_plays is not None:
            raise QuestionAuthoringError("AUDIO_ONLY_FIELDS", "transcript and max_plays belong to an AUDIO_CLIP")
        return
    if not audio_asset_ids(body):
        raise QuestionAuthoringError("MISSING_AUDIO", 'AUDIO_CLIP needs body.media [{"type": "audio", ...}]')
    bad_plays = isinstance(max_plays, bool) or not isinstance(max_plays, int) or not 1 <= max_plays <= 10
    if max_plays is not None and bad_plays:
        raise QuestionAuthoringError("INVALID_MAX_PLAYS", "max_plays must be 1..10")
    if transcript is None:
        return
    segments = transcript.get("segments") if isinstance(transcript, Mapping) else None
    if not isinstance(segments, (list, tuple)) or not segments or len(segments) > MAX_TRANSCRIPT_SEGMENTS:
        raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"transcript needs 1..{MAX_TRANSCRIPT_SEGMENTS} segments")
    last_start = -1.0
    for n, seg in enumerate(segments, start=1):
        if not isinstance(seg, Mapping):
            raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"segment {n} must be an object")
        start, end, line = seg.get("start"), seg.get("end"), seg.get("text")
        if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0:
            raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"segment {n}: start must be a number of seconds >= 0")
        if start < last_start:
            raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"segment {n} starts before the previous one")
        if end is not None and (isinstance(end, bool) or not isinstance(end, (int, float)) or end <= start):
            raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"segment {n}: end must come after start")
        if not isinstance(line, str) or not line.strip() or len(line) > MAX_SEGMENT_CHARS:
            raise QuestionAuthoringError(
                "INVALID_TRANSCRIPT", f"segment {n}: text must be 1..{MAX_SEGMENT_CHARS} chars"
            )
        speaker = seg.get("speaker")
        if speaker is not None and (not isinstance(speaker, str) or len(speaker) > 40):
            raise QuestionAuthoringError("INVALID_TRANSCRIPT", f"segment {n}: speaker must be a short text")
        last_start = float(start)


IELTS_TRAIT_CODES = ("TA", "CC", "LR", "GRA")


def _validate_rubric_traits(traits: Any) -> None:
    """An ESSAY graded criterion by criterion (IELTS Writing): {"scale": "IELTS_BAND", "task": "TASK_1" | "TASK_2",
    "traits": ["TA", "CC", "LR", "GRA"]} (traits optional: all four)."""
    if not isinstance(traits, Mapping) or traits.get("scale") != "IELTS_BAND":
        raise QuestionAuthoringError("INVALID_RUBRIC_TRAITS", 'rubric_traits needs "scale": "IELTS_BAND"')
    if traits.get("task") not in ("TASK_1", "TASK_2"):
        raise QuestionAuthoringError("INVALID_RUBRIC_TRAITS", 'rubric_traits "task" must be TASK_1 or TASK_2')
    names = traits.get("traits", list(IELTS_TRAIT_CODES))
    if (
        not isinstance(names, (list, tuple))
        or not names
        or len(set(names)) != len(names)
        or not all(n in IELTS_TRAIT_CODES for n in names)
    ):
        raise QuestionAuthoringError("INVALID_RUBRIC_TRAITS", f"rubric_traits traits must be among {IELTS_TRAIT_CODES}")


def _require_letter_sequence(labels: Sequence[str], item_type: QuestionItemType) -> None:
    """The exam room labels these options A, B, C ... in their stored order and the learner answers with those labels,
    so the stored keys must already be A, B, C ... in order (otherwise a displayed label would not be its key)."""
    expected = [chr(ord("A") + i) for i in range(len(labels))]
    if list(labels) != expected:
        raise QuestionAuthoringError(
            "OPTION_KEYS_NOT_SEQUENTIAL", f"{item_type} option keys must be {expected} in order, got {list(labels)}"
        )


def _validate_fill_in_blank(draft: QuestionDraft) -> None:
    """`[[1]]`, `[[2]]` ... in the stem; `answer_schema.blanks` = {"1": ["accepted", "spelling variant"], ...}, every
    marker answered and every answer a marker. Optional: `case_sensitive` (default false), `max_words` per blank
    (IELTS "NO MORE THAN TWO WORDS"), `typo_tolerance` 0..2 (edits allowed on words of 5+ letters)."""
    markers = BLANK_MARKER_RE.findall(draft.stem_text)
    if not markers:
        raise QuestionAuthoringError("MISSING_BLANKS", "FILL_IN_BLANK stem needs at least one [[1]] marker")
    if len(markers) != len(set(markers)) or len(markers) > MAX_BLANKS:
        raise QuestionAuthoringError("INVALID_BLANKS", f"FILL_IN_BLANK markers must be unique, at most {MAX_BLANKS}")
    blanks = draft.answer_schema.get("blanks")
    if not isinstance(blanks, Mapping) or set(map(str, blanks)) != set(markers):
        raise QuestionAuthoringError(
            "INVALID_ANSWER_KEY", f"FILL_IN_BLANK answer_schema['blanks'] must answer exactly the markers {markers}"
        )
    for key, accepted in blanks.items():
        if (
            not isinstance(accepted, (list, tuple))
            or not accepted
            or len(accepted) > MAX_ACCEPTED_PER_BLANK
            or not all(isinstance(a, str) and a.strip() for a in accepted)
        ):
            raise QuestionAuthoringError(
                "INVALID_ANSWER_KEY", f"blank {key!r} needs 1..{MAX_ACCEPTED_PER_BLANK} non-empty accepted answers"
            )
    max_words = draft.answer_schema.get("max_words")
    if max_words is not None and (isinstance(max_words, bool) or not isinstance(max_words, int) or max_words < 1):
        raise QuestionAuthoringError("INVALID_MAX_WORDS", "max_words must be a positive integer")
    if max_words is not None:
        for key, accepted in blanks.items():
            if any(len(a.split()) > max_words for a in accepted):
                raise QuestionAuthoringError(
                    "ANSWER_EXCEEDS_MAX_WORDS", f"an accepted answer of blank {key!r} has more than {max_words} words"
                )
    typo = draft.answer_schema.get("typo_tolerance", 0)
    if isinstance(typo, bool) or not isinstance(typo, int) or not 0 <= typo <= MAX_TYPO_TOLERANCE:
        raise QuestionAuthoringError("INVALID_TYPO_TOLERANCE", f"typo_tolerance must be 0..{MAX_TYPO_TOLERANCE}")
    if not isinstance(draft.answer_schema.get("case_sensitive", False), bool):
        raise QuestionAuthoringError("INVALID_ANSWER_KEY", "case_sensitive must be a boolean")


def _validate_matching(draft: QuestionDraft) -> None:
    """Options are the prompts (keys "1", "2" ...) and the choices (keys "A", "B" ...); `answer_schema.pairs` maps every
    prompt to a choice. A choice may serve several prompts unless `unique_choices` is true."""
    labels = _option_labels(draft.options)
    prompts = [lbl for lbl in labels if lbl.isdigit()]
    choices = [lbl for lbl in labels if not lbl.isdigit()]
    if len(prompts) < 2 or len(choices) < 2:
        raise QuestionAuthoringError("INSUFFICIENT_OPTIONS", "MATCHING requires at least 2 prompts and 2 choices")
    if prompts != [str(i + 1) for i in range(len(prompts))]:
        raise QuestionAuthoringError("OPTION_KEYS_NOT_SEQUENTIAL", f"MATCHING prompt keys must be 1..{len(prompts)}")
    if choices != [chr(ord("A") + i) for i in range(len(choices))]:
        raise QuestionAuthoringError("OPTION_KEYS_NOT_SEQUENTIAL", "MATCHING choice keys must be A, B, C ... in order")
    pairs = draft.answer_schema.get("pairs")
    if not isinstance(pairs, Mapping) or set(map(str, pairs)) != set(prompts):
        raise QuestionAuthoringError("INVALID_ANSWER_KEY", "MATCHING answer_schema['pairs'] must answer every prompt")
    if not all(isinstance(v, str) and v in choices for v in pairs.values()):
        raise QuestionAuthoringError("INVALID_ANSWER_KEY", f"every MATCHING pair must name one of {choices}")
    unique = draft.answer_schema.get("unique_choices", False)
    if not isinstance(unique, bool):
        raise QuestionAuthoringError("INVALID_ANSWER_KEY", "unique_choices must be a boolean")
    if unique and len(set(pairs.values())) != len(pairs):
        raise QuestionAuthoringError("INVALID_ANSWER_KEY", "unique_choices: a choice is used for two prompts")


def assert_version_mutable(version: QuestionVersionState) -> None:
    """Prevent in-place edits on frozen/published versions (`is_immutable=True`)."""
    if version.is_immutable:
        raise QuestionAuthoringError(
            "QUESTION_VERSION_IMMUTABLE",
            f"Question version v{version.version_no} is immutable; create v{version.version_no + 1} instead",
        )


def edit_draft_version(version: QuestionVersionState, *, new_draft: QuestionDraft) -> QuestionVersionState:
    """Edit an unpublished draft version in place after validating the updated draft."""
    assert_version_mutable(version)
    validate_question_draft(new_draft)
    detached = replace(new_draft, answer_schema=_plain(new_draft.answer_schema))
    return replace(version, draft=detached, content_hash=_compute_draft_hash(detached))


def publish_version(version: QuestionVersionState, *, approved_by: str) -> QuestionVersionState:
    """Freeze a validated version: recompute the content hash and make `answer_schema` read-only."""
    if not isinstance(approved_by, str) or not approved_by.strip():
        raise QuestionAuthoringError("MISSING_APPROVER", "approved_by is required to freeze version")
    assert_version_mutable(version)
    validate_question_draft(version.draft)
    frozen_draft = replace(version.draft, answer_schema=_freeze(version.draft.answer_schema))
    return replace(
        version,
        draft=frozen_draft,
        content_hash=_compute_draft_hash(frozen_draft),
        is_immutable=True,
        approved_by=approved_by,
    )


def fork_next_version(
    current: QuestionVersionState,
    *,
    new_draft: QuestionDraft,
    change_reason: str,
    created_by: str,
) -> QuestionVersionState:
    """Create `version_no + 1` as a new mutable draft; only an immutable (published) version may be forked."""
    if not current.is_immutable:
        raise QuestionAuthoringError(
            "VERSION_NOT_PUBLISHED",
            f"Question version v{current.version_no} is still a draft; edit it instead of forking",
        )
    if not isinstance(change_reason, str) or not change_reason.strip():
        raise QuestionAuthoringError("MISSING_CHANGE_REASON", "Creating next version requires change_reason")
    if not isinstance(created_by, str) or not created_by.strip():
        raise QuestionAuthoringError("MISSING_AUTHOR", "created_by is required")
    validate_question_draft(new_draft)
    detached = replace(new_draft, answer_schema=_plain(new_draft.answer_schema))
    return QuestionVersionState(
        question_id=current.question_id,
        tenant_id=current.tenant_id,
        version_no=current.version_no + 1,
        draft=detached,
        content_hash=_compute_draft_hash(detached),
        is_immutable=False,
        change_reason=change_reason.strip(),
        created_by=created_by,
        approved_by=None,
    )
