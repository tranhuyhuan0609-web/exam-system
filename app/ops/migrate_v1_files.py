"""Offline V1 -> V11.3 physical media migration & checksum verification CLI.

Usage:
    python -m app.ops.migrate_v1_files \\
        --v1-root /path/to/v1/media \\
        --v113-media-root ./data/media \\
        --dry-run \\
        --json-out ./tmp/migrate_v1_files.json

Design constraints:
- Obeys `.importlinter` contract `ops-is-offline-tooling` (never imports `app.modules.*`,
  `app.infrastructure.*`, or `app.legacy_schema`).
- Windows and Linux path compatible; blocks path traversal (`..`, absolute/drive prefixes,
  NUL bytes, or symlinks escaping `--v1-root` / `--v113-media-root`).
- Idempotent: existing destination files with matching byte size & SHA-256 are skipped on disk
  (`ALREADY_SYNCED`), while stale DB `assets.sha256` / `assets.size_bytes` rows are repaired
  under `set_config('app.current_tenant_id', ..., true)` when `--dry-run` is not set.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings

STATUS_COPIED = "COPIED"
STATUS_ALREADY_SYNCED = "ALREADY_SYNCED"
STATUS_MISSING_ON_DISK = "MISSING_ON_DISK"
STATUS_IO_ERROR = "IO_ERROR"

_CHUNK_SIZE = 65536
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


@dataclass(slots=True)
class AssetFileRecord:
    asset_id: str
    tenant_id: str
    object_key: str
    db_sha256: str | None
    db_size_bytes: int | None


@dataclass(slots=True)
class AssetMigrationResult:
    asset_id: str
    tenant_id: str
    object_key: str
    status: str
    src_path: str | None = None
    dest_path: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    db_updated: bool = False
    error: str | None = None


def normalize_async_database_url(database_url: str) -> str:
    raw = (database_url or "").strip()
    if raw.startswith("postgres://"):
        return "postgresql+asyncpg://" + raw[len("postgres://") :]
    if raw.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw[len("postgresql://") :]
    return raw


def resolve_safe_relative_key(object_key: str) -> Path | None:
    """Validate an asset `object_key` and return a safe relative `Path` or `None`.

    Rejects empty keys, NUL bytes, leading slashes/backslashes, Windows drive prefixes,
    UNC prefixes, and any `..` segment across both Windows and POSIX separators.
    """
    if not isinstance(object_key, str):
        return None
    raw = object_key.strip()
    if not raw or "\x00" in raw:
        return None
    if raw.startswith("/") or raw.startswith("\\") or _DRIVE_PREFIX_RE.match(raw):
        return None

    posix_norm = raw.replace("\\", "/")
    parts: list[str] = []
    for segment in posix_norm.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            return None
        if ":" in segment:
            return None
        parts.append(segment)

    if not parts:
        return None
    return Path(*PurePosixPath("/".join(parts)).parts)


def _is_within_root(candidate: Path, root_resolved: Path) -> Path | None:
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    try:
        if resolved == root_resolved or not resolved.is_relative_to(root_resolved):
            return None
    except ValueError:
        return None
    return resolved


def find_v1_source_file(v1_root: Path, rel_key: Path) -> Path | None:
    """Locate an existing file inside `v1_root` following documented fallback order."""
    v1_root_resolved = v1_root.resolve()
    basename = rel_key.name

    candidates: list[Path] = [
        v1_root_resolved / rel_key,
        v1_root_resolved / "figures" / rel_key,
        v1_root_resolved / "uploads" / rel_key,
        v1_root_resolved / "figures" / basename,
        v1_root_resolved / "uploads" / basename,
        v1_root_resolved / basename,
    ]

    seen: set[Path] = set()
    for cand in candidates:
        resolved = _is_within_root(cand, v1_root_resolved)
        if resolved is None or resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def compute_file_sha256_and_size(path: Path) -> tuple[str, int]:
    """Compute real lowercase hex SHA-256 digest and byte size from disk bytes."""
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
    return hasher.hexdigest(), total


def migrate_single_asset_file(
    *,
    asset: AssetFileRecord,
    v1_root: Path,
    v113_media_root: Path,
    dry_run: bool,
) -> AssetMigrationResult:
    """Verify/copy a single V1 asset file to V11.3 storage without touching the DB."""
    rel_key = resolve_safe_relative_key(asset.object_key)
    if rel_key is None:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_IO_ERROR,
            error="Unsafe object_key (path traversal or absolute/drive prefix rejected)",
        )

    dest_root_resolved = v113_media_root.resolve()
    dest_candidate = dest_root_resolved / rel_key
    dest_resolved = _is_within_root(dest_candidate, dest_root_resolved)
    if dest_resolved is None:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_IO_ERROR,
            error="Resolved destination escaped --v113-media-root",
        )

    src_file = find_v1_source_file(v1_root, rel_key)
    if src_file is None:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_MISSING_ON_DISK,
            dest_path=str(dest_resolved),
            error="Source file not found under --v1-root or fallback subdirectories",
        )

    try:
        src_sha256, src_size = compute_file_sha256_and_size(src_file)
    except OSError as exc:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_IO_ERROR,
            src_path=str(src_file),
            dest_path=str(dest_resolved),
            error=f"Failed reading source file: {exc}",
        )

    try:
        if dest_resolved.exists() and dest_resolved.is_file():
            if dest_resolved.stat().st_size == src_size:
                dest_sha256, _ = compute_file_sha256_and_size(dest_resolved)
                if dest_sha256 == src_sha256:
                    return AssetMigrationResult(
                        asset_id=asset.asset_id,
                        tenant_id=asset.tenant_id,
                        object_key=asset.object_key,
                        status=STATUS_ALREADY_SYNCED,
                        src_path=str(src_file),
                        dest_path=str(dest_resolved),
                        sha256=src_sha256,
                        size_bytes=src_size,
                    )
    except OSError as exc:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_IO_ERROR,
            src_path=str(src_file),
            dest_path=str(dest_resolved),
            error=f"Failed inspecting destination file: {exc}",
        )

    if dry_run:
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_COPIED,
            src_path=str(src_file),
            dest_path=str(dest_resolved),
            sha256=src_sha256,
            size_bytes=src_size,
        )

    tmp_path: Path | None = None
    try:
        dest_resolved.parent.mkdir(parents=True, exist_ok=True)
        if src_file.resolve() != dest_resolved:
            tmp_path = dest_resolved.parent / f".migrate-{uuid.uuid4().hex}.tmp"
            shutil.copyfile(src_file, tmp_path)
            os.replace(tmp_path, dest_resolved)
            tmp_path = None
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return AssetMigrationResult(
            asset_id=asset.asset_id,
            tenant_id=asset.tenant_id,
            object_key=asset.object_key,
            status=STATUS_IO_ERROR,
            src_path=str(src_file),
            dest_path=str(dest_resolved),
            error=f"Failed copying file to destination: {exc}",
        )

    return AssetMigrationResult(
        asset_id=asset.asset_id,
        tenant_id=asset.tenant_id,
        object_key=asset.object_key,
        status=STATUS_COPIED,
        src_path=str(src_file),
        dest_path=str(dest_resolved),
        sha256=src_sha256,
        size_bytes=src_size,
    )


async def _set_tenant_rls(conn: AsyncConnection, tenant_id: str) -> None:
    await conn.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )


async def fetch_legacy_assets(
    conn: AsyncConnection, *, tenant_id: str | None = None
) -> list[AssetFileRecord]:
    """Load `assets` rows tagged with `metadata_json ? 'legacy_id'`."""
    records: list[AssetFileRecord] = []
    seen_ids: set[str] = set()

    if tenant_id is not None:
        await _set_tenant_rls(conn, tenant_id)
        res = await conn.execute(
            text(
                """
                SELECT id::text, tenant_id::text, object_key, sha256, size_bytes
                FROM assets
                WHERE metadata_json ? 'legacy_id'
                  AND tenant_id = CAST(:tid AS uuid)
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"tid": tenant_id},
        )
        for row in res.fetchall():
            aid = str(row[0])
            if aid not in seen_ids:
                seen_ids.add(aid)
                records.append(
                    AssetFileRecord(
                        asset_id=aid,
                        tenant_id=str(row[1]),
                        object_key=str(row[2] or ""),
                        db_sha256=str(row[3]) if row[3] is not None else None,
                        db_size_bytes=int(row[4]) if row[4] is not None else None,
                    )
                )
        return records

    res = await conn.execute(
        text(
            """
            SELECT id::text, tenant_id::text, object_key, sha256, size_bytes
            FROM assets
            WHERE metadata_json ? 'legacy_id'
            ORDER BY created_at ASC, id ASC
            """
        )
    )
    rows = res.fetchall()
    if rows:
        for row in rows:
            aid = str(row[0])
            if aid not in seen_ids:
                seen_ids.add(aid)
                records.append(
                    AssetFileRecord(
                        asset_id=aid,
                        tenant_id=str(row[1]),
                        object_key=str(row[2] or ""),
                        db_sha256=str(row[3]) if row[3] is not None else None,
                        db_size_bytes=int(row[4]) if row[4] is not None else None,
                    )
                )
        return records

    # Fallback when connected with a non-bypassrls role: iterate active tenants.
    tenant_rows = await conn.execute(text("SELECT id::text FROM tenants ORDER BY created_at ASC"))
    for (tid,) in tenant_rows.fetchall():
        await _set_tenant_rls(conn, str(tid))
        t_res = await conn.execute(
            text(
                """
                SELECT id::text, tenant_id::text, object_key, sha256, size_bytes
                FROM assets
                WHERE metadata_json ? 'legacy_id'
                ORDER BY created_at ASC, id ASC
                """
            )
        )
        for row in t_res.fetchall():
            aid = str(row[0])
            if aid not in seen_ids:
                seen_ids.add(aid)
                records.append(
                    AssetFileRecord(
                        asset_id=aid,
                        tenant_id=str(row[1]),
                        object_key=str(row[2] or ""),
                        db_sha256=str(row[3]) if row[3] is not None else None,
                        db_size_bytes=int(row[4]) if row[4] is not None else None,
                    )
                )
    return records


