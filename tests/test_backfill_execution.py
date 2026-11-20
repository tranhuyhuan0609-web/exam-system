"""W0.6 / TASK-23 integration tests of the idempotent batched legacy-to-V11.3 backfill runner.

The V1 source tables are built with the exact names and columns of the real V1 schema (cloned from the migrated
`public` tables: `categories`, `knowledge_units`, `legacy_questions`, `question_categories`, `question_target_tags`,
`exam_targets`, `exams`, `exam_questions`, `library_documents`, `knowledge_articles`, `crawled_questions`,
`crawler_sites`, `answer_keys`), so a column the runner reads that V1 does not have fails here and not in production.

What is proved:
1. eight stages in order, batched, and a second pass that inserts nothing (row counts unchanged);
2. what lands is read by V11.3 itself: answer schemas feed `answer_key_for` and the THPTQG grader, a migrated version
   passes the question authoring validator, a paper's `assessment_items` and answer key have the shape `assembly`
   writes;
3. fail-closed by default (nothing published, rights not granted) and explicit, audited flags to go further;
4. the taxonomy / curriculum trees and the links question -> taxonomy / curriculum / figure, content -> preview asset;
5. a school tenant gets TENANT_PRIVATE rows; the CLI works against the real `public` tables with real triggers.
"""

from __future__ import annotations

import asyncio
import json
import os
import unicodedata
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.contracts.enums import QuestionItemType
from app.modules.dedup.public import (
    content_hash as dedup_content_hash,
)
from app.modules.dedup.public import (
    structural_hash as dedup_structural_hash,
)
from app.modules.grading.internal.scoring import GradingItemInput, grade_item
from app.modules.grading.internal.service import answer_key_for, student_response_for
from app.modules.questions.internal.authoring import (
    DifficultyLevel,
    QuestionDraft,
    QuestionOptionDraft,
    validate_question_draft,
)
from app.ops.run_backfill import (
    DEFAULT_SYSTEM_TENANT_ID,
    STAGE_ORDER,
    BackfillOptions,
    compute_nfc_content_hash,
    compute_nfc_structural_hash,
    run_backfill,
)
from app.ops.run_backfill import (
    main as backfill_cli_main,
)

SCHOOL_TENANT = uuid.UUID("5c5c5c5c-0000-4000-8000-000000000001")
ARTICLE_ID = uuid.UUID("a1a1a1a1-0000-4000-8000-000000000010")
FLAGS = BackfillOptions(
    trusted_rights_origins=frozenset({"ALL"}),
    auto_publish_cleared=True,
    trust_legacy_verified=True,
    audit_reason="test: the operator vouches for this archive",
)


def _async_db_url() -> str:
    return os.environ.get(
        "TEST_DATABASE_URL",
        os.environ.get("DATABASE_URL", "postgresql+asyncpg://exam:exam@127.0.0.1:5432/exam_test?ssl=disable"),
    )


# The V1 tables: cloned, with their real columns, from the migrated public schema.
_V1_TABLES: tuple[str, ...] = (
    "categories",
    "knowledge_units",
    "legacy_questions",
    "question_categories",
    "question_target_tags",
    "exam_targets",
    "exams",
    "exam_questions",
    "library_documents",
    "knowledge_articles",
    "crawled_questions",
    "crawler_sites",
    "answer_keys",
)

# The V11.3 targets are cloned from the migrated public tables too (columns, defaults, CHECK, UNIQUE and indexes), so
# this test cannot drift from the schema the migrations build. Triggers are not cloned: the runner states what the
# triggers do (freezing a published version) itself, and one test runs against `public` with the real triggers.
_TARGET_CLONE_TABLES: tuple[str, ...] = (
    "assets",
    "sources",
    "source_documents",
    "document_versions",
    "taxonomy_nodes",
    "taxonomy_node_versions",
    "taxonomy_aliases",
    "taxonomy_mappings",
    "curriculum_versions",
    "curriculum_nodes",
    "content_items",
    "content_versions",
    "content_blocks",
    "content_assets",
    "questions",
    "question_versions",
    "question_options",
    "question_version_answers",
    "question_assets",
    "question_candidates",
    "duplicate_clusters",
    "duplicate_members",
    "scoring_scheme_versions",
    "assessments",
    "assessment_versions",
    "assessment_items",
    "assessment_answer_keys",
)


async def _create_isolated_schema(conn: AsyncConnection, schema_name: str) -> None:
    await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
    await conn.execute(text(f"CREATE SCHEMA {schema_name}"))
    await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
    for table in (*_V1_TABLES, *_TARGET_CLONE_TABLES):
        await conn.execute(text(f"CREATE TABLE {schema_name}.{table} (LIKE public.{table} INCLUDING ALL)"))


async def _count_target_tables(conn: AsyncConnection, schema_name: str) -> dict[str, int]:
    await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
    counts: dict[str, int] = {}
    for t in _TARGET_CLONE_TABLES:
        counts[t] = int((await conn.execute(text(f"SELECT COUNT(*) FROM {t}"))).scalar_one())
    return counts


def _j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _options(correct: str, keys: str = "ABCD", texts: tuple[str, ...] = ("y = 0", "y = 4", "y = 2", "y = -4")) -> str:
    return _j([{"id": k, "content": t, "is_correct": k == correct} for k, t in zip(keys, texts, strict=True)])


def _statements(truth: tuple[bool, bool, bool, bool]) -> str:
    return _j([{"id": k, "content": f"Mệnh đề {k}", "is_correct": v} for k, v in zip("abcd", truth, strict=True)])


