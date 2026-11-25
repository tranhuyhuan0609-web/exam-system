"""Clean and standardize study content across h2edu-demo and system-public (archive legacy stubs, format prose,
backfill missing `curriculum_node_id` from `taxonomy_mappings`, re-gate, and promote clean updates).

Usage:
    .venv\\Scripts\\python.exe scripts\\clean_content_library.py            # dry-run report
    .venv\\Scripts\\python.exe scripts\\clean_content_library.py --apply    # apply changes
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import re
import socket
import sys
import uuid
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _patch_windows_localhost() -> None:
    orig = socket.getaddrinfo
    socket.getaddrinfo = lambda h, p, f=0, t=0, pr=0, fl=0: orig(
        "127.0.0.1" if h == "localhost" else h,
        p,
        socket.AF_INET if h == "localhost" else f,
        t,
        pr,
        fl,
    )


DEFAULT_TENANT_ID = uuid.UUID("01a1df80-8c05-71b6-9f25-623e0d1a0148")
DEFAULT_ACTOR_ID = uuid.UUID("01a1df80-8cec-70cb-9590-b7b1ad435674")

_MATH_SPAN_RE = re.compile(r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$)")
_LITERAL_NEWLINE_RE = re.compile(r"\\n(?=[a-kA-K1-9][.)]|(?![a-z]))")
_INLINE_HEADING_RE = re.compile(r"([.!?:\n])\s*(#{2,4}\s+)")
_INLINE_DASH_AFTER_SENTENCE_RE = re.compile(r"([.!?])\s+-\s+(?=[A-ZÀ-ỸĐ0-9$*\\(])")
_INLINE_DASH_AFTER_COLON_RE = re.compile(r":\s+-\s+(?=[A-ZÀ-ỸĐ0-9$*\\(])")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_TEXT_FIELDS = ("content", "body_md", "markdown", "text", "solution_md", "solutionContent", "solution")


def _clean_prose(segment: str) -> str:
    s = _LITERAL_NEWLINE_RE.sub("\n", segment)
    s = re.sub(r"\btích Đ\s+Cartesian\b", "tích Đề-các (Cartesian)", s)
    s = _INLINE_HEADING_RE.sub(r"\1\n\n\2", s)
    s = _INLINE_DASH_AFTER_SENTENCE_RE.sub(r"\1\n- ", s)
    s = _INLINE_DASH_AFTER_COLON_RE.sub(":\n- ", s)
    return s


def clean_study_markdown(raw: str) -> str:
    """Apply math-safe Markdown/typography normalization to reader-facing study text."""
    if not raw or not raw.strip():
        return raw
    parts = _MATH_SPAN_RE.split(raw)
    rebuilt = "".join(part if _MATH_SPAN_RE.fullmatch(part) else _clean_prose(part) for part in parts)
    return _MULTI_NEWLINE_RE.sub("\n\n", rebuilt).strip()


def clean_blocks_payload(blocks_json: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Return `(cleaned_blocks, changed)` without touching provenance keys (`source`)."""
    changed = False
    out: list[dict[str, Any]] = []
    for raw_blk in blocks_json:
        blk = copy.deepcopy(raw_blk)
        payload = blk.get("payload_json")
        if isinstance(payload, dict):
            for key in _TEXT_FIELDS:
                val = payload.get(key)
                if isinstance(val, str) and val.strip():
                    cleaned = clean_study_markdown(val)
                    if cleaned != val:
                        payload[key] = cleaned
                        changed = True
            steps = payload.get("steps")
            if isinstance(steps, list):
                new_steps = []
                for step in steps:
                    if isinstance(step, str):
                        c_step = clean_study_markdown(step)
                        if c_step != step:
                            changed = True
                        new_steps.append(c_step)
                    else:
                        new_steps.append(step)
                payload["steps"] = new_steps
        out.append(blk)
    return out, changed


