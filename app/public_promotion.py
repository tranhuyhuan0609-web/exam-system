"""SEO Phase 0: promote a school's clean published material to the system tenant (`system-public`).

    python -m app.cli promote-public --source-tenant h2edu-demo [--apply --audit-reason "..."]

Only the system tenant's PUBLISHED, SYSTEM_PUBLIC rows are visible to a visitor (RLS `hybrid_read_root`), so a lesson
or a question of `h2edu-demo` reaches `/hoc-lieu` and `/cau-hoi` only as a copy there. A source must be PUBLISHED,
VERIFIED, OWNED / ALLOWED_DERIVATIVE and FREE, and hang on the system tenant's own taxonomy / curriculum.

Rights (a decision, never implied):
* a lesson is promoted when it is OWNED, or ALLOWED_DERIVATIVE and entirely rewritten by the synthesis
  (`source.synthesized_by_ai` on every block);
* a question's ALLOWED_DERIVATIVE is set by the machine gatekeeper, and most are verbatim extracts of third-party
  documents: a question is promoted only when the operator clears it (`--clear-for-public`, a stable-code or Drive
  folder prefix) with an `--audit-reason`. Codes of self-declared or third-party origin (PDF-, SIM-, CRW-, LEG-) are
  refused whatever is cleared, as the earlier seed refused them.

Each item is its own transaction in the system tenant: a failure rolls back that item only. Copies keep a provenance
marker (content: `source.promoted_from` of the first block; questions: `change_reason` of the version), so a run is
idempotent, a newer source version becomes the copy's next version, and a copy whose source is no longer promotable is
ARCHIVED. A dry run (the default) reads both tenants and writes nothing.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.modules.assets.public import (
    AssetNotFoundError,
    AssetVisibility,
    fetch_asset_bytes,
    locate_asset,
    register_bronze_asset_from_bytes,
)
from app.modules.authoring.public import collect_asset_references
from app.modules.content.public import (
    ContentPromotionSource,
    archive_promoted_content,
    blocks_from_json,
    ineligible_source_slugs,
    list_content_promotion_sources,
    list_promoted_content_copies,
    stage_promoted_content,
)
from app.modules.quality.public import evaluate_and_publish_content
from app.modules.questions.public import (
    THIRD_PARTY_ORIGIN_PREFIXES,
    QuestionPromotionSource,
    archive_promoted_question,
    ineligible_source_codes,
    list_promoted_question_copies,
    list_question_promotion_sources,
    publish_question_version,
    stage_promoted_question,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger("app.public_promotion")

CORRELATION = "public-promotion"
REVIEW_QUEUE = "PUBLIC_PROMOTION"
FORBIDDEN_ORIGIN_PREFIXES = THIRD_PARTY_ORIGIN_PREFIXES  # the same codes the gatekeeper never clears
PAGE = 200
MIN_AUDIT_REASON = 10
_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}


class _RollBack(Exception):
    """Raised inside an item's transaction to undo its staging when the publication is refused."""

    def __init__(self, reason: str, details: Sequence[str] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.details = tuple(details)


@dataclass(slots=True)
class EntityReport:
    sources: int = 0
    actions: Counter[str] = field(default_factory=Counter)
    skipped: Counter[str] = field(default_factory=Counter)
    blocked: Counter[str] = field(default_factory=Counter)
    not_cleared_by_prefix: Counter[str] = field(default_factory=Counter)
    not_cleared_by_folder: Counter[str] = field(default_factory=Counter)
    archived: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self, *, include_items: bool) -> dict[str, Any]:
        body: dict[str, Any] = {
            "sources": self.sources,
            "actions": dict(self.actions.most_common()),
            "skipped": dict(self.skipped.most_common()),
            "blocked": dict(self.blocked.most_common()),
            "archived": self.archived,
        }
        if self.not_cleared_by_prefix:
            body["not_cleared_by_prefix"] = dict(self.not_cleared_by_prefix.most_common())
            body["not_cleared_by_folder"] = dict(self.not_cleared_by_folder.most_common(20))
        if include_items:
            body["items"] = self.items
        return body


@dataclass(slots=True)
class PromotionReport:
    source_tenant_id: uuid.UUID
    dry_run: bool
    clear_for_public: tuple[str, ...]
    content: EntityReport = field(default_factory=EntityReport)
    questions: EntityReport = field(default_factory=EntityReport)

    @property
    def promoted_content(self) -> int:
        return sum(self.content.actions[a] for a in ("CREATE", "UPDATE", "REPUBLISH"))

    @property
    def promoted_questions(self) -> int:
        return sum(self.questions.actions[a] for a in ("CREATE", "UPDATE", "REPUBLISH"))

    def as_dict(self, *, include_items: bool = True) -> dict[str, Any]:
        return {
            "source_tenant_id": str(self.source_tenant_id),
            "mode": "dry-run" if self.dry_run else "apply",
            "clear_for_public": list(self.clear_for_public),
            "promoted_content": self.promoted_content,
            "promoted_questions": self.promoted_questions,
            "content": self.content.as_dict(include_items=include_items),
            "questions": self.questions.as_dict(include_items=include_items),
        }


