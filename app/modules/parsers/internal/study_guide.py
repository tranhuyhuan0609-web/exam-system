"""A05 study guides: a VietJack-style topic file (theory, formulas, method, notes, then exercises) split into blocks.

Ported from the V1 `app/pipeline/domain/study_guide_parser.py` (`split_study_guide_and_questions`), which kept the
theory as one raw article. Here the theory part is cut at its headings into the B01 block types of the DDL
(`content_blocks.block_type`):

=====================  =================================================================  ====================
heading in the file    examples                                                           block_type
=====================  =================================================================  ====================
theory                 "Lý thuyết", "Tóm tắt lý thuyết", "Kiến thức cần nhớ"             THEORY_SUMMARY
formulas               "Công thức", "Các công thức cần nhớ", "Bảng công thức"             FORMULA_BOX
method                 "Phương pháp", "Phương pháp giải", "Cách giải"                     METHOD_STEPS
notes and tips         "Chú ý", "Lưu ý", "Mẹo", "Nhận xét", "Ghi nhớ"                    TIP_WARNING
worked examples        "Ví dụ 1:", "VD 2.", "Ví dụ minh họa"                              WORKED_EXAMPLE
=====================  =================================================================  ====================

(the request named the last two METHOD_GUIDE and NOTES_TIPS: the DDL CHECK calls them METHOD_STEPS and TIP_WARNING.)
Text before the first heading is THEORY_SUMMARY; a file with no heading at all is one THEORY_SUMMARY, as before. The
exercises that follow the theory ("BÀI TẬP", "PHẦN I.", "Câu 1:") are returned apart, for the exam reader. A worked
example keeps its statement (`problem`) and its "Lời giải" / "Hướng dẫn giải" (`solution`) apart.

`split_study_guide_by_dang` reads the topic files built as "A. TÓM TẮT LÝ THUYẾT -> B. PHÂN DẠNG -> Dạng 1: <tên> ->
1. Phương pháp giải -> 2. Ví dụ minh họa -> Dạng 2: ...": one `DangStudySection` per "Dạng k", after one for the theory
common to the lesson. `clean_study_guide_text` first drops the PDF debris (a watermark printed down the margin, one
letter a line; "Trang 3/15").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.latex import heal_physics_and_vectors, repair_latex

THEORY_SUMMARY = "THEORY_SUMMARY"
FORMULA_BOX = "FORMULA_BOX"
METHOD_STEPS = "METHOD_STEPS"
TIP_WARNING = "TIP_WARNING"
WORKED_EXAMPLE = "WORKED_EXAMPLE"
MAX_BLOCK_CHARS = 20_000
COMMON_THEORY_TITLE = "Tóm tắt lý thuyết & Công thức trọng tâm"

_EXERCISES = re.compile(
    r"\n[ \t]*(?=(?:[A-H]\.[ \t]*)?(?:BÀI[ \t]+TẬP[ \t]+(?:TỰ[ \t]+LUẬN|TRẮC[ \t]+NGHIỆM|VẬN[ \t]+DỤNG|LUYỆN[ \t]+TẬP"
    r"|RÈN[ \t]+LUYỆN|TỔNG[ \t]+HỢP|TỰ[ \t]+LUYỆN)|HỆ[ \t]+THỐNG[ \t]+BÀI[ \t]+TẬP|PHIẾU[ \t]+BÀI[ \t]+TẬP"
    r"|B\.[ \t]*BÀI[ \t]+TẬP|C\.[ \t]*BÀI[ \t]+TẬP|ĐỀ[ \t]+KIỂM[ \t]+TRA"
    r"|PHẦN[ \t]+(?:I|1)[ \t]*[.:][ \t]*(?:CÂU[ \t]+HỎI|TRẮC[ \t]+NGHIỆM|BÀI[ \t]+TẬP|TỰ[ \t]+LUẬN|ĐỀ)"
    r"|Câu[ \t]+(?:I|1)[ \t]*[.:]))",
)
_HEADINGS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        FORMULA_BOX,
        re.compile(
            r"(?:các\s+|bảng\s+)?(?:công\s+thức(?:\s+cần\s+nhớ|\s+quan\s+trọng|\s+tổng\s+hợp)?"
            r"|hệ\s+thức(?:\s+cơ\s+bản|\s+lượng)?|định\s+l[ýí](?:\s*\d+)?|tính\s+chất(?:\s+cơ\s+bản)?|bảng\s+tóm\s+tắt)",
            re.I,
        ),
    ),
    (
        METHOD_STEPS,
        re.compile(
            r"(?:phương\s+pháp(?:\s+giải)?|cách\s+giải(?:\s+chung)?|thuật\s+toán|các\s+bước\s+giải|quy\s+tắc\s+giải)",
            re.I,
        ),
    ),
    (
        TIP_WARNING,
        re.compile(
            r"(?:chú\s+ý|lưu\s+ý|mẹo(?:\s+giải)?|nhận\s+xét|ghi\s+nhớ|kinh\s+nghiệm|sai\s+lầm\s+thường\s+gặp)"
            r"(?:\s*\d+)?",
            re.I,
        ),
    ),
    (
        THEORY_SUMMARY,
        re.compile(
            r"(?:tóm\s+tắt\s+)?(?:lý|lí)\s+thuyết(?:\s+cần\s+nhớ)?|"
            r"kiến\s+thức\s+(?:cần\s+nhớ|trọng\s+tâm)|nội\s+dung\s+kiến\s+thức|"
            r"khái\s+niệm|định\s+nghĩa(?:\s+cơ\s+bản)?",
            re.I,
        ),
    ),
)
# a heading starts a line, may be numbered ("1.", "I.", "A.", "a)", "-") and ends with ":" or the end of its line
_LINE_HEAD = re.compile(r"^\s*(?:(?:[IVX]+|\d+|[a-zA-Z])[.)]\s*|[-•*]\s*)?(?P<head>[^\n:]{2,60}?)\s*(?::|$)", re.M)
# "Ví dụ 1:", "VD 2.", "2. Ví dụ minh họa", "Ví dụ mẫu", "Bài toán mẫu", "Thí dụ": start of a worked example
_EXAMPLE_HEAD = re.compile(
    r"^[ \t]*(?:\d+[.)][ \t]*)?(?P<head>(?:Ví[ \t]+dụ|Thí[ \t]+dụ|VD|Bài[ \t]+toán[ \t]+mẫu)"
    r"(?:[ \t]+(?:minh[ \t]+h(?:ọa|oạ|oa)|mẫu))?(?:[ \t]*\d+)?)"
    r"[ \t]*(?:[.:)][ \t]*|$)",
    re.I | re.M,
)
# "Lời giải:", "Hướng dẫn giải.", "Bài giải:", "Giải:" on a line or before text (never "Giải phương trình ...")
_SOLUTION_HEAD = re.compile(
    r"^[ \t]*(?:Lời[ \t]+giải|Bài[ \t]+giải|Hướng[ \t]+dẫn(?:[ \t]+giải)?|Giải)[ \t]*(?:[.:][ \t]*|$)", re.I | re.M
)
# "Dạng 1: ...", "DẠNG 02.", "Dạng II - ...": a heading on its own line, a separator or nothing after the number
_DANG_HEAD = re.compile(
    r"^[ \t]*(?:[-•*#]+[ \t]*)?(?:DẠNG|Dạng)[ \t]+(?P<no>\d{1,2}|[IVX]{1,5})\b[ \t]*"
    r"(?:[.:\-–—][ \t]*(?P<title>[^\n]*)|$)",
    re.M,
)
# the part headings between the theory and the first "Dạng" ("B. PHÂN DẠNG VÀ PHƯƠNG PHÁP GIẢI"): not content
_PART_HEAD = re.compile(
    r"^[ \t]*(?:[A-H]|[IVX]+|PHẦN[ \t]+(?:[IVX]+|\d+))[.)]?[ \t]*"
    r"(?:PHÂN[ \t]+DẠNG|CÁC[ \t]+DẠNG|PHƯƠNG[ \t]+PHÁP[ \t]+GIẢI)[^\n]*$",
    re.I | re.M,
)
# the exercises a "Dạng" ends with ("3. Bài tập vận dụng"): they go to the exercises, not into the method
_DANG_EXERCISES = re.compile(
    r"^[ \t]*(?:\d+[.)][ \t]*)?Bài[ \t]+tập(?:[ \t]+[^\n:]{0,40})?[ \t]*:?[ \t]*$", re.I | re.M
)
# the exercises of the whole file after the theory/Dạng sections (upper case: a part heading, never a sentence)
_FINAL_EXERCISES = re.compile(
    r"^[ \t]*(?:(?:[B-H]\.[ \t]*)?BÀI[ \t]+TẬP[ \t]+(?:TỰ[ \t]+LUYỆN|TRẮC[ \t]+NGHIỆM|TỰ[ \t]+LUẬN|VẬN[ \t]+DỤNG"
    r"|RÈN[ \t]+LUYỆN|TỔNG[ \t]+HỢP|LUYỆN[ \t]+TẬP)|HỆ[ \t]+THỐNG[ \t]+BÀI[ \t]+TẬP|PHIẾU[ \t]+BÀI[ \t]+TẬP"
    r"|B\.[ \t]*BÀI[ \t]+TẬP\b|C\.[ \t]*BÀI[ \t]+TẬP\b"
    r"|PHẦN[ \t]+(?:II|III|2|3)[ \t]*[.:][ \t]*(?:BÀI[ \t]+TẬP|CÂU[ \t]+HỎI|TRẮC[ \t]+NGHIỆM))",
    re.M,
)
_PAGE_NUMBER_LINE = re.compile(
    r"^[ \t]*[-–]?[ \t]*(?:Trang|Page)[ \t]+\d+(?:[ \t]*/[ \t]*\d+)?[ \t]*[-–]?[ \t]*$", re.I | re.M
)
_TEACHER_FOOTER_LINE = re.compile(
    r"^[ \t]*(?:\d+[ \t]+)?(?:GV|Giáo[ \t]+viên|Thầy|Cô)\b[^\n]{0,80}(?:SĐT|Zalo|Facebook|Fb)\s*:[^\n]*$",
    re.I | re.M,
)
_ROMAN = {"I": 1, "V": 5, "X": 10}


@dataclass(frozen=True, slots=True)
class StudyGuideBlock:
    block_type: str
    heading: str | None
    text: str
    # a WORKED_EXAMPLE only: its statement and its printed solution ("Lời giải"), when the file separates them
    problem: str | None = None
    solution: str | None = None


@dataclass(frozen=True, slots=True)
class StudyGuideSplit:
    blocks: tuple[StudyGuideBlock, ...]
    exercises_text: str  # what follows the theory ("" when the file has no exercises)

    @property
    def has_theory(self) -> bool:
        return any(b.text for b in self.blocks)


@dataclass(frozen=True, slots=True)
class DangStudySection:
    dang_index: int | None  # 1, 2, 3... (None: the theory common to the whole lesson)
    dang_title: str  # "Dạng 1: Xác định các yếu tố của hypebol"
    blocks: tuple[StudyGuideBlock, ...]


def _kind_of(head: str) -> str | None:
    for kind, pattern in _HEADINGS:
        if pattern.fullmatch(head.strip()):
            return kind
    return None


def clean_study_guide_text(raw_text: str) -> str:
    """The text of a topic file without its PDF debris: the watermark printed down the margin (3+ lines in a row of
    one capital letter each), the page numbers ("Trang 3/15"), runs of blank lines. Formulas are repaired per block
    (`_tidy`), never here: the exercises go on to the exam reader as the file printed them."""
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    kept: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) < 3:
            kept.extend(run)
        run.clear()

    for line in text.split("\n"):
        letter = line.strip()
        if len(letter) == 1 and letter.isalpha() and letter.isupper():
            run.append(line)
            continue
        flush()
        kept.append(line)
    flush()
    text = _PAGE_NUMBER_LINE.sub("", "\n".join(kept))
    text = _TEACHER_FOOTER_LINE.sub("", text)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).strip()


def _tidy(text: str) -> str:
    """One block's text with its formulas made KaTeX-ready (`repair_latex` + physics/vectors), cut to the block size."""
    repaired = repair_latex(text.strip()) or ""
    return heal_physics_and_vectors(repaired).strip()[:MAX_BLOCK_CHARS]