async def _seed_v1(conn: AsyncConnection) -> None:
    """A small V1 database in the real V1 columns (the schema is whatever `search_path` says)."""
    await conn.execute(
        text("INSERT INTO crawler_sites (site_id, name, config) VALUES ('vted', 'VTED Bank', '{\"rate_limit\": 2}')")
    )
    await conn.execute(
        text(
            """
            INSERT INTO categories (id, parent_id, name, position, path, depth) VALUES
                (1, NULL, 'Toán THPT', 0, '1', 0),
                (2, 1, 'Giải tích 12', 0, '1/2', 1),
                (3, 2, 'Cực trị hàm số', 0, '1/2/3', 2),
                (4, 2, 'Cực trị hàm số', 1, '1/2/4', 2)
            """
        )
    )
    # the chapter sorts after its lesson and topic: a parent that is read after its child
    await conn.execute(
        text(
            """
            INSERT INTO knowledge_units (id, parent_id, category_id, subject, grade, unit_type, code, name, sort_order)
            VALUES
                (100, NULL, NULL, 'Toán', 12, 'CHAPTER', 'C1_HAM_SO', 'Chương I: Ứng dụng đạo hàm', 5),
                (101, 100, NULL, 'Toán', 12, 'LESSON', 'B1_DON_DIEU', 'Tính đơn điệu và cực trị', 2),
                (102, 101, 3, 'Toán', 12, 'TOPIC', 'D1_THAM_SO_M', 'Tìm tham số m để hàm đồng biến', 3),
                (103, 102, NULL, 'Toán', 12, 'LEGACY_META', 'META_ONLY', 'Metadata bỏ qua', 4)
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO exam_targets (id, code, group_category, name) VALUES
                (1, 'THPTQG', 'EXAM', 'Thi tốt nghiệp THPT'), (2, 'HSG', 'EXAM', 'Học sinh giỏi')
            """
        )
    )
    nfd_stem = unicodedata.normalize("NFD", "Tìm giá trị cực đại của hàm số y = x^3 - 3x + 2")
    questions = [
        # id, type, difficulty, content, choices, accepted, explanation, image, origin, audit, verified, source,
        # source_type, source_url, ku, category, target_tags
        (
            1,
            "MULTIPLE_CHOICE",
            "HSG",
            nfd_stem,
            _options("B"),
            "[]",
            "Tính y' = 3x^2 - 3 = 0",
            "questions/img/q1.png",
            "AUTHORED",
            "VERIFIED_CONSENSUS",
            True,
            "AUTHOR",
            "MANUAL",
            "https://example.edu/q1",
            102,
            3,
            ["SGK_KNTT"],
        ),
        (
            2,
            "MULTIPLE_CHOICE",
            "UNDERSTANDING",
            "Giá trị nhỏ nhất của x^2 + 1 là bao nhiêu?",
            _options("C"),
            "[]",
            "x^2 >= 0",
            None,
            "PUBLIC",
            "PENDING",
            True,
            "PDF_ANSWER_KEY",
            "CRAWLER",
            "https://vietjack.com/q2",
            101,
            2,
            None,
        ),
        (
            3,
            "TRUE_FALSE",
            "APPLICATION",
            "Xét tính đúng sai cho hàm bậc ba y = x^3 - 3x",
            _statements((True, False, True, False)),
            "[]",
            "y' = 3x^2 - 3",
            None,
            "AUTHORED",
            "VERIFIED_CONSENSUS",
            True,
            "AUTHOR",
            "MANUAL",
            None,
            102,
            3,
            ["THPTQG"],
        ),
        (
            4,
            "SHORT_ANSWER",
            "RECOGNITION",
            "Số nghiệm của phương trình 2x - 6 = 0 là:",
            "[]",
            '["3"]',
            "2x = 6 => x = 3",
            None,
            "AUTHORED",
            "VERIFIED_CONSENSUS",
            True,
            "AUTHOR",
            "MANUAL",
            None,
            101,
            2,
            None,
        ),
        (
            5,
            "ESSAY",
            "ADVANCED_APPLICATION",
            "Chứng minh phương trình có nghiệm duy nhất.",
            "[]",
            "[]",
            "Dùng định lý giá trị trung gian và tính đơn điệu.",
            None,
            "AUTHORED",
            "VERIFIED_CONSENSUS",
            True,
            "AUTHOR",
            "MANUAL",
            None,
            102,
            3,
            None,
        ),
        (
            6,
            "MULTIPLE_CHOICE",
            "RECOGNITION",
            "",
            _options("A"),
            "[]",
            None,
            None,
            "AUTHORED",
            None,
            True,
            None,
            None,
            None,
            101,
            2,
            None,
        ),
        (
            7,
            "TRUE_FALSE",
            "RECOGNITION",
            "Chỉ có hai mệnh đề",
            _j([{"id": "a", "content": "x", "is_correct": True}, {"id": "b", "content": "y", "is_correct": False}]),
            "[]",
            None,
            None,
            "AUTHORED",
            None,
            True,
            None,
            None,
            None,
            101,
            2,
            None,
        ),
        (
            8,
            "MULTIPLE_CHOICE",
            "RECOGNITION",
            "Câu không có đáp án đúng",
            _options("Z"),
            "[]",
            None,
            None,
            "AUTHORED",
            None,
            True,
            None,
            None,
            None,
            101,
            2,
            None,
        ),
        (
            9,
            "SHORT_ANSWER",
            "RECOGNITION",
            "Đáp án không phải số",
            "[]",
            '["abc"]',
            None,
            None,
            "AUTHORED",
            None,
            True,
            None,
            None,
            None,
            101,
            2,
            None,
        ),
        (
            10,
            "SHORT_ANSWER",
            "RECOGNITION",
            "Đáp án dài hơn 4 ký tự",
            "[]",
            '["12345"]',
            None,
            None,
            "AUTHORED",
            "VERIFIED_CONSENSUS",
            True,
            "AUTHOR",
            "MANUAL",
            None,
            101,
            2,
            None,
        ),
    ]
    for q in questions:
        await conn.execute(
            text(
                """
                INSERT INTO legacy_questions
                    (id, root_id, category_id, knowledge_unit_id, difficulty, question_type, content, choices,
                     accepted_answers, explanation, image_path, origin_type, audit_status, is_verified,
                     answer_source, source_type, source_url, access_tier, target_tags)
                VALUES (:id, 1, :cat, :ku, :diff, :qtype, :content, CAST(:choices AS jsonb), CAST(:acc AS jsonb),
                        :expl, :img, :origin, :audit, :verified, :asrc, :stype, :surl, 'FREE', :tags)
                """
            ),
            {
                "id": q[0], "qtype": q[1], "diff": q[2], "content": q[3], "choices": q[4], "acc": q[5], "expl": q[6],
                "img": q[7], "origin": q[8], "audit": q[9] or "PENDING", "verified": q[10], "asrc": q[11],
                "stype": q[12] or "MANUAL",
                "surl": q[13], "ku": q[14], "cat": q[15], "tags": q[16] or [],
            },
        )  # fmt: skip
    await conn.execute(text("INSERT INTO question_categories (question_id, category_id) VALUES (2, 3)"))
    await conn.execute(text("INSERT INTO question_target_tags (question_id, target_id) VALUES (1, 1), (1, 2), (3, 1)"))
    await conn.execute(
        text(
            """
            INSERT INTO exams (id, root_id, category_id, title, exam_mode, duration_seconds, origin_type, is_published)
            VALUES
                (1, 1, 3, 'Đề kiểm tra Toán 12', 'PRACTICE', 5400, 'ORIGINAL', TRUE),
                (2, 1, 2, 'Đề có câu chưa đạt', 'PRACTICE', 3600, 'ORIGINAL', TRUE),
                (3, 1, 2, '   ', 'PRACTICE', 3600, 'ORIGINAL', TRUE),
                (4, 1, 3, 'Đề chưa có câu hỏi', 'PRACTICE', 3600, 'ORIGINAL', TRUE),
                (5, 1, 2, 'Đề lệch bảng đáp án V1', 'PRACTICE', 3600, 'ORIGINAL', TRUE)
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO exam_questions (exam_id, question_id, position) VALUES
                (1, 4, 1), (1, 1, 2), (1, 3, 3),
                (2, 1, 1), (2, 10, 2),
                (5, 1, 1)
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO answer_keys (category_id, code, answers) VALUES
                (3, '101', '{"1": "B"}'::jsonb),
                (2, '102', '{"1": "A"}'::jsonb)
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO library_documents
                (id, title, kind, status, folder_path, category_id, source, source_file_id, storage_key,
                 preview_storage_key, mime, size, content_markdown, access_tier)
            VALUES
                (1, 'Chuyên đề Hàm số 12', 'TOPIC', 'PUBLISHED', '[]'::jsonb, 3, 'drive:math-folder', 'gdrive-001',
                 'uploads/lib/ham-so-12.pdf', 'previews/lib/ham-so-12.pdf', 'application/pdf', 2048,
                 '# Tóm tắt cực trị hàm số', 'PRO'),
                (2, 'Tài liệu lỗi thiếu file', 'PAPER', 'PENDING_REVIEW', '[]'::jsonb, NULL, 'manual', NULL, '', NULL,
                 'application/pdf', 0, 'Không có tệp', 'FREE')
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO knowledge_articles
                (id, title, knowledge_unit_id, category_id, summary_formulas_md, method_guide_md, notes_and_tips_md)
            VALUES (CAST(:id AS uuid), 'Đạo hàm cơ bản', 102, 3, '(x^n)'' = n x^{n-1}', 'Bước 1: tính giới hạn',
                    'Chú ý tập xác định')
            """
        ),
        {"id": str(ARTICLE_ID)},
    )
    await conn.execute(
        text(
            """
            INSERT INTO crawled_questions
                (id, site_id, external_id, doc_id, source_url, source_title, question_type, content, choices, images,
                 difficulty, source_hash, content_hash, status, issues, duplicate_of)
            VALUES
                (1, 'vted', 'ext-1', 'doc-1', 'https://vted.vn/1', 'Bài 1', 'MULTIPLE_CHOICE',
                 'Tìm cực đại của hàm số y = x^3 - 3x + 2', CAST(:ch AS jsonb), '[{"key": "crawl/img1.png"}]'::jsonb,
                 'UNDERSTANDING', 'sh1', 'ch1', 'DUPLICATE', '[]'::jsonb, 1),
                (2, 'vted', 'ext-2', 'doc-1', 'https://vted.vn/2', 'Bài 2', 'MULTIPLE_CHOICE',
                 'Một câu hỏi đã duyệt', '[]'::jsonb, '[]'::jsonb, 'UNDERSTANDING', 'sh2', 'ch2', 'READY',
                 '[]'::jsonb, NULL)
            """
        ),
        {"ch": _options("A")},
    )


