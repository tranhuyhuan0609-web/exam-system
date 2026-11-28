"""Download the next school papers from the Drive and turn them into text, so an authoring agent reads a small
Markdown file instead of opening the Drive in a browser (page screenshots cost far more of the model's quota).

    .venv\\Scripts\\python scripts\\fetch_paper_sources.py --exam-root EXAM25_MATH --limit 10
    .venv\\Scripts\\python scripts\\fetch_paper_sources.py --id 1oUGvN5xz-0t4GUe6JeB8dy1ze3Z6aF8G

For each paper of `authoring/papers/todo_<root>.md` (top down, skipping those already transcribed in
`authoring/papers/out*/` or already fetched) it writes `authoring/papers/src/<drive_file_id>/`:

* `de.md`: the paper as Markdown. Word equations become `$...$` LaTeX, tables become `| a | b |` rows and every
  picture is a link to `media/…` (figures, and old MathType equations, which Word keeps as pictures);
* `media/`: those pictures, the only things the agent needs to look at;
* `info.json`: drive_file_id, drive_file_name and exam_root to copy into the transcription, and what to check;
* the original file. A PDF also gets `pages/page-N.png` (its formulas are not text) and `de.md` from its text layer.

Nothing is committed (`authoring/papers/src/` is ignored).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PAPERS = ROOT / "authoring" / "papers"
SRC = PAPERS / "src"
_ENTRY = re.compile(
    r"drive_file_name:\s*`(?P<name>[^`]+)`\s*\n\s*-\s*drive_file_id:\s*`(?P<id>[A-Za-z0-9_-]{20,60})`", re.M
)
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)(\{[^}]*\})?")


def todo_entries(exam_root: str) -> list[dict[str, str]]:
    path = PAPERS / f"todo_{exam_root}.md"
    if not path.exists():
        raise SystemExit(
            f"Chưa có {path.name}. Tạo bằng: .venv\\Scripts\\python scripts\\authoring_import.py papers --todo "
            f"--exam-root {exam_root}"
        )
    text = path.read_text(encoding="utf-8")
    return [{"id": m["id"], "name": m["name"], "exam_root": exam_root} for m in _ENTRY.finditer(text)]


def already_done(drive_id: str) -> bool:
    transcribed = any((d / f"{drive_id}.json").exists() for d in PAPERS.glob("out*") if d.is_dir())
    return transcribed or (SRC / drive_id / "de.md").exists()


_SPAN = re.compile(r"\[([^\[\]]*)\]\{\.(underline|mark)\}")
_EQUATION_PICTURE = re.compile(r"!\[[^\]]*\]\((media/[^)\s]+\.(?:wmf|emf))[^)]*\)(\{[^}]*\})?", re.I)


def _soffice() -> str | None:
    found = shutil.which("soffice")
    default = Path("C:/Program Files/LibreOffice/program/soffice.exe")
    return found or (str(default) if default.exists() else None)


def _marks(md: str) -> str:
    """pandoc's `[D.]{.underline}` / `[D.]{.mark}` (how papers flag the key) as <u>…</u> / ==…==."""
    while True:
        new = _SPAN.sub(lambda m: f"<u>{m[1]}</u>" if m[2] == "underline" else f"=={m[1]}==", md)
        if new == md:
            return md
        md = new


def render_pages(raw: bytes, ext: str, folder: Path, dpi: int = 130) -> int:
    """The paper as page images (LibreOffice draws MathType pictures exactly as printed)."""
    import pymupdf

    pages = folder / "pages"
    pages.mkdir(exist_ok=True)
    if ext == ".pdf":
        pdf = raw
    else:
        soffice = _soffice()
        if soffice is None:
            return 0
        with tempfile.TemporaryDirectory(prefix="paper-pdf-") as tmp:
            src = Path(tmp) / f"paper{ext}"
            src.write_bytes(raw)
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(src)],
                check=True, capture_output=True, timeout=180,
            )  # fmt: skip
            pdf = (Path(tmp) / "paper.pdf").read_bytes()
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    for i, page in enumerate(doc, start=1):
        page.get_pixmap(dpi=dpi).save(str(pages / f"page-{i}.png"))
    return doc.page_count


def docx_markdown(raw: bytes, folder: Path) -> tuple[str, int, int, int]:
    """pandoc: Word equations as LaTeX, tables as pipe rows, figures extracted to media/. MathType equations are
    decoded from the file itself (`parsers.replace_mathtype_objects`); one that is not decoded, and any equation left
    as a picture, becomes a ⟦CT⟧ marker to read off the page images. Returns (md, figures, decoded, unreadable)."""
    import pypandoc

    from app.modules.parsers.public import replace_mathtype_objects

    marked, formulas = replace_mathtype_objects(raw)
    with tempfile.TemporaryDirectory(prefix="paper-") as tmp:
        src = Path(tmp) / "paper.docx"
        src.write_bytes(marked)
        md = pypandoc.convert_file(
            str(src),
            to="markdown-simple_tables-multiline_tables-grid_tables-raw_html",
            extra_args=["--wrap=none", f"--extract-media={folder}"],
        )
    # pandoc writes absolute paths; the agent reads links relative to the folder
    md = re.sub(r"\]\([^)\s]*?[\\/]media[\\/]", "](media/", md)
    for marker, latex in formulas.items():
        md = md.replace(marker, f"${latex}$" if latex else "⟦CT⟧")
    pictures = len(_EQUATION_PICTURE.findall(md))
    md = _EQUATION_PICTURE.sub("⟦CT⟧", md)
    for pic in (folder / "media").glob("*") if (folder / "media").exists() else []:
        if pic.suffix.lower() in (".wmf", ".emf"):
            pic.unlink()  # nothing to read in them: the page images show the same formulas
    decoded = sum(1 for v in formulas.values() if v)
    unreadable = len(formulas) - decoded + pictures
    return _marks(md), len(_IMAGE.findall(md)), decoded, unreadable