def _example_block(head: str, body: str) -> StudyGuideBlock | None:
    body = body.strip()
    if not body:
        return None
    found = _SOLUTION_HEAD.search(body)
    if found is None:
        return StudyGuideBlock(WORKED_EXAMPLE, head, _tidy(body), problem=_tidy(body))
    problem, solution = _tidy(body[: found.start()]), _tidy(body[found.end() :])
    text = f"{problem}\n\nLời giải:\n{solution}" if problem and solution else problem or solution
    return StudyGuideBlock(
        WORKED_EXAMPLE, head, text[:MAX_BLOCK_CHARS], problem=problem or None, solution=solution or None
    )


def split_theory_blocks(theory: str) -> list[StudyGuideBlock]:
    """The theory text cut at its headings, in reading order; empty sections are dropped. A worked example ("Ví dụ 1:")
    runs to the next example or heading."""
    examples = {m.start(): m for m in _EXAMPLE_HEAD.finditer(theory)}
    marks: list[tuple[int, int, str, str]] = [  # (start of heading, start of body, kind, heading text)
        (start, m.end(), WORKED_EXAMPLE, m.group("head").strip()) for start, m in examples.items()
    ]
    for m in _LINE_HEAD.finditer(theory):
        kind = _kind_of(m.group("head"))
        if kind is not None and m.start() not in examples:
            marks.append((m.start(), m.end(), kind, m.group("head").strip()))
    marks.sort()
    blocks: list[StudyGuideBlock] = []
    lead = theory[: marks[0][0]] if marks else theory
    if lead.strip():
        blocks.append(StudyGuideBlock(THEORY_SUMMARY, None, _tidy(lead)))
    for n, (_, body_start, kind, head) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(theory)
        body = theory[body_start:end]
        if kind == WORKED_EXAMPLE:
            example = _example_block(head, body)
            if example is not None:
                blocks.append(example)
        elif body.strip():
            blocks.append(StudyGuideBlock(kind, head, _tidy(body)))
    return blocks