def _backfill(schema_name: str, options: BackfillOptions | None, tenant_id: uuid.UUID = DEFAULT_SYSTEM_TENANT_ID):
    """Seed V1, run the runner twice; returns (run 1, run 2, row counts after 1, after 2, a reader of the schema)."""

    async def _run():
        engine = create_async_engine(_async_db_url(), echo=False)
        try:
            async with engine.begin() as conn:
                await _create_isolated_schema(conn, schema_name)
                await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
                await _seed_v1(conn)
                first = await run_backfill(conn, tenant_id=tenant_id, batch_size=2, options=options)
                counts1 = await _count_target_tables(conn, schema_name)
                second = await run_backfill(conn, tenant_id=tenant_id, batch_size=2, options=options)
                counts2 = await _count_target_tables(conn, schema_name)
                await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
                rows = await _read_everything(conn)
                await conn.execute(text(f"DROP SCHEMA {schema_name} CASCADE"))
                return first, second, counts1, counts2, rows
        finally:
            await engine.dispose()

    return asyncio.run(_run())


async def _read_everything(conn: AsyncConnection) -> dict[str, list[dict]]:
    """Everything the assertions look at, read before the schema is dropped."""
    queries = {
        "taxonomy": "SELECT n.code, CAST(n.code_path AS text) AS path, n.node_type, n.visibility_scope, "
        "p.code AS parent FROM taxonomy_nodes n LEFT JOIN taxonomy_nodes p ON p.id = n.parent_id ORDER BY n.code",
        "curriculum": "SELECT n.code, n.node_level, p.code AS parent FROM curriculum_nodes n "
        "LEFT JOIN curriculum_nodes p ON p.id = n.parent_id ORDER BY n.code",
        "mappings": "SELECT cn.code AS curriculum, tn.code AS taxonomy FROM taxonomy_mappings m "
        "JOIN curriculum_nodes cn ON cn.id = m.curriculum_node_id JOIN taxonomy_nodes tn ON tn.id = m.taxonomy_node_id "
        "ORDER BY 1, 2",
        "questions": "SELECT q.stable_code, q.item_type, q.visibility_scope, q.difficulty_level, "
        "q.exam_framework_tags, "
        "q.verification_status, q.rights_status, q.publication_status, q.current_version_id = v.id AS current_ok, "
        "tn.code AS taxonomy, cn.code AS curriculum, v.stem_json, v.options_json, v.is_immutable, a.answer_schema, "
        "a.rationale_json, a.is_immutable AS answer_immutable, "
        "(SELECT count(*) FROM question_assets qa WHERE qa.question_version_id = v.id) AS asset_links, "
        "(SELECT jsonb_agg(jsonb_build_object('key', o.option_key, 'content', o.content_json, 'seq', "
        "   o.sequence_order) ORDER BY o.sequence_order) FROM question_options o WHERE o.question_version_id = v.id) "
        "AS option_rows "
        "FROM questions q JOIN question_versions v ON v.question_id = q.id AND v.version_no = 1 "
        "JOIN question_version_answers a ON a.question_version_id = v.id "
        "LEFT JOIN taxonomy_nodes tn ON tn.id = q.primary_taxonomy_node_id "
        "LEFT JOIN curriculum_nodes cn ON cn.id = q.curriculum_node_id ORDER BY q.stable_code",
        "assets": "SELECT id, object_key, asset_role FROM assets ORDER BY object_key",
        "content": "SELECT c.slug, c.content_type, c.verification_status, c.rights_status, c.publication_status, "
        "tn.code AS taxonomy, cn.code AS curriculum, v.status, v.is_immutable, v.blocks_json, "
        "v.branded_asset_id, v.preview_asset_id, "
        "(SELECT count(*) FROM content_assets ca WHERE ca.content_version_id = v.id) AS asset_links, "
        "(SELECT count(*) FROM content_blocks cb WHERE cb.content_version_id = v.id) AS block_rows, "
        "c.current_version_id = v.id AS current_ok "
        "FROM content_items c JOIN content_versions v ON v.content_item_id = c.id AND v.version_no = 1 "
        "LEFT JOIN taxonomy_nodes tn ON tn.id = c.primary_taxonomy_node_id "
        "LEFT JOIN curriculum_nodes cn ON cn.id = c.curriculum_node_id ORDER BY c.slug",
        "assessments": "SELECT a.id, a.title, a.subject_code, a.grade_band, a.visibility_scope, a.rights_status, "
        "a.verification_status, a.publication_status, a.current_version_id, v.id AS version_id, v.is_immutable, "
        "v.published_at IS NOT NULL AS has_published_at, v.total_points, v.structure_snapshot_json, "
        "(SELECT answer_key_payload_json FROM assessment_answer_keys k WHERE k.assessment_version_id = v.id) AS key "
        "FROM assessments a JOIN assessment_versions v ON v.assessment_id = a.id ORDER BY a.title",
        "items": "SELECT a.title, i.section_code, i.sequence_order, i.points, q.stable_code, "
        "i.question_version_id = v.id AS version_ok FROM assessment_items i "
        "JOIN assessment_versions av ON av.id = i.assessment_version_id "
        "JOIN assessments a ON a.id = av.assessment_id "
        "JOIN question_versions v ON v.id = i.question_version_id JOIN questions q ON q.id = v.question_id "
        "ORDER BY a.title, i.sequence_order",
    }
    out: dict[str, list[dict]] = {}
    for name, sql in queries.items():
        out[name] = [dict(r) for r in (await conn.execute(text(sql))).mappings().all()]
    return out