async def run_cleanup(*, tenant_id: uuid.UUID, actor_id: uuid.UUID, apply: bool) -> dict[str, Any]:
    from sqlalchemy import text

    from app.modules.content.public import (
        blocks_from_json,
        create_next_version,
        list_content_bank,
        set_draft_version_blocks,
    )
    from app.modules.quality.public import evaluate_and_publish_content, run_content_gate_batch
    from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
    from app.platform.tenancy import DbRole, tenant_transaction
    from app.public_promotion import run_public_promotion

    report: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run",
        "system_stubs_archived": 0,
        "system_stub_slugs": [],
        "taxonomy_to_curriculum_backfilled": {"tenant": 0, "system_public": 0},
        "items_formatted_draft": 0,
        "items_formatted_published_forked": 0,
        "gate_published_after_clean": 0,
        "promoted_created": 0,
        "promoted_updated": 0,
    }

    # 1. Withdraw legacy auto-generated statistical stub lessons (`bai-hoc-...`) from system-public SEO.
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        stub_rows = (
            await session.execute(
                text(
                    "SELECT ci.id, ci.slug FROM content_items ci "
                    "JOIN content_versions cv ON cv.id = ci.current_version_id "
                    "WHERE ci.tenant_id = :sys AND ci.publication_status = 'PUBLISHED' "
                    "AND (cv.blocks_json::text LIKE '%Ngân hàng H2Edu có%' "
                    "     OR cv.blocks_json::text LIKE '%Các khái niệm hay gặp:%')"
                ),
                {"sys": SYSTEM_PUBLIC_TENANT_ID},
            )
        ).all()
        report["system_stub_slugs"] = [slug for _, slug in stub_rows]
        if apply and stub_rows:
            ids = [row_id for row_id, _ in stub_rows]
            await session.execute(
                text(
                    "UPDATE content_items SET publication_status = 'ARCHIVED' "
                    "WHERE tenant_id = :sys AND id = ANY(:ids)"
                ),
                {"sys": SYSTEM_PUBLIC_TENANT_ID, "ids": ids},
            )
        report["system_stubs_archived"] = len(stub_rows)

        # 2. Build taxonomy_node_id -> curriculum_node_id lookup (direct or ancestor ltree parent CONCEPT).
        tm_rows = (
            await session.execute(
                text(
                    "WITH candidates AS ("
                    "  SELECT tn.id AS tax_id, "
                    "         COALESCE(tm.curriculum_node_id, tm_anc.curriculum_node_id) AS curr_id "
                    "  FROM taxonomy_nodes tn "
                    "  LEFT JOIN taxonomy_mappings tm "
                    "    ON tm.taxonomy_node_id = tn.id AND tm.tenant_id = :sys "
                    "  LEFT JOIN taxonomy_nodes anc "
                    "    ON anc.tenant_id = :sys AND anc.code_path @> tn.code_path AND anc.id <> tn.id "
                    "  LEFT JOIN taxonomy_mappings tm_anc "
                    "    ON tm_anc.taxonomy_node_id = anc.id AND tm_anc.tenant_id = :sys "
                    "  WHERE tn.tenant_id = :sys"
                    ") "
                    "SELECT DISTINCT ON (tax_id) tax_id, curr_id "
                    "FROM candidates WHERE curr_id IS NOT NULL "
                    "ORDER BY tax_id"
                ),
                {"sys": SYSTEM_PUBLIC_TENANT_ID},
            )
        ).all()
    tax_to_curr = {tax_id: curr_id for tax_id, curr_id in tm_rows}

    # Backfill missing curriculum_node_id in both tenants using `tax_to_curr`.
    for label, tid in (("tenant", tenant_id), ("system_public", SYSTEM_PUBLIC_TENANT_ID)):
        async with tenant_transaction(tid, role=DbRole.APP_RW) as session:
            missing = (
                await session.execute(
                    text(
                        "SELECT id, primary_taxonomy_node_id FROM content_items "
                        "WHERE tenant_id = :t AND publication_status IN ('DRAFT', 'PUBLISHED') "
                        "AND curriculum_node_id IS NULL AND primary_taxonomy_node_id IS NOT NULL"
                    ),
                    {"t": tid},
                )
            ).all()
            updates = [(cid, tax_to_curr[tax_id]) for cid, tax_id in missing if tax_id in tax_to_curr]
            report["taxonomy_to_curriculum_backfilled"][label] = len(updates)
            if apply and updates:
                for cid, curr_id in updates:
                    await session.execute(
                        text("UPDATE content_items SET curriculum_node_id = :curr WHERE id = :id"),
                        {"curr": curr_id, "id": cid},
                    )

    # 3. Clean block formatting across source tenant items (forking PUBLISHED or updating DRAFT cleanly).
    entries = []
    cursor: str | None = None
    from app.config import get_settings

    secret = get_settings().secret_key
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        while True:
            page = await list_content_bank(session, tenant_id=tenant_id, cursor_secret=secret, limit=200, cursor=cursor)
            entries.extend(page.items)
            if not page.has_more or page.next_cursor is None:
                break
            cursor = page.next_cursor

    forked_ids: list[uuid.UUID] = []
    for entry in entries:
        if entry.item.tenant_id != tenant_id or entry.item.publication_status not in ("DRAFT", "PUBLISHED"):
            continue
        cleaned_raw, changed = clean_blocks_payload(list(entry.version.blocks))
        if not changed:
            continue
        if entry.version.status == "DRAFT":
            report["items_formatted_draft"] += 1
            if apply:
                async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                    await set_draft_version_blocks(
                        session,
                        entry.version.id,
                        blocks_from_json(cleaned_raw),
                        title=entry.version.title,
                        summary_md=entry.version.summary_md,
                    )
        else:
            report["items_formatted_published_forked"] += 1
            forked_ids.append(entry.item.id)
            if apply:
                async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                    await create_next_version(
                        session,
                        entry.item.id,
                        created_by=actor_id,
                        title=entry.version.title,
                        summary_md=entry.version.summary_md,
                        blocks=blocks_from_json(cleaned_raw),
                    )

    if apply:
        published_forked = 0
        for cid in forked_ids:
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                out = await evaluate_and_publish_content(
                    session,
                    content_item_id=cid,
                    actor_id=actor_id,
                    dry_run=False,
                    allow_published_item=True,
                )
                if out.verdict == "PUBLISHED":
                    published_forked += 1
        gate_rep = await run_content_gate_batch(
            tenant_id,
            actor_id=actor_id,
            limit=500,
            dry_run=False,
        )
        report["gate_published_after_clean"] = published_forked + gate_rep.published

        prom_rep = await run_public_promotion(
            tenant_id,
            actor_id=actor_id,
            entities=("content",),
            dry_run=False,
        )
        report["promoted_created"] = prom_rep.content.actions.get("CREATE", 0)
        report["promoted_updated"] = prom_rep.content.actions.get("UPDATE", 0)

    return report


def main() -> int:
    _patch_windows_localhost()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tenant-id", type=uuid.UUID, default=DEFAULT_TENANT_ID)
    p.add_argument("--actor-id", type=uuid.UUID, default=DEFAULT_ACTOR_ID)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    res = asyncio.run(run_cleanup(tenant_id=args.tenant_id, actor_id=args.actor_id, apply=bool(args.apply)))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
