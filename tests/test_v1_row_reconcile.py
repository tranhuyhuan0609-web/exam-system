"""Pha 4 runbook step 3, automated: `v1_reconcile_report --phase post` reconciles EVERY V1 `exams` and
`library_documents` row with what the backfill wrote (ids, title, questions of the paper, document body, stored file),
not only totals. A row the backfill skipped (an exam with no title) or a target edited afterwards fails the phase.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.ops.run_backfill import DEFAULT_SYSTEM_TENANT_ID, run_backfill
from app.ops.v1_reconcile_report import (
    _set_tenant_rls,
    compare_document_row,
    compare_exam_row,
    expected_document_target,
    expected_exam_target,
    reconcile_legacy_documents,
    reconcile_legacy_exams,
)
from tests.test_backfill_execution import _async_db_url, _create_isolated_schema, _seed_v1

TENANT = str(DEFAULT_SYSTEM_TENANT_ID)


# --- pure comparisons ---------------------------------------------------------------------------------------------


def test_exam_rows_compare_title_and_the_exact_set_of_questions():
    ok = {"title": "Đề 1", "question_codes": {"LEG-1", "LEG-2"}}
    assert compare_exam_row(exam_id=1, legacy_title="Đề 1", legacy_question_codes={"LEG-1", "LEG-2"}, target=ok) == []
    assert compare_exam_row(exam_id=1, legacy_title="  ", legacy_question_codes=set(), target=ok) == [
        "NOT_MIGRATED_EMPTY_TITLE"
    ]
    assert compare_exam_row(exam_id=1, legacy_title="Đề 1", legacy_question_codes=set(), target=None) == [
        "ASSESSMENT_MISSING"
    ]
    drift = {"title": "Đề khác", "question_codes": {"LEG-1", "LEG-9"}}
    assert compare_exam_row(exam_id=1, legacy_title="Đề 1", legacy_question_codes={"LEG-1", "LEG-2"}, target=drift) == [
        "TITLE_MISMATCH",
        "QUESTIONS_MISSING:1",
        "QUESTIONS_EXTRA:1",
    ]
    ids = expected_exam_target(TENANT, 7)
    assert ids == expected_exam_target(TENANT, "7"), "deterministic, like the backfill"
    assert ids["assessment_id"] != expected_exam_target(str(uuid.uuid4()), 7)["assessment_id"], "per tenant"


def test_document_rows_compare_title_body_and_file_checksum():
    expected = expected_document_target(5, "Chuyên đề  Hàm số", "# Tóm tắt cực trị")
    assert expected["slug"] == "leg-doc-5-chuyen-de-ham-so"
    good = {"version_title": expected["title"], "markdown": expected["markdown"], "asset_sha256": "a" * 64}
    assert (
        compare_document_row(expected=expected, legacy_storage_key="k.pdf", legacy_checksum="A" * 64, target=good) == []
    )
    assert compare_document_row(expected=expected, legacy_storage_key=None, legacy_checksum=None, target=None) == [
        "CONTENT_ITEM_MISSING"
    ]
    bad = {"version_title": "x", "markdown": "y", "asset_sha256": "b" * 64}
    assert compare_document_row(
        expected=expected, legacy_storage_key="k.pdf", legacy_checksum="a" * 64, target=bad
    ) == [
        "TITLE_MISMATCH",
        "BODY_MISMATCH",
        "RAW_FILE_CHECKSUM_MISMATCH",
    ]
    no_file = {**good, "asset_sha256": None}
    assert compare_document_row(
        expected=expected, legacy_storage_key="k.pdf", legacy_checksum=None, target=no_file
    ) == ["RAW_FILE_MISSING"]
    # a V1 checksum that is not a SHA-256 cannot be compared: the file's presence is what is checked
    assert (
        compare_document_row(expected=expected, legacy_storage_key="k.pdf", legacy_checksum="md5:1", target=good) == []
    )


# --- against a real backfill --------------------------------------------------------------------------------------


def test_every_v1_exam_and_document_row_is_reconciled_after_a_real_backfill():
    schema = f"rowrec_{uuid.uuid4().hex[:10]}"

    async def scenario():
        engine = create_async_engine(_async_db_url(), echo=False)
        try:
            async with engine.begin() as conn:
                await _create_isolated_schema(conn, schema)
                await _seed_v1(conn)
                await run_backfill(conn, batch_size=2)
                await conn.execute(text(f"SET LOCAL search_path TO {schema}, public"))
                await _set_tenant_rls(conn, TENANT)
                tables = {"exams", "exam_questions", "library_documents"}
                exams = await reconcile_legacy_exams(conn, TENANT, tables)
                docs = await reconcile_legacy_documents(conn, TENANT, tables)

                # a paper edited after the backfill, a document whose version went missing: both caught
                first = expected_exam_target(TENANT, 1)["assessment_id"]
                await conn.execute(
                    text("UPDATE assessments SET title = 'Đã sửa tay' WHERE id = CAST(:a AS uuid)"), {"a": first}
                )
                slug = expected_document_target(1, "Chuyên đề Hàm số 12", None)["slug"]
                await conn.execute(
                    text(
                        "UPDATE content_versions SET blocks_json = '[]'::jsonb WHERE content_item_id = "
                        "(SELECT id FROM content_items WHERE slug = :s)"
                    ),
                    {"s": slug},
                )
                exams_after = await reconcile_legacy_exams(conn, TENANT, tables)
                docs_after = await reconcile_legacy_documents(conn, TENANT, tables)
                absent = await reconcile_legacy_exams(conn, TENANT, set())
                await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
                return exams, docs, exams_after, docs_after, absent
        finally:
            await engine.dispose()

    exams, docs, exams_after, docs_after, absent = asyncio.run(scenario())

    assert exams["checked"] == 5
    assert [(f["legacy_id"], f["problems"]) for f in exams["failures"]] == [("3", ["NOT_MIGRATED_EMPTY_TITLE"])]
    assert exams["passed"] is False, "an exam the backfill skipped would be lost by the DROP"
    assert docs["checked"] == 2 and docs["passed"] is True, docs["failures"]

    assert {f["legacy_id"]: f["problems"] for f in exams_after["failures"]}["1"] == ["TITLE_MISMATCH"]
    assert [(f["legacy_id"], f["problems"]) for f in docs_after["failures"]] == [("1", ["BODY_MISMATCH"])]
    assert absent == {
        "table": "exams", "present": False, "checked": 0, "reconciled": 0, "failed": 0, "failures": [], "passed": True,
    }  # fmt: skip