def _by(rows: list[dict], key: str) -> dict:
    return {r[key]: r for r in rows}


def _grade(item_type: str, schema: dict, payload: dict, points: str = "1") -> Decimal:
    """Grade one answer with the real V11.3 grader, from the stored answer schema (what C07 does)."""
    answer_key = answer_key_for(item_type, schema, None)
    return grade_item(
        GradingItemInput(
            item_id="x",
            item_type=QuestionItemType(item_type),
            max_points=Decimal(points),
            answer_key=answer_key,
            student_response=student_response_for(item_type, payload),
        )
    ).earned_points


def test_nfc_content_and_structural_hash_parity_with_dedup_module() -> None:
    nfd_stem = unicodedata.normalize("NFD", "Tính đồng biến của hàm số bậc 3 với tham số m = 25")
    nfc_stem = unicodedata.normalize("NFC", nfd_stem)
    opts_a = ["m > 2", "m < 1"]
    opts_b = ["m < 1", "m > 2"]

    assert compute_nfc_content_hash(nfd_stem, opts_a) == compute_nfc_content_hash(nfc_stem, opts_b)
    assert compute_nfc_content_hash(nfd_stem, opts_a) == dedup_content_hash(nfc_stem, opts_b)

    chem_1 = "Cho 25 gam dung dịch H2SO4 tác dụng với Fe"
    chem_2 = "Cho 40 gam dung dịch H₂SO₄ tác dụng với Fe"
    chem_diff = "Cho 40 gam dung dịch H2O tác dụng với Fe"

    assert compute_nfc_structural_hash(chem_1, []) == compute_nfc_structural_hash(chem_2, [])
    assert compute_nfc_structural_hash(chem_1, []) == dedup_structural_hash(chem_1, [])
    assert compute_nfc_structural_hash(chem_1, []) != compute_nfc_structural_hash(chem_diff, [])


