"""Re-cut the study material the Drive ingest stored, one LESSON per "Dạng" on its SKILL node.

    python scripts/backfill_content_dang.py --tenant-id <uuid> --operator-user-id <uuid>          # dry run
    python scripts/backfill_content_dang.py --tenant-id <uuid> --operator-user-id <uuid> --apply  # write

What it does (`drive_sync.content_backfill.backfill_content_by_dang`): cleans the blocks (margin watermark, page
numbers, `repair_latex`), splits worked examples from their solutions (`solution_md`), and moves each "Dạng k"
section of a lesson into its own item on the lesson's `dZ` SKILL node (created when missing). Published versions are
never changed: they get a new DRAFT version for a reviewer. Only items of the Drive ingest are touched. Re-running it
writes nothing new.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
import sys
import uuid
from dataclasses import asdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Windows asyncio + asyncpg may pick IPv6 ::1 for "localhost" while Postgres binds 127.0.0.1.
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = (
    lambda h, p, f=0, t=0, pr=0, fl=0: _orig_getaddrinfo(
        "127.0.0.1" if h == "localhost" else h, p, socket.AF_INET if h == "localhost" else f, t, pr, fl
    )
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tenant-id", required=True, type=uuid.UUID, help="the tenant whose content bank is re-cut")
    p.add_argument("--operator-user-id", required=True, type=uuid.UUID, help="recorded as the author of new versions")
    p.add_argument("--apply", action="store_true", help="write (without it: a dry run that only reports)")
    p.add_argument(
        "--reextract",
        action="store_true",
        help="re-read original files from document_versions/assets when S3 is up to recover fuller detail",
    )
    p.add_argument(
        "--use-ai",
        action="store_true",
        help="with --reextract, transcribe broken-formula PDF study pages via Gemini Vision into clean KaTeX",
    )
    return p


async def run(args: argparse.Namespace) -> dict:
    from sqlalchemy import text

    from app.db import SessionLocal
    from app.modules.drive_sync.public import backfill_content_by_dang

    if args.apply:
        async with SessionLocal() as session:
            user_ok = await session.scalar(
                text("SELECT 1 FROM users WHERE id = :u LIMIT 1"),
                {"u": args.operator_user_id},
            )
            if user_ok is None:
                raise ValueError(f"operator user {args.operator_user_id} not found in users")

    report = await backfill_content_by_dang(
        args.tenant_id,
        created_by=args.operator_user_id,
        dry_run=not args.apply,
        reextract=bool(args.reextract),
        use_ai=bool(args.use_ai),
    )
    return {"applied": bool(args.apply), **asdict(report)}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    print(json.dumps(asyncio.run(run(args)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
