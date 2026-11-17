from decimal import Decimal

from app.attempts import clean_answers, grade

# Fixture paper: questions 1..3, correct choice ids "q{i}a", wrong ones "q{i}b".


def submit(client, attempt_id, answers):
    return client.post(f"/api/attempts/{attempt_id}/submit", json={"answers": answers})


def question_ids(client, attempt_id) -> list[int]:
    return [q["id"] for q in client.get(f"/api/attempts/{attempt_id}/paper").json()["questions"]]


def test_grade_scores_on_a_ten_point_scale():
    snapshot = {
        "questions": [
            {"id": i, "choices": [{"id": "ok", "is_correct": True}, {"id": "no", "is_correct": False}]}
            for i in range(1, 4)
        ]
    }
    assert grade(snapshot, {"1": "ok", "2": "ok", "3": "ok"}).score == Decimal("10.00")
    result = grade(snapshot, {"1": "ok", "2": "no"})
    assert (result.correct_count, result.total, result.score) == (1, 3, Decimal("3.33"))
    assert grade(snapshot, {}).score == Decimal("0.00")
    # Unknown questions, unknown choices and non-dict payloads are dropped.
    assert clean_answers(snapshot, {"1": "ok", "2": "hack", "99": "ok", 3: "no"}) == {"1": "ok", "3": "no"}
    assert clean_answers(snapshot, ["ok"]) == {}
