def test_v1_rows_land_in_the_v113_shape_and_the_second_pass_inserts_nothing() -> None:
    first, second, counts1, counts2, rows = _backfill(f"backfill_e2e_{uuid.uuid4().hex[:10]}", None)

    assert [s.stage for s in first.stages] == list(STAGE_ORDER)
    assert first.all_balanced and first.total_inserted_rows > 0
    assert all(s.executed for s in first.stages)
    assert second.total_inserted_rows == 0 and second.is_second_pass_zero_inserts and second.all_balanced
    assert counts1 == counts2, "a second pass changes no row count"
    stage = first.stage_map()
    assert stage["questions"].skipped_reasons == {
        "6": "EMPTY_STEM",
        "7": "INVALID_OPTIONS:2_STATEMENTS",
        "8": "NO_VALID_ANSWER_KEY:0_CORRECT_OPTIONS",
        "9": "NO_VALID_ANSWER_KEY:NO_NUMERIC_ACCEPTED_ANSWER",
    }
    assert stage["sources"].skipped_reasons == {"libdoc:2": "MISSING_STORAGE_KEY"}
    assert stage["assessments"].skipped_reasons == {"3": "EMPTY_EXAM_TITLE"}
    assert stage["curriculum"].skipped_reasons == {"ku:103": "UNSUPPORTED_NODE_LEVEL:LEGACY_META"}

    questions = _by(rows["questions"], "stable_code")
    assert sorted(questions) == ["LEG-1", "LEG-10", "LEG-2", "LEG-3", "LEG-4", "LEG-5"]

    # --- answer schemas: exactly what answer_key_for reads --------------------------------------------------------
    assert questions["LEG-1"]["answer_schema"] == {"correct_option": "B"}
    assert questions["LEG-2"]["answer_schema"] == {"correct_option": "C"}
    assert questions["LEG-3"]["answer_schema"] == {"statements": {"a": True, "b": False, "c": True, "d": False}}
    assert questions["LEG-4"]["answer_schema"] == {"value": "3"}
    assert questions["LEG-10"]["answer_schema"] == {"value": "12345"}
    assert questions["LEG-5"]["answer_schema"]["rubric"].startswith("Dùng định lý")
    assert questions["LEG-5"]["answer_schema"]["max_points"] == 1.0
    assert answer_key_for("ESSAY", questions["LEG-5"]["answer_schema"], None) is None
    # graded by the real grader from the stored schema: the printed key scores, a wrong answer does not
    assert _grade("SINGLE_CHOICE", questions["LEG-1"]["answer_schema"], {"selected_key": "B"}) == Decimal("1.00")
    assert _grade("SINGLE_CHOICE", questions["LEG-1"]["answer_schema"], {"selected_key": "A"}) == Decimal("0.00")
    tf_right = {"sub_answers": {"a": True, "b": False, "c": True, "d": False}}
    assert _grade("CLUSTER_TRUE_FALSE", questions["LEG-3"]["answer_schema"], tf_right) == Decimal("1.00")
    assert _grade("SHORT_NUMERIC", questions["LEG-4"]["answer_schema"], {"text_value": "3"}) == Decimal("1.00")
    assert _grade("SHORT_NUMERIC", questions["LEG-4"]["answer_schema"], {"text_value": "4"}) == Decimal("0.00")

    # --- the V11.3 authoring validator accepts what was migrated (apart from the one too-long number) -----------
    for code, q in questions.items():
        draft = QuestionDraft(
            item_type=QuestionItemType(q["item_type"]),
            difficulty_level=DifficultyLevel(q["difficulty_level"]),
            stem_text=q["stem_json"]["text"],
            options=tuple(QuestionOptionDraft(o["key"], o["text"]) for o in q["options_json"]),
            answer_schema=q["answer_schema"],
        )
        if code == "LEG-10":
            with pytest.raises(Exception, match="TOO_LONG|exceeds"):
                validate_question_draft(draft)
        else:
            validate_question_draft(draft)

    # --- stem / options shape readable by every reader ------------------------------------------------------------
    q1 = questions["LEG-1"]
    assert (
        q1["stem_json"]["text"]
        == q1["stem_json"]["markdown"]
        == unicodedata.normalize("NFC", "Tìm giá trị cực đại của hàm số y = x^3 - 3x + 2")
    )
    assert q1["stem_json"]["legacy_id"] == 1
    assert q1["stem_json"]["source_url"] == "https://example.edu/q1" and q1["stem_json"]["source_type"] == "MANUAL"
    assert [o["key"] for o in q1["options_json"]] == ["A", "B", "C", "D"]
    assert q1["options_json"][1] == {"key": "B", "text": "y = 4", "markdown": "y = 4"}
    assert [(o["key"], o["content"], o["seq"]) for o in q1["option_rows"]][0] == (
        "A", {"text": "y = 0", "markdown": "y = 0"}, 1
    )  # fmt: skip
    assert [o["key"] for o in questions["LEG-3"]["options_json"]] == ["a", "b", "c", "d"]
    assert questions["LEG-4"]["options_json"] == [] and questions["LEG-4"]["option_rows"] is None
    assert "correct" not in json.dumps(q1["options_json"]) and "is_correct" not in json.dumps(q1["option_rows"])

    # --- the figure: an asset, linked to the version and shown through stem_json.media ---------------------------
    assets = _by(rows["assets"], "object_key")
    figure = assets["questions/img/q1.png"]
    assert figure["asset_role"] == "FIGURE_CROP"
    assert q1["stem_json"]["media"] == [{"type": "image", "asset_id": str(figure["id"]), "alt": "Hình 1"}]
    assert q1["asset_links"] == 1 and questions["LEG-2"]["asset_links"] == 0
    assert "media" not in questions["LEG-2"]["stem_json"]

    # --- taxonomy / curriculum links and tags -----------------------------------------------------------------------
    assert q1["taxonomy"] == "LEG-CAT-3" and q1["curriculum"] == "D1_THAM_SO_M"
    assert questions["LEG-2"]["taxonomy"] == "LEG-CAT-3", "the deeper of its category (2) and question_categories (3)"
    assert questions["LEG-2"]["curriculum"] == "B1_DON_DIEU"
    assert set(q1["exam_framework_tags"]) == {"SGK_KNTT", "THPTQG", "HSG"}
    assert questions["LEG-3"]["exam_framework_tags"] == ["THPTQG"]
    assert questions["LEG-2"]["exam_framework_tags"] == ["SGK_KNTT"]

    # --- five axes: fail-closed by default (rights only for AUTHORED, nothing published, nothing frozen) ----------
    assert (q1["verification_status"], q1["rights_status"], q1["publication_status"]) == ("VERIFIED", "OWNED", "DRAFT")
    assert (questions["LEG-2"]["verification_status"], questions["LEG-2"]["rights_status"]) == (
        "AUTO_VERIFIED", "PENDING_REVIEW"
    )  # fmt: skip
    assert all(q["publication_status"] == "DRAFT" and not q["is_immutable"] for q in questions.values())
    assert all(q["current_ok"] for q in questions.values())
    assert q1["visibility_scope"] == "SYSTEM_PUBLIC"
    assert "HSG" in q1["exam_framework_tags"] and q1["difficulty_level"] == "VDC"

    # --- taxonomy tree: parents, unique ltree labels under the subject, roots ---------------------------------------
    taxonomy = _by(rows["taxonomy"], "code")
    assert taxonomy["LEG-CAT-1"]["path"] == "MATH.LEGACY.Toan_THPT" and taxonomy["LEG-CAT-1"]["node_type"] == "DOMAIN"
    assert taxonomy["LEG-CAT-1"]["parent"] is None
    assert taxonomy["LEG-CAT-2"]["parent"] == "LEG-CAT-1" and taxonomy["LEG-CAT-2"]["node_type"] == "TOPIC"
    assert taxonomy["LEG-CAT-3"]["parent"] == taxonomy["LEG-CAT-4"]["parent"] == "LEG-CAT-2"
    assert taxonomy["LEG-CAT-3"]["path"] == "MATH.LEGACY.Toan_THPT.Giai_tich_12.Cuc_tri_ham_so"
    assert taxonomy["LEG-CAT-4"]["path"] == "MATH.LEGACY.Toan_THPT.Giai_tich_12.Cuc_tri_ham_so_4", "labels stay unique"
    assert taxonomy["D1_THAM_SO_M"]["path"] == "MATH.G12.D1_THAM_SO_M" and taxonomy["D1_THAM_SO_M"]["parent"] is None
    assert len({t["path"] for t in taxonomy.values()}) == len(taxonomy)
    assert {t["visibility_scope"] for t in taxonomy.values()} == {"SYSTEM_PUBLIC"}

    # --- curriculum tree and its mapping to the taxonomy ----------------------------------------------------------
    curriculum = _by(rows["curriculum"], "code")
    assert sorted(curriculum) == ["B1_DON_DIEU", "C1_HAM_SO", "D1_THAM_SO_M"]
    assert curriculum["C1_HAM_SO"]["parent"] is None, (
        "the chapter is read after its lesson and still becomes the parent"
    )
    assert curriculum["B1_DON_DIEU"]["parent"] == "C1_HAM_SO" and curriculum["D1_THAM_SO_M"]["parent"] == "B1_DON_DIEU"
    assert curriculum["D1_THAM_SO_M"]["node_level"] == "SECTION"
    assert rows["mappings"] == [
        {"curriculum": "D1_THAM_SO_M", "taxonomy": "D1_THAM_SO_M"},
        {"curriculum": "D1_THAM_SO_M", "taxonomy": "LEG-CAT-3"},
    ]

    # --- content: blocks in the Block Studio shape, taxonomy, and the PDF that /content/{id}/preview.pdf serves -----
    content = _by(rows["content"], "slug")
    doc = next(c for slug, c in content.items() if slug.startswith("leg-doc-1-"))
    assert (doc["content_type"], doc["publication_status"], doc["status"], doc["is_immutable"]) == (
        "DOCUMENT", "DRAFT", "DRAFT", False
    )  # fmt: skip
    assert doc["blocks_json"][0]["block_order"] == 1 and doc["blocks_json"][0]["block_type"] == "THEORY_SUMMARY"
    assert doc["blocks_json"][0]["payload_json"]["markdown"] == "# Tóm tắt cực trị hàm số"
    assert doc["taxonomy"] == "LEG-CAT-3"
    assert doc["branded_asset_id"] == assets["uploads/lib/ham-so-12.pdf"]["id"]
    assert doc["preview_asset_id"] == assets["previews/lib/ham-so-12.pdf"]["id"]
    assert assets["previews/lib/ham-so-12.pdf"]["asset_role"] == "PREVIEW_PDF"
    assert doc["asset_links"] == 2 and doc["current_ok"]
    article = next(c for slug, c in content.items() if slug.startswith("leg-art-"))
    assert article["taxonomy"] == "LEG-CAT-3" and article["curriculum"] == "D1_THAM_SO_M"
    assert [b["block_type"] for b in article["blocks_json"]] == ["FORMULA_BOX", "METHOD_STEPS", "TIP_WARNING"]
    assert all(
        c["rights_status"] == "PENDING_REVIEW" and c["verification_status"] == "UNCHECKED" for c in content.values()
    )
    assert all(c["block_rows"] == 0 for c in content.values()), "blocks become rows only when a version is published"

    # --- papers: items, sections, THPTQG points, subject / grade from V1, drafts hold no key ------------------------
    assessments = _by(rows["assessments"], "title")
    exam1 = assessments["Đề kiểm tra Toán 12"]
    assert (exam1["subject_code"], exam1["grade_band"]) == ("MATH", "GRADE_12")
    assert exam1["publication_status"] == "DRAFT" and exam1["is_immutable"] is False and exam1["key"] is None
    assert exam1["has_published_at"] is False and exam1["current_version_id"] is None
    items1 = [i for i in rows["items"] if i["title"] == "Đề kiểm tra Toán 12"]
    assert [(i["sequence_order"], i["section_code"], i["stable_code"], i["points"]) for i in items1] == [
        (1, "PART_I_MCQ", "LEG-1", Decimal("0.25")),
        (2, "PART_II_TF4", "LEG-3", Decimal("1.00")),
        (3, "PART_III_SHORT", "LEG-4", Decimal("0.50")),
    ]
    assert all(i["version_ok"] for i in items1) and exam1["total_points"] == Decimal("1.75")
    snapshot = exam1["structure_snapshot_json"]
    assert snapshot["framework_code"] == "THPTQG_2025" and snapshot["subject_code"] == "MATH"
    assert [i["sequence_order"] for i in snapshot["items"]] == [1, 2, 3] and "answer" not in json.dumps(snapshot)
    assert assessments["Đề chưa có câu hỏi"]["total_points"] == Decimal("0.00")
    assert not [i for i in rows["items"] if i["title"] == "Đề chưa có câu hỏi"]
    assert "   " not in assessments and len(assessments) == 4


