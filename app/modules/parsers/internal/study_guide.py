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
=====================  =================================================================  ====================

(the request named the last two METHOD_GUIDE and NOTES_TIPS: the DDL CHECK calls them METHOD_STEPS and TIP_WARNING.)
Text before the first heading is THEORY_SUMMARY; a file with no heading at all is one THEORY_SUMMARY, as before. The
exercises that follow the theory ("BÀI TẬP", "PHẦN I.", "Câu 1:") are returned apart, for the exam reader.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

THEORY_SUMMARY = "THEORY_SUMMARY"
FORMULA_BOX = "FORMULA_BOX"
METHOD_STEPS = "METHOD_STEPS"
TIP_WARNING = "TIP_WARNING"
MAX_BLOCK_CHARS = 20_000

_EXERCISES = re.compile(
    r"\n\s*(?=BÀI TẬP TỰ LUẬN|BÀI TẬP TRẮC NGHIỆM|BÀI TẬP VẬN DỤNG|B\.\s*BÀI TẬP|PHẦN I\."
    r"|Câu\s+(?:I|1)\s*[.:]|Bài\s+1\s*[.:])",
)
_HEADINGS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (FORMULA_BOX, re.compile(r"(?:các\s+|bảng\s+)?công\s+thức(?:\s+cần\s+nhớ|\s+quan\s+trọng)?", re.I)),
    (METHOD_STEPS, re.compile(r"(?:phương\s+pháp(?:\s+giải)?|cách\s+giải)", re.I)),
    (TIP_WARNING, re.compile(r"(?:chú\s+ý|lưu\s+ý|mẹo(?:\s+giải)?|nhận\s+xét|ghi\s+nhớ)(?:\s*\d+)?", re.I)),
    (THEORY_SUMMARY, re.compile(r"(?:tóm\s+tắt\s+)?(?:lý|lí)\s+thuyết(?:\s+cần\s+nhớ)?|kiến\s+thức\s+cần\s+nhớ", re.I)),
)
# a heading starts a line, may be numbered ("1.", "I.", "a)", "-") and ends with ":" or the end of its line
_LINE_HEAD = re.compile(r"^\s*(?:(?:[IVX]+|\d+|[a-z])[.)]\s*|[-•*]\s*)?(?P<head>[^\n:]{2,60}?)\s*(?::|$)", re.M)


@dataclass(frozen=True, slots=True)
class StudyGuideBlock:
    block_type: str
    heading: str | None
    text: str


@dataclass(frozen=True, slots=True)
class StudyGuideSplit:
    blocks: tuple[StudyGuideBlock, ...]
    exercises_text: str  # what follows the theory ("" when the file has no exercises)

    @property
    def has_theory(self) -> bool:
        return any(b.text for b in self.blocks)


def _kind_of(head: str) -> str | None:
    for kind, pattern in _HEADINGS:
        if pattern.fullmatch(head.strip()):
            return kind
    return None


def split_theory_blocks(theory: str) -> list[StudyGuideBlock]:
    """The theory text cut at its headings, in reading order; empty sections are dropped."""
    marks: list[tuple[int, int, str, str]] = []  # (start of heading, start of body, kind, heading text)
    for m in _LINE_HEAD.finditer(theory):
        kind = _kind_of(m.group("head"))
        if kind is not None:
            marks.append((m.start(), m.end(), kind, m.group("head").strip()))
    blocks: list[StudyGuideBlock] = []
    lead = theory[: marks[0][0]] if marks else theory
    if lead.strip():
        blocks.append(StudyGuideBlock(THEORY_SUMMARY, None, lead.strip()[:MAX_BLOCK_CHARS]))
    for n, (_, body_start, kind, head) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(theory)
        body = theory[body_start:end].strip()
        if body:
            blocks.append(StudyGuideBlock(kind, head, body[:MAX_BLOCK_CHARS]))
    return blocks


def split_study_guide(full_text: str) -> StudyGuideSplit:
    """Theory blocks and the exercises of a topic file (see the module docstring)."""
    text = full_text.replace("\r\n", "\n").strip()
    parts = _EXERCISES.split("\n" + text, maxsplit=1)
    theory = parts[0].strip()
    exercises = parts[1].strip() if len(parts) > 1 else ""
    if not theory and exercises:  # the file starts with the exercises: no theory
        return StudyGuideSplit((), exercises)
    return StudyGuideSplit(tuple(split_theory_blocks(theory)), exercises)
