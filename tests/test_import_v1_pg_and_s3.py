from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import text

from scripts.import_v1_pg_and_s3 import (
    _as_jsonb_str,
    _check_media_availability,
    import_pg_and_s3,
)
from tests.conftest import SessionLocal


def _sample_snapshot(image_key: str = "figures/q1.png", doc_key: str = "documents/sample.pdf") -> dict:
    return {
        "categories": [
            {
                "id": 1,
                "parent_id": None,
                "name": "Vật lí 11",
                "slug": "vat-li-11",
                "description": None,
                "position": 0,
                "path": "/1/",
                "depth": 0,
                "created_at": None,
                "default_tier": "FREE",
            }
        ],
        "questions": [
            {
                "id": 10,
                "difficulty": "UNDERSTANDING",
                "content": "Tần số góc $\\omega$ của dao động điều hoà với $f = 2$ Hz là?",
                "choices": json.dumps(
                    [
                        {"content": "$2\\pi$ rad/s", "is_correct": False},
                        {"content": "$4\\pi$ rad/s", "is_correct": True},
                        {"content": "$\\pi$ rad/s", "is_correct": False},
                        {"content": "$8\\pi$ rad/s", "is_correct": False},
                    ],
                    ensure_ascii=False,
                ),
                "explanation": "$\\omega = 2\\pi f = 4\\pi$ rad/s.",
                "updated_at": None,
                "created_at": None,
                "image_path": image_key,
                "question_type": "MULTIPLE_CHOICE",
                "accepted_answers": None,
                "source_type": "MANUAL",
                "content_hash": "hash-10",
                "is_verified": True,
                "points": 1.0,
                "root_id": 1,
                "category_id": 1,
                "source_url": None,
                "answer_source": "single_source",
                "explanation_by_ai": False,
                "knowledge_unit_id": None,
                "is_thinking_skill": False,
                "access_tier": "FREE",
                "origin_type": "PUBLIC",
            }
        ],
        "exams": [
            {
                "id": 1,
                "title": "Đề mẫu V1 PG2007",
                "description": "Đề kiểm tra V1",
                "exam_mode": "PRACTICE",
                "duration_seconds": 900,
                "max_attempts": 3,
                "available_from": None,
                "available_until": None,
                "is_published": True,
                "created_by": 1,
                "updated_at": None,
                "created_at": None,
                "question_source": "FIXED",
                "matrix": None,
                "shuffle_questions": False,
                "shuffle_choices": False,
                "allow_custom_parts": True,
                "root_id": 1,
                "category_id": 1,
                "visibility": "PUBLIC",
                "access_token": None,
                "access_code": None,
                "origin_type": "ORIGINAL",
                "access_tier": "FREE",
                "preview_question_count": 1,
                "is_solution_pro_only": False,
            }
        ],
        "exam_questions": [{"exam_id": 1, "question_id": 10, "position": 1}],
        "library_documents": [
            {
                "id": 23,
                "title": "Tài liệu mẫu Vật lí 11",
                "kind": "TOPIC",
                "status": "PUBLISHED",
                "folder_path": json.dumps(["Vật lí 11"]),
                "category_id": 1,
                "source": "UPLOAD",
                "source_file_id": None,
                "source_url": None,
                "checksum": None,
                "storage_key": doc_key,
                "mime": "application/pdf",
                "size": 12,
                "downloadable": True,
                "license_note": None,
                "import_job_id": None,
                "created_at": None,
                "updated_at": None,
                "parent_id": None,
                "page_from": None,
                "page_to": None,
                "exam_id": 1,
                "origin_id": None,
                "file_url": None,
                "authors": None,
                "year": 2025,
                "language": "vi",
                "preview_storage_key": "",
                "access_tier": "FREE",
                "content_markdown": None,
            }
        ],
    }


async def _create_tenant(slug: str) -> uuid.UUID:
    tid = uuid.uuid4()
    async with SessionLocal() as s:
        await s.execute(
            text("INSERT INTO tenants (id, slug, name, status) VALUES (CAST(:id AS uuid), :slug, :name, 'ACTIVE')"),
            {"id": str(tid), "slug": slug, "name": "PG Stage Test"},
        )
        await s.commit()
    return tid