# --- pure helpers -----------------------------------------------------------------------------------------------


def remap_json(value: Any, asset_map: Mapping[uuid.UUID, uuid.UUID]) -> Any:
    if not asset_map:
        return value
    raw = json.dumps(value, ensure_ascii=False)
    for old, new in asset_map.items():
        raw = raw.replace(str(old), str(new))
    return json.loads(raw)


def is_cleared(patterns: Sequence[str], *keys: str) -> bool:
    """A source is cleared when one of the operator's prefixes starts one of its keys (code, slug, Drive folder)."""
    return any(key and key.startswith(p) for p in patterns if p for key in keys)


def code_family(code: str) -> str:
    return code.split("-", 1)[0] + "-" if "-" in code else code


def folder_family(folder_path: str) -> str:
    parts = [p for p in folder_path.split("/") if p]
    return "/" + parts[0] if parts else "(no folder)"


def content_rights_problem(source: ContentPromotionSource, patterns: Sequence[str]) -> str | None:
    if source.rights_status == "OWNED" or source.ai_rewritten:
        return None
    if is_cleared(patterns, source.slug, source.folder_path):
        return None
    return "NOT_CLEARED_FOR_PUBLIC"


def question_rights_problem(source: QuestionPromotionSource, patterns: Sequence[str]) -> str | None:
    if source.stable_code.startswith(FORBIDDEN_ORIGIN_PREFIXES):
        return "FORBIDDEN_ORIGIN"
    if is_cleared(patterns, source.stable_code, source.folder_path):
        return None
    return "NOT_CLEARED_FOR_PUBLIC"


def _asset_ids_in(value: Any) -> set[uuid.UUID]:
    """Ids under an `asset_id`-like key of a JSON value (figures of a stem, an option, a stimulus)."""
    found: set[uuid.UUID] = set()
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, Mapping):
            for key, item in current.items():
                if "asset" in str(key).lower() and isinstance(item, str):
                    try:
                        found.add(uuid.UUID(item.removeprefix("asset://")))
                    except ValueError:
                        pass
                else:
                    stack.append(item)
        elif isinstance(current, list):
            stack.extend(current)
    return found


# --- assets -----------------------------------------------------------------------------------------------------