def test_explicit_flags_publish_only_what_the_v113_gates_accept() -> None:
    first, second, counts1, counts2, rows = _backfill(f"backfill_pub_{uuid.uuid4().hex[:10]}", FLAGS)

    assert first.all_balanced and second.total_inserted_rows == 0 and counts1 == counts2
    questions = _by(rows["questions"], "stable_code")
    # AUTHORED + VERIFIED_CONSENSUS (OWNED) and, with the operator's flags, the PENDING / is_verified one
    # (VERIFIED by --trust-legacy-verified, ALLOWED_DERIVATIVE by --trusted-rights-origin ALL)
    for code in ("LEG-1", "LEG-2", "LEG-3", "LEG-4", "LEG-5"):
        q = questions[code]
        assert (q["verification_status"], q["publication_status"]) == ("VERIFIED", "PUBLISHED"), code
        assert q["is_immutable"] and q["answer_immutable"], f"{code}: a published version and its answer are frozen"
        assert q["current_ok"]
    assert questions["LEG-1"]["rights_status"] == "OWNED"
    assert questions["LEG-2"]["rights_status"] == "ALLOWED_DERIVATIVE"
    # the answer the V11.3 publish validator would refuse stays a DRAFT, and says why
    blocked = questions["LEG-10"]
    assert blocked["publication_status"] == "DRAFT" and not blocked["is_immutable"]
    assert blocked["rationale_json"]["backfill"]["publish_blocked"] == "NUMERIC_ANSWER_TOO_LONG"
    assert blocked["rationale_json"]["backfill"]["operator_flags"]["audit_reason"] == FLAGS.audit_reason

    # a paper is published only when every one of its questions is: exam 1 is, exam 2 has the blocked question,
    # exam 5 has a V1 answer key (category 2) that disagrees with the question's own key
    assessments = _by(rows["assessments"], "title")
    exam1 = assessments["Đề kiểm tra Toán 12"]
    assert (exam1["publication_status"], exam1["verification_status"], exam1["is_immutable"]) == (
        "PUBLISHED", "VERIFIED", True
    )  # fmt: skip
    assert exam1["current_version_id"] == exam1["version_id"] and exam1["has_published_at"]
    for title in ("Đề có câu chưa đạt", "Đề lệch bảng đáp án V1", "Đề chưa có câu hỏi"):
        assert assessments[title]["publication_status"] == "DRAFT" and assessments[title]["key"] is None, title
        assert assessments[title]["is_immutable"] is False

    # the key is the self-contained payload `assembly.publish_assessment` writes, and grades with the real grader
    key = exam1["key"]
    assert set(key) == {"assessment_version_id", "scoring_scheme_id", "total_points", "items"}
    assert key["assessment_version_id"] == str(exam1["version_id"]) and key["total_points"] == "1.75"
    by_stable = {r["stable_code"]: r for r in rows["questions"]}
    items = {i["stable_code"]: i for i in rows["items"] if i["title"] == "Đề kiểm tra Toán 12"}
    assert len(key["items"]) == 3
    entry_of = {}
    for qv_id, entry in key["items"].items():
        assert set(entry) == {
            "item_type", "section_code", "sequence_order", "points", "numeric_parse_policy", "answer_source",
            "answer_schema",
        }  # fmt: skip
        assert entry["answer_source"] == "SNAPSHOT"
        entry_of[entry["sequence_order"]] = (qv_id, entry)
    assert entry_of[1][1]["answer_schema"] == by_stable["LEG-1"]["answer_schema"] == {"correct_option": "B"}
    assert entry_of[3][1]["answer_schema"] == {"value": "3"} and entry_of[3][1]["points"] == "0.50"
    assert Decimal(items["LEG-1"]["points"]) == Decimal(entry_of[1][1]["points"])
    earned = _grade("SINGLE_CHOICE", entry_of[1][1]["answer_schema"], {"selected_key": "B"}, entry_of[1][1]["points"])
    assert earned == Decimal("0.25")
    assert _grade("SHORT_NUMERIC", entry_of[3][1]["answer_schema"], {"text_value": "3"}, "0.50") == Decimal("0.50")

    # content with a verified, rights-cleared row publishes with its blocks written as rows
    content = _by(rows["content"], "slug")
    published = [c for c in content.values() if c["publication_status"] == "PUBLISHED"]
    assert len(published) == 2
    for c in published:
        assert c["status"] == "PUBLISHED" and c["is_immutable"] and c["block_rows"] == len(c["blocks_json"])
        assert (c["verification_status"], c["rights_status"]) == ("VERIFIED", "ALLOWED_DERIVATIVE")