def pdf_markdown(raw: bytes) -> str:
    import pymupdf
    import pymupdf4llm

    return pymupdf4llm.to_markdown(pymupdf.open(stream=raw, filetype="pdf"))


async def fetch(entry: dict[str, str]) -> str:
    from app.modules.drive_sync.internal.public_drive import PublicDriveClient

    folder = Path(entry.get("dest") or SRC) / entry["id"]
    folder.mkdir(parents=True, exist_ok=True)
    kept = next(iter(folder.glob("original.*")), None) if entry.get("reconvert") else None
    raw = kept.read_bytes() if kept else await PublicDriveClient().download(entry["id"])
    name = entry["name"]
    ext = kept.suffix.lower() if kept else Path(name).suffix.lower() or (".pdf" if raw[:4] == b"%PDF" else ".docx")
    if kept:
        for old in ("pages", "media"):
            shutil.rmtree(folder / old, ignore_errors=True)
    else:
        (folder / f"original{ext}").write_bytes(raw)

    notes: list[str] = []
    if ext == ".docx":
        md, figures, decoded, unreadable = await asyncio.to_thread(docx_markdown, raw, folder)
        if figures:
            notes.append(f"{figures} hình vẽ/bảng ảnh trong media/ (link ngay trong de.md)")
        if decoded:
            notes.append(f"{decoded} công thức MathType đã chuyển sẵn thành LaTeX trong de.md")
        if unreadable:
            pages = await asyncio.to_thread(render_pages, raw, ext, folder)
            notes.append(
                f"{unreadable} công thức chưa đọc được (⟦CT⟧): xem đúng chỗ đó trên pages/page-1..{pages}.png"
                if pages
                else f"{unreadable} công thức chưa đọc được (⟦CT⟧) và máy chưa có LibreOffice để vẽ trang: mở file gốc"
            )
        else:
            notes.append("mọi công thức đã là LaTeX trong de.md: không cần mở ảnh trang")
    elif ext == ".pdf":
        md = await asyncio.to_thread(pdf_markdown, raw)
        pages = await asyncio.to_thread(render_pages, raw, ext, folder)
        notes.append(f"PDF {pages} trang: chữ lấy từ de.md, công thức đối chiếu pages/page-N.png")
    else:
        md = ""
        notes.append(f"định dạng {ext} chưa đọc được: mở file gốc")
    notes.append("đáp án đúng thường được gạch chân <u>…</u> hoặc tô ==…== trong de.md")

    header = (
        f"<!-- drive_file_id: {entry['id']} | drive_file_name: {name} | exam_root: {entry['exam_root']} -->\n"
        f"<!-- {'; '.join(notes)} -->\n\n"
    )
    (folder / "de.md").write_text(header + md, encoding="utf-8")
    info: dict[str, Any] = {
        "drive_file_id": entry["id"],
        "drive_file_name": name,
        "exam_root": entry["exam_root"],
        "notes": notes,
        **{k: v for k, v in entry.items() if k.startswith("meta_")},  # what the caller knows (topic, lesson, role)
    }
    (folder / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return "; ".join(notes)


async def run(entries: list[dict[str, str]]) -> int:
    done = 0
    for e in entries:
        try:
            note = await fetch(e)
            done += 1
            print(f"  ✓ {e['id']}  {e['name']}\n      {note}")
        except Exception as exc:  # one bad file must not stop the batch
            print(f"  ✗ {e['id']}  {e['name']}: {exc}")
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exam-root", help="e.g. EXAM25_MATH: take papers from authoring/papers/todo_<root>.md")
    parser.add_argument("--limit", type=int, default=5, help="papers to fetch (default 5)")
    parser.add_argument("--id", action="append", help="a Drive file id to fetch (repeatable)")
    parser.add_argument("--name", default="", help="with one --id: its drive_file_name")
    parser.add_argument("--root", default="EXAM25_MATH", help="with --id: its exam_root")
    parser.add_argument(
        "--reconvert", action="store_true", help="rebuild de.md of every fetched paper from its kept original"
    )
    args = parser.parse_args(argv)

    if args.reconvert:
        entries = []
        for info in sorted(SRC.glob("*/info.json")):
            meta = json.loads(info.read_text(encoding="utf-8"))
            entries.append({"id": meta["drive_file_id"], "name": meta["drive_file_name"],
                            "exam_root": meta["exam_root"], "reconvert": "1"})  # fmt: skip
    elif args.id:
        known = {e["id"]: e for f in PAPERS.glob("todo_*.md") for e in todo_entries(f.stem.removeprefix("todo_"))}
        entries = [known.get(i) or {"id": i, "name": args.name or f"{i}.docx", "exam_root": args.root} for i in args.id]
    elif args.exam_root:
        entries = [e for e in todo_entries(args.exam_root) if not already_done(e["id"])][: args.limit]
    else:
        parser.error("give --exam-root or --id")
    if not entries:
        print("Không còn đề nào cần tải.")
        return 0
    print(f"Tải {len(entries)} đề vào {SRC}")
    done = asyncio.run(run(entries))
    print(f"Xong {done}/{len(entries)} đề. Agent đọc authoring/papers/src/<drive_file_id>/de.md")
    return 0 if done == len(entries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
