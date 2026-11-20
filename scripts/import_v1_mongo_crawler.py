"""Import V1 crawled web HTML documents from MongoDB (`exam_bronze.raw_documents`) into V11.3 PostgreSQL.

Safely parses HTML offline with the repo's own `app.modules.parsers` + `site_adapter` parsers,
resolves answers/difficulty offline via `AiSolver` with empty API keys (zero external HTTP calls),
ensures `WEB_CRAWLER` sources and `SUBJECT` -> `TOPIC` taxonomy nodes exist under `--target-tenant`,
and ingests answered questions through `app.modules.questions.public.store_prepared` as fail-closed
`DRAFT` + `PENDING_REVIEW` (unless site is in `--trusted-sites`).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import unicodedata
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

# Allow running cleanly as `python scripts/import_v1_mongo_crawler.py` from repo root.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.infrastructure.ai_solver import AiSolver, TaxonomyHint  # noqa: E402
from app.modules.crawler.internal.site_adapter import has_site_adapter, raw_questions  # noqa: E402
from app.modules.dedup.public import compute_question_hashes  # noqa: E402
from app.modules.parsers.public import parse_site_page, site_config, site_configs  # noqa: E402
from app.modules.questions.internal.authoring import QuestionAuthoringError  # noqa: E402
from app.modules.questions.internal.machine_ingest import (  # noqa: E402
    MACHINE_ITEM_TYPES,
    PreparedQuestion,
    keyed_options,
    solve_raw,
    store_prepared,
)
from app.modules.questions.internal.service import QuestionConflictError  # noqa: E402
from app.modules.questions.public import default_numeric_checker  # noqa: E402
from app.modules.taxonomy.public import create_taxonomy_node  # noqa: E402

DEFAULT_MONGO_URL = "mongodb://127.0.0.1:17017"
DEFAULT_MONGO_DB = "exam_bronze"
DEFAULT_MONGO_COLLECTION = "raw_documents"
DEFAULT_TARGET_TENANT = "01a1df80-8c05-71b6-9f25-623e0d1a0148"  # h2edu-demo
DEFAULT_AUDIT_REASON = "v1_mongo_crawler_import"

_TRAILING_COUNT_RE = re.compile(r"\s*\(\d+\s+đề\)\s*$", re.IGNORECASE)
_EN_DASH_SPLIT_RE = re.compile(r"\s+[–—]\s+")
_HYPHEN_SPLIT_RE = re.compile(r"\s+-\s+")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]+")


@dataclass(frozen=True, slots=True)
class TaxonomySpec:
    subject_code: str
    subject_name: str
    topic_code: str
    topic_name: str
    topic_path: str
    framework_tags: tuple[str, ...]


@dataclass(slots=True)
class CrawlerImportReport:
    target_tenant_id: str
    target_tenant_slug: str | None
    created_by: str | None
    dry_run: bool
    sites: list[str]
    trusted_sites: list[str]
    docs_scanned: int = 0
    docs_parsed: int = 0
    docs_parse_errors: int = 0
    questions_adapted: int = 0
    questions_ready: int = 0
    questions_created: int = 0
    questions_duplicates: int = 0
    questions_skipped: int = 0
    questions_errors: int = 0
    taxonomy_subjects_created: int = 0
    taxonomy_topics_created: int = 0
    sources_created: int = 0
    by_site: dict[str, dict[str, int]] | None = None
    skip_reasons: dict[str, int] | None = None
    error_samples: list[dict[str, str]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ascii_slug_token(text_val: str, *, max_len: int = 48) -> str:
    """Turn a Vietnamese label into a safe PostgreSQL `ltree` uppercase label (`[A-Z0-9_]+`)."""
    raw = (text_val or "").strip().replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", raw)
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    token = _NON_ALNUM_RE.sub("_", stripped.upper()).strip("_")
    if not token:
        token = "GENERAL"
    # ltree labels must start/end cleanly; digits are valid in PostgreSQL ltree, keep A-Z prefix only if empty.
    if len(token) <= max_len:
        return token
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6].upper()
    prefix = token[: max_len - 7].rstrip("_")
    return f"{prefix}_{digest}" if prefix else f"N_{digest}"


def _infer_framework_tags(cleaned_label: str) -> tuple[str, ...]:
    low = cleaned_label.lower()
    if "kết nối tri thức" in low or "global success" in low:
        return ("SGK_KNTT",)
    if "chân trời sáng tạo" in low:
        return ("SGK_CTST",)
    if "cánh diều" in low:
        return ("SGK_CD",)
    if "ôn thi thpt" in low:
        return ("THPT_2018",)
    if "ôn thi vào 10" in low:
        return ("TUYEN_SINH_10",)
    return ("SGK_KNTT",)


def parse_seed_label_taxonomy(seed_label: str | None, site_id: str) -> TaxonomySpec:
    """Derive deterministic `(SUBJECT, TOPIC)` codes, ltree paths, and framework tags from crawler `seed_label`."""
    cleaned = _TRAILING_COUNT_RE.sub("", (seed_label or "").strip()).strip()
    if not cleaned:
        cfg = site_config(site_id)
        subj_name = cfg.name if cfg else site_id.upper()
        topic_name = "Tổng hợp"
    else:
        parts = [p.strip() for p in _EN_DASH_SPLIT_RE.split(cleaned) if p.strip()]
        if len(parts) == 1:
            hyphen_parts = [p.strip() for p in _HYPHEN_SPLIT_RE.split(cleaned, maxsplit=1) if p.strip()]
            parts = hyphen_parts if len(hyphen_parts) == 2 else parts
        if len(parts) == 1:
            subj_name = parts[0]
            topic_name = parts[0]
        elif len(parts) == 2:
            subj_name, topic_name = parts[0], parts[1]
        else:
            subj_name = f"{parts[0]} – {parts[1]}"
            topic_name = " – ".join(parts[2:])

    subject_code = _ascii_slug_token(subj_name, max_len=48)
    topic_seg = _ascii_slug_token(topic_name, max_len=56)
    combined_topic_code = f"{subject_code}__{topic_seg}"
    if len(combined_topic_code) > 120:
        digest = hashlib.sha1(f"{subj_name}|{topic_name}".encode()).hexdigest()[:8].upper()
        combined_topic_code = f"{combined_topic_code[:111].rstrip('_')}_{digest}"

    return TaxonomySpec(
        subject_code=subject_code,
        subject_name=subj_name[:255],
        topic_code=combined_topic_code,
        topic_name=topic_name[:255],
        topic_path=f"{subject_code}.{topic_seg}",
        framework_tags=_infer_framework_tags(cleaned or subj_name),
    )


def _make_async_url(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql+asyncpg://" + url[len("postgresql+psycopg://") :]
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def make_offline_solver() -> AiSolver:
    """Instantiate `AiSolver` with empty API keys so all resolution runs offline and deterministically."""
    offline_settings = Settings(
        gemini_api_key="",
        openai_api_key="",
        anthropic_api_key="",
        google_api_key="",
    )
    return AiSolver(offline_settings, numeric_checker=default_numeric_checker())


async def _set_rls_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    await session.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tenant_id)})


async def _resolve_target_tenant(
    session: AsyncSession, tenant_arg: str
) -> tuple[uuid.UUID, str | None, uuid.UUID | None]:
    raw = tenant_arg.strip()
    try:
        tid = uuid.UUID(raw)
        row = (
            await session.execute(text("SELECT id, slug FROM tenants WHERE id = CAST(:id AS uuid)"), {"id": str(tid)})
        ).first()
    except ValueError:
        row = (await session.execute(text("SELECT id, slug FROM tenants WHERE slug = :slug"), {"slug": raw})).first()
    if row is None:
        raise ValueError(f"Target tenant not found: {tenant_arg!r}")
    resolved_tid = uuid.UUID(str(row[0]))
    slug = str(row[1]) if row[1] else None

    await _set_rls_tenant(session, resolved_tid)
    user_row = (
        await session.execute(
            text(
                "SELECT m.user_id FROM memberships m "
                "WHERE m.tenant_id = CAST(:tid AS uuid) AND m.status = 'ACTIVE' "
                "ORDER BY m.created_at ASC LIMIT 1"
            ),
            {"tid": str(resolved_tid)},
        )
    ).first()
    if user_row is None:
        user_row = (await session.execute(text("SELECT id FROM users ORDER BY created_at ASC LIMIT 1"))).first()
    default_user = uuid.UUID(str(user_row[0])) if user_row is not None else None
    return resolved_tid, slug, default_user


async def _ensure_crawler_sources(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    sites: list[str],
    trusted_sites: set[str],
) -> tuple[dict[str, uuid.UUID], int]:
    await _set_rls_tenant(session, tenant_id)
    existing_rows = (
        await session.execute(
            text(
                "SELECT adapter_key, id FROM sources "
                "WHERE tenant_id = CAST(:tid AS uuid) AND source_type = 'WEB_CRAWLER' AND adapter_key IS NOT NULL"
            ),
            {"tid": str(tenant_id)},
        )
    ).fetchall()
    source_ids: dict[str, uuid.UUID] = {str(k): uuid.UUID(str(v)) for k, v in existing_rows}
    created = 0
    for site_id in sites:
        if site_id in source_ids:
            continue
        cfg = site_config(site_id)
        if cfg is None:
            continue
        new_id = uuid.uuid4()
        rights = "ALLOWED_DERIVATIVE" if site_id in trusted_sites else "PENDING_REVIEW"
        await session.execute(
            text(
                """
                INSERT INTO sources (
                    id, tenant_id, source_type, name, base_uri, adapter_key,
                    config_json, rights_status, attribution_text, policy_status
                )
                VALUES (
                    CAST(:id AS uuid), CAST(:tid AS uuid), 'WEB_CRAWLER', :name, :base_uri, :adapter_key,
                    CAST(:cfg AS jsonb), :rights, :attr, 'ACTIVE'
                )
                """
            ),
            {
                "id": str(new_id),
                "tid": str(tenant_id),
                "name": cfg.name[:255],
                "base_uri": cfg.base_url[:512],
                "adapter_key": site_id[:80],
                "cfg": json.dumps({"site_id": site_id, "parser": cfg.parser}, ensure_ascii=False),
                "rights": rights,
                "attr": f"V1 Web Crawler ({cfg.name}: {cfg.base_url})"[:500],
            },
        )
        source_ids[site_id] = new_id
        created += 1
    return source_ids, created


class _TaxonomyCache:
    """In-memory `(tenant_id, code)` cache backed by `create_taxonomy_node`."""

    def __init__(self, tenant_id: uuid.UUID, created_by: uuid.UUID | None) -> None:
        self.tenant_id = tenant_id
        self.created_by = created_by
        self.by_code: dict[str, tuple[uuid.UUID, str]] = {}
        self.by_path: dict[str, tuple[uuid.UUID, str]] = {}
        self.subjects_created = 0
        self.topics_created = 0

    async def warm(self, session: AsyncSession) -> None:
        await _set_rls_tenant(session, self.tenant_id)
        rows = (
            await session.execute(
                text(
                    "SELECT id, code, code_path::text FROM taxonomy_nodes "
                    "WHERE tenant_id = CAST(:tid AS uuid)"
                ),
                {"tid": str(self.tenant_id)},
            )
        ).fetchall()
        for nid, code, path_txt in rows:
            uid = uuid.UUID(str(nid))
            self.by_code[str(code)] = (uid, str(path_txt))
            self.by_path[str(path_txt)] = (uid, str(code))

    async def ensure_topic(self, session: AsyncSession, spec: TaxonomySpec) -> TaxonomyHint:
        if spec.topic_code in self.by_code:
            nid, _ = self.by_code[spec.topic_code]
            return TaxonomyHint(id=nid, code=spec.topic_code, name=spec.topic_name)

        await _set_rls_tenant(session, self.tenant_id)
        if spec.subject_code in self.by_code:
            subj_id, subj_path = self.by_code[spec.subject_code]
        else:
            subj_node, _ = await create_taxonomy_node(
                session,
                tenant_id=self.tenant_id,
                node_type="SUBJECT",
                code=spec.subject_code,
                name=spec.subject_name,
                visibility_scope="TENANT_PRIVATE",
                code_path=spec.subject_code,
                created_by=self.created_by,
            )
            subj_id, subj_path = subj_node.id, subj_node.code_path
            self.by_code[spec.subject_code] = (subj_id, subj_path)
            self.by_path[subj_path] = (subj_id, spec.subject_code)
            self.subjects_created += 1

        topic_seg = spec.topic_path.split(".", 1)[-1]
        desired_path = f"{subj_path}.{topic_seg}"
        # Guard against rare slug collision across topics with identical path under different names.
        if desired_path in self.by_path:
            digest = hashlib.sha1(spec.topic_code.encode("utf-8")).hexdigest()[:6].upper()
            desired_path = f"{subj_path}.{topic_seg[:50]}_{digest}"

        topic_node, _ = await create_taxonomy_node(
            session,
            tenant_id=self.tenant_id,
            node_type="TOPIC",
            code=spec.topic_code,
            name=spec.topic_name,
            visibility_scope="TENANT_PRIVATE",
            parent_id=subj_id,
            code_path=desired_path,
            created_by=self.created_by,
        )
        self.by_code[spec.topic_code] = (topic_node.id, topic_node.code_path)
        self.by_path[topic_node.code_path] = (topic_node.id, spec.topic_code)
        self.topics_created += 1
        return TaxonomyHint(id=topic_node.id, code=spec.topic_code, name=spec.topic_name)


def _compute_ingest_content_hash(raw_stem: str, options: tuple[tuple[str, str], ...]) -> str:
    return compute_question_hashes(raw_stem.strip(), [t for _, t in options]).content_hash


def _assign_fallback_taxonomy(prepared: PreparedQuestion, fallback_node_id: uuid.UUID | None) -> PreparedQuestion:
    if prepared.solve is None or prepared.solve.taxonomy_node_id is not None or fallback_node_id is None:
        return prepared
    return replace(
        prepared,
        solve=replace(
            prepared.solve,
            taxonomy_node_id=fallback_node_id,
            topic_source="CRAWLER_SEED",
        ),
    )


def _record_error_sample(report: CrawlerImportReport, site_id: str, url: str, error: str) -> None:
    if report.error_samples is not None and len(report.error_samples) < 25:
        report.error_samples.append({"site_id": site_id, "url": url, "error": error})


async def import_mongo_crawler_docs(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    mongo_docs: Any,
    target_tenant: str = DEFAULT_TARGET_TENANT,
    created_by: uuid.UUID | None = None,
    sites: list[str] | None = None,
    trusted_sites: set[str] | None = None,
    audit_reason: str = DEFAULT_AUDIT_REASON,
    batch_size: int = 200,
    limit: int | None = None,
    dry_run: bool = False,
) -> CrawlerImportReport:
    """Stream raw HTML crawler docs from `mongo_docs` iterable and import answered questions."""
    configured_sites = [s for s in (sites or sorted(site_configs().keys())) if has_site_adapter(s)]
    trusted = set(trusted_sites or ())
    solver = make_offline_solver()

    async with session_factory() as session:
        resolved_tid, slug, inferred_user = await _resolve_target_tenant(session, target_tenant)
        actor_id = created_by or inferred_user
        if not dry_run and actor_id is None:
            raise ValueError(f"No user found to attribute imported questions for tenant {resolved_tid}")

        report = CrawlerImportReport(
            target_tenant_id=str(resolved_tid),
            target_tenant_slug=slug,
            created_by=str(actor_id) if actor_id else None,
            dry_run=dry_run,
            sites=configured_sites,
            trusted_sites=sorted(trusted),
            by_site={},
            skip_reasons={},
            error_samples=[],
        )

        if not dry_run:
            source_ids, sources_created = await _ensure_crawler_sources(
                session, tenant_id=resolved_tid, sites=configured_sites, trusted_sites=trusted
            )
            report.sources_created = sources_created
            tax_cache = _TaxonomyCache(resolved_tid, actor_id)
            await tax_cache.warm(session)

            await _set_rls_tenant(session, resolved_tid)
            existing_hash_rows = (
                await session.execute(
                    text(
                        "SELECT DISTINCT content_hash FROM question_versions "
                        "WHERE tenant_id = CAST(:tid AS uuid) AND content_hash IS NOT NULL"
                    ),
                    {"tid": str(resolved_tid)},
                )
            ).fetchall()
            seen_hashes: set[str] = {str(r[0]) for r in existing_hash_rows}
            await session.commit()
        else:
            source_ids = {}
            tax_cache = None
            seen_hashes = set()

    per_site: dict[str, Counter[str]] = {s: Counter() for s in configured_sites}
    skip_counter: Counter[str] = Counter()
    pending_in_batch = 0

    async def _flush_commit(session: AsyncSession) -> None:
        nonlocal pending_in_batch
        if pending_in_batch > 0 and not dry_run:
            await session.commit()
            pending_in_batch = 0

    async with session_factory() as session:
        if not dry_run:
            await _set_rls_tenant(session, resolved_tid)

        for doc in mongo_docs:
            if limit is not None and report.docs_scanned >= limit:
                break
            site_id = str(doc.get("site_id") or "")
            if site_id not in per_site:
                continue
            report.docs_scanned += 1
            per_site[site_id]["docs_scanned"] += 1

            html = doc.get("html") or ""
            url = str(doc.get("url") or "")
            if not html or not url:
                continue

            try:
                page = parse_site_page(site_id, html, url)
            except Exception as exc:
                report.docs_parse_errors += 1
                per_site[site_id]["docs_parse_errors"] += 1
                _record_error_sample(report, site_id, url, f"{type(exc).__name__}: {exc}")
                continue

            report.docs_parsed += 1
            per_site[site_id]["docs_parsed"] += 1

            adapted = raw_questions(page, url)
            for _, reason in adapted.skipped:
                report.questions_skipped += 1
                per_site[site_id]["questions_skipped"] += 1
                skip_counter[reason] += 1

            report.questions_adapted += len(adapted.questions)
            per_site[site_id]["questions_adapted"] += len(adapted.questions)
            if not adapted.questions:
                continue

            spec = parse_seed_label_taxonomy(doc.get("seed_label"), site_id)
            seed_hint: TaxonomyHint
            if not dry_run:
                assert tax_cache is not None
                try:
                    async with session.begin_nested():
                        seed_hint = await tax_cache.ensure_topic(session, spec)
                except SQLAlchemyError as exc:
                    report.questions_errors += len(adapted.questions)
                    per_site[site_id]["questions_errors"] += len(adapted.questions)
                    _record_error_sample(report, site_id, url, f"TaxonomyError: {exc}")
                    continue
            else:
                seed_hint = TaxonomyHint(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, f"dry:{spec.topic_code}"),
                    code=spec.topic_code,
                    name=spec.topic_name,
                )

            rights_for_site = "ALLOWED_DERIVATIVE" if site_id in trusted else "PENDING_REVIEW"

            for q in adapted.questions:
                item_type = q.item_type.upper()
                if item_type not in MACHINE_ITEM_TYPES or not q.stem_text.strip():
                    reason = "EMPTY_STEM" if not q.stem_text.strip() else f"UNSUPPORTED_ITEM_TYPE:{item_type}"
                    report.questions_skipped += 1
                    per_site[site_id]["questions_skipped"] += 1
                    skip_counter[reason] += 1
                    continue

                keyed = keyed_options(item_type, q.options)
                chash = _compute_ingest_content_hash(q.stem_text, keyed)
                if chash in seen_hashes:
                    report.questions_duplicates += 1
                    per_site[site_id]["questions_duplicates"] += 1
                    continue

                prepared = await solve_raw(solver, q, (seed_hint,))
                if (
                    prepared.skipped_reason is not None
                    or prepared.solve is None
                    or prepared.solve.answer_schema is None
                ):
                    reason = prepared.skipped_reason or "NO_ANSWER"
                    report.questions_skipped += 1
                    per_site[site_id]["questions_skipped"] += 1
                    skip_counter[reason] += 1
                    continue

                report.questions_ready += 1
                per_site[site_id]["questions_ready"] += 1

                if dry_run:
                    seen_hashes.add(chash)
                    continue

                prepared = _assign_fallback_taxonomy(prepared, seed_hint.id)
                stable_code = f"CRW-{site_id[:6].upper()}-{chash[:16].upper()}"
                provenance = {
                    "origin": "V1_MONGO_CRAWLER",
                    "site_id": site_id,
                    "source_id": str(source_ids[site_id]) if site_id in source_ids else None,
                    "source_url": url,
                    "seed_label": doc.get("seed_label"),
                    "page_title": doc.get("title"),
                    "mongo_id": str(doc.get("_id")) if doc.get("_id") is not None else None,
                    "run_id": doc.get("run_id"),
                    "audit_reason": audit_reason,
                }

                assert actor_id is not None
                try:
                    async with session.begin_nested():
                        outcome = await store_prepared(
                            session,
                            prepared=prepared,
                            tenant_id=resolved_tid,
                            created_by=actor_id,
                            stable_code=stable_code,
                            rights_status=rights_for_site,
                            exam_framework_tags=spec.framework_tags,
                            provenance=provenance,
                        )
                except QuestionConflictError:
                    # Handle rare truncated-hash stable_code collision cleanly.
                    fallback_code = f"CRW-{site_id[:4].upper()}-{chash[:24].upper()}"
                    try:
                        async with session.begin_nested():
                            outcome = await store_prepared(
                                session,
                                prepared=prepared,
                                tenant_id=resolved_tid,
                                created_by=actor_id,
                                stable_code=fallback_code,
                                rights_status=rights_for_site,
                                exam_framework_tags=spec.framework_tags,
                                provenance=provenance,
                            )
                    except (SQLAlchemyError, QuestionAuthoringError, QuestionConflictError, ValueError) as exc:
                        report.questions_errors += 1
                        per_site[site_id]["questions_errors"] += 1
                        _record_error_sample(report, site_id, url, f"{type(exc).__name__}: {exc}")
                        continue
                except (SQLAlchemyError, QuestionAuthoringError, ValueError) as exc:
                    report.questions_errors += 1
                    per_site[site_id]["questions_errors"] += 1
                    _record_error_sample(report, site_id, url, f"{type(exc).__name__}: {exc}")
                    continue

                if outcome.ingested is None:
                    reason = outcome.skipped_reason or "INGEST_SKIPPED"
                    report.questions_skipped += 1
                    per_site[site_id]["questions_skipped"] += 1
                    skip_counter[reason] += 1
                    continue

                seen_hashes.add(chash)
                if outcome.ingested.created:
                    report.questions_created += 1
                    per_site[site_id]["questions_created"] += 1
                    pending_in_batch += 1
                else:
                    report.questions_duplicates += 1
                    per_site[site_id]["questions_duplicates"] += 1

                if pending_in_batch >= batch_size:
                    await _flush_commit(session)
                    await _set_rls_tenant(session, resolved_tid)

        await _flush_commit(session)

    if tax_cache is not None:
        report.taxonomy_subjects_created = tax_cache.subjects_created
        report.taxonomy_topics_created = tax_cache.topics_created
    report.by_site = {k: dict(v) for k, v in per_site.items() if v}
    report.skip_reasons = dict(skip_counter.most_common())
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Import V1 MongoDB crawled HTML docs into V11.3 PostgreSQL.")
    p.add_argument("--mongo-url", default=DEFAULT_MONGO_URL)
    p.add_argument("--mongo-db", default=DEFAULT_MONGO_DB)
    p.add_argument("--collection", default=DEFAULT_MONGO_COLLECTION)
    p.add_argument("--database-url", default=Settings().database_url)
    p.add_argument("--target-tenant", default=DEFAULT_TARGET_TENANT, help="Target tenant UUID or slug.")
    p.add_argument("--created-by", default=None, help="Optional creator user UUID.")
    p.add_argument("--sites", default=None, help="Comma-separated site_ids to import (default: all configured sites).")
    p.add_argument(
        "--trusted-sites",
        default="",
        help="Comma-separated site_ids granted ALLOWED_DERIVATIVE (default: none, fail-closed PENDING_REVIEW).",
    )
    p.add_argument("--audit-reason", default=DEFAULT_AUDIT_REASON)
    p.add_argument("--batch-size", type=int, default=200)
    p.add_argument("--limit", type=int, default=None, help="Max Mongo HTML documents to scan.")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json-out", default=None)
    return p.parse_args(argv)


async def _run_cli(args: argparse.Namespace) -> CrawlerImportReport:
    import pymongo

    sites = [s.strip() for s in args.sites.split(",") if s.strip()] if args.sites else sorted(site_configs().keys())
    trusted = {s.strip() for s in args.trusted_sites.split(",") if s.strip()}
    created_by = uuid.UUID(args.created_by) if args.created_by else None

    mongo_client = pymongo.MongoClient(args.mongo_url)
    col = mongo_client[args.mongo_db][args.collection]
    projection = {
        "_id": 1,
        "site_id": 1,
        "url": 1,
        "title": 1,
        "seed_label": 1,
        "html": 1,
        "fetched_at": 1,
        "run_id": 1,
    }
    cursor = col.find({"site_id": {"$in": sites}}, projection, no_cursor_timeout=False).batch_size(200)

    engine: AsyncEngine = create_async_engine(_make_async_url(args.database_url), pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        report = await import_mongo_crawler_docs(
            session_factory=session_factory,
            mongo_docs=cursor,
            target_tenant=args.target_tenant,
            created_by=created_by,
            sites=sites,
            trusted_sites=trusted,
            audit_reason=args.audit_reason,
            batch_size=max(1, args.batch_size),
            limit=args.limit,
            dry_run=args.dry_run,
        )
    finally:
        cursor.close()
        mongo_client.close()
        await engine.dispose()
    return report


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    report = asyncio.run(_run_cli(args))
    payload = report.to_dict()
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if report.questions_errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
