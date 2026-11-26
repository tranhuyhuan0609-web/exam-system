"""Deterministic PDF exam question, figure-box, table, and solution extractor for V11.3 parsers."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from app.infrastructure.pdf_engine import (
    PDFEngineAdapter,
    PDFEngineError,
    PDFPasswordRequired,
    Rect,
    TextLine,
    cluster_rects,
)
from app.modules.parsers.internal.tcvn3 import looks_like_tcvn3, repair_tcvn3_text

# Strict Roman numeral tokens (uppercase only) + Arabic numbers so normal prose like "Câu vì" never splits.
_ROMAN_NUMERALS: dict[str, int] = {
    "I": 1,
    "II": 2,
    "III": 3,
    "IV": 4,
    "V": 5,
    "VI": 6,
    "VII": 7,
    "VIII": 8,
    "IX": 9,
    "X": 10,
    "XI": 11,
    "XII": 12,
    "XIII": 13,
    "XIV": 14,
    "XV": 15,
    "XVI": 16,
    "XVII": 17,
    "XVIII": 18,
    "XIX": 19,
    "XX": 20,
}

_QUESTION_START_RE = re.compile(
    r"^\s*(?:(Câu|Cau|Bài|Bai|Question)\s+"
    r"(?:(\d{1,3})|(I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII|XIII|XIV|XV|XVI|XVII|XVIII|XIX|XX)))\b"
    r"\s*(?:([\.:\)\-–])|(?=\s*\(\s*\d|\s*$|\s+[A-ZÀ-Ỹ0-9\[]))(.*)$",
)
_SECTION_HEADER_RE = re.compile(
    # `Phần II.` / `PHẦN 2:`; never a wrapped line that starts with "phần của ..." (the number is Roman capitals/digits)
    r"^\s*(?:PHẦN|PHAN|PART|Phần|Phan|Part)\s+([IVXLC]+|\d+)(?![A-Za-zÀ-ỹ])\s*[\.:\-–]?\s*(.*)$"
)
_STUDY_EXERCISE_ZONE_RE = re.compile(
    r"^\s*(?:[A-Z]\.\s*)?(?:BÀI\s+TẬP\s+(?:TỰ\s+LUẬN|TRẮC\s+NGHIỆM|RÈN\s+LUYỆN|VẬN\s+DỤNG|LUYỆN\s+TẬP)|"
    r"[IVX]+\s*(?:\.|[-–])\s*(?:BÀI\s+TẬP\s+(?:VÍ\s+DỤ|RÈN\s+LUYỆN|VẬN\s+DỤNG|LUYỆN\s+TẬP|TỰ\s+LUẬN|TRẮC\s+NGHIỆM)|"
    r"ĐỀ\s+(?:KIỂM\s+TRA|ÔN\s+TẬP|LUYỆN\s+TẬP)).*|"
    r"[IVX]*\d+\.\s*Trắc\s+nghiệm\s+(?:nhiều\s+lựa\s+chọn|đúng[\s/]*sai|trả\s+lời\s+ngắn).*|"
    r"(?:Bài\s+tập\s+)?Dạng\s+\d+(?:\.\d+)?\s*[:.\-–].*)$",
    re.IGNORECASE,
)
_SUBTOPIC_DANG_RE = re.compile(
    r"^\s*(?:Bài\s+tập\s+)?(Dạng\s+\d+(?:\.\d+)?)\s*[:.\-–]?\s*(.*)$",
    re.IGNORECASE,
)
_THEORY_BOUNDARY_RE = re.compile(
    r"^\s*(?:Chủ\s+đề\s+\d+(?:\.\d+)?\b|[A-Z]\.\s*(?:TÓM\s+TẮT\s+LÝ\s+THUYẾT|KIẾN\s+THỨC\s+CẦN\s+NHỚ|LÝ\s+THUYẾT)|"
    r"[IVX]+\.\s*(?:KIẾN\s+THỨC\s+CẦN\s+NHỚ|CÔNG\s+THỨC\s+NHANH)|PHƯƠNG\s+PHÁP\s+GIẢI)\b",
    re.IGNORECASE,
)
_TF_HEADER_LINE_RE = re.compile(
    r"^\s*[IVX]*2\.\s*Trắc\s+nghiệm\s+đúng[\s/]*sai\b|^\s*PHẦN\s+II\b.*đúng",
    re.IGNORECASE,
)
_SHORT_HEADER_LINE_RE = re.compile(
    r"^\s*[IVX]*3\.\s*Trắc\s+nghiệm\s+trả\s+lời\s+ngắn\b|^\s*PHẦN\s+III\b.*trả\s+lời\s+ngắn",
    re.IGNORECASE,
)
_ANSWER_BLOCK_RE = re.compile(
    r"^\s*(?:BẢNG\s+ĐÁP\s+ÁN|BANG\s+DAP\s+AN|ĐÁP\s+ÁN(?:\s+(?:THAM\s+KHẢO|CHI\s+TIẾT|CHÍNH\s+THỨC))?|"
    r"DAP\s+AN|HƯỚNG\s+DẪN\s+CHẤM(?:\s+CHI\s+TIẾT)?|BÀI\s+GIẢI)\s*[:\-–.]?\s*$",
    re.IGNORECASE,
)
_INLINE_ANSWER_LINE_RE = re.compile(
    r"^\s*(?:\[\s*)?(?:Đáp\s*án|Dap\s*an|Key)\s*[:=]\s*([A-D]|[ĐS]{4}|[TF]{4}|-?\d+(?:[.,]\d+)?)\s*(?:\])?\.?\s*$",
    re.IGNORECASE,
)
_ANSWER_PAIR_RE = re.compile(
    r"(?:(?:Câu|Cau|Bài|Bai)?\s*(\d{1,3})\s*[\.:\)\-–]\s*([A-D]|[ĐS]{4}|[TF]{4}|-?\d+(?:[.,]\d+)?))",
    re.IGNORECASE,
)
_END_EXAM_RE = re.compile(
    r"^\s*[-—_=•*]{3,}\s*(?:HẾT|HET)\s*[-—_=•*]{3,}\s*$|^\s*HẾT\s*$",
    re.IGNORECASE,
)
_HEADER_WATERMARK_RE = re.compile(
    r"^\s*(?:PRO\s*:\s*admin@|(?:Trang|Page)\s+\d+(?:\s*(?:/|of)\s*\d+)?\s*$|GV\.\s*Phan\s+Nhật\s+Linh|SĐT\s*:\s*0\d+|TikTok\s*@\S+)",
    re.IGNORECASE,
)
_EXAM_BOILERPLATE_RE = re.compile(
    r"^\s*(?:MÔN\s*:\s*[A-ZÀ-Ỹ0-9\s\-]{2,40}$|Thời\s+gian\s+làm\s+bài\s*:.*|"
    r"Họ(?:\s*,|\s+và)?\s+tên\s+(?:thí\s+sinh|học\s+sinh)\s*:.*|"
    r"Lớp\s*:\s*[\.\u2026_\s\-]*$|Số\s+báo\s+danh\s*:\s*[\.\u2026_\s\-]*$|"
    r"Mã\s+đề(?:\s+thi)?\s*[:.]?\s*(?:\d{2,4}|[\.\u2026_\s]*)$|"
    r"Đề\s+(?:thi\s+)?gồm\s+(?:có\s+)?\d+\s+trang.*)",
    re.IGNORECASE,
)
_STIMULUS_RANGE_RE = re.compile(
    r"^\s*(?:Dữ\s+liệu(?:\s+dùng)?(?:\s+cho)?|"
    r"Dùng\s+(?:thông\s+tin|dữ\s+liệu)\s+(?:sau\s+)?(?:cho|để\s+trả\s+lời)|"
    r"Sử\s+dụng\s+(?:các\s+)?(?:thông\s+tin|dữ\s+liệu)\s+(?:sau\s+)?cho|"
    r"Thông\s+tin\s+(?:chung\s+)?cho)\s+"
    r"(?:các\s+)?[Cc]âu\s*(\d{1,3})\s*(?:[-–—,\s]+|và|&|đến)\s*(?:[Cc]âu\s*)?(\d{1,3})\s*[:.\-–]?\s*(.*)$",
    re.IGNORECASE,
)
_SHORT_BOX_LINE_RE = re.compile(
    r"^\s*(?:Đáp\s*án|Dap\s*an)\s*:\s*(-?(?:[\d,\.\-−]\s*){1,16})$",
    re.IGNORECASE,
)
_OFFICIAL_HEADER_MARKER_RE = re.compile(r"(?:KỲ\s+THI|ĐỀ\s+CHÍNH\s+THỨC|TRẠI\s+HÈ|SỞ\s+GIÁO\s+DỤC)", re.I)
_POINTS_RE = re.compile(r"\(\s*(\d+(?:[.,]\d+)?)\s*(?:điểm|diem|pt|pts)\s*\)", re.IGNORECASE)
_MCQ_OPTION_SPLIT_RE = re.compile(r"(?:^|(?<=[\s\.\)\]\}]))([A-D])\s*[\.\)](?=\s|$)")
_MCQ_OPTION_TIGHT_RE = re.compile(r"(?:^|(?<=[\s\.\)\]\}]))([A-D])[\.\)](?=\s|$)")
_SOLUTION_HEAD_RE = re.compile(
    r"^\s*(?:Lời\s+giải(?:\s+chi\s+tiết)?|Hướng\s+dẫn(?:\s+giải)?|HD)\s*[:.]?\s*$",
    re.IGNORECASE,
)
_INLINE_SOLUTION_SPLIT_RE = re.compile(
    r"\s+(?:Hướng\s+dẫn(?:\s+giải)?|Lời\s+giải(?:\s+chi\s+tiết)?)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_INLINE_SECTION_SPLIT_RE = re.compile(
    r"\s+(?=(?:Chủ\s+đề\s+\d+(?:\.\d+)?\.\s+|[IVX]*[123]\.\s*Trắc\s+nghiệm\s+"
    r"(?:nhiều\s+lựa\s+chọn|đúng[\s/]*sai|trả\s+lời\s+ngắn)\b|"
    r"(?:BÀI\s+TẬP\s+(?:TỰ\s+LUẬN|TRẮC\s+NGHIỆM|VẬN\s+DỤNG)|DẠNG\s+\d+(?:\.\d+)?\s*[:.\-–])))",
    re.IGNORECASE,
)
_FILLED_ANSWER_RE = re.compile(r"[\d\s,.\-−/]{1,16}")  # the digits written in the answer boxes: "0 , 9 7"
_TF_VERDICT_RE = re.compile(r"^\s*([a-d])\)\s*(Đúng|Sai)\b", re.IGNORECASE)
_CHOSEN_OPTION_RE = re.compile(r"(?:\bChọn|Đáp\s*án(?:\s+đúng)?(?:\s+là)?)\s*[:\-]?\s*([A-D])\b")
_ANSWER_BOX_RE = re.compile(r"^\s*Đáp\s*án\s*:\s*$")  # the empty box under a short-answer question, not a key
_TF_SUB_RE = re.compile(r"^\s*([a-d])\)\s+(.+)$")
_ESSAY_NUMBERED_SUB_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)?[.)]|[a-d]\.)\s+")
_NUMERIC_ONLY_RE = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")
_FIG_CAPTION_SHORT_RE = re.compile(
    r"^(?:Hình(?:\s+vẽ)?\s*\d*[a-z]?|[A-Za-zÀ-ỹ0-9'°\(\)/,\.\-\+=\s]{1,18})$",
    re.IGNORECASE,
)

# Private-Use-Area symbols emitted by legacy Word Symbol / MT Extra fonts.
_SYMBOL_PUA_MAP: dict[str, str] = {
    "\uf061": "α",
    "\uf062": "β",
    "\uf063": "χ",
    "\uf064": "δ",
    "\uf065": "ε",
    "\uf066": "φ",
    "\uf067": "γ",
    "\uf068": "η",
    "\uf06a": "φ",
    "\uf06b": "κ",
    "\uf06c": "λ",
    "\uf06d": "μ",
    "\uf06e": "ν",
    "\uf070": "π",
    "\uf071": "θ",
    "\uf072": "ρ",
    "\uf073": "σ",
    "\uf074": "τ",
    "\uf077": "ω",
    "\uf044": "Δ",
    "\uf057": "Ω",
    "\uf0a5": "∞",
    "\uf0a3": "≤",
    "\uf0b3": "≥",
    "\uf0b9": "≠",
    "\uf0bb": "≈",
    "\uf0b1": "±",
    "\uf0b4": "×",
    "\uf0b8": "÷",
    "\uf0ae": "→",
    "\uf0de": "⇒",
    "\uf0db": "⇔",
    "\uf0d6": "√",
    "\uf0b0": "°",
    "\uf02d": "−",
    "\uf03d": "=",
    "\uf02b": "+",
    "\uf03c": "<",
    "\uf03e": ">",
    # more of the Symbol / MT Extra repertoire that Word equations print (prime, integral, sets, logic, arrows)
    "\uf0a2": "\u2032",
    "\uf0b2": "\u2033",
    "\uf0b6": "\u2202",
    "\uf0b7": "\u2022",
    "\uf0c5": "\u2297",
    "\uf0c6": "\u2205",
    "\uf0c7": "\u2229",
    "\uf0c8": "\u222a",
    "\uf0c9": "\u2283",
    "\uf0ca": "\u2287",
    "\uf0cb": "\u2284",
    "\uf0cc": "\u2282",
    "\uf0cd": "\u2286",
    "\uf0ce": "\u2208",
    "\uf0cf": "\u2209",
    "\uf0d0": "\u2220",
    "\uf0d1": "\u2207",
    "\uf0d5": "\u220f",
    "\uf0d7": "\u22c5",
    "\uf0d8": "\u00ac",
    "\uf0d9": "\u2227",
    "\uf0da": "\u2228",
    "\uf0e5": "\u2211",
    "\uf0f2": "\u222b",
    "\uf0ab": "\u2194",
    "\uf0ac": "\u2190",
    "\uf0ad": "\u2191",
    "\uf0af": "\u2193",
    "\uf0dc": "\u21d0",
    "\uf0dd": "\u21d1",
    "\uf0df": "\u21d3",
    "\uf022": "\u2200",
    "\uf024": "\u2203",
    "\uf05b": "[",
    "\uf05d": "]",
    "\uf07b": "{",
    "\uf07d": "}",
    "\uf07c": "|",
    # the pieces a tall bracket or brace is drawn from carry no text of their own
    **{chr(code): "" for code in (*range(0xF0E6, 0xF0F0), *range(0xF0F6, 0xF0FF))},
}

# Unmistakable TCVN3 markers (characters outside standard UTF-8 Vietnamese words) and absence of UTF-8 Vietnamese accents.  # noqa: E501
_TCVN3_TRIGGER_RE = re.compile(
    r"(?:ÑEÀ|KIEÅM|®|[\u00b5-\u00b9\u00a8\u00a9\u00ab\u00ac\u00ae\u00df\u00e4-\u00f9\u00fb\u00fe])"
)  # noqa: E501
_UTF8_VIET_LOWER_RE = re.compile(r"[àáâãèéêìíòóôõùúýăđĩũơư\u1ea0-\u1ef9]")
_TCVN3_DIGRAPH_MAP: dict[str, str] = {
    "ÑEÀ": "ĐỀ",
    "KIEÅM": "KIỂM",
    "EÀ": "Ề",
    "EÅ": "Ể",
    "EÁ": "Ế",
    "EÄ": "Ệ",
    "EÃ": "Ễ",
    "AØ": "À",
    "AÙ": "Á",
    "AÛ": "Ả",
    "AÕ": "Ã",
    "AÏ": "Ạ",
    "AÂ": "Â",
    "OÂ": "Ô",
    "Ñ": "Đ",
    "®": "đ",
    "¸": "á",
    "µ": "à",
    "¶": "ả",
    "·": "ã",
    "¹": "ạ",
    "¨": "ă",
    "¾": "ắ",
    "»": "ằ",
    "¼": "ẳ",
    "½": "ẵ",
    "Æ": "ặ",
    "©": "â",
    "Ê": "ấ",
    "Ç": "ầ",
    "È": "ẩ",
    "É": "ẫ",
    "Ë": "ậ",
    "Ð": "é",
    "Ì": "è",
    "Î": "ẻ",
    "Ï": "ẽ",
    "Õ": "í",
    "×": "ì",
    "Ø": "ỉ",
    "Ü": "ĩ",
    "Þ": "ị",
    "ã": "ó",
    "ß": "ò",
    "á": "ỏ",
    "â": "õ",
    "ä": "ọ",
    "«": "ô",
    "è": "ố",
    "å": "ồ",
    "æ": "ổ",
    "ç": "ỗ",
    "é": "ộ",
    "¬": "ơ",
    "í": "ớ",
    "ê": "ờ",
    "ë": "ở",
    "ì": "ỡ",
    "î": "ợ",
    "ó": "ú",
    "ï": "ù",
    "ñ": "ủ",
    "ò": "ũ",
    "ô": "ụ",
    "\xad": "ư",
    "ø": "ứ",
    "õ": "ừ",
    "ö": "ử",
    "÷": "ữ",
    "ù": "ự",
    "ý": "ý",
    "ú": "ỳ",
    "û": "ỷ",
    "ü": "ỹ",
    "þ": "ỵ",
}
_TCVN3_SINGLE_PASS_RE = re.compile("|".join(re.escape(k) for k in sorted(_TCVN3_DIGRAPH_MAP, key=len, reverse=True)))


def _normalize_line_text(text: str) -> str:
    if not text:
        return ""
    for pua, repl in _SYMBOL_PUA_MAP.items():
        if pua in text:
            text = text.replace(pua, repl)
    text = re.sub(r"[\uf000-\uf0ff]", "", text)  # a Symbol-font glyph the map does not know: a box in the stem is worse
    text = text.replace("\xa0", " ").replace("\u200b", "")
    if not _UTF8_VIET_LOWER_RE.search(text) and _TCVN3_TRIGGER_RE.search(text):
        text = _TCVN3_SINGLE_PASS_RE.sub(lambda m: _TCVN3_DIGRAPH_MAP[m.group(0)], text)
    elif looks_like_tcvn3(text):  # TCVN3 (ABC) proper: ".VnTime" papers read as Latin-1 ("®iÖn trë")
        text = repair_tcvn3_text(text)
    text = unicodedata.normalize("NFC", text)
    return re.sub(r"[ \t]+", " ", text).strip()


_THEORY_CREDIT_LINE_RE = re.compile(
    r"^\s*(?:TikTok\s*@?\S*|Facebook\s*:.*|Group\s*:.*|Biên\s*soạn\s*:.*|GV\s*[:.].*|Giáo\s*viên\s*soạn.*|"
    r"(?:Page|Trang)\s+\d+(?:\s*(?:/|of)\s*\d+)?)\s*$",
    re.IGNORECASE,
)


def normalize_document_text(text: str) -> str:
    """Repair legacy Symbol PUA glyphs and TCVN3 text line-by-line while dropping watermark/credit noise."""
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for raw_line in text.replace("\r\n", "\n").splitlines():
        line = _normalize_line_text(raw_line)
        if not line:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        if _HEADER_WATERMARK_RE.match(line) or _THEORY_CREDIT_LINE_RE.match(line):
            continue
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


_PUNCT_ONLY_OPTION_RE = re.compile(r"[\s.…,_/\\-]+")
_TF_TABLE_ROW_RE = re.compile(r"^\s*([a-d])[).]\s*(.*)$", re.IGNORECASE)
_TABLE_BOUNDARY_CELL_RE = re.compile(
    r"^\s*(?:[IVX]*[123]\.\s*Trắc\s+nghiệm\s+|Chủ\s+đề\s+\d+\.|Câu\s+\d+\s*[.:]|Đáp\s*án\s*:)",
    re.IGNORECASE,
)


_TF_VERDICT_CELL_RE = re.compile(r"^(?:Đ|D|S|ĐÚNG|SAI|X|✓)$", re.IGNORECASE)


def _parse_tf_table_full(
    md_text: str,
    *,
    allow_partial: bool = False,
) -> tuple[dict[str, str], str | None, list[str]] | None:
    """Extract `({a..d: statement}, verdict_str_or_none, trailing_non_tf_lines)` from a Markdown table."""
    lines = [ln.strip() for ln in md_text.splitlines() if ln.strip().startswith("|")]
    min_lines = 1 if allow_partial else 4
    if len(lines) < min_lines:
        return None
    header_cells = [c.strip().lower() for c in lines[0].strip("|").split("|")]
    has_tf_header = any(
        k in c for c in header_cells for k in ("đúng", "sai", "khẳng định", "mệnh đề", "phát biểu", "nội dung")
    )
    dung_idx = next((idx for idx, c in enumerate(header_cells) if "đúng" in c), None)
    sai_idx = next((idx for idx, c in enumerate(header_cells) if "sai" in c), None)

    found: dict[str, str] = {}
    verdicts: dict[str, str] = {}
    trailing: list[str] = []
    in_trailing = False

    start_idx = 1 if has_tf_header else 0
    for ln in lines[start_idx:]:
        if set(ln.replace("|", "").replace("-", "").replace(":", "").replace(" ", "")) == set():
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if not cells:
            continue
        joined_row = " ".join(c for c in cells if c).strip()
        if in_trailing or (set(found) == {"a", "b", "c", "d"} and _TABLE_BOUNDARY_CELL_RE.match(joined_row)):
            in_trailing = True
            if joined_row:
                trailing.append(joined_row)
            continue

        matched_key: str | None = None
        body = ""
        verdict_cols = {i for i in (dung_idx, sai_idx) if i is not None}
        for idx, cell in enumerate(cells):
            m = _TF_TABLE_ROW_RE.match(cell)
            bare_m = (
                re.fullmatch(r"([a-d])", cell, re.IGNORECASE)
                if m is None and idx <= 1 and (has_tf_header or len(cells) >= 3)
                else None
            )
            if m is not None or bare_m is not None:
                matched_key = (m.group(1) if m is not None else bare_m.group(1)).lower()
                body = m.group(2).strip() if m is not None else ""
                if not body:
                    for next_idx in range(idx + 1, len(cells)):
                        if next_idx in verdict_cols:
                            continue
                        cand = cells[next_idx].strip()
                        if not cand:
                            continue
                        if not _TF_VERDICT_CELL_RE.fullmatch(cand):
                            body = cand
                        break
                break
        if matched_key is None:
            continue

        if body and not _PUNCT_ONLY_OPTION_RE.fullmatch(body) and not _TF_VERDICT_CELL_RE.fullmatch(body):
            dup_prefix = re.match(rf"^\s*{re.escape(matched_key)}[).]\s+(.+)$", body, re.IGNORECASE)
            if dup_prefix:
                body = dup_prefix.group(1).strip()
            found[matched_key] = body
        elif has_tf_header or allow_partial:
            # Do not treat pure 2-col Đ/S answer-key tables (`| a | S |`) as statement text
            if not any(_TF_VERDICT_CELL_RE.fullmatch(c.strip()) for c in cells[1:] if c.strip()):
                found[matched_key] = UNREADABLE_OPTION

        # Extract printed Đ / S verdict if present in Đúng/Sai columns or trailing short cells.
        if dung_idx is not None and dung_idx < len(cells) and cells[dung_idx].strip().upper() in ("Đ", "D", "X", "✓"):
            verdicts[matched_key] = "Đ"
        elif sai_idx is not None and sai_idx < len(cells) and cells[sai_idx].strip().upper() in ("S", "X", "✓"):
            verdicts[matched_key] = "S"
        else:
            for extra in cells[1:]:
                up = extra.strip().upper()
                if up in ("Đ", "S"):
                    verdicts[matched_key] = up
                    break

    has_real_stmt = any(
        v != UNREADABLE_OPTION and len(v) >= 2 and not _TF_VERDICT_CELL_RE.fullmatch(v)
        for v in found.values()
    )
    if not has_real_stmt:
        return None
    if set(found) == {"a", "b", "c", "d"} and (has_tf_header or len(lines) >= 5):
        verdict_str = "".join(verdicts[k] for k in "abcd") if set(verdicts) == {"a", "b", "c", "d"} else None
        return found, verdict_str, trailing
    if allow_partial and found and set(found) <= {"a", "b", "c", "d"} and (has_tf_header or len(header_cells) >= 2):
        return found, None, trailing
    return None


def _parse_tf_table(md_text: str) -> dict[str, str] | None:
    """Extract `{a..d: statement}` from a Markdown `| Khẳng định | Đúng | Sai |` table if all 4 exist."""
    parsed = _parse_tf_table_full(md_text)
    return parsed[0] if parsed is not None else None


@dataclass(frozen=True, slots=True)
class ExtractedPageMetric:
    page_no: int
    width_pt: float
    height_pt: float
    heading: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_no": self.page_no,
            "width_pt": self.width_pt,
            "height_pt": self.height_pt,
            "heading": self.heading,
        }


@dataclass(frozen=True, slots=True)
class ExtractedQuestionDraft:
    question_no: int
    page_number: int
    points: float
    item_type: str
    stem_md: str
    options_md: tuple[str, ...]
    paired_answer: str | None
    bbox_json: dict[str, Any]
    original_question_label: str
    section_code: str = "PART_I"
    section_title: str = "Phần câu hỏi trích xuất"
    figure_bboxes: tuple[dict[str, Any], ...] = ()
    solution_md: str | None = None
    explicit_points: bool = False
    subtopic_title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "question_no": self.question_no,
            "page_number": self.page_number,
            "points": self.points,
            "item_type": self.item_type,
            "stem_md": self.stem_md,
            "options_md": list(self.options_md),
            "paired_answer": self.paired_answer,
            "bbox_json": dict(self.bbox_json),
            "original_question_label": self.original_question_label,
        }
        if self.figure_bboxes:
            payload["figure_bboxes"] = [dict(fb) for fb in self.figure_bboxes]
        if self.solution_md:
            payload["solution_md"] = self.solution_md
        return payload


@dataclass(frozen=True, slots=True)
class ExtractedSectionDraft:
    section_code: str
    title: str
    questions: tuple[ExtractedQuestionDraft, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_code": self.section_code,
            "title": self.title,
            "questions": [q.to_dict() for q in self.questions],
        }


@dataclass(frozen=True, slots=True)
class PdfExtractionArtifact:
    pages: tuple[ExtractedPageMetric, ...]
    sections: tuple[ExtractedSectionDraft, ...]
    raw_line_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": [p.to_dict() for p in self.pages],
            "sections": [s.to_dict() for s in self.sections],
            "raw_line_count": self.raw_line_count,
        }


@dataclass
class _WorkingQuestion:
    question_no: int
    source_qno: int
    label: str
    section_idx: int
    section_code: str
    section_title: str
    page_number: int
    page_width: float
    page_height: float
    points: float | None
    stem_lines: list[str]
    options_by_key: dict[str, str]
    option_order: list[str]
    tf_by_key: dict[str, str]
    paired_answer: str | None
    primary_rects: list[Rect]
    figure_rects: list[tuple[int, Rect]]
    has_numbered_subparts: bool = False
    is_study_exercise_zone: bool = False
    has_answer_box: bool = False
    in_solution: bool = False
    solution_lines: list[str] = field(default_factory=list)
    underlined_keys: set[str] = field(default_factory=set)
    subtopic_title: str | None = None
    tf_from_table: bool = False
    has_extra_subparts: bool = False


@dataclass(frozen=True, slots=True)
class _PageGraphic:
    tag: str
    rect: Rect


@dataclass(frozen=True, slots=True)
class _RowItem:
    y0: float
    y1: float
    x0: float
    x1: float
    text: str
    rect: Rect
    is_table: bool = False
    underlined: tuple[str, ...] = ()  # option letters underlined on this row: the key a solution file marks


def _is_page_frame(rect: Rect, page_w: float, page_h: float) -> bool:
    return rect.width > page_w * 0.80 and rect.height > page_h * 0.72


def _is_running_band(rect: Rect, page_w: float, page_h: float) -> bool:
    return rect.width >= page_w * 0.85 and (rect.y1 <= page_h * 0.14 or rect.y0 >= page_h * 0.86)


def _merge_overlapping_rects(rects: list[Rect], pad: float = 10.0) -> list[Rect]:
    if not rects:
        return []
    merged: list[Rect] = []
    # Run greedy fixed-point pass so chained intersecting rects collapse cleanly.
    pending = sorted(rects, key=lambda r: (r.y0, r.x0))
    while pending:
        cur = pending.pop(0)
        changed = True
        while changed:
            changed = False
            rest: list[Rect] = []
            expanded = cur.expanded(pad)
            for other in pending:
                if expanded.intersects(other):
                    cur = cur.union(other)
                    expanded = cur.expanded(pad)
                    changed = True
                else:
                    rest.append(other)
            pending = rest
        merged.append(cur)
    return sorted(merged, key=lambda r: (r.y0, r.x0))


def _is_real_text_table(table: Any) -> bool:
    rows = getattr(table, "rows", ()) or ()
    if len(rows) < 2:
        return False
    # True multi-column data tables must have at least 2 rows with >= 2 populated distinct columns.
    multi_col_rows = 0
    for r in rows:
        populated_cols = sum(1 for cell in r if (cell or "").strip())
        if populated_cols >= 2:
            multi_col_rows += 1
    if multi_col_rows < 2:
        return False
    preview = " ".join((cell or "").strip() for r in rows[:2] for cell in r)
    return not (len(rows) <= 3 and _OFFICIAL_HEADER_MARKER_RE.search(preview))


def _table_to_markdown(rows: tuple[tuple[str | None, ...], ...]) -> list[str]:
    clean_rows: list[list[str]] = []
    for row in rows:
        cleaned = [_normalize_line_text((c or "").replace("\n", " ")) for c in row]
        if any(cleaned):
            clean_rows.append(cleaned)
    if not clean_rows:
        return []
    width = max(len(r) for r in clean_rows)
    if width < 2:
        return []
    padded = [r + [""] * (width - len(r)) for r in clean_rows]
    # Drop dead spacer columns that are completely empty across every row (including header).
    keep_cols = [c_idx for c_idx in range(width) if any(row[c_idx].strip() for row in padded)]
    if len(keep_cols) >= 2:
        padded = [[row[c_idx] for c_idx in keep_cols] for row in padded]
        width = len(keep_cols)
    elif len(keep_cols) == 1:
        # 1 populated column: still preserve table row text cleanly without empty pipe columns
        padded = [[row[keep_cols[0]]] for row in padded]
        width = 1
    md = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    for padded_row in padded[1:]:
        md.append("| " + " | ".join(padded_row) + " |")
    return md


def _is_tf_fragment_table(table: Any) -> bool:
    """True for T/F tables or 1-row overflow fragments from a page-split `Khẳng định | Đúng | Sai` table."""
    rows = getattr(table, "rows", ()) or ()
    if not rows:
        return False
    for r in rows:
        joined = " ".join((c or "").strip().lower() for c in r if c)
        if any(k in joined for k in ("khẳng định", "mệnh đề", "phát biểu", "nội dung")) and (
            "đúng" in joined or "sai" in joined
        ):
            return True
        if len(r) >= 3:
            for c in r[:2]:
                if re.match(r"^\s*[a-d](?:[).]\s*|\s*$)", (c or "").strip(), re.IGNORECASE):
                    return True
        if len(r) >= 4 and len(rows) <= 2:
            if any((c or "").strip() for c in r[:2]) and all(
                (c or "").strip().upper() in ("", "Đ", "D", "S", "X", "✓") for c in r[-2:]
            ):
                return True
    return False


def _drawing_on_table(dr: Rect, tr: Rect) -> bool:
    """True if a drawing (even a 0-width or 0-height grid line whose area is 0) sits on/inside `tr`."""
    if dr.overlap_ratio(tr) >= 0.55:
        return True
    hx = max(0.0, min(dr.x1, tr.x1) - max(dr.x0, tr.x0))
    vy = max(0.0, min(dr.y1, tr.y1) - max(dr.y0, tr.y0))
    h_ok = hx >= 0.60 * dr.width if dr.width > 0.5 else (tr.x0 <= dr.x0 <= tr.x1)
    v_ok = vy >= 0.60 * dr.height if dr.height > 0.5 else (tr.y0 <= dr.y0 <= tr.y1)
    return h_ok and v_ok


def _detect_page_graphics(
    pdf: PDFEngineAdapter,
    page_idx: int,
    *,
    has_official_header_p1: bool,
    table_rects: list[Rect],
    page_lines: tuple[TextLine, ...] | list[TextLine] = (),
) -> tuple[list[_PageGraphic], list[Rect]]:
    w, h = pdf.page_size(page_idx)
    norm_lines: list[tuple[Rect, str]] = [
        (ln.rect, _normalize_line_text(ln.text))
        for ln in page_lines
    ]
    raw_rasters = [
        im.rect
        for im in pdf.images(page_idx)
        if im.rect.width >= 30.0 and im.rect.height >= 26.0 and not _is_page_frame(im.rect, w, h)
    ]
    rasters: list[Rect] = []
    for rr in raw_rasters:
        # Word/PDF exams sometimes embed a screenshot covering both a BBT/graph AND an adjacent
        # table (top or bottom) or embedded stem prompt line: trim away table/prompt bands cleanly.
        trimmed: Rect | None = rr
        for tr in table_rects:
            if trimmed is None:
                break
            hx0 = max(trimmed.x0, tr.x0)
            hx1 = min(trimmed.x1, tr.x1)
            covers_width = hx1 > hx0 and (hx1 - hx0) >= 0.70 * max(1.0, tr.width)
            if not covers_width:
                continue
            # Bottom table swallowed by the raster screenshot -> trim bottom above table header.
            if trimmed.y0 <= tr.y0 + 12.0 and trimmed.y1 >= tr.y1 - 24.0:
                if tr.y0 - trimmed.y0 >= 40.0:
                    trimmed = Rect(trimmed.x0, trimmed.y0, trimmed.x1, min(trimmed.y1, tr.y0 - 4.0))
                else:
                    trimmed = None
            # Top table row (e.g. previous question's d) row) above diagram -> trim top below tr.y1.
            elif tr.y0 < trimmed.y0 < tr.y1 and trimmed.y1 - tr.y1 >= 36.0:
                trimmed = Rect(trimmed.x0, max(trimmed.y0, tr.y1 + 2.0), trimmed.x1, trimmed.y1)
        if trimmed is not None and norm_lines:
            # Trim embedded stem prompt line ("Câu 2: Cho hàm số bậc ba...") sitting inside top band of screenshot.
            for lrect, ltxt in norm_lines:
                lcx = (lrect.x0 + lrect.x1) / 2.0
                lcy = (lrect.y0 + lrect.y1) / 2.0
                if (
                    trimmed.x0 - 40.0 <= lcx <= trimmed.x1 + 40.0
                    and trimmed.y0 - 4.0 <= lcy <= trimmed.y0 + 85.0
                    and trimmed.y1 - lrect.y1 >= 36.0
                    and (len(ltxt) >= 18 or _QUESTION_START_RE.match(ltxt))
                    and not _FIG_CAPTION_SHORT_RE.match(ltxt)
                ):
                    trimmed = Rect(trimmed.x0, max(trimmed.y0, lrect.y1 + 2.0), trimmed.x1, trimmed.y1)
        if trimmed is not None and trimmed.height >= 26.0:
            rasters.append(trimmed)

    # Filter out translucent diagonal watermarks (opacity < 0.72) and Word white background rects.
    visible_drawings = [
        d.rect
        for d in pdf.drawings(page_idx)
        if d.opacity >= 0.72
        and not (not d.stroke and d.fill_color and min(d.fill_color) >= 0.88)
        and not _is_page_frame(d.rect, w, h)
        and not any(_drawing_on_table(d.rect, tr) for tr in table_rects)
    ]

    def _trim_vector_above_table(rect: Rect) -> Rect:
        out = rect
        for tr in table_rects:
            if out.y0 < tr.y0 - 30.0 and tr.y0 < out.y1 <= tr.y0 + 26.0:
                hx0 = max(out.x0, tr.x0)
                hx1 = min(out.x1, tr.x1)
                if hx1 > hx0:
                    out = Rect(out.x0, out.y0, out.x1, tr.y0 - 2.0)
        return out

    def _is_prose_border_box(rect: Rect) -> bool:
        # Vector boxes wrapping an MCQ option ("A. ...") or prose banner must never shadow/erase that text line.
        if any(rect.overlap_ratio(rr) >= 0.2 for rr in rasters):
            return False
        prose_hits = 0
        for lrect, txt in norm_lines:
            cx = (lrect.x0 + lrect.x1) / 2.0
            cy = (lrect.y0 + lrect.y1) / 2.0
            if rect.x0 - 4.0 <= cx <= rect.x1 + 4.0 and rect.y0 - 4.0 <= cy <= rect.y1 + 4.0:
                if len(txt) >= 14 and not _FIG_CAPTION_SHORT_RE.match(txt):
                    prose_hits += 1
                    if rect.height <= 45.0 or prose_hits >= 2:
                        return True
        return False

    vectors = [
        r
        for raw_r in cluster_rects(visible_drawings, x_tolerance=14.0, y_tolerance=14.0)
        for r in (_trim_vector_above_table(raw_r),)
        if r.width >= 30.0
        and r.height >= 26.0
        and not _is_page_frame(r, w, h)
        and not any(_drawing_on_table(r, tr) for tr in table_rects)
        and not _is_prose_border_box(r)
    ]
    # A page-wide band at the very top or bottom is the paper's running header/footer decoration, not a figure: left in,
    # it merges with a real figure next to it and hides the text lines under the merged box (an answer statement `d)`).
    candidates = [r for r in rasters + vectors if not _is_running_band(r, w, h)]
    merged = _merge_overlapping_rects(candidates, pad=10.0)
    graphics: list[_PageGraphic] = []
    fig_rects: list[Rect] = []
    fig_idx = 0
    for r in merged:
        # Skip Page 1 contest crest/logo inside official header box
        if page_idx == 0 and has_official_header_p1 and r.y0 < 150.0 and r.x0 < 245.0:
            continue
        # Clamp strictly within page boundaries
        clamped = Rect(max(0.0, r.x0), max(0.0, r.y0), min(w, r.x1), min(h, r.y1))
        if clamped.width < 28.0 or clamped.height < 24.0:
            continue
        tag = f"[[FIG_P{page_idx + 1}_{fig_idx}]]"
        graphics.append(_PageGraphic(tag=tag, rect=clamped))
        fig_rects.append(clamped)
        fig_idx += 1
    return graphics, fig_rects


def _is_stray_diagram_label(line: TextLine, fig_rects: list[Rect]) -> bool:
    """Drop short labels (`Hình 1`, `A`, `B`, `O`, `10cm`, `t(°C)`) orbiting just outside a figure rect."""
    if not fig_rects:
        return False
    txt = _normalize_line_text(line.text)
    if not txt or len(txt) > 22:
        return False
    if _QUESTION_START_RE.match(txt) or _SECTION_HEADER_RE.match(txt) or _TF_SUB_RE.match(txt):
        return False
    if _SOLUTION_HEAD_RE.match(txt) or _ANSWER_BOX_RE.match(txt):
        return False  # "Lời giải" / "Đáp án:" sit above a figure: they are headings, not labels of it
    if _MCQ_OPTION_SPLIT_RE.match(txt):
        return False
    cx = (line.rect.x0 + line.rect.x1) / 2.0
    cy = (line.rect.y0 + line.rect.y1) / 2.0
    for fr in fig_rects:
        # Vertical envelope around the diagram + right/inner margin so left-column body text is never touched.
        if fr.x0 - 18.0 <= cx <= fr.x1 + 22.0 and fr.y0 - 20.0 <= cy <= fr.y1 + 22.0:
            if _FIG_CAPTION_SHORT_RE.match(txt):
                return True
    return False


def _merge_visual_rows(lines: list[TextLine]) -> list[TextLine]:
    """Reassemble same-row left/right chunks and small subscript/superscript fragments in reading order."""
    if not lines:
        return []

    sorted_lines = sorted(lines, key=lambda ln: ((ln.rect.y0 + ln.rect.y1) / 2.0, ln.rect.x0))
    rows: list[list[TextLine]] = []

    for ln in sorted_lines:
        txt = _normalize_line_text(ln.text)
        if not txt:
            continue
        ln_norm = TextLine(txt, ln.rect)
        cy = (ln.rect.y0 + ln.rect.y1) / 2.0
        h = max(1.0, ln.rect.height)
        is_tiny_frag = len(txt) <= 8 and h <= 13.0 and not _QUESTION_START_RE.match(txt)

        placed = False
        for row in reversed(rows[-4:]):
            anchor = row[0]
            a_y0 = min(item.rect.y0 for item in row)
            a_y1 = max(item.rect.y1 for item in row)
            a_cy = (a_y0 + a_y1) / 2.0
            a_h = max(1.0, a_y1 - a_y0)

            overlap = min(ln.rect.y1, a_y1) - max(ln.rect.y0, a_y0)
            min_h = min(h, a_h)

            # Same horizontal baseline (fixes 0.8pt subscript jitter flipping right text before left text)
            same_baseline = (overlap / min_h >= 0.45) or (abs(cy - a_cy) <= 4.2 and ln.rect.x0 > anchor.rect.x0 + 20.0)
            if same_baseline:
                row.append(ln_norm)
                placed = True
                break

            # Tiny orphan sub/superscript line within +/- 8.5pt vertically and overlapping horizontally in the row
            if is_tiny_frag and abs(cy - a_cy) <= 8.5:
                row_x0 = min(item.rect.x0 for item in row)
                row_x1 = max(item.rect.x1 for item in row)
                if ln.rect.x0 >= row_x0 - 4.0 and ln.rect.x0 <= row_x1 + 28.0:
                    row.append(ln_norm)
                    placed = True
                    break

        if not placed:
            rows.append([ln_norm])

    merged_lines: list[TextLine] = []
    for row in rows:
        ordered = sorted(row, key=lambda item: (item.rect.x0, item.rect.y0))
        combined_text = ordered[0].text
        combined_rect = ordered[0].rect
        base_cy = (ordered[0].rect.y0 + ordered[0].rect.y1) / 2.0
        base_h = max(1.0, ordered[0].rect.height)
        for seg in ordered[1:]:
            seg_cy = (seg.rect.y0 + seg.rect.y1) / 2.0
            seg_h = max(1.0, seg.rect.height)
            gap = seg.rect.x0 - combined_rect.x1
            is_raised_sup = (
                gap <= 6.0
                and seg_h <= 0.78 * base_h
                and seg_cy <= base_cy - max(1.2, 0.14 * base_h)
                and bool(re.fullmatch(r"[-−+]?\d{1,3}", seg.text))
                and bool(re.search(r"(?:10|[a-zA-Z)])$", combined_text))
                and not combined_text.endswith("^")
            )
            if is_raised_sup:
                exp_clean = seg.text.replace("−", "-")
                combined_text = f"{combined_text}^{{{exp_clean}}}"
                combined_rect = combined_rect.union(seg.rect)
                continue
            sep = " " if gap > 1.5 or not (len(seg.text) <= 2 and seg.text.isalnum()) else ""
            # Avoid joining words without space except pure single-token sub/superscript right next to variable
            if sep == "" and combined_text and combined_text[-1] in "=.+-*/(":
                sep = " "
            combined_text = f"{combined_text}{sep}{seg.text}".strip()
            combined_rect = combined_rect.union(seg.rect)
        merged_lines.append(TextLine(_normalize_line_text(combined_text), combined_rect))

    return sorted(merged_lines, key=lambda ln: (ln.rect.y0, ln.rect.x0))


def _sequential_option_matches(line_text: str, *, allow_non_a_start: bool) -> list[re.Match[str]]:
    """The option labels of a line, in order A, B, C, D. A stray `C .` (an integral's constant, a point) is not one.

    Tight labels (`C.`, no space before the dot) are tried first: Word prints a label that way, while a formula's
    `C .` is spaced out by the reader. Only labels that continue the sequence count, so `... + C . B. ...` keeps B."""
    for pattern in (_MCQ_OPTION_TIGHT_RE, _MCQ_OPTION_SPLIT_RE):
        found: list[re.Match[str]] = []
        expected: str | None = None if allow_non_a_start else "A"
        for m in pattern.finditer(line_text):
            letter = m.group(1).upper()
            if expected is not None and letter != expected:
                continue
            found.append(m)
            expected = "ABCDEFGH"["ABCDEFGH".index(letter) + 1] if letter < "H" else None
            if expected is None:
                break
        if len(found) >= 2 or (found and pattern is _MCQ_OPTION_SPLIT_RE):
            return found
    return found


_OPTION_LABEL_WORD_RE = re.compile(r"([A-D])[\.\)]")


def _underlined_option_labels(pdf: PDFEngineAdapter, page_idx: int) -> list[tuple[str, Rect]]:
    """Option labels (`C.`) with a thin line right under them: a paper that marks its key by underlining the letter."""
    marks = [
        d.rect
        for d in pdf.drawings(page_idx)
        if d.rect.height <= 2.5 and 3.0 <= d.rect.width <= 45.0 and (d.stroke or d.fill)
    ]
    if not marks:
        return []
    found: list[tuple[str, Rect]] = []
    for word in pdf.words(page_idx):
        m = _OPTION_LABEL_WORD_RE.fullmatch(word.text.strip())
        if m is None or word.rect.width <= 0:
            continue
        for mark in marks:
            overlap = min(word.rect.x1, mark.x1) - max(word.rect.x0, mark.x0)
            if overlap >= 0.5 * word.rect.width and word.rect.y1 - 3.0 <= mark.y0 <= word.rect.y1 + 5.0:
                found.append((m.group(1), word.rect))
                break
    return found


def _is_answer_box(rect: Rect, label_rows: list[Rect]) -> bool:
    """A short, wide-ish empty rectangle on the same row as a `Đáp án:` label (the student's answer boxes)."""
    if rect.height > 60.0:
        return False
    return any(rect.y0 - 12.0 <= row.y1 and rect.y1 + 12.0 >= row.y0 for row in label_rows)


def _extract_mcq_options_from_line(line_text: str, *, allow_non_a_start: bool) -> tuple[str, list[tuple[str, str]]]:
    matches = _sequential_option_matches(line_text, allow_non_a_start=allow_non_a_start)
    if not matches:
        return line_text.strip(), []

    first_letter = matches[0].group(1).upper()
    if first_letter != "A" and not allow_non_a_start:
        return line_text.strip(), []

    if len(matches) == 1 and first_letter == "A":
        before = line_text[: matches[0].start()].strip()
        if before:
            return line_text.strip(), []

    prefix = line_text[: matches[0].start()].strip()
    preserve_unreadable = len(matches) >= 2 or (allow_non_a_start and not prefix)
    extracted: list[tuple[str, str]] = []
    for idx, m in enumerate(matches):
        letter = m.group(1).upper()
        val_start = m.end()
        val_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(line_text)
        value = line_text[val_start:val_end].strip()
        value = re.sub(r"\s+(?:Page|Trang)\s+\d+(?:\s*(?:/|of)\s*\d+)?\s*$", "", value, flags=re.IGNORECASE).strip()
        if not value or _PUNCT_ONLY_OPTION_RE.fullmatch(value):
            if preserve_unreadable:
                extracted.append((letter, UNREADABLE_OPTION))
            continue
        extracted.append((letter, value))
    if not extracted:
        return line_text.strip(), []
    return prefix, extracted


def _clamp_bbox(
    rects: list[Rect],
    page_width: float,
    page_height: float,
    *,
    figure_bboxes: tuple[dict[str, Any], ...] = (),
    pad_x: float = 6.0,
    pad_y: float = 4.0,
) -> dict[str, Any]:
    if not rects:
        out: dict[str, Any] = {
            "x0": 36.0,
            "y0": 60.0,
            "x1": round(max(120.0, page_width - 36.0), 1),
            "y1": 160.0,
            "page_width": round(page_width, 1),
            "page_height": round(page_height, 1),
        }
    else:
        merged = rects[0]
        for r in rects[1:]:
            merged = merged.union(r)
        x0 = max(0.0, min(page_width - 12.0, merged.x0 - pad_x))
        y0 = max(0.0, min(page_height - 12.0, merged.y0 - pad_y))
        x1 = min(page_width, max(x0 + 16.0, merged.x1 + pad_x))
        y1 = min(page_height, max(y0 + 14.0, merged.y1 + pad_y))
        out = {
            "x0": round(x0, 1),
            "y0": round(y0, 1),
            "x1": round(x1, 1),
            "y1": round(y1, 1),
            "page_width": round(page_width, 1),
            "page_height": round(page_height, 1),
        }
    if figure_bboxes:
        out["figure_bboxes"] = [dict(fb) for fb in figure_bboxes]
    return out


def _normalize_points(
    drafts: list[ExtractedQuestionDraft],
    expected_total: float = 10.0,
) -> list[ExtractedQuestionDraft]:
    if not drafts:
        return drafts
    if len(drafts) == 1:
        q0 = drafts[0]
        pts = round(q0.points, 2) if q0.explicit_points and q0.points > 0 else round(expected_total, 2)
        return [
            ExtractedQuestionDraft(
                question_no=q0.question_no,
                page_number=q0.page_number,
                points=pts,
                item_type=q0.item_type,
                stem_md=q0.stem_md,
                options_md=q0.options_md,
                paired_answer=q0.paired_answer,
                bbox_json=q0.bbox_json,
                original_question_label=q0.original_question_label,
                section_code=q0.section_code,
                section_title=q0.section_title,
                figure_bboxes=q0.figure_bboxes,
                solution_md=q0.solution_md,
                explicit_points=q0.explicit_points,
                subtopic_title=q0.subtopic_title,
            )
        ]

    # Preserve genuine explicit point breakdowns (e.g., 5 x 4.0 = 20.0 on HSG papers, or 10.0 standard).
    all_explicit = all(q.explicit_points and q.points > 0 for q in drafts)
    explicit_sum = sum(q.points for q in drafts)
    if all_explicit or math.isclose(explicit_sum, expected_total, abs_tol=0.01):
        return drafts

    per_item = round(expected_total / len(drafts), 2)
    remainder = round(expected_total - per_item * (len(drafts) - 1), 2)
    out: list[ExtractedQuestionDraft] = []
    for idx, q in enumerate(drafts):
        pts = remainder if idx == len(drafts) - 1 else per_item
        out.append(
            ExtractedQuestionDraft(
                question_no=q.question_no,
                page_number=q.page_number,
                points=pts,
                item_type=q.item_type,
                stem_md=q.stem_md,
                options_md=q.options_md,
                paired_answer=q.paired_answer,
                bbox_json=q.bbox_json,
                original_question_label=q.original_question_label,
                section_code=q.section_code,
                section_title=q.section_title,
                figure_bboxes=q.figure_bboxes,
                solution_md=q.solution_md,
                explicit_points=q.explicit_points,
                subtopic_title=q.subtopic_title,
            )
        )
    return out


_EXPLICIT_SOL_KEY_RE = re.compile(
    r"(?:chọn(?:\s+đáp\s+án)?|đáp\s+án(?:\s+đúng)?)\s*[:.]?\s*([A-Ha-h]|[ĐSđs]{4})\b",
    re.IGNORECASE,
)


def _sol_matches_question_stem(sol_text: str, stem_lines: list[str]) -> bool:
    """Guard against cross-section `Câu 1` collisions when a solution block repeats an unrelated question stem."""
    qmark_idx = sol_text.find("?")
    if qmark_idx < 0:
        return True
    sol_head = sol_text[:qmark_idx].strip()
    if len(sol_head) < 25:
        return True
    stem_joined = " ".join(stem_lines)
    sol_nums = set(re.findall(r"\d+(?:[.,]\d+)?", sol_head))
    stem_nums = set(re.findall(r"\d+(?:[.,]\d+)?", stem_joined))
    if sol_nums and not (sol_nums <= stem_nums):
        return False
    sol_tokens = {t for t in re.findall(r"[0-9A-Za-zÀ-ỹ]{3,}", sol_head.lower())}
    stem_tokens = {t for t in re.findall(r"[0-9A-Za-zÀ-ỹ]{3,}", stem_joined.lower())}
    if not sol_tokens:
        return True
    return len(sol_tokens & stem_tokens) >= max(3, (len(sol_tokens) * 3) // 4)


def _lookup_answer(
    wq: _WorkingQuestion,
    answer_table: dict[tuple[int | None, int], str],
    detailed_solutions: dict[int, str],
) -> tuple[str | None, str | None]:
    raw_sol = detailed_solutions.get(wq.source_qno)
    sol_text = raw_sol if (raw_sol and _sol_matches_question_stem(raw_sol, wq.stem_lines)) else None
    table_ans = answer_table.get((wq.section_idx, wq.source_qno)) or answer_table.get((None, wq.source_qno))
    is_mcq_or_tf = len(wq.options_by_key) >= 2 or len(wq.tf_by_key) == 4
    if wq.paired_answer:
        short_ans: str | None = wq.paired_answer
    elif is_mcq_or_tf:
        short_ans = table_ans
        if not short_ans and sol_text:
            clean_sol = sol_text.strip()
            if len(clean_sol) <= 16 and "\n" not in clean_sol:
                short_ans = clean_sol
            else:
                m = _EXPLICIT_SOL_KEY_RE.search(clean_sol)
                if m:
                    short_ans = m.group(1).upper()
    else:
        short_ans = sol_text or table_ans
    return short_ans, sol_text


def _has_valid_sequential_mcq(wq: _WorkingQuestion) -> bool:
    if len(wq.options_by_key) < 2:
        return False
    expected_seq = tuple("ABCDEFGH"[: len(wq.options_by_key)])
    if tuple(sorted(wq.options_by_key.keys())) != expected_seq:
        return False
    if wq.has_numbered_subparts or len(wq.tf_by_key) >= 2:
        return len(wq.options_by_key) >= 4
    if len(wq.options_by_key) == 2 and (wq.points is not None and wq.points >= 1.5):
        return False
    return True


UNREADABLE_OPTION = "…"  # an option whose text the PDF layer could not give (vector arrows, stacked fractions)


def _mcq_with_unreadable_options(wq: _WorkingQuestion, sec_hint: str) -> bool:
    """A multiple-choice question where some of A..D were read and the others are tangled in the text layer.

    The missing keys get `UNREADABLE_OPTION` so the question keeps its four-option shape: the page picture read by the
    AI (which gives `options_latex`) or the teacher fills them in, instead of the whole question becoming an essay."""
    keys = set(wq.options_by_key)
    if not 2 <= len(keys) < 4 or not keys <= set("ABCD") or wq.tf_by_key or wq.has_numbered_subparts:
        return False
    stem_joined = " ".join(wq.stem_lines)
    if len(keys) == 3 and (wq.points is None or wq.points < 1.5) and not _ESSAY_IMPERATIVE_STEM_RE.match(stem_joined):
        for key in "ABCD":
            wq.options_by_key.setdefault(key, UNREADABLE_OPTION)
        return True
    if (
        "chọn một" not in sec_hint
        and "phương án" not in sec_hint
        and "trắc nghiệm" not in sec_hint
        and not _MCQ_CUE_RE.search(stem_joined)
    ):
        return False
    for key in "ABCD":
        wq.options_by_key.setdefault(key, UNREADABLE_OPTION)
    return True


def _answer_marked_in_the_file(wq: _WorkingQuestion, item_type: str, options: tuple[str, ...]) -> str | None:
    """The key a paper that carries its own solutions gives: an underlined option letter (Phần I), the `a) Đúng` /
    `b) Sai` that open each statement of the solution (Phần II). A short answer is read from its boxes elsewhere."""
    solution = "\n".join(wq.solution_lines)
    if item_type == "SINGLE_CHOICE":
        letters = set("ABCDEFGH"[: len(options)])
        marked = wq.underlined_keys & letters
        if len(marked) == 1:
            return next(iter(marked))
        chosen = {m.group(1) for m in _CHOSEN_OPTION_RE.finditer(solution)} & letters
        return next(iter(chosen)) if len(chosen) == 1 else None
    if item_type == "CLUSTER_TRUE_FALSE":
        verdicts: dict[str, str] = {}
        for line in wq.solution_lines:
            m = _TF_VERDICT_RE.match(line)
            if m is not None:
                verdicts.setdefault(m.group(1).lower(), "Đ" if m.group(2).lower() == "đúng" else "S")
                continue
            for k_m, v_m in re.findall(r"(?:^|\|\s*)([a-d])\)\s*(Đúng|Sai)\b", line, re.IGNORECASE):
                verdicts.setdefault(k_m.lower(), "Đ" if v_m.lower() == "đúng" else "S")
            m_tail = re.match(r"^\s*([a-d])\)\s+.+?\b(Đúng|Sai)\.?\s*$", line, re.IGNORECASE)
            if m_tail is not None:
                verdicts.setdefault(m_tail.group(1).lower(), "Đ" if m_tail.group(2).lower() == "đúng" else "S")
        if set(verdicts) == {"a", "b", "c", "d"}:
            return "".join(verdicts[k] for k in "abcd")
    return None


_NUMBERED_CHOICE_ITEM_RE = re.compile(r"^\s*([1-4])\.\s+(.+)$")
_INLINE_NUMBERED_CHOICES_RE = re.compile(
    r"(?<!\d)(1)\.\s+(.+?)\s+(2)\.\s+(.+?)\s+(3)\.\s+(.+?)\s+(4)\.\s+(.+?)\s*$"
)
_TRAILING_NUMBERED_CUE_RE = re.compile(
    r"\s+(Hãy\s+(?:chọn|khoanh|tìm)\s+(?:đáp\s+án|hình\s+vẽ|câu|phương\s+án)[^.]*\.?)\s*$",
    re.IGNORECASE,
)
_MATCHING_COLUMN_PROMPT_RE = re.compile(r"(?:\bCỘT\s+[AB]\b|\bHãy\s+nối\b)", re.IGNORECASE)
_MCQ_CUE_RE = re.compile(
    r"(?:nào\s+sau\s+đây|nào\s+dưới\s+đây|như\s+thế\s+nào|có\s+hướng|hình\s+dạng|là\s+(?:đúng|sai)|"
    r"ý\s+(?:nào\s+)?(?:không\s+đúng|đúng|sai)|tìm\s+ý\s+không\s+đúng|hình\s+vẽ\s+nào|"
    r"tương\s+ứng\s+với\s+các\s+số|phát\s+biểu\s+(?:nào(?:\s+sau\s+đây)?|sai|đúng)|"
    r"là\s+sai\s+khi\s+nói\s+về|mệnh\s+đề\s+nào|kết\s+luận\s+nào|nhận\s+xét\s+nào|"
    r"chọn\s+(?:một\s+)?(?:hình\s+vẽ|phát\s+biểu|đáp\s+án|câu|phương\s+án))",
    re.IGNORECASE,
)
_EXTRA_TF_SUB_RE = re.compile(r"^\s*[e-h]\)\s+", re.IGNORECASE)
_INLINE_EXTRA_TF_SUB_RE = re.compile(r"(?:^|\s)[e-h]\)\s+", re.IGNORECASE)
_ESSAY_IMPERATIVE_STEM_RE = re.compile(
    r"^\s*(?:\([^)]{1,45}\)\s*)?(?:Giải(?:\s+(?:các|mỗi))?\s+(?:hệ\s+|bất\s+)?phương\s+trình|"
    r"So\s+sánh(?:\s+(?:các|mỗi))?|Chứng\s+(?:minh|tỏ)|Rút\s+gọn|Phân\s+tích|"
    r"Vẽ\s+đồ\s+thị|Lập\s+bảng\s+biến\s+thiên|Viết\s+(?:phương\s+trình|biểu\s+thức)|"
    r"Tính(?:\s+(?:các|giá\s+trị))?\b|Tìm(?:\s+(?:các|tập|x|y|m))?\b|"
    r"Xác\s+định(?:\s+(?:các|tập))?\b|Biểu\s+diễn|Sắp\s+xếp|"
    r"Hãy\s+(?:giải|so\s+sánh|tính|tìm|chứng\s+minh|rút\s+gọn|vẽ|lập|viết))\b",
    re.IGNORECASE,
)
_ESSAY_TAIL_IMPERATIVE_RE = re.compile(
    r"(?:^|[.?!]\s*|\n\s*)(?:Hãy\s+)?(?:Giải|So\s+sánh|Chứng\s+(?:minh|tỏ)|Rút\s+gọn|Phân\s+tích|"
    r"Vẽ\s+đồ\s+thị|Lập\s+bảng\s+biến\s+thiên|Viết|Tính|Tìm|Xác\s+định|Biểu\s+diễn|Sắp\s+xếp)"
    r"\b[^.?!\n]{0,40}:\s*$",
    re.IGNORECASE,
)
_ESSAY_SUBPART_VERB_RE = re.compile(r"^\s*(?:Tìm|Tính|Giải|Chứng\s+minh|Vẽ|Lập|Viết|Xác\s+định)\b", re.IGNORECASE)
_TF_EXPLICIT_CUE_RE = re.compile(
    r"(?:đúng\s+hay\s+sai|đúng\s*/\s*sai|đúng\s*[,\s]+sai|tính\s+đúng[\s,]+sai|khẳng\s+định|mệnh\s+đề|"
    r"phát\s+biểu\s+(?:nào|sau)|xét\s+tính\s+đúng|mỗi\s+ý|chọn\s+đúng)",
    re.IGNORECASE,
)
_HOW_MANY_MCQ_RE = re.compile(
    r"(?:có\s+bao\s+nhiêu(?:\s+(?:câu|phát\s+biểu|mệnh\s+đề|khẳng\s+định|giá\s+trị))?|hỏi\s+có\s+bao\s+nhiêu)",
    re.IGNORECASE,
)
_TRAILING_STATEMENT_Q_RE = re.compile(
    r"(?:[.?!\"”’\)]\s+|\n)"
    r"((?:Hỏi\s+)?[Cc]ó\s+bao\s+nhiêu\s+[^.?!]*(?:\?|$)|"
    r"Hỏi\s+[^.?!]*(?:\?|$))$",
)


def _extract_numbered_mcq(stem_lines: list[str], points: float | None) -> tuple[str, tuple[str, ...]] | None:
    """Convert `1. ... 2. ... 3. ... 4. ...` numbered choices (line-by-line or inline) into 4 MCQ options."""
    if points is not None and points >= 1.5:
        return None
    expanded_lines: list[str] = []
    for raw in stem_lines:
        ln = raw.strip()
        if not ln:
            continue
        in_m = _INLINE_NUMBERED_CHOICES_RE.search(ln)
        if in_m:
            head = ln[: in_m.start()].strip()
            if head:
                expanded_lines.append(head)
            expanded_lines.extend(
                [
                    f"1. {in_m.group(2).strip()}",
                    f"2. {in_m.group(4).strip()}",
                    f"3. {in_m.group(6).strip()}",
                    f"4. {in_m.group(8).strip()}",
                ]
            )
            continue
        expanded_lines.append(ln)

    numbered: dict[int, str] = {}
    prompt_lines: list[str] = []
    started = False
    for ln in expanded_lines:
        m = _NUMBERED_CHOICE_ITEM_RE.match(ln)
        if m:
            num = int(m.group(1))
            if num == len(numbered) + 1:
                numbered[num] = m.group(2).strip()
                started = True
                continue
        if started:
            if numbered and len(numbered) == 4:
                trail_m = _TRAILING_NUMBERED_CUE_RE.search(" " + ln)
                if trail_m:
                    prompt_lines.append(ln)
                    continue
            if numbered and len(numbered) < 4:
                last = max(numbered)
                numbered[last] = f"{numbered[last]} {ln}".strip()
                continue
            return None
        prompt_lines.append(ln)
    if set(numbered) != {1, 2, 3, 4}:
        return None
    trail_m = _TRAILING_NUMBERED_CUE_RE.search(numbered[4])
    if trail_m:
        prompt_lines.append(trail_m.group(1).strip())
        numbered[4] = numbered[4][: trail_m.start()].strip()
    prompt = "\n".join(prompt_lines).strip()
    if not prompt or _MATCHING_COLUMN_PROMPT_RE.search(prompt) or not _MCQ_CUE_RE.search(prompt):
        return None
    if any(not v or len(v) > 220 for v in numbered.values()):
        return None
    return prompt, tuple(numbered[i] for i in (1, 2, 3, 4))


def _rescue_embedded_abcd_mcq(stem_text: str) -> tuple[str, tuple[str, ...]] | None:
    """Recover `A. ... B. ... C. ... [D. ...]` MCQ choices trapped in a table row or ESSAY fallback stem."""
    flat_lines: list[str] = []
    for raw_ln in stem_text.splitlines():
        ln = raw_ln.strip()
        if ln.startswith("|") and ln.endswith("|"):
            cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
            if not cells or all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            flat_lines.append(" ".join(cells))
        else:
            flat_lines.append(ln)
    normalized = "\n".join(flat_lines)
    matches = list(re.finditer(r"(?:^|\n)\s*([A-D])\.\s*(.+?)(?=(?:\n\s*[A-D]\.\s*|\Z))", normalized, re.S))
    if len(matches) < 3:
        inline_matches = list(
            re.finditer(
                r"(?:^|(?<=\s))([A-D])\.(?:\s+|\s*(?=[0-9\-−$(]))(.+?)(?=(?:\s+[A-D]\.(?:\s+|\s*(?=[0-9\-−$(]))|\Z))",
                normalized,
                re.S,
            )
        )
        if len({m.group(1) for m in inline_matches}) == 4:
            matches = inline_matches
    if len(matches) < 3:
        return None
    found: dict[str, str] = {}
    for m in matches:
        key = m.group(1)
        if key not in found:
            found[key] = re.sub(r"\s+", " ", m.group(2)).strip()
    if len(found) < 3 or "A" not in found:
        return None
    prompt = normalized[: matches[0].start()].strip()
    if len(prompt) < 8:
        return None
    return prompt, tuple(found.get(k, UNREADABLE_OPTION) for k in "ABCD")


def _restore_tf_subparts(stem_text: str, tf_by_key: dict[str, str]) -> str:
    """Append missing `a) ... d)` sub-statements back to `stem_text` when not consumed as TF options."""
    if not tf_by_key:
        return stem_text
    restored_tf = [
        f"{k}) {tf_by_key[k]}"
        for k in sorted(tf_by_key.keys())
        if not re.search(rf"(?:^|\n)\s*{k}\)", stem_text)
    ]
    if not restored_tf:
        return stem_text
    return "\n".join(part for part in (stem_text, *restored_tf) if part).strip()


def _finalize_question(
    wq: _WorkingQuestion,
    answer_table: dict[tuple[int | None, int], str],
    detailed_solutions: dict[int, str],
) -> ExtractedQuestionDraft | None:
    stem_text = "\n".join(line for line in wq.stem_lines if line.strip()).strip()
    if not stem_text and not wq.options_by_key and not wq.tf_by_key:
        return None

    item_type = "ESSAY"
    options: tuple[str, ...] = ()
    paired, sol_md = _lookup_answer(wq, answer_table, detailed_solutions)

    sec_hint = f"{wq.section_code} {wq.section_title}".lower()
    is_short_section = (
        "trả lời ngắn" in sec_hint
        or "tra loi ngan" in sec_hint
        or "short" in sec_hint
        or wq.has_answer_box
        or ("trả lời từ câu" in sec_hint and "chọn" not in sec_hint and "đúng" not in sec_hint)
    )
    is_tf_section = "đúng sai" in sec_hint or "dung sai" in sec_hint or "true_false" in sec_hint

    # Pull out a counting/question sentence accidentally glued onto the end of `d)` (e.g. "Hỏi có bao nhiêu câu...")
    trailing_q = ""
    if "d" in wq.tf_by_key:
        tq_m = _TRAILING_STATEMENT_Q_RE.search(wq.tf_by_key["d"])
        if tq_m:
            trailing_q = tq_m.group(1).strip()
            split_idx = tq_m.start()
            # Keep closing punctuation/quote before the whitespace separating the trailing question
            lead_tail = wq.tf_by_key["d"][:split_idx].rstrip()
            if split_idx < len(wq.tf_by_key["d"]) and wq.tf_by_key["d"][split_idx] in '.?!"”’)':
                lead_tail += wq.tf_by_key["d"][split_idx]
            wq.tf_by_key["d"] = lead_tail.strip()

    tf_vals = list(wq.tf_by_key.values())
    has_explicit_tf_cue = (
        wq.tf_from_table
        or (paired is not None and len(paired) == 4 and set(paired.upper()) <= {"Đ", "S"})
        or (bool(_TF_EXPLICIT_CUE_RE.search(stem_text)) and not trailing_q)
    )
    has_extra_sub = wq.has_extra_subparts or any(_INLINE_EXTRA_TF_SUB_RE.search(v) for v in tf_vals)
    has_how_many_cue = (
        len(wq.tf_by_key) == 4
        and set(wq.tf_by_key.keys()) == {"a", "b", "c", "d"}
        and not wq.tf_from_table
        and not is_tf_section
        and (bool(trailing_q) or bool(_HOW_MANY_MCQ_RE.search(stem_text)))
    )
    is_how_many_lowercase_mcq = (
        has_how_many_cue
        and all(len(v.strip()) <= 24 for v in tf_vals)
        and sum(1 for v in tf_vals if re.search(r"\d", v)) >= 2
    )
    is_essay_imperative = bool(
        _ESSAY_IMPERATIVE_STEM_RE.search(stem_text) or _ESSAY_TAIL_IMPERATIVE_RE.search(stem_text)
    )
    looks_like_essay_subparts = (
        has_extra_sub
        or wq.has_numbered_subparts
        or has_how_many_cue
        or (bool(_ESSAY_IMPERATIVE_STEM_RE.search(stem_text)) and not has_explicit_tf_cue)
        or (is_essay_imperative and not has_explicit_tf_cue)
        or (
            not wq.tf_from_table
            and not is_tf_section
            and (
                "tự luận" in sec_hint
                or sum(1 for v in tf_vals if _ESSAY_SUBPART_VERB_RE.match(v)) >= 2
                or (
                    bool(re.search(r"(?:^|\n)\s*a\)", stem_text))
                    and bool(re.search(r"(?:^|\n)\s*b\)", stem_text))
                )
            )
        )
    )

    if is_how_many_lowercase_mcq:
        item_type = "SINGLE_CHOICE"
        options = tuple(wq.tf_by_key[k] for k in ("a", "b", "c", "d"))
        if paired and len(paired.strip()) <= 4:
            paired = paired.strip().upper()
    elif (
        len(wq.tf_by_key) == 4
        and set(wq.tf_by_key.keys()) == {"a", "b", "c", "d"}
        and not has_how_many_cue
        and not _has_valid_sequential_mcq(wq)
        and not has_extra_sub
        and not wq.has_numbered_subparts
        and (
            is_tf_section
            or wq.tf_from_table
            or (
                has_explicit_tf_cue
                and not any(_ESSAY_SUBPART_VERB_RE.match(v) for v in tf_vals)
            )
            or (
                not (is_essay_imperative and not has_explicit_tf_cue)
                and not looks_like_essay_subparts
            )
        )
    ):
        item_type = "CLUSTER_TRUE_FALSE"
        options = tuple(wq.tf_by_key[k] for k in ("a", "b", "c", "d"))
        for k in "abcd":
            stem_text = re.sub(rf"\n\s*{k}\)\s+[^\n]+", "", stem_text)
        stem_text = stem_text.strip()
    elif _has_valid_sequential_mcq(wq) or _mcq_with_unreadable_options(wq, sec_hint):
        item_type = "SINGLE_CHOICE"
        if wq.tf_by_key and not wq.tf_from_table:
            stem_text = _restore_tf_subparts(stem_text, wq.tf_by_key)
        if trailing_q and trailing_q not in stem_text:
            stem_text = f"{stem_text}\n{trailing_q}".strip()
        ordered_keys = sorted(wq.options_by_key.keys())
        cleaned_opts: list[str] = []
        for k in ordered_keys:
            val = re.sub(
                r"\s+(?:Page|Trang)\s+\d+(?:\s*(?:/|of)\s*\d+)?\s*$",
                "",
                wq.options_by_key[k],
                flags=re.IGNORECASE,
            ).strip()
            cleaned_opts.append(UNREADABLE_OPTION if (not val or _PUNCT_ONLY_OPTION_RE.fullmatch(val)) else val)
        options = tuple(cleaned_opts)
        if paired and len(paired.strip()) <= 4:
            paired = paired.strip().upper()
    elif not wq.tf_by_key and not wq.options_by_key and (num_mcq := _extract_numbered_mcq(wq.stem_lines, wq.points)):
        stem_text, options = num_mcq
        item_type = "SINGLE_CHOICE"
    elif (
        not wq.has_numbered_subparts
        and not (wq.points is not None and wq.points >= 1.5)
        and (
            is_short_section
            or has_how_many_cue
            or (paired is not None and len(paired) <= 16 and _NUMERIC_ONLY_RE.fullmatch(paired.strip()) is not None)
        )
    ):
        item_type = "SHORT_NUMERIC"
        if wq.tf_by_key:
            stem_text = _restore_tf_subparts(stem_text, wq.tf_by_key)
        if trailing_q and trailing_q not in stem_text:
            stem_text = f"{stem_text}\n{trailing_q}".strip()
    else:
        item_type = "ESSAY"
        if wq.options_by_key:
            restored = [f"{k}. {wq.options_by_key[k]}" for k in sorted(wq.options_by_key.keys())]
            stem_text = "\n".join(part for part in (stem_text, *restored) if part).strip()
        if wq.tf_by_key:
            stem_text = _restore_tf_subparts(stem_text, wq.tf_by_key)
        if trailing_q and trailing_q not in stem_text:
            stem_text = f"{stem_text}\n{trailing_q}".strip()
        # Rescue table-wrapped or broken `A. ... B. ... C. ... D. ...` embedded in stem text
        if (
            not wq.tf_by_key
            and not wq.has_numbered_subparts
            and (wq.points is None or wq.points < 1.5)
            and not _MATCHING_COLUMN_PROMPT_RE.search(stem_text)
        ):
            rescued = _rescue_embedded_abcd_mcq(stem_text)
            if rescued is not None:
                stem_text, options = rescued
                item_type = "SINGLE_CHOICE"

    fig_bboxes = tuple(
        {
            "page_no": pno,
            "x0": round(r.x0, 1),
            "y0": round(r.y0, 1),
            "x1": round(r.x1, 1),
            "y1": round(r.y1, 1),
        }
        for pno, r in wq.figure_rects
    )
    same_page_figs = [r for pno, r in wq.figure_rects if pno == wq.page_number]
    bbox = _clamp_bbox(
        wq.primary_rects + same_page_figs,
        wq.page_width,
        wq.page_height,
        figure_bboxes=fig_bboxes,
    )

    if wq.solution_lines:
        sol_md = "\n".join(wq.solution_lines)[:4000]
    paired = paired or _answer_marked_in_the_file(wq, item_type, options)

    explicit = wq.points is not None and wq.points > 0
    return ExtractedQuestionDraft(
        question_no=wq.question_no,
        page_number=wq.page_number,
        points=float(wq.points) if explicit and wq.points is not None else 1.0,
        item_type=item_type,
        stem_md=stem_text or wq.label,
        options_md=options,
        paired_answer=paired,
        bbox_json=bbox,
        original_question_label=wq.label,
        section_code=wq.section_code,
        section_title=wq.section_title,
        figure_bboxes=fig_bboxes,
        solution_md=sol_md,
        explicit_points=explicit,
        subtopic_title=wq.subtopic_title,
    )


def _parse_question_header(txt: str) -> tuple[str, int, str, str] | None:
    """Match `Câu 1.`, `Câu I.`, `Bài 3:`, `Question 2` -> `(prefix, int_num, label, rest)`."""
    m = _QUESTION_START_RE.match(txt)
    if not m:
        return None
    keyword = m.group(1)
    arabic_raw = m.group(2)
    roman_raw = m.group(3)
    punct = m.group(4) or ""
    rest = (m.group(5) or "").strip()

    if arabic_raw is not None:
        q_num = int(arabic_raw)
        num_token = arabic_raw
    elif roman_raw is not None and roman_raw in _ROMAN_NUMERALS:
        # Avoid matching a standalone Roman-like token mid-sentence unless followed by punct / points / title.
        if not punct and not rest.startswith("(") and not (rest and rest[0].isupper()):
            return None
        q_num = _ROMAN_NUMERALS[roman_raw]
        num_token = roman_raw
    else:
        return None

    label = f"{keyword.capitalize()} {num_token}"
    return keyword, q_num, label, rest


def _should_ignore_line(txt: str) -> bool:
    return bool(_HEADER_WATERMARK_RE.match(txt) or _EXAM_BOILERPLATE_RE.match(txt))


def _parse_short_answer_box(txt: str) -> tuple[bool, str | None]:
    """Parse `| Đáp án: | 8 | 3 | , | 5 |` or `Đáp án: 2 4 7 5` answer fill-in boxes."""
    m = _SHORT_BOX_LINE_RE.match(txt)
    if m:
        packed = re.sub(r"\s+", "", m.group(1)).replace(",", ".").replace("−", "-")
        if _NUMERIC_ONLY_RE.fullmatch(packed):
            return True, packed
        return True, None
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("|"):
        return False, None
    first_cells = [c.strip() for c in lines[0].strip("|").split("|")]
    if not first_cells or not re.match(r"^(?:Đáp\s*án|Dap\s*an)\s*[:.]?$", first_cells[0], re.IGNORECASE):
        return False, None
    raw_tokens: list[str] = list(first_cells[1:])
    for ln in lines[1:]:
        if set(ln.replace("|", "").replace("-", "").replace(":", "").replace(" ", "")) == set():
            continue
        if not ln.startswith("|"):
            return False, None
        raw_tokens.extend(c.strip() for c in ln.strip("|").split("|"))
    joined = "".join(raw_tokens).replace(",", ".").replace("−", "-")
    joined = re.sub(r"\s+", "", joined)
    if not joined:
        return True, None
    if _NUMERIC_ONLY_RE.fullmatch(joined):
        return True, joined
    return False, None


@dataclass(frozen=True, slots=True)
class ExtractedPageInput:
    """Single page text lines & graphics normalized into PDF points."""

    page_no: int
    width_pt: float
    height_pt: float
    row_items: tuple[_RowItem, ...]
    graphics: tuple[_PageGraphic, ...] = ()
    line_count: int = 0


def extract_exam_from_text_lines(
    pages_lines: list[tuple[float, float, list[tuple[str, tuple[float, float, float, float]]]]],
) -> PdfExtractionArtifact:
    """Parse pre-extracted / OCR / DOCX-fallback text lines (with PDF-point bboxes) into structured questions."""
    page_inputs: list[ExtractedPageInput] = []
    for idx, (w_pt, h_pt, raw_lines) in enumerate(pages_lines):
        row_items: list[_RowItem] = []
        for raw_text, bbox in raw_lines:
            txt = _normalize_line_text(raw_text)
            if not txt:
                continue
            rect = Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            row_items.append(
                _RowItem(
                    y0=rect.y0,
                    y1=rect.y1,
                    x0=rect.x0,
                    x1=rect.x1,
                    text=txt,
                    rect=rect,
                )
            )
        row_items.sort(key=lambda r: (r.y0, r.x0))
        page_inputs.append(
            ExtractedPageInput(
                page_no=idx + 1,
                width_pt=w_pt,
                height_pt=h_pt,
                row_items=tuple(row_items),
                graphics=(),
                line_count=len(row_items),
            )
        )
    return _assemble_exam_artifact(page_inputs)


def extract_pdf_exam_structure(pdf_bytes: bytes) -> PdfExtractionArtifact:
    """Extract pages, sections, questions (MCQ/TF/Numeric/HSG Essay), figures, tables, and answers."""
    if not pdf_bytes or not pdf_bytes.lstrip().startswith(b"%PDF"):
        return PdfExtractionArtifact(pages=(), sections=(), raw_line_count=0)

    try:
        adapter = PDFEngineAdapter.open(pdf_bytes)
    except (PDFEngineError, PDFPasswordRequired):
        return PdfExtractionArtifact(pages=(), sections=(), raw_line_count=0)

    page_inputs: list[ExtractedPageInput] = []
    with adapter as pdf:
        for page_idx in range(pdf.page_count):
            page_no = page_idx + 1
            width_pt, height_pt = pdf.page_size(page_idx)

            raw_peek = pdf.lines(page_idx)
            has_official_header_p1 = page_idx == 0 and any(
                _OFFICIAL_HEADER_MARKER_RE.search(_normalize_line_text(ln.text)) for ln in raw_peek[:14]
            )

            page_tables = [t for t in pdf.tables(page_idx) if _is_real_text_table(t) or _is_tf_fragment_table(t)]
            table_rects = [t.rect.expanded(3.0) for t in page_tables]
            page_graphics, fig_rects = _detect_page_graphics(
                pdf,
                page_idx,
                has_official_header_p1=has_official_header_p1,
                table_rects=table_rects,
                page_lines=raw_peek,
            )

            # the empty boxes printed beside/below "Đáp án:" are where a student writes, not figures of the question
            label_rows = [ln.rect for ln in raw_peek if _ANSWER_BOX_RE.match(_normalize_line_text(ln.text).strip())]
            if label_rows:
                boxes = [r for r in fig_rects if _is_answer_box(r, label_rows)]
                fig_rects = [r for r in fig_rects if r not in boxes]
                page_graphics = [g for g in page_graphics if g.rect not in boxes]

            exclude_rects = fig_rects + table_rects
            filtered_lines = [
                ln for ln in pdf.lines(page_idx, exclude=exclude_rects) if not _is_stray_diagram_label(ln, fig_rects)
            ]
            visual_lines = _merge_visual_rows(filtered_lines)

            labels = _underlined_option_labels(pdf, page_idx)
            row_items: list[_RowItem] = [
                _RowItem(
                    y0=ln.rect.y0,
                    y1=ln.rect.y1,
                    x0=ln.rect.x0,
                    x1=ln.rect.x1,
                    text=ln.text,
                    rect=ln.rect,
                    underlined=tuple(
                        letter
                        for letter, r in labels
                        if ln.rect.y0 - 3.0 <= (r.y0 + r.y1) / 2.0 <= ln.rect.y1 + 3.0
                        and ln.rect.x0 - 3.0 <= r.x0 <= ln.rect.x1 + 3.0
                    ),
                )
                for ln in visual_lines
            ]
            for tbl in page_tables:
                md_rows = _table_to_markdown(tbl.rows)
                if md_rows:
                    row_items.append(
                        _RowItem(
                            y0=tbl.rect.y0,
                            y1=tbl.rect.y1,
                            x0=tbl.rect.x0,
                            x1=tbl.rect.x1,
                            text="\n".join(md_rows),
                            rect=tbl.rect,
                            is_table=True,
                        )
                    )
            row_items.sort(key=lambda r: (r.y0, r.x0))
            page_inputs.append(
                ExtractedPageInput(
                    page_no=page_no,
                    width_pt=width_pt,
                    height_pt=height_pt,
                    row_items=tuple(row_items),
                    graphics=tuple(page_graphics),
                    line_count=len(visual_lines),
                )
            )

    return _assemble_exam_artifact(page_inputs)


def _pre_split_and_group_rows(row_items: tuple[_RowItem, ...]) -> list[_RowItem]:
    """Merge consecutive plain-text pipe lines (`| ... |`) into table items and split inline section/solution tails."""
    grouped: list[_RowItem] = []
    pipe_buf: list[_RowItem] = []

    def _flush_pipe() -> None:
        if not pipe_buf:
            return
        if (
            len(pipe_buf) >= 3
            or (
                len(pipe_buf) >= 2
                and re.match(r"^\|\s*(?:Đáp\s*án|Dap\s*an)\s*[:.]?\s*\|", pipe_buf[0].text.strip(), re.IGNORECASE)
            )
            or (
                len(pipe_buf) >= 1
                and any(re.match(r"^\|\s*[a-d][.)]", p.text.strip(), re.I) for p in pipe_buf)
            )
        ):
            merged_rect = pipe_buf[0].rect
            for p in pipe_buf[1:]:
                merged_rect = merged_rect.union(p.rect)
            grouped.append(
                _RowItem(
                    y0=merged_rect.y0,
                    y1=merged_rect.y1,
                    x0=merged_rect.x0,
                    x1=merged_rect.x1,
                    text="\n".join(p.text.strip() for p in pipe_buf),
                    rect=merged_rect,
                    is_table=True,
                )
            )
        else:
            grouped.extend(pipe_buf)
        pipe_buf.clear()

    for it in row_items:
        t = it.text.strip()
        if not it.is_table and t.startswith("|") and "|" in t[1:]:
            pipe_buf.append(it)
            continue
        _flush_pipe()
        if it.is_table or not t:
            grouped.append(it)
            continue

        sec_m = _INLINE_SECTION_SPLIT_RE.search(t)
        if sec_m and sec_m.start() > 0:
            head = t[: sec_m.start()].strip()
            tail = t[sec_m.start() :].strip()
            if head:
                grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, head, it.rect, underlined=it.underlined))
            if tail:
                grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, tail, it.rect))
            continue

        lead_sol_m = re.match(
            r"^\s*(?:Hướng\s+dẫn(?:\s+giải)?|Lời\s+giải(?:\s+chi\s+tiết)?)\s*:\s*(.+)$",
            t,
            re.IGNORECASE,
        )
        if lead_sol_m:
            grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, "Hướng dẫn:", it.rect))
            sol_tail = lead_sol_m.group(1).strip()
            if sol_tail:
                grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, sol_tail, it.rect))
            continue

        sol_m = _INLINE_SOLUTION_SPLIT_RE.search(t)
        if sol_m and sol_m.start() > 0:
            head = t[: sol_m.start()].strip()
            sol_body = sol_m.group(1).strip()
            if head:
                grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, head, it.rect, underlined=it.underlined))
            grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, "Hướng dẫn:", it.rect))
            if sol_body:
                grouped.append(_RowItem(it.y0, it.y1, it.x0, it.x1, sol_body, it.rect))
            continue

        grouped.append(it)
    _flush_pipe()
    return grouped


