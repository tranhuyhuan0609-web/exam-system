from decimal import Decimal

import pytest

from app import question_rules as rules
from app.application.categories import create_category
from app.attempts import clean_answers, grade
from app.question_import import parse_file, parse_text

# ---------------------------------------------------------------- rules


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1.50", "1,5"), ("01,5", "1,5"), (" 30 ", "30"), ("-0,0", "0"), ("+3", "3"), ("−2,5", "-2,5"), ("abc", "abc")],
)
def test_normalize_short_answer(raw, expected):
    assert rules.normalize_short_answer(raw) == expected


def test_short_answer_matching_and_number_extraction():
    assert rules.short_answer_matches("1.5", ["1,50"])
    assert rules.short_answer_matches("30", ["29", "30"])
    assert not rules.short_answer_matches("", ["0"])
    assert not rules.short_answer_matches(None, ["0"])
    assert rules.extract_number("30 cm") == "30"
    assert rules.extract_number("≈ 1,25.10^5 Pa") == "1,25"
    assert rules.extract_number("không có số") is None
    assert rules.split_accepted("1,25; 1,3 |1.3") == ["1,25", "1,3", "1.3"]


@pytest.mark.parametrize(
    "text", ["Đ S Đ S", "ĐSĐS", "a) Đúng b) Sai c) Đúng d) Sai", "a-Đ, b-S, c-Đ, d-S", "D S D S", "T F T F"]
)
def test_parse_truths_accepts_common_formats(text):
    assert rules.parse_truths(text) == [True, False, True, False]


def test_true_false_points_follow_thpt_table():
    assert [rules.true_false_points(n) for n in range(5)] == [
        Decimal("0"),
        Decimal("0.1"),
        Decimal("0.25"),
        Decimal("0.5"),
        Decimal("1"),
    ]


def test_validate_per_type():
    assert rules.validate("TRUE_FALSE", "Hỏi", ["a", "b", "c"], truths=[True, False, True])[0].startswith(
        "Câu Đúng/Sai cần đúng 4 ý"
    )
    assert "Đúng hoặc Sai" in " ".join(rules.validate("TRUE_FALSE", "Hỏi", ["a", "b", "c", "d"], truths=[True, None]))
    assert rules.validate("TRUE_FALSE", "Hỏi", ["a", "b", "c", "d"], truths=[True, False, False, True]) == []
    assert "cần đáp án" in rules.validate("SHORT_ANSWER", "Hỏi", [], accepted=[])[0]
    assert rules.validate("SHORT_ANSWER", "Hỏi", [], accepted=["30"]) == []


# ---------------------------------------------------------------- grading


SNAPSHOT = {
    "questions": [
        {
            "id": 1,
            "type": "MULTIPLE_CHOICE",
            "choices": [{"id": "a", "is_correct": True}, {"id": "b", "is_correct": False}],
        },
        {
            "id": 2,
            "type": "TRUE_FALSE",
            "choices": [
                {"id": "s1", "is_correct": True},
                {"id": "s2", "is_correct": False},
                {"id": "s3", "is_correct": True},
                {"id": "s4", "is_correct": False},
            ],
        },
        {"id": 3, "type": "SHORT_ANSWER", "choices": [], "accepted_answers": ["1,5"]},
    ]
}


def test_grading_mixed_paper_uses_thpt_points_scaled_to_ten():
    answers = {"1": "a", "2": {"s1": True, "s2": False, "s3": False, "s4": False}, "3": "1.50"}
    result = grade(SNAPSHOT, answers)
    # 0.25 (MC) + 0.5 (3/4 statements) + 0.25 (short answer) = 1.0 of 1.5
    assert (result.points, result.max_points, result.correct_count) == (Decimal("1.0"), Decimal("1.5"), 2)
    assert result.score == Decimal("6.67")
    perfect = {"1": "a", "2": {"s1": True, "s2": False, "s3": True, "s4": False}, "3": "1,5"}
    assert grade(SNAPSHOT, perfect).score == Decimal("10.00")
    assert grade(SNAPSHOT, {}).score == Decimal("0.00")


def test_clean_answers_checks_shape_per_type():
    dirty = {
        "1": {"a": True},  # MC must be a choice id
        "2": {"s1": True, "s2": "yes", "zz": False},  # non-bool and unknown statements dropped
        "3": "  42 " + "9" * 50,  # trimmed and capped
        "99": "a",
    }
    cleaned = clean_answers(SNAPSHOT, dirty)
    assert cleaned == {"2": {"s1": True}, "3": ("42 " + "9" * 50)[: rules.SHORT_ANSWER_MAX_LEN]}


# ---------------------------------------------------------------- file import


def test_text_import_detects_true_false_and_short_answer():
    text = (
        "Câu 1: Phát biểu nào đúng?\n"
        "a) Ý một\tb) Ý hai\n"
        "c) Ý ba\n"
        "d) Ý bốn\n"
        "Đáp án: a) Đúng b) Sai c) Sai d) Đúng\n"
        "Câu 2: Tính độ sâu (m).\n"
        "Đáp án: 30\n"
        "Câu 3: Trắc nghiệm\nA. x\nB. y\nĐáp án: B\n"
    )
    tf, sa, mc = parse_text(text)
    assert (tf.type, tf.choices, tf.truths, tf.errors) == (
        "TRUE_FALSE",
        ["Ý một", "Ý hai", "Ý ba", "Ý bốn"],
        [True, False, False, True],
        [],
    )
    assert (sa.type, sa.answers, sa.choices) == ("SHORT_ANSWER", ["30"], [])
    assert (mc.type, mc.correct) == ("MULTIPLE_CHOICE", 1)
    # Validation runs through parse_file.
    (bad,) = parse_file("de.txt", "Câu 1: Thiếu đáp án ngắn".encode())
    assert any("cần đáp án" in e for e in bad.errors)


# ---------------------------------------------------------------- admin form + student flow


@pytest.fixture
def subject_scope(db):
    async def _make(s):
        subject = await create_category(s, "Vật lí 12", slug="vat-li-12")
        return subject.id

    return db(_make)




