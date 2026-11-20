"""W0.6 / TASK-23 Idempotent Legacy-to-V11.3 Batched Backfill Runner.

Executes offline data migration from ``legacy_*`` (or pre-rename legacy) tables
into V11.3 modular monolith tables in the strict dependency order mandated by
``docs/architecture/BACKFILL_MAP.md`` section 6:

    assets -> sources -> taxonomy -> curriculum -> content -> questions -> dedup -> assessments

Boundary rule (`.importlinter` contract ``ops-is-offline-tooling``):
this module MUST NEVER import ``app.db``, ``app.models``, or ``app.modules.*``.
All database access goes strictly through caller-supplied or URL-created SQLAlchemy
``AsyncSession`` / ``AsyncConnection`` objects with parameterized SQL statements.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.ops.backfill_mapper import (
    BackfillMappingError,
    BatchReconciliationReport,
    compute_batch_reconciliation_report,
    format_legacy_stable_code,
    map_legacy_difficulty,
    map_legacy_library_kind,
    map_legacy_question_type,
    resolve_legacy_five_axis_state,
)

DEFAULT_SYSTEM_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")
DEFAULT_BATCH_SIZE = 500
STAGE_ORDER: tuple[str, ...] = (
    "assets",
    "sources",
    "taxonomy",
    "curriculum",
    "content",
    "questions",
    "dedup",
    "assessments",
)

_BACKFILL_UUID_NAMESPACE = uuid.UUID("7f3b9a10-6f2e-4c11-9b6a-11d8a8120001")
_WHITESPACE_RE = re.compile(r"\s+")
_SUBSCRIPT_TRANSLATION = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_CHEM_OR_NUMERIC_TOKEN_RE = re.compile(
    r"(?P<chem>(?:[A-Z][a-z]?\d*|\([A-Za-z0-9]+\)\d+|\[[A-Za-z0-9\(\)]+\]\d*)"
    r"(?:[A-Z][a-z]?\d*|\([A-Za-z0-9]+\)\d*)+|[A-Z][a-z]?\d+)"
    r"|(?P<math_sub>[A-Za-z]_\{?\d+\}?)"
    r"|(?P<num>(?<![A-Za-z_\\0-9])\d+(?:[.,]\d+)?)"
)
_LTREE_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]+")
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9-]+")


@dataclass(frozen=True)
class StageExecutionStats:
    stage: str
    source_count: int
    inserted_count: int
    existing_count: int
    skipped_count: int
    skipped_reasons: dict[str, str] = field(default_factory=dict)
    reconciliation: BatchReconciliationReport | None = None
    batches_executed: int = 0
    executed: bool = True


@dataclass(frozen=True)
class BackfillExecutionSummary:
    tenant_id: uuid.UUID
    batch_size: int
    stages: tuple[StageExecutionStats, ...]
    total_source_rows: int
    total_inserted_rows: int
    total_existing_rows: int
    total_skipped_rows: int
    all_balanced: bool
    is_second_pass_zero_inserts: bool

    def stage_map(self) -> dict[str, StageExecutionStats]:
        return {s.stage: s for s in self.stages}


def _det_uuid(scope: str, key: str | int) -> uuid.UUID:
    return uuid.uuid5(_BACKFILL_UUID_NAMESPACE, f"{scope}:{key}")


def _normalize_unicode_preserve_case(raw: str) -> str:
    nfc = unicodedata.normalize("NFC", raw or "")
    nfc = nfc.replace("\u2212", "-").replace("\u2013", "-")
    nfc = nfc.translate(_SUBSCRIPT_TRANSLATION)
    return _WHITESPACE_RE.sub(" ", nfc).strip()


def compute_nfc_content_hash(stem_md: str, options_md: Sequence[str] = ()) -> str:
    """Compute SHA-256 content hash after Unicode NFC normalization (A08 parity)."""
    norm_stem = _normalize_unicode_preserve_case(stem_md).lower()
    norm_opts = sorted(_normalize_unicode_preserve_case(opt).lower() for opt in options_md)
    canonical = f"{norm_stem}||{'|'.join(norm_opts)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_nfc_structural_hash(stem_md: str, options_md: Sequence[str] = ()) -> str:
    """Compute SHA-256 structural hash replacing numbers with <num> while keeping chemistry."""

    def _struct_norm(text_val: str) -> str:
        cased = _normalize_unicode_preserve_case(text_val)

        def _repl(match: re.Match[str]) -> str:
            if match.group("chem") is not None:
                return match.group("chem")
            if match.group("math_sub") is not None:
                return match.group("math_sub")
            return "<NUM>"

        return _CHEM_OR_NUMERIC_TOKEN_RE.sub(_repl, cased).lower()

    struct_stem = _struct_norm(stem_md)
    struct_opts = sorted(_struct_norm(opt) for opt in options_md)
    canonical = f"{struct_stem}||{'|'.join(struct_opts)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _to_ltree_label(raw: str, fallback: str) -> str:
    deacc = unicodedata.normalize("NFD", (raw or "").replace("đ", "d").replace("Đ", "D"))
    ascii_only = "".join(ch for ch in deacc if unicodedata.category(ch) != "Mn")
    cleaned = _LTREE_CLEAN_RE.sub("_", ascii_only).strip("_")
    if not cleaned:
        return fallback
    return cleaned[:48]


def _to_slug(raw: str, fallback: str) -> str:
    deacc = unicodedata.normalize("NFD", (raw or "").replace("đ", "d").replace("Đ", "D"))
    ascii_only = "".join(ch for ch in deacc if unicodedata.category(ch) != "Mn").lower()
    cleaned = _SLUG_CLEAN_RE.sub("-", ascii_only).strip("-")
    return (cleaned or fallback)[:200]


def _sha256_text(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def _quote_ident(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


async def _set_tenant_rls(conn: AsyncSession | AsyncConnection, tenant_id: uuid.UUID) -> None:
    await conn.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )


async def _table_columns(conn: AsyncSession | AsyncConnection, table_name: str) -> set[str]:
    result = await conn.execute(
        text(
            """
            SELECT c.column_name
            FROM information_schema.columns c
            WHERE c.table_schema = current_schema()
              AND c.table_name = :tname
            """
        ),
        {"tname": table_name},
    )
    return {str(r[0]) for r in result.fetchall()}


async def _pick_legacy_table(
    conn: AsyncSession | AsyncConnection,
    candidates: Sequence[str],
    required_cols: set[str],
) -> str | None:
    for table_name in candidates:
        cols = await _table_columns(conn, table_name)
        if cols and required_cols.issubset(cols):
            return _quote_ident(table_name)
    return None


async def _target_ready(
    conn: AsyncSession | AsyncConnection,
    table_name: str,
    required_cols: set[str],
) -> bool:
    cols = await _table_columns(conn, table_name)
    return bool(cols) and required_cols.issubset(cols)


def _norm_subject_token(raw: str | None) -> str:
    if not raw:
        return ""
    deacc = unicodedata.normalize("NFD", raw.replace("đ", "d").replace("Đ", "D"))
    ascii_low = "".join(ch for ch in deacc if unicodedata.category(ch) != "Mn").lower().strip()
    if any(k in ascii_low for k in ("toan", "math")):
        return "MATH"
    if any(k in ascii_low for k in ("vat li", "vat ly", "phys")):
        return "PHYSICS"
    if any(k in ascii_low for k in ("hoa", "chem")):
        return "CHEMISTRY"
    if any(k in ascii_low for k in ("sinh", "bio")):
        return "BIOLOGY"
    return ascii_low.upper()


async def _run_assets_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
) -> StageExecutionStats:
    if not await _target_ready(conn, "assets", {"id", "tenant_id", "asset_role", "object_key"}):
        return StageExecutionStats(
            stage="assets", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    records: list[tuple[str, str, str, str, int, dict[str, Any]]] = []
    # 1) Legacy questions image_path -> FIGURE_CROP
    q_table = await _pick_legacy_table(conn, ("legacy_questions", "questions"), {"id", "content", "image_path"})
    if q_table:
        res = await conn.execute(text(f"SELECT id, image_path FROM {q_table} ORDER BY id"))
        for qid, img_path in res.fetchall():
            if img_path and str(img_path).strip():
                key = str(img_path).strip()[:512]
                records.append(
                    (
                        f"qimg:{qid}",
                        "FIGURE_CROP",
                        key,
                        "image/png",
                        0,
                        {"legacy_id": f"qimg:{qid}", "legacy_question_id": str(qid)},
                    )
                )

    # 2) Legacy crawled_questions images JSONB -> FIGURE_CROP
    cq_table = await _pick_legacy_table(conn, ("legacy_crawled_questions", "crawled_questions"), {"id", "images"})
    if cq_table:
        res = await conn.execute(text(f"SELECT id, images FROM {cq_table} ORDER BY id"))
        for cqid, images in res.fetchall():
            if isinstance(images, list):
                for idx, entry in enumerate(images):
                    if isinstance(entry, dict) and entry.get("key"):
                        key = str(entry["key"]).strip()[:512]
                        if key:
                            records.append(
                                (
                                    f"cqimg:{cqid}:{idx}",
                                    "FIGURE_CROP",
                                    key,
                                    "image/png",
                                    0,
                                    {"legacy_id": f"cqimg:{cqid}:{idx}"},
                                )
                            )

    # 3) Legacy library_documents storage_key (RAW_SOURCE) and preview_storage_key (PREVIEW_PDF)
    lib_table = await _pick_legacy_table(conn, ("legacy_library_documents", "library_documents"), {"id", "storage_key"})
    if lib_table:
        cols = await _table_columns(conn, lib_table)
        prev_expr = "preview_storage_key" if "preview_storage_key" in cols else "NULL"
        chk_expr = "checksum" if "checksum" in cols else "NULL"
        mime_expr = "mime" if "mime" in cols else "'application/pdf'"
        size_expr = "size" if "size" in cols else "0"
        res = await conn.execute(
            text(
                f"SELECT id, storage_key, {prev_expr}, {chk_expr}, "
                f"{mime_expr}, {size_expr} FROM {lib_table} ORDER BY id"
            )
        )
        for doc_id, s_key, prev_key, chk, mime, size in res.fetchall():
            if s_key and str(s_key).strip():
                records.append(
                    (
                        f"libraw:{doc_id}",
                        "RAW_SOURCE",
                        str(s_key).strip()[:512],
                        str(mime or "application/pdf")[:120],
                        max(0, int(size or 0)),
                        {"legacy_id": f"libraw:{doc_id}", "legacy_checksum": chk},
                    )
                )
            if prev_key and str(prev_key).strip():
                records.append(
                    (
                        f"libprev:{doc_id}",
                        "PREVIEW_PDF",
                        str(prev_key).strip()[:512],
                        "application/pdf",
                        0,
                        {"legacy_id": f"libprev:{doc_id}"},
                    )
                )

    seen_keys: set[str] = set()
    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    for start in range(0, len(records), batch_size):
        chunk = records[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for legacy_id, role, obj_key, mime, size_bytes, meta in chunk:
            source_ids.append(legacy_id)
            if obj_key in seen_keys:
                skipped_reasons[legacy_id] = "DUPLICATE_OBJECT_KEY_IN_SOURCE"
                continue
            seen_keys.add(obj_key)
            aid = _det_uuid(f"{tenant_id}:asset", obj_key)
            sha = str(meta.get("legacy_checksum") or "")
            if len(sha) != 64:
                sha = _sha256_text(obj_key)
            ins = await conn.execute(
                text(
                    """
                    INSERT INTO assets (
                        id, tenant_id, asset_role, object_key, mime_type, sha256, size_bytes, metadata_json
                    )
                    VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), :role, :okey, :mime, :sha, :sz, CAST(:meta AS jsonb))
                    ON CONFLICT (object_key) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(aid),
                    "tid": str(tenant_id),
                    "role": role,
                    "okey": obj_key,
                    "mime": mime,
                    "sha": sha,
                    "sz": size_bytes,
                    "meta": json.dumps(meta, ensure_ascii=False),
                },
            )
            if ins.fetchone() is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(legacy_id)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="assets",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