class AssetCopier:
    """Copies source assets into the system tenant once per run (deduplicated by sha256 there: idempotent)."""

    def __init__(self, source_tenant_id: uuid.UUID) -> None:
        self.source_tenant_id = source_tenant_id
        self.mapping: dict[uuid.UUID, uuid.UUID] = {}

    async def copy(self, asset_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        wanted = list(dict.fromkeys(asset_ids))
        todo = [a for a in wanted if a not in self.mapping]
        if todo:
            async with tenant_transaction(self.source_tenant_id, role=DbRole.APP_RW) as session:
                locations = [await locate_asset(session, asset_id=a) for a in todo]
            payloads = [(loc, await fetch_asset_bytes(loc)) for loc in locations]  # network I/O, no transaction
            async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                for loc, raw in payloads:
                    view, _ = await register_bronze_asset_from_bytes(
                        session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, raw_bytes=raw,
                        filename=f"{loc.asset_id}{_EXT.get(loc.mime_type, '.bin')}", mime_type=loc.mime_type,
                        visibility=AssetVisibility.SYSTEM_PUBLIC, correlation_id=CORRELATION,
                    )  # fmt: skip
                    self.mapping[loc.asset_id] = view.id
        return {a: self.mapping[a] for a in wanted}


# --- content ----------------------------------------------------------------------------------------------------


async def _promote_content(
    report: PromotionReport, *, actor_id: uuid.UUID, limit: int | None, copier: AssetCopier
) -> None:
    out, source_tenant = report.content, report.source_tenant_id
    async with tenant_transaction(source_tenant, role=DbRole.APP_RW) as session:
        sources = await list_content_promotion_sources(session, tenant_id=source_tenant)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        copies = await list_promoted_content_copies(session, source_tenant_id=source_tenant)
    out.sources = len(sources)
    for source in sources[:limit]:
        entry: dict[str, Any] = {"slug": source.slug, "source_item_id": str(source.item_id)}
        if problem := content_rights_problem(source, report.clear_for_public):
            out.skipped[problem] += 1
            out.items.append({**entry, "action": "SKIPPED", "reason": problem})
            continue
        try:
            refs = [uuid.UUID(r) for r in collect_asset_references(blocks_from_json(source.blocks))]
        except (KeyError, TypeError, ValueError) as exc:
            out.skipped["INVALID_BLOCKS"] += 1
            out.items.append({**entry, "action": "SKIPPED", "reason": "INVALID_BLOCKS", "detail": str(exc)[:200]})
            continue
        try:
            asset_map = {} if report.dry_run else await copier.copy(refs)
        except AssetNotFoundError as exc:
            out.skipped["ASSET_COPY_FAILED"] += 1
            out.items.append({**entry, "action": "SKIPPED", "reason": "ASSET_COPY_FAILED", "detail": str(exc)[:200]})
            continue
        blocks = remap_json([dict(b) for b in source.blocks], asset_map)
        try:
            async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                staged = await stage_promoted_content(
                    session, source, created_by=actor_id, blocks=blocks, dry_run=report.dry_run
                )
                if staged.action in ("CREATE", "UPDATE") and not report.dry_run:
                    assert staged.item_id is not None
                    gate = await evaluate_and_publish_content(
                        session, content_item_id=staged.item_id, actor_id=actor_id, access_tier="FREE",
                        correlation_id=CORRELATION, allow_published_item=True,
                    )  # fmt: skip
                    if not gate.passed:
                        raise _RollBack("GATE_BLOCKED", (*gate.reason_codes, *gate.details))
        except _RollBack as exc:
            for code in exc.details:
                if ":" not in code:  # the reason codes; the details carry a colon
                    out.blocked[code] += 1
            out.actions["BLOCKED"] += 1
            out.items.append({**entry, "action": "BLOCKED", "reasons": list(exc.details)})
            continue
        except Exception as exc:  # one item's failure is its own outcome
            log.exception("content promotion %s failed", source.slug)
            out.actions["ERROR"] += 1
            out.items.append({**entry, "action": "ERROR", "detail": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        bucket = out.skipped if staged.action == "SKIPPED" else out.actions
        bucket[staged.reason or staged.action] += 1
        out.items.append(
            {**entry, "action": staged.action, "reason": staged.reason,
             "copy_item_id": None if staged.item_id is None else str(staged.item_id)}
        )  # fmt: skip

    # copies whose source is no longer promotable are withdrawn
    published = [c for c in copies.values() if c.publication_status == "PUBLISHED"]
    async with tenant_transaction(source_tenant, role=DbRole.APP_RW) as session:
        gone = await ineligible_source_slugs(session, tenant_id=source_tenant, slugs=[c.slug for c in published])
    for copy_ in (c for c in published if c.slug in gone):
        if not report.dry_run:
            async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                if not await archive_promoted_content(session, copy_.item_id):
                    continue
        out.archived += 1
        out.items.append({"slug": copy_.slug, "action": "ARCHIVE", "copy_item_id": str(copy_.item_id)})


# --- questions --------------------------------------------------------------------------------------------------


async def _promote_questions(
    report: PromotionReport, *, actor_id: uuid.UUID, limit: int | None, audit_reason: str, copier: AssetCopier
) -> None:
    from app.modules.questions.public import (
        PublishGateBlockedError,
        QuestionConflictError,
        QuestionValidationFailedError,
    )
    from app.modules.review.public import ReviewConflictError, approve_question_version

    refused = (PublishGateBlockedError, QuestionConflictError, QuestionValidationFailedError, ReviewConflictError)
    out, source_tenant = report.questions, report.source_tenant_id
    after: uuid.UUID | None = None
    seen = 0
    while limit is None or seen < limit:
        async with tenant_transaction(source_tenant, role=DbRole.APP_RW) as session:
            page = await list_question_promotion_sources(session, tenant_id=source_tenant, after_id=after, limit=PAGE)
        if not page:
            break
        after = page[-1].question_id
        for source in page:
            if limit is not None and seen >= limit:
                break
            seen += 1
            out.sources += 1
            entry: dict[str, Any] = {"stable_code": source.stable_code, "source_question_id": str(source.question_id)}
            if problem := question_rights_problem(source, report.clear_for_public):
                out.skipped[problem] += 1
                if problem == "NOT_CLEARED_FOR_PUBLIC":
                    out.not_cleared_by_prefix[code_family(source.stable_code)] += 1
                    out.not_cleared_by_folder[folder_family(source.folder_path)] += 1
                continue  # the not-cleared bulk stays out of the item list (the counts above say it)
            assets = {*source.asset_ids, *_asset_ids_in(source.stem_json), *_asset_ids_in(source.options_json),
                      *(_asset_ids_in(source.stimulus) if source.stimulus else set())}  # fmt: skip
            try:
                asset_map = {} if report.dry_run else await copier.copy(assets)
            except AssetNotFoundError as exc:
                out.skipped["ASSET_COPY_FAILED"] += 1
                out.items.append(
                    {**entry, "action": "SKIPPED", "reason": "ASSET_COPY_FAILED", "detail": str(exc)[:200]}
                )
                continue
            try:
                async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                    staged = await stage_promoted_question(
                        session, source, created_by=actor_id, asset_map=asset_map, dry_run=report.dry_run
                    )
                    if staged.action in ("CREATE", "UPDATE") and not report.dry_run:
                        assert staged.draft_version_id is not None
                        try:
                            await approve_question_version(
                                session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, reviewer_id=actor_id,
                                version_id=staged.draft_version_id, reason=audit_reason, queue_name=REVIEW_QUEUE,
                            )  # fmt: skip
                            await publish_question_version(
                                session, staged.draft_version_id, approved_by=actor_id, correlation_id=CORRELATION,
                                require_version_review=True,
                            )  # fmt: skip
                        except refused as exc:
                            raise _RollBack(getattr(exc, "code", type(exc).__name__), (str(exc)[:200],)) from exc
            except _RollBack as exc:
                out.actions["BLOCKED"] += 1
                out.blocked[exc.reason] += 1
                out.items.append({**entry, "action": "BLOCKED", "reason": exc.reason, "details": list(exc.details)})
                continue
            except Exception as exc:  # one item's failure is its own outcome
                log.exception("question promotion %s failed", source.stable_code)
                out.actions["ERROR"] += 1
                out.items.append({**entry, "action": "ERROR", "detail": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            bucket = out.skipped if staged.action == "SKIPPED" else out.actions
            bucket[staged.reason or staged.action] += 1
            out.items.append(
                {**entry, "action": staged.action, "reason": staged.reason,
                 "copy_question_id": None if staged.question_id is None else str(staged.question_id)}
            )  # fmt: skip
        if len(page) < PAGE:
            break

    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        copies = await list_promoted_question_copies(session, source_tenant_id=source_tenant)
    published = [c for c in copies.values() if c.publication_status == "PUBLISHED"]
    gone: set[str] = set()
    for start in range(0, len(published), 500):
        chunk = published[start : start + 500]
        async with tenant_transaction(source_tenant, role=DbRole.APP_RW) as session:
            gone |= await ineligible_source_codes(
                session, tenant_id=source_tenant, codes=[c.source_code for c in chunk]
            )
    for copy_ in (c for c in published if c.source_code in gone):
        if not report.dry_run:
            async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
                if not await archive_promoted_question(session, copy_.question_id):
                    continue
        out.archived += 1
        out.items.append(
            {"stable_code": copy_.stable_code, "action": "ARCHIVE", "copy_question_id": str(copy_.question_id)}
        )


# --- the run ----------------------------------------------------------------------------------------------------


ENTITIES = ("content", "questions")


async def run_public_promotion(
    source_tenant_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    dry_run: bool = True,
    limit: int | None = None,
    entities: Sequence[str] = ENTITIES,
    clear_for_public: Sequence[str] = (),
    audit_reason: str | None = None,
) -> PromotionReport:
    """Promote `source_tenant_id`'s clean published lessons and cleared questions to the system tenant.

    `limit` caps the sources evaluated per entity (None: all). Applying question promotions needs an `audit_reason`
    (it is the A09 approval's reason on every copy)."""
    if source_tenant_id == SYSTEM_PUBLIC_TENANT_ID:
        raise ValueError("the source tenant must be a school, not the system tenant")
    if bad := [e for e in entities if e not in ENTITIES]:
        raise ValueError(f"unknown entities {bad}; use {', '.join(ENTITIES)}")
    patterns = tuple(p.strip() for p in clear_for_public if p and p.strip())
    if not dry_run and "questions" in entities and patterns and len((audit_reason or "").strip()) < MIN_AUDIT_REASON:
        raise ValueError(f"--audit-reason (at least {MIN_AUDIT_REASON} characters) is required to clear questions")
    report = PromotionReport(source_tenant_id=source_tenant_id, dry_run=dry_run, clear_for_public=patterns)
    copier = AssetCopier(source_tenant_id)
    if "content" in entities:
        await _promote_content(report, actor_id=actor_id, limit=limit, copier=copier)
    if "questions" in entities:
        await _promote_questions(
            report, actor_id=actor_id, limit=limit, audit_reason=(audit_reason or "").strip(), copier=copier
        )
    return report