_SOLVED_EXERCISE_ITEM_RE = re.compile(
    r"^[ \t]*(?P<head>(?:Bài(?:\s+tập)?|Câu|VD|Ví\s+dụ)\s*\d+)\s*[.:)]",
    re.I | re.M,
)


def _extract_solved_examples_from_exercises(exercises_text: str, *, limit: int = 3) -> list[StudyGuideBlock]:
    """Promote the first `limit` solved exercises (containing explicit `Lời giải` / `Hướng dẫn giải`) into
    `WORKED_EXAMPLE` blocks when a topic/Dạng section has method steps without standalone `Ví dụ` headings."""
    body = (exercises_text or "").strip()
    if not body or not _SOLUTION_HEAD.search(body):
        return []
    starts = list(_SOLVED_EXERCISE_ITEM_RE.finditer(body))
    if not starts:
        return []
    out: list[StudyGuideBlock] = []
    for n, m in enumerate(starts):
        end = starts[n + 1].start() if n + 1 < len(starts) else len(body)
        chunk = body[m.end() : end].strip()
        if not chunk or _SOLUTION_HEAD.search(chunk) is None:
            continue
        ex = _example_block(f"Ví dụ minh họa {len(out) + 1}", chunk)
        if ex is not None and ex.solution:
            out.append(ex)
            if len(out) >= limit:
                break
    return out