async def _run_sources_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
) -> StageExecutionStats:
    if not await _target_ready(conn, "sources", {"id", "tenant_id", "source_type", "name", "rights_status"}):
        return StageExecutionStats(
            stage="sources", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    site_rows: list[tuple[str, str, dict[str, Any]]] = []
    cs_table = await _pick_legacy_table(conn, ("legacy_crawler_sites", "crawler_sites"), {"site_id", "name", "config"})
    if cs_table:
        res = await conn.execute(text(f"SELECT site_id, name, config FROM {cs_table} ORDER BY site_id"))
        for sid, name, cfg in res.fetchall():
            site_rows.append((str(sid), str(name or sid), cfg if isinstance(cfg, dict) else {}))

    lib_rows: list[tuple[Any, ...]] = []
    lib_table = await _pick_legacy_table(
        conn, ("legacy_library_documents", "library_documents"), {"id", "title", "source", "storage_key"}
    )
    if lib_table:
        cols = await _table_columns(conn, lib_table)
        sf_expr = "source_file_id" if "source_file_id" in cols else "NULL"
        chk_expr = "checksum" if "checksum" in cols else "NULL"
        mime_expr = "mime" if "mime" in cols else "'application/pdf'"
        res = await conn.execute(
            text(
                f"SELECT id, title, source, {sf_expr}, storage_key, "
                f"{chk_expr}, {mime_expr} FROM {lib_table} ORDER BY id"
            )
        )
        lib_rows = list(res.fetchall())

    # Default upload/library source anchor for library_documents
    default_lib_src_id = _det_uuid(f"{tenant_id}:source", "legacy-library-default")
    if lib_rows:
        await _set_tenant_rls(conn, tenant_id)
        await conn.execute(
            text(
                """
                INSERT INTO sources (
                    id, tenant_id, source_type, name, adapter_key, config_json, rights_status, policy_status
                )
                VALUES (
                    CAST(:id AS uuid), CAST(:tid AS uuid), 'MANUAL_UPLOAD', :name,
                    'legacy_library', CAST(:cfg AS jsonb), 'PENDING_REVIEW', 'ACTIVE'
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "id": str(default_lib_src_id),
                "tid": str(tenant_id),
                "name": "Legacy Library Documents",
                "cfg": json.dumps({"legacy_id": "default_library"}),
            },
        )

    for start in range(0, len(site_rows), batch_size):
        chunk = site_rows[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for sid, name, cfg in chunk:
            lid = f"site:{sid}"
            source_ids.append(lid)
            src_uuid = _det_uuid(f"{tenant_id}:source", sid)
            ins = await conn.execute(
                text(
                    """
                    INSERT INTO sources (
                        id, tenant_id, source_type, name, adapter_key, config_json, rights_status, policy_status
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), 'WEB_CRAWLER', :name,
                        :akey, CAST(:cfg AS jsonb), 'PENDING_REVIEW', 'ACTIVE'
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(src_uuid),
                    "tid": str(tenant_id),
                    "name": name[:255],
                    "akey": sid[:80],
                    "cfg": json.dumps({"legacy_site_id": sid, **cfg}, ensure_ascii=False),
                },
            )
            if ins.fetchone() is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    docs_ready = await _target_ready(
        conn, "source_documents", {"id", "tenant_id", "source_id", "external_id"}
    ) and await _target_ready(
        conn, "document_versions", {"id", "tenant_id", "source_document_id", "raw_asset_id", "checksum_sha256"}
    )
    if docs_ready:
        for start in range(0, len(lib_rows), batch_size):
            lib_chunk = lib_rows[start : start + batch_size]
            batches += 1
            await _set_tenant_rls(conn, tenant_id)
            for doc_id, title, src_label, sf_id, s_key, chk, mime in lib_chunk:
                lid = f"libdoc:{doc_id}"
                source_ids.append(lid)
                if not s_key or not str(s_key).strip():
                    skipped_reasons[lid] = "MISSING_STORAGE_KEY"
                    continue
                asset_id = _det_uuid(f"{tenant_id}:asset", str(s_key).strip()[:512])
                src_uuid = default_lib_src_id
                if src_label and str(src_label).startswith("drive:"):
                    src_uuid = _det_uuid(f"{tenant_id}:source", f"drive:{src_label}")
                    await conn.execute(
                        text(
                            """
                            INSERT INTO sources (
                                id, tenant_id, source_type, name, adapter_key, config_json, rights_status, policy_status
                            )
                            VALUES (
                                CAST(:id AS uuid), CAST(:tid AS uuid), 'GOOGLE_DRIVE', :name,
                                'google_drive', CAST(:cfg AS jsonb), 'PENDING_REVIEW', 'ACTIVE'
                            )
                            ON CONFLICT (id) DO NOTHING
                            """
                        ),
                        {
                            "id": str(src_uuid),
                            "tid": str(tenant_id),
                            "name": str(src_label)[:255],
                            "cfg": json.dumps({"legacy_source": str(src_label)}),
                        },
                    )

                sdoc_uuid = _det_uuid(f"{tenant_id}:source_doc", doc_id)
                ext_id = str(sf_id).strip()[:255] if sf_id else f"LEG-LIB-{doc_id}"
                ins_sd = await conn.execute(
                    text(
                        """
                        INSERT INTO source_documents (
                            id, tenant_id, source_id, external_id, title, mime_type,
                            acquisition_status, rights_status, inferred_metadata_json
                        )
                        VALUES (
                            CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:sid AS uuid), :ext, :title, :mime,
                            'NORMALIZED', 'PENDING_REVIEW', CAST(:meta AS jsonb)
                        )
                        ON CONFLICT (source_id, external_id) DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "id": str(sdoc_uuid),
                        "tid": str(tenant_id),
                        "sid": str(src_uuid),
                        "ext": ext_id,
                        "title": (title or f"Document {doc_id}")[:500],
                        "mime": str(mime or "application/pdf")[:120],
                        "meta": json.dumps({"legacy_id": int(doc_id)}),
                    },
                )
                row_sd = ins_sd.fetchone()
                actual_sd_id = str(row_sd[0]) if row_sd is not None else None
                if actual_sd_id is None:
                    lookup = await conn.execute(
                        text(
                            "SELECT id FROM source_documents "
                            "WHERE source_id = CAST(:sid AS uuid) AND external_id = :ext"
                        ),
                        {"sid": str(src_uuid), "ext": ext_id},
                    )
                    actual_sd_id = str(lookup.scalar_one())

                sha = str(chk or "")
                if len(sha) != 64:
                    sha = _sha256_text(str(s_key))
                dver_uuid = _det_uuid(f"{tenant_id}:doc_ver", f"{doc_id}:1")
                ins_dv = await conn.execute(
                    text(
                        """
                        INSERT INTO document_versions (
                            id, tenant_id, source_document_id, version_no, raw_asset_id, checksum_sha256
                        )
                        VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:sdid AS uuid), 1, CAST(:aid AS uuid), :sha)
                        ON CONFLICT (source_document_id, version_no) DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "id": str(dver_uuid),
                        "tid": str(tenant_id),
                        "sdid": actual_sd_id,
                        "aid": str(asset_id),
                        "sha": sha,
                    },
                )
                row_dv = ins_dv.fetchone()
                if row_sd is not None or row_dv is not None:
                    inserted += 1
                else:
                    existing += 1
                migrated_ids.append(lid)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="sources",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


SECTION_OF_ITEM_TYPE: dict[str, str] = {
    "SINGLE_CHOICE": "PART_I_MCQ",
    "CLUSTER_TRUE_FALSE": "PART_II_TF4",
    "SHORT_NUMERIC": "PART_III_SHORT",
    "ESSAY": "PART_IV_ESSAY",
}
SECTION_RANK: dict[str, int] = {"PART_I_MCQ": 0, "PART_II_TF4": 1, "PART_III_SHORT": 2, "PART_IV_ESSAY": 3}
# THPTQG 2025+ points per question (scoring_scheme THPTQG_2025_DEFAULT): part I 0.25; part II up to 1.0 for 4 right
# statements; part III 0.5 in Maths and 0.25 in the natural sciences; an essay keeps the points V1 gave it.
POINTS_MCQ = Decimal("0.25")
POINTS_TF4 = Decimal("1.00")
POINTS_SHORT_DEFAULT = Decimal("0.25")
POINTS_SHORT_BY_SUBJECT: dict[str, Decimal] = {"MATH": Decimal("0.50")}
POINTS_ESSAY_DEFAULT = Decimal("1.00")
CLEARED_RIGHTS: frozenset[str] = frozenset({"OWNED", "LICENSED", "ALLOWED_DERIVATIVE"})
SHORT_NUMERIC_MAX_CHARS = 4
_PLAIN_DECIMAL_RE = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")
_AMBIGUOUS_GROUPING_RE = re.compile(r"-?[1-9][0-9]{0,2}[.,][0-9]{3}")
_GRADE_IN_NAME_RE = re.compile(r"(?:l[oớ]p|grade)\s*(10|11|12)\b|\b(10|11|12)\b", re.IGNORECASE)
_VERIFIED_LEGACY_CONTENT_STATUSES: frozenset[str] = frozenset({"PUBLISHED"})  # V1: PENDING_REVIEW / PUBLISHED / HIDDEN

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillOptions:
    """Explicit operator decisions. Every default is fail-closed: nothing is trusted and nothing is published."""

    # Origins the operator declares lawful: "AUTHORED" (the default already grants OWNED), "ALL", or source names /
    # crawl sites matched against `source_type`, `origin_type` and the host of `source_url` (case-insensitive).
    trusted_rights_origins: frozenset[str] = frozenset()
    # Publish only rows that are VERIFIED and rights-cleared (and pass the V11.3 publish gates).
    auto_publish_cleared: bool = False
    # A legacy `is_verified` row with an `answer_source` counts as VERIFIED.
    trust_legacy_verified: bool = False
    # Why those flags are used; required by the CLI and kept in the rationale of every question.
    audit_reason: str | None = None

    def trusts(self, *, origin_type: Any = None, source_type: Any = None, source_url: Any = None) -> bool:
        if not self.trusted_rights_origins:
            return False
        if "ALL" in self.trusted_rights_origins:
            return True
        names = {str(origin_type or "").strip().upper(), str(source_type or "").strip().upper()} - {""}
        url = str(source_url or "").lower()
        for token in self.trusted_rights_origins:
            if token in names:
                return True
            if token != "AUTHORED" and token.lower() in url:
                return True
        return False

    def describe(self) -> dict[str, Any]:
        return {
            "trusted_rights_origins": sorted(self.trusted_rights_origins),
            "auto_publish_cleared": self.auto_publish_cleared,
            "trust_legacy_verified": self.trust_legacy_verified,
            "audit_reason": self.audit_reason,
        }

    @property
    def is_fail_closed(self) -> bool:
        return not (self.trusted_rights_origins or self.auto_publish_cleared or self.trust_legacy_verified)


def _scope_for(tenant_id: uuid.UUID) -> str:
    """The system tenant holds the shared library (SYSTEM_PUBLIC); a school's own import stays TENANT_PRIVATE."""
    return "SYSTEM_PUBLIC" if tenant_id == DEFAULT_SYSTEM_TENANT_ID else "TENANT_PRIVATE"


async def _load_alias_map(conn: AsyncSession | AsyncConnection, tenant_id: uuid.UUID) -> dict[str, str]:
    """`leg-cat-<id>` / `leg-ku-<id>` -> the taxonomy node the taxonomy stage made for that legacy row."""
    if not await _target_ready(conn, "taxonomy_aliases", {"tenant_id", "taxonomy_node_id", "normalized_alias"}):
        return {}
    res = await conn.execute(
        text(
            "SELECT normalized_alias, taxonomy_node_id FROM taxonomy_aliases "
            "WHERE tenant_id = CAST(:tid AS uuid) AND normalized_alias LIKE 'leg-%'"
        ),
        {"tid": str(tenant_id)},
    )
    return {str(a): str(n) for a, n in res.fetchall()}


def _ku_curriculum_keys(kid: Any, subj: Any, grade: Any, kcode: Any) -> tuple[str, str]:
    """(curriculum version code, curriculum node code) of a knowledge unit: one rule shared by every stage."""
    subj_code = _norm_subject_token(str(subj or "MATH")) or "MATH"
    grade_no = int(grade or 12)
    return f"KNTT-{subj_code}-G{grade_no}", str(kcode or f"LEG-CN-{kid}")[:120]


async def _load_curriculum_node_map(conn: AsyncSession | AsyncConnection, tenant_id: uuid.UUID) -> dict[int, str]:
    """Legacy knowledge unit id -> curriculum node id (rebuilt from the same keys the curriculum stage used)."""
    if not (
        await _target_ready(conn, "curriculum_nodes", {"id", "tenant_id", "curriculum_version_id", "code"})
        and await _target_ready(conn, "curriculum_versions", {"id", "code"})
    ):
        return {}
    ku_table = await _pick_legacy_table(
        conn, ("legacy_knowledge_units", "knowledge_units"), {"id", "subject", "grade", "code"}
    )
    if not ku_table:
        return {}
    res = await conn.execute(
        text(
            "SELECT cv.code, cn.code, cn.id FROM curriculum_nodes cn "
            "JOIN curriculum_versions cv ON cv.id = cn.curriculum_version_id "
            "WHERE cn.tenant_id = CAST(:tid AS uuid)"
        ),
        {"tid": str(tenant_id)},
    )
    by_key = {(str(cv), str(cn)): str(nid) for cv, cn, nid in res.fetchall()}
    out: dict[int, str] = {}
    ku_res = await conn.execute(text(f"SELECT id, subject, grade, code FROM {ku_table}"))
    for kid, subj, grade, kcode in ku_res.fetchall():
        node = by_key.get(_ku_curriculum_keys(kid, subj, grade, kcode))
        if node is not None:
            out[int(kid)] = node
    return out


async def _load_asset_map(conn: AsyncSession | AsyncConnection, tenant_id: uuid.UUID) -> dict[str, str]:
    """object_key -> asset id of this tenant (the id the assets stage really stored, not a guessed one)."""
    if not await _target_ready(conn, "assets", {"id", "tenant_id", "object_key"}):
        return {}
    res = await conn.execute(
        text("SELECT object_key, id FROM assets WHERE tenant_id = CAST(:tid AS uuid)"), {"tid": str(tenant_id)}
    )
    return {str(k): str(i) for k, i in res.fetchall()}


# --- question shape (identical to what the V11.3 question bank, grading and exam room read) ----------------------


@dataclass(frozen=True)
class _Option:
    key: str
    text: str
    correct: bool


class _ShapeError(ValueError):
    """The legacy row cannot be written in the V11.3 shape; the message is the skip reason."""


def _normalize_numeric_text(raw: Any) -> str | None:
    """A clean plain decimal (`-0.75`) from a legacy accepted answer, or None when it is not one number."""
    if isinstance(raw, dict):
        raw = raw.get("value", raw.get("answer"))
    if raw is None or isinstance(raw, bool):
        return None
    value = str(raw).strip().replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        return None
    try:
        Decimal(value)
    except InvalidOperation:
        return None
    return value


def _first_numeric(accepted: Any) -> str | None:
    entries = accepted if isinstance(accepted, list) else [accepted]
    for entry in entries:
        value = _normalize_numeric_text(entry)
        if value is not None:
            return value
    return None


def _normalize_options(choices: Any, item_type: str) -> list[_Option]:
    """Keys the way V11.3 writes them: A..D for a multiple-choice question, a..d for four true/false statements."""
    raw: list[tuple[str, str, bool]] = []
    for ch in choices if isinstance(choices, list) else []:
        if not isinstance(ch, dict):
            continue
        text_val = _normalize_unicode_preserve_case(str(ch.get("content") or ch.get("text") or ""))
        raw.append((str(ch.get("id") or ch.get("key") or "").strip(), text_val, ch.get("is_correct") is True))
    if not raw:
        return []
    if any(not t for _, t, _ in raw):
        raise _ShapeError("INVALID_OPTIONS:EMPTY_OPTION_TEXT")
    if item_type == "SINGLE_CHOICE":
        if not 2 <= len(raw) <= 4:
            raise _ShapeError(f"INVALID_OPTIONS:{len(raw)}_OPTIONS")
        given = [k.upper() for k, _, _ in raw]
        keys = given if len(set(given)) == len(given) and set(given) <= set("ABCD") else list("ABCD"[: len(raw)])
    else:
        if len(raw) != 4:
            raise _ShapeError(f"INVALID_OPTIONS:{len(raw)}_STATEMENTS")
        given = [k.lower() for k, _, _ in raw]
        keys = given if len(set(given)) == 4 and set(given) == set("abcd") else list("abcd")
    return sorted((_Option(k, t, c) for k, (_, t, c) in zip(keys, raw, strict=True)), key=lambda o: o.key)


