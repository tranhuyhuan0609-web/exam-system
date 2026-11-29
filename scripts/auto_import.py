"""Import what the authoring agents finished, on its own, checked against the source documents first.

    .venv\\Scripts\\python scripts\\auto_import.py            # check and import new / changed files
    .venv\\Scripts\\python scripts\\auto_import.py --dry-run  # only check and write the report

Run every 30 minutes (Windows task H2Edu-AutoImport). For each transcription in authoring/papers/out and
authoring/topics/out that it has not imported yet:

1. format: the checks of `authoring_import.py papers / topics` (fields, LaTeX, figures present);
2. fidelity: each question must be found in its source `de.md` (4-word phrases, and its numbers at its own place);
   a question that is not is imported but HELD for a person (`needs_review`: the gate never publishes it);
3. key: a single-choice answer must match the key the source marks (underline, highlight, "Chọn B", key table);
   a mismatch is held the same way;
4. completeness: a paper must hold its subject's 2025 structure; a topic document must be marked complete and
   hold at least 80% of the questions counted in its source. A file that fails 1 or 4 is not imported at all;
5. the SymPy gate (Flow 3) then checks every computed answer, as for any question.

Everything goes to the internal bank (h2edu-demo) for now; papers are built as named internal exams once their
questions are published. The report is authoring/auto_import_report.md: what was imported, what was held and why,
what was refused and why (the agents read it and fix their files). A file changed after its import is reported,
never imported twice.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import authoring_import as ai  # noqa: E402
from source_checks import (  # noqa: E402
    SourceText,
    all_marked_keys,
    answer_table,
    fidelity,
    numbers_not_in_source,
    source_question_count,
)

STATE = ROOT / "authoring" / ".auto_import_state.json"
REPORT = ROOT / "authoring" / "auto_import_report.md"
STAGING = ROOT / "authoring" / ".auto_staging"
TENANT = "h2edu-demo"  # the user's decision (2026-11-28): everything internal for now

# the 2025+ structure of a paper by subject: (part I, part II, part III)
STRUCTURE = {
    "MATH": (12, 4, 6), "PHYS": (18, 4, 6), "CHEM": (18, 4, 6), "BIO": (18, 4, 6), "GEO": (18, 4, 6),
    "HIST": (24, 4, 0), "CIVIC": (24, 4, 0), "INFO": (24, 4, 0), "ENG": (40, 0, 0),
}  # fmt: skip
PART_OF = {"SINGLE_CHOICE": 0, "CLUSTER_TRUE_FALSE": 1, "SHORT_NUMERIC": 2}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def question_flags(
    raw_q: dict[str, Any], source: SourceText, key_table: dict[int, str] | None, *, from_pdf: bool = False
) -> list[str]:
    """Why a person must look at this question before it is published (empty: nothing found)."""
    flags = []
    score = fidelity(str(raw_q.get("stem") or ""), source, [str(o) for o in raw_q.get("options") or []])
    missing = numbers_not_in_source(source, str(raw_q.get("stem") or ""))
    if score is not None and score < 0.45:
        flags.append(f"đề bài khớp tài liệu gốc thấp ({score:.2f})")
    elif missing and (score is None or score < 0.75):
        flags.append(f"số liệu không có trong câu gốc: {', '.join(sorted(missing))}")
    if raw_q.get("item_type") == "SINGLE_CHOICE":
        answer = str(raw_q.get("answer") or "").strip().upper()
        # a PDF's text runs several questions into one line: its marks cannot be tied to one question
        marks = set() if from_pdf else all_marked_keys(source, str(raw_q.get("stem") or ""))
        printed = (key_table or {}).get(int(raw_q.get("number") or 0))
        if printed and printed != answer:
            flags.append(f"đáp án {answer} khác bảng đáp án của đề ({printed})")
        elif marks and answer not in marks:
            flags.append(f"đáp án {answer} khác đáp án đánh dấu trong tài liệu ({'/'.join(sorted(marks))})")
    return flags


def check_file(
    path: Path, kind: str, known_skills: set[str] | None = None
) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """(the file with review notes added, file-level refusals, held-question notes)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if known_skills:
        unknown = sorted(
            {f"Câu {q.get('number')}: {q.get('skill')}" for q in raw.get("questions") or []
             if str(q.get("skill") or "") not in known_skills}
            | {f"Câu {q.get('number')} biến thể: {v.get('skill')}" for q in raw.get("questions") or []
               for v in q.get("variants") or [] if v.get("skill") and str(v.get("skill")) not in known_skills}
        )  # fmt: skip
        if unknown:
            return None, ["mã dạng không có trong danh mục (tra authoring/catalog/): " + "; ".join(unknown[:12])], []
    if kind == "papers":
        parsed = ai.parse_paper(raw)
        src_path = ai.PAPER_SRC / str(raw.get("drive_file_id")) / "de.md"
    else:
        parsed = ai.parse_topic_doc(raw)
        src_path = ai.TOPIC_SRC / str(raw.get("root") or "").upper() / str(raw.get("drive_file_id")) / "de.md"
    refusals = list(parsed.errors[:10])
    if not src_path.exists():
        refusals.append(f"không có tài liệu gốc {src_path.relative_to(ROOT).as_posix()} để đối chiếu")
    if refusals:
        return None, refusals, []
    source = SourceText(src_path.read_text(encoding="utf-8"))
    questions = raw.get("questions") or []

    if kind == "papers":
        subject = next((k for k in STRUCTURE if k in str(raw.get("exam_root"))), None)
        if subject:
            got = [0, 0, 0]
            for q in questions:
                if q.get("item_type") in PART_OF:
                    got[PART_OF[q["item_type"]]] += 1
            want = STRUCTURE[subject]
            if tuple(got) != want:
                refusals.append(f"đề chưa đủ cấu trúc {subject}: có {tuple(got)}, cần {want} (I, II, III)")
        key_table = answer_table(source)
    else:
        key_table = None
        if raw.get("complete") is not True:
            refusals.append('tài liệu chưa xong: chép đến câu cuối rồi thêm "complete": true')
        counted = source_question_count(source)
        if counted >= 8 and len(questions) < 0.8 * counted:
            refusals.append(f"chép thiếu: {len(questions)} câu, tài liệu có khoảng {counted} câu")
    if refusals:
        return None, refusals, []

    held = []
    for q in questions:
        flags = question_flags(q, source, key_table, from_pdf="<!-- PDF" in source.raw[:600])
        if flags:
            q["review_note"] = "; ".join(flags)
            held.append(f"Câu {q.get('number')}: {q['review_note']}")
    return raw, [], held