_SHORT_MATH_LINE_RE = re.compile(r"^[ \t]*[A-Za-z0-9Δφωαβγπθ=+\-−*/()\[\];,.|]{1,6}[ \t]*$")
_MISSING_FORMULA_GAP_RE = re.compile(
    r"(?:giữa|của|tại|trên|cho|bằng|với|góc|cạnh|điểm|đoạn|vectơ|véc\s*tơ|hàm\s*số|phương\s*trình|mệnh\s*đề)\s+[.,:;?]"
    r"|\b[A-D]\.\s*[.,;]"
    r"|;\s*\.\s*(?:A\.|[A-ZÀ-Ỵ])",
    re.IGNORECASE,
)


def has_broken_study_math(text: str, *, raw_bytes: bytes | None = None) -> bool:
    """True when text has shattered PDF formulas (`(cid:...)`, vertical tokens) or stripped DOCX OLE/MathType gaps."""
    if raw_bytes and b"oleObject" in raw_bytes and "$" not in (text or ""):
        return True
    if not text:
        return False
    if "(cid:" in text:
        return True
    if len(_MISSING_FORMULA_GAP_RE.findall(text[:8000])) >= 3:
        return True
    lines = text.splitlines()[:160]
    short_run = 0
    max_run = 0
    for ln in lines:
        if _SHORT_MATH_LINE_RE.match(ln):
            short_run += 1
            max_run = max(max_run, short_run)
        else:
            short_run = 0
    return max_run >= 5


