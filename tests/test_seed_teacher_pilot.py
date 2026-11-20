"""scripts/seed_teacher_pilot.py and scripts/generate_k12_study_lessons.py on real PostgreSQL rows with RLS.

* a dry run writes nothing; two real runs create the accounts, classes, curriculum and search rows once;
* V1 legacy questions (`LEG-*`) and documents (`leg-doc-*`) already verified and cleared are published once, through
  the module services (the publish gates apply);
* crawled questions (`CRW-*`) are only listed for review: none changes, and the good ones are told from the bad;
* one DRAFT lesson per topic, five blocks, created once; a lesson never carries an answer of the bank.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from app.ops.seed_demo import seed_demo
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import tenant_transaction
from scripts import generate_k12_study_lessons as lessons
from scripts import seed_teacher_pilot as pilot

TENANT = "h2edu-demo"
SECRET = "SECRET-KEY-OF-THE-BANK"


async def _scalar(tenant: uuid.UUID, sql: str, **params):
    async with tenant_transaction(tenant) as session:
        return (await session.execute(text(sql), params)).scalar()


async def _tenant_id() -> uuid.UUID:
    return await _scalar(SYSTEM_PUBLIC_TENANT_ID, "SELECT id FROM tenants WHERE slug = :s", s=TENANT)


async def _question(
    tenant: uuid.UUID,
    code: str,
    *,
    item_type: str = "SINGLE_CHOICE",
    rights: str = "ALLOWED_DERIVATIVE",
    verification: str = "VERIFIED",
    published: bool = False,
    options: list[str] | None = ("1", "2", "3", "4"),
    answer: dict | None = None,
    rationale: dict | None = None,
    taxonomy: uuid.UUID | None = None,
    stem: str = "Cho hàm số $y = x^2 + 1$. Tính giá trị",
) -> uuid.UUID:
    qid, vid = uuid.uuid4(), uuid.uuid4()
    digest = hashlib.sha256(code.encode()).hexdigest()
    opts = [{"key": "ABCD"[i], "text": t} for i, t in enumerate(options or [])]
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO questions (id, tenant_id, visibility_scope, stable_code, item_type, difficulty_level, "
                "verification_status, rights_status, primary_taxonomy_node_id) "
                "VALUES (:q, :t, 'TENANT_PRIVATE', :c, :it, 'TH', :ver, :r, :tax)"
            ),
            {"q": qid, "t": tenant, "c": code, "it": item_type, "ver": verification, "r": rights, "tax": taxonomy},
        )
        await session.execute(
            text(
                "INSERT INTO question_versions (id, tenant_id, visibility_scope, question_id, version_no, stem_json, "
                "options_json, content_hash, structural_hash) VALUES (:v, :t, 'TENANT_PRIVATE', :q, 1, "
                "CAST(:stem AS jsonb), CAST(:opts AS jsonb), :h, :h)"
            ),
            {
                "v": vid, "t": tenant, "q": qid, "stem": json.dumps({"text": f"{stem} {code}?"}),
                "opts": json.dumps(opts), "h": digest,
            },
        )  # fmt: skip
        for i, o in enumerate(opts):
            await session.execute(
                text(
                    "INSERT INTO question_options (tenant_id, question_version_id, option_key, content_json, "
                    "sequence_order) VALUES (:t, :v, :k, CAST(:c AS jsonb), :n)"
                ),
                {"t": tenant, "v": vid, "k": o["key"], "c": json.dumps({"text": o["text"]}), "n": i + 1},
            )
        await session.execute(
            text(
                "INSERT INTO question_version_answers (question_version_id, tenant_id, answer_schema, rationale_json) "
                "VALUES (:v, :t, CAST(:a AS jsonb), CAST(:r AS jsonb))"
            ),
            {
                "v": vid, "t": tenant, "a": json.dumps(answer or {"correct_option": "B"}),
                "r": json.dumps(rationale or {"solution_steps": f"Lời giải chi tiết {SECRET} từng bước rõ ràng."}),
            },
        )  # fmt: skip
        if published:
            await session.execute(
                text("UPDATE questions SET publication_status = 'PUBLISHED', current_version_id = :v WHERE id = :q"),
                {"v": vid, "q": qid},
            )
    return qid


async def _legacy_document(tenant: uuid.UUID, slug: str) -> uuid.UUID:
    item_id = uuid.uuid4()
    async with tenant_transaction(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO content_items (id, tenant_id, content_type, slug, verification_status, rights_status) "
                "VALUES (:i, :t, 'DOCUMENT', :s, 'VERIFIED', 'ALLOWED_DERIVATIVE')"
            ),
            {"i": item_id, "t": tenant, "s": slug},
        )
        blocks = [{"block_order": 0, "block_type": "THEORY_SUMMARY", "payload_json": {"markdown": "Tài liệu V1 $a=b$"}}]
        await session.execute(
            text(
                "INSERT INTO content_versions (tenant_id, content_item_id, version_no, title, blocks_json) "
                "VALUES (:t, :i, 1, :title, CAST(:b AS jsonb))"
            ),
            {"t": tenant, "i": item_id, "title": f"Tài liệu {slug}", "b": json.dumps(blocks)},
        )
    return item_id


def _args(tmp_path: Path, **extra) -> object:
    argv = ["--accounts-out", str(tmp_path / "gv.csv"), "--teachers", "3", "--learners", "1"]
    for key, value in extra.items():
        flag = "--" + key.replace("_", "-")
        argv += [flag] if value is True else [flag, str(value)]
    return pilot.build_parser().parse_args(argv)


async def _counts(tenant: uuid.UUID) -> dict[str, int]:
    sql = {
        "teachers": "SELECT count(*) FROM memberships WHERE tenant_id = :t AND 'TEACHER' = ANY(roles)",
        "classes": "SELECT count(*) FROM classes WHERE tenant_id = :t",
        "search": "SELECT count(*) FROM search_documents WHERE tenant_id = :t",
        "published_legacy": "SELECT count(*) FROM questions WHERE tenant_id = :t AND stable_code LIKE 'LEG-%' "
        "AND publication_status = 'PUBLISHED'",
        "published_docs": "SELECT count(*) FROM content_items WHERE tenant_id = :t AND slug LIKE 'leg-doc-%' "
        "AND publication_status = 'PUBLISHED'",
        "published_crawler": "SELECT count(*) FROM questions WHERE tenant_id = :t AND stable_code LIKE 'CRW-%' "
        "AND publication_status <> 'DRAFT'",
    }
    out = {k: await _scalar(tenant, q, t=tenant) for k, q in sql.items()}
    out["curriculum"] = await _scalar(SYSTEM_PUBLIC_TENANT_ID, "SELECT count(*) FROM curriculum_versions")
    out["system_search"] = await _scalar(
        SYSTEM_PUBLIC_TENANT_ID, "SELECT count(*) FROM search_documents WHERE tenant_id = :t", t=SYSTEM_PUBLIC_TENANT_ID
    )
    return out


@pytest.fixture
def school(client):
    asyncio.run(seed_demo())
    tenant = asyncio.run(_tenant_id())
    asyncio.run(_question(tenant, "LEG-910001"))
    asyncio.run(_question(tenant, "LEG-910002", item_type="ESSAY", options=[], answer={"rubric": "x", "max_points": 1}))
    asyncio.run(_question(tenant, "LEG-910003", rights="PENDING_REVIEW"))  # rights not cleared: never published
    asyncio.run(_legacy_document(tenant, "leg-doc-910001-giao-trinh"))
    asyncio.run(_question(tenant, "CRW-SITE01-GOOD", rights="PENDING_REVIEW", verification="UNCHECKED"))
    asyncio.run(
        _question(
            tenant, "CRW-SITE01-NOSTEPS", rights="PENDING_REVIEW", verification="UNCHECKED",
            rationale={"solution_steps": ""},
        )
    )  # fmt: skip
    asyncio.run(
        _question(
            tenant, "CRW-SITE01-BADOPTS", rights="PENDING_REVIEW", verification="UNCHECKED", options=["1", "1", "", "4"]
        )
    )
    return tenant


def test_a_dry_run_writes_nothing_and_two_runs_seed_once(tmp_path, school):
    tenant = school
    before = asyncio.run(_counts(tenant))

    dry = asyncio.run(pilot.run(_args(tmp_path, dry_run=True)))
    assert dry["accounts"]["planned"] is True and len(dry["accounts"]["teachers"]) == 3
    assert asyncio.run(_counts(tenant)) == before, "a dry run changes nothing"
    assert not (tmp_path / "gv.csv").exists()

    first = asyncio.run(pilot.run(_args(tmp_path)))
    assert "error" not in first, first
    after_first = asyncio.run(_counts(tenant))
    assert after_first["teachers"] >= before["teachers"] + 3
    assert after_first["classes"] > before["classes"]
    assert after_first["curriculum"] > 0
    assert after_first["published_legacy"] == before["published_legacy"] + 2, first["legacy_questions"]
    assert {b["stable_code"] for b in first["legacy_questions"]["published"]} == {"LEG-910001", "LEG-910002"}
    assert after_first["published_docs"] == before["published_docs"] + 1, first["legacy_documents"]
    assert after_first["search"] > 0 and after_first["search"] >= before["search"]
    assert after_first["published_crawler"] == 0, "no crawled question is published"
    review = first["crawler_review"]
    assert [r["stable_code"] for r in review["review_list"]] == ["CRW-SITE01-GOOD"]
    assert review["rejected"] == {"NO_SOLUTION_STEPS": 1, "INVALID_OPTIONS": 1}
    assert SECRET not in json.dumps(first, ensure_ascii=False), "the report never carries an answer"
    emails = (tmp_path / "gv.csv").read_text(encoding="utf-8")
    assert all(f"gv0{n}@h2edu.vn" in emails for n in (1, 2, 3))

    second = asyncio.run(pilot.run(_args(tmp_path)))
    assert "error" not in second, second
    assert asyncio.run(_counts(tenant)) == after_first, "a second run creates nothing new"
    assert second["legacy_questions"]["eligible"] == 0 and second["legacy_documents"]["eligible"] == 0


def _lesson_args(**extra) -> object:
    argv = ["--tenant", TENANT, "--offline", "--min-questions", "1"]
    for key, value in extra.items():
        flag = "--" + key.replace("_", "-")
        argv += [flag] if value is True else [flag, str(value)]
    return lessons.build_parser().parse_args(argv)


async def _topic(tenant: uuid.UUID) -> uuid.UUID:
    return await _scalar(
        tenant, "SELECT id FROM taxonomy_nodes WHERE node_type = 'TOPIC' AND is_active ORDER BY code_path LIMIT 1"
    )


async def _lesson_rows(tenant: uuid.UUID) -> list:
    async with tenant_transaction(tenant) as session:
        return list(
            (
                await session.execute(
                    text(
                        "SELECT i.slug, i.publication_status, i.rights_status, v.blocks_json FROM content_items i "
                        "JOIN content_versions v ON v.content_item_id = i.id "
                        "WHERE i.tenant_id = :t AND i.slug LIKE 'bai-hoc-%' ORDER BY i.slug"
                    ),
                    {"t": tenant},
                )
            ).all()
        )


def test_lessons_are_built_once_per_topic_as_drafts_without_any_answer(school):
    tenant = school
    topic = asyncio.run(_topic(tenant))
    assert topic is not None, "the demo seed has a TOPIC node"
    for n in range(3):
        asyncio.run(_question(tenant, f"PUB-LESSON-{n}", published=True, taxonomy=topic))
    asyncio.run(_question(tenant, "DRAFT-LESSON-X", taxonomy=topic, stem="CÂU NHÁP KHÔNG ĐƯỢC DÙNG"))

    dry = asyncio.run(lessons.generate(_lesson_args(dry_run=True)))
    assert dry["created"], dry
    assert asyncio.run(_lesson_rows(tenant)) == [], "a dry run stores no lesson"

    first = asyncio.run(lessons.generate(_lesson_args()))
    assert first["created"] and not first["skipped"], first
    rows = asyncio.run(_lesson_rows(tenant))
    assert len(rows) == len(first["created"])
    for slug, publication, rights, blocks in rows:
        assert publication == "DRAFT" and rights == "PENDING_REVIEW", slug
        kinds = [b["block_type"] for b in blocks]
        assert kinds == ["THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "WORKED_EXAMPLE", "TIP_WARNING"], slug
        body = json.dumps(blocks, ensure_ascii=False)
        assert SECRET not in body and "correct_option" not in body, "no answer of the bank in a lesson"
        assert "CÂU NHÁP" not in body, "only published questions feed a lesson"

    second = asyncio.run(lessons.generate(_lesson_args()))
    assert second["created"] == [] and sorted(second["already_there"]) == sorted(c["slug"] for c in first["created"])
    assert len(asyncio.run(_lesson_rows(tenant))) == len(rows), "a second run creates no lesson twice"


def test_slugs_and_the_crawler_filter():
    assert lessons.slug_for("MATH.Xác suất có điều kiện") == "bai-hoc-math-xac-suat-co-dieu-kien"
    assert lessons.slug_for("Đạo hàm") == "bai-hoc-dao-ham"
    good = {"solution_steps": "Bước 1 ... bước 2 ... đáp số", "numeric_check": "MATCH"}
    opts = [{"key": k, "text": t} for k, t in zip("ABCD", ["1", "2", "3", "4"], strict=True)]
    assert pilot.crawler_rejection("SINGLE_CHOICE", opts, {"correct_option": "B"}, good) is None
    assert pilot.crawler_rejection("SINGLE_CHOICE", opts, {"correct_option": "E"}, good) == "KEY_NOT_AN_OPTION"
    assert pilot.crawler_rejection("SINGLE_CHOICE", opts, None, good) == "NO_ANSWER"
    mismatch = {**good, "numeric_check": "MISMATCH"}
    assert pilot.crawler_rejection("SHORT_NUMERIC", [], {"value": "1,5"}, mismatch) == "SYMPY_MISMATCH"
    unchecked = {**good, "numeric_check": "SANDBOX_WORKER_UNAVAILABLE"}
    assert pilot.crawler_rejection("SHORT_NUMERIC", [], {"value": "1,5"}, unchecked) == "SYMPY_NOT_CONFIRMED"
    statements = {"a": True, "b": False, "c": True, "d": True}
    assert pilot.crawler_rejection("CLUSTER_TRUE_FALSE", [], {"statements": statements}, good) is None
