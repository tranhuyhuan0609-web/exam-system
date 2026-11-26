"""GĐ 2A, pure parts: the language item types (authoring + deterministic grading), the exam-room labels of a MATCHING
item and the audio clip's play limit, the language frameworks and IELTS bands, IELTS Writing by rubric traits."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from app.contracts.blueprints import BlueprintContract, BlueprintMatrixCell, SectionSpecContract
from app.contracts.enums import QuestionItemType as T
from app.contracts.scoring import round_ielts_band
from app.infrastructure.ai_solver import AiProviderError
from app.modules.assembly.public import PermutationItemInput, generate_attempt_permutation
from app.modules.delivery.public import sanitize_exam_paper
from app.modules.frameworks.internal.blueprints import validate_blueprint
from app.modules.frameworks.internal.language import (
    IELTS_FRAMEWORKS,
    LANGUAGE_FRAMEWORKS,
    ielts_band_from_raw,
    ielts_writing_band,
)
from app.modules.grading.internal.essay_ai import EssayItem, band_to_points, half_band, score_by_traits
from app.modules.grading.internal.scoring import GradingItemInput, blank_matches, grade_item, normalize_answer_text
from app.modules.grading.internal.service import answer_key_for, student_response_for
from app.modules.questions.internal.authoring import (
    DifficultyLevel,
    QuestionAuthoringError,
    QuestionDraft,
    QuestionItemType,
    QuestionOptionDraft,
    validate_question_draft,
    validate_stimulus_fields,
)


def draft(
    item_type: str, stem: str, answer: dict[str, Any], options: tuple[tuple[str, str], ...] = ()
) -> QuestionDraft:
    return QuestionDraft(
        item_type=QuestionItemType(item_type),
        difficulty_level=DifficultyLevel.TH,
        stem_text=stem,
        options=tuple(QuestionOptionDraft(label=k, content_text=v) for k, v in options),
        answer_schema=answer,
    )


def grade(item_type: str, schema: dict[str, Any], payload: dict[str, Any], points: str = "1.00"):
    return grade_item(
        GradingItemInput(
            item_id="q",
            item_type=T(item_type),
            max_points=Decimal(points),
            answer_key=answer_key_for(item_type, schema, None),
            student_response=student_response_for(item_type, payload),
        )
    )


ABCD = (("A", "London"), ("B", "Paris"), ("C", "Rome"), ("D", "Madrid"))


# --- MULTIPLE_SELECT ------------------------------------------------------------------------------------------------


def test_multiple_select_is_all_or_nothing_by_default_and_per_option_on_request():
    schema = {"correct_options": ["A", "C"]}
    assert grade("MULTIPLE_SELECT", schema, {"selected_keys": ["C", "A"]}).earned_points == Decimal("1.00")
    assert grade("MULTIPLE_SELECT", schema, {"selected_keys": ["A"]}).earned_points == Decimal("0.00")
    assert grade("MULTIPLE_SELECT", schema, {"selected_keys": ["A", "B", "C"]}).earned_points == Decimal("0.00")
    per = {**schema, "scoring": "PER_OPTION"}
    assert grade("MULTIPLE_SELECT", per, {"selected_keys": ["a"]}, "2.00").earned_points == Decimal("1.00")
    # a wrong pick cancels a right one; never below 0
    assert grade("MULTIPLE_SELECT", per, {"selected_keys": ["A", "B"]}).earned_points == Decimal("0.00")
    assert grade("MULTIPLE_SELECT", per, {"selected_keys": ["B", "D"]}).earned_points == Decimal("0.00")
    assert grade("MULTIPLE_SELECT", per, {"selected_keys": "A"}).earned_points == Decimal("0.00"), "malformed = blank"


def test_multiple_select_authoring_needs_sequential_keys_and_a_known_rule():
    validate_question_draft(draft("MULTIPLE_SELECT", "Choose TWO", {"correct_options": ["A", "C"]}, ABCD))
    shuffled = (("B", "x"), ("A", "y"), ("C", "z"))
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_question_draft(draft("MULTIPLE_SELECT", "Choose", {"correct_options": ["A"]}, shuffled))
    assert exc.value.code == "OPTION_KEYS_NOT_SEQUENTIAL"
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_question_draft(draft("MULTIPLE_SELECT", "x", {"correct_options": ["A"], "scoring": "HALF"}, ABCD))
    assert exc.value.code == "INVALID_SCORING"


# --- FILL_IN_BLANK ---------------------------------------------------------------------------------------------------

GAP = "The museum opens at [[1]] and the ticket costs [[2]] pounds."
GAP_KEY = {"blanks": {"1": ["9 am", "9.00 am", "nine o'clock"], "2": ["15", "fifteen"]}, "max_words": 2}


def test_fill_in_blank_accepts_listed_variants_case_spacing_and_curly_quotes_per_blank():
    validate_question_draft(draft("FILL_IN_BLANK", GAP, GAP_KEY))
    full = grade("FILL_IN_BLANK", GAP_KEY, {"blanks": {"1": "  9  AM. ", "2": "Fifteen"}}, "2.00")
    assert (full.earned_points, full.is_correct, full.matched_sub_items) == (Decimal("2.00"), True, 2)
    curly = grade("FILL_IN_BLANK", GAP_KEY, {"blanks": {"1": "nine o’clock", "2": "16"}}, "2.00")
    assert (curly.earned_points, curly.matched_sub_items) == (Decimal("1.00"), 1)
    # IELTS "NO MORE THAN TWO WORDS": a longer answer is wrong even if it contains the key
    assert grade("FILL_IN_BLANK", GAP_KEY, {"blanks": {"1": "at 9 am", "2": "15"}}).matched_sub_items == 1
    assert grade("FILL_IN_BLANK", GAP_KEY, {"blanks": {"1": 9}}).earned_points == Decimal("0.00")


def test_fill_in_blank_typos_only_when_allowed_on_long_words_and_never_on_numbers():
    key = {"blanks": {"1": ["accommodation"], "2": ["1990"]}, "typo_tolerance": 1}
    assert grade("FILL_IN_BLANK", key, {"blanks": {"1": "accomodation", "2": "1990"}}).is_correct
    assert not grade("FILL_IN_BLANK", key, {"blanks": {"1": "acomodation", "2": "1990"}}).is_correct, "2 edits"
    assert grade("FILL_IN_BLANK", key, {"blanks": {"1": "accommodation", "2": "1991"}}).matched_sub_items == 1
    strict = {"blanks": {"1": ["accommodation"]}}
    assert not grade("FILL_IN_BLANK", strict, {"blanks": {"1": "accomodation"}}).is_correct
    case = {"blanks": {"1": ["Paris"]}, "case_sensitive": True}
    assert not grade("FILL_IN_BLANK", case, {"blanks": {"1": "paris"}}).is_correct
    assert normalize_answer_text("  Well - known ,") == "well-known"


@pytest.mark.parametrize(
    ("stem", "answer", "code"),
    [
        ("No blank here", {"blanks": {"1": ["x"]}}, "MISSING_BLANKS"),
        ("A [[1]] B [[1]]", {"blanks": {"1": ["x"]}}, "INVALID_BLANKS"),
        ("A [[1]] B [[2]]", {"blanks": {"1": ["x"]}}, "INVALID_ANSWER_KEY"),
        ("A [[1]]", {"blanks": {"1": []}}, "INVALID_ANSWER_KEY"),
        ("A [[1]]", {"blanks": {"1": ["three long words"]}, "max_words": 2}, "ANSWER_EXCEEDS_MAX_WORDS"),
        ("A [[1]]", {"blanks": {"1": ["x"]}, "typo_tolerance": 5}, "INVALID_TYPO_TOLERANCE"),
    ],
)
def test_fill_in_blank_authoring_errors(stem, answer, code):
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_question_draft(draft("FILL_IN_BLANK", stem, answer))
    assert exc.value.code == code


def test_blank_matching_helper_is_exported_for_reuse():
    key = answer_key_for("FILL_IN_BLANK", {"blanks": {"1": ["colour", "color"]}}, None)
    assert blank_matches("COLOR", key.blanks["1"], key)


# --- MATCHING / SENTENCE_ORDERING -------------------------------------------------------------------------------

MATCH_OPTIONS = (("1", "Paragraph A"), ("2", "Paragraph B"), ("3", "Paragraph C"),
                 ("A", "a history"), ("B", "a cause"), ("C", "an example"), ("D", "a prediction"))  # fmt: skip


def test_matching_scores_each_pair_and_checks_prompts_and_choices():
    key = {"pairs": {"1": "B", "2": "D", "3": "B"}}
    validate_question_draft(draft("MATCHING", "Match each paragraph", key, MATCH_OPTIONS))
    result = grade("MATCHING", key, {"pairs": {"1": "b", "2": "A", "3": "B"}}, "3.00")
    assert (result.earned_points, result.matched_sub_items, result.is_correct) == (Decimal("2.00"), 2, False)
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_question_draft(draft("MATCHING", "x", {**key, "unique_choices": True}, MATCH_OPTIONS))
    assert exc.value.code == "INVALID_ANSWER_KEY"
    with pytest.raises(QuestionAuthoringError):
        validate_question_draft(draft("MATCHING", "x", {"pairs": {"1": "Z", "2": "A", "3": "A"}}, MATCH_OPTIONS))


def test_sentence_ordering_refuses_segments_entered_in_answer_order_and_scores_exactly_or_per_position():
    segs = (("A", "Then he left."), ("B", "Tom woke up."), ("C", "He had breakfast."))
    key = {"order": ["B", "C", "A"]}
    validate_question_draft(draft("SENTENCE_ORDERING", "Put in order", key, segs))
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_question_draft(draft("SENTENCE_ORDERING", "Put in order", {"order": ["A", "B", "C"]}, segs))
    assert exc.value.code == "ORDER_NOT_SCRAMBLED", "authored in the answer order, the paper would give it away"
    assert grade("SENTENCE_ORDERING", key, {"order": ["b", "c", "a"]}).is_correct
    assert grade("SENTENCE_ORDERING", key, {"order": ["B", "A", "C"]}).earned_points == Decimal("0.00")
    per = {**key, "scoring": "PER_POSITION"}
    assert grade("SENTENCE_ORDERING", per, {"order": ["B", "A", "C"]}, "3.00").earned_points == Decimal("1.00")


def test_the_exam_room_keeps_matching_labels_and_the_clip_play_limit_but_never_a_transcript():
    q1, q2, stim = uuid4(), uuid4(), uuid4()
    raw = [
        {"question_version_id": q1, "item_type": "MATCHING", "section_code": "READING", "stimulus_id": stim,
         "stem_json": {"text": "Match"},
         "options": [{"option_key": k, "content_json": {"text": v}, "sequence_order": i}
                     for i, (k, v) in enumerate(MATCH_OPTIONS)]},
        {"question_version_id": q2, "item_type": "FILL_IN_BLANK", "section_code": "LISTENING", "stimulus_id": stim,
         "stem_json": {"text": "Name: [[1]]"}, "options": []},
    ]  # fmt: skip
    perm = generate_attempt_permutation(
        [PermutationItemInput(q1, "READING", None, "MATCHING"),
         PermutationItemInput(q2, "LISTENING", None, "FILL_IN_BLANK")],
        attempt_seed=7,
    )
    paper = sanitize_exam_paper(
        attempt_id=uuid4(), assessment_version_id=uuid4(), deadline_at=datetime.now(UTC) + timedelta(hours=1),
        raw_questions=raw, permutation=perm,
        stimuli_by_id={stim: {"media": [{"type": "audio", "asset_id": str(uuid4())}], "max_plays": 1,
                              "transcript": "SECRET-TRANSCRIPT"}},
    )  # fmt: skip
    by_id = {q.question_version_id: q for q in paper.questions}
    assert [o.display_label for o in by_id[q1].options] == ["1", "2", "3", "A", "B", "C", "D"]
    assert by_id[q2].options == ()
    dumped = paper.model_dump_json()
    assert '"max_plays":1' in dumped
    assert "SECRET-TRANSCRIPT" not in dumped


# --- AUDIO_CLIP stimulus -----------------------------------------------------------------------------------------

AUDIO = {"media": [{"type": "audio", "asset_id": str(uuid4())}], "title": "Section 1"}


def test_an_audio_clip_names_its_audio_and_may_carry_a_timed_transcript_and_a_play_limit():
    transcript = {"segments": [{"start": 0, "end": 3.5, "speaker": "A", "text": "Good morning."},
                               {"start": 3.5, "text": "Hello."}]}  # fmt: skip
    validate_stimulus_fields("AUDIO_CLIP", AUDIO, transcript, 1)
    validate_stimulus_fields("AUDIO_CLIP", AUDIO, None, None)
    for body, tr, plays, code in (
        ({"title": "no audio"}, None, None, "MISSING_AUDIO"),
        (AUDIO, None, 0, "INVALID_MAX_PLAYS"),
        (AUDIO, {"segments": [{"start": 5, "text": "b"}, {"start": 1, "text": "a"}]}, None, "INVALID_TRANSCRIPT"),
        (AUDIO, {"segments": [{"start": 1, "end": 1, "text": "a"}]}, None, "INVALID_TRANSCRIPT"),
        (AUDIO, {"segments": []}, None, "INVALID_TRANSCRIPT"),
    ):
        with pytest.raises(QuestionAuthoringError) as exc:
            validate_stimulus_fields("AUDIO_CLIP", body, tr, plays)
        assert exc.value.code == code
    with pytest.raises(QuestionAuthoringError) as exc:
        validate_stimulus_fields("READING_PASSAGE", {"text": "x"}, None, 1)
    assert exc.value.code == "AUDIO_ONLY_FIELDS"


# --- frameworks and bands ----------------------------------------------------------------------------------------


def test_language_frameworks_are_consistent_and_a_listening_section_mixes_item_types():
    for _name, specs in LANGUAGE_FRAMEWORKS.values():
        for spec in specs:
            assert spec.total_questions == sum(s.question_count for s in spec.sections)
            assert spec.total_points == sum((s.section_points for s in spec.sections), Decimal("0"))
    listening = IELTS_FRAMEWORKS[0]
    mixed = SectionSpecContract(
        section_code="LISTENING", item_type=T.FILL_IN_BLANK, question_count=40, points_per_question=Decimal("1.00"),
        allowed_item_types=(T.FILL_IN_BLANK, T.SINGLE_CHOICE, T.MATCHING),
    )  # fmt: skip
    cells = (
        BlueprintMatrixCell(taxonomy_node_code="ielts.l.s1", cognitive_level="NB", item_type=T.FILL_IN_BLANK,
                            required_count=25),
        BlueprintMatrixCell(taxonomy_node_code="ielts.l.s2", cognitive_level="TH", item_type=T.SINGLE_CHOICE,
                            required_count=10),
        BlueprintMatrixCell(taxonomy_node_code="ielts.l.s3", cognitive_level="VD", item_type=T.MATCHING,
                            required_count=5),
    )  # fmt: skip
    bp = BlueprintContract(
        framework_code="IELTS_ACADEMIC", subject_code="LISTENING", duration_seconds=1800,
        total_points=Decimal("40.00"), sections=(mixed,), matrix_cells=cells,
    )  # fmt: skip
    assert validate_blueprint(bp, reference=listening) == ()
    wrong = mixed.model_copy(update={"item_type": T.ESSAY, "allowed_item_types": ()})
    errors = validate_blueprint(bp.model_copy(update={"sections": (wrong,), "matrix_cells": ()}), reference=listening)
    assert [e.code for e in errors] == ["INVALID_SECTION_ITEM_TYPE"]
    with pytest.raises(ValueError):
        SectionSpecContract(section_code="lower", item_type=T.ESSAY, question_count=1, points_per_question=Decimal(1))


def test_ielts_bands_round_like_the_official_scale():
    assert [str(round_ielts_band(x)) for x in ("6.125", "6.25", "6.625", "6.75", "9.4")] == [
        "6.0", "6.5", "6.5", "7.0", "9.0",
    ]  # fmt: skip
    assert ielts_band_from_raw("LISTENING", 30) == Decimal("7.0")
    assert ielts_band_from_raw("READING", 29) == Decimal("6.5")
    assert ielts_band_from_raw("LISTENING", 0) == Decimal("0.0")
    assert ielts_writing_band("6.0", "7.0") == Decimal("6.5")  # (6 + 2*7) / 3 = 6.67
    with pytest.raises(ValueError):
        ielts_band_from_raw("READING", 41)


# --- IELTS Writing by rubric traits ---------------------------------------------------------------------------------


class StubSolver:
    has_provider = True

    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    async def ask_json(self, prompt: str, images=()):
        self.prompts.append(prompt)
        return self.reply, "stub"


ESSAY = " ".join(["Some people believe that university education should be free for everyone."] * 30)


def essay_item(task: str, points: str) -> EssayItem:
    return EssayItem(
        question_version_id=str(uuid4()), stem_text="Write about education.", rubric="IELTS band descriptors",
        solution=None, student_answer=ESSAY, max_points=Decimal(points),
        rubric_traits={"scale": "IELTS_BAND", "task": task, "traits": ["TA", "CC", "LR", "GRA"]},
    )  # fmt: skip


def test_ielts_writing_is_scored_per_criterion_with_corrections_and_tips():
    item = essay_item("TASK_2", "2.00")
    solver = StubSolver({"essays": [{
        "item": 1, "traits": {"TA": 6.5, "CC": "7", "LR": 6.3, "GRA": 6},
        "feedback": "Bài viết rõ ý.",
        "corrections": [{"original": "should be free", "corrected": "should be free of charge",
                         "error_type": "VOCABULARY", "explanation": "Cụm tự nhiên hơn"}, {"original": ""}],
        "band_tips": ["Dùng thêm từ nối đa dạng", ""],
    }]})  # fmt: skip
    scores = asyncio.run(score_by_traits(solver, [item], attempt_id=uuid4()))
    score = scores[item.question_version_id]
    # 6.3 snaps to 6.5; mean (6.5 + 7 + 6.5 + 6) / 4 = 6.5
    assert score.extra["trait_bands"] == {"TA": "6.5", "CC": "7.0", "LR": "6.5", "GRA": "6.0"}
    assert score.extra["band"] == "6.5"
    assert score.points == band_to_points(Decimal("6.5"), Decimal("2.00")) == Decimal("1.44")
    assert len(score.extra["corrections"]) == 1 and score.extra["band_tips"] == ["Dùng thêm từ nối đa dạng"]
    assert score.extra["min_words"] == 250 and score.extra["word_count"] > 250
    assert "Task Achievement" in solver.prompts[0] and '"word_count"' in solver.prompts[0]


def test_a_missing_criterion_is_retried_not_guessed():
    item = essay_item("TASK_1", "1.00")
    solver = StubSolver({"essays": [{"item": 1, "traits": {"TA": 6, "CC": 6, "LR": 6}}]})
    with pytest.raises(AiProviderError):
        asyncio.run(score_by_traits(solver, [item], attempt_id=uuid4()))
    assert half_band("abc") is None and half_band(12) == Decimal("9.0")
