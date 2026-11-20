"""Teacher pilot: what a TEACHER may do in the question bank, the exam imports and the public content listing.

* the bank is READ-only for a teacher (`GET /questions`, `GET /questions/{id}`), never an answer in the body or even
  in the SQL; every write (create, new version, publish, validate, bulk import) is still refused (403);
* a teacher reviews the exam imports of their own school (list, structure); another school's import is a 404 for
  every route, the edit and the approval included (RLS, not only the role check);
* `GET /content/published` needs no login and lists only the system tenant's published public items, slug and title,
  never a draft, a tenant's private item or the blocks of a lesson.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import event, text

from app.db import engine
from app.ops.seed_demo import seed_demo
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import tenant_transaction
from tests.test_question_bank_api_db import _insert_question, _login, _make_tenant_with_teacher

LEAKS = ("answer_schema", "rationale", "correct_option", '"statements"', "SECRET")


@pytest.fixture
def world(client):
    seeded = asyncio.run(seed_demo())
    asyncio.run(_make_tenant_with_teacher("pilot-other-school"))
    return {
        "teacher": _login(client, "teacher@h2edu.demo"),
        "other_teacher": _login(client, "teacher@pilot-other-school.test", "pilot-other-school"),
        "tenant_id": uuid.UUID(seeded["tenant"]["id"]),
        "other_tenant_id": asyncio.run(_tenant_id("pilot-other-school")),
        "c01_ids": seeded["entities"]["c01_question_ids"],
        "exam_import_id": seeded["entities"]["exam_import_ids"][0],
    }


async def _tenant_id(slug: str) -> uuid.UUID:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        return (await session.execute(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug})).scalar_one()


# --- question bank: read-only -----------------------------------------------------------------------------------------


def test_a_teacher_reads_the_bank_and_never_an_answer(client, world):
    statements: list[str] = []

    def spy(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", spy)
    try:
        listed = client.get("/api/v1/questions", params={"limit": 100}, headers=world["teacher"])
        detail = client.get(f"/api/v1/questions/{world['c01_ids'][1]}", headers=world["teacher"])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", spy)
    assert listed.status_code == 200, listed.text
    assert detail.status_code == 200, detail.text
    assert listed.json()["items"], "the teacher sees the school's bank"
    assert detail.json()["versions"], "the detail carries the version history"
    assert not [s for s in statements if "question_version_answers" in s], "no query touches the answer table"
    for body in (listed.text, detail.text):
        for leaked in LEAKS:
            assert leaked not in body, leaked


def test_a_teacher_still_cannot_write_or_publish_the_bank(client, world):
    teacher, qid = world["teacher"], world["c01_ids"][0]
    body = {
        "stable_code": "GV.PILOT.1",
        "item_type": "ESSAY",
        "stem_text": "Câu hỏi của giáo viên",
        "answer_schema": {},
    }
    refused = [
        client.post("/api/v1/questions", headers=teacher, json=body),
        client.post(f"/api/v1/questions/{qid}/versions", headers=teacher, json={"change_reason": "sửa"}),
        client.post(f"/api/v1/questions/{qid}/publish", headers=teacher),
        client.post(f"/api/v1/question-versions/{uuid.uuid4()}/validate", headers=teacher),
        client.post("/api/v1/questions/bulk-import/preview", headers=teacher, files={"file": ("a.txt", b"x")}),
    ]
    for response in refused:
        assert response.status_code == 403, (response.request.url, response.text)
        assert response.json()["error_code"] == "FORBIDDEN"


def test_another_schools_private_question_is_neither_listed_nor_readable_by_a_teacher(client, world):
    theirs = asyncio.run(
        _insert_question(world["other_tenant_id"], "PILOT.OTHER.1", scope="TENANT_PRIVATE", publish=True)
    )
    listed = client.get("/api/v1/questions", params={"limit": 100, "q": "PILOT.OTHER"}, headers=world["teacher"])
    assert listed.status_code == 200 and listed.json()["items"] == []
    assert client.get(f"/api/v1/questions/{theirs}", headers=world["teacher"]).status_code == 404
    mine = client.get(f"/api/v1/questions/{theirs}", headers=world["other_teacher"])
    assert mine.status_code == 200, "their own teacher reads it"


def test_a_learner_and_a_visitor_are_still_refused_by_the_bank(client, world):
    learner = _login(client, "learner@h2edu.demo")
    assert client.get("/api/v1/questions", headers=learner).status_code == 403
    assert client.get("/api/v1/questions").status_code == 401


# --- exam imports: the teacher's own school only ---------------------------------------------------------------------


def test_a_teacher_reviews_the_exam_imports_of_their_school(client, world):
    listed = client.get("/api/v1/exam-imports", headers=world["teacher"])
    assert listed.status_code == 200, listed.text
    assert world["exam_import_id"] in {i["id"] for i in listed.json()["items"]}
    structure = client.get(f"/api/v1/exam-imports/{world['exam_import_id']}/structure", headers=world["teacher"])
    assert structure.status_code == 200 and structure.json()["id"] == world["exam_import_id"]


def test_another_schools_teacher_cannot_see_edit_or_approve_an_exam_import(client, world):
    other, import_id = world["other_teacher"], world["exam_import_id"]
    listed = client.get("/api/v1/exam-imports", headers=other)
    assert listed.status_code == 200 and import_id not in {i["id"] for i in listed.json()["items"]}
    sections = [{"section_code": "I", "title": "Phan I", "questions": [{"question_no": 1, "points": 10.0}]}]
    attempts = [
        client.get(f"/api/v1/exam-imports/{import_id}/structure", headers=other),
        client.patch(f"/api/v1/exam-imports/{import_id}/structure", headers=other, json={"sections": sections}),
        client.post(f"/api/v1/exam-imports/{import_id}/approve", headers=other, json={"require_answer_keys": False}),
    ]
    for response in attempts:
        assert response.status_code == 404, (response.request.method, response.request.url, response.text)
    still = client.get(f"/api/v1/exam-imports/{import_id}/structure", headers=world["teacher"])
    assert still.status_code == 200 and still.json()["status"] != "APPROVED", "nothing changed in the owner's school"


def test_a_teacher_cannot_promote_an_approved_import_into_the_question_bank(client, world):
    import_id = world["exam_import_id"]

    async def bank_size() -> int:
        async with tenant_transaction(world["tenant_id"]) as session:
            return (await session.execute(text("SELECT count(*) FROM questions WHERE tenant_id = :t"),
                                          {"t": world["tenant_id"]})).scalar_one()  # fmt: skip

    before = asyncio.run(bank_size())
    body = {"require_answer_keys": False, "promote_to_question_bank": True}
    refused = client.post(f"/api/v1/exam-imports/{import_id}/approve", headers=world["teacher"], json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error_code"] == "FORBIDDEN"
    assert asyncio.run(bank_size()) == before, "no question reached the bank"
    still = client.get(f"/api/v1/exam-imports/{import_id}/structure", headers=world["teacher"])
    assert still.status_code == 200 and still.json()["status"] != "APPROVED", "the refusal approved nothing"

    author = _login(client, "content_author@h2edu.demo")
    allowed = client.post(f"/api/v1/exam-imports/{import_id}/approve", headers=author, json=body)
    assert allowed.status_code != 403, "an author passes the role rule (the import's own checks may still refuse)"


def test_a_learner_is_still_refused_by_the_exam_imports(client, world):
    learner = _login(client, "learner@h2edu.demo")
    assert client.get("/api/v1/exam-imports", headers=learner).status_code == 403


# --- GET /content/published: public, read-only -----------------------------------------------------------------------


async def _content(tenant: uuid.UUID, slug: str, *, publication: str, scope: str) -> None:
    item_id, version_id = uuid.uuid4(), uuid.uuid4()
    published = publication == "PUBLISHED"
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO content_items (id, tenant_id, content_type, slug, visibility_scope, publication_status, "
                "rights_status, verification_status, current_version_id) "
                "VALUES (:i, :t, 'LESSON', :s, :sc, :p, 'OWNED', 'VERIFIED', :cv)"
            ),
            {
                "i": item_id, "t": tenant, "s": slug, "sc": scope, "p": publication,
                "cv": version_id if published else None,
            },
        )  # fmt: skip
        await session.execute(
            text(
                "INSERT INTO content_versions (id, tenant_id, content_item_id, version_no, title, blocks_json, status) "
                "VALUES (:v, :t, :i, 1, :title, CAST(:b AS jsonb), :st)"
            ),
            {
                "v": version_id, "t": tenant, "i": item_id, "title": f"Bài {slug}",
                "b": '[{"block_type": "THEORY_SUMMARY", "payload_json": {"text": "SECRET-BODY"}}]',
                "st": "PUBLISHED" if published else "DRAFT",
            },
        )  # fmt: skip


def test_the_published_listing_is_public_and_shows_only_published_system_material(client, world):
    suffix = uuid.uuid4().hex[:6]
    public = [f"pilot-public-{suffix}-{n}" for n in range(3)]
    for slug in public:
        asyncio.run(_content(SYSTEM_PUBLIC_TENANT_ID, slug, publication="PUBLISHED", scope="SYSTEM_PUBLIC"))
    asyncio.run(_content(SYSTEM_PUBLIC_TENANT_ID, f"pilot-draft-{suffix}", publication="DRAFT", scope="SYSTEM_PUBLIC"))
    asyncio.run(
        _content(SYSTEM_PUBLIC_TENANT_ID, f"pilot-sysprivate-{suffix}", publication="PUBLISHED", scope="TENANT_PRIVATE")
    )
    asyncio.run(_content(world["tenant_id"], f"pilot-school-{suffix}", publication="PUBLISHED", scope="TENANT_PRIVATE"))

    seen: list[dict] = []
    cursor = None
    for _ in range(50):  # pages of 2: the cursor walks the whole listing once
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get("/api/v1/content/published", params=params)  # no Authorization header
        assert page.status_code == 200, page.text
        assert page.headers["cache-control"] == "public, max-age=300"
        body = page.json()
        assert "SECRET-BODY" not in page.text and "blocks" not in page.text
        seen += body["items"]
        cursor = body["next_cursor"]
        if not body["has_more"]:
            assert cursor is None
            break
    slugs = [i["slug"] for i in seen]
    assert len(slugs) == len(set(slugs)), "no item twice across pages"
    mine = [s for s in slugs if suffix in s]
    assert sorted(mine) == sorted(public), "only the published system public items"
    ids = [uuid.UUID(i["id"]) for i in seen]
    assert ids == sorted(ids), "keyset order: ascending id (UUIDv7 = creation order) across pages"
    assert {i["title"] for i in seen if i["slug"] in public} == {f"Bài {s}" for s in public}
    assert set(seen[0]) == {"id", "slug", "title", "content_type", "access_tier", "created_at"}


def test_the_published_listing_refuses_a_forged_cursor(client):
    assert client.get("/api/v1/content/published", params={"cursor": "abc.def"}).status_code in (400, 422)
    bad_type = client.get("/api/v1/content/published", params={"content_type": "lesson; drop"})
    assert bad_type.status_code == 422
