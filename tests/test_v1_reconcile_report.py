"""Unit and PostgreSQL integration tests for `app.ops.v1_reconcile_report`."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.ops.v1_reconcile_report import (
    extract_source_domain,
    find_answer_leaks,
    find_legacy_table_references,
    main,
    parse_short_answer_numeric,
    run_pha4_check_phase,
    run_post_phase,
    run_pre_phase,
    run_report,
    validate_assessment_answer_key_integrity,
)

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://exam:exam@127.0.0.1:5432/exam_test?ssl=disable",
)


def test_parse_short_answer_numeric_handles_valid_and_malformed_values() -> None:
    assert parse_short_answer_numeric(42) == (True, 42.0, None)
    assert parse_short_answer_numeric("-3,25") == (True, -3.25, None)
    assert parse_short_answer_numeric(["1.5", "3/2" if False else "1,5"])[0] is True
    assert parse_short_answer_numeric({"values": ["0.75", 0.75]})[0] is True

    for bad in (None, "", "   ", [], "abc", True, {"values": []}, ["1.2", "bad"], float("nan")):
        ok, _, _ = parse_short_answer_numeric(bad)
        assert ok is False, f"Expected failure for {bad!r}"


def test_find_answer_leaks_detects_nested_keys() -> None:
    clean_payload = {
        "stem": {"markdown": "Tinh tich phan"},
        "options": [{"key": "A", "text": "1"}, {"key": "B", "text": "2"}],
    }
    assert find_answer_leaks(clean_payload) == []

    leaky = {
        "options": [
            {"key": "A", "text": "1", "is_correct": False},
            {"key": "B", "text": "2", "is_correct": True},
        ]
    }
    leaks = find_answer_leaks(leaky)
    assert len(leaks) == 2
    assert leaks[0]["key"] == "is_correct"


def test_validate_assessment_answer_key_integrity() -> None:
    scheme_id = str(uuid.uuid4())
    qv1 = str(uuid.uuid4())
    qv2 = str(uuid.uuid4())

    valid_payload = {
        "assessment_version_id": str(uuid.uuid4()),
        "scoring_scheme_id": scheme_id,
        "items": {qv1: {"correct_key": "A"}, qv2: {"correct_key": "B"}},
    }
    assert (
        validate_assessment_answer_key_integrity(
            assessment_version_id=str(uuid.uuid4()),
            version_scoring_scheme_id=scheme_id,
            item_question_version_ids=[qv1, qv2],
            answer_key_payload=valid_payload,
        )
        == []
    )

    missing_scheme_errs = validate_assessment_answer_key_integrity(
        assessment_version_id=str(uuid.uuid4()),
        version_scoring_scheme_id=scheme_id,
        item_question_version_ids=[qv1],
        answer_key_payload={"items": {qv1: {"correct_key": "A"}}},
    )
    assert any("MISSING_SCORING_SCHEME_ID" in e for e in missing_scheme_errs)

    missing_item_errs = validate_assessment_answer_key_integrity(
        assessment_version_id=str(uuid.uuid4()),
        version_scoring_scheme_id=scheme_id,
        item_question_version_ids=[qv1, qv2],
        answer_key_payload={"scoring_scheme_id": scheme_id, "items": {qv1: {}}},
    )
    assert any("MISSING_ITEM_KEYS" in e for e in missing_item_errs)

    assert (
        validate_assessment_answer_key_integrity(
            assessment_version_id=str(uuid.uuid4()),
            version_scoring_scheme_id=scheme_id,
            item_question_version_ids=[qv1],
            answer_key_payload=None,
            require_answer_key=False,
        )
        == []
    )
    assert validate_assessment_answer_key_integrity(
        assessment_version_id=str(uuid.uuid4()),
        version_scoring_scheme_id=scheme_id,
        item_question_version_ids=[qv1],
        answer_key_payload=None,
        require_answer_key=True,
    ) == ["MISSING_CURRENT_ANSWER_KEY"]


def test_find_legacy_table_references_ignores_comments_and_partial_names() -> None:
    sql_body = """
    -- Comment mentioning legacy_questions and exams should be ignored
    /* Another block comment with categories */
    SELECT q.id, a.id, ak.assessment_version_id
    FROM questions q
    JOIN assessments a ON a.id = q.id
    JOIN assessment_answer_keys ak ON ak.assessment_version_id = a.current_version_id;
    """
    assert find_legacy_table_references(sql_body) == []

    leaky_sql = """
    CREATE VIEW bad_view AS
    SELECT id FROM public.legacy_questions
    UNION ALL
    SELECT id FROM exams;
    """
    assert find_legacy_table_references(leaky_sql) == ["exams", "legacy_questions"]


def test_extract_source_domain_normalizes_hosts() -> None:
    assert extract_source_domain("https://www.vietjack.com/toan-12/bai-1.html") == "vietjack.com"
    assert extract_source_domain("http://Loigiaihay.com:8080/de-1") == "loigiaihay.com"
    assert extract_source_domain("") == "NO_SOURCE_URL"
    assert extract_source_domain(None) == "NO_SOURCE_URL"


async def _ensure_postgres_or_skip() -> AsyncEngine:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            has_questions = (
                await conn.execute(text("SELECT to_regclass('public.questions') IS NOT NULL"))
            ).scalar_one()
            if not has_questions:
                await engine.dispose()
                pytest.skip("PostgreSQL public.questions table not available in TEST_DATABASE_URL")
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"PostgreSQL unavailable at TEST_DATABASE_URL: {exc}")
    return engine


def test_reconcile_report_phases_pre_post_and_pha4_on_postgres() -> None:
    asyncio.run(_async_reconcile_report_phases_pre_post_and_pha4())


async def _async_reconcile_report_phases_pre_post_and_pha4() -> None:
    engine = await _ensure_postgres_or_skip()
    tenant_id = uuid.uuid4()
    tax_id = uuid.uuid4()
    q_pub_id = uuid.uuid4()
    qv_pub_id = uuid.uuid4()
    q_draft_id = uuid.uuid4()
    scheme_id = uuid.uuid4()
    assess_id = uuid.uuid4()
    av_id = uuid.uuid4()
    assess_draft_id = uuid.uuid4()
    av_draft_id = uuid.uuid4()

    try:
        # 1. Verify top-level run_report() executes cleanly against migrated schema
        top_pre = await run_report(
            phase="pre",
            database_url=TEST_DATABASE_URL,
            tenant_id=str(tenant_id),
            sample_size=10,
        )
        assert top_pre["phase"] == "pre"
        assert "legacy_questions" in top_pre["v1_tables"]

        # 2. Seed rich tenant entities (including PUBLISHED frozen version & assessment answer keys)
        # inside a rolled-back transaction so triggers execute genuinely while cleanup is clean.
        async with engine.connect() as conn:
            trans = await conn.begin()
            try:
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, slug, name, status) "
                        "VALUES (CAST(:tid AS uuid), :slug, :name, 'ACTIVE')"
                    ),
                    {"tid": str(tenant_id), "slug": f"rec-{tenant_id.hex[:8]}", "name": "Reconcile Test"},
                )
                await conn.execute(
                    text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                    {"tid": str(tenant_id)},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO taxonomy_nodes (
                            id, tenant_id, visibility_scope, node_type, code, code_path, is_active
                        )
                        VALUES (
                            CAST(:id AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', 'TOPIC',
                            :code, :cpath, TRUE
                        )
                        """
                    ),
                    {
                        "id": str(tax_id),
                        "tid": str(tenant_id),
                        "code": f"TAX_{tenant_id.hex[:6]}",
                        "cpath": f"MATH.{tenant_id.hex[:6]}",
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO questions (
                            id, tenant_id, visibility_scope, stable_code,
                            primary_taxonomy_node_id, item_type, difficulty_level,
                            verification_status, rights_status, publication_status
                        )
                        VALUES (
                            CAST(:qid AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', :code,
                            CAST(:tax AS uuid), 'SINGLE_CHOICE', 'TH',
                            'VERIFIED', 'OWNED', 'DRAFT'
                        )
                        """
                    ),
                    {
                        "qid": str(q_pub_id),
                        "tid": str(tenant_id),
                        "code": f"Q_{q_pub_id.hex[:8]}",
                        "tax": str(tax_id),
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO question_versions (
                            id, tenant_id, visibility_scope, question_id, version_no,
                            stem_json, options_json, content_hash, structural_hash, is_immutable
                        )
                        VALUES (
                            CAST(:qvid AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', CAST(:qid AS uuid), 1,
                            '{"text": "1+1=?"}'::jsonb,
                            '[{"key": "A", "text": "2"}]'::jsonb,
                            :ch, :sh, FALSE
                        )
                        """
                    ),
                    {
                        "qvid": str(qv_pub_id),
                        "tid": str(tenant_id),
                        "qid": str(q_pub_id),
                        "ch": "a" * 64,
                        "sh": "b" * 64,
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO question_version_answers (
                            question_version_id, tenant_id, answer_schema, rationale_json, is_immutable
                        )
                        VALUES (
                            CAST(:qvid AS uuid), CAST(:tid AS uuid),
                            '{"correct_key": "A"}'::jsonb, '{}'::jsonb, FALSE
                        )
                        """
                    ),
                    {"qvid": str(qv_pub_id), "tid": str(tenant_id)},
                )
                await conn.execute(
                    text(
                        """
                        UPDATE questions
                        SET current_version_id = CAST(:qvid AS uuid), publication_status = 'PUBLISHED'
                        WHERE id = CAST(:qid AS uuid)
                        """
                    ),
                    {"qid": str(q_pub_id), "qvid": str(qv_pub_id)},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO questions (
                            id, tenant_id, visibility_scope, stable_code,
                            primary_taxonomy_node_id, item_type, difficulty_level,
                            verification_status, rights_status, publication_status
                        )
                        VALUES (
                            CAST(:qid AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', :code,
                            NULL, 'SINGLE_CHOICE', 'TH',
                            'AUTO_VERIFIED', 'PENDING_REVIEW', 'DRAFT'
                        )
                        """
                    ),
                    {"qid": str(q_draft_id), "tid": str(tenant_id), "code": f"Q_{q_draft_id.hex[:8]}"},
                )

                await conn.execute(
                    text(
                        """
                        INSERT INTO scoring_scheme_versions (id, code, rules_json)
                        VALUES (CAST(:svid AS uuid), :code, '{}'::jsonb)
                        """
                    ),
                    {"svid": str(scheme_id), "code": f"SC_{scheme_id.hex[:8]}"},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessments (
                            id, tenant_id, visibility_scope, title, subject_code, grade_band, exam_type_code,
                            verification_status, rights_status, publication_status
                        )
                        VALUES (
                            CAST(:aid AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', 'De Test Reconcile Published',
                            'MATH', 'GRADE_12', 'THPTQG', 'VERIFIED', 'OWNED', 'DRAFT'
                        )
                        """
                    ),
                    {"aid": str(assess_id), "tid": str(tenant_id)},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_versions (
                            id, tenant_id, assessment_id, version_no, scoring_scheme_id,
                            duration_seconds, structure_snapshot_json, is_immutable
                        )
                        VALUES (
                            CAST(:avid AS uuid), CAST(:tid AS uuid), CAST(:aid AS uuid), 1,
                            CAST(:svid AS uuid), 900, '{"sections": []}'::jsonb, FALSE
                        )
                        """
                    ),
                    {
                        "avid": str(av_id),
                        "tid": str(tenant_id),
                        "aid": str(assess_id),
                        "svid": str(scheme_id),
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_items (
                            id, tenant_id, assessment_version_id, question_version_id,
                            section_code, sequence_order, points
                        )
                        VALUES (
                            CAST(:iid AS uuid), CAST(:tid AS uuid), CAST(:avid AS uuid), CAST(:qvid AS uuid),
                            'PART_I', 1, 1.00
                        )
                        """
                    ),
                    {"iid": str(uuid.uuid4()), "tid": str(tenant_id), "avid": str(av_id), "qvid": str(qv_pub_id)},
                )
                key_payload = json.dumps(
                    {
                        "assessment_version_id": str(av_id),
                        "scoring_scheme_id": str(scheme_id),
                        "items": {str(qv_pub_id): {"correct_key": "A"}},
                    }
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_answer_keys (
                            assessment_version_id, key_revision_no, tenant_id, is_current,
                            answer_key_payload_json, key_checksum_sha256, change_reason
                        )
                        VALUES (
                            CAST(:avid AS uuid), 1, CAST(:tid AS uuid), TRUE,
                            CAST(:payload AS jsonb), :sha, 'TEST'
                        )
                        """
                    ),
                    {"avid": str(av_id), "tid": str(tenant_id), "payload": key_payload, "sha": "c" * 64},
                )
                await conn.execute(
                    text(
                        """
                        UPDATE assessments
                        SET current_version_id = CAST(:avid AS uuid), publication_status = 'PUBLISHED'
                        WHERE id = CAST(:aid AS uuid)
                        """
                    ),
                    {"aid": str(assess_id), "avid": str(av_id)},
                )

                # Fail-closed DRAFT assessment with assessment_items and NO answer key (default backfill state)
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessments (
                            id, tenant_id, visibility_scope, title, subject_code, grade_band, exam_type_code,
                            verification_status, rights_status, publication_status
                        )
                        VALUES (
                            CAST(:aid AS uuid), CAST(:tid AS uuid), 'TENANT_PRIVATE', 'De Test Backfill Draft',
                            'MATH', 'GRADE_12', 'THPTQG', 'UNCHECKED', 'PENDING_REVIEW', 'DRAFT'
                        )
                        """
                    ),
                    {"aid": str(assess_draft_id), "tid": str(tenant_id)},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_versions (
                            id, tenant_id, assessment_id, version_no, scoring_scheme_id,
                            duration_seconds, structure_snapshot_json, is_immutable
                        )
                        VALUES (
                            CAST(:avid AS uuid), CAST(:tid AS uuid), CAST(:aid AS uuid), 1,
                            CAST(:svid AS uuid), 900, '{"sections": []}'::jsonb, FALSE
                        )
                        """
                    ),
                    {
                        "avid": str(av_draft_id),
                        "tid": str(tenant_id),
                        "aid": str(assess_draft_id),
                        "svid": str(scheme_id),
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_items (
                            id, tenant_id, assessment_version_id, question_version_id,
                            section_code, sequence_order, points
                        )
                        VALUES (
                            CAST(:iid AS uuid), CAST(:tid AS uuid), CAST(:avid AS uuid), CAST(:qvid AS uuid),
                            'PART_I', 1, 0.25
                        )
                        """
                    ),
                    {"iid": str(uuid.uuid4()), "tid": str(tenant_id), "avid": str(av_draft_id), "qvid": str(qv_pub_id)},
                )

                # Seed sample V1 crawler rows inside rolled-back transaction to test --phase pre analytics
                await conn.execute(
                    text(
                        "INSERT INTO categories (id, name, slug, position, path, depth) "
                        "VALUES (9901, 'Toan Crawl', 'toan-crawl-9901', 0, '9901', 0)"
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO crawler_sites (site_id, name, config)
                        VALUES ('vietjack', 'VietJack', '{"base_url": "https://vietjack.com"}'::jsonb)
                        ON CONFLICT (site_id) DO NOTHING
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO legacy_questions (
                            id, root_id, category_id, difficulty, question_type,
                            content, choices, source_type, origin_type, source_url, image_path
                        )
                        VALUES (
                            9901, 9901, 9901, 'RECOGNITION', 'MULTIPLE_CHOICE',
                            'Cau crawl test', '[{"key": "A", "content": "1"}, {"key": "B", "content": "2"}]'::jsonb,
                            'CRAWLER', 'PUBLIC', 'https://www.vietjack.com/de-1', 'https://cdn.example.com/q9901.png'
                        )
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO crawled_questions (
                            id, site_id, external_id, doc_id, source_url, source_title,
                            question_type, content, choices, images, difficulty,
                            source_hash, content_hash, status, issues
                        )
                        VALUES (
                            9901, 'vietjack', 'ext-9901', 'doc-9901', 'https://vietjack.com/doc-9901',
                            'De Crawl', 'MULTIPLE_CHOICE', 'Noi dung crawl',
                            '[{"key": "A", "content": "1"}, {"key": "B", "content": "2"}]'::jsonb,
                            '[{"key": "crawled/vietjack/fig1.png"}]'::jsonb,
                            'RECOGNITION', :sh, :ch, 'READY', '[]'::jsonb
                        )
                        """
                    ),
                    {"sh": "d" * 64, "ch": "e" * 64},
                )

                pre_rep = await run_pre_phase(conn)
                assert pre_rep["phase"] == "pre"
                assert "legacy_questions" in pre_rep["v1_tables"]
                assert {"source_type": "CRAWLER", "count": 1} in pre_rep["breakdowns"]["by_source_type"]
                assert {"domain": "vietjack.com", "count": 1} in pre_rep["breakdowns"]["top_source_domains"]
                assert {
                    "site_id": "vietjack",
                    "status": "READY",
                    "count": 1,
                } in pre_rep["breakdowns"]["crawled_by_site_and_status"]
                assert pre_rep["anomalies"]["external_image_urls"]["count"] == 1
                assert pre_rep["anomalies"]["crawled_unpromoted_ready"]["count"] == 1
                assert pre_rep["anomalies"]["crawled_with_images"]["count"] == 1

                post_rep = await run_post_phase(conn, tenant_id=str(tenant_id), sample_size=100)
                assert post_rep["phase"] == "post"
                assert post_rep["question_readiness"]["published_with_taxonomy"] == 1
                assert post_rep["question_readiness"]["stuck_blockers"]["VERIFICATION_AUTO_VERIFIED"]["count"] == 1
                assert post_rep["question_readiness"]["stuck_blockers"]["RIGHTS_PENDING_REVIEW"]["count"] == 1
                assert post_rep["sampled_integrity"]["assessment_versions_sampled"] == 2
                assert post_rep["sampled_integrity"]["draft_assessments_without_answer_key"] == 1
                assert post_rep["sampled_integrity"]["zero_answer_leak_passed"] is True
                assert post_rep["sampled_integrity"]["answer_key_integrity_passed"] is True
                assert post_rep["passed"] is True

                pha4_rep = await run_pha4_check_phase(conn)
                assert pha4_rep["phase"] == "pha4-check"
                assert "fk_violations" in pha4_rep
                assert "view_violations" in pha4_rep
                assert "trigger_violations" in pha4_rep
                assert "function_violations" in pha4_rep
            finally:
                await trans.rollback()
    finally:
        await engine.dispose()


def test_cli_exit_code_and_json_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    json_out = tmp_path / "post.json"

    async def fake_run_report(**kwargs: object) -> dict[str, object]:
        return {
            "phase": "post",
            "tenant_id": kwargs["tenant_id"],
            "question_readiness": {
                "published_with_taxonomy": 0,
                "published_without_taxonomy": 0,
            },
            "sampled_integrity": {
                "zero_answer_leak_passed": False,
                "answer_key_integrity_passed": True,
            },
            "passed": False,
        }

    monkeypatch.setattr("app.ops.v1_reconcile_report.run_report", fake_run_report)
    rc = main(["--phase", "post", "--json-out", str(json_out)])
    assert rc == 1
    written = json.loads(json_out.read_text(encoding="utf-8"))
    assert written["passed"] is False
