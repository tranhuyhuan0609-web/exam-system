"""A05 bulk import: question sets typed by a person in an Excel / Word / text template, read with no AI (0 token).

Ported from the V1 importer (`app/question_import.py`, `app/import_templates.py`) onto the V11.3 item types and C01
answer schemas, with no ORM: this module only reads a file and says, question by question, what it found and what is
wrong. Storing (dedup, `ingest_question`) is the `questions` module's job.

Text format (.docx / .txt), one block per question::

    Câu 1: Question text, may span lines and contain $LaTeX$
    A. first choice
    *B. correct choice          <- single choice: mark the right option with "*" ...
    C. third choice    D. fourth choice   <- several options per line, separated by a tab or 2+ spaces
    Đáp án: B                   <- ... or give an answer line
    Mức độ: Thông hiểu          (optional: Nhận biết / Thông hiểu / Vận dụng / Vận dụng cao)
    Lời giải: worked solution, may span lines until the next "Câu"

    Câu 2: ...                  <- true / false: four statements with lower-case labels a) .. d)
    a) statement   b) statement   c) ...   d) ...
    Đáp án: Đ S Đ S

    Câu 3: ...                  <- short numeric: no options, just the number
    Đáp án: 30

    Câu 4 (Tự luận): ...        <- essay: "Tự luận" in the header, "Đáp án" is the rubric (thang điểm)

Excel format: first sheet, a header row with the columns
    Dạng | Nội dung | A | B | C | D | E | F | Đáp án | Mức độ | Lời giải
("Dạng" is optional: Trắc nghiệm / Đúng sai / Trả lời ngắn / Tự luận; guessed from the row when empty.)
"""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_QUESTIONS = 500
LETTERS = "ABCDEF"
TRUE_FALSE_KEYS = "abcd"
SUPPORTED_EXTENSIONS = (".xlsx", ".docx", ".txt")
SINGLE_CHOICE, CLUSTER_TRUE_FALSE, SHORT_NUMERIC, ESSAY = (
    "SINGLE_CHOICE",
    "CLUSTER_TRUE_FALSE",
    "SHORT_NUMERIC",
    "ESSAY",
)
ITEM_TYPES = (SINGLE_CHOICE, CLUSTER_TRUE_FALSE, SHORT_NUMERIC, ESSAY)
DEFAULT_ESSAY_POINTS = 1.0

DIFFICULTY_ALIASES = {
    "nhận biết": "NB", "nb": "NB", "biết": "NB",
    "thông hiểu": "TH", "th": "TH", "hiểu": "TH",
    "vận dụng": "VD", "vd": "VD",
    "vận dụng cao": "VDC", "vdc": "VDC",
}  # fmt: skip
TYPE_ALIASES = {
    "trắc nghiệm": SINGLE_CHOICE, "tn": SINGLE_CHOICE, "nhiều lựa chọn": SINGLE_CHOICE,
    "single_choice": SINGLE_CHOICE, "multiple_choice": SINGLE_CHOICE,
    "đúng sai": CLUSTER_TRUE_FALSE, "đúng/sai": CLUSTER_TRUE_FALSE, "đ/s": CLUSTER_TRUE_FALSE,
    "ds": CLUSTER_TRUE_FALSE, "cluster_true_false": CLUSTER_TRUE_FALSE, "true_false": CLUSTER_TRUE_FALSE,
    "trả lời ngắn": SHORT_NUMERIC, "tln": SHORT_NUMERIC, "điền số": SHORT_NUMERIC,
    "short_numeric": SHORT_NUMERIC, "short_answer": SHORT_NUMERIC,
    "tự luận": ESSAY, "tl": ESSAY, "essay": ESSAY,
}  # fmt: skip
TYPE_LABELS = {SINGLE_CHOICE: "Trắc nghiệm", CLUSTER_TRUE_FALSE: "Đúng sai", SHORT_NUMERIC: "Trả lời ngắn",
               ESSAY: "Tự luận"}  # fmt: skip


