"""Copy each fetched paper's own questions mechanically, so an agent checks and completes them instead of retyping.

    .venv\\Scripts\\python scripts\\prefill_papers.py            # every fetched paper without a prefill yet
    .venv\\Scripts\\python scripts\\prefill_papers.py --id <drive_file_id> --force

From `authoring/papers/src/<id>/de.md` (formulas already LaTeX) it writes `authoring/papers/prefill/<id>.json` in
the transcription format: the paper part only (cut before its worked solutions), questions by PHẦN I/II/III
(`**Câu 1.**`, `Câu 1:`, or Word's numbered lists `1.  **\\[1\\]**`), the stem, options A-D / statements a-d,
the pictures of each question, the level tag ([NB]/[TH]/[VD]/[VDC]) and the key when the paper shows it (an
underlined or highlighted option, a key table, "Đáp số: …" in the worked solution). `skill`, `solution` and
`variants` are left for the agent, and every question lists in `_check` what it must confirm.

Output tokens are what a transcription costs: the agent no longer writes the paper's own text, only checks it,
tags it, explains it and writes the variants. The prefill is copied, never trusted: the agent compares each
question with de.md, and scripts/auto_import.py checks the final file against the source again.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from source_checks import SourceText, answer_table  # noqa: E402

SRC = ROOT / "authoring" / "papers" / "src"
OUT = ROOT / "authoring" / "papers" / "prefill"

PART = re.compile(r"ph[ầa]n\s+(iii|ii|i|[123])\b", re.I)
PART_CODE = {"i": "I", "1": "I", "ii": "II", "2": "II", "iii": "III", "3": "III"}
ITEM_TYPE = {"I": "SINGLE_CHOICE", "II": "CLUSTER_TRUE_FALSE", "III": "SHORT_NUMERIC"}
QUESTION_WORD = re.compile(r"^\**\s*c[âa]u\s*(\d{1,3})\s*\**\s*[.:]\s*\**", re.I)
QUESTION_LIST = re.compile(r"^(\d{1,3})\.\s+(?=\S)")
SOLUTIONS = re.compile(
    r"^[\W_]*(?:l[ờo]i\s*gi[ảa]i|h[ưu][ớo]ng\s*d[ẫa]n\s*(?:gi[ảa]i|ch[ấa]m)|đáp\s*án\s*(?:và|&|chi\s*tiết)"
    r"|b[ảa]ng\s*đáp\s*án)",
    re.I,
)
LEVEL = re.compile(r"\\?\[\s*(NB|TH|VDC|VD)\s*\\?\]", re.I)
TAG = re.compile(r"\*\*\s*\\?\[[^\]\n]{0,12}\\?\]\s*\*\*|\\\[[^\]\n]{0,12}\\\]")
IMAGE = re.compile(r"!\[[^\]]*\]\((media/[^)\s]+)\)(\{[^}]*\})?")
OPTION = re.compile(r"(?:(?<=\s)|^)(?:\*\*|==|<u>|\s)*([A-D])\s*(?:</u>|\*\*|==)*\s*[.)]\s*(?:\*\*|==|</u>)*")
STATEMENT = re.compile(r"(?:(?<=\s)|^)(?:\*\*|==|<u>)*([a-d])\s*\)\s*(?:\*\*|==|</u>)*")
SHORT_KEY = re.compile(
    r"(?:đáp\s*số|đáp\s*án|trả\s*lời|kết\s*quả)\s*(?:đúng)?\s*[:.]?\s*\**\s*\$?\s*(-?\d+(?:[.,]\d+)?)", re.I
)
OWN_MARK = re.compile(r"(?:<u>|==)\s*(?:\*\*)?\s*(?:<u>)?\s*([A-D])\s*(?:</u>)?\s*[.)]")
TF_WORD = re.compile(r"\b([a-d])\)\s*(?:\*\*)?\s*(đúng|sai|Đ|S)\b", re.I)


def _clean(text: str) -> str:
    text = re.sub(r"</?u>|==|\*\*", "", text)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip(" \n.:;")


def _lines(md: str) -> list[str]:
    return [re.sub(r"^\s*>\s?", "", line) for line in md.splitlines()]


def split_questions(md: str) -> list[dict[str, Any]]:
    """The paper part's questions in order: part, number in part, level, block text (stem + options), pictures."""
    blocks: list[dict[str, Any]] = []
    part = ""
    current: dict[str, Any] | None = None
    seen_parts: list[str] = []
    for line in _lines(md):
        bare = line.strip()
        if blocks and SOLUTIONS.match(bare) and len(bare) < 120:
            break  # the worked solutions start: the paper part is over
        if (p := PART.search(bare)) and len(bare) < 400 and not QUESTION_WORD.match(bare):
            code = PART_CODE[p.group(1).lower()]
            if code in seen_parts and code == "I":
                break  # the paper starts again (with its key): stop
            if code not in seen_parts:
                seen_parts.append(code)
            part = code
            current = None
            continue
        start = QUESTION_WORD.match(bare) or (QUESTION_LIST.match(line) if part else None)
        if start and part:
            current = {"part": part, "n": int(start.group(1)), "text": bare[start.end() :], "figures": []}
            blocks.append(current)
            continue
        if current is not None:
            current["text"] += "\n" + line
    for b in blocks:
        b["raw"] = b["text"]
        b["figures"] = IMAGE.findall(b["text"])
        b["figures"] = [f for f, _ in b["figures"] if not f.lower().endswith((".wmf", ".emf"))]
        b["text"] = IMAGE.sub(" ", b["text"])
        level = LEVEL.search(b["text"])
        b["level"] = level.group(1).upper() if level else None
        b["text"] = TAG.sub(" ", LEVEL.sub(" ", b["text"]))
    return blocks