async def run_migration(
    *,
    database_url: str,
    v1_root: Path,
    v113_media_root: Path,
    dry_run: bool,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Execute physical file migration and synchronize `assets.sha256` & `assets.size_bytes`."""
    async_url = normalize_async_database_url(database_url)
    engine = create_async_engine(async_url, poolclass=NullPool)
    results: list[AssetMigrationResult] = []
    db_updated_count = 0

    try:
        async with engine.begin() as conn:
            assets = await fetch_legacy_assets(conn, tenant_id=tenant_id)

        for asset in assets:
            item = migrate_single_asset_file(
                asset=asset,
                v1_root=v1_root,
                v113_media_root=v113_media_root,
                dry_run=dry_run,
            )

            if (
                not dry_run
                and item.status in (STATUS_COPIED, STATUS_ALREADY_SYNCED)
                and item.sha256 is not None
                and item.size_bytes is not None
            ):
                needs_db_update = (
                    (asset.db_sha256 or "").strip().lower() != item.sha256.lower()
                    or asset.db_size_bytes != item.size_bytes
                )
                if needs_db_update:
                    try:
                        async with engine.begin() as uconn:
                            await _set_tenant_rls(uconn, asset.tenant_id)
                            await uconn.execute(
                                text(
                                    """
                                    UPDATE assets
                                    SET sha256 = :sha256, size_bytes = :size_bytes
                                    WHERE id = CAST(:id AS uuid)
                                      AND tenant_id = CAST(:tid AS uuid)
                                    """
                                ),
                                {
                                    "sha256": item.sha256,
                                    "size_bytes": int(item.size_bytes),
                                    "id": asset.asset_id,
                                    "tid": asset.tenant_id,
                                },
                            )
                        item.db_updated = True
                        db_updated_count += 1
                    except Exception as exc:  # noqa: BLE001
                        item.status = STATUS_IO_ERROR
                        item.error = f"DB update failed: {exc}"

            results.append(item)
    finally:
        await engine.dispose()

    copied = sum(1 for r in results if r.status == STATUS_COPIED)
    already_synced = sum(1 for r in results if r.status == STATUS_ALREADY_SYNCED)
    missing_on_disk = sum(1 for r in results if r.status == STATUS_MISSING_ON_DISK)
    io_error = sum(1 for r in results if r.status == STATUS_IO_ERROR)
    ok_total = copied + already_synced

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "dry_run": bool(dry_run),
        "v1_root": str(v1_root.resolve()),
        "v113_media_root": str(v113_media_root.resolve()),
        "tenant_id": tenant_id,
        "summary": {
            "total": len(results),
            "ok": ok_total,
            "copied": copied,
            "already_synced": already_synced,
            "missing_on_disk": missing_on_disk,
            "io_error": io_error,
            "db_updated": db_updated_count,
            "dry_run": bool(dry_run),
        },
        "items": [asdict(r) for r in results],
    }


def _print_console_report(report: dict[str, Any]) -> None:
    s = report["summary"]
    mode = "DRY-RUN" if report["dry_run"] else "APPLY"
    print(f"[migrate_v1_files] mode={mode}")
    print(f"  v1_root         : {report['v1_root']}")
    print(f"  v113_media_root : {report['v113_media_root']}")
    print(f"  TOTAL           : {s['total']}")
    print(f"  OK              : {s['ok']}")
    print(f"  COPIED          : {s['copied']}")
    print(f"  ALREADY_SYNCED  : {s['already_synced']}")
    print(f"  MISSING_ON_DISK : {s['missing_on_disk']}")
    print(f"  IO_ERROR        : {s['io_error']}")
    print(f"  DB_UPDATED      : {s['db_updated']}")


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    default_media_root = Path(settings.data_dir) / "media"

    parser = argparse.ArgumentParser(
        description="Migrate/verify physical V1 media files to V11.3 media root and sync asset checksums.",
    )
    parser.add_argument(
        "--database-url",
        default=settings.database_url,
        help="PostgreSQL database URL (defaults to Settings().database_url)",
    )
    parser.add_argument(
        "--v1-root",
        required=True,
        type=Path,
        help="Directory containing V1 media files (figures/, uploads/, or object_key subpaths)",
    )
    parser.add_argument(
        "--v113-media-root",
        default=default_media_root,
        type=Path,
        help="Target V11.3 media root directory (defaults to Path(settings.data_dir) / 'media')",
    )
    parser.add_argument(
        "--tenant-id",
        default=None,
        help="Optional UUID tenant filter & RLS context",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect and report without writing files or updating the database",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write full JSON report",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.tenant_id is not None:
        args.tenant_id = str(uuid.UUID(args.tenant_id))

    report = asyncio.run(
        run_migration(
            database_url=args.database_url,
            v1_root=args.v1_root,
            v113_media_root=args.v113_media_root,
            dry_run=args.dry_run,
            tenant_id=args.tenant_id,
        )
    )
    _print_console_report(report)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return 1 if report["summary"]["io_error"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
