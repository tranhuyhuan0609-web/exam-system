"""Regression check of the V11.3 PDF reader on a corpus of real exam papers (it replaces the old `tests/golden/`).

The corpus is a folder of `.pdf` (and `.docx`, converted with LibreOffice when it is installed) files. It holds teacher
names and phone numbers, so it stays out of Git: `tests/golden/files/` is git-ignored and the default; pass `--corpus`
(or set `GOLDEN_DIR`) for another place. The reader is what the import pipeline runs: `_normalize_line_text` on every
text line (TCVN3 / VNI font repair, PUA symbols, spacing) and `extract_pdf_exam_structure` (the questions).

    python scripts/pdf_reader_regression.py snapshot   # write <corpus>/_reader_baseline/<file>.json
    python scripts/pdf_reader_regression.py compare    # read again, compare with the baseline, exit 1 on a diff
    python scripts/pdf_reader_regression.py tcvn3      # the TCVN3 branch on vs off: lines and questions changed

Take a snapshot before changing the reader and `compare` after: every line that moved and every question that changed is
listed. Add papers typed in a TCVN3 font to the corpus and run `tcvn3`: the lines it changes are the repaired ones
(a paper in Unicode must show 0 changed lines). Exit codes: 0 same / 1 different / 2 nothing to read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from app.infrastructure.pdf_engine import PDFEngineAdapter  # noqa: E402
from app.modules.parsers.internal import pdf_extractor  # noqa: E402

BASELINE_DIR = "_reader_baseline"
SAMPLE_LIMIT = 8


def default_corpus() -> Path:
    return Path(os.environ.get("GOLDEN_DIR") or REPO / "tests" / "golden" / "files")


def corpus_files(corpus: Path) -> list[Path]:
    return sorted(p for p in corpus.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".docx"))


def as_pdf(path: Path) -> bytes | None:
    """The PDF bytes of a corpus file; a Word file is converted with LibreOffice (None when it cannot be)."""
    data = path.read_bytes()
    if path.suffix.lower() == ".pdf":
        return data
    from app.modules.parsers.internal.document_converter import convert_office_bytes_to_pdf

    return convert_office_bytes_to_pdf(data, filename=path.name)


def read_lines(data: bytes) -> list[str]:
    with PDFEngineAdapter.open(data) as pdf:
        return [pdf_extractor._normalize_line_text(ln.text) for i in range(pdf.page_count) for ln in pdf.lines(i)]


def read_questions(data: bytes) -> list[dict[str, Any]]:
    artifact = pdf_extractor.extract_pdf_exam_structure(data)
    return [
        {
            "section": section.section_code,
            "no": q.question_no,
            "label": q.original_question_label,
            "page": q.page_number,
            "type": q.item_type,
            "points": q.points,
            "stem": q.stem_md,
            "options": list(q.options_md),
            "answer": q.paired_answer,
        }
        for section in artifact.sections
        for q in section.questions
    ]


def read_document(data: bytes) -> dict[str, Any]:
    lines, questions = read_lines(data), read_questions(data)
    return {"sha256": hashlib.sha256(data).hexdigest(), "lines": lines, "questions": questions}


def compare_documents(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Human-readable differences between two `read_document` results (empty: identical)."""
    out: list[str] = []
    if old["sha256"] != new["sha256"]:
        out.append("the file itself changed since the baseline (sha256): the comparison is not like for like")
    a, b = old["lines"], new["lines"]
    if len(a) != len(b):
        out.append(f"line count {len(a)} -> {len(b)}")
    moved = [(x, y) for x, y in zip(a, b, strict=False) if x != y]
    if moved:
        out.append(f"{len(moved)} line(s) read differently, e.g.:")
        out += [f"    {x[:70]!r} -> {y[:70]!r}" for x, y in moved[:SAMPLE_LIMIT]]
    qa, qb = old["questions"], new["questions"]
    if len(qa) != len(qb):
        out.append(f"question count {len(qa)} -> {len(qb)}")
    for x, y in list(zip(qa, qb, strict=False)):
        fields = [k for k in x if x[k] != y.get(k)]
        if fields:
            out.append(f"  question {x['label'] or x['no']}: {', '.join(fields)} changed")
            if len(out) > 4 * SAMPLE_LIMIT:
                out.append("  ...")
                break
    return out


