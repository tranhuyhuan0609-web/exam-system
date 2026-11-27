"""C07 co-grading on PostgreSQL: two teachers on the same essay item never overwrite each other.

The graded attempt comes from the Track 1 world (`tests/test_grading_e2e_db.py`); one of its Part III items is then
turned into a pending essay (status REQUIRES_RUBRIC_GRADING, 0 of 0.50 points) the way an INITIAL grade leaves an
ESSAY item, so the test exercises the co-grading path without the PDF/AI essay pipeline.

* The guard is the database: both teachers read revision 1 and score at the same time in two real transactions; the
  row lock serialises them, exactly one writes revision 2 and the other gets 409 GRADE_REVISION_CONFLICT; after a
  reload it writes revision 3 on top of the colleague's score. Every revision is kept, one is current.
* The lease is the early warning: the API refuses the colleague's claim and score while a lease is held.
* RLS: a teacher of another tenant cannot see (claim, score) the attempt.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.grading.internal.co_grading import MemoryLeaseStore, configure_lease_store
from app.modules.grading.internal.rubric_manual import CriterionScore, grade_item_by_rubric
from app.modules.grading.internal.service import GradingConflictError
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_assembly_delivery_db import _execute, _headers, _scalar, _student, client, run, world  # noqa: F401  (fixtures)
from tests.test_grading_e2e_db import _author, _graded_attempt


@pytest.fixture(autouse=True)
def _lease_store():
    configure_lease_store(MemoryLeaseStore())
    yield
    configure_lease_store(None)


def _insert_returning(sql: str, **params):
    """One committed INSERT ... RETURNING (as the database owner, like the world fixture)."""

    async def insert():
        async with SessionLocal() as session, session.begin():
            return (await session.execute(text(sql), params)).scalar_one()

    return run(insert())


def _new_user() -> uuid.UUID:
    return _insert_returning("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id", b=uuid.uuid4().hex * 2)


def _essay_attempt(client, world) -> tuple[str, str]:  # noqa: F811
    """A graded attempt (revision 1) whose first Part III item is a pending essay: (attempt id, its question id)."""
    attempt, grade = _graded_attempt(client, world)
    target = next(d for d in grade["items"] if d["section_code"] == "PART_III_SHORT")
    items = []
    for d in grade["items"]:
        if d is target:
            d = {**d, "item_type": "ESSAY", "status": "REQUIRES_RUBRIC_GRADING", "earned_points": "0.00",
                 "is_correct": False}  # fmt: skip
        items.append(d)
    run(_execute("UPDATE grades SET item_details_json = CAST(:j AS jsonb) WHERE id = :g",
                 j=json.dumps(items), g=grade["id"]))  # fmt: skip
    return attempt, target["question_version_id"]


def _score(client, headers, attempt, qv, expected, points=("0.25", "0.25"), **extra):  # noqa: F811
    body = {
        "expected_revision_no": expected,
        "criteria": [{"criterion_id": f"y{i}", "points": p} for i, p in enumerate(points, 1)],
        **extra,
    }
    return client.post(f"/api/v1/attempts/{attempt}/items/{qv}/rubric-score", headers=headers, json=body)


def test_two_teachers_scoring_in_parallel_never_overwrite_each_other(client, world):  # noqa: F811
    attempt, qv = _essay_attempt(client, world)
    teacher_1, teacher_2 = world["author_a"], _new_user()

    async def score(actor: uuid.UUID, points: str):
        try:
            async with tenant_transaction(world["a"], role=DbRole.WORKER_GRADING) as session:
                grade = await grade_item_by_rubric(
                    session,
                    uuid.UUID(attempt),
                    uuid.UUID(qv),
                    expected_revision_no=1,  # both read revision 1
                    scores=[CriterionScore("y1", Decimal(points))],
                    actor_id=actor,
                    correlation_id=f"co-grading-{actor}",
                )
                await asyncio.sleep(0.2)  # hold the row lock while the colleague's transaction waits on it
                return grade
        except GradingConflictError as exc:
            return exc

    async def both():
        return await asyncio.gather(score(teacher_1, "0.25"), score(teacher_2, "0.50"))

    outcomes = run(both())
    winners = [o for o in outcomes if not isinstance(o, Exception)]
    losers = [o for o in outcomes if isinstance(o, GradingConflictError)]
    assert len(winners) == 1 and len(losers) == 1, outcomes
    assert losers[0].code == "GRADE_REVISION_CONFLICT"
    assert winners[0].revision_no == 2

    rows = run(_scalar("SELECT json_agg(json_build_object('r', revision_no, 'c', is_current) ORDER BY revision_no) "
                       "FROM grades WHERE attempt_id = :a", a=attempt))  # fmt: skip
    assert rows == [{"r": 1, "c": False}, {"r": 2, "c": True}], "the loser wrote nothing"

    # the loser reloads, sees the colleague's score and scores on top of it (revision 3)
    winner_item = next(d for d in winners[0].items if d["question_version_id"] == qv)
    assert winner_item["status"] == "RUBRIC_MANUAL"
    loser_actor = teacher_2 if winners[0].graded_by == teacher_1 else teacher_1

    async def rescore():
        async with tenant_transaction(world["a"], role=DbRole.WORKER_GRADING) as session:
            return await grade_item_by_rubric(
                session, uuid.UUID(attempt), uuid.UUID(qv), expected_revision_no=2,
                scores=[CriterionScore("y1", Decimal("0.50"))], actor_id=loser_actor, correlation_id="co-grading-r3",
            )  # fmt: skip

    third = run(rescore())
    item = next(d for d in third.items if d["question_version_id"] == qv)
    expected = (3, "0.50", winner_item["earned_points"])
    assert (third.revision_no, item["earned_points"], item["previous_earned_points"]) == expected
    assert item["graded_by"] == str(loser_actor)
    assert run(_scalar("SELECT count(*) FROM grades WHERE attempt_id = :a", a=attempt)) == 3
    assert run(_scalar("SELECT count(*) FROM grades WHERE attempt_id = :a AND is_current", a=attempt)) == 1
    assert run(_scalar("SELECT count(*) FROM audit_events WHERE action = 'RUBRIC_GRADE_ITEM'")) == 2
    assert run(_scalar("SELECT count(*) FROM grading_details d JOIN grades g ON g.id = d.grade_id "
                       "WHERE g.attempt_id = :a AND g.revision_no = 3", a=attempt)) == len(third.items)  # fmt: skip


def test_lease_api_warns_the_colleague_and_the_stale_revision_is_refused(client, world):  # noqa: F811
    attempt, qv = _essay_attempt(client, world)
    teacher_1, teacher_2 = _author(world), _headers(world["a"], _new_user())
    lease_url = f"/api/v1/attempts/{attempt}/items/{qv}/grading-lease"

    claimed = client.post(lease_url, headers=teacher_1, json={"ttl_seconds": 120})
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["granted"] is True and claimed.json()["ttl_seconds"] == 120

    held = client.post(lease_url, headers=teacher_2)
    assert held.status_code == 409
    assert held.json()["reason"] == "GRADING_LEASE_HELD"
    assert held.json()["holder_user_id"] == str(world["author_a"])
    assert _score(client, teacher_2, attempt, qv, 1).json()["reason"] == "GRADING_LEASE_HELD"
    assert client.delete(lease_url, headers=teacher_2).status_code == 409, "a colleague's lease is never released"

    scored = _score(client, teacher_1, attempt, qv, 1, feedback="Đúng ý 1, thiếu lập luận ý 2")
    assert scored.status_code == 201, scored.text
    body = scored.json()
    assert (body["revision_no"], body["grade_reason"]) == (2, "MANUAL_OVERRIDE")
    item = next(d for d in body["items"] if d["question_version_id"] == qv)
    assert (item["status"], item["earned_points"], item["is_correct"]) == ("RUBRIC_MANUAL", "0.50", True)
    assert [c["criterion_id"] for c in item["rubric_criteria"]] == ["y1", "y2"]
    assert Decimal(body["total_score"]) == Decimal("0.50")

    assert client.delete(lease_url, headers=teacher_1).status_code == 204
    assert client.delete(lease_url, headers=teacher_1).status_code == 204, "releasing twice is fine"
    assert client.post(lease_url, headers=teacher_2).status_code == 200
    stale = _score(client, teacher_2, attempt, qv, 1, points=("0.25",))
    assert stale.status_code == 409 and stale.json()["reason"] == "GRADE_REVISION_CONFLICT"
    fresh = _score(client, teacher_2, attempt, qv, 2, points=("0.25",))
    assert fresh.status_code == 201 and fresh.json()["revision_no"] == 3


def test_rubric_version_bounds_each_idea_and_only_rubric_items_are_scored(client, world):  # noqa: F811
    attempt, qv = _essay_attempt(client, world)
    rubric = _insert_returning(
        "INSERT INTO rubric_versions (tenant_id, title, criteria_json) VALUES (:t, 'Tự luận', CAST(:c AS jsonb)) "
        "RETURNING id", t=world["a"],
        c=json.dumps({"criteria": [{"id": "y1", "label": "Ý 1", "max_points": "0.25"},
                                   {"id": "y2", "label": "Ý 2", "max_points": "0.25"}]}),
    )  # fmt: skip
    teacher = _author(world)

    def reason(response) -> str:
        assert response.status_code == 409, response.text
        return response.json()["reason"]

    assert reason(_score(client, teacher, attempt, qv, 1, points=("0.50",), rubric_version_id=str(rubric))) == (
        "RUBRIC_INVALID"
    )
    unknown = {"expected_revision_no": 1, "rubric_version_id": str(rubric),
               "criteria": [{"criterion_id": "y9", "points": "0.10"}]}  # fmt: skip
    url = f"/api/v1/attempts/{attempt}/items/{qv}/rubric-score"
    assert reason(client.post(url, headers=teacher, json=unknown)) == "RUBRIC_INVALID"
    assert reason(_score(client, teacher, attempt, qv, 1, points=("0.50", "0.25"))) == "SCORE_OUT_OF_RANGE"

    items = run(_scalar("SELECT item_details_json FROM grades WHERE attempt_id = :a AND is_current", a=attempt))
    objective = next(i for i in items if i["section_code"] == "PART_I_MCQ")["question_version_id"]
    assert reason(_score(client, teacher, attempt, objective, 1, points=("0.10",))) == "ITEM_NOT_RUBRIC_GRADED"
    assert reason(client.post(f"/api/v1/attempts/{attempt}/items/{objective}/grading-lease", headers=teacher)) == (
        "ITEM_NOT_RUBRIC_GRADED"
    )

    ok = _score(client, teacher, attempt, qv, 1, points=("0.25", "0.25"), rubric_version_id=str(rubric))
    assert ok.status_code == 201, ok.text
    item = next(d for d in ok.json()["items"] if d["question_version_id"] == qv)
    assert item["rubric_version_id"] == str(rubric)
    assert all(c["max_points"] == "0.25" for c in item["rubric_criteria"])


def test_other_tenant_and_learner_cannot_claim_or_score(client, world):  # noqa: F811
    attempt, qv = _essay_attempt(client, world)
    lease_url = f"/api/v1/attempts/{attempt}/items/{qv}/grading-lease"
    outsider = _headers(world["b"], world["author_b"])
    assert client.post(lease_url, headers=outsider).status_code == 404, "RLS hides tenant A's attempt"
    assert _score(client, outsider, attempt, qv, 1).status_code == 404
    assert client.post(lease_url, headers=_student(world)).status_code == 403
    assert _score(client, _student(world), attempt, qv, 1).status_code == 403
    assert run(_scalar("SELECT count(*) FROM grades WHERE attempt_id = :a", a=attempt)) == 1
