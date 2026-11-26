"""Offline V1 -> V11.3 reconciliation, pre-flight audit & Pha 4 decommission checker.

Usage:
    python -m app.ops.v1_reconcile_report --phase pre --json-out ./tmp/reconcile_pre.json
    python -m app.ops.v1_reconcile_report --phase post --sample-size 100 --json-out ./tmp/reconcile_post.json
    python -m app.ops.v1_reconcile_report --phase pha4-check --json-out ./tmp/reconcile_pha4.json

Design constraints:
- Strictly read-only across all phases (every query runs inside a rolled-back transaction
  with `set_config('app.current_tenant_id', :tid, true)` where applicable).
- Obeys `.importlinter` contract `ops-is-offline-tooling` (uses only stdlib, `sqlalchemy`,
  `app.config`, and `app.platform.rls.LEGACY_TABLES` — never `app.modules.*` or `app.legacy_schema`).
  The row-by-row check (`--phase post`, Pha 4 runbook step 3) also uses the backfill's own id / slug / text
  normalisation helpers (`app.ops.run_backfill`): it derives exactly what the backfill wrote, never a drifting copy.

Row-by-row reconciliation (`row_reconciliation` in the post report; any failure fails the phase):
- every `exams` row -> its paper (`assessments.id` = the backfill's deterministic id): title as written, and the set of
  its questions (`LEG-<question id>` stable codes of `exam_questions`) equal to the questions of `assessment_items`;
- every `library_documents` row -> its content item (by the backfill's slug): version 1 with the same title and the
  same body markdown (NFC-normalised), and its stored file (`storage_key` -> `assets.object_key`) with the same
  SHA-256 when V1 recorded a checksum.
A V1 row the backfill skipped by design (an exam without a title) is a failure too: dropping the table would lose it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import uuid
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.platform.rls import LEGACY_TABLES

DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000000"

V113_TARGET_TABLES: tuple[str, ...] = (
    "assets",
    "sources",
    "taxonomy_nodes",
    "curriculum_nodes",
    "taxonomy_mappings",
    "content_items",
    "content_versions",
    "questions",
    "question_versions",
    "question_version_answers",
    "assessments",
    "assessment_items",
    "assessment_answer_keys",
)

LEAK_KEYS: frozenset[str] = frozenset(
    {
        "is_correct",
        "accepted_answers",
        "correct_answer",
        "correct_answers",
        "correct_option",
        "correct_options",
        "answer_schema",
        "answer_key",
    }
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SQL_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_SQL_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def normalize_async_database_url(database_url: str) -> str:
    raw = (database_url or "").strip()
    if raw.startswith("postgres://"):
        return "postgresql+asyncpg://" + raw[len("postgres://") :]
    if raw.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw[len("postgresql://") :]
    return raw


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return f'"{name}"'


def extract_source_domain(url: str | None) -> str:
    """Normalize a legacy `source_url` into its lowercase host (stripping leading `www.`)."""
    raw = str(url or "").strip()
    if not raw:
        return "NO_SOURCE_URL"
    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return "UNKNOWN_HOST"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "UNKNOWN_HOST"
    return host[4:] if host.startswith("www.") else host


def parse_short_answer_numeric(raw: Any) -> tuple[bool, float | None, str | None]:
    """Validate whether a V1 `SHORT_ANSWER` `accepted_answers` payload parses cleanly as finite number(s)."""
    if raw is None or isinstance(raw, bool):
        return False, None, "EMPTY_OR_BOOLEAN"

    if isinstance(raw, (int, float, Decimal)):
        val = float(raw)
        if not math.isfinite(val):
            return False, None, "NON_FINITE_NUMBER"
        return True, val, None

    if isinstance(raw, str):
        cleaned = raw.strip().replace(" ", "").replace(",", ".")
        if not cleaned:
            return False, None, "EMPTY_STRING"
        try:
            dec = Decimal(cleaned)
        except InvalidOperation:
            return False, None, f"UNPARSEABLE_STRING:{raw!r}"
        val = float(dec)
        if not math.isfinite(val):
            return False, None, "NON_FINITE_NUMBER"
        return True, val, None

    if isinstance(raw, list):
        if not raw:
            return False, None, "EMPTY_LIST"
        first_val: float | None = None
        for idx, item in enumerate(raw):
            ok, parsed, reason = parse_short_answer_numeric(item)
            if not ok:
                return False, None, f"ITEM_{idx}_{reason}"
            if first_val is None:
                first_val = parsed
        return True, first_val, None

    if isinstance(raw, dict):
        for key in ("values", "answers", "accepted_answers", "value", "answer"):
            if key in raw and raw[key] is not None:
                return parse_short_answer_numeric(raw[key])
        return False, None, "DICT_WITHOUT_NUMERIC_VALUES"

    return False, None, f"UNSUPPORTED_TYPE:{type(raw).__name__}"


def find_answer_leaks(payload: Any, path: str = "$") -> list[dict[str, str]]:
    """Recursively scan JSON payload for forbidden answer keys (`is_correct`, `accepted_answers`, etc.)."""
    leaks: list[dict[str, str]] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            key_str = str(key)
            child_path = f"{path}.{key_str}"
            if key_str.lower() in LEAK_KEYS:
                leaks.append({"path": child_path, "key": key_str})
            leaks.extend(find_answer_leaks(value, child_path))
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            leaks.extend(find_answer_leaks(item, f"{path}[{idx}]"))
    return leaks


def validate_assessment_answer_key_integrity(
    *,
    assessment_version_id: str,
    version_scoring_scheme_id: str | None,
    item_question_version_ids: list[str],
    answer_key_payload: Any,
    require_answer_key: bool = True,
) -> list[str]:
    """Validate that an assessment with items has a matching `answer_key_payload_json` with `scoring_scheme_id`."""
    errors: list[str] = []
    if answer_key_payload is None:
        return ["MISSING_CURRENT_ANSWER_KEY"] if require_answer_key else []
    if not isinstance(answer_key_payload, dict):
        return ["ANSWER_KEY_PAYLOAD_NOT_DICT"]

    payload_scheme = answer_key_payload.get("scoring_scheme_id")
    if payload_scheme is None or not str(payload_scheme).strip():
        errors.append("MISSING_SCORING_SCHEME_ID_IN_PAYLOAD")
    elif version_scoring_scheme_id and str(payload_scheme).strip() != str(version_scoring_scheme_id).strip():
        errors.append(
            f"SCORING_SCHEME_MISMATCH(version={version_scoring_scheme_id},payload={payload_scheme})"
        )

    items_map = answer_key_payload.get("items")
    keyed_source: dict[str, Any] = items_map if isinstance(items_map, dict) else answer_key_payload
    missing_qvs = [qid for qid in item_question_version_ids if qid not in keyed_source]
    if missing_qvs:
        errors.append(f"MISSING_ITEM_KEYS(count={len(missing_qvs)},sample={missing_qvs[:5]})")

    _ = assessment_version_id
    return errors


def find_legacy_table_references(sql_source: str, legacy_tables: frozenset[str] = LEGACY_TABLES) -> list[str]:
    """Find standalone identifier references to any V1 table inside SQL source (ignoring SQL comments)."""
    if not sql_source:
        return []
    stripped = _SQL_BLOCK_COMMENT_RE.sub(" ", _SQL_LINE_COMMENT_RE.sub(" ", sql_source))
    ordered = sorted(legacy_tables)
    if not ordered:
        return []
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(name) for name in ordered) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )
    found = sorted({match.group(1).lower() for match in pattern.finditer(stripped)})
    return found


async def _set_tenant_rls(conn: AsyncConnection, tenant_id: str) -> None:
    await conn.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )


async def _existing_tables(conn: AsyncConnection) -> set[str]:
    res = await conn.execute(
        text(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = current_schema()
              AND table_type = 'BASE TABLE'
            """
        )
    )
    return {str(r[0]) for r in res.fetchall()}


