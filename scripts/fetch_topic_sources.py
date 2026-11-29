"""Download the topic folders of the Drive (chuyên đề, dạng bài, lý thuyết, bài tập: MATH_10 … LIT_12) as text,
so authoring agents read every question and document of the Drive without a browser. No AI is called.

    .venv\\Scripts\\python scripts\\fetch_topic_sources.py --root MATH_12 --limit 20
    .venv\\Scripts\\python scripts\\fetch_topic_sources.py --all --limit 150     # what the nightly run does
    .venv\\Scripts\\python scripts\\fetch_topic_sources.py --status

Each Drive folder is planned the way the harvest plans it (`plan_ingest_units`): one unit per document with its
role (THEORY / QUESTIONS / HYBRID), the SGK chapter or lesson and the dạng the folder names give, and its solution
file when there is one. A document the harvest already stored completely is left out. Each unit becomes
`authoring/topics/src/<ROOT>/<drive_file_id>/`: de.md (formulas as LaTeX), media/, info.json (role, lesson, dạng,
folder) and loigiai.md when the Drive has the matching solution file. `authoring/topics/todo_<ROOT>.md` lists them.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_paper_sources as fps  # noqa: E402

TOPICS = ROOT / "authoring" / "topics"
SRC = TOPICS / "src"
SYSTEM_TENANT = uuid.UUID("00000000-0000-0000-0000-000000000000")
ROLE_LABEL = {"THEORY": "lý thuyết", "QUESTIONS": "bài tập", "HYBRID": "lý thuyết + bài tập"}


async def plan(root: str) -> list[dict[str, str]]:
    """The documents of one topic folder still to fetch, with what the folder tells about them."""
    from app.modules.drive_sync.internal.public_drive import PublicDriveClient
    from app.modules.drive_sync.internal.thpt_ingest import _load_drive_completion_state
    from app.modules.drive_sync.internal.thpt_manifest import THPT_PRIORITY_ROOTS, THPT_TOPIC_ROOTS, plan_ingest_units

    spec = {**THPT_PRIORITY_ROOTS, **THPT_TOPIC_ROOTS}[root]
    entries = await PublicDriveClient().list_folder(
        spec.folder_id, folder_path=f"/{spec.key}", recursive=True, max_depth=8, limit=20000
    )
    units, _ = plan_ingest_units(spec, entries)
    complete, _, _ = await _load_drive_completion_state(SYSTEM_TENANT)
    out = []
    for u in units:
        t = u.target
        if t.doc_role in ("SKIP", "ANSWER_KEY") or u.primary.id in complete:
            continue
        out.append(
            {
                "id": u.primary.id,
                "name": u.primary.name,
                "exam_root": root,
                "dest": str(SRC / root),
                "meta_role": t.doc_role,
                "meta_lesson": f"{t.curriculum_version_code}:{t.curriculum_node_code or ''}",
                "meta_skill": t.skill_code_path or "",
                "meta_folder": u.primary.folder_path,
                "meta_solution_id": u.solution_companion.id if u.solution_companion else "",
                "meta_solution_name": u.solution_companion.name if u.solution_companion else "",
            }
        )
    return _one_copy_each(out)


def _one_copy_each(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """The same document is often on the Drive twice: a teacher copy with solutions (_GV) and a student copy
    (_HS), in Word and in PDF, under two collections. Keep one per lesson and title: GV over HS, Word over PDF."""
    import re

    from authoring_import import _fold

    def key(e: dict[str, str]) -> str:
        stem = re.sub(r"\.(docx?|pdf)$", "", e["name"], flags=re.I)
        stem = re.sub(r"[_\s-]*(gv|hs|da|hdg|đề|de)\s*$", "", stem, flags=re.I)
        return e["meta_lesson"] + "|" + re.sub(r"[^a-z0-9]+", "", _fold(stem))

    def rank(e: dict[str, str]) -> tuple[int, int]:
        name = e["name"].lower()
        teacher = 0 if re.search(r"[_\s-]gv\b|giáo viên", name) else 1
        word = 0 if name.endswith((".docx", ".doc")) else 1
        return teacher, word

    best: dict[str, dict[str, str]] = {}
    for e in entries:
        k = key(e)
        if k not in best or rank(e) < rank(best[k]):
            best[k] = e
    return [e for e in entries if best.get(key(e)) is e]


def write_todo(root: str, entries: list[dict[str, str]]) -> None:
    TOPICS.mkdir(parents=True, exist_ok=True)
    lines = [f"# Tài liệu chuyên đề trên Drive – {root} ({len(entries)} tài liệu)", ""]
    for e in entries:
        fetched = "✓ đã tải" if (SRC / root / e["id"] / "de.md").exists() else "chưa tải"
        lines.append(f"- **{e['name']}** ({ROLE_LABEL.get(e['meta_role'], e['meta_role'])}, {fetched})")
        lines.append(f"  - src: `authoring/topics/src/{root}/{e['id']}/` · bài: `{e['meta_lesson']}`")
        lines.append(f"  - thư mục Drive: `{e['meta_folder']}`")
    (TOPICS / f"todo_{root}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def fetch_one(e: dict[str, str]) -> str:
    note = await fps.fetch(e)
    if e.get("meta_solution_id"):
        sol = {"id": e["meta_solution_id"], "name": e["meta_solution_name"], "exam_root": e["exam_root"],
               "dest": str(SRC / e["exam_root"] / e["id"] / "loigiai")}  # fmt: skip
        try:
            await fps.fetch(sol)
            note += "; có lời giải: loigiai/<id>/de.md"
        except Exception as exc:  # the document is still useful without its solution file
            note += f"; lời giải không tải được ({exc})"
    return note


async def run(roots: list[str], limit: int) -> int:
    left = limit
    for root in roots:
        if left <= 0:
            break
        try:
            entries = await plan(root)
        except Exception as exc:  # one folder that will not list must not stop the others
            fps_log(f"  {root}: listing failed ({exc})")
            continue
        write_todo(root, entries)
        todo = [e for e in entries if not (SRC / root / e["id"] / "de.md").exists()][:left]
        done = 0
        for e in todo:
            try:
                note = await fetch_one(e)
                done += 1
                print(f"  ✓ {root} {e['name']}\n      {note}")
            except Exception as exc:
                print(f"  ✗ {root} {e['name']}: {exc}")
        left -= len(todo)
        write_todo(root, entries)
        fps_log(f"  {root}: fetched {done}/{len(todo)} ({len(entries)} documents in the folder)")
    return limit - left


def fps_log(line: str) -> None:
    from nightly_fetch_papers import log

    log(line)


def status() -> None:
    from app.modules.drive_sync.internal.thpt_manifest import ALL_DRIVE_ROOTS

    for root in [r for r in ALL_DRIVE_ROOTS if not r.startswith("EXAM")]:
        todo = TOPICS / f"todo_{root}.md"
        if not todo.exists():
            print(f"  {root:9} chưa liệt kê")
            continue
        text = todo.read_text(encoding="utf-8")
        print(f"  {root:9} đã tải {text.count('✓ đã tải')}/{text.count('- **')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", action="append", help="e.g. MATH_12 (repeatable)")
    parser.add_argument("--all", action="store_true", help="every topic folder, Toán and Lí first")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if args.status:
        status()
        return 0
    from app.modules.drive_sync.internal.thpt_manifest import ALL_DRIVE_ROOTS

    roots = args.root or ([r for r in ALL_DRIVE_ROOTS if not r.startswith("EXAM")] if args.all else [])
    if not roots:
        parser.error("give --root or --all")
    done = asyncio.run(run(roots, args.limit))
    print(f"Xong: {done} tài liệu. Xem authoring/topics/todo_<ROOT>.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
