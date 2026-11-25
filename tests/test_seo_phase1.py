"""SEO Phase 1A: K12 seed of every subject and the other book series, the TEXTBOOK_EXERCISE_QA block, the public
search (indexer consumer + visitor endpoint), the gatekeeper's rights hold, the revival of archived drafts and the
public practice papers."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text

from app.contracts.events import EventEnvelopeContract
from app.db import SessionLocal
from app.modules.assembly.public import publish_public_papers, slugify
from app.modules.authoring.internal.studio import textbook_exercise_problems
from app.modules.content.public import ContentBlockDraft, ContentBlockType, create_content_item
from app.modules.curriculum.public import seed_k12_catalog, seed_other_series
from app.modules.quality.public import evaluate_and_publish_content
from app.modules.questions.public import revive_archived_questions
from app.modules.search.internal.indexer import handle_published_event
from app.modules.search.public import index_entity
from app.modules.taxonomy.public import get_node_by_code
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID, Tenant
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_gatekeeper_db import _gate, _ingest, _state, match
from tests.test_gatekeeper_db import world as gate_world  # noqa: F401  (fixture)

SYSTEM = SYSTEM_PUBLIC_TENANT_ID
THEORY = (
    "Định nghĩa: với $a>0$, $a\\neq 1$ và $b>0$, lôgarit cơ số $a$ của $b$ là số $x$ thỏa mãn $a^x = b$. "
    "Tính chất: $\\log_a (bc) = \\log_a b + \\log_a c$ và $\\log_a \\frac{b}{c} = \\log_a b - \\log_a c$."
)
EXERCISE = {
    "book_series": "CTST", "book_kind": "SGK", "exercise_label": "Bài 1.12", "page": 18,
    "problem": "Tính $\\log_2 8 + \\log_3 9$ và giải thích các bước biến đổi theo định nghĩa lôgarit.",
    "answer": "$5$",
    "solution_steps": ["Ta có $\\log_2 8 = 3$ vì $2^3 = 8$.", "Ta có $\\log_3 9 = 2$, vậy tổng là $5$."],
}  # fmt: skip


def run(coro):
    return asyncio.run(coro)


async def _one(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).one()


async def _scalar(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).scalar()


@pytest.fixture
def actor() -> uuid.UUID:
    async def create():
        async with SessionLocal() as session, session.begin():
            return (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()

    return run(create())


# --- the K12 seed and the other series ------------------------------------------------------------------------------


def test_the_k12_seed_covers_any_subject_and_the_other_series_map_onto_its_tree(actor):
    async def scenario():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            first = await seed_k12_catalog(session, grades=[10], subject_codes=["CHEMISTRY", "ENG"])
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            again = await seed_k12_catalog(session, grades=[10], subject_codes=["CHEMISTRY", "ENG"])
            other = await seed_other_series(session, series=("ctst", "canh-dieu"), slugs=["hoa-hoc-10", "toan-10"])
            other_again = await seed_other_series(session, series=("ctst",), slugs=["hoa-hoc-10"])
            chem_root = await get_node_by_code(session, code="hoa-hoc-10", tenant_id=SYSTEM)
        return first, again, other, other_again, chem_root

    first, again, other, other_again, chem_root = run(scenario())
    assert first.curriculum_versions_created == 2 and first.taxonomy_nodes_created > 30
    assert (again.curriculum_versions_created, again.taxonomy_nodes_created, again.mappings_created) == (0, 0, 0)
    assert chem_root is not None
    # Toán 10 KNTT is not seeded here: its CTST / CD books are reported, not created half-mapped
    assert sorted(other.missing_kntt_books) == ["canh-dieu-toan-10", "ctst-toan-10"]
    assert other.curriculum_versions_created == 2 and other.summary().get("LESSON", 0) > 10
    assert other_again.curriculum_versions_created == 0 and other_again.mappings_created == 0

    versions = run(_one(
        "SELECT count(*) FILTER (WHERE status = 'DRAFT' AND version_label IN ('CTST', 'CANH_DIEU')), "
        "count(*) FILTER (WHERE status = 'PUBLISHED' AND version_label = 'KNTT') FROM curriculum_versions "
        "WHERE tenant_id = :s", s=SYSTEM,
    ))  # fmt: skip
    assert tuple(versions) == (2, 2)
    # every mapped CTST lesson points at a node of the one KNTT Hóa học 10 tree: one topic tree, one question bank
    outside = run(_scalar(
        "SELECT count(*) FROM taxonomy_mappings m JOIN curriculum_nodes cn ON cn.id = m.curriculum_node_id "
        "JOIN curriculum_versions cv ON cv.id = cn.curriculum_version_id JOIN taxonomy_nodes tn ON tn.id = "
        "m.taxonomy_node_id JOIN taxonomy_nodes root ON root.code = 'hoa-hoc-10' AND root.tenant_id = :s "
        "WHERE cv.code = 'ctst-hoa-hoc-10' AND NOT tn.code_path <@ root.code_path", s=SYSTEM,
    ))  # fmt: skip
    assert outside == 0

    async def school_view():
        async with SessionLocal() as session, session.begin():
            school = Tenant(slug=f"k12-{uuid.uuid4().hex[:8]}", name="K12")
            session.add(school)
            await session.flush()
        async with tenant_transaction(school.id, role=DbRole.APP_RW) as session:
            return set((await session.execute(text("SELECT code FROM curriculum_versions"))).scalars())

    visible = run(school_view())
    assert {"kntt-hoa-hoc-10", "kntt-tieng-anh-10"} <= visible
    assert not {c for c in visible if c.startswith(("ctst-", "canh-dieu-"))}, "DRAFT series stay invisible"


# --- the textbook exercise block ------------------------------------------------------------------------------------


def test_the_textbook_exercise_payload_is_checked():
    assert textbook_exercise_problems(EXERCISE) == []
    broken = {"book_series": "SGK_LA", "book_kind": "BT", "page": 0, "solution_steps": ["", 3]}
    codes = {code for code, _ in textbook_exercise_problems(broken)}
    assert codes == {
        "INVALID_TEXTBOOK_SERIES", "INVALID_TEXTBOOK_KIND", "MISSING_EXERCISE_LABEL", "INVALID_TEXTBOOK_PAGE",
        "MISSING_EXERCISE_PROBLEM", "INVALID_SOLUTION_STEPS",
    }  # fmt: skip
    assert "MISSING_EXERCISE_SOLUTION" in {c for c, _ in textbook_exercise_problems({**EXERCISE, "solution_steps": []})}
    assert {c for c, _ in textbook_exercise_problems({**EXERCISE, "solution_steps": None, "solution_md": "x"})} == set()


def test_a_lesson_of_textbook_exercises_passes_the_gate_and_its_rows_are_stored(actor):
    async def scenario():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await seed_k12_catalog(session, grades=[11], subject_codes=["MATH"])
            book = await get_node_by_code(session, code="toan-11", tenant_id=SYSTEM)
            blocks = [
                ContentBlockDraft(0, ContentBlockType.TEXTBOOK_EXERCISE_QA, EXERCISE),
                ContentBlockDraft(1, ContentBlockType.TEXTBOOK_EXERCISE_QA, {**EXERCISE, "exercise_label": "Bài 1.13",
                                                                              "problem": EXERCISE["problem"] + " (b)"}),
            ]  # fmt: skip
            item, _ = await create_content_item(
                session, tenant_id=SYSTEM, created_by=actor, content_type="LESSON",
                slug=f"giai-sgk-{uuid.uuid4().hex[:6]}", title="Giải bài tập SGK Toán 11 CTST – Bài 1",
                blocks=blocks, rights_status="OWNED", primary_taxonomy_node_id=book.id,
            )  # fmt: skip
            outcome = await evaluate_and_publish_content(session, content_item_id=item.id, actor_id=actor)
            return item.id, outcome

    item_id, outcome = run(scenario())
    assert outcome.passed, outcome.as_dict()
    stored = run(_scalar(
        "SELECT count(*) FROM content_blocks b JOIN content_items ci ON ci.current_version_id = b.content_version_id "
        "WHERE ci.id = :i AND b.block_type = 'TEXTBOOK_EXERCISE_QA'", i=item_id,
    ))  # fmt: skip
    assert stored == 2, "the CHECK of content_blocks accepts the new block type"


# --- the public search ----------------------------------------------------------------------------------------------


def _system_lesson(actor, slug: str, *, tier: str = "FREE", taxonomy_node_id: uuid.UUID | None = None) -> uuid.UUID:
    async def create():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            blocks = [ContentBlockDraft(0, ContentBlockType.THEORY_SUMMARY, {"text": THEORY + f" Từ khóa {slug}."})]
            item, version = await create_content_item(
                session, tenant_id=SYSTEM, created_by=actor, content_type="LESSON", slug=slug,
                title=f"Lôgarit nâng cao {slug}", blocks=blocks, rights_status="OWNED", access_tier=tier,
                visibility_scope="SYSTEM_PUBLIC",
            )  # fmt: skip
            await session.execute(text("UPDATE content_items SET primary_taxonomy_node_id = :t WHERE id = :i"),
                                  {"i": item.id, "t": taxonomy_node_id})  # fmt: skip
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await session.execute(
                text("UPDATE content_items SET verification_status = 'VERIFIED' WHERE id = :i"), {"i": item.id}
            )
            from app.modules.authoring.public import validate_content_version
            from app.modules.content.public import publish_version

            await publish_version(
                session, version.id, published_by=actor,
                validator=lambda state: validate_content_version(state, asset_catalog={}),
            )  # fmt: skip
        return item.id

    return run(create())


def test_the_indexer_consumer_and_the_visitor_search(actor, client):
    tag = uuid.uuid4().hex[:8]
    free_id = _system_lesson(actor, f"tim-{tag}")
    paid_id = _system_lesson(actor, f"tra-phi-{tag}", tier="STUDENT_PRO")

    async def consume():
        # the outbox consumer's role and transaction: ulp_worker_ingestion in the event's tenant
        for item_id in (free_id, paid_id):
            envelope = EventEnvelopeContract(
                event_type="content.published", tenant_id=SYSTEM, aggregate_type="content_item",
                aggregate_id=item_id, payload={"content_item_id": str(item_id)},
            )  # fmt: skip
            async with tenant_transaction(SYSTEM, role=DbRole.WORKER_INGESTION) as session:
                await handle_published_event(session, envelope)

    run(consume())
    scopes = run(_one(
        "SELECT max(visibility_scope) FILTER (WHERE entity_id = :f), "
        "max(visibility_scope) FILTER (WHERE entity_id = :p) "
        "FROM search_documents WHERE tenant_id = :s", f=free_id, p=paid_id, s=SYSTEM,
    ))  # fmt: skip
    assert tuple(scopes) == ("SYSTEM_PUBLIC", "TENANT_PRIVATE"), "a paid lesson is not in the visitor's search"

    found = client.get("/api/v1/search/public", params={"q": tag})
    assert found.status_code == 200, found.text
    assert found.headers["cache-control"] == "public, max-age=120"
    hits = found.json()["items"]
    assert [(h["doc_type"], h["slug"]) for h in hits] == [("CONTENT", f"tim-{tag}")]
    assert client.get("/api/v1/search/public", params={"doc_type": "ASSESSMENT"}).status_code == 422

    async def archive_and_reindex():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await session.execute(text("UPDATE content_items SET publication_status = 'ARCHIVED' WHERE id = :i"),
                                  {"i": free_id})  # fmt: skip
            return await index_entity(session, doc_type="CONTENT", entity_id=free_id)

    assert run(archive_and_reindex()) == "REMOVED"
    assert client.get("/api/v1/search/public", params={"q": tag}).json()["items"] == []


def test_the_visitor_search_filters_by_subject_branch(actor, client):
    async def seed_physics():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await seed_k12_catalog(session, grades=[11], subject_codes=["PHYSICS"])

    run(seed_physics())
    # the seeded tree sits under the branch the endpoint maps `vat-li` to
    node_id = run(_scalar(
        "SELECT id FROM taxonomy_nodes WHERE tenant_id = :s AND code_path <@ CAST('k12.physics' AS ltree) "
        "ORDER BY nlevel(code_path) DESC LIMIT 1", s=SYSTEM,
    ))  # fmt: skip
    assert node_id is not None
    tag = uuid.uuid4().hex[:8]
    lesson_id = _system_lesson(actor, f"vat-li-{tag}", taxonomy_node_id=node_id)

    async def index():
        async with tenant_transaction(SYSTEM, role=DbRole.WORKER_INGESTION) as session:
            return await index_entity(session, doc_type="CONTENT", entity_id=lesson_id)

    run(index())
    in_physics = client.get("/api/v1/search/public", params={"q": tag, "subject": "vat-li"})
    assert in_physics.status_code == 200, in_physics.text
    assert [h["slug"] for h in in_physics.json()["items"]] == [f"vat-li-{tag}"]
    assert client.get("/api/v1/search/public", params={"q": tag, "subject": "toan"}).json()["items"] == []
    assert client.get("/api/v1/search/public", params={"q": tag, "subject": "thien-van"}).status_code == 422


# --- the gatekeeper's rights hold -----------------------------------------------------------------------------------


def test_the_gate_verifies_a_crawled_pending_question_but_never_clears_its_rights(gate_world):  # noqa: F811
    crawled = _ingest(gate_world, code="CRW-H-1", item_type="SHORT_NUMERIC", stem="Tính 2 + 2.", answer={"value": "4"})
    outcome = _gate(gate_world, crawled.version.id, independent_expression="2+2", verifier=match)
    assert outcome.verdict == "REVIEW" and outcome.codes == ("RIGHTS_PENDING_REVIEW",), outcome
    state = run(_state(gate_world["tenant"], crawled.question.id))
    assert (state.publication_status, state.verification_status, state.rights_status) == (
        "DRAFT", "VERIFIED", "PENDING_REVIEW"
    )  # fmt: skip

    drive = _ingest(gate_world, code="GDRIVE-H-1", item_type="SHORT_NUMERIC", stem="Tính 3 + 3.", answer={"value": "6"})
    assert _gate(gate_world, drive.version.id, independent_expression="3+3", verifier=match).verdict == "PUBLISHED"
    drive_state = run(_state(gate_world["tenant"], drive.question.id))
    assert (drive_state.publication_status, drive_state.rights_status) == ("PUBLISHED", "ALLOWED_DERIVATIVE")


# --- the revival of archived drafts ---------------------------------------------------------------------------------


def test_archived_drafts_come_back_as_drafts_under_the_canonical_book(gate_world):  # noqa: F811
    tenant = gate_world["tenant"]

    async def setup():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await seed_k12_catalog(session, grades=[10], subject_codes=["CHEMISTRY"])
            book = await get_node_by_code(session, code="hoa-hoc-10", tenant_id=SYSTEM)
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            crawler_node = (
                await session.execute(
                    text(
                        "INSERT INTO taxonomy_nodes (tenant_id, node_type, code, code_path) VALUES (:t, 'TOPIC', "
                        ":c, CAST('HOA_HOC_10.KET_NOI_TRI_THUC' AS ltree)) RETURNING id"
                    ),
                    {"t": tenant, "c": f"crawl-{uuid.uuid4().hex[:6]}"},
                )  # fmt: skip
            ).scalar_one()
        return book.id, crawler_node

    book_id, crawler_node = run(setup())
    ids = []
    for n in range(3):
        got = _ingest(gate_world, code=f"CRW-R-{n}", item_type="SHORT_NUMERIC", stem=f"Tính {n} + 5.",
                      answer={"value": str(n + 5)})  # fmt: skip
        ids.append(got.question.id)

    async def archive():
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            await session.execute(
                text("UPDATE questions SET publication_status = 'ARCHIVED', verification_status = 'AUTO_VERIFIED', "
                     "primary_taxonomy_node_id = :n WHERE id = ANY(CAST(:ids AS uuid[]))"),
                {"n": crawler_node, "ids": [str(i) for i in ids]},
            )  # fmt: skip

    run(archive())

    async def revive(dry_run, limit=None):
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            return await revive_archived_questions(
                session, tenant_id=tenant, root_to_node={"HOA_HOC_10": book_id, "SINH_HOC_10": None},
                limit=limit, dry_run=dry_run,
            )  # fmt: skip

    dry = run(revive(True))
    assert (dry.candidates, dry.revived, dry.by_rights) == (3, 3, {"PENDING_REVIEW": 3})
    assert run(_state(tenant, ids[0])).publication_status == "ARCHIVED", "a dry run writes nothing"
    applied = run(revive(False, limit=2))
    assert applied.revived == 2
    rows = run(_scalar(
        "SELECT json_agg(json_build_array(q.publication_status, q.verification_status, q.rights_status, "
        "q.primary_taxonomy_node_id = :b, v.change_reason) ORDER BY q.stable_code) FROM questions q "
        "JOIN question_versions v ON v.question_id = q.id WHERE q.id = ANY(CAST(:ids AS uuid[]))",
        b=book_id, ids=[str(i) for i in ids],
    ))  # fmt: skip
    assert rows[:2] == [["DRAFT", "UNCHECKED", "PENDING_REVIEW", True, "REVIVED_FROM_ARCHIVE"]] * 2
    assert rows[2][0] == "ARCHIVED", "the limit is respected"
    assert run(revive(False)).revived == 1, "a second run takes what is left"


# --- the public practice papers -------------------------------------------------------------------------------------


def test_public_papers_are_assembled_from_the_public_bank_and_read_without_answers(actor, client):
    from app.modules.questions.public import OptionInput, create_question, publish_question_version
    from app.modules.review.public import approve_question_version

    tag = uuid.uuid4().hex[:6].upper()

    async def setup():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await seed_k12_catalog(session, grades=[12], subject_codes=["MATH"])
            book = await get_node_by_code(session, code="toan-12", tenant_id=SYSTEM)
            for n in range(12):  # public single-choice questions of the book, published the official way
                _q, version = await create_question(
                    session, tenant_id=SYSTEM, created_by=actor, stable_code=f"SYS-PAPER-{tag}-{n}",
                    item_type="SINGLE_CHOICE", stem_text=f"Câu hỏi đề {tag} số {n}: giá trị của $2^{n}$ là",
                    options=[OptionInput(key=k, text=f"${n}{k}$") for k in "ABCD"],
                    answer_schema={"correct_option": "C"}, rationale={"solution_steps": ["SECRET-SOLUTION"]},
                    primary_taxonomy_node_id=book.id, visibility_scope="SYSTEM_PUBLIC", access_tier="FREE",
                    rights_status="OWNED",
                )  # fmt: skip
                await approve_question_version(
                    session, tenant_id=SYSTEM, reviewer_id=actor, version_id=version.id, reason="seed for papers"
                )
                await publish_question_version(session, version.id, approved_by=actor)

    run(setup())

    async def papers(dry_run):
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            return await publish_public_papers(
                session, published_by=actor, questions_per_paper=5, papers_per_book=2, dry_run=dry_run
            )

    dry = run(papers(True))
    assert [p["slug"] for p in dry.planned if p["book"] == "toan-12"] == [
        slugify("Đề trắc nghiệm Toán 12 – Đề số 1"), slugify("Đề trắc nghiệm Toán 12 – Đề số 2"),
    ]  # fmt: skip
    assert dry.published == []
    done = run(papers(False))
    assert len([p for p in done.published if p["book"] == "toan-12"]) == 2, done.as_dict()
    again = run(papers(False))
    assert {s["reason"] for s in again.skipped if s.get("book") == "toan-12"} == {"ALREADY_THERE"}

    listed = client.get("/api/v1/assessments/published").json()["items"]
    mine = [p for p in listed if p["slug"].startswith("de-trac-nghiem-toan-12")]
    assert len(mine) == 2 and all(p["question_count"] == 5 for p in mine)
    detail = client.get(f"/api/v1/assessments/published/{mine[0]['slug']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["sections"][0]["question_count"] == 5 and len(body["items"]) == 5
    assert body["items"][0]["stem"]["text"].startswith(f"Câu hỏi đề {tag}")
    for word in ("correct_option", "SECRET-SOLUTION", "answer_schema", "answer_key", "rationale"):
        assert word not in detail.text, word
    assert client.get(f"/api/v1/assessments/published/{mine[0]['id']}").status_code == 200, "by id too"
    assert client.get("/api/v1/assessments/published/khong-co-de-nay").status_code == 404
    assert client.get("/api/v1/assessments/published/bad%20slug").status_code == 404
    assert json.dumps(listed).count("correct_option") == 0