def _build_answer_schema(
    item_type: str,
    options: list[_Option],
    accepted: Any,
    explanation: str,
    points: Any,
) -> dict[str, Any]:
    """The `answer_schema` `answer_key_for` reads: `{"correct_option"}`, `{"statements"}`, `{"value"}` or a rubric."""
    if item_type == "SINGLE_CHOICE":
        correct = [o.key for o in options if o.correct]
        if not correct:  # no flag: the printed accepted answer may name the option
            named = {str(a).strip().upper() for a in (accepted if isinstance(accepted, list) else [accepted])}
            correct = [o.key for o in options if o.key in named]
        if len(correct) != 1:
            raise _ShapeError(f"NO_VALID_ANSWER_KEY:{len(correct)}_CORRECT_OPTIONS")
        return {"correct_option": correct[0]}
    if item_type == "CLUSTER_TRUE_FALSE":
        return {"statements": {o.key: bool(o.correct) for o in options}}
    if item_type == "SHORT_NUMERIC":
        value = _first_numeric(accepted)
        if value is None:
            raise _ShapeError("NO_VALID_ANSWER_KEY:NO_NUMERIC_ACCEPTED_ANSWER")
        return {"value": value}
    rubric = explanation.strip() or " ; ".join(str(a) for a in (accepted if isinstance(accepted, list) else []) if a)
    try:
        max_points = float(points) if points is not None and float(points) > 0 else float(POINTS_ESSAY_DEFAULT)
    except (TypeError, ValueError):
        max_points = float(POINTS_ESSAY_DEFAULT)
    return {"rubric": rubric.strip() or "Chấm theo hướng dẫn của giáo viên.", "max_points": max_points}


def _publish_blocker(item_type: str, schema: dict[str, Any], options: list[_Option]) -> str | None:
    """Why the V11.3 publish validator would refuse this version (None: it would accept it)."""
    keys = [o.key for o in options]
    if item_type == "SINGLE_CHOICE":
        if len(keys) < 2 or schema.get("correct_option") not in keys:
            return "INVALID_ANSWER_KEY"
    elif item_type == "CLUSTER_TRUE_FALSE":
        statements = schema.get("statements")
        if set(keys) != set("abcd") or not isinstance(statements, dict) or set(statements) != set("abcd"):
            return "INVALID_CLUSTER_TF_OPTIONS"
    elif item_type == "SHORT_NUMERIC":
        value = str(schema.get("value", ""))
        if len(value) > SHORT_NUMERIC_MAX_CHARS:
            return "NUMERIC_ANSWER_TOO_LONG"
        if not _PLAIN_DECIMAL_RE.fullmatch(value) or _AMBIGUOUS_GROUPING_RE.fullmatch(value):
            return "INVALID_NUMERIC_ANSWER"
    elif item_type == "ESSAY":
        if not str(schema.get("rubric") or "").strip():
            return "MISSING_ESSAY_RUBRIC"
    return None


# --- taxonomy ----------------------------------------------------------------------------------------------------


