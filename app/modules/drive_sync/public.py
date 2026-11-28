"""Public entry point of the drive_sync module (A03)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from app.modules.drive_sync.internal.safe_archive import (
    ArchiveEntrySummary,
    ArchiveInspectionResult,
    ArchiveSecurityViolationError,
    SafeArchivePolicy,
    extract_zip_safely,
    inspect_zip,
)

if TYPE_CHECKING:
    from app.modules.drive_sync.internal.auto_ingest import (
        DriveFileOutcome,
        DriveIngestResult,
        fetch_and_ingest_folder,
    )
    from app.modules.drive_sync.internal.content_backfill import BackfillReport, backfill_content_by_dang
    from app.modules.drive_sync.internal.exam_naming import ExamName
    from app.modules.drive_sync.internal.public_drive import PublicDriveClient, PublicDriveEntry
    from app.modules.drive_sync.internal.service import (
        ALLOWED_DRIVE_SCOPES,
        DriveConnectionView,
        DriveFileChange,
        DriveSyncJobView,
        DriveSyncNotFoundError,
        DriveSyncPolicyError,
        DriveSyncValidationError,
        FilePairingView,
        confirm_or_reject_file_pairing,
        connect_google_drive,
        get_drive_connection,
        get_drive_sync_job,
        revoke_drive_connection,
        sync_drive_connection,
        validate_drive_scopes,
    )
    from app.modules.drive_sync.internal.thpt_ingest import (
        ThptIngestReport,
        ThptUnitOutcome,
        ensure_public_drive_connection,
        ingest_thpt_subject,
    )
    from app.modules.drive_sync.internal.thpt_manifest import (
        ALL_DRIVE_ROOTS,
        THPT_EXAM_ROOTS,
        THPT_HSG_FOLDERS,
        THPT_PRIORITY_ROOTS,
        THPT_TOPIC_ROOTS,
        DriveIngestUnit,
        MappedDriveTarget,
        SubjectRootSpec,
        classify_drive_item,
        plan_ingest_units,
    )

_SERVICE_EXPORTS = frozenset(
    {
        "ALLOWED_DRIVE_SCOPES",
        "DriveConnectionView",
        "DriveFileChange",
        "DriveSyncJobView",
        "DriveSyncNotFoundError",
        "DriveSyncPolicyError",
        "DriveSyncValidationError",
        "FilePairingView",
        "confirm_or_reject_file_pairing",
        "connect_google_drive",
        "get_drive_connection",
        "get_drive_sync_job",
        "revoke_drive_connection",
        "sync_drive_connection",
        "validate_drive_scopes",
    }
)


_AUTO_INGEST_EXPORTS = frozenset({"DriveFileOutcome", "DriveIngestResult", "fetch_and_ingest_folder"})
_CONTENT_BACKFILL_EXPORTS = frozenset({"BackfillReport", "backfill_content_by_dang"})
_PUBLIC_DRIVE_EXPORTS = frozenset({"PublicDriveClient", "PublicDriveEntry"})
_EXAM_NAMING_EXPORTS = frozenset({"ExamName", "parse_exam_name"})
_THPT_MANIFEST_EXPORTS = frozenset(
    {
        "ALL_DRIVE_ROOTS",
        "THPT_EXAM_ROOTS",
        "THPT_HSG_FOLDERS",
        "THPT_PRIORITY_ROOTS",
        "THPT_TOPIC_ROOTS",
        "DriveIngestUnit",
        "MappedDriveTarget",
        "SubjectRootSpec",
        "classify_drive_item",
        "plan_ingest_units",
    }
)
_THPT_INGEST_EXPORTS = frozenset(
    {"ThptIngestReport", "ThptUnitOutcome", "ensure_public_drive_connection", "ingest_thpt_subject"}
)


def __getattr__(name: str) -> Any:
    """Lazily load DB service exports so pure-core callers avoid importing ORM models."""
    if name in _CONTENT_BACKFILL_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.content_backfill"), name)
        globals()[name] = value
        return value
    if name in _AUTO_INGEST_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.auto_ingest"), name)
        globals()[name] = value
        return value
    if name in _PUBLIC_DRIVE_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.public_drive"), name)
        globals()[name] = value
        return value
    if name in _EXAM_NAMING_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.exam_naming"), name)
        globals()[name] = value
        return value
    if name in _THPT_MANIFEST_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.thpt_manifest"), name)
        globals()[name] = value
        return value
    if name in _THPT_INGEST_EXPORTS:
        value = getattr(importlib.import_module("app.modules.drive_sync.internal.thpt_ingest"), name)
        globals()[name] = value
        return value
    if name in _SERVICE_EXPORTS:
        service_mod = importlib.import_module("app.modules.drive_sync.internal.service")
        value = getattr(service_mod, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ALLOWED_DRIVE_SCOPES",
    "ArchiveEntrySummary",
    "BackfillReport",
    "ArchiveInspectionResult",
    "ArchiveSecurityViolationError",
    "DriveConnectionView",
    "DriveFileChange",
    "DriveFileOutcome",
    "DriveIngestResult",
    "DriveIngestUnit",
    "DriveSyncJobView",
    "DriveSyncNotFoundError",
    "DriveSyncPolicyError",
    "DriveSyncValidationError",
    "FilePairingView",
    "MappedDriveTarget",
    "PublicDriveClient",
    "PublicDriveEntry",
    "SafeArchivePolicy",
    "SubjectRootSpec",
    "ALL_DRIVE_ROOTS",
    "ExamName",
    "THPT_EXAM_ROOTS",
    "THPT_HSG_FOLDERS",
    "THPT_PRIORITY_ROOTS",
    "THPT_TOPIC_ROOTS",
    "ThptIngestReport",
    "ThptUnitOutcome",
    "backfill_content_by_dang",
    "classify_drive_item",
    "confirm_or_reject_file_pairing",
    "connect_google_drive",
    "ensure_public_drive_connection",
    "extract_zip_safely",
    "fetch_and_ingest_folder",
    "get_drive_connection",
    "get_drive_sync_job",
    "ingest_thpt_subject",
    "inspect_zip",
    "plan_ingest_units",
    "revoke_drive_connection",
    "sync_drive_connection",
    "validate_drive_scopes",
]