def _split_choices(text: str, pattern: re.Pattern[str], letters: str) -> tuple[str, list[str]] | None:
    """Stem and the four choices, when the four markers occur in order."""
    found, pos = [], 0
    for letter in letters:
        m = next((m for m in pattern.finditer(text, pos) if m.group(1) == letter), None)
        if m is None:
            return None
        found.append(m)
        pos = m.end()
    stem = text[: found[0].start()]
    opts = [text[found[i].end() : found[i + 1].start() if i + 1 < 4 else len(text)] for i in range(4)]
    return _clean(stem), [_clean(o) for o in opts]


def build(drive_id: str) -> dict[str, Any] | None:
    folder = SRC / drive_id
    md_path, info_path = folder / "de.md", folder / "info.json"
    if not md_path.exists() or not info_path.exists():
        return None
    md = md_path.read_text(encoding="utf-8")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    source = SourceText(md)
    table = answer_table(source)
    out_questions = []
    for number, b in enumerate(split_questions(md), start=1):
        item_type = ITEM_TYPE[b["part"]]
        check = []
        q: dict[str, Any] = {
            "number": number, "skill": None, "item_type": item_type, "difficulty": b["level"] or "TH",
            "stem": _clean(b["text"]), "options": [], "answer": None, "solution": None, "sympy": None,
            "figures": b["figures"], "variants": [],
        }  # fmt: skip
        if not b["level"]:
            check.append("mức độ: đề không ghi, đã để TH")
        if item_type == "SINGLE_CHOICE":
            split = _split_choices(b["text"], OPTION, "ABCD")
            if split:
                q["stem"], q["options"] = split
                # only a mark inside this question's own block, or the printed key table: a guess is worse than a blank
                marks = set(OWN_MARK.findall(b["raw"]))
                key = table.get(b["n"]) if b["part"] == "I" else None
                if len(marks) == 1:
                    q["answer"] = next(iter(marks))
                elif key:
                    q["answer"] = key
                else:
                    check.append("đáp án: không thấy trong đề, tự giải hoặc tìm trong lời giải")
            else:
                check.append("phương án: không tách được A-D, chép lại từ de.md")
        elif item_type == "CLUSTER_TRUE_FALSE":
            split = _split_choices(b["text"], STATEMENT, "abcd")
            if split:
                q["stem"], q["options"] = split
            else:
                check.append("mệnh đề: không tách được a-d, chép lại từ de.md")
            check.append("đáp án Đ/S: chưa có, lấy từ lời giải của đề")
        else:
            check.append("đáp án: chưa có, lấy từ lời giải của đề (tối đa 4 ký tự)")
        if q["figures"]:
            check.append("hình: kiểm tra đúng ảnh của câu")
        check.append("so từng chữ với de.md; gắn skill từ catalog; viết solution và variants")
        q["_check"] = check
        out_questions.append(q)
    parts = [sum(1 for q in out_questions if q["item_type"] == t) for t in ITEM_TYPE.values()]
    note = "máy chép sẵn từ de.md: KIỂM TRA từng câu trước khi dùng"
    if "MATH" in str(info.get("exam_root")) and parts != [12, 4, 6]:
        note += f"; CẢNH BÁO: tách được {parts} câu (I, II, III), cần (12, 4, 6): chép lại phần thiếu từ de.md"
    return {
        "drive_file_id": info["drive_file_id"], "drive_file_name": info["drive_file_name"],
        "exam_root": info["exam_root"], "_prefill": note,
        "questions": out_questions,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--id", action="append", help="a drive_file_id (repeatable); default: every fetched paper")
    parser.add_argument("--force", action="store_true", help="rebuild an existing prefill")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    ids = args.id or sorted(p.name for p in SRC.iterdir() if p.is_dir())
    stats = {"papers": 0, "questions": 0, "with_options": 0, "with_key": 0, "full_structure": 0}
    for drive_id in ids:
        target = OUT / f"{drive_id}.json"
        if target.exists() and not args.force:
            continue
        built = build(drive_id)
        if not built:
            continue
        target.write_text(json.dumps(built, ensure_ascii=False, indent=2), encoding="utf-8")
        qs = built["questions"]
        stats["papers"] += 1
        stats["questions"] += len(qs)
        stats["with_options"] += sum(1 for q in qs if q["options"] or q["item_type"] == "SHORT_NUMERIC")
        stats["with_key"] += sum(1 for q in qs if q["answer"] is not None)
        parts = [sum(1 for q in qs if q["item_type"] == t) for t in ITEM_TYPE.values()]
        stats["full_structure"] += parts == [12, 4, 6]
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