class BulkImportFileError(ValueError):
    """The file as a whole cannot be read; the message is shown to the author."""


@dataclass
class ParsedImportQuestion:
    """One question as read from the file; `errors` empty means it can be stored."""

    label: str  # "Câu 3" or "Dòng 5", for messages
    item_type: str = SINGLE_CHOICE
    stem_text: str = ""
    options: list[str] = field(default_factory=list)  # A..F, or the statements a..d of a true / false cluster
    correct_index: int | None = None  # SINGLE_CHOICE
    truths: list[bool | None] = field(default_factory=list)  # CLUSTER_TRUE_FALSE
    numeric_answers: list[str] = field(default_factory=list)  # SHORT_NUMERIC (the first one is the key)
    rubric: str = ""  # ESSAY
    max_points: float = DEFAULT_ESSAY_POINTS  # ESSAY
    difficulty_level: str | None = None  # NB | TH | VD | VDC, None: the default chosen at upload
    explanation: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def keyed_options(self) -> list[tuple[str, str]]:
        keys = TRUE_FALSE_KEYS if self.item_type == CLUSTER_TRUE_FALSE else LETTERS
        if self.item_type in (SHORT_NUMERIC, ESSAY):
            return []
        return list(zip(keys, self.options, strict=False))

    def answer_schema(self) -> dict[str, Any] | None:
        """The C01 answer schema of the question, None while it has errors."""
        if self.errors:
            return None
        if self.item_type == SINGLE_CHOICE and self.correct_index is not None:
            return {"correct_option": LETTERS[self.correct_index]}
        if self.item_type == CLUSTER_TRUE_FALSE:
            return {"statements": {k: bool(v) for k, v in zip(TRUE_FALSE_KEYS, self.truths, strict=False)}}
        if self.item_type == SHORT_NUMERIC and self.numeric_answers:
            return {"value": self.numeric_answers[0]}
        if self.item_type == ESSAY:
            return {"rubric": self.rubric, "max_points": self.max_points}
        return None


# --- shared rules ---------------------------------------------------------------------------------------------------


def _nfc(text: str) -> str:
    # Word often stores Vietnamese decomposed: normalise so the patterns and the duplicate check work
    return unicodedata.normalize("NFC", text).replace("\u00a0", " ")


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", _nfc(text).strip().lower())


def parse_difficulty(text: str) -> str | None:
    return DIFFICULTY_ALIASES.get(_key(text))


def parse_type(text: str) -> str | None:
    return TYPE_ALIASES.get(_key(text).replace(" / ", "/"))


_TRUE_TOKENS = {"đ", "d", "đúng", "dung", "t", "true", "1", "x"}
_FALSE_TOKENS = {"s", "sai", "f", "false", "0"}


def parse_truths(text: str) -> list[bool | None]:
    """'Đ S Đ S', 'ĐSĐS', 'a) Đúng b) Sai ...', 'a-Đ, b-S' -> [True, False, True, False]."""
    cleaned = re.sub(r"(?i)\b[a-f]\s*[).:\-]\s*", " ", text)
    tokens = [t for t in re.split(r"[\s,;/|]+", cleaned.strip().lower()) if t]
    if len(tokens) == 1 and all(ch in "đdstf" for ch in tokens[0]):  # compact "ĐSĐS"
        tokens = list(tokens[0])
    out: list[bool | None] = []
    for token in (t.strip(".") for t in tokens):
        out.append(True if token in _TRUE_TOKENS else False if token in _FALSE_TOKENS else None)
    return out


def split_accepted(raw: str) -> list[str]:
    """'30; 30,0' -> ['30', '30,0']."""
    return [part.strip() for part in re.split(r"[;|\n]", raw or "") if part.strip()]


_ESSAY_POINTS = re.compile(r"\((\d+(?:[.,]\d+)?)\s*điểm\)", re.IGNORECASE)