def tcvn3_ab(data: bytes) -> tuple[int, int, int, int]:
    """(lines, lines the TCVN3 branch changes, questions, questions it changes): the branch on vs off."""
    real = pdf_extractor.looks_like_tcvn3
    try:
        with PDFEngineAdapter.open(data) as pdf:
            raw = [ln.text for i in range(pdf.page_count) for ln in pdf.lines(i)]
        pdf_extractor.looks_like_tcvn3 = lambda _line: False
        off_lines = [pdf_extractor._normalize_line_text(x) for x in raw]
        off_q = read_questions(data)
        pdf_extractor.looks_like_tcvn3 = real
        on_lines = [pdf_extractor._normalize_line_text(x) for x in raw]
        on_q = read_questions(data)
    finally:
        pdf_extractor.looks_like_tcvn3 = real
    changed_lines = sum(1 for x, y in zip(off_lines, on_lines, strict=True) if x != y)
    changed_q = sum(1 for x, y in zip(off_q, on_q, strict=False) if x != y) + abs(len(off_q) - len(on_q))
    return len(raw), changed_lines, len(on_q), changed_q


def _each(corpus: Path) -> Iterator[tuple[Path, bytes | None]]:
    for path in corpus_files(corpus):
        yield path, as_pdf(path)


def _run(corpus: Path, per_file: Callable[[Path, bytes], int]) -> int:
    if not corpus.is_dir():
        print(f"no corpus at {corpus} (use --corpus or GOLDEN_DIR)", file=sys.stderr)
        return 2
    worst, read = 0, 0
    for path, data in _each(corpus):
        if data is None:
            print(f"{path.name}: skipped (cannot be converted to PDF here)")
            continue
        read += 1
        worst = max(worst, per_file(path, data))
    if read == 0:
        print(f"no .pdf / .docx file in {corpus}", file=sys.stderr)
        return 2
    return worst


def cmd_snapshot(corpus: Path, baseline: Path) -> int:
    baseline.mkdir(parents=True, exist_ok=True)

    def one(path: Path, data: bytes) -> int:
        doc = read_document(data)
        (baseline / f"{path.name}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{path.name}: {len(doc['lines'])} lines, {len(doc['questions'])} questions")
        return 0

    return _run(corpus, one)


def cmd_compare(corpus: Path, baseline: Path) -> int:
    def one(path: Path, data: bytes) -> int:
        stored = baseline / f"{path.name}.json"
        if not stored.exists():
            print(f"{path.name}: no baseline (run `snapshot` first)")
            return 1
        diffs = compare_documents(json.loads(stored.read_text(encoding="utf-8")), read_document(data))
        print(f"{path.name}: {'same' if not diffs else 'DIFFERENT'}")
        for line in diffs:
            print(f"  {line}")
        return 1 if diffs else 0

    return _run(corpus, one)


def cmd_tcvn3(corpus: Path) -> int:
    totals = [0, 0, 0, 0]

    def one(path: Path, data: bytes) -> int:
        row = tcvn3_ab(data)
        totals[:] = [t + r for t, r in zip(totals, row, strict=True)]
        print(f"{path.name}: lines {row[0]}, changed by TCVN3 {row[1]}; questions {row[2]}, changed {row[3]}")
        return 0

    code = _run(corpus, one)
    print(f"TOTAL lines {totals[0]}, changed {totals[1]}; questions {totals[2]}, changed {totals[3]}")
    return code


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("snapshot", "compare", "tcvn3"))
    parser.add_argument(
        "--corpus", type=Path, default=default_corpus(), help="folder of exam papers (default: GOLDEN_DIR)"
    )
    parser.add_argument("--baseline", type=Path, help=f"snapshot folder (default: <corpus>/{BASELINE_DIR})")
    args = parser.parse_args(argv)
    baseline = args.baseline or args.corpus / BASELINE_DIR
    if args.command == "snapshot":
        return cmd_snapshot(args.corpus, baseline)
    if args.command == "compare":
        return cmd_compare(args.corpus, baseline)
    return cmd_tcvn3(args.corpus)


if __name__ == "__main__":
    raise SystemExit(main())