def split_study_guide(full_text: str) -> StudyGuideSplit:
    """Theory blocks and the exercises of a topic file (see the module docstring)."""
    text = clean_study_guide_text(full_text)
    parts = _EXERCISES.split("\n" + text, maxsplit=1)
    theory = parts[0].strip()
    exercises = parts[1].strip() if len(parts) > 1 else ""
    if not theory and exercises:  # the file starts with the exercises: no theory
        return StudyGuideSplit((), exercises)
    blocks = split_theory_blocks(theory)
    if blocks and not any(b.block_type == WORKED_EXAMPLE for b in blocks) and exercises:
        blocks.extend(_extract_solved_examples_from_exercises(exercises, limit=3))
    return StudyGuideSplit(tuple(blocks), exercises)


def _dang_number(token: str) -> int:
    if token.isdigit():
        return int(token)
    total = 0
    for n, ch in enumerate(token):
        value = _ROMAN[ch]
        total += -value if n + 1 < len(token) and _ROMAN[token[n + 1]] > value else value
    return total


def split_study_guide_by_dang(full_text: str) -> tuple[tuple[DangStudySection, ...], str]:
    """The sections of a topic file, one per "Dạng k" after the theory common to the lesson, and its exercises.

    Inside a "Dạng" the blocks keep the file's order: its own theory or formulas, the method ("Phương pháp giải"),
    the notes ("Chú ý"), and one WORKED_EXAMPLE per "Ví dụ". Exercises at the bottom of the file (after
    `BÀI TẬP TỰ LUYỆN`, `C. BÀI TẬP`, ...) and per-Dạng `Bài tập vận dụng` go to the exam reader, never into the
    method sections. When a `B. PHÂN DẠNG` part heading is present, sub-cases named `Dạng 1..k` nested inside
    the preceding `A. LÝ THUYẾT` summary remain part of the common theory section instead of colliding with
    the main Dạng guides."""
    text = clean_study_guide_text(full_text)
    final = _FINAL_EXERCISES.search(text)
    theory_zone = text[: final.start()] if final is not None else text
    tail_exercises = text[final.start() :].strip() if final is not None else ""

    part = _PART_HEAD.search(theory_zone)
    dang_scan_start = part.end() if part is not None else 0
    heads = [m for m in _DANG_HEAD.finditer(theory_zone, dang_scan_start)]
    if not heads and part is not None:
        # Fallback if _PART_HEAD appeared unexpectedly late or mis-flagged: scan full theory_zone.
        heads = list(_DANG_HEAD.finditer(theory_zone))
        dang_scan_start = 0
    if not heads:
        split = split_study_guide(text)
        common = (DangStudySection(None, COMMON_THEORY_TITLE, split.blocks),) if split.blocks else ()
        return common, split.exercises_text

    sections: list[DangStudySection] = []
    common_text = _PART_HEAD.sub("", theory_zone[: heads[0].start()]).strip()
    if common_text:
        common_blocks = tuple(split_theory_blocks(common_text))
        if common_blocks:
            sections.append(DangStudySection(None, COMMON_THEORY_TITLE, common_blocks))
    exercises: list[str] = []
    for n, head in enumerate(heads):
        end = heads[n + 1].start() if n + 1 < len(heads) else len(theory_zone)
        body = theory_zone[head.end() : end]
        own_exercises = _DANG_EXERCISES.search(body)
        if own_exercises is not None:
            exercises.append(body[own_exercises.start() :].strip())
            body = body[: own_exercises.start()]
        number = _dang_number(head.group("no").upper())
        name = (head.group("title") or "").strip().rstrip(".:").strip()
        title = f"Dạng {number}: {name}" if name else f"Dạng {number}"
        dang_blocks = split_theory_blocks(body.strip())
        if not any(b.block_type == WORKED_EXAMPLE for b in dang_blocks):
            ex_source = body[own_exercises.start() :] if own_exercises is not None else (
                tail_exercises if n == len(heads) - 1 else ""
            )
            if ex_source:
                dang_blocks.extend(_extract_solved_examples_from_exercises(ex_source, limit=3))
        sections.append(DangStudySection(number, title, tuple(dang_blocks)))
    if tail_exercises:
        exercises.append(tail_exercises)
    return tuple(sections), "\n\n".join(e for e in exercises if e)