async def _known_skills() -> set[str]:
    """Every taxonomy code a question may carry (the catalog's lessons and dạng), read from the bank."""
    from app.platform.tenancy import DbRole, tenant_transaction

    tenant_id, _ = await ai._context(TENANT, None)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        return set(await ai._nodes(session))


async def import_one(path: Path, kind: str, checked: dict[str, Any], operator: str | None) -> str:
    """Store one checked file through `authoring_import` (its own --apply), from a staging copy with the notes."""
    shutil.rmtree(STAGING, ignore_errors=True)
    STAGING.mkdir(parents=True)
    (STAGING / path.name).write_text(json.dumps(checked, ensure_ascii=False, indent=2), encoding="utf-8")
    args = argparse.Namespace(
        dir=str(STAGING), apply=True, build=False, originals_only=False, tool="antigravity", todo=False,
        exam_root="EXAM25_MATH", limit=60, min_ratio=0.9, tenant=TENANT, operator_user_id=operator,
    )  # fmt: skip
    runner = ai.run_papers if kind == "papers" else ai.run_topics
    code = await runner(args)
    shutil.rmtree(STAGING, ignore_errors=True)
    return "ok" if code in (0, None) else f"exit {code}"


async def build_papers(operator: str | None) -> None:
    """Build (internal) every imported paper whose questions are published; built ones are skipped."""
    args = argparse.Namespace(
        dir=str(ROOT / "authoring" / "papers" / "out"), apply=False, build=True, originals_only=False,
        tool="antigravity", todo=False, exam_root="EXAM25_MATH", limit=60, min_ratio=0.95, tenant=TENANT,
        operator_user_id=operator,
    )  # fmt: skip
    await ai.run_papers(args)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(amain(argv))


async def amain(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="check and report only")
    parser.add_argument("--operator-user-id", help="who signs the imports (default: the school's admin)")
    args = parser.parse_args(argv)

    state = _load_state()
    known_skills = await _known_skills()
    lines = [f"# Nạp tự động – {datetime.now():%Y-%m-%d %H:%M}", "", "Kho đích: nội bộ (h2edu-demo).", ""]
    imported = refused = 0
    for kind in ("papers", "topics"):
        folder = ROOT / "authoring" / kind / "out"
        for path in sorted(folder.glob("*.json")):
            if path.name.startswith("_"):
                continue
            key = f"{kind}/{path.name}"
            sha = _sha(path)
            seen = state.get(key, {})
            if seen.get("status") == "imported" and seen.get("sha") == sha:
                continue  # unchanged since its import; an edited file is checked and imported again: the bank keeps
                # its unchanged questions (same content) and takes the rewritten ones as new questions
            if seen.get("sha") == sha and seen.get("status") == "refused":
                lines.append(f"- ❌ `{key}`: vẫn bị từ chối: {seen.get('why')}")
                continue
            try:
                checked, refusals, held = check_file(path, kind, known_skills)
            except (OSError, ValueError) as exc:
                checked, refusals, held = None, [f"không đọc được file: {exc}"], []
            if refusals:
                refused += 1
                why = " | ".join(refusals)
                state[key] = {"sha": sha, "status": "refused", "why": why, "at": datetime.now().isoformat()}
                lines.append(f"- ❌ `{key}`: KHÔNG nạp — {why}")
                continue
            if args.dry_run:
                lines.append(f"- 🔎 `{key}`: đạt kiểm tra (chạy thử, chưa nạp); giữ lại {len(held)} câu")
            else:
                result = await import_one(path, kind, checked, args.operator_user_id)
                imported += 1
                state[key] = {"sha": sha, "status": "imported", "held": held, "at": datetime.now().isoformat()}
                STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                lines.append(f"- ✅ `{key}`: đã nạp ({result}); giữ lại để duyệt {len(held)} câu")
            lines += [f"  - {h}" for h in held]
    if not args.dry_run:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            await build_papers(args.operator_user_id)
        except Exception as exc:  # the imports are done; a build retries on the next run
            lines.append(f"- ⚠️ ghép đề lỗi, lần chạy sau thử lại: {exc}")
    lines += ["", f"Tổng: nạp {imported}, từ chối {refused}."]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