def apply_answer(q: ParsedImportQuestion, raw: str) -> None:
    """Read an answer cell / line for the question's type."""
    raw = raw.strip()
    if not raw:
        return
    if q.item_type == CLUSTER_TRUE_FALSE:
        q.truths = parse_truths(raw)
    elif q.item_type == SHORT_NUMERIC:
        q.numeric_answers = split_accepted(raw)
        if len(q.numeric_answers) > 1:
            q.warnings.append(f"Chỉ đáp án đầu tiên “{q.numeric_answers[0]}” được dùng để chấm.")
    elif q.item_type == ESSAY:
        q.rubric = raw
    else:
        letter = raw.upper().strip(" .()")
        if len(letter) == 1 and letter in LETTERS:
            q.correct_index = LETTERS.index(letter)
        else:
            q.errors.append(f"Đáp án “{raw}” không hợp lệ (ghi một chữ cái A–{LETTERS[-1]}).")


def validate(q: ParsedImportQuestion) -> list[str]:
    """Problems a person can fix in the file (empty: the question has everything its type needs)."""
    errors: list[str] = []
    if not q.stem_text.strip():
        errors.append("Thiếu nội dung câu hỏi.")
    if q.item_type == SINGLE_CHOICE:
        if not 2 <= len(q.options) <= len(LETTERS):
            errors.append(f"Cần từ 2 đến {len(LETTERS)} lựa chọn (đang có {len(q.options)}).")
        if any(not o.strip() for o in q.options):
            errors.append("Có lựa chọn bị trống.")
        if q.correct_index is None:
            errors.append("Chưa có đáp án đúng (dòng “Đáp án: B” hoặc dấu * trước lựa chọn đúng).")
        elif not 0 <= q.correct_index < len(q.options):
            errors.append("Đáp án đúng không nằm trong các lựa chọn.")
    elif q.item_type == CLUSTER_TRUE_FALSE:
        if len(q.options) != 4:
            errors.append(f"Câu Đúng/Sai cần đúng 4 ý a, b, c, d (đang có {len(q.options)}).")
        if any(not o.strip() for o in q.options):
            errors.append("Có ý bị trống.")
        if len(q.truths) != len(q.options) or any(t is None for t in q.truths):
            errors.append("Hãy đánh dấu Đúng hoặc Sai cho từng ý (VD: “Đáp án: Đ S Đ S”).")
    elif q.item_type == SHORT_NUMERIC:
        if not q.numeric_answers:
            errors.append("Câu trả lời ngắn cần đáp án (VD: “Đáp án: 30”).")
    elif q.item_type == ESSAY:
        if not q.rubric.strip() and not q.explanation.strip():
            errors.append("Câu tự luận cần đáp án / thang điểm (dòng “Đáp án: …”) hoặc lời giải.")
    else:
        errors.append("Dạng câu hỏi không được hỗ trợ.")
    return errors


# --- text (.txt / .docx) ----------------------------------------------------------------------------------------------

_Q_START = re.compile(r"^\s*(?:câu|cau|question)\s*(\d+)\s*(\((?:tự luận|tu luan)[^)]*\))?\s*[:.)\-–]?\s*(.*)$", re.I)
# Upper-case "A." / "A)" = option; lower-case "a)" / "a." = true / false statement.
_CHOICE = re.compile(r"^\s*(\*?)\s*([A-Fa-f])\s*[.)]\s*(.*)$", re.DOTALL)
# further options on the same line: a tab, 2+ spaces, or a space before the next option mark
_INLINE_SPLIT = re.compile(r"(?:\t+|\s{2,}|\s+(?=\*?[B-Fb-f]\s*[.)]\s))")
_ANSWER = re.compile(r"^\s*(?:đáp\s*án(?:\s*đúng)?|đa|answer)\s*[:.\-–]\s*(.+?)\s*$", re.I)
_ANSWER_NO_COLON = re.compile(r"^\s*(?:đáp\s*án(?:\s*đúng)?|đa)\s+([A-Fa-f])\s*\.?\s*$", re.I)
_LEVEL = re.compile(r"^\s*(?:mức\s*độ|level|difficulty)\s*[:.\-–]\s*(.+?)\s*$", re.I)
_EXPLANATION = re.compile(
    r"^\s*(?:lời\s*giải(?:\s*chi\s*tiết)?|hướng\s*dẫn(?:\s*giải)?|giải\s*thích|giải|explanation)\s*[:.\-–]\s*(.*)$",
    re.I,
)


