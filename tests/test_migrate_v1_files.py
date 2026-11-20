"""Unit and PostgreSQL integration tests for `app.ops.migrate_v1_files`."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.ops.migrate_v1_files import (
    STATUS_ALREADY_SYNCED,
    STATUS_COPIED,
    STATUS_IO_ERROR,
    STATUS_MISSING_ON_DISK,
    AssetFileRecord,
    compute_file_sha256_and_size,
    find_v1_source_file,
    main,
    migrate_single_asset_file,
    resolve_safe_relative_key,
    run_migration,
)

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://exam:exam@127.0.0.1:5432/exam_test?ssl=disable",
)


def test_resolve_safe_relative_key_rejects_traversal_and_unsafe_prefixes() -> None:
    unsafe_inputs = [
        "",
        "   ",
        "../secret.png",
        "..\\secret.png",
        "figures/../../etc/passwd",
        "/etc/passwd",
        "\\windows\\system32\\cmd.exe",
        "C:\\media\\img.png",
        "d:foo/bar.png",
        "figures/\x00bad.png",
        ".",
        "./",
    ]
    for raw in unsafe_inputs:
        assert resolve_safe_relative_key(raw) is None, f"Expected unsafe key to be rejected: {raw!r}"

    safe = resolve_safe_relative_key("legacy/q123\\graph_01.png")
    assert safe == Path("legacy", "q123", "graph_01.png")


def test_find_v1_source_file_respects_priority_and_fallbacks(tmp_path: Path) -> None:
    v1_root = tmp_path / "v1"
    (v1_root / "sub").mkdir(parents=True)
    (v1_root / "figures").mkdir(parents=True)
    (v1_root / "uploads").mkdir(parents=True)

    # 1. Exact path wins over figures/ and uploads/
    exact = v1_root / "sub" / "exact.png"
    exact.write_bytes(b"exact")
    (v1_root / "figures" / "exact.png").write_bytes(b"fig")
    assert find_v1_source_file(v1_root, Path("sub", "exact.png")) == exact.resolve()

    # 2. figures/<basename> fallback when object_key includes old folder prefix
    fig_base = v1_root / "figures" / "chart.png"
    fig_base.write_bytes(b"chart-bytes")
    assert find_v1_source_file(v1_root, Path("old_dir", "chart.png")) == fig_base.resolve()

    # 3. uploads/<basename> fallback
    up_base = v1_root / "uploads" / "doc.pdf"
    up_base.write_bytes(b"%PDF-1.4")
    assert find_v1_source_file(v1_root, Path("legacy", "doc.pdf")) == up_base.resolve()

    # 4. Root basename fallback
    root_base = v1_root / "loose.jpg"
    root_base.write_bytes(b"jpg-bytes")
    assert find_v1_source_file(v1_root, Path("old", "loose.jpg")) == root_base.resolve()

    # 5. Missing file returns None
    assert find_v1_source_file(v1_root, Path("missing.png")) is None


def test_migrate_single_asset_file_copy_idempotency_missing_and_traversal(tmp_path: Path) -> None:
    v1_root = tmp_path / "v1"
    v113_root = tmp_path / "v113"
    (v1_root / "figures").mkdir(parents=True)
    payload = b"PNG-BINARY-CONTENT-12345"
    expected_sha = hashlib.sha256(payload).hexdigest()
    (v1_root / "figures" / "diagram.png").write_bytes(payload)

    asset = AssetFileRecord(
        asset_id="11111111-1111-4111-8111-111111111111",
        tenant_id="22222222-2222-4222-8222-222222222222",
        object_key="legacy/diagram.png",
        db_sha256="0" * 64,
        db_size_bytes=0,
    )

    # Dry run does not write destination file
    dry_res = migrate_single_asset_file(
        asset=asset,
        v1_root=v1_root,
        v113_media_root=v113_root,
        dry_run=True,
    )
    assert dry_res.status == STATUS_COPIED
    assert dry_res.sha256 == expected_sha
    assert dry_res.size_bytes == len(payload)
    assert not (v113_root / "legacy" / "diagram.png").exists()

    # Real run copies file and preserves bytes/sha256
    apply_res = migrate_single_asset_file(
        asset=asset,
        v1_root=v1_root,
        v113_media_root=v113_root,
        dry_run=False,
    )
    assert apply_res.status == STATUS_COPIED
    dest_file = v113_root / "legacy" / "diagram.png"
    assert dest_file.is_file()
    assert compute_file_sha256_and_size(dest_file) == (expected_sha, len(payload))

    # Re-run is idempotent: ALREADY_SYNCED
    second_res = migrate_single_asset_file(
        asset=asset,
        v1_root=v1_root,
        v113_media_root=v113_root,
        dry_run=False,
    )
    assert second_res.status == STATUS_ALREADY_SYNCED

    # Missing file reports MISSING_ON_DISK
    missing_res = migrate_single_asset_file(
        asset=AssetFileRecord(
            asset_id="33333333-3333-4333-8333-333333333333",
            tenant_id=asset.tenant_id,
            object_key="legacy/not_here.png",
            db_sha256=None,
            db_size_bytes=None,
        ),
        v1_root=v1_root,
        v113_media_root=v113_root,
        dry_run=False,
    )
    assert missing_res.status == STATUS_MISSING_ON_DISK

    # Traversal key reports IO_ERROR without touching disk outside root
    traversal_res = migrate_single_asset_file(
        asset=AssetFileRecord(
            asset_id="44444444-4444-4444-8444-444444444444",
            tenant_id=asset.tenant_id,
            object_key="../../outside.png",
            db_sha256=None,
            db_size_bytes=None,
        ),
        v1_root=v1_root,
        v113_media_root=v113_root,
        dry_run=False,
    )
    assert traversal_res.status == STATUS_IO_ERROR


async def _ensure_postgres_or_skip() -> AsyncEngine:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            has_assets = (
                await conn.execute(text("SELECT to_regclass('public.assets') IS NOT NULL"))
            ).scalar_one()
            if not has_assets:
                await engine.dispose()
                pytest.skip("PostgreSQL public.assets table not available in TEST_DATABASE_URL")
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"PostgreSQL unavailable at TEST_DATABASE_URL: {exc}")
    return engine


def test_run_migration_updates_postgres_assets_sha256_and_size(tmp_path: Path) -> None:
    asyncio.run(_async_run_migration_updates_postgres_assets(tmp_path))


async def _async_run_migration_updates_postgres_assets(tmp_path: Path) -> None:
    engine = await _ensure_postgres_or_skip()
    tenant_id = uuid.uuid4()
    asset_copied_id = uuid.uuid4()
    asset_missing_id = uuid.uuid4()

    v1_root = tmp_path / "v1_pg"
    v113_root = tmp_path / "v113_pg"
    (v1_root / "uploads").mkdir(parents=True)
    file_bytes = b"%PDF-1.7\nhello v1 migration bytes\n"
    expected_sha = hashlib.sha256(file_bytes).hexdigest()
    (v1_root / "uploads" / "exam_01.pdf").write_bytes(file_bytes)

    copied_key = f"test_migrate/{tenant_id}/exam_01.pdf"
    missing_key = f"test_migrate/{tenant_id}/missing_02.pdf"

    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO tenants (id, slug, name, status) "
                    "VALUES (CAST(:tid AS uuid), :slug, :name, 'ACTIVE')"
                ),
                {"tid": str(tenant_id), "slug": f"mig-{tenant_id.hex[:8]}", "name": "Migrate Test"},
            )
            await conn.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            for aid, key in ((asset_copied_id, copied_key), (asset_missing_id, missing_key)):
                await conn.execute(
                    text(
                        """
                        INSERT INTO assets (
                            id, tenant_id, asset_role, object_key, mime_type, sha256, size_bytes, metadata_json
                        )
                        VALUES (
                            CAST(:id AS uuid), CAST(:tid AS uuid), 'RAW_SOURCE', :key,
                            'application/pdf', :sha, 0, CAST(:meta AS jsonb)
                        )
                        """
                    ),
                    {
                        "id": str(aid),
                        "tid": str(tenant_id),
                        "key": key,
                        "sha": "0" * 64,
                        "meta": json.dumps({"legacy_id": f"lib:{aid.hex[:8]}"}),
                    },
                )

        # 1. Dry run leaves DB unchanged
        dry_report = await run_migration(
            database_url=TEST_DATABASE_URL,
            v1_root=v1_root,
            v113_media_root=v113_root,
            dry_run=True,
            tenant_id=str(tenant_id),
        )
        assert dry_report["summary"]["total"] == 2
        assert dry_report["summary"]["copied"] == 1
        assert dry_report["summary"]["missing_on_disk"] == 1
        assert dry_report["summary"]["db_updated"] == 0

        # 2. Apply copies file & updates assets.sha256 + assets.size_bytes
        apply_report = await run_migration(
            database_url=TEST_DATABASE_URL,
            v1_root=v1_root,
            v113_media_root=v113_root,
            dry_run=False,
            tenant_id=str(tenant_id),
        )
        assert apply_report["summary"]["ok"] == 1
        assert apply_report["summary"]["copied"] == 1
        assert apply_report["summary"]["missing_on_disk"] == 1
        assert apply_report["summary"]["db_updated"] == 1

        async with engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            row = (
                await conn.execute(
                    text("SELECT sha256, size_bytes FROM assets WHERE id = CAST(:id AS uuid)"),
                    {"id": str(asset_copied_id)},
                )
            ).fetchone()
            assert row is not None
            assert row[0] == expected_sha
            assert int(row[1]) == len(file_bytes)

        # 3. Re-run reports ALREADY_SYNCED and 0 db updates
        second_report = await run_migration(
            database_url=TEST_DATABASE_URL,
            v1_root=v1_root,
            v113_media_root=v113_root,
            dry_run=False,
            tenant_id=str(tenant_id),
        )
        assert second_report["summary"]["ok"] == 1
        assert second_report["summary"]["already_synced"] == 1
        assert second_report["summary"]["copied"] == 0
        assert second_report["summary"]["db_updated"] == 0
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            await conn.execute(
                text("DELETE FROM assets WHERE tenant_id = CAST(:tid AS uuid)"),
                {"tid": str(tenant_id)},
            )
            await conn.execute(
                text("DELETE FROM tenants WHERE id = CAST(:tid AS uuid)"),
                {"tid": str(tenant_id)},
            )
        await engine.dispose()


def test_cli_writes_json_out_with_mocked_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    json_out = tmp_path / "out" / "report.json"

    async def fake_run_migration(**kwargs: object) -> dict[str, object]:
        return {
            "generated_at": "2026-11-18T00:00:00Z",
            "dry_run": True,
            "v1_root": str(tmp_path),
            "v113_media_root": str(tmp_path / "media"),
            "tenant_id": None,
            "summary": {
                "total": 1,
                "ok": 1,
                "copied": 1,
                "already_synced": 0,
                "missing_on_disk": 0,
                "io_error": 0,
                "db_updated": 0,
                "dry_run": True,
            },
            "items": [],
        }

    monkeypatch.setattr("app.ops.migrate_v1_files.run_migration", fake_run_migration)
    rc = main(
        [
            "--v1-root",
            str(tmp_path),
            "--dry-run",
            "--json-out",
            str(json_out),
        ]
    )
    assert rc == 0
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["summary"]["copied"] == 1
