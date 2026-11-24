"""DB tests for assessment ownership isolation (TEACHER_PRIVATE, LEARNER_PRIVATE + RLS),
share_code / link access for students, and Admin-only Question Bank + Public Assessment RBAC."""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.modules.assembly.public import assemble_assessment, create_assessment, publish_assessment
from app.ops.seed_demo import seed_demo
from app.platform.auth_context import mint_hs256_token
from app.platform.tenancy import DbRole, tenant_transaction


def _run(coro):
    return asyncio.run(coro)


def _headers(tenant_id: uuid.UUID, user_id: uuid.UUID, membership_id: uuid.UUID, roles: tuple[str, ...]):
    token = mint_hs256_token(
        secret=get_settings().secret_key,
        user_id=user_id,
        tenant_id=tenant_id,
        membership_id=membership_id,
        roles=roles,
        entitlement_tier="TEACHER_PRO" if "TEACHER" in roles or "TENANT_ADMIN" in roles else "STUDENT_PRO",
        issued_at=int(time.time()),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world():
    seeded = _run(seed_demo())
    tenant_id = uuid.UUID(seeded["tenant"]["id"])

    async def _make_member(roles: tuple[str, ...]) -> tuple[uuid.UUID, uuid.UUID]:
        uid = uuid.uuid4()
        mid = uuid.uuid4()
        async with tenant_transaction(tenant_id) as session:
            await session.execute(
                text("INSERT INTO users (id, email_blind_index) VALUES (:u, :b)"),
                {"u": uid, "b": uuid.uuid4().hex * 2},
            )
            await session.execute(
                text(
                    "INSERT INTO memberships (id, tenant_id, user_id, roles, entitlement_tier, status) "
                    "VALUES (:m, :t, :u, CAST(:r AS varchar[]), 'STUDENT_PRO', 'ACTIVE')"
                ),
                {"m": mid, "t": tenant_id, "u": uid, "r": list(roles)},
            )
        return uid, mid

    t1_u, t1_m = _run(_make_member(("TEACHER",)))
    t2_u, t2_m = _run(_make_member(("TEACHER",)))
    s1_u, s1_m = _run(_make_member(("LEARNER",)))
    s2_u, s2_m = _run(_make_member(("LEARNER",)))
    adm_u, adm_m = _run(_make_member(("TENANT_ADMIN",)))

    return {
        "tenant_id": tenant_id,
        "t1_m": t1_m,
        "t2_m": t2_m,
        "s1_m": s1_m,
        "s2_m": s2_m,
        "teacher1": _headers(tenant_id, t1_u, t1_m, ("TEACHER",)),
        "teacher2": _headers(tenant_id, t2_u, t2_m, ("TEACHER",)),
        "student1": _headers(tenant_id, s1_u, s1_m, ("LEARNER",)),
        "student2": _headers(tenant_id, s2_u, s2_m, ("LEARNER",)),
        "admin": _headers(tenant_id, adm_u, adm_m, ("TENANT_ADMIN",)),
        "adm_u": adm_u,
    }


def _client() -> TestClient:
    return TestClient(app)


def test_teacher_cannot_access_bank_or_create_public_assessment(world):
    c = _client()
    # Question bank strictly blocked for Teacher and Student, allowed for Admin.
    assert c.get("/api/v1/questions", headers=world["teacher1"]).status_code == 403
    assert c.get("/api/v1/questions", headers=world["student1"]).status_code == 403
    assert c.get("/api/v1/questions", headers=world["admin"]).status_code == 200

    # Teacher cannot request TENANT_PRIVATE or SYSTEM_PUBLIC.
    for scope in ("TENANT_PRIVATE", "SYSTEM_PUBLIC"):
        resp = c.post(
            "/api/v1/assessments",
            headers=world["teacher1"],
            json={
                "title": "Thử công khai",
                "subject_code": "math",
                "grade_band": "GRADE_12",
                "exam_type_code": "THPTQG",
                "visibility_scope": scope,
                "rights_status": "OWNED",
            },
        )
        assert resp.status_code == 403, resp.text


def test_teacher_paper_isolated_to_owner_but_accessible_by_student_with_link_or_share_code(world):
    c = _client()

    # Find taxonomy node with Bayes questions from seed_demo
    async def _bayes_node() -> str:
        async with SessionLocal() as s:
            nid = (
                await s.execute(text("SELECT id FROM taxonomy_nodes WHERE CAST(code_path AS text) = 'MATH.BAYES'"))
            ).scalar_one()
            return str(nid)

    bayes_id = _run(_bayes_node())

    created = c.post(
        "/api/v1/assessments",
        headers=world["teacher1"],
        json={
            "title": "Đề riêng cô Lan",
            "subject_code": "math",
            "grade_band": "GRADE_12",
            "exam_type_code": "QUIZ",
            "rights_status": "OWNED",
        },
    )
    assert created.status_code == 201, created.text
    paper = created.json()
    assert paper["visibility_scope"] == "TEACHER_PRIVATE"
    assert paper["owner_membership_id"] == str(world["t1_m"])
    assert paper["share_code"] and len(paper["share_code"]) == 8

    # Teacher 2 cannot assemble or publish Teacher 1's private draft.
    matrix = {
        "random_seed": 42,
        "total_points": "10",
        "duration_minutes": 30,
        "taxonomy_counts": [{"taxonomy_node_id": bayes_id, "question_count": 3, "item_types": ["SINGLE_CHOICE"]}],
    }
    assert (
        c.post(f"/api/v1/assessments/{paper['id']}/assemble", headers=world["teacher2"], json=matrix).status_code == 404
    )

    assert (
        c.post(f"/api/v1/assessments/{paper['id']}/assemble", headers=world["teacher1"], json=matrix).status_code == 200
    )
    assert c.post(f"/api/v1/assessments/{paper['id']}/publish", headers=world["teacher1"]).status_code == 200

    # Teacher 1 sees it in list; Teacher 2 and Student 1 do NOT see it in public list.
    t1_ids = {p["id"] for p in c.get("/api/v1/assessments", headers=world["teacher1"]).json()}
    t2_ids = {p["id"] for p in c.get("/api/v1/assessments", headers=world["teacher2"]).json()}
    s1_ids = {p["id"] for p in c.get("/api/v1/assessments", headers=world["student1"]).json()}
    assert paper["id"] in t1_ids
    assert paper["id"] not in t2_ids
    assert paper["id"] not in s1_ids

    # Student 1 WITH share_code or link can resolve metadata and start exam!
    resolved_code = c.get(f"/api/v1/assessments/by-code/{paper['share_code']}", headers=world["student1"])
    assert resolved_code.status_code == 200, resolved_code.text
    assert resolved_code.json()["id"] == paper["id"]

    resolved_id = c.get(f"/api/v1/assessments/by-code/{paper['id']}", headers=world["student1"])
    assert resolved_id.status_code == 200, resolved_id.text

    started_by_code = c.post(
        "/api/v1/exam-sessions/start",
        headers=world["student1"],
        json={"share_code": paper["share_code"].lower()},
    )
    assert started_by_code.status_code == 201, started_by_code.text

    started_by_id = c.post(
        "/api/v1/exam-sessions/start",
        headers=world["student1"],
        json={"assessment_id": paper["id"]},
    )
    assert started_by_id.status_code == 200 and started_by_id.json()["resumed"] is True

    # Admin CAN create public assessment visible to all in tenant.
    adm_created = c.post(
        "/api/v1/assessments",
        headers=world["admin"],
        json={
            "title": "Đề công khai Admin",
            "subject_code": "math",
            "grade_band": "GRADE_12",
            "exam_type_code": "QUIZ",
            "visibility_scope": "TENANT_PRIVATE",
            "rights_status": "OWNED",
        },
    )
    assert adm_created.status_code == 201, adm_created.text
    adm_paper = adm_created.json()
    assert adm_paper["visibility_scope"] == "TENANT_PRIVATE"
    assert (
        c.post(f"/api/v1/assessments/{adm_paper['id']}/assemble", headers=world["admin"], json=matrix).status_code
        == 200
    )
    assert c.post(f"/api/v1/assessments/{adm_paper['id']}/publish", headers=world["admin"]).status_code == 200
    assert adm_paper["id"] in {p["id"] for p in c.get("/api/v1/assessments", headers=world["student1"]).json()}


def test_learner_private_assessment_rls_isolates_strictly_to_owner(world):
    c = _client()

    async def _create_and_publish_learner_private() -> tuple[str, str]:
        async with SessionLocal() as s:
            bayes_id = (
                await s.execute(text("SELECT id FROM taxonomy_nodes WHERE CAST(code_path AS text) = 'MATH.BAYES'"))
            ).scalar_one()
        async with tenant_transaction(world["tenant_id"], role=DbRole.APP_RW, membership_id=world["s1_m"]) as session:
            rec = await create_assessment(
                session,
                tenant_id=world["tenant_id"],
                title="Đề tự luyện riêng Minh",
                subject_code="math",
                grade_band="GRADE_12",
                exam_type_code="PRACTICE",
                visibility_scope="LEARNER_PRIVATE",
                owner_membership_id=world["s1_m"],
                rights_status="OWNED",
            )
            from app.modules.assembly.internal.service import TopicCount

            await assemble_assessment(
                session,
                rec.id,
                framework_code="THPTQG_2025",
                random_seed=7,
                taxonomy_counts=[
                    TopicCount(taxonomy_node_id=bayes_id, question_count=3, item_types=("SINGLE_CHOICE",))
                ],
                duration_seconds=900,
            )
            pub = await publish_assessment(session, rec.id, published_by=world["adm_u"])
            return str(rec.id), str(pub.assessment.share_code)

    lp_id, lp_code = _run(_create_and_publish_learner_private())

    # Owner student 1 sees it and can start it.
    assert lp_id in {p["id"] for p in c.get("/api/v1/assessments", headers=world["student1"]).json()}
    assert (
        c.post("/api/v1/exam-sessions/start", headers=world["student1"], json={"assessment_id": lp_id}).status_code
        == 201
    )

    # Another student, Teacher, and even Admin cannot list, lookup, or start it!
    for other_hdr in (world["student2"], world["teacher1"], world["admin"]):
        assert lp_id not in {p["id"] for p in c.get("/api/v1/assessments", headers=other_hdr).json()}
        assert c.get(f"/api/v1/assessments/by-code/{lp_code}", headers=other_hdr).status_code == 404
        assert (
            c.post("/api/v1/exam-sessions/start", headers=other_hdr, json={"assessment_id": lp_id}).status_code == 404
        )

    # PostgreSQL RLS check directly at SQL level without student1's membership_id
    async def _raw_sql_visible(mid: uuid.UUID | None) -> int:
        async with tenant_transaction(world["tenant_id"], role=DbRole.APP_RW, membership_id=mid) as session:
            return (
                await session.execute(text("SELECT count(*) FROM assessments WHERE id = :id"), {"id": uuid.UUID(lp_id)})
            ).scalar_one()

    assert _run(_raw_sql_visible(world["s1_m"])) == 1
    assert _run(_raw_sql_visible(world["s2_m"])) == 0
    assert _run(_raw_sql_visible(None)) == 0