async def _table_columns(conn: AsyncConnection, table_name: str) -> set[str]:
    res = await conn.execute(
        text(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = :tname
            """
        ),
        {"tname": table_name},
    )
    return {str(r[0]) for r in res.fetchall()}


async def _count_table(
    conn: AsyncConnection,
    table_name: str,
    where_sql: str = "",
    params: dict[str, Any] | None = None,
) -> int:
    qtable = _quote_ident(table_name)
    sql = f"SELECT count(*) FROM {qtable}"
    if where_sql:
        sql += f" WHERE {where_sql}"
    res = await conn.execute(text(sql), params or {})
    return int(res.scalar_one() or 0)


async def run_pre_phase(conn: AsyncConnection) -> dict[str, Any]:
    existing = await _existing_tables(conn)
    sorted_legacy = sorted(LEGACY_TABLES)

    v1_tables: dict[str, dict[str, Any]] = {}
    for tbl in sorted_legacy:
        if tbl in existing:
            cnt = await _count_table(conn, tbl)
            v1_tables[tbl] = {"exists": True, "row_count": cnt}
        else:
            v1_tables[tbl] = {"exists": False, "row_count": None}

    breakdowns: dict[str, Any] = {
        "by_subject": [],
        "by_grade": [],
        "by_audit_status": [],
        "by_origin_type": [],
        "by_source_type": [],
        "implicit_rights": [],
        "top_source_domains": [],
        "crawled_by_site_and_status": [],
        "crawled_top_source_domains": [],
    }
    anomalies: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, Any]] = []

    if "legacy_questions" in existing:
        lq_cols = await _table_columns(conn, "legacy_questions")
        ku_cols = await _table_columns(conn, "knowledge_units") if "knowledge_units" in existing else set()

        if "knowledge_unit_id" in lq_cols and {"id", "subject", "grade"}.issubset(ku_cols):
            subj_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(ku.subject, 'UNASSIGNED') AS subject, count(*) AS cnt
                    FROM legacy_questions q
                    LEFT JOIN knowledge_units ku ON ku.id = q.knowledge_unit_id
                    GROUP BY 1
                    ORDER BY cnt DESC, 1 ASC
                    """
                )
            )
            breakdowns["by_subject"] = [
                {"subject": str(r[0]), "count": int(r[1])} for r in subj_res.fetchall()
            ]
            grade_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(ku.grade::text, 'UNASSIGNED') AS grade, count(*) AS cnt
                    FROM legacy_questions q
                    LEFT JOIN knowledge_units ku ON ku.id = q.knowledge_unit_id
                    GROUP BY 1
                    ORDER BY cnt DESC, 1 ASC
                    """
                )
            )
            breakdowns["by_grade"] = [
                {"grade": str(r[0]), "count": int(r[1])} for r in grade_res.fetchall()
            ]

        if "audit_status" in lq_cols:
            as_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(audit_status::text, 'NULL') AS status, count(*) AS cnt
                    FROM legacy_questions
                    GROUP BY 1
                    ORDER BY cnt DESC, 1 ASC
                    """
                )
            )
            breakdowns["by_audit_status"] = [
                {"audit_status": str(r[0]), "count": int(r[1])} for r in as_res.fetchall()
            ]

        if "origin_type" in lq_cols:
            ot_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(origin_type::text, 'NULL') AS origin_type, count(*) AS cnt
                    FROM legacy_questions
                    GROUP BY 1
                    ORDER BY cnt DESC, 1 ASC
                    """
                )
            )
            origin_rows = ot_res.fetchall()
            breakdowns["by_origin_type"] = [
                {"origin_type": str(r[0]), "count": int(r[1])} for r in origin_rows
            ]
            breakdowns["implicit_rights"] = [
                {
                    "origin_type": str(r[0]),
                    "mapped_rights_status": (
                        "OWNED" if str(r[0]).upper() in {"AUTHORED", "ORIGINAL"} else "PENDING_REVIEW"
                    ),
                    "count": int(r[1]),
                }
                for r in origin_rows
            ]

        if "source_type" in lq_cols:
            st_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(source_type::text, 'NULL') AS source_type, count(*) AS cnt
                    FROM legacy_questions
                    GROUP BY 1
                    ORDER BY cnt DESC, 1 ASC
                    """
                )
            )
            breakdowns["by_source_type"] = [
                {"source_type": str(r[0]), "count": int(r[1])} for r in st_res.fetchall()
            ]

        if "source_url" in lq_cols:
            su_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(source_url, '') AS source_url, count(*) AS cnt
                    FROM legacy_questions
                    GROUP BY 1
                    """
                )
            )
            domain_counts: Counter[str] = Counter()
            for raw_url, cnt in su_res.fetchall():
                domain_counts[extract_source_domain(str(raw_url))] += int(cnt)
            breakdowns["top_source_domains"] = [
                {"domain": dom, "count": cnt}
                for dom, cnt in sorted(domain_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:25]
            ]

        stem_col = "content" if "content" in lq_cols else ("stem" if "stem" in lq_cols else None)
        if stem_col:
            q_stem = _quote_ident(stem_col)
            empty_res = await conn.execute(
                text(
                    f"""
                    SELECT id::text
                    FROM legacy_questions
                    WHERE {q_stem} IS NULL OR btrim({q_stem}) = ''
                    ORDER BY id ASC
                    """
                )
            )
            empty_ids = [str(r[0]) for r in empty_res.fetchall()]
            anomalies["empty_stem"] = {"count": len(empty_ids), "sample_ids": empty_ids[:20]}
            if empty_ids:
                warnings.append(
                    {
                        "code": "LEGACY_QUESTION_EMPTY_STEM",
                        "severity": "ERROR",
                        "count": len(empty_ids),
                        "sample_ids": empty_ids[:20],
                        "message": f"{len(empty_ids)} legacy_questions rows have empty {stem_col}",
                    }
                )

        if {"question_type", "choices"}.issubset(lq_cols):
            mcq_res = await conn.execute(
                text(
                    """
                    SELECT id::text, choices
                    FROM legacy_questions
                    WHERE upper(question_type::text) IN ('MULTIPLE_CHOICE', 'SINGLE_CHOICE', 'MCQ')
                    ORDER BY id ASC
                    """
                )
            )
            bad_mcq_ids: list[str] = []
            for qid, choices in mcq_res.fetchall():
                if not isinstance(choices, list) or len(choices) < 2:
                    bad_mcq_ids.append(str(qid))
            anomalies["mcq_missing_choices"] = {
                "count": len(bad_mcq_ids),
                "sample_ids": bad_mcq_ids[:20],
            }
            if bad_mcq_ids:
                warnings.append(
                    {
                        "code": "MCQ_MISSING_OR_FEW_CHOICES",
                        "severity": "WARNING",
                        "count": len(bad_mcq_ids),
                        "sample_ids": bad_mcq_ids[:20],
                        "message": f"{len(bad_mcq_ids)} MCQ legacy_questions rows have fewer than 2 choices",
                    }
                )

        if {"question_type", "accepted_answers"}.issubset(lq_cols):
            sa_res = await conn.execute(
                text(
                    """
                    SELECT id::text, accepted_answers
                    FROM legacy_questions
                    WHERE upper(question_type::text) IN ('SHORT_ANSWER', 'SHORT_NUMERIC')
                    ORDER BY id ASC
                    """
                )
            )
            bad_sa: list[dict[str, str]] = []
            for qid, accepted in sa_res.fetchall():
                ok, _, reason = parse_short_answer_numeric(accepted)
                if not ok:
                    bad_sa.append({"id": str(qid), "reason": str(reason or "INVALID")})
            anomalies["short_answer_unparseable"] = {
                "count": len(bad_sa),
                "sample_ids": [x["id"] for x in bad_sa[:20]],
                "samples": bad_sa[:20],
            }
            if bad_sa:
                warnings.append(
                    {
                        "code": "SHORT_ANSWER_UNPARSEABLE_NUMERIC",
                        "severity": "WARNING",
                        "count": len(bad_sa),
                        "sample_ids": [x["id"] for x in bad_sa[:20]],
                        "message": (
                            f"{len(bad_sa)} SHORT_ANSWER legacy_questions have unparseable "
                            "numeric accepted_answers"
                        ),
                    }
                )

        if "image_path" in lq_cols:
            img_res = await conn.execute(
                text(
                    """
                    SELECT id::text, image_path
                    FROM legacy_questions
                    WHERE image_path IS NOT NULL AND btrim(image_path) <> ''
                    ORDER BY id ASC
                    """
                )
            )
            img_rows = img_res.fetchall()
            anomalies["questions_with_image_path"] = {
                "count": len(img_rows),
                "sample_ids": [str(r[0]) for r in img_rows[:20]],
            }
            if img_rows:
                warnings.append(
                    {
                        "code": "IMAGE_PATH_REQUIRES_FILE_SYNC",
                        "severity": "INFO",
                        "count": len(img_rows),
                        "sample_ids": [str(r[0]) for r in img_rows[:20]],
                        "message": (
                            f"{len(img_rows)} legacy_questions specify image_path; "
                            "verify physical files via migrate_v1_files.py"
                        ),
                    }
                )

            ext_ids = [
                str(r[0])
                for r in img_rows
                if str(r[1] or "").strip().lower().startswith(("http://", "https://"))
            ]
            anomalies["external_image_urls"] = {
                "count": len(ext_ids),
                "sample_ids": ext_ids[:20],
            }
            if ext_ids:
                warnings.append(
                    {
                        "code": "EXTERNAL_IMAGE_URLS_NOT_LOCAL_FILES",
                        "severity": "WARNING",
                        "count": len(ext_ids),
                        "sample_ids": ext_ids[:20],
                        "message": (
                            f"{len(ext_ids)} legacy_questions store http(s) URLs in image_path; "
                            "migrate_v1_files.py requires local downloaded files"
                        ),
                    }
                )

    if "crawled_questions" in existing:
        cq_cols = await _table_columns(conn, "crawled_questions")
        if {"site_id", "status"}.issubset(cq_cols):
            cq_res = await conn.execute(
                text(
                    """
                    SELECT site_id::text, status::text, count(*) AS cnt
                    FROM crawled_questions
                    GROUP BY 1, 2
                    ORDER BY cnt DESC, 1 ASC, 2 ASC
                    """
                )
            )
            breakdowns["crawled_by_site_and_status"] = [
                {"site_id": str(r[0]), "status": str(r[1]), "count": int(r[2])}
                for r in cq_res.fetchall()
            ]

            unpromoted_cond = (
                "upper(status::text) IN ('READY', 'PENDING_AI') AND question_id IS NULL"
                if "question_id" in cq_cols
                else "upper(status::text) IN ('READY', 'PENDING_AI')"
            )
            unpromoted_res = await conn.execute(
                text(
                    f"""
                    SELECT id::text
                    FROM crawled_questions
                    WHERE {unpromoted_cond}
                    ORDER BY id ASC
                    """
                )
            )
            unpromoted_ids = [str(r[0]) for r in unpromoted_res.fetchall()]
            anomalies["crawled_unpromoted_ready"] = {
                "count": len(unpromoted_ids),
                "sample_ids": unpromoted_ids[:20],
            }
            if unpromoted_ids:
                warnings.append(
                    {
                        "code": "CRAWLED_READY_NOT_IN_LEGACY_QUESTIONS",
                        "severity": "WARNING",
                        "count": len(unpromoted_ids),
                        "sample_ids": unpromoted_ids[:20],
                        "message": (
                            f"{len(unpromoted_ids)} crawled_questions in READY/PENDING_AI have no "
                            "question_id and are skipped by questions/dedup backfill stages"
                        ),
                    }
                )

        if "source_url" in cq_cols:
            csu_res = await conn.execute(
                text(
                    """
                    SELECT COALESCE(source_url, '') AS source_url, count(*) AS cnt
                    FROM crawled_questions
                    GROUP BY 1
                    """
                )
            )
            cq_domains: Counter[str] = Counter()
            for raw_url, cnt in csu_res.fetchall():
                cq_domains[extract_source_domain(str(raw_url))] += int(cnt)
            breakdowns["crawled_top_source_domains"] = [
                {"domain": dom, "count": cnt}
                for dom, cnt in sorted(cq_domains.items(), key=lambda kv: (-kv[1], kv[0]))[:25]
            ]

        img_preds: list[str] = []
        if "images" in cq_cols:
            img_preds.append(
                "(images IS NOT NULL AND jsonb_typeof(images) = 'array' AND jsonb_array_length(images) > 0)"
            )
        if "image_path" in cq_cols:
            img_preds.append("(image_path IS NOT NULL AND btrim(image_path) <> '')")
        if img_preds:
            cq_img_res = await conn.execute(
                text(
                    f"""
                    SELECT id::text
                    FROM crawled_questions
                    WHERE {' OR '.join(img_preds)}
                    ORDER BY id ASC
                    """
                )
            )
            cq_img_ids = [str(r[0]) for r in cq_img_res.fetchall()]
            anomalies["crawled_with_images"] = {
                "count": len(cq_img_ids),
                "sample_ids": cq_img_ids[:20],
            }
            if cq_img_ids:
                warnings.append(
                    {
                        "code": "CRAWLED_IMAGES_REQUIRE_FILE_SYNC",
                        "severity": "INFO",
                        "count": len(cq_img_ids),
                        "sample_ids": cq_img_ids[:20],
                        "message": (
                            f"{len(cq_img_ids)} crawled_questions reference images; "
                            "verify physical crawler image files via migrate_v1_files.py"
                        ),
                    }
                )

    if "exams" in existing and "exam_questions" in existing:
        ex_res = await conn.execute(
            text(
                """
                SELECT e.id::text
                FROM exams e
                WHERE NOT EXISTS (
                    SELECT 1 FROM exam_questions eq WHERE eq.exam_id = e.id
                )
                ORDER BY e.id ASC
                """
            )
        )
        orphan_exam_ids = [str(r[0]) for r in ex_res.fetchall()]
        anomalies["exams_without_questions"] = {
            "count": len(orphan_exam_ids),
            "sample_ids": orphan_exam_ids[:20],
        }
        if orphan_exam_ids:
            warnings.append(
                {
                    "code": "EXAMS_WITHOUT_EXAM_QUESTIONS",
                    "severity": "WARNING",
                    "count": len(orphan_exam_ids),
                    "sample_ids": orphan_exam_ids[:20],
                    "message": f"{len(orphan_exam_ids)} V1 exams have zero rows in exam_questions",
                }
            )

    return {
        "phase": "pre",
        "generated_at": datetime.now(UTC).isoformat(),
        "v1_tables": v1_tables,
        "breakdowns": breakdowns,
        "anomalies": anomalies,
        "warnings": warnings,
    }


# --- row-by-row reconciliation (exams, library_documents) ----------------------------------------------------------

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ROW_FAILURE_SAMPLE_LIMIT = 50


def expected_exam_target(tenant_id: str, exam_id: Any) -> dict[str, str]:
    """The ids the backfill gives a V1 exam (`run_backfill._run_assessments_stage`)."""
    from app.ops.run_backfill import _det_uuid

    lid = str(exam_id)
    return {
        "assessment_id": str(_det_uuid(f"{tenant_id}:assessment", lid)),
        "assessment_version_id": str(_det_uuid(f"{tenant_id}:assessment_ver", f"{lid}:1")),
    }


def expected_document_target(doc_id: Any, title: Any, markdown: Any) -> dict[str, str]:
    """What the backfill writes for a V1 library document (`run_backfill._run_content_stage`)."""
    from app.ops.run_backfill import _normalize_unicode_preserve_case, _to_slug

    return {
        "slug": _to_slug(f"leg-doc-{doc_id}-{title or ''}", f"leg-doc-{doc_id}"),
        "title": str(title or f"Document {doc_id}")[:500],
        "markdown": _normalize_unicode_preserve_case(str(markdown or title or "")),
    }


def compare_exam_row(
    *,
    exam_id: Any,
    legacy_title: Any,
    legacy_question_codes: set[str],
    target: dict[str, Any] | None,
) -> list[str]:
    """Problems of one V1 exam against its paper (empty list = reconciled). `target`: title + question codes."""
    if not legacy_title or not str(legacy_title).strip():
        return ["NOT_MIGRATED_EMPTY_TITLE"]
    if target is None:
        return ["ASSESSMENT_MISSING"]
    problems = []
    if target["title"] != str(legacy_title)[:500]:
        problems.append("TITLE_MISMATCH")
    missing = legacy_question_codes - target["question_codes"]
    extra = target["question_codes"] - legacy_question_codes
    if missing:
        problems.append(f"QUESTIONS_MISSING:{len(missing)}")
    if extra:
        problems.append(f"QUESTIONS_EXTRA:{len(extra)}")
    return problems


def compare_document_row(
    *,
    expected: dict[str, str],
    legacy_storage_key: Any,
    legacy_checksum: Any,
    target: dict[str, Any] | None,
) -> list[str]:
    """Problems of one V1 library document against its content item (empty list = reconciled)."""
    if target is None:
        return ["CONTENT_ITEM_MISSING"]
    problems = []
    if target.get("version_title") is None:
        return ["CONTENT_VERSION_MISSING"]
    if target["version_title"] != expected["title"]:
        problems.append("TITLE_MISMATCH")
    if target.get("markdown") != expected["markdown"]:
        problems.append("BODY_MISMATCH")
    if legacy_storage_key and str(legacy_storage_key).strip():
        if target.get("asset_sha256") is None:
            problems.append("RAW_FILE_MISSING")
        else:
            checksum = str(legacy_checksum or "").strip().lower()
            if _SHA256_RE.fullmatch(checksum) and target["asset_sha256"].lower() != checksum:
                problems.append("RAW_FILE_CHECKSUM_MISMATCH")
    return problems


def _row_summary(table: str, checked: int, failures: list[dict[str, Any]], present: bool) -> dict[str, Any]:
    return {
        "table": table,
        "present": present,
        "checked": checked,
        "reconciled": checked - len(failures),
        "failed": len(failures),
        "failures": failures[:ROW_FAILURE_SAMPLE_LIMIT],
        "passed": not failures,
    }


async def reconcile_legacy_exams(conn: AsyncConnection, tenant_id: str, existing: set[str]) -> dict[str, Any]:
    if "exams" not in existing:
        return _row_summary("exams", 0, [], present=False)
    codes_by_exam: dict[str, set[str]] = {}
    if "exam_questions" in existing:
        for exam_id, question_id in (
            await conn.execute(text("SELECT exam_id, question_id FROM exam_questions"))
        ).fetchall():
            codes_by_exam.setdefault(str(exam_id), set()).add(f"LEG-{question_id}")
    failures: list[dict[str, Any]] = []
    rows = (await conn.execute(text("SELECT id, title FROM exams ORDER BY id"))).fetchall()
    for exam_id, title in rows:
        ids = expected_exam_target(tenant_id, exam_id)
        found = (
            await conn.execute(
                text("SELECT title FROM assessments WHERE id = CAST(:a AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                {"a": ids["assessment_id"], "t": tenant_id},
            )
        ).first()
        target = None
        if found is not None:
            v113_codes = (
                await conn.execute(
                    text(
                        "SELECT q.stable_code FROM assessment_items i "
                        "JOIN question_versions v ON v.id = i.question_version_id "
                        "JOIN questions q ON q.id = v.question_id "
                        "WHERE i.assessment_version_id = CAST(:v AS uuid)"
                    ),
                    {"v": ids["assessment_version_id"]},
                )
            ).scalars()
            target = {"title": found[0], "question_codes": set(v113_codes)}
        problems = compare_exam_row(
            exam_id=exam_id,
            legacy_title=title,
            legacy_question_codes=codes_by_exam.get(str(exam_id), set()),
            target=target,
        )
        if problems:
            failures.append({"legacy_id": str(exam_id), "assessment_id": ids["assessment_id"], "problems": problems})
    return _row_summary("exams", len(rows), failures, present=True)


async def reconcile_legacy_documents(conn: AsyncConnection, tenant_id: str, existing: set[str]) -> dict[str, Any]:
    if "library_documents" not in existing:
        return _row_summary("library_documents", 0, [], present=False)
    cols = await _table_columns(conn, "library_documents")
    md_expr = "content_markdown" if "content_markdown" in cols else "NULL"
    key_expr = "storage_key" if "storage_key" in cols else "NULL"
    chk_expr = "checksum" if "checksum" in cols else "NULL"
    rows = (
        await conn.execute(
            text(f"SELECT id, title, {md_expr}, {key_expr}, {chk_expr} FROM library_documents ORDER BY id")
        )
    ).fetchall()
    failures: list[dict[str, Any]] = []
    for doc_id, title, markdown, storage_key, checksum in rows:
        expected = expected_document_target(doc_id, title, markdown)
        item = (
            await conn.execute(
                text(
                    "SELECT ci.id, cv.title, cv.blocks_json FROM content_items ci "
                    "LEFT JOIN content_versions cv ON cv.content_item_id = ci.id AND cv.version_no = 1 "
                    "WHERE ci.tenant_id = CAST(:t AS uuid) AND ci.slug = :slug"
                ),
                {"t": tenant_id, "slug": expected["slug"]},
            )
        ).first()
        target = None
        if item is not None:
            blocks = item[2] if isinstance(item[2], list) else json.loads(item[2] or "[]")
            body = next(
                (b.get("payload_json", {}).get("markdown") for b in blocks if b.get("block_type") == "THEORY_SUMMARY"),
                None,
            )
            sha = None
            if storage_key and str(storage_key).strip():
                sha = (
                    await conn.execute(
                        text("SELECT sha256 FROM assets WHERE object_key = :k"), {"k": str(storage_key).strip()[:512]}
                    )
                ).scalar()
            target = {"version_title": item[1], "markdown": body, "asset_sha256": sha}
        problems = compare_document_row(
            expected=expected, legacy_storage_key=storage_key, legacy_checksum=checksum, target=target
        )
        if problems:
            failures.append({"legacy_id": str(doc_id), "slug": expected["slug"], "problems": problems})
    return _row_summary("library_documents", len(rows), failures, present=True)


LEGACY_CODE_PREFIX = "LEG-"


def build_tenant_hint(
    tenant_id: str, tenant_legacy_count: int, other_tenants: list[tuple[str, int]]
) -> dict[str, Any] | None:
    """A hint when the requested tenant holds no backfilled `LEG-*` question but another tenant does.

    The tool never switches tenant on its own: `--tenant-id` stays the one the operator passed; the hint only names
    the tenant(s) where the backfill landed so the operator can re-run explicitly.
    """
    if tenant_legacy_count > 0:
        return None
    others = [(t, n) for t, n in other_tenants if n > 0 and t != tenant_id]
    if not others:
        return None
    best = max(others, key=lambda item: item[1])[0]
    return {
        "code": "LEGACY_ROWS_IN_OTHER_TENANT",
        "requested_tenant_id": tenant_id,
        "requested_tenant_legacy_questions": tenant_legacy_count,
        "legacy_tenants": [{"tenant_id": t, "legacy_questions": n} for t, n in others],
        "suggested_args": f"--tenant-id {best}",
        "message": (
            f"0 {LEGACY_CODE_PREFIX}* questions in tenant {tenant_id}, but {sum(n for _, n in others)} in "
            f"{len(others)} other tenant(s). The report was NOT switched; re-run with --tenant-id {best}."
        ),
    }


async def detect_tenant_hint(conn: AsyncConnection, tenant_id: str, existing: set[str]) -> dict[str, Any] | None:
    """Count `LEG-*` questions in the requested tenant and, when there are none, in the others the connection can
    see (a role subject to RLS sees only the requested tenant: then there is simply no hint)."""
    if "questions" not in existing or "stable_code" not in await _table_columns(conn, "questions"):
        return None
    like = {"prefix": LEGACY_CODE_PREFIX + "%"}
    in_tenant = await _count_table(
        conn, "questions", "tenant_id = CAST(:tid AS uuid) AND stable_code LIKE :prefix", {"tid": tenant_id, **like}
    )
    if in_tenant:
        return None
    rows = (
        await conn.execute(
            text(
                "SELECT tenant_id::text, count(*) FROM questions "
                "WHERE stable_code LIKE :prefix AND tenant_id <> CAST(:tid AS uuid) "
                "GROUP BY tenant_id ORDER BY count(*) DESC, tenant_id LIMIT 20"
            ),
            {"tid": tenant_id, **like},
        )
    ).fetchall()
    return build_tenant_hint(tenant_id, int(in_tenant), [(str(t), int(n)) for t, n in rows])


async def run_post_phase(
    conn: AsyncConnection, *, tenant_id: str, sample_size: int
) -> dict[str, Any]:
    await _set_tenant_rls(conn, tenant_id)
    existing = await _existing_tables(conn)

    v1_counts: dict[str, int | None] = {}
    for tbl in sorted(LEGACY_TABLES):
        v1_counts[tbl] = await _count_table(conn, tbl) if tbl in existing else None

    v113_counts: dict[str, dict[str, Any]] = {}
    for tbl in V113_TARGET_TABLES:
        if tbl not in existing:
            v113_counts[tbl] = {"exists": False, "tenant_count": None, "all_count": None}
            continue
        cols = await _table_columns(conn, tbl)
        all_cnt = await _count_table(conn, tbl)
        tenant_cnt = (
            await _count_table(conn, tbl, "tenant_id = CAST(:tid AS uuid)", {"tid": tenant_id})
            if "tenant_id" in cols
            else all_cnt
        )
        entry: dict[str, Any] = {
            "exists": True,
            "tenant_count": tenant_cnt,
            "all_count": all_cnt,
        }
        if tbl == "assets" and "metadata_json" in cols:
            entry["legacy_tagged_count"] = await _count_table(
                conn,
                tbl,
                "tenant_id = CAST(:tid AS uuid) AND metadata_json ? 'legacy_id'",
                {"tid": tenant_id},
            )
        elif tbl == "question_versions" and "stem_json" in cols:
            entry["legacy_tagged_count"] = await _count_table(
                conn,
                tbl,
                "tenant_id = CAST(:tid AS uuid) AND stem_json ? 'legacy_id'",
                {"tid": tenant_id},
            )
        v113_counts[tbl] = entry

    reconciliation = {
        "legacy_questions_vs_questions": {
            "v1_legacy_questions": v1_counts.get("legacy_questions"),
            "v113_questions_tenant": v113_counts["questions"]["tenant_count"],
        },
        "exams_vs_assessments": {
            "v1_exams": v1_counts.get("exams"),
            "v113_assessments_tenant": v113_counts["assessments"]["tenant_count"],
        },
        "exam_questions_vs_assessment_items": {
            "v1_exam_questions": v1_counts.get("exam_questions"),
            "v113_assessment_items_tenant": v113_counts["assessment_items"]["tenant_count"],
        },
        "library_documents_vs_content_items": {
            "v1_library_documents": v1_counts.get("library_documents"),
            "v113_content_items_tenant": v113_counts["content_items"]["tenant_count"],
        },
        "categories_plus_ku_vs_taxonomy_nodes": {
            "v1_categories": v1_counts.get("categories"),
            "v1_knowledge_units": v1_counts.get("knowledge_units"),
            "v113_taxonomy_nodes_tenant": v113_counts["taxonomy_nodes"]["tenant_count"],
        },
    }

    question_readiness: dict[str, Any] = {
        "total_tenant_questions": 0,
        "published_with_taxonomy": 0,
        "published_without_taxonomy": 0,
        "by_axes": [],
        "stuck_blockers": {},
    }

    if "questions" in existing:
        q_res = await conn.execute(
            text(
                """
                SELECT
                    count(*) AS total,
                    count(*) FILTER (
                        WHERE publication_status = 'PUBLISHED' AND primary_taxonomy_node_id IS NOT NULL
                    ) AS pub_with_tax,
                    count(*) FILTER (
                        WHERE publication_status = 'PUBLISHED' AND primary_taxonomy_node_id IS NULL
                    ) AS pub_without_tax
                FROM questions
                WHERE tenant_id = CAST(:tid AS uuid)
                """
            ),
            {"tid": tenant_id},
        )
        qrow = q_res.fetchone()
        if qrow:
            question_readiness["total_tenant_questions"] = int(qrow[0] or 0)
            question_readiness["published_with_taxonomy"] = int(qrow[1] or 0)
            question_readiness["published_without_taxonomy"] = int(qrow[2] or 0)

        axes_res = await conn.execute(
            text(
                """
                SELECT publication_status, verification_status, rights_status, count(*) AS cnt
                FROM questions
                WHERE tenant_id = CAST(:tid AS uuid)
                GROUP BY 1, 2, 3
                ORDER BY cnt DESC, 1 ASC, 2 ASC, 3 ASC
                """
            ),
            {"tid": tenant_id},
        )
        question_readiness["by_axes"] = [
            {
                "publication_status": str(r[0]),
                "verification_status": str(r[1]),
                "rights_status": str(r[2]),
                "count": int(r[3]),
            }
            for r in axes_res.fetchall()
        ]

        blocker_res = await conn.execute(
            text(
                """
                SELECT
                    q.id::text,
                    q.publication_status,
                    q.verification_status,
                    q.rights_status,
                    q.primary_taxonomy_node_id IS NULL AS missing_taxonomy,
                    q.current_version_id IS NULL AS missing_version,
                    CASE
                        WHEN q.current_version_id IS NOT NULL AND EXISTS (
                            SELECT 1
                            FROM question_version_answers qva
                            WHERE qva.question_version_id = q.current_version_id
                              AND qva.tenant_id = q.tenant_id
                        )
                        THEN FALSE
                        ELSE TRUE
                    END AS missing_answer
                FROM questions q
                WHERE q.tenant_id = CAST(:tid AS uuid)
                  AND q.publication_status <> 'PUBLISHED'
                ORDER BY q.id ASC
                """
            ),
            {"tid": tenant_id},
        )
        blockers: dict[str, dict[str, Any]] = {}

        def _add_blocker(reason: str, qid: str) -> None:
            bucket = blockers.setdefault(reason, {"count": 0, "sample_ids": []})
            bucket["count"] += 1
            if len(bucket["sample_ids"]) < 20:
                bucket["sample_ids"].append(qid)

        for qid, pub_st, ver_st, rgt_st, miss_tax, miss_ver, miss_ans in blocker_res.fetchall():
            qid_s = str(qid)
            if ver_st != "VERIFIED":
                _add_blocker(f"VERIFICATION_{ver_st}", qid_s)
            if rgt_st not in ("OWNED", "LICENSED", "ALLOWED_DERIVATIVE"):
                _add_blocker(f"RIGHTS_{rgt_st}", qid_s)
            if miss_tax:
                _add_blocker("MISSING_PRIMARY_TAXONOMY_NODE", qid_s)
            if miss_ver:
                _add_blocker("MISSING_CURRENT_VERSION", qid_s)
            elif miss_ans:
                _add_blocker("MISSING_QUESTION_VERSION_ANSWER", qid_s)
            if (
                ver_st == "VERIFIED"
                and rgt_st in ("OWNED", "LICENSED", "ALLOWED_DERIVATIVE")
                and not miss_tax
                and not miss_ver
                and not miss_ans
                and pub_st in ("DRAFT", "READY")
            ):
                _add_blocker(f"AWAITING_PUBLISH_FROM_{pub_st}", qid_s)

        question_readiness["stuck_blockers"] = blockers

    # Sampled Zero Answer Leak & Assessment Answer Key integrity checks
    leak_violations: list[dict[str, Any]] = []
    answer_key_violations: list[dict[str, Any]] = []
    draft_without_key_count = 0
    draft_without_key_samples: list[str] = []
    qv_sampled = 0
    qopt_sampled = 0
    av_sampled = 0

    if "question_versions" in existing:
        qv_res = await conn.execute(
            text(
                """
                SELECT id::text, stem_json, options_json
                FROM question_versions
                WHERE tenant_id = CAST(:tid AS uuid)
                ORDER BY random()
                LIMIT :lim
                """
            ),
            {"tid": tenant_id, "lim": sample_size},
        )
        for qvid, stem_json, options_json in qv_res.fetchall():
            qv_sampled += 1
            leaks = find_answer_leaks(options_json, "$.options_json") + find_answer_leaks(
                stem_json, "$.stem_json"
            )
            if leaks:
                leak_violations.append(
                    {"table": "question_versions", "id": str(qvid), "leaks": leaks}
                )

    if "question_options" in existing:
        qopt_res = await conn.execute(
            text(
                """
                SELECT id::text, question_version_id::text, option_key, content_json
                FROM question_options
                WHERE tenant_id = CAST(:tid AS uuid)
                ORDER BY random()
                LIMIT :lim
                """
            ),
            {"tid": tenant_id, "lim": sample_size},
        )
        for opt_id, qvid, opt_key, content_json in qopt_res.fetchall():
            qopt_sampled += 1
            leaks = find_answer_leaks(content_json, f"$.content_json({opt_key})")
            if leaks:
                leak_violations.append(
                    {
                        "table": "question_options",
                        "id": str(opt_id),
                        "question_version_id": str(qvid),
                        "leaks": leaks,
                    }
                )

    if {"assessments", "assessment_versions", "assessment_items", "assessment_answer_keys"}.issubset(existing):
        av_res = await conn.execute(
            text(
                """
                SELECT
                    av.id::text,
                    av.assessment_id::text,
                    a.publication_status,
                    av.scoring_scheme_id::text,
                    av.structure_snapshot_json,
                    aak.answer_key_payload_json
                FROM assessment_versions av
                JOIN assessments a
                  ON a.id = av.assessment_id
                 AND a.tenant_id = av.tenant_id
                LEFT JOIN assessment_answer_keys aak
                  ON aak.assessment_version_id = av.id
                 AND aak.tenant_id = av.tenant_id
                 AND aak.is_current = TRUE
                WHERE av.tenant_id = CAST(:tid AS uuid)
                  AND EXISTS (
                      SELECT 1
                      FROM assessment_items ai
                      WHERE ai.assessment_version_id = av.id
                        AND ai.tenant_id = av.tenant_id
                  )
                ORDER BY random()
                LIMIT :lim
                """
            ),
            {"tid": tenant_id, "lim": sample_size},
        )
        for avid, aid, pub_status, scheme_id, snapshot_json, answer_payload in av_res.fetchall():
            av_sampled += 1
            snap_leaks = find_answer_leaks(snapshot_json, "$.structure_snapshot_json")
            if snap_leaks:
                leak_violations.append(
                    {
                        "table": "assessment_versions",
                        "id": str(avid),
                        "assessment_id": str(aid),
                        "leaks": snap_leaks,
                    }
                )

            is_published = str(pub_status or "").upper() == "PUBLISHED"
            if not is_published and answer_payload is None:
                draft_without_key_count += 1
                if len(draft_without_key_samples) < 20:
                    draft_without_key_samples.append(str(aid))
                continue

            item_rows = await conn.execute(
                text(
                    """
                    SELECT question_version_id::text
                    FROM assessment_items
                    WHERE assessment_version_id = CAST(:avid AS uuid)
                      AND tenant_id = CAST(:tid AS uuid)
                    ORDER BY sequence_order ASC
                    """
                ),
                {"avid": str(avid), "tid": tenant_id},
            )
            item_qv_ids = [str(r[0]) for r in item_rows.fetchall()]
            errs = validate_assessment_answer_key_integrity(
                assessment_version_id=str(avid),
                version_scoring_scheme_id=str(scheme_id) if scheme_id else None,
                item_question_version_ids=item_qv_ids,
                answer_key_payload=answer_payload,
                require_answer_key=is_published,
            )
            if errs:
                answer_key_violations.append(
                    {
                        "assessment_version_id": str(avid),
                        "assessment_id": str(aid),
                        "publication_status": str(pub_status),
                        "errors": errs,
                    }
                )

    zero_leak_ok = len(leak_violations) == 0
    answer_key_ok = len(answer_key_violations) == 0

    await _set_tenant_rls(conn, tenant_id)
    row_reconciliation = {
        "exams": await reconcile_legacy_exams(conn, tenant_id, existing),
        "library_documents": await reconcile_legacy_documents(conn, tenant_id, existing),
    }
    rows_ok = all(r["passed"] for r in row_reconciliation.values())
    tenant_hint = await detect_tenant_hint(conn, tenant_id, existing)

    return {
        "phase": "post",
        "generated_at": datetime.now(UTC).isoformat(),
        "tenant_id": tenant_id,
        "sample_size": sample_size,
        "v1_counts": v1_counts,
        "v113_counts": v113_counts,
        "reconciliation": reconciliation,
        "row_reconciliation": row_reconciliation,
        "tenant_hint": tenant_hint,
        "question_readiness": question_readiness,
        "sampled_integrity": {
            "question_versions_sampled": qv_sampled,
            "question_options_sampled": qopt_sampled,
            "assessment_versions_sampled": av_sampled,
            "draft_assessments_without_answer_key": draft_without_key_count,
            "draft_assessments_without_answer_key_samples": draft_without_key_samples,
            "zero_answer_leak_passed": zero_leak_ok,
            "answer_key_integrity_passed": answer_key_ok,
            "leak_violations": leak_violations,
            "answer_key_violations": answer_key_violations,
        },
        "passed": zero_leak_ok and answer_key_ok and rows_ok,
    }


async def run_pha4_check_phase(conn: AsyncConnection) -> dict[str, Any]:
    """Verify Pha 4 pre-conditions: zero V11.3 FKs, views, triggers or functions referencing V1 tables."""
    legacy_list = sorted(LEGACY_TABLES)

    fk_res = await conn.execute(
        text(
            """
            SELECT
                c.conname,
                src.relname AS source_table,
                dst.relname AS target_table
            FROM pg_constraint c
            JOIN pg_class src ON src.oid = c.conrelid
            JOIN pg_class dst ON dst.oid = c.confrelid
            JOIN pg_namespace ns ON ns.oid = src.relnamespace
            WHERE c.contype = 'f'
              AND ns.nspname = current_schema()
              AND dst.relname = ANY(CAST(:legacy_tables AS text[]))
              AND NOT (src.relname = ANY(CAST(:legacy_tables AS text[])))
            ORDER BY src.relname ASC, c.conname ASC
            """
        ),
        {"legacy_tables": legacy_list},
    )
    fk_violations = [
        {"constraint": str(r[0]), "source_table": str(r[1]), "target_table": str(r[2])}
        for r in fk_res.fetchall()
    ]

    view_res = await conn.execute(
        text(
            """
            SELECT viewname, definition
            FROM pg_views
            WHERE schemaname = current_schema()
              AND NOT (viewname = ANY(CAST(:legacy_tables AS text[])))
            ORDER BY viewname ASC
            """
        ),
        {"legacy_tables": legacy_list},
    )
    view_violations: list[dict[str, Any]] = []
    for vname, vdef in view_res.fetchall():
        refs = find_legacy_table_references(str(vdef or ""))
        if refs:
            view_violations.append({"view_name": str(vname), "legacy_refs": refs})

    trig_res = await conn.execute(
        text(
            """
            SELECT
                t.tgname,
                c.relname AS table_name,
                p.proname AS function_name,
                pg_get_triggerdef(t.oid) AS trigger_def,
                CASE
                    WHEN l.lanname IN ('sql', 'plpgsql') AND p.prokind IN ('f', 'p')
                    THEN pg_get_functiondef(p.oid)
                    ELSE COALESCE(p.prosrc, '')
                END AS fn_def
            FROM pg_trigger t
            JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace ns ON ns.oid = c.relnamespace
            JOIN pg_proc p ON p.oid = t.tgfoid
            JOIN pg_language l ON l.oid = p.prolang
            WHERE NOT t.tgisinternal
              AND ns.nspname = current_schema()
              AND NOT (c.relname = ANY(CAST(:legacy_tables AS text[])))
            ORDER BY c.relname ASC, t.tgname ASC
            """
        ),
        {"legacy_tables": legacy_list},
    )
    trigger_violations: list[dict[str, Any]] = []
    for tgname, tbl_name, fn_name, tgdef, fndef in trig_res.fetchall():
        refs = find_legacy_table_references(f"{tgdef or ''}\n{fndef or ''}")
        if refs:
            trigger_violations.append(
                {
                    "trigger_name": str(tgname),
                    "table_name": str(tbl_name),
                    "function_name": str(fn_name),
                    "legacy_refs": refs,
                }
            )

    fn_res = await conn.execute(
        text(
            """
            SELECT
                p.proname,
                pg_get_functiondef(p.oid) AS fn_def
            FROM pg_proc p
            JOIN pg_namespace ns ON ns.oid = p.pronamespace
            JOIN pg_language l ON l.oid = p.prolang
            WHERE ns.nspname = current_schema()
              AND l.lanname IN ('sql', 'plpgsql')
              AND p.prokind IN ('f', 'p')
            ORDER BY p.proname ASC
            """
        )
    )
    function_violations: list[dict[str, Any]] = []
    for fn_name, fndef in fn_res.fetchall():
        refs = find_legacy_table_references(str(fndef or ""))
        if refs:
            function_violations.append({"function_name": str(fn_name), "legacy_refs": refs})

    passed = (
        len(fk_violations) == 0
        and len(view_violations) == 0
        and len(trigger_violations) == 0
        and len(function_violations) == 0
    )

    return {
        "phase": "pha4-check",
        "generated_at": datetime.now(UTC).isoformat(),
        "legacy_table_count": len(legacy_list),
        "fk_violations": fk_violations,
        "view_violations": view_violations,
        "trigger_violations": trigger_violations,
        "function_violations": function_violations,
        "passed": passed,
    }


async def run_report(
    *,
    phase: str,
    database_url: str,
    tenant_id: str,
    sample_size: int,
) -> dict[str, Any]:
    async_url = normalize_async_database_url(database_url)
    engine = create_async_engine(async_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            try:
                if phase == "pre":
                    report = await run_pre_phase(conn)
                elif phase == "post":
                    report = await run_post_phase(conn, tenant_id=tenant_id, sample_size=sample_size)
                elif phase == "pha4-check":
                    report = await run_pha4_check_phase(conn)
                else:
                    raise ValueError(f"Unsupported phase: {phase!r}")
            finally:
                await trans.rollback()
        return report
    finally:
        await engine.dispose()


def _print_console_report(report: dict[str, Any]) -> None:
    phase = report["phase"]
    print(f"[v1_reconcile_report] phase={phase}")
    if phase == "pre":
        present = sum(1 for v in report["v1_tables"].values() if v["exists"])
        print(f"  V1 tables present : {present}/{len(report['v1_tables'])}")
        top_domains = [
            f"{d['domain']} ({d['count']})"
            for d in report["breakdowns"].get("top_source_domains", [])
            if d.get("domain") != "NO_SOURCE_URL"
        ][:5]
        if top_domains:
            print(f"  Top V1 domains    : {', '.join(top_domains)}")
        print(f"  Warnings          : {len(report['warnings'])}")
        for w in report["warnings"]:
            print(f"    - [{w['severity']}] {w['code']}: {w['message']}")
    elif phase == "post":
        qr = report["question_readiness"]
        si = report["sampled_integrity"]
        print(f"  Tenant                   : {report['tenant_id']}")
        print(f"  Published + Taxonomy     : {qr['published_with_taxonomy']}")
        print(f"  Published No Taxonomy    : {qr['published_without_taxonomy']}")
        print(f"  Zero Answer Leak Passed  : {si['zero_answer_leak_passed']}")
        print(f"  Answer Key Int. Passed   : {si['answer_key_integrity_passed']}")
        for name, rr in report.get("row_reconciliation", {}).items():
            label = f"Rows {name}".ljust(24)
            if not rr["present"]:
                print(f"  {label} : table absent")
            else:
                print(f"  {label} : {rr['reconciled']}/{rr['checked']} reconciled, {rr['failed']} failed")
                for f in rr["failures"][:10]:
                    print(f"      - V1 id {f['legacy_id']}: {', '.join(f['problems'])}")
        print(f"  Overall Passed           : {report['passed']}")
        hint = report.get("tenant_hint")
        if hint:
            print(f"  HINT [{hint['code']}] {hint['message']}")
            for entry in hint["legacy_tenants"][:5]:
                count = entry["legacy_questions"]
                print(f"      - tenant {entry['tenant_id']}: {count} {LEGACY_CODE_PREFIX}* questions")
            print(f"      re-run: python -m app.ops.v1_reconcile_report --phase post {hint['suggested_args']}")
    elif phase == "pha4-check":
        print(f"  FK violations       : {len(report['fk_violations'])}")
        print(f"  View violations     : {len(report['view_violations'])}")
        print(f"  Trigger violations  : {len(report['trigger_violations'])}")
        print(f"  Function violations : {len(report['function_violations'])}")
        print(f"  Pha 4 Ready         : {report['passed']}")


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Read-only V1 -> V11.3 migration audit & reconciliation report CLI.",
    )
    parser.add_argument(
        "--phase",
        required=True,
        choices=("pre", "post", "pha4-check"),
        help="Audit phase to execute",
    )
    parser.add_argument(
        "--database-url",
        default=settings.database_url,
        help="PostgreSQL database URL (defaults to Settings().database_url)",
    )
    parser.add_argument(
        "--tenant-id",
        default=DEFAULT_TENANT_ID,
        help=f"Target tenant UUID for post checks (default: {DEFAULT_TENANT_ID})",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=100,
        help="Random sample size for post integrity checks (default: 100)",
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
    tenant_id = str(uuid.UUID(args.tenant_id))
    sample_size = max(1, int(args.sample_size))

    report = asyncio.run(
        run_report(
            phase=args.phase,
            database_url=args.database_url,
            tenant_id=tenant_id,
            sample_size=sample_size,
        )
    )
    _print_console_report(report)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.phase in ("post", "pha4-check") and not report.get("passed", False):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
