"""Student exam builder (/luyen-de) against the database: scope and cutoff, tenant-only pool, answer-free papers,
immediate-feedback practice that survives a restart, and the learner's own timed paper (LEARNER_PRIVATE)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.platform.auth_context import mint_hs256_token
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID, Tenant
from app.platform.tenancy import DbRole, tenant_transaction

SYSTEM = SYSTEM_PUBLIC_TENANT_ID
ANSWER_WORDS = ("answer", "correct", "is_correct", "rationale", "rubric", "explanation", "solution", "statements")
ANSWERS = {
    "SINGLE_CHOICE": {"correct_option": "B"},
    "CLUSTER_TRUE_FALSE": {"statements": {"a": True, "b": False, "c": True, "d": False}},
    "SHORT_NUMERIC": {"value": "2,5"},
}


def run(coro):
    return asyncio.run(coro)


def _walk(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)
    elif isinstance(value, str):
        yield value


def _assert_no_answer_data(document) -> None:
    leaked = [w for w in _walk(document) if any(word in w.lower() for word in ANSWER_WORDS)]
    assert leaked == [], f"answer data in a learner document: {leaked[:5]}"


async def _scalar(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).scalar()


# --- world -----------------------------------------------------------------------------------------------------------


async def _membership(tenant: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    member = uuid.uuid4()
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, status, roles, entitlement_tier) "
                "VALUES (:m, :t, :u, 'ACTIVE', ARRAY['LEARNER'], 'FREE')"
            ),
            {"m": member, "t": tenant, "u": user},
        )
    return member


async def _create_world() -> dict:
    suffix = uuid.uuid4().hex[:8]
    w: dict = {"suffix": suffix}
    async with SessionLocal() as session, session.begin():
        a, b = Tenant(slug=f"lde-a-{suffix}", name="A"), Tenant(slug=f"lde-b-{suffix}", name="B")
        session.add_all([a, b])
        await session.flush()
        w["a"], w["b"] = a.id, b.id
        for key in ("a1", "a2", "b1"):
            w[f"user_{key}"] = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()

        async def node(node_type: str, code: str, path: str, parent=None, name=None):
            nid = (
                await session.execute(
                    text(
                        "INSERT INTO taxonomy_nodes (tenant_id, node_type, code, code_path, parent_id) "
                        "VALUES (:t, :nt, :c, CAST(:p AS ltree), :parent) RETURNING id"
                    ),
                    {"t": SYSTEM, "nt": node_type, "c": code, "p": path, "parent": parent},
                )
            ).scalar_one()
            if name:
                await session.execute(
                    text(
                        "INSERT INTO taxonomy_node_versions (tenant_id, taxonomy_node_id, version_no, name) "
                        "VALUES (:t, :n, 1, :name)"
                    ),
                    {"t": SYSTEM, "n": nid, "name": name},
                )
            return nid

        subject = await node("SUBJECT", f"M{suffix}", f"M{suffix}")
        w["skill1"] = await node("SKILL", f"M{suffix}_S1", f"M{suffix}.S1", subject, "Dạng 1: Xét mệnh đề")
        w["skill2"] = await node("SKILL", f"M{suffix}_S2", f"M{suffix}.S2", subject, "Dạng 2: Tập hợp")
        w["skill3"] = await node("SKILL", f"M{suffix}_S3", f"M{suffix}.S3", subject)

        version = (
            await session.execute(
                text(
                    "INSERT INTO curriculum_versions (tenant_id, visibility_scope, code, name, subject_code, "
                    "grade_band, version_label, status) VALUES (:t, 'SYSTEM_PUBLIC', :c, 'Toán 10 KNTT', 'MATH', "
                    "'GRADE_10', '2018', 'PUBLISHED') RETURNING id"
                ),
                {"t": SYSTEM, "c": f"kntt-toan-10-{suffix}"},
            )
        ).scalar_one()
        w["version"] = version

        async def cnode(code: str, level: str, title: str, seq: int, parent=None):
            return (
                await session.execute(
                    text(
                        "INSERT INTO curriculum_nodes (tenant_id, curriculum_version_id, parent_id, node_level, code, "
                        "title, sequence_order) VALUES (:t, :v, :p, :l, :c, :title, :s) RETURNING id"
                    ),
                    {"t": SYSTEM, "v": version, "p": parent, "l": level, "c": code, "title": title, "s": seq},
                )
            ).scalar_one()

        # sequence_order restarts per chapter, as in the seeded books
        w["c1"] = await cnode("c1", "CHAPTER", "Chương 1: Mệnh đề và tập hợp", 1)
        w["c2"] = await cnode("c2", "CHAPTER", "Chương 2: Bất phương trình", 2)
        w["b1"] = await cnode("c1.b1", "LESSON", "Bài 1: Mệnh đề", 1, w["c1"])
        w["b2"] = await cnode("c1.b2", "LESSON", "Bài 2: Tập hợp", 2, w["c1"])
        w["b3"] = await cnode("c2.b3", "LESSON", "Bài 3: Bất phương trình bậc nhất hai ẩn", 1, w["c2"])
        w["b4"] = await cnode("c2.b4", "LESSON", "Bài 4: Hệ bất phương trình", 2, w["c2"])

    for key, tenant in (("a1", w["a"]), ("a2", w["a"]), ("b1", w["b"])):
        w[f"member_{key}"] = await _membership(tenant, w[f"user_{key}"])
    return w


async def _seed_questions(
    tenant: uuid.UUID,
    *,
    lesson: uuid.UUID,
    skill: uuid.UUID,
    item_type: str,
    level: str,
    n: int,
    visibility: str = "TENANT_PRIVATE",
    stimulus: uuid.UUID | None = None,
    cluster: uuid.UUID | None = None,
    explanation: str = "Vì định nghĩa.",
    rationale: dict | None = None,
    digest: str | None = None,
) -> list[uuid.UUID]:
    made = []
    keys = {"SINGLE_CHOICE": "ABCD", "CLUSTER_TRUE_FALSE": "abcd"}.get(item_type, "")
    async with SessionLocal() as session, session.begin():
        if stimulus is not None:
            await session.execute(
                text(
                    "INSERT INTO question_stimuli (id, tenant_id, stimulus_type, body_json) "
                    "VALUES (:s, :t, 'READING_PASSAGE', '{\"text\": \"Dữ kiện chung\"}') ON CONFLICT DO NOTHING"
                ),
                {"s": stimulus, "t": tenant},
            )
        for i in range(n):
            qid, vid = uuid.uuid4(), uuid.uuid4()
            code = f"L-{uuid.uuid4().hex[:12]}"
            content_hash = digest or hashlib.sha256(code.encode()).hexdigest()
            await session.execute(
                text(
                    "INSERT INTO questions (id, tenant_id, visibility_scope, stable_code, item_type, "
                    "primary_taxonomy_node_id, curriculum_node_id, difficulty_level, verification_status, "
                    "rights_status, duplicate_cluster_id) "
                    "VALUES (:q, :t, :vis, :c, :it, :tx, :cn, :lv, 'VERIFIED', 'OWNED', :dc)"
                ),
                {"q": qid, "t": tenant, "vis": visibility, "c": code, "it": item_type, "tx": skill, "cn": lesson,
                 "lv": level, "dc": cluster},
            )  # fmt: skip
            await session.execute(
                text(
                    "INSERT INTO question_versions (id, tenant_id, visibility_scope, question_id, version_no, "
                    "stimulus_id, stem_json, options_json, content_hash, structural_hash) "
                    "VALUES (:v, :t, :vis, :q, 1, :st, CAST(:stem AS jsonb), CAST(:opts AS jsonb), :h, :h)"
                ),
                {"v": vid, "t": tenant, "vis": visibility, "q": qid, "st": stimulus,
                 "stem": json.dumps({"text": f"Câu {i + 1} ({item_type} {level})"}),
                 "opts": json.dumps([{"key": k, "text": f"Phương án {k}"} for k in keys]), "h": content_hash},
            )  # fmt: skip
            for order, k in enumerate(keys, start=1):
                await session.execute(
                    text(
                        "INSERT INTO question_options (tenant_id, question_version_id, option_key, content_json, "
                        "sequence_order) VALUES (:t, :v, :k, CAST(:c AS jsonb), :o)"
                    ),
                    {"t": tenant, "v": vid, "k": k, "o": order, "c": json.dumps({"text": f"Phương án {k}"})},
                )
            await session.execute(
                text(
                    "INSERT INTO question_version_answers (question_version_id, tenant_id, answer_schema, "
                    "rationale_json) VALUES (:v, :t, CAST(:a AS jsonb), CAST(:r AS jsonb))"
                ),
                {"v": vid, "t": tenant, "a": json.dumps(ANSWERS[item_type]),
                 "r": json.dumps(rationale or {"explanation_md": explanation, "hints": ["Gợi ý 1", "Gợi ý 2"]})},
            )  # fmt: skip
            await session.execute(
                text("UPDATE questions SET publication_status = 'PUBLISHED', current_version_id = :v WHERE id = :q"),
                {"v": vid, "q": qid},
            )
            made.append(vid)
    return made


@pytest.fixture
def world() -> dict:
    w = run(_create_world())
    seed = [
        # tenant A: the pool of its learners
        ("a", "b1", "skill1", "SINGLE_CHOICE", "NB", 5),
        ("a", "b1", "skill1", "SINGLE_CHOICE", "TH", 3),
        ("a", "b2", "skill2", "CLUSTER_TRUE_FALSE", "TH", 3),
        ("a", "b2", "skill2", "SINGLE_CHOICE", "NB", 2),
        ("a", "b3", "skill3", "SHORT_NUMERIC", "VD", 3),
        ("a", "b3", "skill3", "SINGLE_CHOICE", "TH", 4),
        ("a", "b4", "skill3", "SHORT_NUMERIC", "VD", 4),  # past a b3 cutoff
        # tenant B: never in A's pool
        ("b", "b1", "skill1", "SINGLE_CHOICE", "NB", 6),
    ]
    for tenant, lesson, skill, item_type, level, n in seed:
        run(_seed_questions(w[tenant], lesson=w[lesson], skill=w[skill], item_type=item_type, level=level, n=n))
    # two published SYSTEM_PUBLIC questions: the shared tier-2 bank, drawable by any tenant's learner and graded with
    # keys read under ulp_worker_grading (APP_RW still cannot read them)
    w["system_q"] = run(
        _seed_questions(SYSTEM, lesson=w["b1"], skill=w["skill1"], item_type="SINGLE_CHOICE", level="NB", n=2,
                        visibility="SYSTEM_PUBLIC")
    )  # fmt: skip
    return w


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _learner(w: dict, key: str = "a1") -> dict[str, str]:
    token = mint_hs256_token(
        secret=get_settings().secret_key,
        user_id=w[f"user_{key}"],
        tenant_id=w[key[0]],
        membership_id=w[f"member_{key}"],
        roles=("LEARNER",),
        entitlement_tier="FREE",
        issued_at=int(time.time()),
    )
    return {"Authorization": f"Bearer {token}"}


def _matrix_request(w: dict, cells: list[dict], **extra) -> dict:
    return {
        "exam_kind": "MIDTERM_PREP",
        "source": "CUSTOM_MATRIX",
        "curriculum_version_id": str(w["version"]),
        "cutoff_lesson_id": str(w["b3"]),
        "matrix": {"source": "CUSTOM_MATRIX", "curriculum_version_id": str(w["version"]), "cells": cells},
        **extra,
    }


def _cells(w: dict) -> list[dict]:
    return [
        {"lesson_node_id": str(w["b1"]), "item_type": "SINGLE_CHOICE", "difficulty_level": "NB", "count": 3},
        {"lesson_node_id": str(w["b2"]), "item_type": "CLUSTER_TRUE_FALSE", "difficulty_level": "TH", "count": 2},
        {"lesson_node_id": str(w["b3"]), "item_type": "SHORT_NUMERIC", "difficulty_level": "VD", "count": 2},
    ]


# --- matrix tree -----------------------------------------------------------------------------------------------------


def test_the_matrix_tree_stops_at_the_cutoff_and_counts_the_learners_tenant_and_the_system_bank(client, world):
    response = client.get(
        "/api/v1/practice-blueprints/matrix-tree",
        params={"curriculum_version_id": str(world["version"]), "cutoff_node_id": str(world["b3"])},
        headers=_learner(world),
    )
    assert response.status_code == 200, response.text
    tree = response.json()
    assert [(c["code"], [ls["code"] for ls in c["lessons"]]) for c in tree["chapters"]] == [
        ("c1", ["c1.b1", "c1.b2"]),
        ("c2", ["c2.b3"]),
    ]
    b1 = tree["chapters"][0]["lessons"][0]
    # 5 NB + 3 TH of tenant A and the 2 SYSTEM_PUBLIC NB; tenant B's 6 are never drawable for A
    assert b1["counts"]["by_type"]["SINGLE_CHOICE"] == {"NB": 7, "TH": 3, "VD": 0, "VDC": 0}
    assert [(s["code"], s["title"]) for s in b1["skills"]] == [(f"M{world['suffix']}_S1", "Dạng 1: Xét mệnh đề")]
    assert tree["counts"]["total"] == 5 + 3 + 3 + 2 + 3 + 4 + 2
    assert str(world["b4"]) not in tree["scope_lesson_ids"]

    b_side = client.get(
        "/api/v1/practice-blueprints/matrix-tree",
        params={"curriculum_version_id": str(world["version"]), "lesson_ids": [str(world["b1"])]},
        headers=_learner(world, "b1"),
    ).json()
    assert b_side["counts"]["total"] == 6 + 2  # school B's own 6 and the same shared system bank, never A's


def test_the_matrix_tree_needs_a_signed_in_learner_and_a_known_version(client, world):
    params = {"curriculum_version_id": str(world["version"])}
    assert client.get("/api/v1/practice-blueprints/matrix-tree", params=params).status_code == 401
    missing = client.get(
        "/api/v1/practice-blueprints/matrix-tree",
        params={"curriculum_version_id": str(uuid.uuid4())},
        headers=_learner(world),
    )
    assert missing.status_code == 404
    bad_cutoff = client.get(
        "/api/v1/practice-blueprints/matrix-tree",
        params={**params, "cutoff_node_id": str(uuid.uuid4())},
        headers=_learner(world),
    )
    assert bad_cutoff.status_code == 422 and bad_cutoff.json()["domain_code"] == "UNKNOWN_CUTOFF"


def test_book_totals_match_the_whole_book_matrix_tree_for_each_school(client, world):
    assert client.get("/api/v1/practice-blueprints/book-totals").status_code == 401
    version = str(world["version"])
    for learner in ("a1", "b1"):
        whole = client.get(
            "/api/v1/practice-blueprints/matrix-tree",
            params={"curriculum_version_id": version},
            headers=_learner(world, learner),
        ).json()
        totals = client.get("/api/v1/practice-blueprints/book-totals", headers=_learner(world, learner))
        assert totals.status_code == 200, totals.text
        # the picker promises exactly what the whole-book tree can draw: the school's own bank plus the system bank
        assert totals.json()["totals"][version] == whole["counts"]["total"]


# --- practice paper --------------------------------------------------------------------------------------------------


def _generate(client, world, body, key="a1"):
    return client.post("/api/v1/practice-blueprints/generate", json=body, headers=_learner(world, key))


def test_a_custom_matrix_practice_paper_is_exact_answer_free_and_stored(client, world):
    response = _generate(client, world, _matrix_request(world, _cells(world)))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["delivery"] == "PRACTICE"
    paper = body["paper"]
    _assert_no_answer_data(paper)
    assert [q["section_code"] for q in paper["questions"]] == (
        ["PART_I_MCQ"] * 3 + ["PART_II_TF4"] * 2 + ["PART_III_SHORT"] * 2
    )
    assert [len(q["options"]) for q in paper["questions"]] == [4, 4, 4, 4, 4, 0, 0]
    lessons = {m["question_version_id"]: m["lesson_node_id"] for m in paper["items"]}
    assert set(lessons.values()) == {str(world["b1"]), str(world["b2"]), str(world["b3"])}
    assert paper["immediate_feedback"] is True and body["shortfalls"] == []

    plan = run(
        _scalar(
            "SELECT item_plan_json FROM practice_sessions WHERE id = :s", s=uuid.UUID(body["practice_session_id"])
        )
    )
    _assert_no_answer_data({k: v for k, v in plan.items() if k != "items"})
    assert all("answer" not in json.dumps(i).lower() for i in plan["items"])
    assert len(plan["items"]) == 7 and plan["seed"] == paper["seed"]

    again = client.get(f"/api/v1/practice-sessions/{body['practice_session_id']}/paper", headers=_learner(world))
    assert again.status_code == 200 and again.json()["questions"] == paper["questions"]


def test_the_same_seed_gives_the_same_paper(client, world):
    first = _generate(client, world, _matrix_request(world, _cells(world), seed=42)).json()["paper"]
    second = _generate(client, world, _matrix_request(world, _cells(world), seed=42)).json()["paper"]
    assert [q["question_version_id"] for q in first["questions"]] == [
        q["question_version_id"] for q in second["questions"]
    ]


def test_a_cell_past_the_cutoff_is_refused(client, world):
    cells = [{"lesson_node_id": str(world["b4"]), "item_type": "SHORT_NUMERIC", "difficulty_level": "VD", "count": 1}]
    response = _generate(client, world, _matrix_request(world, cells))
    assert response.status_code == 422 and response.json()["domain_code"] == "OUT_OF_SCOPE"


def test_a_strict_matrix_reports_every_short_cell(client, world):
    cells = [
        {"lesson_node_id": str(world["b1"]), "item_type": "SINGLE_CHOICE", "difficulty_level": "NB", "count": 9},
        {"lesson_node_id": str(world["b2"]), "item_type": "SHORT_NUMERIC", "difficulty_level": "VDC", "count": 1},
    ]
    response = client.post(
        "/api/v1/practice-blueprints/preview", json=_matrix_request(world, cells), headers=_learner(world)
    )
    assert response.status_code == 409, response.text
    shortfalls = {(s["item_type"], s["required"], s["selected"]) for s in response.json()["shortfalls"]}
    assert shortfalls == {("SINGLE_CHOICE", 9, 7), ("SHORT_NUMERIC", 1, 0)}  # 5 own + 2 system NB

    relaxed = client.post(
        "/api/v1/practice-blueprints/preview",
        json=_matrix_request(world, cells[:1], fill_policy="RELAXED"),
        headers=_learner(world),
    )
    assert relaxed.status_code == 200, relaxed.text
    body = relaxed.json()
    assert body["selected_questions"] == 9 and body["substitutions"] == 2  # 7 NB, then 2 TH of b1


def test_random_by_topic_covers_the_scope_and_never_draws_another_school(client, world):
    body = {
        "exam_kind": "MIDTERM_PREP",
        "source": "RANDOM_BY_TOPIC",
        "curriculum_version_id": str(world["version"]),
        "cutoff_lesson_id": str(world["b3"]),
        "random": {"single_choice_count": 8, "true_false_count": 2, "short_numeric_count": 2},
        "seed": 5,
    }
    response = _generate(client, world, body)
    assert response.status_code == 201, response.text
    paper = response.json()["paper"]
    assert len(paper["questions"]) == 12
    in_scope = {str(world[k]) for k in ("b1", "b2", "b3")}
    assert {m["lesson_node_id"] for m in paper["items"]} <= in_scope
    tenants = run(
        _scalar(
            "SELECT array_agg(DISTINCT tenant_id) FROM question_versions WHERE id = ANY(:ids)",
            ids=[uuid.UUID(q["question_version_id"]) for q in paper["questions"]],
        )
    )
    assert set(tenants) <= {world["a"], SYSTEM}  # its own school and the shared bank, never school B
    assert world["b"] not in tenants


def test_lesson_drill_takes_only_the_chosen_lessons(client, world):
    body = {
        "exam_kind": "LESSON_DRILL",
        "source": "RANDOM_BY_TOPIC",
        "curriculum_version_id": str(world["version"]),
        "lesson_node_ids": [str(world["b4"])],
        "random": {"short_numeric_count": 3},
    }
    paper = _generate(client, world, body).json()["paper"]
    assert {m["lesson_node_id"] for m in paper["items"]} == {str(world["b4"])}


def test_practice_grades_immediately_maps_shuffled_labels_and_survives_a_restart(client, world):
    from app.modules.practice.internal import service as practice_service

    created = _generate(client, world, _matrix_request(world, _cells(world), seed=9)).json()
    sid = created["practice_session_id"]
    plan = run(_scalar("SELECT item_plan_json FROM practice_sessions WHERE id = :s", s=uuid.UUID(sid)))
    by_id = {i["question_version_id"]: i for i in plan["items"]}
    sc = next(i for i in plan["items"] if i["item_type"] == "SINGLE_CHOICE")
    tf = next(i for i in plan["items"] if i["item_type"] == "CLUSTER_TRUE_FALSE")
    sn = next(i for i in plan["items"] if i["item_type"] == "SHORT_NUMERIC")
    shown_b = "ABCD"[sc["option_order"].index("B")]  # where the right option "B" was shown

    practice_service._SESSION_RUNTIME_CACHE.clear()  # another worker / a restart: only the database remains
    headers = _learner(world)

    def answer(item, value, rid):
        r = client.post(
            f"/api/v1/practice-sessions/{sid}/responses",
            json={"question_version_id": item["question_version_id"], "response_id": rid, "submitted_answer": value},
            headers=headers,
        )
        assert r.status_code == 200, r.text
        return r.json()

    right = answer(sc, shown_b, "r1")
    assert right["is_correct"] is True and right["expected_answer"] == shown_b
    assert right["explanation_md"] == "Vì định nghĩa." and right["submitted_answer"] == shown_b
    tf_right = answer(tf, json.dumps({"d": False, "c": True, "b": False, "a": True}), "r2")
    assert tf_right["is_correct"] is True
    wrong = answer(sn, "3", "r3")
    assert wrong["is_correct"] is False and wrong["expected_answer"] == "2,5"

    hint = client.post(
        f"/api/v1/practice-sessions/{sid}/hints", json={"question_version_id": sn["question_version_id"]},
        headers=headers,
    )  # fmt: skip
    assert hint.status_code == 200 and hint.json()["hint_text"] == "Gợi ý 1"

    done = client.post(f"/api/v1/practice-sessions/{sid}/complete", headers=headers)
    assert done.status_code == 200, done.text
    assert done.json()["error_note_question_ids"] == [sn["question_version_id"]]
    noted = run(
        _scalar(
            "SELECT count(*) FROM error_notes WHERE membership_id = :m AND question_version_id = :q",
            m=world["member_a1"], q=uuid.UUID(sn["question_version_id"]),
        )
    )  # fmt: skip
    assert noted == 1 and len(by_id) == 7


def test_a_practice_paper_is_only_its_owners(client, world):
    sid = _generate(client, world, _matrix_request(world, _cells(world))).json()["practice_session_id"]
    assert client.get(f"/api/v1/practice-sessions/{sid}/paper", headers=_learner(world, "a2")).status_code == 404
    assert client.get(f"/api/v1/practice-sessions/{sid}/paper", headers=_learner(world, "b1")).status_code == 404


# --- timed paper -----------------------------------------------------------------------------------------------------


def test_a_timed_paper_is_the_learners_own_published_paper_with_a_started_attempt(client, world):
    response = _generate(client, world, _matrix_request(world, _cells(world), delivery="TIMED", duration_minutes=20))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["delivery"] == "TIMED" and body["duration_seconds"] == 1200
    assessment_id, attempt_id = uuid.UUID(body["assessment_id"]), body["attempt_id"]

    row = run(
        _scalar(
            "SELECT row_to_json(a) FROM (SELECT visibility_scope, owner_membership_id, publication_status, "
            "exam_type_code FROM assessments WHERE id = :a) a",
            a=assessment_id,
        )
    )
    assert row == {
        "visibility_scope": "LEARNER_PRIVATE",
        "owner_membership_id": str(world["member_a1"]),
        "publication_status": "PUBLISHED",
        "exam_type_code": "STUDENT_BUILDER",
    }
    assert run(_scalar("SELECT total_points FROM assessment_versions WHERE assessment_id = :a", a=assessment_id)) == 10

    paper = client.get(f"/api/v1/attempts/{attempt_id}/paper", headers=_learner(world))
    assert paper.status_code == 200, paper.text
    _assert_no_answer_data(paper.json())
    assert len(paper.json()["questions"]) == 7

    async def visible_to(member: uuid.UUID) -> int:
        async with tenant_transaction(world["a"], role=DbRole.APP_RW, membership_id=member) as session:
            return (
                await session.execute(text("SELECT count(*) FROM assessments WHERE id = :a"), {"a": assessment_id})
            ).scalar_one()

    assert run(visible_to(world["member_a1"])) == 1
    assert run(visible_to(world["member_a2"])) == 0  # a classmate never sees it
    other = client.post(
        "/api/v1/exam-sessions/start", json={"assessment_id": str(assessment_id)}, headers=_learner(world, "a2")
    )
    assert other.status_code == 404


# --- phase 2 seam ----------------------------------------------------------------------------------------------------


def test_matrix_rows_resolve_to_lessons_of_the_scope_and_the_image_reader_is_not_enabled_yet(client, world):
    rows = [
        {"raw_label": "Bài 3. Bất phương trình bậc nhất hai ẩn", "item_type": "SHORT_NUMERIC",
         "difficulty_level": "VD", "count": 2},
        {"raw_label": "Bài 1 - Mệnh đề", "item_type": "SINGLE_CHOICE", "difficulty_level": "NB", "count": 3},
        {"raw_label": "Bài 4: Hệ bất phương trình", "item_type": "SHORT_NUMERIC", "difficulty_level": "VD",
         "count": 1},
    ]  # fmt: skip
    response = client.post(
        "/api/v1/practice-blueprints/resolve-matrix",
        json={"curriculum_version_id": str(world["version"]), "cutoff_lesson_id": str(world["b3"]), "rows": rows},
        headers=_learner(world),
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert {c["lesson_node_id"] for c in preview["spec"]["cells"]} == {str(world["b1"]), str(world["b3"])}
    assert [r["raw_label"] for r in preview["unresolved_rows"]] == ["Bài 4: Hệ bất phương trình"]  # past the cutoff

    generated = _generate(
        client, world,
        {"exam_kind": "MIDTERM_PREP", "source": "IMAGE_MATRIX_IMPORT", "curriculum_version_id": str(world["version"]),
         "cutoff_lesson_id": str(world["b3"]), "matrix": preview["spec"]},
    )  # fmt: skip
    assert generated.status_code == 201, generated.text
    assert len(generated.json()["paper"]["questions"]) == 5

    image = client.post("/api/v1/practice-blueprints/parse-image", headers=_learner(world))
    assert image.status_code == 501 and image.json()["domain_code"] == "IMAGE_MATRIX_IMPORT_NOT_ENABLED"


# --- tier 2: the shared SYSTEM_PUBLIC bank in a learner's practice ---------------------------------------------------


def _b1_nb_cells(world, count):
    cell = {"lesson_node_id": str(world["b1"]), "item_type": "SINGLE_CHOICE", "difficulty_level": "NB"}
    return [{**cell, "count": count}]


def test_a_system_question_is_graded_with_its_key_and_shows_its_solution_steps(client, world):
    from app.modules.practice.internal import service as practice_service

    # a Drive-ingested system question: its solution is `solution_steps`, its rationale also holds provenance
    (system_vid,) = run(
        _seed_questions(SYSTEM, lesson=world["b1"], skill=world["skill1"], item_type="SINGLE_CHOICE", level="NB", n=1,
                        visibility="SYSTEM_PUBLIC",
                        rationale={"solution_steps": ["Bước 1: đọc đề.", {"text": "Bước 2: chọn B."}],
                                   "provenance": {"drive_file_id": "x"}})
    )  # fmt: skip
    created = _generate(client, world, _matrix_request(world, _b1_nb_cells(world, 8), seed=3))  # every NB of b1
    assert created.status_code == 201, created.text
    sid = created.json()["practice_session_id"]
    plan = run(_scalar("SELECT item_plan_json FROM practice_sessions WHERE id = :s", s=uuid.UUID(sid)))
    item = next(i for i in plan["items"] if i["question_version_id"] == str(system_vid))
    shown_b = "ABCD"[item["option_order"].index("B")]

    practice_service._SESSION_RUNTIME_CACHE.clear()  # the key is read again from the database (grading role)
    r = client.post(
        f"/api/v1/practice-sessions/{sid}/responses",
        json={"question_version_id": str(system_vid), "response_id": "s1", "submitted_answer": shown_b},
        headers=_learner(world),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_correct"] is True and body["expected_answer"] == shown_b
    # the steps name the right option ("B" originally) by the label the learner saw it under
    assert body["explanation_md"] == f"Bước 1: đọc đề.\nBước 2: chọn {shown_b}."
    assert "provenance" not in json.dumps(body)


def test_a_system_copy_of_the_schools_own_question_is_not_drawn_twice(client, world):
    # the promoted copy of one of school A's own questions: a system question with the same content hash
    digest = run(
        _scalar(
            "SELECT v.content_hash FROM question_versions v JOIN questions q ON q.current_version_id = v.id "
            "WHERE q.tenant_id = :t AND q.curriculum_node_id = :l AND q.difficulty_level = 'NB' "
            "AND q.item_type = 'SINGLE_CHOICE' LIMIT 1",
            t=world["a"], l=world["b1"],
        )
    )  # fmt: skip
    run(
        _seed_questions(SYSTEM, lesson=world["b1"], skill=world["skill1"], item_type="SINGLE_CHOICE", level="NB", n=1,
                        visibility="SYSTEM_PUBLIC", digest=digest)
    )  # fmt: skip
    tree = client.get(
        "/api/v1/practice-blueprints/matrix-tree",
        params={"curriculum_version_id": str(world["version"]), "cutoff_node_id": str(world["b3"])},
        headers=_learner(world),
    ).json()
    b1 = tree["chapters"][0]["lessons"][0]
    assert b1["counts"]["by_type"]["SINGLE_CHOICE"]["NB"] == 7  # 5 own + the 2 system ones; the twin is left out


def test_a_learner_builds_only_so_many_papers_a_day(client, world, monkeypatch):
    from app.modules.practice.internal import blueprint_service

    monkeypatch.setattr(blueprint_service, "DAILY_PAPER_QUOTA_FREE", 2)

    def quota():
        r = client.get("/api/v1/practice-blueprints/quota", headers=_learner(world))
        assert r.status_code == 200, r.text
        return r.json()

    assert {k: quota()[k] for k in ("used", "limit", "remaining")} == {"used": 0, "limit": 2, "remaining": 2}
    for seed in (1, 2):
        assert _generate(client, world, _matrix_request(world, _b1_nb_cells(world, 3), seed=seed)).status_code == 201
    left = quota()
    assert (left["used"], left["remaining"]) == (2, 0) and left["resets_at"].endswith("+07:00")
    blocked = _generate(client, world, _matrix_request(world, _b1_nb_cells(world, 3), seed=3))
    assert blocked.status_code == 429, blocked.text
    assert blocked.json()["domain_code"] == "PRACTICE_DAILY_QUOTA" and blocked.json()["limit"] == 2
    # another learner keeps a full quota
    assert _generate(client, world, _matrix_request(world, _b1_nb_cells(world, 3)), key="a2").status_code == 201
