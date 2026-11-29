"""Nightly: download the next school papers of every exam bank as text, a few dozen a night, so the authoring
agents always have papers to read without a browser. No AI is called: Drive downloads, pandoc and LibreOffice only.

    .venv\\Scripts\\python scripts\\nightly_fetch_papers.py               # up to 60 papers tonight
    .venv\\Scripts\\python scripts\\nightly_fetch_papers.py --budget 200  # a bigger catch-up run
    .venv\\Scripts\\python scripts\\nightly_fetch_papers.py --status      # how far each bank is

Then it fetches topic documents (chuyên đề, dạng, lý thuyết: scripts/fetch_topic_sources.py) with --topic-budget.
Each run refreshes the todo list of every bank (`authoring_import.py papers --todo`: one entry per paper, papers
already in the bank or transcribed left out), then fetches from the banks in the order below until the budget is
spent. A paper already fetched is skipped, so a run that stops halfway loses nothing. Log: logs/fetch_papers.log.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_paper_sources as fps  # noqa: E402

# newest and most asked-for first; banks without school papers simply have empty todo lists
ORDER = (
    "EXAM26_MATH", "EXAM25_MATH", "EXAM25_PHYS", "EXAM25_CHEM", "EXAM25_BIO", "EXAM26_ENG", "EXAM25_ENG",
    "EXAM26_HIST", "EXAM25_HIST", "EXAM26_CIVIC", "EXAM25_CIVIC", "EXAM25_INFO",
)  # fmt: skip
LOG = ROOT / "logs" / "fetch_papers.log"


def log(line: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(line)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp} {line}\n")


def refresh_todo(root: str) -> int:
    """Rebuild todo_<root>.md; the number of papers still to do (-1 when the listing failed)."""
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "authoring_import.py"), "papers", "--todo", "--exam-root", root,
         "--limit", "5000"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
    )  # fmt: skip
    found = re.search(r": (\d+) papers to do", run.stdout)
    return int(found.group(1)) if found else -1


def status() -> None:
    for root in ORDER:
        path = fps.PAPERS / f"todo_{root}.md"
        if not path.exists():
            print(f"  {root:13} chưa có danh sách")
            continue
        entries = fps.todo_entries(root)
        fetched = sum(1 for e in entries if (fps.SRC / e["id"] / "de.md").exists())
        print(f"  {root:13} đã tải {fetched}/{len(entries)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--budget", type=int, default=60, help="papers to fetch this run (default 60)")
    parser.add_argument(
        "--topic-budget", type=int, default=1000, help="topic documents after the papers (default 1000)"
    )
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if args.status:
        status()
        import fetch_topic_sources

        print("Tài liệu chuyên đề:")
        fetch_topic_sources.status()
        return 0

    left = args.budget
    log(f"start: budget {left}")
    for root in ORDER:
        if left <= 0:
            break
        todo = refresh_todo(root)
        if todo <= 0:
            log(f"  {root}: {'listing failed' if todo < 0 else 'nothing to do'}")
            continue
        entries = [e for e in fps.todo_entries(root) if not fps.already_done(e["id"])][:left]
        if not entries:
            log(f"  {root}: all {todo} papers already fetched")
            continue
        done = asyncio.run(fps.run(entries))
        left -= len(entries)
        log(f"  {root}: fetched {done}/{len(entries)} ({todo} papers on the list)")
    log(f"end: {args.budget - left} papers attempted")
    import prefill_papers  # the fetched papers' own questions, copied for the agents to check (no AI)

    prefill_papers.main([])
    if args.topic_budget > 0:
        import fetch_topic_sources

        from app.modules.drive_sync.internal.thpt_manifest import ALL_DRIVE_ROOTS

        roots = [r for r in ALL_DRIVE_ROOTS if not r.startswith("EXAM")]
        done = asyncio.run(fetch_topic_sources.run(roots, args.topic_budget))
        log(f"end: {done} topic documents attempted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