def test_as_jsonb_str_and_media_check():
    assert _as_jsonb_str(None) is None
    assert _as_jsonb_str('{"a": 1}') == '{"a": 1}'
    assert _as_jsonb_str(["x"]) == '["x"]'

    with tempfile.TemporaryDirectory() as tmp:
        v1 = Path(tmp)
        (v1 / "bronze" / "documents").mkdir(parents=True)
        (v1 / "bronze" / "documents" / "sample.pdf").write_bytes(b"%PDF-1.4\n")
        snap = _sample_snapshot(image_key="figures/missing.png", doc_key="documents/sample.pdf")
        check = _check_media_availability(v1, snap)
        assert check["total_referenced_keys"] == 2
        assert check["found_on_disk"] == 1
        assert check["missing_on_disk"] == 1
        assert check["missing_keys"] == ["figures/missing.png"]


def test_import_pg_and_s3_dry_run_and_idempotent_stage_backfill_files():
    async def _run() -> None:
        tid = await _create_tenant("pg-s3-live")
        db_url = os.environ["DATABASE_URL"]
        snap = _sample_snapshot()
        doc_bytes = b"%PDF-1.4\nhello world\n"
        img_bytes = b"\x89PNG\r\n\x1a\nfake-png"

        with tempfile.TemporaryDirectory() as tmp_v1, tempfile.TemporaryDirectory() as tmp_media:
            v1_root = Path(tmp_v1)
            media_root = Path(tmp_media)
            (v1_root / "bronze" / "documents").mkdir(parents=True)
            (v1_root / "bronze" / "documents" / "sample.pdf").write_bytes(doc_bytes)
            (v1_root / "figures").mkdir(parents=True)
            (v1_root / "figures" / "q1.png").write_bytes(img_bytes)

            with patch("scripts.import_v1_pg_and_s3._fetch_source_snapshot", new=AsyncMock(return_value=snap)):
                dry = await import_pg_and_s3(
                    source_db_url=db_url,
                    target_db_url=db_url,
                    target_tenant=str(tid),
                    v1_root=v1_root,
                    v113_media_root=media_root,
                    dry_run=True,
                )
                assert dry.staged_questions == 0
                assert dry.media_preview_check is not None
                assert dry.media_preview_check["found_on_disk"] == 2
                assert not (media_root / "documents" / "sample.pdf").exists()

                first = await import_pg_and_s3(
                    source_db_url=db_url,
                    target_db_url=db_url,
                    target_tenant=str(tid),
                    v1_root=v1_root,
                    v113_media_root=media_root,
                    trusted_origins=frozenset({"PUBLIC", "ORIGINAL", "UPLOAD"}),
                    trust_legacy_verified=True,
                )
                assert first.staged_categories == 1
                assert first.staged_questions == 1
                assert first.staged_exams == 1
                assert first.staged_exam_questions == 1
                assert first.staged_library_documents == 1
                assert first.file_migration is not None
                assert first.file_migration["summary"]["missing_on_disk"] == 0
                assert first.file_migration["summary"]["copied"] == 2

                dest_pdf = media_root / "documents" / "sample.pdf"
                assert dest_pdf.read_bytes() == doc_bytes

                async with SessionLocal() as s:
                    await s.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tid)})
                    sha_row = await s.scalar(
                        text(
                            "SELECT sha256 FROM assets "
                            "WHERE tenant_id = CAST(:tid AS uuid) AND object_key = 'documents/sample.pdf'"
                        ),
                        {"tid": str(tid)},
                    )
                    assert sha_row == hashlib.sha256(doc_bytes).hexdigest()
                    q_cnt = await s.scalar(
                        text("SELECT count(*) FROM questions WHERE tenant_id = CAST(:tid AS uuid)"),
                        {"tid": str(tid)},
                    )
                    a_cnt = await s.scalar(
                        text("SELECT count(*) FROM assessments WHERE tenant_id = CAST(:tid AS uuid)"),
                        {"tid": str(tid)},
                    )
                    c_cnt = await s.scalar(
                        text("SELECT count(*) FROM content_items WHERE tenant_id = CAST(:tid AS uuid)"),
                        {"tid": str(tid)},
                    )
                    assert q_cnt == 1
                    assert a_cnt == 1
                    assert c_cnt == 1

                # Second run must be idempotent across staging, backfill, and file sync
                second = await import_pg_and_s3(
                    source_db_url=db_url,
                    target_db_url=db_url,
                    target_tenant=str(tid),
                    v1_root=v1_root,
                    v113_media_root=media_root,
                )
                assert second.staged_categories == 0
                assert second.staged_questions == 0
                assert second.staged_exams == 0
                assert second.staged_exam_questions == 0
                assert second.staged_library_documents == 0
                assert second.file_migration is not None
                assert second.file_migration["summary"]["copied"] == 0
                assert second.file_migration["summary"]["already_synced"] == 2

    asyncio.run(_run())
