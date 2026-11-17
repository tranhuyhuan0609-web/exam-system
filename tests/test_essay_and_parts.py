from decimal import Decimal

import pytest

from app import question_rules as rules
from app.ai.schemas import EssayGrade
from app.application.categories import create_category
from app.models import Exam, ExamQuestion, Question, QuestionType


class FakeGrader:
    def __init__(self, points=0.8, fail=False):
        self.points, self.fail, self.calls = points, fail, []

    async def grade_essays(self, items):
        self.calls.append(items)
        if self.fail:
            raise RuntimeError("model down")
        return [
            EssayGrade(
                number=i.number, reference_solution="LOI_GIAI_AI", feedback="Em làm đúng hướng", points=self.points
            )
            for i in items
        ]


@pytest.fixture
def mixed_exam(db):
    """Fixed exam: 2 multiple choice, 1 true/false, 1 short answer, 1 essay (2 points). 20 minutes."""

    async def _make(s):
        subject = await create_category(s, "Vật lí 12", slug="vat-li-12")

        def q(kind, n, **extra):
            return Question(
                root_id=subject.id,
                category_id=subject.id,
                difficulty="UNDERSTANDING",
                question_type=kind,
                content=f"{kind.value} {n}",
                **extra,
            )

        questions = [
            q(
                QuestionType.MULTIPLE_CHOICE,
                1,
                choices=[
                    {"id": "a", "content": "x", "is_correct": True},
                    {"id": "b", "content": "y", "is_correct": False},
                ],
            ),
            q(
                QuestionType.MULTIPLE_CHOICE,
                2,
                choices=[
                    {"id": "c", "content": "x", "is_correct": True},
                    {"id": "d", "content": "y", "is_correct": False},
                ],
            ),
            q(
                QuestionType.TRUE_FALSE,
                1,
                choices=[{"id": f"s{i}", "content": "ý", "is_correct": True} for i in range(4)],
            ),
            q(QuestionType.SHORT_ANSWER, 1, choices=[], accepted_answers=["30"]),
            q(QuestionType.ESSAY, 1, choices=[], points=Decimal("2"), explanation="LOI_GIAI_MAU"),
        ]
        s.add_all(questions)
        exam = Exam(
            root_id=subject.id, category_id=subject.id, title="Đề đủ 4 phần", duration_seconds=1200, is_published=True
        )
        s.add(exam)
        await s.flush()
        s.add_all(ExamQuestion(exam_id=exam.id, question_id=x.id, position=i) for i, x in enumerate(questions, 1))
        return exam.id, {x.question_type.value + str(x.content[-1]): x.id for x in questions}

    return db(_make)


@pytest.fixture
def student(client, make_user):
    make_user("hs@example.com")
    client.post("/login", data={"email": "hs@example.com", "password": "password123"})
    return client


def start(client, exam_id, parts=None):
    data = {"custom": "1", "parts": parts} if parts is not None else {}
    r = client.post(f"/exams/{exam_id}/start", data=data, follow_redirects=False)
    return r, (
        int(r.headers["location"].rsplit("/", 1)[1]) if r.headers.get("location", "").startswith("/attempts/") else None
    )


# ---------------------------------------------------------------- rules


def test_essay_rules():
    assert rules.validate("ESSAY", "Giải bài toán", []) == []
    assert rules.validate("ESSAY", "", []) == ["Thiếu nội dung câu hỏi."]
    assert rules.max_points("ESSAY") == Decimal("1") and rules.max_points("ESSAY", "2.5") == Decimal("2.5")
    assert rules.parse_essay_points("1,5") == (Decimal("1.50"), None)
    assert rules.parse_essay_points("") == (None, None)
    assert rules.parse_essay_points("50")[1] and rules.parse_essay_points("abc")[1]


# ---------------------------------------------------------------- student chooses the parts








# ---------------------------------------------------------------- essays and AI grading








# ---------------------------------------------------------------- admin


