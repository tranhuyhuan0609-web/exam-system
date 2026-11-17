"""A02 crawl queue: a site source walks its own table of contents, page by page, through every crawl guard.

Replaces the V1 Scrapy spider + Kafka pipeline (`app/pipeline/`). A source whose `adapter_key` names a site adapter
(``configs/sites/<site_id>.yaml``) is crawled from its URLs in `crawl_urls`:

* a **listing** page (a rule of kind ``listing``: an index, a chapter, a page of a topic) is fetched
  (`fetch_permitted_page`: pinned public DNS, robots.txt, the per-domain interval, no redirect, a size cap), its links
  are read by A05 `discover_links` (the chapter / lesson context of the source's table of contents), recorded as a fetch
  (`record_crawl_fetch_and_evaluate_drift`: a listing that keeps yielding nothing pauses the source), and the new ones
  are queued with `enqueue_crawl_job` (each URL validated against the source's allowlist again);
* a **detail** page goes through `fetch_and_import`: the adapter reads its questions, the AI solver keeps the page's
  key and tags topic and difficulty, and the questions are stored as DRAFTs with the source's `rights_status`.

A URL already queued, or fetched less than the site's `refresh_days` ago, is not queued again, so walking the same
listing twice adds nothing. `process_crawl_queue_once` runs one pass for one tenant (the worker loops over tenants);
the network and the AI run with no transaction open, between short ones. The questions a pass stores are authored by
the user who started the source's crawl (`config_json.crawl_owner_user_id`, set by `start_site_crawl`).
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.infrastructure.ai_solver import AiSolver
from app.modules.crawler.internal.fetch_import import (
    CrawlFetchError,
    HostResolver,
    fetch_and_import,
    fetch_permitted_page,
)
from app.modules.crawler.internal.politeness import DomainPolitenessLimiter
from app.modules.crawler.internal.redirects import RobotsPolicy
from app.modules.crawler.internal.service import (
    CrawlerPolicyBlockedError,
    CrawlerValidationError,
    _build_policy,
    _load_crawler_source,
    _upsert_crawl_url,
    enqueue_crawl_job,
    record_crawl_fetch_and_evaluate_drift,
)
from app.modules.parsers.public import discover_links, site_config
from app.platform.tenancy import DbRole, tenant_transaction

logger = logging.getLogger(__name__)

MAX_LINKS_PER_LISTING = 500
DEFAULT_PASS_LIMIT = 10


@dataclass(frozen=True, slots=True)
class DiscoverResult:
    source_id: uuid.UUID
    url: str
    http_status: int
    found: int
    queued: tuple[str, ...]
    already_known: int
    fetch_id: uuid.UUID
    drift_detected: bool


@dataclass
class CrawlPassStats:
    listings: int = 0
    details: int = 0
    queued: int = 0
    questions_created: int = 0
    failed: int = 0
    deferred: int = 0  # politeness: the domain's interval had not passed yet
    errors: list[str] = field(default_factory=list)


def _hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


async def _new_urls(
    session: Any, *, source_id: uuid.UUID, urls: Sequence[str], refresh_days: int
) -> tuple[list[str], int]:
    """The URLs worth queueing: not PENDING already, not fetched in the last `refresh_days`."""
    if not urls:
        return [], 0
    rows = (
        await session.execute(
            text(
                "SELECT url_hash, status, last_fetched_at FROM crawl_urls WHERE source_id = :s AND url_hash = ANY(:h)"
            ),
            {"s": source_id, "h": [_hash(u) for u in urls]},
        )
    ).all()
    fresh_after = datetime.now(UTC) - timedelta(days=refresh_days)
    known = {
        r.url_hash
        for r in rows
        if r.status in ("PENDING", "BLOCKED_ROBOTS")
        or (r.last_fetched_at is not None and r.last_fetched_at >= fresh_after)
    }
    new = [u for u in urls if _hash(u) not in known]
    return new, len(urls) - len(new)


async def discover_and_enqueue(
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    url: str,
    requested_by: uuid.UUID,
    context: dict[str, str] | None = None,
    resolve_host: HostResolver | None = None,
    transport: Any = None,
    politeness: DomainPolitenessLimiter | None = None,
) -> DiscoverResult:
    """Fetch one listing page of a site source and queue the pages it leads to (see the module docstring)."""
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        source = await _load_crawler_source(session, tenant_id=tenant_id, source_id=source_id)
        policy = _build_policy(source)
    site = site_config(source.adapter_key)
    if site is None:
        raise CrawlerValidationError(
            "NO_SITE_ADAPTER", f"source {source_id} has no site adapter ({source.adapter_key})"
        )

    page = await fetch_permitted_page(
        policy, url, resolve_host=resolve_host, transport=transport, politeness=politeness
    )
    links = []
    if page.status == 200:
        links = discover_links(site, page.body.decode("utf-8", errors="replace"), url, context)[:MAX_LINKS_PER_LISTING]

    host = (url.split("/")[2] if "//" in url else "").lower()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        outcome = await record_crawl_fetch_and_evaluate_drift(
            session,
            tenant_id=tenant_id,
            source_id=source_id,
            url=url,
            http_status=page.status,
            resolved_ip=page.resolved_ip,
            parse_yield_count=len(links),
            sha256=hashlib.sha256(page.body).hexdigest(),
            etag=page.etag,
            last_modified_header=page.last_modified,
            dns_resolver=lambda _h: [page.resolved_ip],
            robots_by_host={host: RobotsPolicy.not_found()},
        )
        new, known = await _new_urls(
            session, source_id=source_id, urls=[link.url for link in links], refresh_days=site.refresh_days
        )
        queued: list[str] = []
        if new:
            job = await enqueue_crawl_job(
                session, tenant_id=tenant_id, source_id=source_id, urls=new, requested_by=requested_by,
                dns_resolver=lambda _h: [page.resolved_ip],
            )  # fmt: skip
            queued = [u.url for u in job.enqueued_urls]
    return DiscoverResult(
        source_id=source_id,
        url=url,
        http_status=page.status,
        found=len(links),
        queued=tuple(queued),
        already_known=known,
        fetch_id=outcome.fetch_id,
        drift_detected=outcome.drift_status.is_drifted,
    )


async def _pending(session: Any, *, limit: int) -> list[Any]:
    return list(
        (
            await session.execute(
                text(
                    "SELECT u.source_id, u.url, s.adapter_key, s.config_json->>'crawl_owner_user_id' AS owner "
                    "FROM crawl_urls u "
                    "JOIN sources s ON s.id = u.source_id AND s.tenant_id = u.tenant_id "
                    "WHERE u.status = 'PENDING' AND s.source_type = 'WEB_CRAWLER' AND s.policy_status = 'ACTIVE' "
                    "ORDER BY u.id LIMIT :n"  # uuid v7: oldest first
                ),
                {"n": limit},
            )
        ).all()
    )


async def process_crawl_queue_once(
    tenant_id: uuid.UUID,
    solver: AiSolver,
    *,
    requested_by: uuid.UUID | None = None,
    limit: int = DEFAULT_PASS_LIMIT,
    resolve_host: HostResolver | None = None,
    transport: Any = None,
    politeness: DomainPolitenessLimiter | None = None,
) -> CrawlPassStats:
    """Fetch up to `limit` PENDING URLs of the tenant's ACTIVE site sources: listings queue their links, details
    import their questions. A URL deferred by the politeness interval stays PENDING for the next pass."""
    stats = CrawlPassStats()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        pending = await _pending(session, limit=limit)
    deferred_hosts: set[str] = set()
    for row in pending:
        site = site_config(row.adapter_key)
        host = row.url.split("/")[2].lower() if "//" in row.url else ""
        if site is None or host in deferred_hosts:
            continue
        rule = site.rule_for(row.url)
        owner = requested_by or (uuid.UUID(row.owner) if row.owner else None)
        if owner is None:  # nobody started this source's crawl: nobody to record as its author
            stats.errors.append(f"{row.url}: NO_CRAWL_OWNER")
            continue
        try:
            if rule is not None and rule.kind == "listing":
                found = await discover_and_enqueue(
                    tenant_id=tenant_id, source_id=row.source_id, url=row.url, requested_by=owner,
                    resolve_host=resolve_host, transport=transport, politeness=politeness,
                )  # fmt: skip
                stats.listings += 1
                stats.queued += len(found.queued)
            else:
                imported = await fetch_and_import(
                    tenant_id=tenant_id, source_id=row.source_id, url=row.url, created_by=owner, solver=solver,
                    resolve_host=resolve_host, transport=transport, politeness=politeness,
                )  # fmt: skip
                stats.details += 1
                stats.questions_created += len(imported.created_question_ids)
        except CrawlerPolicyBlockedError as exc:
            if exc.code == "POLITENESS_RATE_LIMITED":
                deferred_hosts.add(host)
                stats.deferred += 1
                continue
            await _mark(tenant_id, row.source_id, row.url, "BLOCKED_ROBOTS" if "ROBOTS" in exc.code else "FAILED")
            stats.failed += 1
            stats.errors.append(f"{row.url}: {exc.code}")
        except (CrawlFetchError, CrawlerValidationError, ValueError) as exc:
            await _mark(tenant_id, row.source_id, row.url, "FAILED")
            stats.failed += 1
            stats.errors.append(f"{row.url}: {type(exc).__name__}: {exc}"[:300])
    return stats


async def _mark(tenant_id: uuid.UUID, source_id: uuid.UUID, url: str, status: str) -> None:
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        await _upsert_crawl_url(
            session, tenant_id=tenant_id, source_id=source_id, url=url, status_val=status,
            last_fetched_at=datetime.now(UTC),
        )  # fmt: skip


async def start_site_crawl(
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    requested_by: uuid.UUID,
    seed_urls: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Queue the seeds of the source's site (or `seed_urls`) and record who started the crawl; the worker does the rest.

    Only the source's own seeds are offered by default (``configs/sites/<site_id>.yaml``); every URL is validated by
    `enqueue_crawl_job` against the source's allowlist. Returns the queued URLs."""
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        source = await _load_crawler_source(session, tenant_id=tenant_id, source_id=source_id)
        site = site_config(source.adapter_key)
        if site is None:
            raise CrawlerValidationError("NO_SITE_ADAPTER", f"source {source_id} has no site adapter")
        urls = list(seed_urls) if seed_urls else [seed.url for seed in site.seeds]
        new, _known = await _new_urls(session, source_id=source_id, urls=urls, refresh_days=site.refresh_days)
        await session.execute(
            text(
                "UPDATE sources SET config_json = config_json "
                "|| jsonb_build_object('crawl_owner_user_id', CAST(:u AS text)) WHERE id = :s AND tenant_id = :t"
            ),
            {"u": str(requested_by), "s": source_id, "t": tenant_id},
        )
        if not new:
            return ()
        job = await enqueue_crawl_job(
            session, tenant_id=tenant_id, source_id=source_id, urls=new, requested_by=requested_by
        )
    return tuple(u.url for u in job.enqueued_urls)