@dataclass
class _Block:
    q: ParsedImportQuestion
    essay: bool = False
    content: list[str] = field(default_factory=list)
    choices: list[list[str]] = field(default_factory=list)
    explanation: list[str] = field(default_factory=list)
    section: str = "content"  # content | choices | explanation | meta
    star: int | None = None
    answer: str | None = None
    lower_labels: int = 0

    def add_choice(self, star: str, letter: str, text: str) -> None:
        if LETTERS.find(letter.upper()) != len(self.choices):
            self.q.errors.append(f"Lựa chọn {letter} không đúng thứ tự A, B, C… / a, b, c…")
        if letter.islower():
            self.lower_labels += 1
        if star:
            self.star = len(self.choices)
        self.choices.append([text.strip()])
        self.section = "choices"

    def finish(self) -> ParsedImportQuestion:
        q = self.q
        q.stem_text = "\n".join(self.content).strip()
        q.options = ["\n".join(lines).strip() for lines in self.choices]
        q.explanation = "\n".join(self.explanation).strip()
        if self.essay:
            q.item_type, q.options = ESSAY, []
        elif not q.options:
            q.item_type = SHORT_NUMERIC
        elif self.lower_labels and self.lower_labels == len(q.options):
            q.item_type = CLUSTER_TRUE_FALSE
        if self.answer is not None:
            apply_answer(q, self.answer)
        if q.item_type == SINGLE_CHOICE:
            if self.star is not None and q.correct_index is not None and self.star != q.correct_index:
                q.errors.append("Đáp án đánh dấu * khác với dòng “Đáp án”.")
            if q.correct_index is None:
                q.correct_index = self.star
        if q.item_type == ESSAY and (points := _ESSAY_POINTS.search(q.stem_text + " " + q.rubric)):
            q.max_points = float(points.group(1).replace(",", "."))
        return q


def parse_text(text: str) -> list[ParsedImportQuestion]:
    blocks: list[_Block] = []
    current: _Block | None = None
    for raw in _nfc(text).splitlines():
        line = raw.rstrip()
        if m := _Q_START.match(line):
            current = _Block(ParsedImportQuestion(label=f"Câu {m.group(1)}"), essay=bool(m.group(2)))
            blocks.append(current)
            if m.group(3).strip():
                current.content.append(m.group(3).strip())
            continue
        if current is None:  # a title or instructions before the first question
            continue
        if m := (_ANSWER.match(line) or _ANSWER_NO_COLON.match(line)):
            current.answer = m.group(1)
            current.section = "meta"
            continue
        if m := _LEVEL.match(line):
            level = parse_difficulty(m.group(1))
            if level is None:
                current.q.errors.append(f"Mức độ “{m.group(1)}” không hợp lệ (Nhận biết / Thông hiểu / Vận dụng).")
            else:
                current.q.difficulty_level = level
            current.section = "meta"
            continue
        if m := _EXPLANATION.match(line):
            current.section = "explanation"
            if m.group(1).strip():
                current.explanation.append(m.group(1).strip())
            continue
        if current.section != "explanation" and not current.essay:
            parts = _INLINE_SPLIT.split(line.strip())
            matches = [_CHOICE.match(p) for p in parts]
            if parts and all(matches):
                for found in matches:
                    assert found is not None
                    current.add_choice(found.group(1), found.group(2), found.group(3))
                continue
        if not line.strip():
            if current.section in ("content", "explanation"):
                getattr(current, current.section).append("")
            continue
        if current.section == "content":
            current.content.append(line.strip())
        elif current.section == "choices":
            current.choices[-1].append(line.strip())
        elif current.section == "explanation":
            current.explanation.append(line.strip())
        # text after "Đáp án" / "Mức độ" that is not a known field is ignored
    return [b.finish() for b in blocks]


