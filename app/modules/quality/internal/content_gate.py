"""Content Gatekeeper: automatic check and publication of DRAFT learning content (B01 items, B02 validators).

The question pipeline has `gatekeeper.run_gate`; this is its counterpart for `content_items` / `content_versions`.
An item is published automatically only when every check passes:

1. rights are `OWNED` or `ALLOWED_DERIVATIVE` (anything else, `LICENSED` included, waits for a human);
2. it hangs on the taxonomy or the curriculum;
3. its newest version is a mutable DRAFT with at least `MIN_TEXT_CHARS` of text and one core study block
   (`THEORY_SUMMARY`, `FORMULA_BOX`, `METHOD_STEPS`, `WORKED_EXAMPLE`);
4. the B02 Block Studio validator (`validate_content_version`, KaTeX included) reports nothing;
5. no shattered OLE/PDF formulas (`has_broken_study_math`) and no raw-source leftovers (watermarks, page footers,
   unresolved `[[FIG_...]]` placeholders).

A pass records an A09 APPROVE on the version (the audit trail), marks the item VERIFIED, materialises its blocks
and publishes it through `publish_version`, which writes the publication row and the `content.published` outbox
event in the same transaction. A failure writes nothing and returns its reason codes. The batch runs one tenant
transaction per item, so one bad item never rolls back another; a second run finds the published items gone from
the queue and reports the same reasons for the rest, creating no new versions.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.authoring.public import (
    collect_asset_references,
    load_asset_catalog,
    materialize_version_blocks,
    validate_content_version,
    validate_katex_syntax,
)
from app.modules.content.public import (
    ContentBlockDraft,
    ContentBlockType,
    ContentConflictError,
    ContentNotFoundError,
    ContentType,
    ContentValidationFailedError,
    ContentValidationReport,
    ContentVersionState,
    ContentVersionStatus,
    PublishGateBlockedError,
    blocks_from_json,
    get_content_item,
    list_content_gate_candidates,
    list_content_versions,
    mark_content_verified,
    publish_version,
)
from app.modules.parsers.public import has_broken_study_math
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger("app.content_gatekeeper")

AUTO_PUBLISH_RIGHTS: tuple[str, ...] = ("OWNED", "ALLOWED_DERIVATIVE")
CORE_BLOCK_TYPES = frozenset(
    {
        ContentBlockType.THEORY_SUMMARY,
        ContentBlockType.FORMULA_BOX,
        ContentBlockType.METHOD_STEPS,
        ContentBlockType.WORKED_EXAMPLE,
        ContentBlockType.TEXTBOOK_EXERCISE_QA,  # a "Giải bài tập SGK" page may hold nothing else
    }
)
MIN_TEXT_CHARS = 180
REVIEW_QUEUE = "CONTENT_GATE"

# reason codes (stable strings: they reach the CLI JSON and the Telegram report)
RIGHTS_NOT_CLEARED = "RIGHTS_NOT_CLEARED"
NOT_DRAFT = "NOT_DRAFT"
MISSING_TAXONOMY = "MISSING_TAXONOMY"
NO_DRAFT_VERSION = "NO_DRAFT_VERSION"
INVALID_BLOCKS = "INVALID_BLOCKS"
TOO_SHORT = "TOO_SHORT"
MISSING_CORE_BLOCK = "MISSING_CORE_BLOCK"
BROKEN_KATEX = "BROKEN_KATEX"
INVALID_CONTENT = "INVALID_CONTENT"
BROKEN_OLE_MATH = "BROKEN_OLE_MATH"
RAW_ARTIFACTS = "RAW_ARTIFACTS"
RAW_LATEX_OUTSIDE_MATH = "RAW_LATEX_OUTSIDE_MATH"
PUBLISH_BLOCKED = "PUBLISH_BLOCKED"

_KATEX_CODES = frozenset(
    {
        "UNCLOSED_KATEX_INLINE",
        "UNCLOSED_KATEX_DISPLAY",
        "UNBALANCED_KATEX_BRACE",
        "FORBIDDEN_KATEX_COMMAND",
        "MISMATCHED_KATEX_ENVIRONMENT",
    }
)
_RAW_ARTIFACT_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("WATERMARK_TIKTOK", re.compile(r"tik\s*tok\s*@", re.IGNORECASE)),
    ("PAGE_FOOTER", re.compile(r"\bTrang\s+\d+\s*/", re.IGNORECASE)),
    ("UNRESOLVED_FIGURE", re.compile(r"\[\[FIG_")),
    ("LEGACY_STAT_STUB", re.compile(r"Ngân hàng H2Edu có|Các khái niệm hay gặp:", re.IGNORECASE)),
)
# math spans ($$..$$, $..$, \(..\), \[..\]): what is left once they are cut out is shown as plain text, so a
# LaTeX command there (`\vec{u}`, `\Delta`) reaches the reader raw
_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]+?\$\$|\$(?:\\.|[^$\\])+\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]")
# a command name: `\frac`, `\neq`, `\Delta`, `\Rightarrow`. Not `A\B` / `S\T` (set difference written as text) and
# not an escaped newline stored verbatim (`\nBước 2`), which is its own leftover (LITERAL_NEWLINE_ESCAPE)
_LATEX_COMMAND_RE = re.compile(r"\\(?!n(?![a-z]))(?:[a-z][A-Za-z]+|[A-Z][a-z]+[A-Za-z]*)")
_LITERAL_NEWLINE_RE = re.compile(r"\\n(?![a-z])")
# payload keys that carry provenance or references, not reader-facing text
_NON_TEXT_KEYS = frozenset({"source", "legacy_id"})

VERDICT_PUBLISHED = "PUBLISHED"
VERDICT_WOULD_PUBLISH = "WOULD_PUBLISH"  # dry run: every check passed, nothing written
VERDICT_BLOCKED = "BLOCKED"
VERDICT_ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class ContentGateOutcome:
    content_item_id: uuid.UUID
    verdict: str
    reason_codes: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    version_id: uuid.UUID | None = None
    title: str | None = None
    text_chars: int = 0
    publication_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None

    @property
    def passed(self) -> bool:
        return self.verdict in (VERDICT_PUBLISHED, VERDICT_WOULD_PUBLISH)

    def as_dict(self) -> dict[str, Any]:
        return {
            "content_item_id": str(self.content_item_id),
            "verdict": self.verdict,
            "reason_codes": list(self.reason_codes),
            "details": list(self.details),
            "version_id": None if self.version_id is None else str(self.version_id),
            "title": self.title,
            "text_chars": self.text_chars,
            "publication_id": None if self.publication_id is None else str(self.publication_id),
            "event_id": None if self.event_id is None else str(self.event_id),
        }


@dataclass(slots=True)
class ContentGateBatchReport:
    tenant_id: uuid.UUID
    dry_run: bool
    outcomes: list[ContentGateOutcome] = field(default_factory=list)

    @property
    def published(self) -> int:
        return sum(1 for o in self.outcomes if o.verdict == VERDICT_PUBLISHED)

    @property
    def would_publish(self) -> int:
        return sum(1 for o in self.outcomes if o.verdict == VERDICT_WOULD_PUBLISH)

    @property
    def blocked(self) -> int:
        return sum(1 for o in self.outcomes if o.verdict == VERDICT_BLOCKED)

    @property
    def errors(self) -> int:
        return sum(1 for o in self.outcomes if o.verdict == VERDICT_ERROR)

    def reason_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for outcome in self.outcomes:
            for code in outcome.reason_codes:
                counts[code] = counts.get(code, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def as_dict(self, *, include_outcomes: bool = True) -> dict[str, Any]:
        body: dict[str, Any] = {
            "tenant_id": str(self.tenant_id),
            "mode": "dry-run" if self.dry_run else "apply",
            "evaluated": len(self.outcomes),
            "published": self.published,
            "would_publish": self.would_publish,
            "blocked": self.blocked,
            "errors": self.errors,
            "reason_counts": self.reason_counts(),
        }
        if include_outcomes:
            body["outcomes"] = [o.as_dict() for o in self.outcomes]
        return body


# -- pure checks ------------------------------------------------------------------------------------------------


def _reader_texts(value: Any) -> list[str]:
    """Reader-facing strings of a block payload (iterative walk): provenance (`source`), id and asset fields and
    `asset://` references are left out, everything else (text, heading, latex, steps, solution...) counts."""
    out: list[str] = []
    stack: list[Any] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if not current.strip().startswith("asset://"):
                out.append(current)
        elif isinstance(current, Mapping):
            for key, item in current.items():
                name = str(key).lower()
                if name in _NON_TEXT_KEYS or name.endswith("_id") or "asset" in name or name.endswith("_url"):
                    continue
                stack.append(item)
        elif isinstance(current, (list, tuple)):
            stack.extend(current)
    return out


def raw_artifact_codes(text: str) -> list[str]:
    """Names of the raw-source leftovers found in `text` (watermarks, page footers, figure placeholders, newlines
    stored as a literal `\\n` outside math)."""
    found = [name for name, pattern in _RAW_ARTIFACT_RES if pattern.search(text)]
    if _LITERAL_NEWLINE_RE.search(_MATH_SPAN_RE.sub(" ", text)):
        found.append("LITERAL_NEWLINE_ESCAPE")
    return found


def item_level_reasons(*, rights_status: str, publication_status: str, has_topic: bool) -> tuple[list[str], list[str]]:
    """The checks on the item itself (rights, status, topic): (reason codes, details)."""
    reasons: list[str] = []
    details: list[str] = []
    if rights_status not in AUTO_PUBLISH_RIGHTS:
        reasons.append(RIGHTS_NOT_CLEARED)
        details.append(f"{RIGHTS_NOT_CLEARED}: rights_status is {rights_status}, one of "
                       f"{', '.join(AUTO_PUBLISH_RIGHTS)} is required")  # fmt: skip
    if publication_status != "DRAFT":
        reasons.append(NOT_DRAFT)
        details.append(f"{NOT_DRAFT}: publication_status is {publication_status}")
    if not has_topic:
        reasons.append(MISSING_TAXONOMY)
        details.append(f"{MISSING_TAXONOMY}: neither primary_taxonomy_node_id nor curriculum_node_id is set")
    return reasons, details


def raw_latex_outside_math(text: str) -> list[str]:
    """LaTeX commands written outside any math delimiter (they render as raw text), in first-seen order."""
    return list(dict.fromkeys(_LATEX_COMMAND_RE.findall(_MATH_SPAN_RE.sub(" ", text))))


def default_visibility_scope(tenant_id: uuid.UUID) -> str:
    """SYSTEM_PUBLIC only for the system tenant's material: RLS shares nothing else across tenants, so a school's
    item is TENANT_PRIVATE (promoting it to the system tenant is a separate step)."""
    return "SYSTEM_PUBLIC" if tenant_id == SYSTEM_PUBLIC_TENANT_ID else "TENANT_PRIVATE"


def evaluate_content_draft(
    *,
    rights_status: str,
    publication_status: str,
    has_topic: bool,
    title: str,
    summary_md: str | None,
    blocks: Sequence[ContentBlockDraft],
    validation: ContentValidationReport | None,
) -> tuple[list[str], list[str], int]:
    """The gate's verdict on one draft without any database access: (reason codes, details, text length).

    `validation` is the B02 report on the version (None when the blocks could not even be parsed)."""
    reasons, details = item_level_reasons(
        rights_status=rights_status, publication_status=publication_status, has_topic=has_topic
    )

    def flag(code: str, detail: str | None = None) -> None:
        if code not in reasons:
            reasons.append(code)
        if detail:
            details.append(f"{code}: {detail}")

    texts = [t for b in blocks if isinstance(b.payload_json, Mapping) for t in _reader_texts(b.payload_json)]
    body = "\n".join(t for t in texts if t.strip())
    text_chars = len(body.strip())
    if text_chars < MIN_TEXT_CHARS:
        flag(TOO_SHORT, f"{text_chars} characters of text, {MIN_TEXT_CHARS} required")
    if not any(b.block_type in CORE_BLOCK_TYPES for b in blocks):
        flag(MISSING_CORE_BLOCK, "no theory, formula, method, worked example or textbook exercise block")

    for issue in validate_katex_syntax(title or ""):
        flag(BROKEN_KATEX, f"title: [{issue.code}] {issue.message}")
    if validation is not None:
        for issue in validation.issues:
            where = "summary" if issue.block_order is None else f"block {issue.block_order}"
            code = BROKEN_KATEX if issue.code in _KATEX_CODES else INVALID_CONTENT
            flag(code, f"{where}: [{issue.code}] {issue.message}")

    full = "\n".join(filter(None, (title, summary_md or "", body)))
    if has_broken_study_math(full):
        flag(BROKEN_OLE_MATH, "shattered OLE / PDF formulas (cid glyphs, missing formula gaps, vertical tokens)")
    for name in raw_artifact_codes(full):
        flag(RAW_ARTIFACTS, name)
    if raw := raw_latex_outside_math(full):
        flag(RAW_LATEX_OUTSIDE_MATH, ", ".join(raw[:6]))
    return reasons, details, text_chars


# -- database steps ---------------------------------------------------------------------------------------------


async def evaluate_and_publish_content(
    session: AsyncSession,
    *,
    content_item_id: uuid.UUID,
    actor_id: uuid.UUID,
    visibility_scope: str | None = None,
    access_tier: str = "FREE",
    dry_run: bool = False,
    correlation_id: str | None = None,
    allow_published_item: bool = False,
) -> ContentGateOutcome:
    """Check one content item and, when every check passes and `dry_run` is false, publish its DRAFT version.

    `allow_published_item`: an item that is already PUBLISHED may get its next (DRAFT) version published this way
    (the public promotion bringing a copy up to date); by default only a DRAFT item is the gate's.

    `visibility_scope` None: `default_visibility_scope` of the item's tenant. Runs in the caller's tenant
    transaction (`session`). The writes go through a savepoint: a publish refused
    late (a concurrent edit, the database gate) leaves the session usable and the item untouched."""
    item = await get_content_item(session, content_item_id)
    if item is None:
        raise ContentNotFoundError("content item not found")
    status = "DRAFT" if allow_published_item and item.publication_status == "PUBLISHED" else item.publication_status
    versions = await list_content_versions(session, content_item_id)
    newest = versions[-1] if versions else None

    def blocked(codes: Iterable[str], details: Iterable[str] = (), **extra: Any) -> ContentGateOutcome:
        return ContentGateOutcome(item.id, VERDICT_BLOCKED, tuple(codes), tuple(details), **extra)

    has_topic = bool(item.primary_taxonomy_node_id or item.curriculum_node_id)
    if newest is None or newest.status != ContentVersionStatus.DRAFT or newest.is_immutable:
        reasons, details = item_level_reasons(
            rights_status=item.rights_status, publication_status=status, has_topic=has_topic
        )
        status = "none" if newest is None else f"{newest.status} (v{newest.version_no})"
        return blocked(
            [*reasons, NO_DRAFT_VERSION],
            [*details, f"{NO_DRAFT_VERSION}: newest version is {status}"],
            version_id=None if newest is None else newest.id,
            title=None if newest is None else newest.title,
        )

    base = {"version_id": newest.id, "title": newest.title}
    try:
        blocks = blocks_from_json(newest.blocks)
    except (KeyError, TypeError, ValueError) as exc:
        return blocked([INVALID_BLOCKS], [f"{INVALID_BLOCKS}: {type(exc).__name__}: {exc}"], **base)

    catalog = await load_asset_catalog(session, collect_asset_references(blocks))
    state = ContentVersionState(
        content_item_id=str(item.id),
        tenant_id=str(item.tenant_id),
        content_type=ContentType(item.content_type),
        version_no=newest.version_no,
        title=newest.title,
        summary_md=newest.summary_md or "",
        blocks=blocks,
        status=ContentVersionStatus(newest.status),
        is_immutable=newest.is_immutable,
        created_by=None if newest.created_by is None else str(newest.created_by),
    )
    report = validate_content_version(state, asset_catalog=catalog)
    reasons, details, text_chars = evaluate_content_draft(
        rights_status=item.rights_status,
        publication_status=status,
        has_topic=has_topic,
        title=newest.title,
        summary_md=newest.summary_md,
        blocks=blocks,
        validation=report,
    )
    if reasons:
        return blocked(reasons, details, text_chars=text_chars, **base)
    if dry_run:
        return ContentGateOutcome(item.id, VERDICT_WOULD_PUBLISH, text_chars=text_chars, **base)

    def validator(candidate: ContentVersionState) -> ContentValidationReport:
        return validate_content_version(candidate, asset_catalog=catalog)

    own_assets = [uuid.UUID(k) for k, entry in catalog.items() if entry.tenant_id == str(item.tenant_id)]
    reason = (
        f"AUTO_CONTENT_GATE: rights {item.rights_status}, {text_chars} chars, B02/KaTeX/OLE/raw-artifact checks passed"
    )
    from app.modules.review.public import ReviewConflictError, approve_content_version

    try:
        async with session.begin_nested():
            await approve_content_version(
                session, tenant_id=item.tenant_id, reviewer_id=actor_id, version_id=newest.id, reason=reason,
                queue_name=REVIEW_QUEUE,
            )  # fmt: skip
            await mark_content_verified(
                session, item.id, tenant_id=item.tenant_id, rights_status=item.rights_status,
                visibility_scope=visibility_scope or default_visibility_scope(item.tenant_id),
                access_tier=access_tier,
            )  # fmt: skip
            # the blocks as rows before the freeze (trg_freeze_content_blocks refuses them afterwards)
            await materialize_version_blocks(session, tenant_id=item.tenant_id, version_id=newest.id, blocks=blocks)
            result = await publish_version(
                session, newest.id, published_by=actor_id, validator=validator, own_asset_ids=own_assets,
                correlation_id=correlation_id,
            )  # fmt: skip
    except (ContentValidationFailedError, PublishGateBlockedError, ContentConflictError, ReviewConflictError) as exc:
        detail = f"{PUBLISH_BLOCKED}: {type(exc).__name__}: {exc}"
        return blocked([PUBLISH_BLOCKED], [detail], text_chars=text_chars, **base)
    return ContentGateOutcome(
        item.id,
        VERDICT_PUBLISHED,
        text_chars=text_chars,
        publication_id=result.publication_id,
        event_id=result.event_id,
        **base,
    )


async def run_content_gate_batch(
    tenant_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    limit: int = 100,
    dry_run: bool = False,
    visibility_scope: str | None = None,
    access_tier: str = "FREE",
    correlation_id: str | None = None,
) -> ContentGateBatchReport:
    """Run the gate over the tenant's DRAFT, rights-cleared items (oldest first, at most `limit`).

    `visibility_scope` None: chosen per tenant (`default_visibility_scope`). One tenant transaction (as
    ulp_app_rw) per item: a failure, even an unexpected one, is that item's outcome
    (`ERROR`) and never touches what the batch already published."""
    report = ContentGateBatchReport(tenant_id=tenant_id, dry_run=dry_run)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        candidate_ids = await list_content_gate_candidates(
            session, tenant_id=tenant_id, rights_statuses=AUTO_PUBLISH_RIGHTS, limit=limit
        )
    for item_id in candidate_ids:
        try:
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                outcome = await evaluate_and_publish_content(
                    session, content_item_id=item_id, actor_id=actor_id, visibility_scope=visibility_scope,
                    access_tier=access_tier, dry_run=dry_run, correlation_id=correlation_id,
                )  # fmt: skip
        except Exception as exc:  # one item's failure is its own outcome, the batch goes on
            log.exception("content gate %s failed", item_id)
            detail = f"{type(exc).__name__}: {exc}"[:300]
            outcome = ContentGateOutcome(item_id, VERDICT_ERROR, ("UNEXPECTED_ERROR",), (detail,))
        report.outcomes.append(outcome)
        log.info("content gate %s: %s %s", item_id, outcome.verdict, ",".join(outcome.reason_codes))
    return report
