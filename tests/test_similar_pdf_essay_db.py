"""Pha 1.1, 1.3 and 1.4 on PostgreSQL, from a teacher's real flow (the seeded school, a scripted AI):

* SIMILAR: `POST /teacher/assessments/similar/draft` reads the teacher's paper slot by slot, proposes one question per
  slot, checks it with no access to its key (a different independent answer -> DISPUTED), never with a transaction
  open while the AI works; `.../similar/commit` publishes a paper of the approved questions with their points and
  assigns it to the class;
* PDF: `GET /assessments/{id}/pdf` prints the paper with no answer, the key only with `include_solutions=true`, for
  the teacher who made it; a learner or an author of the bank is refused, another paper is not found;
* essays: the INITIAL grade leaves the ESSAY at 0 (REQUIRES_RUBRIC_GRADING); the essay worker scores it with the AI
  (rounded to 0.25) as a RUBRIC_AI revision, and leaves a grade alone without an AI provider.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.contracts.autosave import compute_payload_hash
from app.db import SessionLocal
from app.main import app
from app.modules.assembly import router as assembly_router
from app.modules.assembly.internal import similar as similar_module
from app.modules.grading.public import grade_pending_essays_once
from tests.ai_fakes import fake_solver, no_ai_settings, watch_transactions
from tests.test_teacher_pdf_to_exam_room_db import _exam_pdf, _upload, world  # noqa: F401  (fixture)

GENERATED = {
    "items": [
        {"ref": 1, "version": 1, "stem": "Đạo hàm của hàm số y = x^3 - 12x là:",
         "options": ["3x^2 - 12", "3x^2 + 12", "x^2 - 12", "3x"], "answer": "A",
         "solution_steps": "y' = 3x^2 - 12", "difficulty_level": "NB"},
        {"ref": 2, "version": 1, "stem": "Giá trị lớn nhất của f(x) = -x^2 + 9 trên R là:",
         "options": ["7", "8", "9", "10"], "answer": "C", "solution_steps": "f(x) <= 9", "difficulty_level": "TH"},
        {"ref": 3, "version": 1, "stem": "Phương trình x^2 - 7x + 12 = 0 có nghiệm lớn nhất bằng bao nhiêu?",
         "answer": "4", "numeric_expression": "4", "solution_steps": "(x-3)(x-4) = 0", "difficulty_level": "TH"},
    ]
}  # fmt: skip
SCRIPT = {
    "câu hỏi TƯƠNG TỰ": GENERATED,  # the writer (its prompt also holds the originals: it must come first)
    "x^3 - 12x": {"answer": "A"},  # the independent solves of the new questions
    "-x^2 + 9": {"answer": "B"},  # ... this one disagrees with the writer's C
    "x^2 - 7x + 12": {"answer": "4"},
    "Dao ham cua ham so": {"answer": "A", "solution_steps": "y' = 3x^2 - 3"},  # the originals
}
ESSAY_RUBRIC = "Tính y' (0,5 điểm); giải y' = 0 (0,5 điểm); kết luận cực trị (1 điểm)"


async def _rows(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).mappings().all()


def _q(sql: str, **params):
    return asyncio.run(_rows(sql, **params))


@pytest.fixture
def printed():
    """The HTML each print would send to Chromium (no browser in the tests)."""
    pages: list[str] = []

    async def renderer(html: str, footer: str) -> bytes:
        pages.append(html)
        return b"%PDF-1.7 fake"

    app.dependency_overrides[assembly_router.get_pdf_renderer] = lambda: renderer
    yield pages
    app.dependency_overrides.pop(assembly_router.get_pdf_renderer, None)


def _draft(client, world, monkeypatch):  # noqa: F811
    solver, gemini = fake_solver(SCRIPT)
    world["state"]["solver"] = solver
    gemini.watch = watch_transactions(monkeypatch, similar_module)
    response = client.post(
        "/api/v1/teacher/assessments/similar/draft",
        headers=world["teacher"],
        files={"file": ("de-goc.pdf", _exam_pdf(), "application/pdf")},
        data={"subject_code": "math", "grade_band": "GRADE_12", "variation_count": "1"},
    )
    assert response.status_code == 200, response.text
    return response.json(), gemini


def test_similar_draft_keeps_the_structure_and_flags_what_the_independent_solve_disputes(client, world, monkeypatch):  # noqa: F811
    draft, gemini = _draft(client, world, monkeypatch)
    assert gemini.watch.io_inside_transaction == 0, "no transaction is open while the AI writes or checks"
    assert draft["slot_count"] == 4 and [s["slot_no"] for s in draft["slots"]] == [1, 2, 3, 4]
    slots = {s["slot_no"]: s for s in draft["slots"]}
    assert [s["item_type"] for s in draft["slots"]][:3] == ["SINGLE_CHOICE", "SINGLE_CHOICE", "SHORT_NUMERIC"]
    assert slots[2]["original"]["answer_schema"] == {"correct_option": "C"}, "the paper's own key is kept"

    one = slots[1]["candidates"][0]
    assert one["verification_flag"] == "VERIFIED" and one["question"]["answer_schema"] == {"correct_option": "A"}
    two = slots[2]["candidates"][0]
    assert two["verification_flag"] == "DISPUTED" and "INDEPENDENT_SOLVE_DISAGREES" in two["dispute_reasons"]
    assert two["checker_answer"] == {"correct_option": "B"}
    three = slots[3]["candidates"][0]
    assert three["question"]["answer_schema"] == {"value": "4"}
    # MATCH where the SymPy sandbox runs, UNVERIFIED where it cannot (never VERIFIED on a failed check)
    assert three["verification_flag"] in ("VERIFIED", "UNVERIFIED")
    assert three["question"]["content_hash"] != slots[3]["original"]["content_hash"]
    # the check solves the new stem on its own: neither the writer's key nor its worked solution is in its prompt
    check_prompts = [p for _, p in gemini.calls if "x^3 - 12x" in p and "TƯƠNG TỰ" not in p]
    assert check_prompts and all("y' = 3x^2 - 12" not in p for p in check_prompts), "the writer's solution stays out"


def test_similar_commit_publishes_the_approved_paper_and_an_essay_is_graded_by_the_ai(client, world, monkeypatch):  # noqa: F811
    draft, _ = _draft(client, world, monkeypatch)
    slots = {s["slot_no"]: s for s in draft["slots"]}

    def approved(slot_no: int, question: dict, points: str) -> dict:
        return {
            "slot_no": slot_no, "item_type": question["item_type"], "stem_text": question["stem_text"],
            "options": question["options"], "answer_schema": question["answer_schema"], "points": points,
            "difficulty_level": question["difficulty_level"], "solution_steps": question["solution_steps"],
        }  # fmt: skip

    body = {
        "title": "Đề tương tự - Đạo hàm",
        "subject_code": "math",
        "duration_minutes": 15,
        "class_id": str(world["class_id"]),
        "questions": [
            approved(1, slots[1]["candidates"][0]["question"], "0.25"),
            approved(2, slots[2]["original"], "0.25"),  # the teacher keeps the original of the disputed slot
            approved(3, slots[3]["candidates"][0]["question"], "0.5"),
            {
                "slot_no": 4,
                "item_type": "ESSAY",
                "stem_text": "Tìm cực trị của hàm số y = x^3 - 3x.",
                "answer_schema": {"rubric": ESSAY_RUBRIC, "max_points": 2},
                "points": "2",
            },  # fmt: skip
        ],
    }
    made = client.post("/api/v1/teacher/assessments/similar/commit", headers=world["teacher"], json=body)
    assert made.status_code == 201, made.text
    paper = made.json()
    assert paper["question_count"] == 4 and paper["assignment_id"]
    stored = _q(
        "SELECT q.stable_code, q.publication_status, q.verification_status FROM questions q "
        "WHERE q.tenant_id = :t AND q.stable_code LIKE 'SIM-%' ORDER BY q.stable_code",
        t=world["tenant_id"],
    )
    assert len(stored) == 4 and {(r["publication_status"], r["verification_status"]) for r in stored} == {
        ("PUBLISHED", "VERIFIED")
    }
    points = _q(
        "SELECT i.points FROM assessment_items i JOIN assessments a ON a.current_version_id = i.assessment_version_id "
        "WHERE a.id = :a ORDER BY i.sequence_order",
        a=uuid.UUID(paper["assessment_id"]),
    )
    assert [r["points"] for r in points] == [Decimal("0.25"), Decimal("0.25"), Decimal("0.50"), Decimal("2.00")]

    # the learner sits it and writes the essay
    start = client.post(
        "/api/v1/exam-sessions/start",
        headers=world["learner"],
        json={"assessment_id": paper["assessment_id"], "assignment_id": paper["assignment_id"]},
    )
    assert start.status_code == 201, start.text
    attempt = start.json()["attempt_id"]
    sheet = client.get(f"/api/v1/attempts/{attempt}/paper", headers=world["learner"]).json()
    for q in sheet["questions"]:
        if q["item_type"] != "ESSAY":
            continue
        payload = {"essay_text": "y' = 3x^2 - 3 = 0 nên x = 1 hoặc x = -1; hàm số đạt cực đại tại x = -1."}
        key = f"k-{uuid.uuid4().hex}"
        saved = client.put(
            f"/api/v1/attempts/{attempt}/responses/{q['question_version_id']}",
            headers={**world["learner"], "Idempotency-Key": key},
            json={"client_sequence": 1, "expected_response_version": 0, "idempotency_key": key,
                  "payload_hash": compute_payload_hash(payload), "response_payload": payload, "is_flagged": False},
        )  # fmt: skip
        assert saved.status_code == 200, saved.text
    assert client.post(f"/api/v1/attempts/{attempt}/submit", headers=world["learner"]).status_code == 200
    graded = client.post(f"/api/v1/attempts/{attempt}/grade", headers=world["teacher"], json={})
    assert graded.status_code == 201, graded.text
    first_total = Decimal(graded.json()["total_score"])
    essay = [d for d in graded.json()["items"] if d["item_type"] == "ESSAY"]
    assert essay and essay[0]["status"] == "REQUIRES_RUBRIC_GRADING"

    # without an AI provider the essay waits (no grade is forced)
    idle_solver, _ = fake_solver({}, settings=no_ai_settings())
    assert asyncio.run(grade_pending_essays_once(idle_solver, tenant_ids=[world["tenant_id"]])) == 0

    grader, calls = fake_solver(
        {"chấm bài tự luận": {"grades": [{"item": 1, "points": 1.6, "feedback": "Đúng đạo hàm, thiếu cực tiểu.",
                                           "reference_solution": "Cực đại tại x = -1, cực tiểu tại x = 1."}]}}
    )  # fmt: skip
    assert asyncio.run(grade_pending_essays_once(grader, tenant_ids=[world["tenant_id"]])) == 1
    assert ESSAY_RUBRIC in calls.calls[0][1] and "x = -1" in calls.calls[0][1]
    current = _q(
        "SELECT revision_no, grade_reason, total_score, item_details_json FROM grades "
        "WHERE attempt_id = :a AND is_current",
        a=uuid.UUID(attempt),
    )[0]
    assert (current["revision_no"], current["grade_reason"]) == (2, "RUBRIC_AI")
    scored = [d for d in current["item_details_json"] if d["item_type"] == "ESSAY"][0]
    assert scored["earned_points"] == "1.50" and scored["status"] == "RUBRIC_AI"  # 1.6 -> 1.50 (0.25 steps)
    assert scored["rubric_feedback"].startswith("Đúng đạo hàm") and scored["reference_solution"]
    assert current["total_score"] == first_total + Decimal("1.50")
    # nothing left: a second pass writes nothing
    assert asyncio.run(grade_pending_essays_once(grader, tenant_ids=[world["tenant_id"]])) == 0

    # the result page: a teacher's paper with no due date shows the result at once (IMMEDIATE) ...
    at_once = client.get(f"/api/v1/attempts/{attempt}/grade", headers=world["learner"])
    assert at_once.status_code == 200 and at_once.json()["visible_because"] == "REVEAL_POLICY", at_once.text
    # ... and when the teacher keeps results for a manual release, the learner waits for it
    held = client.patch(
        f"/api/v1/assignments/{paper['assignment_id']}",
        headers=world["teacher"],
        json={"reveal_policy": "MANUAL_RELEASE"},
    )
    assert held.status_code == 200, held.text
    hidden = client.get(f"/api/v1/attempts/{attempt}/grade", headers=world["learner"])
    assert hidden.status_code == 409 and hidden.json()["reason"] == "GRADE_NOT_RELEASED"
    staff = client.get(f"/api/v1/attempts/{attempt}/grade", headers=world["teacher"])
    assert staff.status_code == 200 and staff.json()["visible_because"] == "STAFF", staff.text
    released = client.post(f"/api/v1/grades/{staff.json()['grade_id']}/release", headers=world["teacher"])
    assert released.status_code == 200, released.text
    shown = client.get(f"/api/v1/attempts/{attempt}/grade", headers=world["learner"])
    assert shown.status_code == 200, shown.text
    report = shown.json()
    assert report["visible_because"] == "RELEASED" and report["released_at"]
    assert report["total_score"] == float(first_total + Decimal("1.50")) and report["max_score"] == 3.0
    essay_item = [i for i in report["items"] if i["item_type"] == "ESSAY"][0]
    assert (essay_item["status"], essay_item["earned_points"], essay_item["max_points"]) == ("RUBRIC_AI", 1.5, 2.0)
    assert essay_item["graded_by_ai"] and essay_item["rubric_feedback"] and essay_item["reference_solution"]
    assert all(
        isinstance(i["points"], float) and i["difficulty_level"] in ("NB", "TH", "VD", "VDC") for i in report["items"]
    )
    section = next(iter(report["section_breakdown"].values()))
    assert isinstance(section["score"], float) and isinstance(section["max_points"], float)
    # another learner of the school does not see it (as if it did not exist), nor without a token
    assert client.get(f"/api/v1/attempts/{uuid.uuid4()}/grade", headers=world["learner"]).status_code == 404
    assert client.get(f"/api/v1/attempts/{attempt}/grade", headers=world["author"]).status_code == 404
    assert client.get(f"/api/v1/attempts/{attempt}/grade").status_code == 401


def test_the_paper_prints_without_answers_and_with_them_only_on_request(client, world, printed):  # noqa: F811
    made = _upload(client, world, class_id=world["class_id"])
    assert made.status_code == 201, made.text
    paper_id = made.json()["assessment_id"]

    clean = client.get(f"/api/v1/assessments/{paper_id}/pdf", headers=world["teacher"])
    assert clean.status_code == 200, clean.text
    assert clean.headers["content-type"] == "application/pdf" and clean.content.startswith(b"%PDF")
    html = printed[-1]
    assert "Dao ham cua ham so" in html and "Thời gian làm bài: 15 phút" in html
    assert "Đáp án" not in html.replace("ĐÁP ÁN – HƯỚNG DẪN CHẤM", "") and "Lời giải" not in html
    assert "y&#39; = 3x^2 - 3" not in html and "y' = 3x^2 - 3" not in html, "no worked solution in the clean paper"

    keyed = client.get(f"/api/v1/assessments/{paper_id}/pdf?include_solutions=true", headers=world["teacher"])
    assert keyed.status_code == 200
    html = printed[-1]
    assert "Lời giải chi tiết" in html and "<td>C</td>" in html and "<td>3</td>" in html

    assert client.get(f"/api/v1/assessments/{paper_id}/pdf", headers=world["learner"]).status_code == 403
    assert client.get(f"/api/v1/assessments/{paper_id}/pdf", headers=world["author"]).status_code == 403
    assert client.get(f"/api/v1/assessments/{uuid.uuid4()}/pdf", headers=world["teacher"]).status_code == 404
    assert client.get(f"/api/v1/assessments/{paper_id}/pdf").status_code == 401