def test_a_school_tenant_receives_tenant_private_rows() -> None:
    _first, second, _c1, _c2, rows = _backfill(f"backfill_ten_{uuid.uuid4().hex[:10]}", None, SCHOOL_TENANT)

    assert second.total_inserted_rows == 0
    assert {q["visibility_scope"] for q in rows["questions"]} == {"TENANT_PRIVATE"}
    assert {t["visibility_scope"] for t in rows["taxonomy"]} == {"TENANT_PRIVATE"}
    assert {a["visibility_scope"] for a in rows["assessments"]} == {"TENANT_PRIVATE"}


def test_scoped_subject_grade_filter_and_reconciliation() -> None:
    schema_name = f"backfill_scope_{uuid.uuid4().hex[:10]}"

    async def _run() -> None:
        engine = create_async_engine(_async_db_url(), echo=False)
        try:
            async with engine.begin() as conn:
                await _create_isolated_schema(conn, schema_name)
                await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
                await conn.execute(
                    text(
                        "INSERT INTO categories (id, parent_id, name, position, path, depth) VALUES "
                        "(1, NULL, 'Toán THPT', 0, '1', 0), (2, NULL, 'Vật lí', 0, '2', 0)"
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO knowledge_units (id, subject, grade, unit_type, code, name) VALUES
                            (1, 'Toán', 12, 'TOPIC', 'T12', 'Toán 12'),
                            (2, 'Toán', 11, 'TOPIC', 'T11', 'Toán 11'),
                            (3, 'Vật lí', 12, 'TOPIC', 'V12', 'Vật lí 12')
                        """
                    )
                )
                for qid, ku, cat in ((1, 1, 1), (2, 2, 1), (3, 3, 2)):
                    await conn.execute(
                        text(
                            """
                            INSERT INTO legacy_questions
                                (id, root_id, category_id, knowledge_unit_id, difficulty, question_type, content,
                                 choices, origin_type, audit_status, is_verified, answer_source, access_tier)
                            VALUES (:id, :cat, :cat, :ku, 'RECOGNITION', 'MULTIPLE_CHOICE', :c, CAST(:ch AS jsonb),
                                    'AUTHORED', 'VERIFIED_CONSENSUS', TRUE, 'AUTHOR', 'FREE')
                            """
                        ),
                        {"id": qid, "cat": cat, "ku": ku, "c": f"Câu hỏi số {qid} của đề", "ch": _options("A")},
                    )

                result = await run_backfill(conn, batch_size=1, subject_filter=["MATH", "TOAN"], grades_filter=[12])
                questions = result.stage_map()["questions"]
                assert questions.source_count == 3 and questions.inserted_count == 1
                assert questions.skipped_reasons == {"2": "OUT_OF_SCOPE_GRADE:11", "3": "OUT_OF_SCOPE_SUBJECT:PHYSICS"}
                assert questions.reconciliation is not None and questions.reconciliation.balanced
                assert result.all_balanced

                again = await run_backfill(conn, batch_size=1, subject_filter=["MATH"], grades_filter=[12])
                assert again.total_inserted_rows == 0
                await conn.execute(text(f"DROP SCHEMA {schema_name} CASCADE"))
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_cli_requires_an_audit_reason_for_trust_flags_and_rejects_unknown_batch_size() -> None:
    for flags in (["--auto-publish-cleared"], ["--trust-legacy-verified"], ["--trusted-rights-origin", "ALL"]):
        with pytest.raises(SystemExit) as excinfo:
            backfill_cli_main(["--database-url", "postgresql+asyncpg://x/y", *flags])
        assert excinfo.value.code == 2, flags
    with pytest.raises(ValueError, match="batch_size"):
        asyncio.run(run_backfill(None, batch_size=0))  # type: ignore[arg-type]


def test_cli_main_against_the_real_public_tables_with_triggers(capsys) -> None:
    """Real V1 tables, real V11.3 tables, real triggers and CHECKs: default run, then the explicit publish run."""
    db_url = _async_db_url()

    async def _setup() -> None:
        engine = create_async_engine(db_url, echo=False)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO categories (id, parent_id, name, position, path, depth) VALUES "
                        "(1, NULL, 'Vật lí', 0, '1', 0), (2, 1, 'Dao động cơ', 0, '1/2', 1)"
                    )
                )
                await conn.execute(
                    text(
                        "INSERT INTO knowledge_units (id, subject, grade, unit_type, code, name, sort_order) "
                        "VALUES (501, 'Vật lí', 12, 'CHAPTER', 'VL12_C1', 'Dao động điều hòa', 1)"
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO legacy_questions
                            (id, root_id, category_id, knowledge_unit_id, difficulty, question_type, content, choices,
                             origin_type, audit_status, is_verified, answer_source, access_tier)
                        VALUES (701, 1, 2, 501, 'RECOGNITION', 'MULTIPLE_CHOICE', 'Chu kỳ của con lắc lò xo là gì?',
                                CAST(:ch AS jsonb), 'AUTHORED', 'VERIFIED_CONSENSUS', TRUE, 'AUTHOR', 'FREE')
                        """
                    ),
                    {"ch": _options("D")},
                )
                await conn.execute(
                    text(
                        "INSERT INTO exams "
                        "(id, root_id, category_id, title, exam_mode, duration_seconds, origin_type, is_published) "
                        "VALUES (801, 1, 2, 'Đề Vật lí 12', 'PRACTICE', 2700, 'ORIGINAL', TRUE)"
                    )
                )
                await conn.execute(
                    text("INSERT INTO exam_questions (exam_id, question_id, position) VALUES (801, 701, 1)")
                )
        finally:
            await engine.dispose()

    async def _state() -> dict:
        engine = create_async_engine(db_url, echo=False)
        try:
            async with engine.begin() as conn:
                q = (
                    (
                        await conn.execute(
                            text(
                                "SELECT q.publication_status, q.verification_status, v.is_immutable, "
                                "(SELECT is_immutable FROM question_version_answers a "
                                "WHERE a.question_version_id = v.id) "
                                "AS answer_immutable, a2.answer_schema "
                                "FROM questions q JOIN question_versions v ON v.id = q.current_version_id "
                                "JOIN question_version_answers a2 ON a2.question_version_id = v.id "
                                "WHERE q.stable_code = 'LEG-701'"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                a = (
                    (
                        await conn.execute(
                            text(
                                "SELECT a.publication_status, a.subject_code, a.grade_band, "
                                "(SELECT count(*) FROM assessment_answer_keys k WHERE k.assessment_version_id = "
                                "a.current_version_id) AS keys, "
                                "(SELECT count(*) FROM assessment_items i JOIN assessment_versions v ON v.id = "
                                " i.assessment_version_id WHERE v.assessment_id = a.id) AS items "
                                "FROM assessments a WHERE a.title = 'Đề Vật lí 12'"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                nodes = (
                    await conn.execute(
                        text("SELECT count(*) FROM taxonomy_nodes WHERE code_path <@ CAST('PHYSICS.LEGACY' AS ltree)")
                    )
                ).scalar_one()
                return {"q": dict(q), "a": dict(a), "nodes": int(nodes)}
        finally:
            await engine.dispose()

    asyncio.run(_setup())
    base = ["--database-url", db_url, "--batch-size", "500"]
    assert backfill_cli_main(base) == 0
    payload1 = json.loads(capsys.readouterr().out)
    assert payload1["all_balanced"] is True and payload1["total_inserted_rows"] >= 5
    assert payload1["visibility_scope"] == "SYSTEM_PUBLIC" and payload1["options"]["auto_publish_cleared"] is False
    assert backfill_cli_main(base) == 0
    assert json.loads(capsys.readouterr().out)["total_inserted_rows"] == 0

    default_state = asyncio.run(_state())
    assert default_state["nodes"] == 2, "root and child under PHYSICS.LEGACY"
    assert (
        default_state["q"]["publication_status"] == "DRAFT" and default_state["q"]["verification_status"] == "VERIFIED"
    )
    assert default_state["a"]["publication_status"] == "DRAFT" and default_state["a"]["keys"] == 0
    assert default_state["a"]["items"] == 1 and default_state["a"]["subject_code"] == "PHYSICS"

    publish = [*base, "--auto-publish-cleared", "--audit-reason", "ci: real-trigger publish check"]
    assert backfill_cli_main(publish) == 0
    payload3 = json.loads(capsys.readouterr().out)
    assert payload3["options"]["audit_reason"] == "ci: real-trigger publish check"
    assert payload3["total_inserted_rows"] == 0, "publishing promotes rows, it inserts none"
    published_state = asyncio.run(_state())
    assert published_state["q"]["publication_status"] == "PUBLISHED"
    assert published_state["q"]["is_immutable"] is True and published_state["q"]["answer_immutable"] is True
    assert published_state["q"]["answer_schema"] == {"correct_option": "D"}
    assert published_state["a"]["publication_status"] == "PUBLISHED" and published_state["a"]["keys"] == 1
    assert backfill_cli_main(publish) == 0
    assert json.loads(capsys.readouterr().out)["total_inserted_rows"] == 0


def test_a_rerun_repairs_draft_rows_an_older_runner_left_in_the_wrong_shape_and_leaves_frozen_ones() -> None:
    schema_name = f"backfill_fix_{uuid.uuid4().hex[:10]}"

    async def _run() -> None:
        engine = create_async_engine(_async_db_url(), echo=False)
        try:
            async with engine.begin() as conn:
                await _create_isolated_schema(conn, schema_name)
                await conn.execute(text(f"SET LOCAL search_path TO {schema_name}, public"))
                await _seed_v1(conn)
                await run_backfill(conn, batch_size=50, options=FLAGS)
                # the old runner's shapes: answer keys in `correct_option_keys`, options as {"markdown"}, no parent_id
                old_answer = '{"item_type": "SINGLE_CHOICE", "correct_option_keys": ["B"], "cluster_targets": {}}'
                await conn.execute(
                    text(
                        "UPDATE question_version_answers SET answer_schema = CAST(:a AS jsonb) "
                        "WHERE question_version_id "
                        "IN (SELECT v.id FROM question_versions v JOIN questions q ON q.id = v.question_id "
                        "WHERE q.stable_code = 'LEG-10')"
                    ),
                    {"a": old_answer},
                )
                await conn.execute(text("UPDATE taxonomy_nodes SET parent_id = NULL"))
                await conn.execute(text("UPDATE curriculum_nodes SET parent_id = NULL"))
                before = await _read_everything(conn)
                frozen_before = _by(before["questions"], "stable_code")["LEG-1"]["answer_schema"]

                again = await run_backfill(conn, batch_size=50, options=FLAGS)
                assert again.total_inserted_rows == 0
                after = _by((await _read_everything(conn))["questions"], "stable_code")
                assert after["LEG-10"]["answer_schema"] == {"value": "12345"}, (
                    "the draft was rewritten in the V11.3 shape"
                )
                assert after["LEG-1"]["answer_schema"] == frozen_before == {"correct_option": "B"}
                rows = await _read_everything(conn)
                parents = {t["code"]: t["parent"] for t in rows["taxonomy"]}
                assert parents["LEG-CAT-2"] == "LEG-CAT-1" and parents["LEG-CAT-3"] == "LEG-CAT-2"
                curriculum = {c["code"]: c["parent"] for c in rows["curriculum"]}
                assert curriculum["B1_DON_DIEU"] == "C1_HAM_SO"

                # a frozen (published) version is never rewritten, even when its stored answer is wrong
                await conn.execute(text("ALTER TABLE question_version_answers DISABLE TRIGGER ALL"))
                await conn.execute(
                    text(
                        "UPDATE question_version_answers SET answer_schema = CAST(:a AS jsonb) "
                        "WHERE question_version_id "
                        "IN (SELECT v.id FROM question_versions v JOIN questions q ON q.id = v.question_id "
                        "WHERE q.stable_code = 'LEG-1')"
                    ),
                    {"a": '{"correct_option": "Z"}'},
                )
                await run_backfill(conn, batch_size=50, options=FLAGS)
                frozen = _by((await _read_everything(conn))["questions"], "stable_code")["LEG-1"]
                assert frozen["is_immutable"] and frozen["answer_schema"] == {"correct_option": "Z"}
                await conn.execute(text(f"DROP SCHEMA {schema_name} CASCADE"))
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_cli_target_tenant_by_slug_writes_tenant_private_rows_into_that_tenant(capsys) -> None:
    db_url = _async_db_url()
    tenant_id = uuid.uuid4()

    async def _setup() -> None:
        engine = create_async_engine(db_url, echo=False)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, slug, name) VALUES (CAST(:id AS uuid), 'truong-demo', 'Trường Demo')"
                    ),
                    {"id": str(tenant_id)},
                )
                await conn.execute(
                    text(
                        "INSERT INTO categories (id, parent_id, name, position, path, depth) "
                        "VALUES (1, NULL, 'Hóa học', 0, '1', 0)"
                    )
                )
        finally:
            await engine.dispose()

    async def _nodes() -> list[tuple[str, str]]:
        engine = create_async_engine(db_url, echo=False)
        try:
            async with engine.begin() as conn:
                res = await conn.execute(
                    text(
                        "SELECT CAST(tenant_id AS text), visibility_scope FROM taxonomy_nodes WHERE code = 'LEG-CAT-1'"
                    )
                )
                return [(str(a), str(b)) for a, b in res.fetchall()]
        finally:
            await engine.dispose()

    asyncio.run(_setup())
    assert backfill_cli_main(["--database-url", db_url, "--target-tenant", "truong-demo"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tenant_id"] == str(tenant_id) and payload["visibility_scope"] == "TENANT_PRIVATE"
    assert asyncio.run(_nodes()) == [(str(tenant_id), "TENANT_PRIVATE")]
    with pytest.raises(ValueError, match="no tenant"):
        backfill_cli_main(["--database-url", db_url, "--target-tenant", "khong-ton-tai"])
