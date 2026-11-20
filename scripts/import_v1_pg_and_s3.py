"""Stage V1 legacy PostgreSQL data (`PG2007`) and physical files (`C:\\Gitrepos\\Exam Systems\\data`) into V11.3.

Safely reads V1 rows (`categories`, `questions`, `exams`, `exam_questions`, `library_documents`)
from a read-only source database connection, stages them idempotently (`ON CONFLICT DO NOTHING`) into
the target DB's legacy tables, invokes `app.ops.run_backfill.run_backfill` for `--target-tenant`,
and syncs physical PDFs/figures from `--v1-root` into `--v113-media-root` via `app.ops.migrate_v1_files`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.ops.migrate_v1_files import find_v1_source_file, resolve_safe_relative_key  # noqa: E402
from app.ops.migrate_v1_files import run_migration as run_file_migration  # noqa: E402
from app.ops.run_backfill import BackfillOptions, run_backfill  # noqa: E402

DEFAULT_SOURCE_DB_URL = "postgresql+asyncpg://exam:exam@127.0.0.1:2007/exam?ssl=disable"
DEFAULT_TARGET_TENANT = "01a1df80-8c05-71b6-9f25-623e0d1a0148"  # h2edu-demo
DEFAULT_V1_ROOT = r"C:\Gitrepos\Exam Systems\data"


@dataclass(slots=True)
class PgAndS3ImportReport:
    source_db_url: str
    target_tenant_id: str
    target_tenant_slug: str | None
    dry_run: bool
    v1_root: str
    v113_media_root: str
    staged_categories: int = 0
    staged_questions: int = 0
    staged_exams: int = 0
    staged_exam_questions: int = 0
    staged_library_documents: int = 0
    source_counts: dict[str, int] | None = None
    backfill_stages: dict[str, dict[str, int]] | None = None
    file_migration: dict[str, Any] | None = None
    media_preview_check: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _make_async_url(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql+asyncpg://" + url[len("postgresql+psycopg://") :]
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def _as_jsonb_str(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


async def _resolve_tenant(engine: AsyncEngine, target_tenant: str) -> tuple[uuid.UUID, str | None]:
    raw = target_tenant.strip()
    async with engine.connect() as conn:
        try:
            uid = uuid.UUID(raw)
            row = (
                await conn.execute(
                    text("SELECT id, slug FROM tenants WHERE id = CAST(:id AS uuid)"),
                    {"id": str(uid)},
                )
            ).first()
        except ValueError:
            row = (
                await conn.execute(text("SELECT id, slug FROM tenants WHERE slug = :slug"), {"slug": raw})
            ).first()
    if row is None:
        raise ValueError(f"Target tenant not found: {target_tenant!r}")
    return uuid.UUID(str(row[0])), (str(row[1]) if row[1] else None)


async def _fetch_source_snapshot(src_engine: AsyncEngine) -> dict[str, list[dict[str, Any]]]:
    async with src_engine.connect() as conn:
        cats = (
            await conn.execute(
                text(
                    "SELECT id, parent_id, name, slug, description, position, path, depth, created_at, default_tier "
                    "FROM categories ORDER BY depth ASC, id ASC"
                )
            )
        ).mappings().all()
        qs = (
            await conn.execute(
                text(
                    "SELECT id, difficulty, content, choices, explanation, updated_at, created_at, image_path, "
                    "question_type, accepted_answers, source_type, content_hash, is_verified, points, root_id, "
                    "category_id, source_url, answer_source, explanation_by_ai, knowledge_unit_id, "
                    "is_thinking_skill, access_tier, origin_type FROM questions ORDER BY id ASC"
                )
            )
        ).mappings().all()
        exams = (
            await conn.execute(
                text(
                    "SELECT id, title, description, exam_mode, duration_seconds, max_attempts, available_from, "
                    "available_until, is_published, created_by, updated_at, created_at, question_source, matrix, "
                    "shuffle_questions, shuffle_choices, allow_custom_parts, root_id, category_id, visibility, "
                    "access_token, access_code, origin_type, access_tier, preview_question_count, "
                    "is_solution_pro_only FROM exams ORDER BY id ASC"
                )
            )
        ).mappings().all()
        eqs = (
            await conn.execute(
                text("SELECT exam_id, question_id, position FROM exam_questions ORDER BY exam_id ASC, position ASC")
            )
        ).mappings().all()
        docs = (
            await conn.execute(
                text(
                    "SELECT id, title, kind, status, folder_path, category_id, source, source_file_id, source_url, "
                    "checksum, storage_key, mime, size, downloadable, license_note, import_job_id, created_at, "
                    "updated_at, parent_id, page_from, page_to, exam_id, origin_id, file_url, authors, year, "
                    "language, preview_storage_key, access_tier, content_markdown "
                    "FROM library_documents ORDER BY id ASC"
                )
            )
        ).mappings().all()

    return {
        "categories": [dict(r) for r in cats],
        "questions": [dict(r) for r in qs],
        "exams": [dict(r) for r in exams],
        "exam_questions": [dict(r) for r in eqs],
        "library_documents": [dict(r) for r in docs],
    }


def _build_basename_index(v1_root: Path) -> dict[str, Path]:
    root = v1_root.resolve()
    index: dict[str, Path] = {}
    if not root.exists():
        return index
    for p in sorted(root.rglob("*")):
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if p.is_file() and resolved.is_relative_to(root):
            index.setdefault(p.name, resolved)
    return index


def _locate_v1_file(v1_root: Path, raw_key: str, basename_index: dict[str, Path]) -> Path | None:
    rel = resolve_safe_relative_key(raw_key)
    if rel is None:
        return None
    root = v1_root.resolve()
    direct = find_v1_source_file(root, rel)
    if direct is not None:
        return direct
    for subdir in ("bronze", "media", "bronze-raw", "exam-media"):
        cand = (root / subdir / rel)
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if cand.is_file() and resolved.is_relative_to(root):
            return resolved
    return basename_index.get(rel.name)


def _referenced_media_keys(snapshot: dict[str, list[dict[str, Any]]]) -> list[str]:
    keys: list[str] = []
    for q in snapshot["questions"]:
        if q.get("image_path"):
            keys.append(str(q["image_path"]))
    for d in snapshot["library_documents"]:
        if d.get("storage_key"):
            keys.append(str(d["storage_key"]))
        if d.get("preview_storage_key"):
            keys.append(str(d["preview_storage_key"]))
    return list(dict.fromkeys(keys))


def _check_media_availability(v1_root: Path, snapshot: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    unique_keys = _referenced_media_keys(snapshot)
    basename_index = _build_basename_index(v1_root)
    found: list[str] = []
    missing: list[str] = []
    for k in unique_keys:
        if _locate_v1_file(v1_root, k, basename_index) is not None:
            found.append(k)
        else:
            missing.append(k)
    return {
        "total_referenced_keys": len(unique_keys),
        "found_on_disk": len(found),
        "missing_on_disk": len(missing),
        "missing_keys": missing,
    }


def _populate_canonical_v1_staging(v1_root: Path, staged_root: Path, keys: list[str]) -> None:
    basename_index = _build_basename_index(v1_root)
    staged_resolved = staged_root.resolve()
    for raw_key in keys:
        rel = resolve_safe_relative_key(raw_key)
        if rel is None:
            continue
        src = _locate_v1_file(v1_root, raw_key, basename_index)
        if src is None:
            continue
        dest = (staged_resolved / rel).resolve()
        if not dest.is_relative_to(staged_resolved):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copy2(src, dest)


async def _stage_snapshot(target_engine: AsyncEngine, snapshot: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    staged = {
        "categories": 0,
        "questions": 0,
        "exams": 0,
        "exam_questions": 0,
        "library_documents": 0,
    }
    valid_cat_ids = {int(c["id"]) for c in snapshot["categories"]}
    valid_exam_ids = {int(e["id"]) for e in snapshot["exams"]}

    async with target_engine.begin() as conn:
        for c in snapshot["categories"]:
            res = await conn.execute(
                text(
                    """
                    INSERT INTO categories (
                        id, parent_id, name, slug, description, position, path, depth, created_at, default_tier
                    )
                    VALUES (
                        :id, :parent_id, :name, :slug, :description, :position, :path, :depth,
                        COALESCE(:created_at, now()), COALESCE(:default_tier, 'FREE')
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": int(c["id"]),
                    "parent_id": int(c["parent_id"])
                    if c.get("parent_id") is not None and int(c["parent_id"]) in valid_cat_ids
                    else None,
                    "name": str(c["name"]),
                    "slug": c.get("slug"),
                    "description": c.get("description"),
                    "position": int(c.get("position") or 0),
                    "path": str(c.get("path") or f"/{int(c['id'])}/"),
                    "depth": int(c.get("depth") or 0),
                    "created_at": c.get("created_at"),
                    "default_tier": c.get("default_tier") or "FREE",
                },
            )
            if res.fetchone() is not None:
                staged["categories"] += 1

        for q in snapshot["questions"]:
            audit_status = "VERIFIED" if q.get("is_verified") else "PENDING"
            res = await conn.execute(
                text(
                    """
                    INSERT INTO legacy_questions (
                        id, difficulty, content, choices, explanation, updated_at, created_at, image_path,
                        question_type, accepted_answers, source_type, content_hash, is_verified, points,
                        root_id, category_id, source_url, answer_source, explanation_by_ai, target_tags,
                        audit_status, knowledge_unit_id, is_thinking_skill, access_tier, origin_type, quality_flags
                    )
                    VALUES (
                        :id, :difficulty, :content, CAST(:choices AS jsonb), :explanation,
                        COALESCE(:updated_at, now()), COALESCE(:created_at, now()), :image_path,
                        COALESCE(:question_type, 'MULTIPLE_CHOICE'), CAST(:accepted_answers AS jsonb),
                        COALESCE(:source_type, 'MANUAL'), :content_hash, COALESCE(:is_verified, TRUE), :points,
                        :root_id, :category_id, :source_url, COALESCE(:answer_source, 'single_source'),
                        COALESCE(:explanation_by_ai, FALSE), ARRAY['SGK_KNTT']::varchar[],
                        :audit_status, NULL, COALESCE(:is_thinking_skill, FALSE),
                        COALESCE(:access_tier, 'FREE'), COALESCE(:origin_type, 'PUBLIC'), '[]'::jsonb
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": int(q["id"]),
                    "difficulty": str(q.get("difficulty") or "UNDERSTANDING"),
                    "content": str(q["content"]),
                    "choices": _as_jsonb_str(q.get("choices")),
                    "explanation": q.get("explanation"),
                    "updated_at": q.get("updated_at"),
                    "created_at": q.get("created_at"),
                    "image_path": q.get("image_path"),
                    "question_type": q.get("question_type") or "MULTIPLE_CHOICE",
                    "accepted_answers": _as_jsonb_str(q.get("accepted_answers")),
                    "source_type": q.get("source_type") or "MANUAL",
                    "content_hash": q.get("content_hash"),
                    "is_verified": bool(q.get("is_verified", True)),
                    "points": q.get("points"),
                    "root_id": int(q["root_id"]),
                    "category_id": int(q["category_id"]),
                    "source_url": q.get("source_url"),
                    "answer_source": q.get("answer_source") or "single_source",
                    "explanation_by_ai": bool(q.get("explanation_by_ai", False)),
                    "audit_status": audit_status,
                    "is_thinking_skill": bool(q.get("is_thinking_skill", False)),
                    "access_tier": q.get("access_tier") or "FREE",
                    "origin_type": q.get("origin_type") or "PUBLIC",
                },
            )
            if res.fetchone() is not None:
                staged["questions"] += 1

        for e in snapshot["exams"]:
            res = await conn.execute(
                text(
                    """
                    INSERT INTO exams (
                        id, title, description, exam_mode, duration_seconds, max_attempts,
                        available_from, available_until, is_published, created_by, updated_at, created_at,
                        question_source, matrix, shuffle_questions, shuffle_choices, allow_custom_parts,
                        root_id, category_id, visibility, access_token, access_code, origin_type,
                        access_tier, preview_question_count, is_solution_pro_only
                    )
                    VALUES (
                        :id, :title, :description, :exam_mode, :duration_seconds, :max_attempts,
                        :available_from, :available_until, COALESCE(:is_published, FALSE), NULL,
                        COALESCE(:updated_at, now()), COALESCE(:created_at, now()),
                        COALESCE(:question_source, 'FIXED'), CAST(:matrix AS jsonb),
                        COALESCE(:shuffle_questions, FALSE), COALESCE(:shuffle_choices, FALSE),
                        COALESCE(:allow_custom_parts, TRUE), :root_id, :category_id,
                        COALESCE(:visibility, 'PUBLIC'), :access_token, :access_code,
                        COALESCE(:origin_type, 'PUBLIC_CRAWLED'), COALESCE(:access_tier, 'FREE'),
                        COALESCE(:preview_question_count, 5), COALESCE(:is_solution_pro_only, FALSE)
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": int(e["id"]),
                    "title": str(e["title"]),
                    "description": e.get("description"),
                    "exam_mode": str(e.get("exam_mode") or "PRACTICE"),
                    "duration_seconds": int(e.get("duration_seconds") or 900),
                    "max_attempts": e.get("max_attempts"),
                    "available_from": e.get("available_from"),
                    "available_until": e.get("available_until"),
                    "is_published": bool(e.get("is_published", False)),
                    "updated_at": e.get("updated_at"),
                    "created_at": e.get("created_at"),
                    "question_source": e.get("question_source") or "FIXED",
                    "matrix": _as_jsonb_str(e.get("matrix")),
                    "shuffle_questions": bool(e.get("shuffle_questions", False)),
                    "shuffle_choices": bool(e.get("shuffle_choices", False)),
                    "allow_custom_parts": bool(e.get("allow_custom_parts", True)),
                    "root_id": int(e["root_id"]),
                    "category_id": int(e["category_id"]),
                    "visibility": e.get("visibility") or "PUBLIC",
                    "access_token": e.get("access_token"),
                    "access_code": e.get("access_code"),
                    "origin_type": e.get("origin_type") or "PUBLIC_CRAWLED",
                    "access_tier": e.get("access_tier") or "FREE",
                    "preview_question_count": int(e.get("preview_question_count") or 5),
                    "is_solution_pro_only": bool(e.get("is_solution_pro_only", False)),
                },
            )
            if res.fetchone() is not None:
                staged["exams"] += 1

        for eq in snapshot["exam_questions"]:
            res = await conn.execute(
                text(
                    "INSERT INTO exam_questions (exam_id, question_id, position) "
                    "VALUES (:eid, :qid, :pos) ON CONFLICT DO NOTHING RETURNING exam_id"
                ),
                {"eid": int(eq["exam_id"]), "qid": int(eq["question_id"]), "pos": int(eq["position"])},
            )
            if res.fetchone() is not None:
                staged["exam_questions"] += 1

        for d in snapshot["library_documents"]:
            exam_id = (
                int(d["exam_id"]) if d.get("exam_id") is not None and int(d["exam_id"]) in valid_exam_ids else None
            )
            res = await conn.execute(
                text(
                    """
                    INSERT INTO library_documents (
                        id, title, kind, status, folder_path, category_id, source, source_file_id,
                        source_url, checksum, storage_key, mime, size, downloadable, license_note,
                        import_job_id, created_at, updated_at, parent_id, page_from, page_to,
                        exam_id, origin_id, file_url, authors, year, language, preview_storage_key,
                        access_tier, content_markdown
                    )
                    VALUES (
                        :id, :title, :kind, :status, CAST(:folder_path AS jsonb), :category_id, :source,
                        :source_file_id, :source_url, :checksum, :storage_key, :mime, :size,
                        COALESCE(:downloadable, FALSE), :license_note, NULL,
                        COALESCE(:created_at, now()), COALESCE(:updated_at, now()), NULL, :page_from, :page_to,
                        :exam_id, NULL, :file_url, :authors, :year, :language, :preview_storage_key,
                        COALESCE(:access_tier, 'FREE'), :content_markdown
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": int(d["id"]),
                    "title": str(d["title"]),
                    "kind": str(d.get("kind") or "TOPIC"),
                    "status": str(d.get("status") or "DRAFT"),
                    "folder_path": _as_jsonb_str(d.get("folder_path")),
                    "category_id": int(d["category_id"])
                    if d.get("category_id") is not None and int(d["category_id"]) in valid_cat_ids
                    else None,
                    "source": str(d.get("source") or "UPLOAD"),
                    "source_file_id": d.get("source_file_id"),
                    "source_url": d.get("source_url"),
                    "checksum": d.get("checksum"),
                    "storage_key": str(d["storage_key"]),
                    "mime": str(d.get("mime") or "application/pdf"),
                    "size": int(d.get("size") or 0),
                    "downloadable": bool(d.get("downloadable", False)),
                    "license_note": d.get("license_note"),
                    "created_at": d.get("created_at"),
                    "updated_at": d.get("updated_at"),
                    "page_from": d.get("page_from"),
                    "page_to": d.get("page_to"),
                    "exam_id": exam_id,
                    "file_url": d.get("file_url"),
                    "authors": d.get("authors"),
                    "year": d.get("year"),
                    "language": d.get("language"),
                    "preview_storage_key": d.get("preview_storage_key"),
                    "access_tier": d.get("access_tier") or "FREE",
                    "content_markdown": d.get("content_markdown"),
                },
            )
            if res.fetchone() is not None:
                staged["library_documents"] += 1

        for tbl in ("categories", "legacy_questions", "exams", "library_documents"):
            await conn.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {tbl}), 1), true)"
                )
            )
    return staged


async def import_pg_and_s3(
    *,
    source_db_url: str,
    target_db_url: str,
    target_tenant: str = DEFAULT_TARGET_TENANT,
    v1_root: Path | str = DEFAULT_V1_ROOT,
    v113_media_root: Path | str | None = None,
    trusted_origins: frozenset[str] = frozenset(),
    trust_legacy_verified: bool = False,
    auto_publish_cleared: bool = False,
    audit_reason: str = "v1_pg2007_and_s3_import",
    dry_run: bool = False,
) -> PgAndS3ImportReport:
    """Copy V1 PG snapshot into target legacy tables, execute V11.3 backfill, and sync physical media."""
    settings = Settings()
    resolved_media_root = Path(v113_media_root) if v113_media_root else (Path(settings.data_dir) / "media")
    resolved_v1_root = Path(v1_root)
    src_async_url = _make_async_url(source_db_url)
    tgt_async_url = _make_async_url(target_db_url)

    src_engine = create_async_engine(src_async_url, pool_pre_ping=True)
    tgt_engine = create_async_engine(tgt_async_url, pool_pre_ping=True)
    try:
        snapshot = await _fetch_source_snapshot(src_engine)
        resolved_tid, slug = await _resolve_tenant(tgt_engine, target_tenant)
        media_check = _check_media_availability(resolved_v1_root, snapshot)

        report = PgAndS3ImportReport(
            source_db_url=source_db_url,
            target_tenant_id=str(resolved_tid),
            target_tenant_slug=slug,
            dry_run=dry_run,
            v1_root=str(resolved_v1_root),
            v113_media_root=str(resolved_media_root),
            source_counts={k: len(v) for k, v in snapshot.items()},
            media_preview_check=media_check,
        )

        if dry_run:
            return report

        staged = await _stage_snapshot(tgt_engine, snapshot)
        report.staged_categories = staged["categories"]
        report.staged_questions = staged["questions"]
        report.staged_exams = staged["exams"]
        report.staged_exam_questions = staged["exam_questions"]
        report.staged_library_documents = staged["library_documents"]

        backfill_opts = BackfillOptions(
            trusted_rights_origins=trusted_origins,
            auto_publish_cleared=auto_publish_cleared,
            trust_legacy_verified=trust_legacy_verified,
            audit_reason=audit_reason,
        )
        async with tgt_engine.connect() as conn:
            summary = await run_backfill(
                conn,
                tenant_id=resolved_tid,
                batch_size=500,
                options=backfill_opts,
            )
            await conn.commit()

        stage_stats: dict[str, dict[str, int]] = {}
        for st in summary.stages:
            stage_stats[st.stage] = {
                "source_count": st.source_count,
                "inserted_count": st.inserted_count,
                "existing_count": st.existing_count,
                "skipped_count": st.skipped_count,
            }
        report.backfill_stages = stage_stats
    finally:
        await src_engine.dispose()
        await tgt_engine.dispose()

    with tempfile.TemporaryDirectory(prefix="v1-media-stage-") as staged_dir:
        staged_root = Path(staged_dir)
        _populate_canonical_v1_staging(resolved_v1_root, staged_root, _referenced_media_keys(snapshot))
        report.file_migration = await run_file_migration(
            database_url=tgt_async_url,
            v1_root=staged_root,
            v113_media_root=resolved_media_root,
            dry_run=False,
            tenant_id=report.target_tenant_id,
        )
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Stage PG2007 V1 data + S3/disk media into V11.3 PostgreSQL & data/media.")
    p.add_argument("--source-db-url", default=DEFAULT_SOURCE_DB_URL)
    p.add_argument("--target-db-url", default=Settings().database_url)
    p.add_argument("--target-tenant", default=DEFAULT_TARGET_TENANT)
    p.add_argument("--v1-root", default=DEFAULT_V1_ROOT)
    p.add_argument("--v113-media-root", default=None)
    p.add_argument("--trusted-origins", default="")
    p.add_argument("--trust-legacy-verified", action="store_true")
    p.add_argument("--auto-publish-cleared", action="store_true")
    p.add_argument("--audit-reason", default="v1_pg2007_and_s3_import")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json-out", default=None)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    trusted = frozenset(t.strip() for t in args.trusted_origins.split(",") if t.strip())
    report = asyncio.run(
        import_pg_and_s3(
            source_db_url=args.source_db_url,
            target_db_url=args.target_db_url,
            target_tenant=args.target_tenant,
            v1_root=args.v1_root,
            v113_media_root=args.v113_media_root,
            trusted_origins=trusted,
            trust_legacy_verified=args.trust_legacy_verified,
            auto_publish_cleared=args.auto_publish_cleared,
            audit_reason=args.audit_reason,
            dry_run=args.dry_run,
        )
    )
    payload = report.to_dict()
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    missing_media = int((report.file_migration or {}).get("summary", {}).get("missing_on_disk", 0))
    return 0 if missing_media == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