_MATH = re.compile(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", re.S)


def _clean_markdown(text: str) -> str:
    """Pandoc Markdown -> plain text, LaTeX kept as is: emphasis and escapes are dropped outside formulas."""
    out = []
    for i, part in enumerate(_MATH.split(text)):
        if i % 2:
            out.append(part)
            continue
        part = re.sub(r"\*{1,3}|(?<!\w)_{1,3}|_{1,3}(?!\w)", "", part)
        part = re.sub(r"\\([^\w\s])", r"\1", part)
        out.append(part.replace("\\\n", "\n"))
    return unicodedata.normalize("NFC", "".join(out))


def _clean_pandoc_markdown(md: str) -> str:
    md = re.sub(r"(^|\s)\\?\*(\s*[A-Fa-f]\s*[.)])", r"\1TOKENSTAR\2", md)  # keep the "*" of a right option
    lines = [line for line in md.splitlines() if not re.match(r"^\s*[-=|+:]{2,}(?:\s+[-=|+:]{2,})*\s*$", line)]
    text = "\n".join(lines).replace(r"\$", "$")

    def fix_math(match: re.Match[str]) -> str:
        s = re.sub(r"\\\\([a-zA-Z])", r"\\\1", match.group(0))
        return re.sub(r"\\([\^_{}\[\]|])", r"\1", s)

    text = re.sub(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", fix_math, text, flags=re.DOTALL)
    return _clean_markdown(text).replace("TOKENSTAR", "*")


def _docx_text(data: bytes) -> tuple[str, list[str]]:
    """Word -> text lines, formulas (OMML) as LaTeX through pandoc when it is installed, else python-docx."""
    warnings: list[str] = []
    try:
        import pypandoc

        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        try:
            markdown = pypandoc.convert_file(tmp_path, "markdown", extra_args=["--wrap=none"])
        finally:
            os.remove(tmp_path)
        if markdown and markdown.strip():
            return _clean_pandoc_markdown(markdown), warnings
    except Exception as exc:  # no pandoc binary, a file pandoc cannot read: the plain reader below
        log.info("pandoc could not read the Word file (%s); falling back to python-docx", exc)

    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # python-docx raises several unrelated types for a corrupt file
        raise BulkImportFileError("Không đọc được file Word. Hãy lưu lại dưới dạng .docx rồi thử lại.") from exc
    body = list(doc.element.body.iter())
    if any(el.tag.endswith(("oMath", "oMathPara")) for el in body):
        warnings.append(
            "File Word có công thức (OMML) mà chế độ đọc cơ bản không đọc được: hãy gõ công thức LaTeX giữa hai dấu $ "
            "hoặc dùng chức năng nhập đề bằng AI."
        )
    if any(el.tag.endswith(("drawing", "pict")) for el in body):
        warnings.append("File Word có hình ảnh: nhập theo mẫu không lấy được hình, hãy dùng chức năng nhập đề bằng AI.")
    lines: list[str] = []
    for child in doc.element.body.iterchildren():  # paragraphs and tables (2x2 option grids) in their order
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            lines.extend(Paragraph(child, doc).text.split("\n"))
        elif tag == "tbl":
            for row in Table(child, doc).rows:
                seen: set[int] = set()
                for cell in row.cells:
                    if id(cell._tc) in seen:  # merged cells repeat
                        continue
                    seen.add(id(cell._tc))
                    for p in cell.paragraphs:
                        lines.extend(p.text.split("\n"))
    return "\n".join(lines), warnings


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1258", errors="replace")


# --- Excel ---------------------------------------------------------------------------------------------------------

_HEADERS: dict[str, set[str]] = {
    "type": {"dạng", "loại", "dạng câu", "loại câu", "type"},
    "content": {"nội dung", "câu hỏi", "nội dung câu hỏi", "đề bài", "content", "question"},
    "answer": {"đáp án", "đáp án đúng", "answer", "correct"},
    "level": {"mức độ", "level", "difficulty"},
    "explanation": {"lời giải", "giải thích", "hướng dẫn giải", "lời giải chi tiết", "explanation"},
}
for _letter in LETTERS:
    _HEADERS[_letter] = {
        _letter.lower(), f"đáp án {_letter.lower()}", f"phương án {_letter.lower()}",
        f"lựa chọn {_letter.lower()}", f"ý {_letter.lower()}",
    }  # fmt: skip


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _nfc(str(value)).strip()


def _guess_type(choices: list[str], answer: str) -> str:
    if not choices:
        return SHORT_NUMERIC
    compact = answer.upper().strip(" .()")
    if len(compact) == 1 and compact in LETTERS:
        return SINGLE_CHOICE
    truths = parse_truths(answer)
    if truths and len(truths) == len(choices) and all(t is not None for t in truths):
        return CLUSTER_TRUE_FALSE
    return SINGLE_CHOICE


def parse_xlsx(data: bytes) -> list[ParsedImportQuestion]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise BulkImportFileError("Không đọc được file Excel. Hãy dùng định dạng .xlsx.") from exc
    try:
        rows = wb.worksheets[0].iter_rows(values_only=True)
        header = next(rows, None) or ()
        columns: dict[str, int] = {}
        for index, name in enumerate(header):
            key = _key(_cell(name))
            for field_name, aliases in _HEADERS.items():
                if key in aliases and field_name not in columns:
                    columns[field_name] = index
        if "content" not in columns:
            raise BulkImportFileError("Dòng đầu file Excel phải có cột “Nội dung” (xem file mẫu).")

        def get(row: tuple[Any, ...], name: str) -> str:
            i = columns.get(name)
            return _cell(row[i]) if i is not None and i < len(row) else ""

        questions: list[ParsedImportQuestion] = []
        for row_number, row in enumerate(rows, start=2):
            if not any(_cell(v) for v in row):
                continue
            q = ParsedImportQuestion(
                label=f"Dòng {row_number}", stem_text=get(row, "content"), explanation=get(row, "explanation")
            )
            choices = [get(row, letter) for letter in LETTERS]
            while choices and not choices[-1]:
                choices.pop()
            answer = get(row, "answer")
            type_text = get(row, "type")
            kind = parse_type(type_text) if type_text else _guess_type(choices, answer)
            if kind is None:
                q.errors.append(
                    f"Dạng câu “{type_text}” không hợp lệ (Trắc nghiệm / Đúng sai / Trả lời ngắn / Tự luận)."
                )
                kind = _guess_type(choices, answer)
            q.item_type = kind
            q.options = [] if kind in (SHORT_NUMERIC, ESSAY) else choices
            apply_answer(q, answer)
            if kind == ESSAY and (points := _ESSAY_POINTS.search(q.stem_text + " " + q.rubric)):
                q.max_points = float(points.group(1).replace(",", "."))
            if level_text := get(row, "level"):
                level = parse_difficulty(level_text)
                if level is None:
                    q.errors.append(f"Mức độ “{level_text}” không hợp lệ.")
                else:
                    q.difficulty_level = level
            questions.append(q)
        return questions
    finally:
        wb.close()


# --- entry point ---------------------------------------------------------------------------------------------------


def parse_bulk_import_file(filename: str, data: bytes) -> list[ParsedImportQuestion]:
    """Every question of the file with its own errors; raises `BulkImportFileError` when the file is unusable."""
    name = filename.lower()
    if len(data) > MAX_FILE_BYTES:
        raise BulkImportFileError(f"File quá lớn (tối đa {MAX_FILE_BYTES // (1024 * 1024)} MB).")
    file_warnings: list[str] = []
    if name.endswith(".xlsx"):
        questions = parse_xlsx(data)
    elif name.endswith(".docx"):
        text, file_warnings = _docx_text(data)
        questions = parse_text(text)
    elif name.endswith(".txt"):
        questions = parse_text(_decode(data))
    else:
        raise BulkImportFileError("Chỉ hỗ trợ file .xlsx, .docx hoặc .txt.")
    if not questions:
        raise BulkImportFileError(
            "Không tìm thấy câu hỏi nào. Mỗi câu cần bắt đầu bằng “Câu 1:”, “Câu 2:”… (xem file mẫu)."
        )
    if len(questions) > MAX_QUESTIONS:
        raise BulkImportFileError(f"File có {len(questions)} câu, vượt giới hạn {MAX_QUESTIONS} câu mỗi lần nhập.")
    for q in questions:
        q.errors += validate(q)
        q.warnings = [*file_warnings, *q.warnings]
    return questions


# --- downloadable templates (every sample imports cleanly as-is) -----------------------------------------------------

SAMPLE_QUESTIONS: list[dict[str, Any]] = [
    {
        "type": "Trắc nghiệm",
        "content": r"Đạo hàm của hàm số $y = x^3 - 3x$ là",
        "choices": ["$y' = 3x^2 - 3$", "$y' = 3x^2 + 3$", "$y' = x^2 - 3$", "$y' = 3x$"],
        "answer": "A",
        "level": "Nhận biết",
        "explanation": r"$y' = 3x^2 - 3$.",
    },
    {
        "type": "Trắc nghiệm",
        "content": r"Giá trị lớn nhất của hàm số $f(x) = -x^2 + 4$ trên $\mathbb{R}$ bằng",
        "choices": ["$2$", "$3$", "$4$", "$5$"],
        "answer": "C",
        "level": "Thông hiểu",
        "explanation": r"$f(x) \le 4$, dấu bằng khi $x = 0$.",
    },
    {
        "type": "Đúng sai",
        "content": r"Cho hàm số $y = x^2 - 4x + 3$.",
        "choices": [
            "Đồ thị hàm số cắt trục hoành tại hai điểm phân biệt.",
            r"Hàm số đồng biến trên $(-\infty; 2)$.",
            r"Giá trị nhỏ nhất của hàm số bằng $-1$.",
            r"Đồ thị hàm số đi qua điểm $(0; -3)$.",
        ],
        "answer": "Đ S Đ S",
        "level": "Thông hiểu",
        "explanation": r"$y = (x-1)(x-3)$, đỉnh $(2; -1)$, nghịch biến trên $(-\infty; 2)$, $y(0) = 3$.",
    },
    {
        "type": "Trả lời ngắn",
        "content": r"Phương trình $x^2 - 5x + 6 = 0$ có nghiệm lớn nhất bằng bao nhiêu?",
        "choices": [],
        "answer": "3",
        "level": "Vận dụng",
        "explanation": r"$x^2 - 5x + 6 = (x - 2)(x - 3)$.",
    },
]

TEXT_RULES = [
    "Mỗi câu bắt đầu bằng “Câu 1:”, “Câu 2:”… Nội dung có thể xuống nhiều dòng.",
    "Trắc nghiệm: các lựa chọn bắt đầu bằng “A.”, “B.”, “C.”, “D.” (tối đa 6 lựa chọn A–F), "
    "đáp án ghi “Đáp án: B” hoặc đặt dấu * trước lựa chọn đúng (VD: “*B. …”).",
    "Đúng/Sai: 4 ý viết chữ thường “a)”, “b)”, “c)”, “d)”, đáp án ghi “Đáp án: Đ S Đ S”.",
    "Trả lời ngắn: không có lựa chọn, chỉ cần dòng “Đáp án: 30” (số thập phân dùng dấu phẩy, tối đa 4 kí tự).",
    "Tự luận: ghi “Câu 5 (Tự luận): …”, dòng “Đáp án: …” là đáp án / thang điểm, ví dụ “(1 điểm)”.",
    "Có thể để nhiều lựa chọn / ý trên một dòng nếu cách nhau bằng phím Tab.",
    "Không bắt buộc: dòng “Mức độ: Nhận biết / Thông hiểu / Vận dụng / Vận dụng cao” và “Lời giải: …”.",
    "Công thức viết bằng LaTeX giữa hai dấu $, VD: $y = x^2$. File có công thức MathType nên dùng nhập đề bằng AI.",
]


def sample_text() -> str:
    lines: list[str] = []
    for i, q in enumerate(SAMPLE_QUESTIONS, start=1):
        lines.append(f"Câu {i}: {q['content']}")
        if q["type"] == "Đúng sai":
            lines += [f"{letter}) {c}" for letter, c in zip("abcd", q["choices"], strict=True)]
        elif i == 2:  # the one-line layout
            lines.append("\t".join(f"{letter}. {c}" for letter, c in zip("ABCD", q["choices"], strict=True)))
        else:
            lines += [f"{letter}. {c}" for letter, c in zip("ABCD", q["choices"], strict=False)]
        lines += [f"Đáp án: {q['answer']}", f"Mức độ: {q['level']}", f"Lời giải: {q['explanation']}", ""]
    return "\n".join(lines)


def sample_docx() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading("File mẫu nhập câu hỏi", level=1)
    for rule in TEXT_RULES:
        doc.add_paragraph(rule, style="List Bullet")
    doc.add_paragraph("")
    for line in sample_text().splitlines():
        doc.add_paragraph(line)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def sample_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Câu hỏi"
    ws.append(["Dạng", "Nội dung", "A", "B", "C", "D", "E", "F", "Đáp án", "Mức độ", "Lời giải"])
    for q in SAMPLE_QUESTIONS:
        choices = (q["choices"] + [""] * 6)[:6]
        ws.append([q["type"], q["content"], *choices, q["answer"], q["level"], q["explanation"]])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2563EB")
    widths = {"A": 14, "B": 60, "C": 18, "D": 18, "E": 18, "F": 18, "G": 8, "H": 8, "I": 12, "J": 14, "K": 50}
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("Hướng dẫn")
    for line in [
        "Chỉ sheet đầu tiên được đọc. Giữ nguyên dòng tiêu đề.",
        "Cột “Dạng”: Trắc nghiệm / Đúng sai / Trả lời ngắn / Tự luận (để trống thì hệ thống tự đoán).",
        "Cột “Nội dung”: nội dung câu hỏi (bắt buộc). Công thức LaTeX đặt giữa hai dấu $.",
        "Trắc nghiệm: cột A–F là các lựa chọn (ít nhất 2); “Đáp án” là một chữ cái A–F.",
        "Đúng sai: cột A–D là 4 ý a, b, c, d; “Đáp án” ghi Đ/S cho từng ý, VD: Đ S Đ S.",
        "Trả lời ngắn: bỏ trống A–F; “Đáp án” là một con số (tối đa 4 kí tự, dấu phẩy thập phân).",
        "Tự luận: bỏ trống A–F; “Đáp án” là đáp án / thang điểm, ghi “(2 điểm)” để đặt điểm tối đa.",
        "Cột “Mức độ” (không bắt buộc): Nhận biết / Thông hiểu / Vận dụng / Vận dụng cao.",
        "Cột “Lời giải” (không bắt buộc): hiện cho học sinh sau khi nộp bài.",
    ]:
        guide.append([line])
    guide.column_dimensions["A"].width = 110
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


TEMPLATE_MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8",
}


def bulk_import_template(kind: str) -> bytes:
    """The sample file of the kind (`xlsx`, `docx`, `txt`)."""
    if kind == "xlsx":
        return sample_xlsx()
    if kind == "docx":
        return sample_docx()
    if kind == "txt":
        return sample_text().encode("utf-8")
    raise BulkImportFileError(f"unknown template kind: {kind}")