def _assemble_exam_artifact(page_inputs: list[ExtractedPageInput]) -> PdfExtractionArtifact:
    pages: list[ExtractedPageMetric] = []
    working_questions: list[_WorkingQuestion] = []
    answer_table: dict[tuple[int | None, int], str] = {}
    detailed_solutions: dict[int, str] = {}
    total_lines = 0
    total_pages = len(page_inputs)

    section_idx = 0
    current_section_code = "PART_I_MCQ"
    current_section_title = "Phần nội dung trích xuất"
    current_subtopic: str | None = None
    in_theory_zone = False
    current_q: _WorkingQuestion | None = None
    in_answer_section = False
    active_answer_qno: int | None = None
    active_answer_lines: list[str] = []
    exam_ended = False
    global_qno = 0
    recent_section_qs: dict[int, _WorkingQuestion] = {}
    grouped_sol_mode: dict[int, _WorkingQuestion] | None = None
    grouped_sol_target: _WorkingQuestion | None = None
    active_stimulus: tuple[int, int, list[str], list[Rect]] | None = None

    def _reset_local_blocks(*, clear_recent: bool = True) -> None:
        nonlocal current_q, grouped_sol_mode, grouped_sol_target, active_stimulus, in_theory_zone, in_answer_section
        in_answer_section = False
        in_theory_zone = False
        grouped_sol_mode = None
        grouped_sol_target = None
        active_stimulus = None
        if clear_recent:
            recent_section_qs.clear()
        if current_q is not None:
            working_questions.append(current_q)
            current_q = None

    def _flush_active_solution() -> None:
        nonlocal active_answer_qno, active_answer_lines
        if active_answer_qno is not None and active_answer_lines:
            joined = "\n".join(active_answer_lines).strip()
            if joined:
                detailed_solutions[active_answer_qno] = joined[:4000]
        active_answer_qno = None
        active_answer_lines = []

    for pin in page_inputs:
        page_no = pin.page_no
        width_pt = pin.width_pt
        height_pt = pin.height_pt
        total_lines += pin.line_count

        heading = f"Trang {page_no} / {total_pages}"
        for item in pin.row_items:
            t = item.text.strip()
            if t and not _should_ignore_line(t) and _parse_question_header(t) is None:
                heading = t[:96]
                break
        pages.append(
            ExtractedPageMetric(
                page_no=page_no,
                width_pt=round(width_pt, 1),
                height_pt=round(height_pt, 1),
                heading=heading,
            )
        )

        if exam_ended:
            continue

        row_items = _pre_split_and_group_rows(pin.row_items)
        page_graphics = pin.graphics

        q_start_y_on_page: dict[int, float] = {}
        q_end_y_on_page: dict[int, float] = {}
        q_solution_start_on_page: dict[int, float] = {}
        page_questions_order: list[_WorkingQuestion] = []

        for item in row_items:
            txt = item.text.strip()
            if not txt or _should_ignore_line(txt):
                continue
            if (
                len(txt) <= 120
                and (item.y1 <= height_pt * 0.06 or item.y0 >= height_pt * 0.955)
                and _parse_question_header(txt) is None
                and not _TF_SUB_RE.match(txt)
            ):
                continue  # the running header / footer / page number of the paper, never part of a question

            if _END_EXAM_RE.match(txt):
                exam_ended = True
                _flush_active_solution()
                _reset_local_blocks()
                break

            stim_m = _STIMULUS_RANGE_RE.match(txt)
            if stim_m is not None:
                _flush_active_solution()
                _reset_local_blocks(clear_recent=False)
                s_lo, s_hi = int(stim_m.group(1)), int(stim_m.group(2))
                for stale_q in range(s_lo, s_hi + 1):
                    recent_section_qs.pop(stale_q, None)
                stim_body = stim_m.group(3).strip()
                active_stimulus = (s_lo, s_hi, [stim_body] if stim_body else [], [item.rect])
                continue

            if current_q is not None and _ANSWER_BOX_RE.match(txt) and txt != txt.upper():
                current_q.has_answer_box = True  # "Đáp án:" with a box: a short-answer question, the paper goes on
                continue

            if (
                current_q is not None
                and current_q.has_answer_box
                and current_q.paired_answer is None
                and _FILLED_ANSWER_RE.fullmatch(txt)
                and any(c.isdigit() for c in txt)
            ):
                current_q.paired_answer = re.sub(r"\s+", "", txt).replace(",", ".")  # boxes "0 | , | 9 | 7" -> 0.97
                continue

            if _ANSWER_BLOCK_RE.match(txt):
                _flush_active_solution()
                _reset_local_blocks()
                in_answer_section = True
                continue

            if _THEORY_BOUNDARY_RE.match(txt):
                _flush_active_solution()
                _reset_local_blocks()
                in_theory_zone = True
                dang_m = _SUBTOPIC_DANG_RE.match(txt)
                if dang_m:
                    current_subtopic = txt[:240]
                else:
                    current_subtopic = None
                continue

            if _STUDY_EXERCISE_ZONE_RE.match(txt):
                _flush_active_solution()
                _reset_local_blocks()
                section_idx += 1
                if _TF_HEADER_LINE_RE.match(txt):
                    current_section_code = f"PART_II_TF_{section_idx}"
                elif _SHORT_HEADER_LINE_RE.match(txt):
                    current_section_code = f"PART_III_SHORT_{section_idx}"
                else:
                    current_section_code = f"PART_EX_{section_idx}"
                current_section_title = txt[:240]
                dang_inline = re.search(r"Dạng\s+\d+(?:\.\d+)?\s*[:.\-–]?\s*.*", txt, re.IGNORECASE)
                if dang_inline:
                    current_subtopic = dang_inline.group(0).strip()[:240]
                elif (
                    current_section_code.startswith(("PART_II_TF_", "PART_III_SHORT_"))
                    or re.match(
                        r"^\s*(?:[A-Z]\.\s*BÀI\s+TẬP\b|BÀI\s+TẬP\s+TRẮC\s+NGHIỆM\b|"
                        r"[IVX]*\d+\.\s*Trắc\s+nghiệm\b|(?:[IVX]+\s*(?:\.|[-–])\s*)?ĐỀ\s+(?:KIỂM\s+TRA|ÔN\s+TẬP|LUYỆN\s+TẬP)\b)",
                        txt,
                        re.IGNORECASE,
                    )
                ):
                    current_subtopic = None
                continue

            sec_match = _SECTION_HEADER_RE.match(txt)
            if sec_match and _parse_question_header(txt) is None:
                _flush_active_solution()
                _reset_local_blocks()
                section_idx += 1
                sec_num = sec_match.group(1).upper()
                sec_rest = sec_match.group(2).strip()
                current_section_code = f"PART_{sec_num}"
                current_section_title = txt[:240] if sec_rest else f"Phần {sec_num}"
                dang_inline = re.search(r"Dạng\s+\d+(?:\.\d+)?\s*[:.\-–]?\s*.*", sec_rest, re.IGNORECASE)
                current_subtopic = dang_inline.group(0).strip()[:240] if dang_inline else None
                continue

            if in_answer_section:
                parsed_sol_q = _parse_question_header(txt)
                if parsed_sol_q is not None:
                    _flush_active_solution()
                    _, sol_qnum, _, sol_rest = parsed_sol_q
                    active_answer_qno = sol_qnum
                    if sol_rest:
                        active_answer_lines.append(sol_rest)
                    continue
                if active_answer_qno is not None:
                    active_answer_lines.append(txt)
                else:
                    pairs = _ANSWER_PAIR_RE.findall(txt)
                    for qnum_str, ans in pairs:
                        answer_table[(None, int(qnum_str))] = ans.strip()
                continue

            q_parsed = _parse_question_header(txt)
            if q_parsed is not None and not item.is_table:
                _, q_num, label, rest = q_parsed
                # Grouped solution block ("Hướng dẫn giải" followed directly by "Câu 1. ... Câu 2. ..."):
                # attach those lines as worked solutions on the preceding section questions instead of phantom Qs.
                if (
                    current_q is not None
                    and current_q.in_solution
                    and not current_q.solution_lines
                    and q_num in recent_section_qs
                    and q_num <= current_q.source_qno
                    and "?" not in rest
                ):
                    grouped_sol_mode = dict(recent_section_qs)
                    grouped_sol_target = grouped_sol_mode[q_num]
                    recent_section_qs.clear()
                    working_questions.append(current_q)
                    current_q = None
                    if rest:
                        grouped_sol_target.solution_lines.append(rest)
                    continue
                if grouped_sol_mode is not None:
                    if q_num in grouped_sol_mode and "?" not in rest:
                        grouped_sol_target = grouped_sol_mode[q_num]
                        if rest:
                            grouped_sol_target.solution_lines.append(rest)
                        continue
                    grouped_sol_mode = None
                    grouped_sol_target = None

                in_theory_zone = False
                if current_q is not None:
                    working_questions.append(current_q)
                global_qno += 1
                pts: float | None = None
                pts_match = _POINTS_RE.search(rest)
                if pts_match:
                    pts = float(pts_match.group(1).replace(",", "."))

                init_stems: list[str] = []
                init_rects: list[Rect] = []
                if active_stimulus is not None:
                    s_lo, s_hi, s_lines, s_rects = active_stimulus
                    if s_lo <= q_num <= s_hi:
                        init_stems.extend(s_lines)
                        for sr in s_rects:
                            init_rects.append(sr)
                    else:
                        active_stimulus = None
                init_rects.append(item.rect)

                current_q = _WorkingQuestion(
                    question_no=global_qno,
                    source_qno=q_num,
                    label=label,
                    section_idx=section_idx,
                    section_code=current_section_code,
                    section_title=current_section_title,
                    page_number=page_no,
                    page_width=width_pt,
                    page_height=height_pt,
                    points=pts,
                    stem_lines=init_stems,
                    options_by_key={},
                    option_order=[],
                    tf_by_key={},
                    paired_answer=None,
                    primary_rects=init_rects,
                    figure_rects=[],
                    subtopic_title=current_subtopic,
                )
                recent_section_qs[q_num] = current_q
                q_start_y_on_page[current_q.question_no] = item.y0
                q_end_y_on_page[current_q.question_no] = item.y1
                page_questions_order.append(current_q)

                if rest:
                    prefix, inline_opts = _extract_mcq_options_from_line(rest, allow_non_a_start=False)
                    if prefix:
                        current_q.stem_lines.append(prefix)
                    for key, val in inline_opts:
                        if key not in current_q.options_by_key:
                            current_q.option_order.append(key)
                        current_q.options_by_key[key] = val
                continue

            if grouped_sol_mode is not None:
                if grouped_sol_target is not None:
                    grouped_sol_target.solution_lines.append(txt)
                continue

            if active_stimulus is not None and current_q is None and not in_theory_zone:
                active_stimulus[2].append(txt)
                active_stimulus[3].append(item.rect)
                continue

            if current_q is None or in_theory_zone:
                continue

            # Register cross-page continuation only when this page actually contains content for current_q.
            if current_q not in page_questions_order:
                q_start_y_on_page[current_q.question_no] = item.y0
                page_questions_order.append(current_q)
                if current_q.in_solution:  # the worked solution carries on from the previous page
                    q_solution_start_on_page[current_q.question_no] = 0.0
            if _SOLUTION_HEAD_RE.match(txt) and not current_q.in_solution:
                current_q.in_solution = True  # "Lời giải": the rest of the question is its worked solution
                q_solution_start_on_page[current_q.question_no] = item.y0
                q_end_y_on_page[current_q.question_no] = max(q_end_y_on_page.get(current_q.question_no, 0.0), item.y1)
                continue
            if page_no == current_q.page_number and not current_q.in_solution:
                current_q.primary_rects.append(item.rect)  # the question's picture never shows its solution
            q_end_y_on_page[current_q.question_no] = max(q_end_y_on_page.get(current_q.question_no, 0.0), item.y1)
            if item.underlined and not current_q.in_solution:
                current_q.underlined_keys.update(item.underlined)

            ans_line = _INLINE_ANSWER_LINE_RE.match(txt)
            if ans_line:
                current_q.paired_answer = ans_line.group(1).strip()
                continue

            is_sbox, sbox_ans = _parse_short_answer_box(txt)
            if is_sbox:
                current_q.has_answer_box = True
                if sbox_ans and current_q.paired_answer is None:
                    current_q.paired_answer = sbox_ans
                continue

            if current_q.in_solution:
                current_q.solution_lines.append(txt)
                continue

            if item.is_table:
                parsed_full = (
                    _parse_tf_table_full(txt, allow_partial=True)
                    if len(current_q.tf_by_key) < 4
                    else None
                )
                if parsed_full is not None and (
                    len(current_q.tf_by_key) > 0
                    or len(parsed_full[0]) == 4
                    or any(k in txt.lower() for k in ("khẳng định", "mệnh đề", "phát biểu", "nội dung"))
                ):
                    tf_dict, verdict_str, trailing = parsed_full
                    current_q.tf_by_key.update(tf_dict)
                    current_q.tf_from_table = True
                    if verdict_str and current_q.paired_answer is None:
                        current_q.paired_answer = verdict_str
                    for tline in trailing:
                        if _STUDY_EXERCISE_ZONE_RE.match(tline):
                            working_questions.append(current_q)
                            current_q = None
                            section_idx += 1
                            current_section_code = (
                                f"PART_III_SHORT_{section_idx}"
                                if _SHORT_HEADER_LINE_RE.match(tline)
                                else f"PART_EX_{section_idx}"
                            )
                            current_section_title = tline[:240]
                            dang_inline = re.search(r"Dạng\s+\d+(?:\.\d+)?\s*[:.\-–]?\s*.*", tline, re.IGNORECASE)
                            if dang_inline:
                                current_subtopic = dang_inline.group(0).strip()[:240]
                            elif (
                                current_section_code == f"PART_III_SHORT_{section_idx}"
                                or re.match(
                                    r"^\s*(?:[A-Z]\.\s*BÀI\s+TẬP\b|BÀI\s+TẬP\s+TRẮC\s+NGHIỆM\b|"
                                    r"[IVX]*\d+\.\s*Trắc\s+nghiệm\b)",
                                    tline,
                                    re.IGNORECASE,
                                )
                            ):
                                current_subtopic = None
                elif len(current_q.tf_by_key) >= 4 and len(txt.splitlines()) <= 3:
                    continue
                else:
                    current_q.stem_lines.append(txt)
                continue

            if _ESSAY_NUMBERED_SUB_RE.match(txt):
                current_q.has_numbered_subparts = True

            if _EXTRA_TF_SUB_RE.match(txt):
                current_q.has_extra_subparts = True

            tf_match = _TF_SUB_RE.match(txt)
            if tf_match:
                tf_key = tf_match.group(1).lower()
                current_q.tf_by_key[tf_key] = tf_match.group(2).strip()
                continue
            tf_blank = (
                re.match(r"^\s*([a-d])\)\s*$", txt)
                if current_q.tf_by_key or "tf" in current_q.section_code.lower()
                else None
            )
            if tf_blank:
                current_q.tf_by_key[tf_blank.group(1).lower()] = UNREADABLE_OPTION
                continue

            allow_non_a = len(current_q.options_by_key) > 0
            prefix, inline_opts = _extract_mcq_options_from_line(txt, allow_non_a_start=allow_non_a)
            if inline_opts:
                if prefix:
                    if current_q.option_order:
                        last_key = current_q.option_order[-1]
                        current_q.options_by_key[last_key] = f"{current_q.options_by_key[last_key]} {prefix}".strip()
                    else:
                        current_q.stem_lines.append(prefix)
                for key, val in inline_opts:
                    if key not in current_q.options_by_key:
                        current_q.option_order.append(key)
                    current_q.options_by_key[key] = val
            elif current_q.option_order:
                last_key = current_q.option_order[-1]
                current_q.options_by_key[last_key] = f"{current_q.options_by_key[last_key]} {txt}".strip()
            elif current_q.tf_by_key:
                last_tf = list(current_q.tf_by_key)[-1]  # a statement a), b)... wrapped onto the next line
                current_q.tf_by_key[last_tf] = f"{current_q.tf_by_key[last_tf]} {txt}".strip()
            else:
                current_q.stem_lines.append(txt)

        # Match each diagram to the question on this page with strongest vertical overlap / nearest span.
        if page_graphics and page_questions_order:
            first_q_y0 = q_start_y_on_page[page_questions_order[0].question_no]
            for g in page_graphics:
                if page_no == 1 and g.rect.y1 <= first_q_y0 - 8.0:
                    continue  # cover/chapter title banner printed above Question 1 on page 1
                g_cy = (g.rect.y0 + g.rect.y1) / 2.0

                def _fig_score(
                    pq: _WorkingQuestion,
                    _starts: dict[int, float] = q_start_y_on_page,
                    _ends: dict[int, float] = q_end_y_on_page,
                    _rect: Rect = g.rect,
                    _cy: float = g_cy,
                ) -> tuple[float, float]:
                    ys = _starts[pq.question_no]
                    ye = _ends[pq.question_no]
                    overlap = min(ye + 6.0, _rect.y1) - max(ys - 6.0, _rect.y0)
                    dist = abs(((ys + ye) / 2.0) - _cy)
                    return (max(0.0, overlap), -dist)

                owner = max(page_questions_order, key=_fig_score)
                if g_cy >= q_solution_start_on_page.get(owner.question_no, math.inf):
                    continue  # a figure of the worked solution, not of the question
                ys = q_start_y_on_page[owner.question_no]
                ye = q_end_y_on_page[owner.question_no]
                if max(0.0, ys - g.rect.y1, g.rect.y0 - ye) > 52.0:
                    continue  # distant page banner or neighboring worked-example graphic
                owner.figure_rects.append((page_no, g.rect))
                if g.tag not in " ".join(owner.stem_lines):
                    owner.stem_lines.append(g.tag)

        # Widen single-column question crops to the right margin so MathType/WMF formulas after labels like
        # `c) ... f)` are never sliced off when no right-hand column text shares the same vertical band.
        for pq in page_questions_order:
            if pq.page_number != page_no or not pq.primary_rects:
                continue
            ys = q_start_y_on_page[pq.question_no]
            ye = q_end_y_on_page[pq.question_no]
            max_x = max(r.x1 for r in pq.primary_rects)
            min_x = min(r.x0 for r in pq.primary_rects)
            if min_x < width_pt * 0.45 and max_x < width_pt - 36.0:
                has_right_col = any(
                    it.rect.x0 > max_x + 4.0 and min(ye, it.rect.y1) > max(ys, it.rect.y0)
                    for it in row_items
                )
                if not has_right_col:
                    pq.primary_rects.append(Rect(max_x, ys, width_pt - 20.0, ye))

    _flush_active_solution()
    if current_q is not None:
        working_questions.append(current_q)

    finalized: list[ExtractedQuestionDraft] = []
    for wq in working_questions:
        drafted = _finalize_question(wq, answer_table, detailed_solutions)
        if drafted is not None:
            finalized.append(drafted)

    normalized = _normalize_points(finalized, expected_total=10.0)

    sections_map: dict[str, tuple[str, list[ExtractedQuestionDraft]]] = {}
    for q in normalized:
        if q.section_code not in sections_map:
            sections_map[q.section_code] = (q.section_title, [])
        sections_map[q.section_code][1].append(q)

    sections = tuple(
        ExtractedSectionDraft(section_code=code, title=title, questions=tuple(items))
        for code, (title, items) in sections_map.items()
    )
    return PdfExtractionArtifact(pages=tuple(pages), sections=sections, raw_line_count=total_lines)