async def _run_taxonomy_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
) -> StageExecutionStats:
    if not await _target_ready(conn, "taxonomy_nodes", {"id", "tenant_id", "code", "code_path"}):
        return StageExecutionStats(
            stage="taxonomy", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    scope = _scope_for(tenant_id)
    has_parent_col = "parent_id" in await _table_columns(conn, "taxonomy_nodes")
    cat_table = await _pick_legacy_table(conn, ("legacy_categories", "categories"), {"id", "name", "depth"})
    ku_table = await _pick_legacy_table(
        conn, ("legacy_knowledge_units", "knowledge_units"), {"id", "name", "unit_type"}
    )

    # (legacy_id, code, code_path, node_type, name, parent_legacy_id)
    items: list[tuple[str, str, str, str, str, str | None]] = []
    cat_paths: dict[int, str] = {}
    if cat_table:
        res = await conn.execute(text(f"SELECT id, parent_id, name, depth FROM {cat_table} ORDER BY depth ASC, id ASC"))
        used_labels: dict[str, set[str]] = {}
        for cid, pid, name, depth in res.fetchall():
            cid_int = int(cid)
            lbl = _to_ltree_label(str(name or f"CAT_{cid}"), f"CAT_{cid}")
            parent_path = cat_paths.get(int(pid)) if pid is not None else None
            if parent_path is None:
                # a root (or an orphan): put it under its subject so the matrix builder's `code_path <@ SUBJECT`
                # finds it, and under LEGACY so it never collides with a curated node
                subj = _to_ltree_label(_norm_subject_token(str(name or "")) or "GEN", "GEN")
                parent_path = f"{subj}.LEGACY"
            if lbl in used_labels.setdefault(parent_path, set()):
                lbl = f"{lbl[:40]}_{cid_int}"  # two siblings with the same name never share an ltree label
            used_labels[parent_path].add(lbl)
            cpath = f"{parent_path}.{lbl}"
            cat_paths[cid_int] = cpath
            level = int(depth or 0)
            ntype = "DOMAIN" if level == 0 else ("TOPIC" if level == 1 else ("CONCEPT" if level == 2 else "SKILL"))
            has_known_parent = pid is not None and int(pid) in cat_paths
            items.append(
                (
                    f"cat:{cid}",
                    f"LEG-CAT-{cid}",
                    cpath,
                    ntype,
                    str(name or f"Category {cid}"),
                    f"cat:{pid}" if has_known_parent else None,
                )
            )

    ku_taxonomy_ids: set[int] = set()
    if ku_table:
        ku_cols = await _table_columns(conn, ku_table)
        pid_expr = "parent_id" if "parent_id" in ku_cols else "NULL"
        res = await conn.execute(
            text(f"SELECT id, {pid_expr}, subject, grade, unit_type, code, name FROM {ku_table} ORDER BY id")
        )
        ku_rows = res.fetchall()
        ku_taxonomy_ids = {int(r[0]) for r in ku_rows if str(r[4] or "").upper() in {"PROBLEM_TYPE", "TOPIC"}}
        for kid, kpid, subj, grade, _utype, kcode, name in ku_rows:
            if int(kid) not in ku_taxonomy_ids:
                continue
            subj_lbl = _to_ltree_label(_norm_subject_token(subj) or "GEN", "GEN")
            leaf_lbl = _to_ltree_label(str(kcode or name or f"KU_{kid}"), f"KU_{kid}")
            cpath = f"{subj_lbl}.G{int(grade or 12)}.{leaf_lbl}"
            code = str(kcode or f"LEG-KU-{kid}")[:120]
            parent_lid = f"ku:{kpid}" if kpid is not None and int(kpid) in ku_taxonomy_ids else None
            items.append((f"ku:{kid}", code, cpath, "SKILL", str(name or code), parent_lid))

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    actual_ids: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    for start in range(0, len(items), batch_size):
        chunk = items[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for lid, code, cpath, ntype, name, _parent_lid in chunk:
            source_ids.append(lid)
            nid = _det_uuid(f"{tenant_id}:tax", code)
            ins = await conn.execute(
                text(
                    """
                    INSERT INTO taxonomy_nodes (
                        id, tenant_id, visibility_scope, node_type, code, code_path, current_version_no, is_active
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :scope, :ntype,
                        :code, CAST(:cpath AS ltree), 1, TRUE
                    )
                    ON CONFLICT (tenant_id, code) DO NOTHING
                    RETURNING id
                    """
                ),
                {"id": str(nid), "tid": str(tenant_id), "scope": scope, "ntype": ntype, "code": code, "cpath": cpath},
            )
            row = ins.fetchone()
            actual_nid = (
                str(row[0])
                if row is not None
                else str(
                    (
                        await conn.execute(
                            text("SELECT id FROM taxonomy_nodes WHERE tenant_id = CAST(:tid AS uuid) AND code = :code"),
                            {"tid": str(tenant_id), "code": code},
                        )
                    ).scalar_one()
                )
            )
            actual_ids[lid] = actual_nid
            await conn.execute(
                text(
                    """
                    INSERT INTO taxonomy_node_versions (id, tenant_id, taxonomy_node_id, version_no, name)
                    VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:nid AS uuid), 1, :name)
                    ON CONFLICT (taxonomy_node_id, version_no) DO NOTHING
                    """
                ),
                {
                    "id": str(_det_uuid(f"{tenant_id}:taxver", f"{code}:1")),
                    "tid": str(tenant_id),
                    "nid": actual_nid,
                    "name": name[:255],
                },
            )
            norm_alias = f"leg-{lid.replace(':', '-')}"
            await conn.execute(
                text(
                    """
                    INSERT INTO taxonomy_aliases (id, tenant_id, taxonomy_node_id, alias_name, normalized_alias)
                    VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:nid AS uuid), :aname, :nalias)
                    ON CONFLICT (tenant_id, normalized_alias) DO NOTHING
                    """
                ),
                {
                    "id": str(_det_uuid(f"{tenant_id}:taxalias", norm_alias)),
                    "tid": str(tenant_id),
                    "nid": actual_nid,
                    "aname": name[:255],
                    "nalias": norm_alias[:255],
                },
            )
            if row is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    # parent_id: after every node exists, so a child listed before its parent still gets linked; a second pass also
    # repairs rows an earlier run left without a parent (never moves a node that already has one)
    if has_parent_col:
        for lid, _code, _cpath, _ntype, _name, parent_lid in items:
            if parent_lid is None or lid not in actual_ids or parent_lid not in actual_ids:
                continue
            await conn.execute(
                text(
                    "UPDATE taxonomy_nodes SET parent_id = CAST(:pid AS uuid) "
                    "WHERE id = CAST(:id AS uuid) AND parent_id IS NULL AND id <> CAST(:pid AS uuid)"
                ),
                {"pid": actual_ids[parent_lid], "id": actual_ids[lid]},
            )

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="taxonomy",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


# --- curriculum --------------------------------------------------------------------------------------------------


async def _run_curriculum_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
) -> StageExecutionStats:
    if not await _target_ready(conn, "curriculum_versions", {"id", "tenant_id", "code"}):
        return StageExecutionStats(
            stage="curriculum", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    scope = _scope_for(tenant_id)
    ku_table = await _pick_legacy_table(
        conn, ("legacy_knowledge_units", "knowledge_units"), {"id", "subject", "grade", "unit_type", "name"}
    )
    rows: list[tuple[Any, ...]] = []
    if ku_table:
        ku_cols = await _table_columns(conn, ku_table)
        cat_expr = "category_id" if "category_id" in ku_cols else "NULL"
        pid_expr = "parent_id" if "parent_id" in ku_cols else "NULL"
        res = await conn.execute(
            text(
                f"SELECT id, {pid_expr}, subject, grade, unit_type, code, name, sort_order, {cat_expr} "
                f"FROM {ku_table} ORDER BY sort_order ASC, id ASC"
            )
        )
        rows = list(res.fetchall())

    has_parent_col = "parent_id" in await _table_columns(conn, "curriculum_nodes")
    can_map = await _target_ready(conn, "taxonomy_mappings", {"tenant_id", "curriculum_node_id", "taxonomy_node_id"})
    aliases = await _load_alias_map(conn, tenant_id) if can_map else {}

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    node_ids: dict[int, str] = {}
    parents: dict[int, int | None] = {}
    category_of: dict[int, Any] = {}
    inserted = 0
    existing = 0
    batches = 0

    valid_levels = {"CHAPTER", "LESSON", "SECTION", "PROBLEM_TYPE"}
    for start in range(0, len(rows), batch_size):
        chunk = rows[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for kid, pid, subj, grade, utype, kcode, name, sort_order, ku_cat in chunk:
            lid = f"ku:{kid}"
            source_ids.append(lid)
            norm_level = str(utype or "").upper()
            if norm_level == "TOPIC":
                norm_level = "SECTION"
            if norm_level not in valid_levels:
                skipped_reasons[lid] = f"UNSUPPORTED_NODE_LEVEL:{norm_level}"
                continue

            cv_code, cn_code = _ku_curriculum_keys(kid, subj, grade, kcode)
            subj_code = _norm_subject_token(str(subj or "MATH")) or "MATH"
            grade_no = int(grade or 12)
            cv_id = _det_uuid(f"{tenant_id}:currver", cv_code)
            await conn.execute(
                text(
                    """
                    INSERT INTO curriculum_versions (
                        id, tenant_id, visibility_scope, code, name, subject_code, grade_band, version_label, status
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :scope, :code,
                        :name, :subj, :gband, 'SGK_KNTT_V1', 'PUBLISHED'
                    )
                    ON CONFLICT (tenant_id, code) DO NOTHING
                    """
                ),
                {
                    "id": str(cv_id),
                    "tid": str(tenant_id),
                    "scope": scope,
                    "code": cv_code,
                    "name": f"SGK KNTT {subj_code} Lớp {grade_no}",
                    "subj": subj_code[:50],
                    "gband": f"GRADE_{grade_no}"[:30],
                },
            )
            actual_cv_id = str(
                (
                    await conn.execute(
                        text(
                            "SELECT id FROM curriculum_versions WHERE tenant_id = CAST(:tid AS uuid) AND code = :code"
                        ),
                        {"tid": str(tenant_id), "code": cv_code},
                    )
                ).scalar_one()
            )
            cn_id = _det_uuid(f"{tenant_id}:currnode", f"{cv_code}:{cn_code}")
            ins_cn = await conn.execute(
                text(
                    """
                    INSERT INTO curriculum_nodes (
                        id, tenant_id, curriculum_version_id, node_level, code, title, sequence_order
                    )
                    VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:cvid AS uuid), :lvl, :code, :title, :seq)
                    ON CONFLICT (curriculum_version_id, code) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(cn_id),
                    "tid": str(tenant_id),
                    "cvid": actual_cv_id,
                    "lvl": norm_level,
                    "code": cn_code,
                    "title": str(name or cn_code)[:255],
                    "seq": int(sort_order or 0),
                },
            )
            row_cn = ins_cn.fetchone()
            actual_cn_id = (
                str(row_cn[0])
                if row_cn is not None
                else str(
                    (
                        await conn.execute(
                            text(
                                "SELECT id FROM curriculum_nodes "
                                "WHERE curriculum_version_id = CAST(:cvid AS uuid) AND code = :code"
                            ),
                            {"cvid": actual_cv_id, "code": cn_code},
                        )
                    ).scalar_one()
                )
            )
            node_ids[int(kid)] = actual_cn_id
            parents[int(kid)] = int(pid) if pid is not None else None
            category_of[int(kid)] = ku_cat
            if row_cn is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    # curriculum_nodes.parent_id after every node exists (a parent can sort after its child); never moves a node
    if has_parent_col:
        for kid, parent_kid in parents.items():
            if parent_kid is None or parent_kid not in node_ids or parent_kid == kid:
                continue
            await conn.execute(
                text(
                    "UPDATE curriculum_nodes SET parent_id = CAST(:pid AS uuid) "
                    "WHERE id = CAST(:id AS uuid) AND parent_id IS NULL"
                ),
                {"pid": node_ids[parent_kid], "id": node_ids[kid]},
            )

    # taxonomy_mappings: the unit's own taxonomy node (a topic / problem type) and the node of its category
    if can_map:
        for kid, cn_actual in node_ids.items():
            targets = {aliases.get(f"leg-ku-{kid}")}
            if category_of.get(kid) is not None:
                targets.add(aliases.get(f"leg-cat-{category_of[kid]}"))
            for tax_id in sorted(t for t in targets if t):
                await conn.execute(
                    text(
                        """
                        INSERT INTO taxonomy_mappings (id, tenant_id, curriculum_node_id, taxonomy_node_id)
                        VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:cn AS uuid), CAST(:tn AS uuid))
                        ON CONFLICT (curriculum_node_id, taxonomy_node_id) DO NOTHING
                        """
                    ),
                    {
                        "id": str(_det_uuid(f"{tenant_id}:taxmap", f"{cn_actual}:{tax_id}")),
                        "tid": str(tenant_id),
                        "cn": cn_actual,
                        "tn": tax_id,
                    },
                )

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="curriculum",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


# --- content -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _ContentSeed:
    lid: str
    content_type: str
    slug: str
    title: str
    access_tier: str
    blocks: list[dict[str, Any]]  # [{"block_type", "markdown", ...}]
    category_id: Any = None
    knowledge_unit_id: Any = None
    raw_key: str | None = None  # storage_key of the file: the branded asset
    preview_key: str | None = None
    source_label: str | None = None
    source_url: str | None = None
    legacy_status: str | None = None
    verifiable: bool = True  # False: V1 gives no sign that the item was ever approved


def _content_blocks_json(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`blocks_json` in the shape the Block Studio and the content API read: block_order / block_type / payload_json."""
    out: list[dict[str, Any]] = []
    for order, block in enumerate(blocks, start=1):
        payload = {k: v for k, v in block.items() if k != "block_type"}
        payload["text"] = payload.get("markdown", "")
        out.append({"block_order": order, "block_type": block["block_type"], "payload_json": payload})
    return out


async def _run_content_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
    *,
    options: BackfillOptions | None = None,
) -> StageExecutionStats:
    options = options or BackfillOptions()
    if not (
        await _target_ready(conn, "content_items", {"id", "tenant_id", "content_type", "slug"})
        and await _target_ready(conn, "content_versions", {"id", "tenant_id", "content_item_id", "blocks_json"})
    ):
        return StageExecutionStats(
            stage="content", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    scope = _scope_for(tenant_id)
    item_cols = await _table_columns(conn, "content_items")
    version_cols = await _table_columns(conn, "content_versions")
    has_taxonomy_cols = {"primary_taxonomy_node_id", "curriculum_node_id"} <= item_cols
    has_asset_cols = {"branded_asset_id", "preview_asset_id"} <= version_cols
    has_blocks_table = await _target_ready(
        conn, "content_blocks", {"tenant_id", "content_version_id", "block_order", "block_type", "payload_json"}
    )
    has_assets_table = await _target_ready(conn, "content_assets", {"content_version_id", "asset_id", "tenant_id"})
    aliases = await _load_alias_map(conn, tenant_id)
    cn_map = await _load_curriculum_node_map(conn, tenant_id)
    asset_map = await _load_asset_map(conn, tenant_id)

    seeds: list[_ContentSeed] = []
    lib_table = await _pick_legacy_table(
        conn, ("legacy_library_documents", "library_documents"), {"id", "title", "kind"}
    )
    if lib_table:
        cols = await _table_columns(conn, lib_table)

        def lib_col(name: str, default: str = "NULL") -> str:
            return name if name in cols else default

        md_expr = lib_col("content_markdown")
        tier_expr = lib_col("access_tier", "'FREE'")
        res = await conn.execute(
            text(
                f"SELECT id, title, kind, {md_expr}, {tier_expr}, {lib_col('category_id')}, {lib_col('storage_key')}, "
                f"{lib_col('preview_storage_key')}, {lib_col('source')}, {lib_col('source_url')}, {lib_col('status')} "
                f"FROM {lib_table} ORDER BY id"
            )
        )
        for doc_id, title, kind, md, tier, cat_id, s_key, p_key, source, source_url, status in res.fetchall():
            try:
                mapped_type = map_legacy_library_kind(str(kind or "BOOK"))
            except BackfillMappingError:
                mapped_type = "DOCUMENT"
            blocks = [
                {
                    "block_type": "THEORY_SUMMARY",
                    "markdown": _normalize_unicode_preserve_case(str(md or title or "")),
                    "legacy_id": f"lib:{doc_id}",
                }
            ]
            seeds.append(
                _ContentSeed(
                    lid=f"lib:{doc_id}",
                    content_type=mapped_type,
                    slug=_to_slug(f"leg-doc-{doc_id}-{title or ''}", f"leg-doc-{doc_id}"),
                    title=str(title or f"Document {doc_id}"),
                    access_tier="STUDENT_PRO" if str(tier or "").upper() == "PRO" else "FREE",
                    blocks=blocks,
                    category_id=cat_id,
                    raw_key=str(s_key).strip()[:512] if s_key and str(s_key).strip() else None,
                    preview_key=str(p_key).strip()[:512] if p_key and str(p_key).strip() else None,
                    source_label=str(source) if source else None,
                    source_url=str(source_url) if source_url else None,
                    legacy_status=str(status or "").upper() or None,
                )
            )

    ka_table = await _pick_legacy_table(conn, ("legacy_knowledge_articles", "knowledge_articles"), {"id", "title"})
    if ka_table:
        cols = await _table_columns(conn, ka_table)

        def ka_col(name: str, default: str = "NULL") -> str:
            return name if name in cols else default

        res = await conn.execute(
            text(
                f"SELECT id, title, {ka_col('summary_formulas_md')}, {ka_col('method_guide_md')}, "
                f"{ka_col('notes_and_tips_md')}, {ka_col('access_tier', "'FREE'")}, "
                f"{ka_col('category_id')}, {ka_col('knowledge_unit_id')} FROM {ka_table} ORDER BY id"
            )
        )
        for aid, title, sf, mg, nt, tier, cat_id, ku_id in res.fetchall():
            article_blocks: list[dict[str, Any]] = []
            if sf:
                article_blocks.append(
                    {"block_type": "FORMULA_BOX", "markdown": _normalize_unicode_preserve_case(str(sf))}
                )
            if mg:
                article_blocks.append(
                    {"block_type": "METHOD_STEPS", "markdown": _normalize_unicode_preserve_case(str(mg))}
                )
            if nt:
                article_blocks.append(
                    {"block_type": "TIP_WARNING", "markdown": _normalize_unicode_preserve_case(str(nt))}
                )
            if not article_blocks:
                article_blocks.append(
                    {"block_type": "THEORY_SUMMARY", "markdown": _normalize_unicode_preserve_case(str(title or ""))}
                )
            seeds.append(
                _ContentSeed(
                    lid=f"art:{aid}",
                    content_type="ARTICLE",
                    slug=_to_slug(f"leg-art-{aid}", f"leg-art-{aid}"),
                    title=str(title or "Article"),
                    access_tier="STUDENT_PRO" if str(tier or "").upper() == "PRO" else "FREE",
                    blocks=article_blocks,
                    category_id=cat_id,
                    knowledge_unit_id=ku_id,
                )
            )

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    for start in range(0, len(seeds), batch_size):
        chunk = seeds[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for seed in chunk:
            lid = seed.lid
            source_ids.append(lid)
            cid = _det_uuid(f"{tenant_id}:content", lid)
            cvid = _det_uuid(f"{tenant_id}:contentver", f"{lid}:1")

            tax_node = None
            if seed.category_id is not None:
                tax_node = aliases.get(f"leg-cat-{seed.category_id}")
            if tax_node is None and seed.knowledge_unit_id is not None:
                tax_node = aliases.get(f"leg-ku-{seed.knowledge_unit_id}")
            curr_node = cn_map.get(int(seed.knowledge_unit_id)) if seed.knowledge_unit_id is not None else None

            raw_asset = asset_map.get(seed.raw_key) if seed.raw_key else None
            prev_asset = asset_map.get(seed.preview_key) if seed.preview_key else None

            # Fail-closed (BACKFILL_MAP section 3): DRAFT + PENDING_REVIEW unless the operator decided otherwise.
            rights = (
                "ALLOWED_DERIVATIVE"
                if options.trusts(source_type=seed.source_label, source_url=seed.source_url)
                else "PENDING_REVIEW"
            )
            verified = (
                options.trust_legacy_verified
                and seed.verifiable
                and (seed.legacy_status is None or seed.legacy_status in _VERIFIED_LEGACY_CONTENT_STATUSES)
            )
            verification = "VERIFIED" if verified else "UNCHECKED"

            tax_cols = ", primary_taxonomy_node_id, curriculum_node_id" if has_taxonomy_cols else ""
            tax_vals = ", CAST(:tax AS uuid), CAST(:curr AS uuid)" if has_taxonomy_cols else ""
            params: dict[str, Any] = {
                "id": str(cid),
                "tid": str(tenant_id),
                "scope": scope,
                "ctype": seed.content_type,
                "slug": seed.slug,
                "tier": seed.access_tier,
                "ver": verification,
                "rights": rights,
            }
            if has_taxonomy_cols:
                params["tax"] = tax_node
                params["curr"] = curr_node
            ins_ci = await conn.execute(
                text(
                    f"""
                    INSERT INTO content_items (
                        id, tenant_id, visibility_scope, content_type, slug,
                        acquisition_status, verification_status, rights_status, publication_status, access_tier
                        {tax_cols}
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :scope, :ctype, :slug,
                        'NORMALIZED', :ver, :rights, 'DRAFT', :tier {tax_vals}
                    )
                    ON CONFLICT (tenant_id, slug) DO NOTHING
                    RETURNING id
                    """
                ),
                params,
            )
            row_ci = ins_ci.fetchone()
            actual_ci = (
                str(row_ci[0])
                if row_ci is not None
                else str(
                    (
                        await conn.execute(
                            text("SELECT id FROM content_items WHERE tenant_id = CAST(:tid AS uuid) AND slug = :slug"),
                            {"tid": str(tenant_id), "slug": seed.slug},
                        )
                    ).scalar_one()
                )
            )

            asset_cols = ", branded_asset_id, preview_asset_id" if has_asset_cols else ""
            asset_vals = ", CAST(:braw AS uuid), CAST(:bprev AS uuid)" if has_asset_cols else ""
            version_params: dict[str, Any] = {
                "id": str(cvid),
                "tid": str(tenant_id),
                "cid": actual_ci,
                "title": seed.title[:500],
                "blocks": json.dumps(_content_blocks_json(seed.blocks), ensure_ascii=False),
            }
            if has_asset_cols:
                version_params["braw"] = raw_asset
                version_params["bprev"] = prev_asset
            await conn.execute(
                text(
                    f"""
                    INSERT INTO content_versions (
                        id, tenant_id, content_item_id, version_no, title, blocks_json, status, is_immutable
                        {asset_cols}
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:cid AS uuid), 1,
                        :title, CAST(:blocks AS jsonb), 'DRAFT', FALSE {asset_vals}
                    )
                    ON CONFLICT (content_item_id, version_no) DO NOTHING
                    """
                ),
                version_params,
            )
            actual_cv = str(
                (
                    await conn.execute(
                        text(
                            "SELECT id FROM content_versions "
                            "WHERE content_item_id = CAST(:cid AS uuid) AND version_no = 1"
                        ),
                        {"cid": actual_ci},
                    )
                ).scalar_one()
            )
            await conn.execute(
                text(
                    "UPDATE content_items SET current_version_id = CAST(:cvid AS uuid) "
                    "WHERE id = CAST(:cid AS uuid) AND current_version_id IS NULL"
                ),
                {"cvid": actual_cv, "cid": actual_ci},
            )

            # fill-forward for a row an earlier run wrote without them (never overwrites a value)
            if has_taxonomy_cols:
                await conn.execute(
                    text(
                        "UPDATE content_items SET "
                        "primary_taxonomy_node_id = COALESCE(primary_taxonomy_node_id, CAST(:tax AS uuid)), "
                        "curriculum_node_id = COALESCE(curriculum_node_id, CAST(:curr AS uuid)) "
                        "WHERE id = CAST(:cid AS uuid)"
                    ),
                    {"tax": tax_node, "curr": curr_node, "cid": actual_ci},
                )
            if has_asset_cols:
                await conn.execute(
                    text(
                        "UPDATE content_versions SET "
                        "branded_asset_id = COALESCE(branded_asset_id, CAST(:braw AS uuid)), "
                        "preview_asset_id = COALESCE(preview_asset_id, CAST(:bprev AS uuid)) "
                        "WHERE id = CAST(:cvid AS uuid) AND is_immutable = FALSE"
                    ),
                    {"braw": raw_asset, "bprev": prev_asset, "cvid": actual_cv},
                )
            if has_assets_table:
                for asset_id in dict.fromkeys(a for a in (raw_asset, prev_asset) if a):
                    await conn.execute(
                        text(
                            """
                            INSERT INTO content_assets (content_version_id, asset_id, tenant_id)
                            VALUES (CAST(:cv AS uuid), CAST(:aid AS uuid), CAST(:tid AS uuid))
                            ON CONFLICT (content_version_id, asset_id) DO NOTHING
                            """
                        ),
                        {"cv": actual_cv, "aid": asset_id, "tid": str(tenant_id)},
                    )

            # a row still in its backfilled state takes the operator's (new) decision about rights / verification
            await conn.execute(
                text(
                    "UPDATE content_items SET verification_status = :ver, rights_status = :rights "
                    "WHERE id = CAST(:cid AS uuid) AND publication_status = 'DRAFT' "
                    "AND rights_status = 'PENDING_REVIEW' AND verification_status = 'UNCHECKED' "
                    "AND (:ver <> 'UNCHECKED' OR :rights <> 'PENDING_REVIEW')"
                ),
                {"ver": verification, "rights": rights, "cid": actual_ci},
            )

            if options.auto_publish_cleared:
                state = (
                    await conn.execute(
                        text(
                            "SELECT publication_status, verification_status, rights_status FROM content_items "
                            "WHERE id = CAST(:cid AS uuid)"
                        ),
                        {"cid": actual_ci},
                    )
                ).one()
                if state[0] == "DRAFT" and state[1] == "VERIFIED" and state[2] in CLEARED_RIGHTS and seed.blocks:
                    # the version is frozen first (the V11.3 trigger does the same on PUBLISHED), then the item
                    await conn.execute(
                        text(
                            "UPDATE content_versions SET status = 'PUBLISHED', is_immutable = TRUE "
                            "WHERE id = CAST(:cvid AS uuid) AND status = 'DRAFT'"
                        ),
                        {"cvid": actual_cv},
                    )
                    if has_blocks_table:
                        for block in _content_blocks_json(seed.blocks):
                            await conn.execute(
                                text(
                                    """
                                    INSERT INTO content_blocks (
                                        id, tenant_id, content_version_id, block_order, block_type, payload_json
                                    )
                                    VALUES (
                                        CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:cv AS uuid),
                                        :ord, :btype, CAST(:payload AS jsonb)
                                    )
                                    ON CONFLICT (content_version_id, block_order) DO NOTHING
                                    """
                                ),
                                {
                                    "id": str(
                                        _det_uuid(f"{tenant_id}:contentblock", f"{actual_cv}:{block['block_order']}")
                                    ),
                                    "tid": str(tenant_id),
                                    "cv": actual_cv,
                                    "ord": block["block_order"],
                                    "btype": block["block_type"],
                                    "payload": json.dumps(block["payload_json"], ensure_ascii=False),
                                },
                            )
                    await conn.execute(
                        text(
                            "UPDATE content_items SET publication_status = 'PUBLISHED', "
                            "current_version_id = COALESCE(current_version_id, CAST(:cvid AS uuid)) "
                            "WHERE id = CAST(:cid AS uuid) AND publication_status = 'DRAFT'"
                        ),
                        {"cvid": actual_cv, "cid": actual_ci},
                    )

            if row_ci is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="content",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


# --- questions ---------------------------------------------------------------------------------------------------


async def _run_questions_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
    *,
    subject_filter: Sequence[str] | None = None,
    grades_filter: Sequence[int] | None = None,
    options: BackfillOptions | None = None,
) -> StageExecutionStats:
    options = options or BackfillOptions()
    if not (
        await _target_ready(conn, "questions", {"id", "tenant_id", "stable_code", "item_type", "difficulty_level"})
        and await _target_ready(
            conn, "question_versions", {"id", "tenant_id", "question_id", "content_hash", "structural_hash"}
        )
        and await _target_ready(conn, "question_options", {"id", "tenant_id", "question_version_id", "option_key"})
        and await _target_ready(conn, "question_version_answers", {"question_version_id", "tenant_id", "answer_schema"})
    ):
        return StageExecutionStats(
            stage="questions", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    # Prefer renamed legacy_questions; fallback to pre-rename questions ONLY if it still has legacy column `content`.
    q_table = await _pick_legacy_table(
        conn, ("legacy_questions", "questions"), {"id", "content", "question_type", "difficulty"}
    )
    if not q_table:
        return StageExecutionStats(
            stage="questions", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    scope = _scope_for(tenant_id)
    q_cols = await _table_columns(conn, q_table)
    has_ku = "knowledge_unit_id" in q_cols
    has_cat = "category_id" in q_cols
    ku_table = (
        await _pick_legacy_table(conn, ("legacy_knowledge_units", "knowledge_units"), {"id", "subject", "grade"})
        if has_ku
        else None
    )
    cat_table = await _pick_legacy_table(conn, ("legacy_categories", "categories"), {"id", "name"}) if has_cat else None
    question_cols = await _table_columns(conn, "questions")
    has_taxonomy_cols = {"primary_taxonomy_node_id", "curriculum_node_id"} <= question_cols
    has_question_assets = await _target_ready(conn, "question_assets", {"question_version_id", "asset_id", "tenant_id"})

    join_sql = ""
    subj_expr = "NULL"
    grade_expr = "NULL"
    if ku_table:
        join_sql += f" LEFT JOIN {ku_table} ku ON q.knowledge_unit_id = ku.id"
        subj_expr = "ku.subject"
        grade_expr = "ku.grade"
    elif cat_table:
        join_sql += (
            f" LEFT JOIN {cat_table} c ON q.root_id = c.id"
            if "root_id" in q_cols
            else f" LEFT JOIN {cat_table} c ON q.category_id = c.id"
        )
        subj_expr = "c.name"

    def qcol(name: str, default: str) -> str:
        return f"q.{name}" if name in q_cols else default

    acc_expr = qcol("accepted_answers", "NULL")
    exp_expr = qcol("explanation", "NULL")
    orig_expr = qcol("origin_type", "'PUBLIC'")
    aud_expr = qcol("audit_status", "NULL")
    ver_expr = qcol("is_verified", "TRUE")
    ans_src_expr = qcol("answer_source", "NULL")
    tags_expr = qcol("target_tags", "NULL")
    tier_expr = qcol("access_tier", "'FREE'")
    choices_expr = qcol("choices", "'[]'::jsonb")
    cat_expr = qcol("category_id", "NULL")
    kuid_expr = qcol("knowledge_unit_id", "NULL")
    img_expr = qcol("image_path", "NULL")
    surl_expr = qcol("source_url", "NULL")
    stype_expr = qcol("source_type", "NULL")
    points_expr = qcol("points", "NULL")

    allowed_subjs = {_norm_subject_token(s) for s in subject_filter} if subject_filter else None
    allowed_grades = {int(g) for g in grades_filter} if grades_filter else None

    # lookups prepared once: taxonomy / curriculum / assets the earlier stages wrote, extra categories and tags of V1
    aliases = await _load_alias_map(conn, tenant_id)
    cn_map = await _load_curriculum_node_map(conn, tenant_id)
    asset_map = await _load_asset_map(conn, tenant_id)
    cat_depth: dict[int, int] = {}
    if cat_table:
        cat_cols = await _table_columns(conn, cat_table)
        if "depth" in cat_cols:
            for cid, depth in (await conn.execute(text(f"SELECT id, depth FROM {cat_table}"))).fetchall():
                cat_depth[int(cid)] = int(depth or 0)
    extra_categories: dict[int, list[int]] = {}
    qc_table = await _pick_legacy_table(
        conn, ("legacy_question_categories", "question_categories"), {"question_id", "category_id"}
    )
    if qc_table:
        for qid_, cid_ in (await conn.execute(text(f"SELECT question_id, category_id FROM {qc_table}"))).fetchall():
            extra_categories.setdefault(int(qid_), []).append(int(cid_))
    target_codes: dict[int, list[str]] = {}
    qt_table = await _pick_legacy_table(
        conn, ("legacy_question_target_tags", "question_target_tags"), {"question_id", "target_id"}
    )
    et_table = await _pick_legacy_table(conn, ("legacy_exam_targets", "exam_targets"), {"id", "code"})
    if qt_table and et_table:
        tag_res = await conn.execute(
            text(
                f"SELECT qt.question_id, et.code FROM {qt_table} qt JOIN {et_table} et ON et.id = qt.target_id "
                "ORDER BY qt.question_id, et.code"
            )
        )
        for qid_, code_ in tag_res.fetchall():
            target_codes.setdefault(int(qid_), []).append(str(code_))

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    last_id = -1
    while True:
        res = await conn.execute(
            text(
                f"""
                SELECT q.id, q.question_type, q.difficulty, q.content, {choices_expr}, {acc_expr}, {exp_expr},
                       {orig_expr}, {aud_expr}, {ver_expr}, {ans_src_expr}, {tags_expr}, {tier_expr},
                       {subj_expr}, {grade_expr}, {cat_expr}, {kuid_expr}, {img_expr}, {surl_expr}, {stype_expr},
                       {points_expr}
                FROM {q_table} q
                {join_sql}
                WHERE q.id > :last_id
                ORDER BY q.id ASC
                LIMIT :batch_limit
                """
            ),
            {"last_id": last_id, "batch_limit": batch_size},
        )
        rows = res.fetchall()
        if not rows:
            break

        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for row in rows:
            (
                qid,
                raw_qtype,
                raw_diff,
                raw_content,
                raw_choices,
                raw_accepted,
                raw_explanation,
                raw_origin,
                raw_audit,
                raw_verified,
                raw_ans_source,
                raw_tags,
                raw_tier,
                raw_subj,
                raw_grade,
                raw_category_id,
                raw_ku_id,
                raw_image,
                raw_source_url,
                raw_source_type,
                raw_points,
            ) = row
            last_id = int(qid)
            lid = str(qid)
            source_ids.append(lid)

            if allowed_subjs is not None:
                norm_s = _norm_subject_token(str(raw_subj or ""))
                if norm_s not in allowed_subjs:
                    skipped_reasons[lid] = f"OUT_OF_SCOPE_SUBJECT:{norm_s or 'UNKNOWN'}"
                    continue
            if allowed_grades is not None:
                g_val = int(raw_grade) if raw_grade is not None else None
                if g_val not in allowed_grades:
                    skipped_reasons[lid] = f"OUT_OF_SCOPE_GRADE:{g_val}"
                    continue

            stem_nfc = _normalize_unicode_preserve_case(str(raw_content or ""))
            if not stem_nfc:
                skipped_reasons[lid] = "EMPTY_STEM"
                continue

            try:
                mapped_type = map_legacy_question_type(str(raw_qtype))
                diff_map = map_legacy_difficulty(str(raw_diff))
                stable_code = format_legacy_stable_code(qid)
            except BackfillMappingError as exc:
                skipped_reasons[lid] = f"MAPPING_ERROR:{exc}"
                continue

            item_type = mapped_type.value
            try:
                option_list = _normalize_options(raw_choices, item_type)
                if item_type in {"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE"} and not option_list:
                    raise _ShapeError("INVALID_OPTIONS:NO_OPTIONS")
                if item_type in {"SHORT_NUMERIC", "ESSAY"}:
                    option_list = []  # these types carry no options in V11.3
                answer_schema = _build_answer_schema(
                    item_type, option_list, raw_accepted, str(raw_explanation or ""), raw_points
                )
            except _ShapeError as exc:
                skipped_reasons[lid] = str(exc)
                continue

            trusted = options.trusts(origin_type=raw_origin, source_type=raw_source_type, source_url=raw_source_url)
            five_axis = resolve_legacy_five_axis_state(
                origin_type=raw_origin,
                audit_status=raw_audit,
                legacy_is_verified=bool(raw_verified),
                has_answer_source=bool(raw_ans_source and str(raw_ans_source).strip()),
                visibility_scope=scope,  # type: ignore[arg-type]
                trusted_rights=trusted,
                trust_legacy_verified=options.trust_legacy_verified,
                allow_publish=options.auto_publish_cleared,
            )
            publication = five_axis.publication_status.value
            backfill_note: dict[str, Any] = {"legacy_origin_type": raw_origin, "trusted_rights": trusted}
            if publication == "PUBLISHED":
                blocker = _publish_blocker(item_type, answer_schema, option_list)
                if blocker is not None:  # the V11.3 publish validator would refuse it: stay a DRAFT, say why
                    publication = "DRAFT"
                    backfill_note["publish_blocked"] = blocker
            if not options.is_fail_closed:
                backfill_note["operator_flags"] = options.describe()

            tags = list(raw_tags) if isinstance(raw_tags, (list, tuple)) and raw_tags else []
            for code in target_codes.get(int(qid), []):
                if code not in tags:
                    tags.append(code)
            if not tags:
                tags = ["SGK_KNTT"]
            for extra_tag in diff_map.extra_framework_tags:
                if extra_tag not in tags:
                    tags.append(extra_tag)

            # taxonomy: the deepest of its category and the other categories of the question, else its unit
            category_candidates = [int(raw_category_id)] if raw_category_id is not None else []
            category_candidates += [c for c in extra_categories.get(int(qid), []) if c not in category_candidates]
            category_candidates.sort(key=lambda c: -cat_depth.get(c, 0))
            tax_node: str | None = None
            for candidate in category_candidates:
                tax_node = aliases.get(f"leg-cat-{candidate}")
                if tax_node:
                    break
            if tax_node is None and raw_ku_id is not None:
                tax_node = aliases.get(f"leg-ku-{raw_ku_id}")
            curr_node = cn_map.get(int(raw_ku_id)) if raw_ku_id is not None else None

            # the figure of the question: an asset the assets stage stored, shown through `stem_json.media`
            image_key = str(raw_image).strip()[:512] if raw_image and str(raw_image).strip() else None
            image_asset = asset_map.get(image_key) if image_key else None
            stem_json: dict[str, Any] = {"text": stem_nfc, "markdown": stem_nfc, "legacy_id": int(qid)}
            if raw_source_url:
                stem_json["source_url"] = str(raw_source_url)
            if raw_source_type:
                stem_json["source_type"] = str(raw_source_type)
            if image_asset:
                stem_json["media"] = [{"type": "image", "asset_id": image_asset, "alt": "Hình 1"}]

            options_json = [{"key": o.key, "text": o.text, "markdown": o.text} for o in option_list]
            option_texts = [o.text for o in option_list]
            c_hash = compute_nfc_content_hash(stem_nfc, option_texts)
            s_hash = compute_nfc_structural_hash(stem_nfc, option_texts)
            norm_tier = "STUDENT_PRO" if str(raw_tier or "").upper() == "PRO" else "FREE"

            q_uuid = _det_uuid(f"{tenant_id}:question", lid)
            qv_uuid = _det_uuid(f"{tenant_id}:question_ver", f"{lid}:1")

            tax_cols = ", primary_taxonomy_node_id, curriculum_node_id" if has_taxonomy_cols else ""
            tax_vals = ", CAST(:tax AS uuid), CAST(:curr AS uuid)" if has_taxonomy_cols else ""
            q_params: dict[str, Any] = {
                "id": str(q_uuid),
                "tid": str(tenant_id),
                "vscope": five_axis.visibility_scope,
                "scode": stable_code,
                "itype": item_type,
                "tags": tags,
                "diff": diff_map.difficulty,
                "acq": five_axis.acquisition_status.value,
                "ver": five_axis.verification_status.value,
                "rights": five_axis.rights_status.value,
                "tier": norm_tier,
            }
            if has_taxonomy_cols:
                q_params["tax"] = tax_node
                q_params["curr"] = curr_node
            # Always inserted as a DRAFT without current_version_id: the version, options, answer and assets come
            # first, then one UPDATE publishes (the V11.3 trigger freezes the version and its answer).
            ins_q = await conn.execute(
                text(
                    f"""
                    INSERT INTO questions (
                        id, tenant_id, visibility_scope, stable_code, item_type,
                        exam_framework_tags, difficulty_level,
                        acquisition_status, verification_status, rights_status, publication_status, access_tier
                        {tax_cols}
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :vscope, :scode, :itype,
                        CAST(:tags AS varchar[]), :diff,
                        :acq, :ver, :rights, 'DRAFT', :tier {tax_vals}
                    )
                    ON CONFLICT (tenant_id, stable_code) DO NOTHING
                    RETURNING id
                    """
                ),
                q_params,
            )
            row_q = ins_q.fetchone()
            actual_qid = (
                str(row_q[0])
                if row_q is not None
                else str(
                    (
                        await conn.execute(
                            text(
                                "SELECT id FROM questions WHERE tenant_id = CAST(:tid AS uuid) AND stable_code = :scode"
                            ),
                            {"tid": str(tenant_id), "scode": stable_code},
                        )
                    ).scalar_one()
                )
            )

            ins_qv = await conn.execute(
                text(
                    """
                    INSERT INTO question_versions (
                        id, tenant_id, visibility_scope, question_id, version_no,
                        stem_json, options_json, content_hash, structural_hash, is_immutable, change_reason
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :vscope, CAST(:qid AS uuid), 1,
                        CAST(:stem AS jsonb), CAST(:opts AS jsonb), :chash, :shash, FALSE, 'BACKFILL_V113'
                    )
                    ON CONFLICT (question_id, version_no) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(qv_uuid),
                    "tid": str(tenant_id),
                    "vscope": five_axis.visibility_scope,
                    "qid": actual_qid,
                    "stem": json.dumps(stem_json, ensure_ascii=False),
                    "opts": json.dumps(options_json, ensure_ascii=False),
                    "chash": c_hash,
                    "shash": s_hash,
                },
            )
            row_qv = ins_qv.fetchone()
            actual_qvid = (
                str(row_qv[0])
                if row_qv is not None
                else str(
                    (
                        await conn.execute(
                            text(
                                "SELECT id FROM question_versions "
                                "WHERE question_id = CAST(:qid AS uuid) AND version_no = 1"
                            ),
                            {"qid": actual_qid},
                        )
                    ).scalar_one()
                )
            )

            for seq, opt in enumerate(option_list, start=1):
                await conn.execute(
                    text(
                        """
                        INSERT INTO question_options (
                            id, tenant_id, question_version_id, option_key, content_json, sequence_order
                        )
                        VALUES (
                            CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:qvid AS uuid),
                            :okey, CAST(:cjson AS jsonb), :seq
                        )
                        ON CONFLICT (question_version_id, option_key) DO NOTHING
                        """
                    ),
                    {
                        "id": str(_det_uuid(f"{tenant_id}:qopt", f"{lid}:{opt.key}")),
                        "tid": str(tenant_id),
                        "qvid": actual_qvid,
                        "okey": opt.key,
                        "cjson": json.dumps({"text": opt.text, "markdown": opt.text}, ensure_ascii=False),
                        "seq": seq,
                    },
                )

            rationale_json: dict[str, Any] = {
                "explanation_md": _normalize_unicode_preserve_case(str(raw_explanation or "")),
                "answer_source": str(raw_ans_source or "LEGACY_V1"),
                "ai_solved": False,
                "backfill": backfill_note,
            }
            if isinstance(raw_accepted, list) and raw_accepted:
                rationale_json["legacy_accepted_answers"] = raw_accepted
            await conn.execute(
                text(
                    """
                    INSERT INTO question_version_answers (
                        question_version_id, tenant_id, answer_schema, rationale_json, is_immutable
                    )
                    VALUES (CAST(:qvid AS uuid), CAST(:tid AS uuid), CAST(:ans AS jsonb), CAST(:rat AS jsonb), FALSE)
                    ON CONFLICT (question_version_id) DO NOTHING
                    """
                ),
                {
                    "qvid": actual_qvid,
                    "tid": str(tenant_id),
                    "ans": json.dumps(answer_schema, ensure_ascii=False),
                    "rat": json.dumps(rationale_json, ensure_ascii=False),
                },
            )
            if has_question_assets and image_asset:
                await conn.execute(
                    text(
                        """
                        INSERT INTO question_assets (question_version_id, asset_id, tenant_id)
                        VALUES (CAST(:qvid AS uuid), CAST(:aid AS uuid), CAST(:tid AS uuid))
                        ON CONFLICT (question_version_id, asset_id) DO NOTHING
                        """
                    ),
                    {"qvid": actual_qvid, "aid": image_asset, "tid": str(tenant_id)},
                )

            # An earlier run (or an older runner) may have left this version in the wrong shape. While it is not
            # frozen it is rewritten; a frozen one is a published fact and is never touched.
            if row_qv is None:
                await conn.execute(
                    text(
                        "UPDATE question_versions SET stem_json = CAST(:stem AS jsonb), "
                        "options_json = CAST(:opts AS jsonb) "
                        "WHERE id = CAST(:qvid AS uuid) AND is_immutable = FALSE "
                        "AND (stem_json IS DISTINCT FROM CAST(:stem AS jsonb) "
                        "     OR options_json IS DISTINCT FROM CAST(:opts AS jsonb))"
                    ),
                    {
                        "qvid": actual_qvid,
                        "stem": json.dumps(stem_json, ensure_ascii=False),
                        "opts": json.dumps(options_json, ensure_ascii=False),
                    },
                )
                await conn.execute(
                    text(
                        "UPDATE question_version_answers SET answer_schema = CAST(:ans AS jsonb), "
                        "rationale_json = CAST(:rat AS jsonb) "
                        "WHERE question_version_id = CAST(:qvid AS uuid) AND is_immutable = FALSE "
                        "AND (answer_schema IS DISTINCT FROM CAST(:ans AS jsonb) "
                        "     OR rationale_json IS DISTINCT FROM CAST(:rat AS jsonb))"
                    ),
                    {
                        "qvid": actual_qvid,
                        "ans": json.dumps(answer_schema, ensure_ascii=False),
                        "rat": json.dumps(rationale_json, ensure_ascii=False),
                    },
                )
                for opt in option_list:
                    await conn.execute(
                        text(
                            "UPDATE question_options SET content_json = CAST(:cjson AS jsonb) "
                            "WHERE question_version_id = CAST(:qvid AS uuid) AND option_key = :okey "
                            "AND content_json IS DISTINCT FROM CAST(:cjson AS jsonb) "
                            "AND EXISTS (SELECT 1 FROM question_versions v "
                            "            WHERE v.id = CAST(:qvid AS uuid) AND v.is_immutable = FALSE)"
                        ),
                        {
                            "qvid": actual_qvid,
                            "okey": opt.key,
                            "cjson": json.dumps({"text": opt.text, "markdown": opt.text}, ensure_ascii=False),
                        },
                    )

            if has_taxonomy_cols:
                await conn.execute(
                    text(
                        "UPDATE questions SET "
                        "primary_taxonomy_node_id = COALESCE(primary_taxonomy_node_id, CAST(:tax AS uuid)), "
                        "curriculum_node_id = COALESCE(curriculum_node_id, CAST(:curr AS uuid)) "
                        "WHERE id = CAST(:qid AS uuid)"
                    ),
                    {"tax": tax_node, "curr": curr_node, "qid": actual_qid},
                )
            await conn.execute(
                text(
                    "UPDATE questions SET current_version_id = COALESCE(current_version_id, CAST(:qvid AS uuid)) "
                    "WHERE id = CAST(:qid AS uuid)"
                ),
                {"qvid": actual_qvid, "qid": actual_qid},
            )
            # a question still in its backfilled state takes the operator's (new) decision; one a reviewer moved on
            # keeps what the reviewer decided
            await conn.execute(
                text(
                    "UPDATE questions SET verification_status = :ver, rights_status = :rights, "
                    "exam_framework_tags = CAST(:tags AS varchar[]) "
                    "WHERE id = CAST(:qid AS uuid) AND publication_status = 'DRAFT' "
                    "AND rights_status = 'PENDING_REVIEW' AND verification_status IN ('UNCHECKED', 'AUTO_VERIFIED') "
                    "AND (:ver <> verification_status OR :rights <> rights_status "
                    "     OR exam_framework_tags IS DISTINCT FROM CAST(:tags AS varchar[]))"
                ),
                {
                    "ver": five_axis.verification_status.value,
                    "rights": five_axis.rights_status.value,
                    "tags": tags,
                    "qid": actual_qid,
                },
            )
            if publication == "PUBLISHED":
                await conn.execute(
                    text(
                        "UPDATE questions SET publication_status = 'PUBLISHED' "
                        "WHERE id = CAST(:qid AS uuid) AND publication_status = 'DRAFT' "
                        "AND verification_status = 'VERIFIED' "
                        "AND rights_status IN ('OWNED', 'LICENSED', 'ALLOWED_DERIVATIVE') "
                        "AND current_version_id IS NOT NULL"
                    ),
                    {"qid": actual_qid},
                )
                # the trigger does this on PUBLISHED; stated here too so a schema without triggers is just as frozen
                await conn.execute(
                    text(
                        "UPDATE question_versions SET is_immutable = TRUE WHERE id = CAST(:qvid AS uuid) "
                        "AND is_immutable = FALSE AND EXISTS ("
                        "SELECT 1 FROM questions WHERE id = CAST(:qid AS uuid) AND publication_status = 'PUBLISHED')"
                    ),
                    {"qvid": actual_qvid, "qid": actual_qid},
                )
                await conn.execute(
                    text(
                        "UPDATE question_version_answers SET is_immutable = TRUE "
                        "WHERE question_version_id = CAST(:qvid AS uuid) AND is_immutable = FALSE AND EXISTS ("
                        "SELECT 1 FROM questions WHERE id = CAST(:qid AS uuid) AND publication_status = 'PUBLISHED')"
                    ),
                    {"qvid": actual_qvid, "qid": actual_qid},
                )

            if row_q is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="questions",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


async def _run_dedup_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
) -> StageExecutionStats:
    if not (
        await _target_ready(conn, "duplicate_clusters", {"id", "tenant_id", "cluster_type", "status"})
        and await _target_ready(conn, "duplicate_members", {"cluster_id", "candidate_id", "tenant_id"})
        and await _target_ready(conn, "question_candidates", {"id", "tenant_id", "content_hash", "structural_hash"})
    ):
        return StageExecutionStats(
            stage="dedup", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    cq_table = await _pick_legacy_table(
        conn, ("legacy_crawled_questions", "crawled_questions"), {"id", "status", "content", "question_type"}
    )
    if not cq_table:
        return StageExecutionStats(
            stage="dedup", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    res = await conn.execute(
        text(f"SELECT id, question_type, content, choices, status, duplicate_of FROM {cq_table} ORDER BY id")
    )
    rows = res.fetchall()

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    for start in range(0, len(rows), batch_size):
        chunk = rows[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for cqid, raw_qtype, raw_content, raw_choices, raw_status, dup_of in chunk:
            lid = f"cq:{cqid}"
            source_ids.append(lid)
            norm_status = str(raw_status or "").upper()
            if norm_status not in {"DUPLICATE", "SIMILAR", "NEEDS_REVIEW"}:
                skipped_reasons[lid] = f"SKIPPED_STATUS:{norm_status}"
                continue
            try:
                mapped_type = map_legacy_question_type(str(raw_qtype))
            except BackfillMappingError as exc:
                skipped_reasons[lid] = f"MAPPING_ERROR:{exc}"
                continue

            stem_nfc = _normalize_unicode_preserve_case(str(raw_content or ""))
            if not stem_nfc:
                skipped_reasons[lid] = "EMPTY_STEM"
                continue
            opts = [
                str(c.get("content") or "")
                for c in (raw_choices if isinstance(raw_choices, list) else [])
                if isinstance(c, dict)
            ]
            chash = compute_nfc_content_hash(stem_nfc, opts)
            shash = compute_nfc_structural_hash(stem_nfc, opts)

            cand_uuid = _det_uuid(f"{tenant_id}:qcand", lid)
            ins_c = await conn.execute(
                text(
                    """
                    INSERT INTO question_candidates (
                        id, tenant_id, acquisition_method, item_type, payload_json,
                        content_hash, structural_hash, acquisition_status, verification_status,
                        rights_status, candidate_status
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), 'WEB_CRAWL', :itype, CAST(:payload AS jsonb),
                        :chash, :shash, 'EXTRACTED', 'UNCHECKED', 'PENDING_REVIEW', 'NEEDS_REVIEW'
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(cand_uuid),
                    "tid": str(tenant_id),
                    "itype": mapped_type.value,
                    "payload": json.dumps({"stem_md": stem_nfc, "legacy_crawled_id": int(cqid)}, ensure_ascii=False),
                    "chash": chash,
                    "shash": shash,
                },
            )
            row_c = ins_c.fetchone()

            if norm_status in {"DUPLICATE", "SIMILAR"}:
                ctype = "EXACT" if norm_status == "DUPLICATE" else "STRUCTURAL_VARIANT"
                hval = chash if ctype == "EXACT" else shash
                cl_uuid = _det_uuid(f"{tenant_id}:dupcluster", f"{ctype}:{hval}")
                canon_q = _det_uuid(f"{tenant_id}:question", str(dup_of)) if dup_of is not None else None
                await conn.execute(
                    text(
                        """
                        INSERT INTO duplicate_clusters (id, tenant_id, cluster_type, canonical_question_id, status)
                        VALUES (CAST(:id AS uuid), CAST(:tid AS uuid), :ctype, CAST(:cqid AS uuid), 'PENDING_REVIEW')
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "id": str(cl_uuid),
                        "tid": str(tenant_id),
                        "ctype": ctype,
                        "cqid": str(canon_q) if canon_q else None,
                    },
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO duplicate_members (cluster_id, candidate_id, tenant_id, similarity_score)
                        VALUES (CAST(:clid AS uuid), CAST(:cid AS uuid), CAST(:tid AS uuid), :sim)
                        ON CONFLICT (cluster_id, candidate_id) DO NOTHING
                        """
                    ),
                    {
                        "clid": str(cl_uuid),
                        "cid": str(cand_uuid),
                        "tid": str(tenant_id),
                        "sim": 1.0 if ctype == "EXACT" else 0.9,
                    },
                )

            if row_c is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="dedup",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


async def _run_assessments_stage(
    conn: AsyncSession | AsyncConnection,
    tenant_id: uuid.UUID,
    batch_size: int,
    *,
    options: BackfillOptions | None = None,
) -> StageExecutionStats:
    """Legacy exams -> V11.3 papers, written the way `assembly` writes them.

    A paper is a DRAFT version (not frozen, no key yet) with every question as an `assessment_items` row: section from
    the item type, `sequence_order` 1..N, THPTQG 2025+ points. Only with `--auto-publish-cleared`, and only when every
    question of the paper is itself published, VERIFIED and rights-cleared, is the version frozen, its self-contained
    answer key written (`items` -> answer schema per question version) and the paper PUBLISHED."""
    options = options or BackfillOptions()
    if not (
        await _target_ready(conn, "assessments", {"id", "tenant_id", "title", "subject_code"})
        and await _target_ready(
            conn, "assessment_versions", {"id", "tenant_id", "assessment_id", "structure_snapshot_json"}
        )
        and await _target_ready(
            conn, "assessment_answer_keys", {"assessment_version_id", "key_revision_no", "answer_key_payload_json"}
        )
        and await _target_ready(
            conn, "assessment_items", {"assessment_version_id", "question_version_id", "sequence_order", "points"}
        )
        and await _target_ready(conn, "scoring_scheme_versions", {"id", "code", "rules_json"})
    ):
        return StageExecutionStats(
            stage="assessments", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    ex_table = await _pick_legacy_table(conn, ("legacy_exams", "exams"), {"id", "title", "duration_seconds"})
    if not ex_table:
        return StageExecutionStats(
            stage="assessments", source_count=0, inserted_count=0, existing_count=0, skipped_count=0, executed=False
        )

    scope = _scope_for(tenant_id)
    eq_table = await _pick_legacy_table(
        conn, ("legacy_exam_questions", "exam_questions"), {"exam_id", "question_id", "position"}
    )
    ex_cols = await _table_columns(conn, ex_table)
    cat_table = await _pick_legacy_table(conn, ("legacy_categories", "categories"), {"id", "name"})
    ku_table = await _pick_legacy_table(conn, ("legacy_knowledge_units", "knowledge_units"), {"id", "subject", "grade"})
    q_table = await _pick_legacy_table(conn, ("legacy_questions", "questions"), {"id", "content", "question_type"})
    ak_table = await _pick_legacy_table(conn, ("legacy_answer_keys", "answer_keys"), {"category_id", "code", "answers"})

    # the scoring scheme of the framework: the seeded one when it exists, else the same rules written here
    scheme_row = (
        await conn.execute(
            text(
                "SELECT id FROM scoring_scheme_versions WHERE rules_json->>'framework_code' = 'THPTQG_2025' "
                "ORDER BY code LIMIT 1"
            )
        )
    ).first()
    if scheme_row is None:
        await conn.execute(
            text(
                """
                INSERT INTO scoring_scheme_versions (id, code, rules_json)
                VALUES (CAST(:id AS uuid), 'THPTQG_2025_DEFAULT', CAST(:rules AS jsonb))
                ON CONFLICT (code) DO NOTHING
                """
            ),
            {
                "id": str(_det_uuid("global:scoring_scheme", "THPTQG_2025_DEFAULT")),
                "rules": json.dumps(
                    {
                        "framework_code": "THPTQG_2025",
                        "part_i_mcq": {"points_per_question": "0.25"},
                        "part_ii_tf4": {
                            "points_by_correct_subitems": {
                                "0": "0.00",
                                "1": "0.10",
                                "2": "0.25",
                                "3": "0.50",
                                "4": "1.00",
                            }
                        },
                        "part_iii_short": {
                            "max_chars": 4,
                            "decimal_separators": [",", "."],
                            "allow_thousand_separator": False,
                            "points_per_question_by_subject": {
                                "MATH": "0.50",
                                "BIOLOGY": "0.25",
                                "PHYSICS": "0.25",
                                "CHEMISTRY": "0.25",
                            },
                        },
                    }
                ),
            },
        )
        scheme_row = (
            await conn.execute(text("SELECT id FROM scoring_scheme_versions WHERE code = 'THPTQG_2025_DEFAULT'"))
        ).first()
    assert scheme_row is not None
    actual_scheme_id = str(scheme_row[0])

    # categories (to find an exam's subject and grade), per-question unit subject / grade, and V1 answer keys
    cats: dict[int, tuple[int | None, str]] = {}
    if cat_table:
        for cid, pid, name in (await conn.execute(text(f"SELECT id, parent_id, name FROM {cat_table}"))).fetchall():
            cats[int(cid)] = (int(pid) if pid is not None else None, str(name or ""))
    question_unit: dict[int, tuple[str, int | None]] = {}
    if ku_table and q_table and "knowledge_unit_id" in await _table_columns(conn, q_table):
        unit_res = await conn.execute(
            text(
                f"SELECT q.id, ku.subject, ku.grade FROM {q_table} q JOIN {ku_table} ku ON ku.id = q.knowledge_unit_id"
            )
        )
        for qid_, subj_, grade_ in unit_res.fetchall():
            question_unit[int(qid_)] = (_norm_subject_token(str(subj_ or "")), int(grade_) if grade_ else None)
    legacy_keys: dict[int, dict[str, Any]] = {}
    if ak_table:
        for cat_, _code, answers_ in (
            await conn.execute(text(f"SELECT category_id, code, answers FROM {ak_table} ORDER BY category_id, code"))
        ).fetchall():
            answers_obj = json.loads(answers_) if isinstance(answers_, str) else answers_
            if isinstance(answers_obj, dict):
                legacy_keys.setdefault(int(cat_), answers_obj)  # the first code of the category

    def col(name: str, default: str) -> str:
        return name if name in ex_cols else default

    res = await conn.execute(
        text(
            f"SELECT id, title, duration_seconds, {col('access_tier', "'FREE'")}, "
            f"{col('origin_type', 'NULL')}, {col('root_id', 'NULL')}, {col('category_id', 'NULL')}, "
            f"{col('is_published', 'TRUE')} FROM {ex_table} ORDER BY id"
        )
    )
    rows = res.fetchall()

    source_ids: list[str] = []
    migrated_ids: list[str] = []
    skipped_reasons: dict[str, str] = {}
    inserted = 0
    existing = 0
    batches = 0

    for start in range(0, len(rows), batch_size):
        chunk = rows[start : start + batch_size]
        batches += 1
        await _set_tenant_rls(conn, tenant_id)
        for ex_id, title, duration, access_tier, origin_type, root_id, category_id, is_published in chunk:
            lid = str(ex_id)
            source_ids.append(lid)
            if not title or not str(title).strip():
                skipped_reasons[lid] = "EMPTY_EXAM_TITLE"
                continue

            aid = _det_uuid(f"{tenant_id}:assessment", lid)
            avid = _det_uuid(f"{tenant_id}:assessment_ver", f"{lid}:1")

            legacy_questions: list[tuple[int, int]] = []  # (question id, position)
            if eq_table:
                q_res = await conn.execute(
                    text(
                        f"SELECT question_id, position FROM {eq_table} "
                        "WHERE exam_id = :eid ORDER BY position ASC, question_id ASC"
                    ),
                    {"eid": ex_id},
                )
                legacy_questions = [(int(q), int(p or 0)) for q, p in q_res.fetchall()]

            found: dict[str, Any] = {}
            if legacy_questions:
                v_res = await conn.execute(
                    text(
                        """
                        SELECT q.stable_code, q.item_type, q.publication_status, q.verification_status, q.rights_status,
                               q.current_version_id, v.id, v.content_hash, v.numeric_parse_policy_json,
                               a.answer_schema
                        FROM questions q
                        JOIN question_versions v ON v.question_id = q.id AND v.version_no = 1
                        LEFT JOIN question_version_answers a ON a.question_version_id = v.id
                        WHERE q.tenant_id = CAST(:tid AS uuid) AND q.stable_code = ANY(CAST(:codes AS text[]))
                        """
                    ),
                    {"tid": str(tenant_id), "codes": [format_legacy_stable_code(q) for q, _ in legacy_questions]},
                )
                found = {str(r[0]): r for r in v_res.fetchall()}

            # subject and grade: from the exam's category tree, else from what its questions are about
            chain_names: list[str] = []
            cursor = int(category_id) if category_id is not None else (int(root_id) if root_id is not None else None)
            seen_cat: set[int] = set()
            while cursor is not None and cursor in cats and cursor not in seen_cat:
                seen_cat.add(cursor)
                chain_names.append(cats[cursor][1])
                cursor = cats[cursor][0]
            root_name = chain_names[-1] if chain_names else ""
            if root_id is not None and int(root_id) in cats:
                root_name = cats[int(root_id)][1]
            recognized = {"MATH", "PHYSICS", "CHEMISTRY", "BIOLOGY"}
            subject = _norm_subject_token(root_name)
            unit_subjects = Counter(
                question_unit[q][0] for q, _ in legacy_questions if q in question_unit and question_unit[q][0]
            )
            if subject not in recognized and unit_subjects:
                subject = unit_subjects.most_common(1)[0][0]
            subject = subject or "GENERAL"
            unit_grades = Counter(
                question_unit[q][1]
                for q, _ in legacy_questions
                if q in question_unit and question_unit[q][1] in {10, 11, 12}
            )
            grade_no: int | None = unit_grades.most_common(1)[0][0] if unit_grades else None
            if grade_no is None:
                for name in chain_names:
                    m = _GRADE_IN_NAME_RE.search(name)
                    if m:
                        grade_no = int(m.group(1) or m.group(2))
                        break
            grade_band = f"GRADE_{grade_no}" if grade_no else "GRADE_UNKNOWN"

            # the items: section from the item type, then the legacy position; sequence_order 1..N
            items_raw: list[tuple[int, int, Any]] = []
            missing = 0
            for qid_, pos in legacy_questions:
                found_row = found.get(format_legacy_stable_code(qid_))
                if found_row is None:
                    missing += 1
                    continue
                items_raw.append((qid_, pos, found_row))
            items_raw.sort(
                key=lambda t: (SECTION_RANK.get(SECTION_OF_ITEM_TYPE.get(str(t[2][1]), "PART_IV_ESSAY"), 3), t[1], t[0])
            )

            snapshot_items: list[dict[str, Any]] = []
            item_rows: list[tuple[uuid.UUID, str, str, int, Decimal]] = []
            key_items: dict[str, dict[str, Any]] = {}
            all_cleared = bool(items_raw) and missing == 0
            for seq, (_qid, _pos, qrow) in enumerate(items_raw, start=1):
                item_type = str(qrow[1])
                section = SECTION_OF_ITEM_TYPE.get(item_type, "PART_IV_ESSAY")
                if item_type == "SINGLE_CHOICE":
                    points = POINTS_MCQ
                elif item_type == "CLUSTER_TRUE_FALSE":
                    points = POINTS_TF4
                elif item_type == "SHORT_NUMERIC":
                    points = POINTS_SHORT_BY_SUBJECT.get(subject, POINTS_SHORT_DEFAULT)
                else:
                    points = POINTS_ESSAY_DEFAULT
                qv_id = str(qrow[6])
                schema = json.loads(qrow[9]) if isinstance(qrow[9], str) else qrow[9]
                policy = json.loads(qrow[8]) if isinstance(qrow[8], str) else (qrow[8] or {})
                if (
                    qrow[2] != "PUBLISHED"
                    or qrow[3] != "VERIFIED"
                    or qrow[4] not in CLEARED_RIGHTS
                    or str(qrow[5]) != qv_id
                    or schema is None
                ):
                    all_cleared = False
                item_rows.append((_det_uuid(f"{tenant_id}:aitem", f"{avid}:{seq}"), qv_id, section, seq, points))
                snapshot_items.append(
                    {
                        "question_version_id": qv_id,
                        "stimulus_id": None,
                        "section_code": section,
                        "sequence_order": seq,
                        "points": str(points.quantize(Decimal("0.01"))),
                        "content_hash": str(qrow[7]),
                    }
                )
                key_items[qv_id] = {
                    "item_type": item_type,
                    "section_code": section,
                    "sequence_order": seq,
                    "points": str(points),
                    "numeric_parse_policy": policy,
                    "answer_source": "SNAPSHOT",
                    "answer_schema": schema,
                }

            # the legacy answer key of the exam's category must agree with the questions' own keys
            legacy_key_conflict = False
            key_source = legacy_keys.get(int(category_id)) if category_id is not None else None
            if key_source is not None:
                for seq, (_q, _p, qrow) in enumerate(items_raw, start=1):
                    schema_obj = json.loads(qrow[9]) if isinstance(qrow[9], str) else (qrow[9] or {})
                    legacy_answer = key_source.get(str(seq))
                    if (
                        str(qrow[1]) == "SINGLE_CHOICE"
                        and isinstance(legacy_answer, str)
                        and legacy_answer.strip().upper() in {"A", "B", "C", "D"}
                        and schema_obj.get("correct_option") != legacy_answer.strip().upper()
                    ):
                        legacy_key_conflict = True

            total_points = sum((p for *_rest, p in item_rows), Decimal("0")).quantize(Decimal("0.01"))
            norm_origin = str(origin_type or "").upper()
            if norm_origin in {"ORIGINAL", "AUTHORED"}:
                rights = "OWNED"
            elif options.trusts(origin_type=origin_type):
                rights = "ALLOWED_DERIVATIVE"
            else:
                rights = "PENDING_REVIEW"
            norm_tier = "STUDENT_PRO" if str(access_tier or "").upper() == "PRO" else "FREE"
            publish = (
                options.auto_publish_cleared
                and all_cleared
                and rights in CLEARED_RIGHTS
                and bool(is_published)
                and not legacy_key_conflict
            )

            ins_a = await conn.execute(
                text(
                    """
                    INSERT INTO assessments (
                        id, tenant_id, visibility_scope, title, subject_code, grade_band, exam_type_code,
                        access_tier, verification_status, rights_status, publication_status
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), :scope, :title, :subj, :gband, 'THPTQG',
                        :tier, 'UNCHECKED', :rights, 'DRAFT'
                    )
                    ON CONFLICT (id) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "id": str(aid),
                    "tid": str(tenant_id),
                    "scope": scope,
                    "title": str(title)[:500],
                    "subj": subject[:50],
                    "gband": grade_band[:30],
                    "tier": norm_tier,
                    "rights": rights,
                },
            )
            row_a = ins_a.fetchone()
            snapshot = {
                "assessment_version_id": str(avid),
                "framework_code": "THPTQG_2025",
                "subject_code": subject,
                "duration_seconds": max(60, int(duration or 5400)),
                "total_points": str(total_points),
                "items": snapshot_items,
            }
            await conn.execute(
                text(
                    """
                    INSERT INTO assessment_versions (
                        id, tenant_id, assessment_id, version_no, scoring_scheme_id,
                        duration_seconds, total_points, structure_snapshot_json, is_immutable, published_at
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:aid AS uuid), 1,
                        CAST(:sid AS uuid), :dur, :total, CAST(:snap AS jsonb), FALSE, NULL
                    )
                    ON CONFLICT (assessment_id, version_no) DO NOTHING
                    """
                ),
                {
                    "id": str(avid),
                    "tid": str(tenant_id),
                    "aid": str(aid),
                    "sid": actual_scheme_id,
                    "dur": snapshot["duration_seconds"],
                    "total": total_points,
                    "snap": json.dumps(snapshot, ensure_ascii=False),
                },
            )
            actual_avid = str(
                (
                    await conn.execute(
                        text(
                            "SELECT id FROM assessment_versions "
                            "WHERE assessment_id = CAST(:aid AS uuid) AND version_no = 1"
                        ),
                        {"aid": str(aid)},
                    )
                ).scalar_one()
            )
            for item_id, qv_id, section, seq, points in item_rows:
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_items (
                            id, tenant_id, assessment_version_id, question_version_id, section_code,
                            sequence_order, points
                        )
                        VALUES (
                            CAST(:id AS uuid), CAST(:tid AS uuid), CAST(:avid AS uuid), CAST(:qv AS uuid),
                            :section, :seq, :points
                        )
                        ON CONFLICT (assessment_version_id, sequence_order) DO NOTHING
                        """
                    ),
                    {
                        "id": str(item_id),
                        "tid": str(tenant_id),
                        "avid": actual_avid,
                        "qv": qv_id,
                        "section": section,
                        "seq": seq,
                        "points": points,
                    },
                )

            if publish:
                payload = {
                    "assessment_version_id": actual_avid,
                    "scoring_scheme_id": actual_scheme_id,
                    "total_points": str(total_points),
                    "items": key_items,
                }
                canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                await conn.execute(
                    text(
                        """
                        INSERT INTO assessment_answer_keys (
                            assessment_version_id, key_revision_no, tenant_id, is_current,
                            answer_key_payload_json, key_checksum_sha256, change_reason
                        )
                        VALUES (
                            CAST(:avid AS uuid), 1, CAST(:tid AS uuid), TRUE,
                            CAST(:payload AS jsonb), :sha, 'INITIAL_PUBLISH'
                        )
                        ON CONFLICT (assessment_version_id, key_revision_no) DO NOTHING
                        """
                    ),
                    {
                        "avid": actual_avid,
                        "tid": str(tenant_id),
                        "payload": json.dumps(payload, ensure_ascii=False),
                        "sha": _sha256_text(canonical),
                    },
                )
                await conn.execute(
                    text(
                        "UPDATE assessment_versions SET is_immutable = TRUE, "
                        "published_at = COALESCE(published_at, now()) "
                        "WHERE id = CAST(:avid AS uuid) AND is_immutable = FALSE"
                    ),
                    {"avid": actual_avid},
                )
                await conn.execute(
                    text(
                        "UPDATE assessments SET verification_status = 'VERIFIED', publication_status = 'PUBLISHED', "
                        "current_version_id = CAST(:avid AS uuid) "
                        "WHERE id = CAST(:aid AS uuid) AND publication_status = 'DRAFT'"
                    ),
                    {"avid": actual_avid, "aid": str(aid)},
                )

            if row_a is not None:
                inserted += 1
            else:
                existing += 1
            migrated_ids.append(lid)

    report = compute_batch_reconciliation_report(
        source_legacy_ids=source_ids,
        migrated_legacy_ids=migrated_ids,
        skipped_reasons=skipped_reasons,
    )
    return StageExecutionStats(
        stage="assessments",
        source_count=len(source_ids),
        inserted_count=inserted,
        existing_count=existing,
        skipped_count=len(skipped_reasons),
        skipped_reasons=skipped_reasons,
        reconciliation=report,
        batches_executed=batches,
    )


async def run_backfill(
    conn: AsyncSession | AsyncConnection,
    *,
    tenant_id: uuid.UUID = DEFAULT_SYSTEM_TENANT_ID,
    batch_size: int = DEFAULT_BATCH_SIZE,
    subject_filter: Sequence[str] | None = None,
    grades_filter: Sequence[int] | None = None,
    second_pass_created_count: int | None = None,
    options: BackfillOptions | None = None,
) -> BackfillExecutionSummary:
    """Execute idempotent batched backfill in strict dependency order per BACKFILL_MAP.md section 6."""
    if batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")
    options = options or BackfillOptions()
    if not options.is_fail_closed:
        logger.warning(
            "backfill runs with explicit trust flags into tenant %s: %s", tenant_id, json.dumps(options.describe())
        )

    stages = (
        await _run_assets_stage(conn, tenant_id, batch_size),
        await _run_sources_stage(conn, tenant_id, batch_size),
        await _run_taxonomy_stage(conn, tenant_id, batch_size),
        await _run_curriculum_stage(conn, tenant_id, batch_size),
        await _run_content_stage(conn, tenant_id, batch_size, options=options),
        await _run_questions_stage(
            conn,
            tenant_id,
            batch_size,
            subject_filter=subject_filter,
            grades_filter=grades_filter,
            options=options,
        ),
        await _run_dedup_stage(conn, tenant_id, batch_size),
        await _run_assessments_stage(conn, tenant_id, batch_size, options=options),
    )

    total_source = sum(s.source_count for s in stages)
    total_inserted = sum(s.inserted_count for s in stages)
    total_existing = sum(s.existing_count for s in stages)
    total_skipped = sum(s.skipped_count for s in stages)
    all_balanced = all(s.reconciliation is None or s.reconciliation.balanced for s in stages)

    return BackfillExecutionSummary(
        tenant_id=tenant_id,
        batch_size=batch_size,
        stages=stages,
        total_source_rows=total_source,
        total_inserted_rows=total_inserted,
        total_existing_rows=total_existing,
        total_skipped_rows=total_skipped,
        all_balanced=all_balanced,
        is_second_pass_zero_inserts=(
            second_pass_created_count == 0 if second_pass_created_count is not None else total_inserted == 0
        ),
    )


async def _resolve_target_tenant(conn: AsyncConnection, target: str) -> uuid.UUID:
    """`--target-tenant`: a UUID, `SYSTEM_PUBLIC` (the shared library), or the slug of a school's tenant."""
    cleaned = target.strip()
    if cleaned.upper() in {"SYSTEM", "SYSTEM_PUBLIC"}:
        return DEFAULT_SYSTEM_TENANT_ID
    try:
        return uuid.UUID(cleaned)
    except ValueError:
        pass
    row = (await conn.execute(text("SELECT id FROM tenants WHERE slug = :slug"), {"slug": cleaned.lower()})).first()
    if row is None:
        raise ValueError(f"no tenant with slug {cleaned!r}")
    return uuid.UUID(str(row[0]))


async def _run_cli_async(
    database_url: str,
    *,
    tenant_id: uuid.UUID | None,
    target_tenant: str | None,
    batch_size: int,
    subjects: Sequence[str] | None,
    grades: Sequence[int] | None,
    options: BackfillOptions,
) -> BackfillExecutionSummary:
    engine = create_async_engine(database_url, echo=False)
    try:
        async with engine.begin() as conn:
            resolved = tenant_id if tenant_id is not None else DEFAULT_SYSTEM_TENANT_ID
            if target_tenant:
                resolved = await _resolve_target_tenant(conn, target_tenant)
                if tenant_id is not None and tenant_id != resolved:
                    raise ValueError("--tenant-id and --target-tenant name different tenants")
            return await run_backfill(
                conn,
                tenant_id=resolved,
                batch_size=batch_size,
                subject_filter=subjects,
                grades_filter=grades,
                options=options,
            )
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ULP V11.3 Idempotent Legacy Backfill Runner (TASK-23)")
    parser.add_argument("--database-url", required=True, help="Async SQLAlchemy PostgreSQL URL")
    parser.add_argument("--tenant-id", default=None, help="Target UUID tenant_id (default: the system tenant)")
    parser.add_argument(
        "--target-tenant",
        default=None,
        help="Where to write: SYSTEM_PUBLIC (shared library), a tenant UUID or a tenant slug. A school's own tenant "
        "lets its admin review the rows in the UI; rows there are TENANT_PRIVATE.",
    )
    parser.add_argument(
        "--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="Rows processed per batch (default: 500)"
    )
    parser.add_argument("--subjects", default="", help="Optional comma-separated subjects, e.g. MATH,PHYSICS")
    parser.add_argument("--grades", default="", help="Optional comma-separated grades, e.g. 10,11,12")
    parser.add_argument(
        "--trusted-rights-origin",
        default="",
        help="Origins you declare lawful, comma-separated: AUTHORED, ALL, or source names / crawl sites "
        "(matched on source_type and the host of source_url). Their rows get rights ALLOWED_DERIVATIVE (OWNED for "
        "AUTHORED); everything else stays PENDING_REVIEW. Needs --audit-reason.",
    )
    parser.add_argument(
        "--auto-publish-cleared",
        action="store_true",
        help="Publish rows that are VERIFIED and rights-cleared and pass the V11.3 publish gates (questions, "
        "content, papers whose every question is published). Without it nothing is published. Needs --audit-reason.",
    )
    parser.add_argument(
        "--trust-legacy-verified",
        action="store_true",
        help="Count a V1 is_verified row that has an answer_source as VERIFIED. Needs --audit-reason.",
    )
    parser.add_argument("--audit-reason", default="", help="Why the trust flags are used (kept with every question)")
    args = parser.parse_args(argv)

    trusted = frozenset(t.strip().upper() for t in args.trusted_rights_origin.split(",") if t.strip())
    options = BackfillOptions(
        trusted_rights_origins=trusted,
        auto_publish_cleared=bool(args.auto_publish_cleared),
        trust_legacy_verified=bool(args.trust_legacy_verified),
        audit_reason=args.audit_reason.strip() or None,
    )
    if not options.is_fail_closed and not options.audit_reason:
        parser.error(
            "--audit-reason is required with --trusted-rights-origin, --auto-publish-cleared or --trust-legacy-verified"
        )

    subjects = [s.strip() for s in args.subjects.split(",") if s.strip()] or None
    grades = [int(g.strip()) for g in args.grades.split(",") if g.strip()] or None
    summary = asyncio.run(
        _run_cli_async(
            args.database_url,
            tenant_id=uuid.UUID(args.tenant_id) if args.tenant_id else None,
            target_tenant=args.target_tenant,
            batch_size=args.batch_size,
            subjects=subjects,
            grades=grades,
            options=options,
        )
    )
    print(
        json.dumps(
            {
                "tenant_id": str(summary.tenant_id),
                "visibility_scope": _scope_for(summary.tenant_id),
                "options": options.describe(),
                "batch_size": summary.batch_size,
                "total_source_rows": summary.total_source_rows,
                "total_inserted_rows": summary.total_inserted_rows,
                "total_existing_rows": summary.total_existing_rows,
                "total_skipped_rows": summary.total_skipped_rows,
                "all_balanced": summary.all_balanced,
                "stages": [
                    {
                        "stage": s.stage,
                        "source": s.source_count,
                        "inserted": s.inserted_count,
                        "existing": s.existing_count,
                        "skipped": s.skipped_count,
                        "skipped_reasons": dict(sorted(s.skipped_reasons.items())[:20]),
                        "balanced": s.reconciliation.balanced if s.reconciliation else True,
                    }
                    for s in summary.stages
                ],
            },
            indent=2,
        )
    )
    return 0 if summary.all_balanced else 1


if __name__ == "__main__":
    raise SystemExit(main())
