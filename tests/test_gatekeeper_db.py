"""Question pipeline over the outbox: flow 1 announces a DRAFT, flow 3 publishes, reviews or quarantines it."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.quality.internal.sympy_runner import AnswerCheck
from app.modules.quality.public import run_gate
from app.modules.questions.public import OptionInput, create_question, ingest_question
from app.platform.models import Tenant
from app.platform.tenancy import DbRole, tenant_transaction

ABCD = [OptionInput(key=k, text=f"Phương án {k}") for k in "ABCD"]


def run(coro):
    return asyncio.run(coro)


def match(_expr: str, _value: str) -> AnswerCheck:
    return AnswerCheck(matches=True)


def conflict(_expr: str, _value: str) -> AnswerCheck:
    return AnswerCheck(matches=False, computed="7")


def sandbox_down(_expr: str, _value: str) -> AnswerCheck:
    return AnswerCheck(matches=False, error="SANDBOX_WORKER_UNAVAILABLE")


@pytest.fixture
def world() -> dict[str, uuid.UUID]:
    async def create():
        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            tenant = Tenant(slug=f"gate-{suffix}", name="Gate")
            session.add(tenant)
            await session.flush()
            user = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
            node_ids = {}
            for kind in ("TOPIC", "SKILL"):
                node_ids[kind] = (
                    await session.execute(
                        text(
                            "INSERT INTO taxonomy_nodes (tenant_id, node_type, code, code_path) "
                            "VALUES (:t, :k, :c, CAST(:p AS ltree)) RETURNING id"
                        ),
                        {"t": tenant.id, "k": kind, "c": f"{kind}_{suffix}", "p": f"{kind}_{suffix}"},
                    )
                ).scalar_one()
            return {"tenant": tenant.id, "user": user, "skill": node_ids["SKILL"], "topic": node_ids["TOPIC"]}

    return run(create())


async def _events(tenant: uuid.UUID, event_type: str) -> list[dict]:
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        rows = await session.execute(
            text("SELECT payload_json FROM outbox_events WHERE tenant_id = :t AND event_type = :e"),
            {"t": tenant, "e": event_type},
        )
        return [r.payload_json for r in rows]


async def _state(tenant: uuid.UUID, question_id: uuid.UUID):
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        return (
            await session.execute(
                text(
                    "SELECT publication_status, verification_status, rights_status, item_type, exam_framework_tags "
                    "FROM questions WHERE id = :q"
                ),
                {"q": question_id},
            )
        ).one()


async def _answer(version_id: uuid.UUID, tenant: uuid.UUID):
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        return await session.scalar(
            text("SELECT answer_schema FROM question_version_answers WHERE question_version_id = :v"), {"v": version_id}
        )


def _gate(world, version_id, **kw):
    async def go():
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            return await run_gate(session, version_id=version_id, approved_by=world["user"], **kw)

    return run(go())


def _ingest(world, *, code, item_type, stem, answer, options=(), node="skill", tags=("SGK_KNTT",)):
    async def go():
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            return await ingest_question(
                session,
                tenant_id=world["tenant"],
                created_by=world["user"],
                stable_code=code,
                item_type=item_type,
                stem_text=stem,
                answer_schema=answer,
                options=options,
                primary_taxonomy_node_id=world[node],
                exam_framework_tags=tags,
                source_asset_id=None,
            )

    return run(go())


def test_ingest_announces_a_new_draft_once(world):
    first = _ingest(world, code="G-1", item_type="SHORT_NUMERIC", stem="Tính 1 + 1.", answer={"value": "2"})
    assert first.created
    again = _ingest(world, code="G-2", item_type="SHORT_NUMERIC", stem="Tính 1 + 1.", answer={"value": "2"})
    assert not again.created  # the same content is not announced a second time
    (event,) = run(_events(world["tenant"], "question.draft.ingested"))
    assert event["question_id"] == str(first.question.id) and event["version_id"] == str(first.version.id)
    assert event["stable_code"] == "G-1" and event["tenant_id"] == str(world["tenant"])


def test_a_computed_short_answer_is_verified_tagged_also_essay_and_published(world):
    got = _ingest(world, code="G-3", item_type="SHORT_NUMERIC", stem="Tính 1 + 1.", answer={"value": "2"})
    outcome = _gate(world, got.version.id, independent_expression="1+1", verifier=match)
    assert outcome.verdict == "PUBLISHED", outcome
    state = run(_state(world["tenant"], got.question.id))
    assert state.publication_status == "PUBLISHED" and state.verification_status == "VERIFIED"
    assert state.rights_status == "ALLOWED_DERIVATIVE" and state.item_type == "SHORT_NUMERIC"
    assert list(state.exam_framework_tags) == ["SGK_KNTT", "ALSO_ESSAY"]
    (event,) = run(_events(world["tenant"], "question.version.published"))
    assert event["question_id"] == str(got.question.id)
    again = _gate(world, got.version.id, independent_expression="1+1", verifier=match)
    assert again.verdict == "SKIPPED"  # a redelivered message changes nothing


def test_a_long_result_becomes_an_essay_without_also_essay(world):
    got = _ingest(
        world,
        code="G-4",
        item_type="ESSAY",
        stem="Tính x.",
        answer={"rubric": "Đáp số -19.6", "max_points": 1, "value": "-19.6"},
    )
    outcome = _gate(world, got.version.id, independent_expression="-98/5", verifier=match)
    assert outcome.verdict == "PUBLISHED", outcome
    state = run(_state(world["tenant"], got.question.id))
    assert state.item_type == "ESSAY" and list(state.exam_framework_tags) == ["SGK_KNTT"]
    assert run(_answer(got.version.id, world["tenant"])) == {"rubric": "Đáp số -19.6", "max_points": 1}


def test_a_conflicting_independent_answer_goes_to_review_and_is_not_published(world):
    got = _ingest(world, code="G-5", item_type="SHORT_NUMERIC", stem="Tính 3 + 4.", answer={"value": "8"})
    outcome = _gate(world, got.version.id, independent_expression="3+4", verifier=conflict)
    assert outcome.verdict == "REVIEW" and outcome.codes == ("ANSWER_CONFLICT",)
    state = run(_state(world["tenant"], got.question.id))
    assert state.publication_status == "DRAFT" and state.verification_status == "UNCHECKED"
    (event,) = run(_events(world["tenant"], "question.review.required"))
    assert event["reason_codes"] == ["ANSWER_CONFLICT"] and event["entity_id"] == str(got.version.id)


def test_an_unavailable_sandbox_fails_closed(world):
    got = _ingest(world, code="G-6", item_type="SHORT_NUMERIC", stem="Tính 3 + 4.", answer={"value": "7"})
    outcome = _gate(world, got.version.id, independent_expression="3+4", verifier=sandbox_down)
    assert outcome.verdict == "REVIEW" and outcome.codes == ("VERIFICATION_UNAVAILABLE",)


def test_a_computed_answer_without_any_independent_evidence_is_reviewed(world):
    got = _ingest(world, code="G-7", item_type="SHORT_NUMERIC", stem="Tính 3 + 4.", answer={"value": "7"})
    outcome = _gate(world, got.version.id, verifier=match)
    assert outcome.verdict == "REVIEW" and outcome.codes == ("NO_INDEPENDENT_VERIFICATION",)


def test_a_single_choice_with_a_hard_rule_defect_is_reviewed_with_every_code(world):
    options = [OptionInput(key=k, text=f"{k}. giá trị {k}") for k in "ABCD"]
    got = _ingest(
        world, code="G-8", item_type="SINGLE_CHOICE", stem="Chọn đáp án. Trả lời: B", answer={"correct_option": "B"},
        options=options, node="topic", tags=("DRAG_DROP",),
    )  # fmt: skip
    outcome = _gate(world, got.version.id)
    assert outcome.verdict == "REVIEW"
    assert {"TAXONOMY_NOT_SKILL", "SGK_TAG_MISSING", "OPTION_HAS_LETTER_PREFIX", "SOLUTION_LEAK"} <= set(outcome.codes)
    assert run(_state(world["tenant"], got.question.id)).publication_status == "DRAFT"


def test_a_clean_single_choice_publishes_and_its_duplicate_is_quarantined(world):
    first = _ingest(
        world, code="G-9", item_type="SINGLE_CHOICE", stem="Chọn phương án đúng.", answer={"correct_option": "C"},
        options=ABCD,
    )  # fmt: skip
    assert _gate(world, first.version.id).verdict == "PUBLISHED"

    async def duplicate():  # create_question does not deduplicate, ingest_question would
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            return await create_question(
                session, tenant_id=world["tenant"], created_by=world["user"], stable_code="G-9-COPY",
                item_type="SINGLE_CHOICE", stem_text="  CHỌN phương án đúng. ", answer_schema={"correct_option": "A"},
                options=ABCD, primary_taxonomy_node_id=world["skill"],
            )  # fmt: skip

    _, copy_version = run(duplicate())
    outcome = _gate(world, copy_version.id)
    assert outcome.verdict == "QUARANTINED" and outcome.codes == ("DUPLICATE_OF_PUBLISHED",)
    (event,) = run(_events(world["tenant"], "question.quarantined"))
    assert event["reason_codes"] == ["DUPLICATE_OF_PUBLISHED"] and event["stable_code"] == "G-9-COPY"


def test_full_three_flow_e2e_ingest_repair_and_gatekeeper_publish(world):
    """End-to-end Flow 1 (ingest) -> Flow 2 (repair against Golden Corpus) -> Flow 3 (gatekeeper publish)."""
    from app.modules.quality.public import run_repair

    # Seed one verified PUBLISHED Golden Exemplar in the tenant so Flow 2 retrieves it
    exemplar = _ingest(
        world, code="GOLD-1", item_type="SINGLE_CHOICE", stem="Câu mẫu chuẩn.", answer={"correct_option": "A"},
        options=ABCD,
    )
    assert _gate(world, exemplar.version.id).verdict == "PUBLISHED"

    # Flow 1: Ingest a flawed DRAFT (prefixed options, leaked solution, TOPIC node, missing SGK_KNTT)
    flawed_opts = [OptionInput(key=k, text=f"{k}. Phương án {k}") for k in "ABCD"]
    flawed = _ingest(
        world,
        code="E2E-1",
        item_type="SINGLE_CHOICE",
        stem="Câu 12: Cho hàm số $y = x^2$. Tìm mệnh đề đúng.\nTrả lời: Đáp án B",
        answer={"correct_option": "B"},
        options=flawed_opts,
        node="topic",
        tags=(),
    )

    # Flow 2: Repair the draft using Golden Corpus exemplars and deterministic normalizers
    async def repair():
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            return await run_repair(session, version_id=flawed.version.id)

    rep_outcome = run(repair())
    assert rep_outcome.verdict == "REPAIRED"
    assert "GOLD-1" in rep_outcome.exemplar_codes
    assert {"HEALED_STEM_TEXT", "HEALED_OPTIONS", "ADDED_SGK_TAG"} <= set(rep_outcome.repair_codes)
    assert any(c in rep_outcome.repair_codes for c in ("ASSIGNED_SKILL_TAXONOMY", "FALLBACK_SKILL_TAXONOMY"))
    (rep_event,) = run(_events(world["tenant"], "question.repaired"))
    assert rep_event["stable_code"] == "E2E-1"

    # Flow 3: Gatekeeper checks all 12 hard rules on the repaired draft and publishes it
    gate_outcome = _gate(world, flawed.version.id)
    assert gate_outcome.verdict == "PUBLISHED", gate_outcome
    state = run(_state(world["tenant"], flawed.question.id))
    assert state.publication_status == "PUBLISHED" and state.verification_status == "VERIFIED"
    assert "SGK_KNTT" in state.exam_framework_tags


def test_existing_key_corroborated_by_ai_votes_publishes_without_sympy(world):
    async def seed_with_rationale(code: str, stem: str, opts: list[OptionInput], answer: dict, rationale: dict):
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            got = await ingest_question(
                session,
                tenant_id=world["tenant"],
                created_by=world["user"],
                stable_code=code,
                item_type="SINGLE_CHOICE" if opts else "SHORT_NUMERIC",
                stem_text=stem,
                answer_schema=answer,
                options=opts,
                primary_taxonomy_node_id=world["skill"],
                exam_framework_tags=("SGK_KNTT",),
                source_asset_id=None,
            )
            await session.execute(
                text(
                    "UPDATE question_version_answers SET rationale_json = CAST(:rj AS jsonb) "
                    "WHERE question_version_id = :vid"
                ),
                {"rj": __import__("json").dumps(rationale), "vid": got.version.id},
            )
            return got

    num_opts = [OptionInput(key=k, text=str(i)) for k, i in zip("ABCD", (1, 2, 3, 4), strict=True)]
    agreed = run(
        seed_with_rationale(
            "EX-AGREE-1",
            "Tính giá trị của tham số m để phương trình có nghiệm.",
            num_opts,
            {"correct_option": "B"},
            {"answer_source": "EXISTING", "key_votes": ["B", "B"], "warnings": []},
        )
    )
    assert _gate(world, agreed.version.id).verdict == "PUBLISHED"

    mismatched = run(
        seed_with_rationale(
            "EX-MISMATCH-1",
            "Tính giá trị khác của tham số m.",
            (),
            {"value": "42"},
            {"answer_source": "EXISTING", "key_votes": ["42"], "warnings": ["NUMERIC_CHECK_MISMATCH"]},
        )
    )
    assert _gate(world, mismatched.version.id).codes == ("NO_INDEPENDENT_VERIFICATION",)


