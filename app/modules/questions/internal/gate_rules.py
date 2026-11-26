"""Zero-defect gate of the question pipeline (flow 3): pure rules, no database, no network.

`classify_short_answer` decides SHORT_NUMERIC <-> ESSAY and the `ALSO_ESSAY` tag; `check_zero_defect` applies the
12 hard rules and returns every violation (an empty tuple means the question may be published). Each violation
carries a disposition: QUARANTINE (the question is discarded: duplicate, a pure drawing task) or REVIEW (a teacher
can fix it: it goes to the review dead-letter topic).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

QUARANTINE: Final = "QUARANTINE"
REVIEW: Final = "REVIEW"

ALSO_ESSAY: Final = "ALSO_ESSAY"
DRAG_DROP_TAG: Final = "DRAG_DROP"
SGK_TAG: Final = "SGK_KNTT"
BLANK: Final = "{{blank}}"

SHORT_VALUE_RE: Final = re.compile(r"^-?\d+(?:\.\d+)?$")
MAX_SHORT_CHARS: Final = 4
ESSAY_SHORT_POINTS: Final = 0.25

OPTION_PREFIX_RE: Final = re.compile(r"^\s*[A-Da-d]\s*[.):]\s+")
PLACEHOLDER_ONLY_OPTION_RE: Final = re.compile(
    r"^[\s$.…_,;:|/\\]*"
    r"(?:(?:\\text\{\s*[A-Da-d]\.?\s*\}|[A-Da-d](?:[\s.;,]|\\[;, ])*)?"
    r"(?:\\l?dots|\\cdots|\.\.\.|…)|l?dots|cdots)?[\s$.…_,;:|/\\]*$",
    re.IGNORECASE,
)
BARE_OPTION_LETTER_RE: Final = re.compile(r"^\s*\$?\s*[A-Da-d]\s*\.?\s*\$?\s*$")
FIG_OPTION_PLACEHOLDER_RE: Final = re.compile(
    r"^\s*(?:Hình|Đồ\s*thị|Bảng|Phương\s+án)\s+[A-D1-4]\s*\.?\s*$",
    re.IGNORECASE,
)
INLINE_FLATTENED_SCI_RE: Final = re.compile(
    r"(?:\d+(?:[.,]\d+)?\s*[×x·*.]\s*10(?:\s*-\s*\d{1,2}|(?!(?:0{1,3})\b)[2-9]\d?)\b"
    r"|(?<![A-Za-z0-9\\])10-\d{1,2}\b"
    r"|\b(?:kg|g|m|cm|mm|km|dm)\s*/\s*(?:s|h|m|cm|mm|dm)[23]\b)"
)
EMPTY_VEC_CMD_RE: Final = re.compile(r"\\(?:overrightarrow|vec)\s*\{\s*\}")
LEAK_MARKERS: Final = ("Trả lời:", "Hướng dẫn giải", "[IMG#", "(Ảnh bảng")
STEM_ONLY_LEAK_RE: Final = re.compile(r"(?:Giải\s*thích|Lời\s*giải)\s*:", re.IGNORECASE)
BAD_RUBRIC_MARKERS: Final = (
    "Không đủ thông tin",
    "Không đủ dữ liệu",
    "Không có dữ liệu",
    "không hiển thị",
    "Không áp dụng vì đề bài",
    "Không thể trích xuất",
    "không có thông tin",
    "Không có hình",
    "Không thể giải",
    "Không thể xác định",
    "Không thể tính",
    "không cung cấp",
    "thiếu dữ kiện",
    "thiếu hình",
    "thiếu công thức",
    "thiếu biểu thức",
    "Cần hình ảnh",
)
ILLUSTRATION_PLACEHOLDER: Final = "Xem hình minh họa"
_VALID_LATEX_N_CMDS: Final = frozenset({
    "ne", "neq", "ni", "notin", "not", "nu", "nabla", "natural", "neg", "newline",
    "nexists", "ngeq", "ngeqq", "nleqslant", "nless", "ngtr", "nmid", "nparallel",
    "nsim", "ncong", "nsubseteq", "nsupseteq", "normalsize", "noindent",
    "nolimits", "nonumber", "notag", "nrightarrow", "nleftarrow", "nLeftrightarrow",
    "nRightarrow", "nLeftarrow", "ntriangleleft", "ntriangleright", "nwarrow",
    "nearrow", "num",
})
_LITERAL_BSLASH_N_WORD_RE: Final = re.compile(r"(?<!\\)\\n([A-Za-z]{2,})")
_OCR_GIBBERISH_RE: Final = re.compile(
    r"(?:\b(?:bi[ée]t|todn|toén|téng|duge|huong\s+din)\b|\{[0-9]q\}\*2|¥[a-z=])",
    re.IGNORECASE,
)


def _has_ocr_or_escape_debris(text: str) -> bool:
    if _OCR_GIBBERISH_RE.search(text):
        return True
    return any(("n" + m.group(1)) not in _VALID_LATEX_N_CMDS for m in _LITERAL_BSLASH_N_WORD_RE.finditer(text))
BROKEN_ESCAPE_RES: Final = (
    re.compile(r"\x0c"),
    re.compile(r"\t+ext"),
    re.compile(r"\$\n[A-Za-z]\$\."),
    re.compile(r"\$\s*\\n[a-kA-K1-9]\s*\$[.)]"),
    re.compile(r"\\n[a-kA-K1-9][.)]"),
    re.compile(re.escape("\\log_1(")),
    re.compile(r"(?:^|\s)\d(?:[ \t]+\d){2,}(?:[ \t]*$|\r?\n)"),
    re.compile(r"\(cid:\d+\)"),
    re.compile(r"\\mum\b"),
)
GLUED_TRIG_NO_MATH_RE: Final = re.compile(r"\b[A-Za-z]*(?:sin|cos|tan|cot)[A-Z]\b")
BROKEN_TABLE_SEP_RE: Final = re.compile(r":-{2,};|-{2,};")
STEM_QUESTION_PREFIX_RE: Final = re.compile(
    r"^\s*(?:"
    r"(?:Câu|Bài)\s+\d+(?:\s*\([^)]{1,30}\)\s*[.:]?|\s*[.:])\s+"
    r"|[\[(]\s*(?:SBT|SGK|CD|CTST|KNTT|THPTQG|ĐGNL|ĐGTD|HSG|Đề\s+tham\s+khảo)"
    r"(?:\s*[-–/]\s*[A-Za-z0-9À-ỹ\s]+)?\s*[\])]\s*[:.-]?\s+"
    r")",
    re.IGNORECASE,
)
MERGED_QUESTION_RE: Final = re.compile(
    r"(?:\n|\|\s*)\s*(?:Câu|Bài)\s+\d+(?:\s*\([^)]{1,30}\))?\s*[.:]",
    re.IGNORECASE,
)
EMPTY_SUBITEM_RE: Final = re.compile(r"(?m)^\s*[a-dA-D]\s*[).]\s*[.,;:?!]*\s*$")
MCQ_IN_TEXT_RE: Final = re.compile(r"(?:^|\s)A\s*\.\s+\S.+\sB\s*\.\s+\S", re.DOTALL)
MCQ_STEM_CORRUPTED_RE: Final = re.compile(r"(?:^|\n)\s*B\.\s+.+\n\s*C\.\s+")
UNFORMATTED_POLY_RE: Final = re.compile(r"[yfgh](?:\([xt]\))?\s*=\s*[-+−\s\d]*[xt][2-9]\b")
ESSAY_TF_VERDICT_RE: Final = re.compile(
    r"(?:^|\s)[a-dA-D]\s*[).]\s*(?:Đúng|Sai)(?=\s*(?:$|[;\n,.]|[-–]))",
    re.IGNORECASE,
)
EXTERNAL_URL_RE: Final = re.compile(r"https?://\S+|!\[[^\]]*\]\([^)]+\)", re.IGNORECASE)
MISSING_FORMULA_HOLE_RE: Final = re.compile(
    r"(?:\b(?:phương\s+trình|bất\s+phương\s+trình|hệ\s+phương\s+trình|biểu\s+thức"
    r"|hàm\s+số|đoạn|khoảng|tại\s+điểm|thuộc|thoả\s+mãn|thỏa\s+mãn)\s+[.,](?:\s|$)"
    r"|:\s*[.,]\s*(?:\s|$)"
    r"|\b(?:Cho|Xét|Tìm|Tính|Khai\s+triển|tồn\s+tại|với\s+mọi|xác\s+định\s+bởi|như\s+sau)\s+[.,;?!](?:\s|$)"
    r"|\b(?:của|chứa|lũy\s+thừa\s+của|hệ\s+số\s+của)\s+(?:của|là|bằng|lớn\s+hơn|nhỏ\s+hơn|trong\s+khai\s+triển)\b"
    r"|\bcó\s+cách\s*[.,]"
    r"|[fg]\s*\(\s*[xt]\s*\)\s*=\s*(?:\\l?dots|\\cdots|\.\.\.|…)"
    r"|=\s*(?:\\l?dots|\\cdots|\.\.\.|…)(?:\s|$|[.,;?!])"
    r"|^\s*(?:Khai\s+triển\s+biểu\s+thức|Tìm\s+\S.*?\bđể)\s*\$?\s*(?:\\l?dots|\\cdots|\.\.\.|…)\s*\$?\s*$"
    r"|^\s*(?:Tính|Tìm|Giải|Cho|Rút\s+gọn)\s*:?\s*(?:[a-d]\)\s*[;,]?\s*)+$)",
    re.IGNORECASE,
)
DROPPED_MID_FORMULA_RE: Final = re.compile(
    r"(?:\b(?:được\s+)?xác\s+định\s+bằng\s+(?=[A-ZÀ-Ỹ][^\W\d_]{2,}\b)"
    r"|,\s+là\s+một\s+(?:điểm|số|hàm\s+số|đường\s+thẳng|mặt\s+phẳng|vectơ|hằng\s+số)\b)"
)
INCOMPLETE_COLON_COMMAND_RE: Final = re.compile(
    r"(?:chứng\s+minh|chứng\s+tỏ|rút\s+gọn|giải\s+phương\s+trình)\s*:\s*$",
    re.IGNORECASE,
)
FLATTENED_PHYS_SCI_RE: Final = re.compile(
    r"(?:\d+(?:[.,]\d+)?\s*[×x·*]\s*10(?:\s*-\s*\d{1,2}|(?!(?:0{1,3})\b)\d{2})\b"
    r"|\d+(?:[.,]\d+)\s*[×x·*]\s*10[1-9]\b)"
)
FLATTENED_PHYS_UNIT_RE: Final = re.compile(
    r"(?:\b(?:kg|g|m|cm|mm|km|dm)\s*/\s*(?:s|h|m|cm|mm|dm)[23]\b"
    r"|\b(?:mol|kg|km|cm|mm|dm|Hz|kHz|MHz|m|g|s|K|A|V|J|W|N)-[1-4](?![0-9A-Za-zÀ-ỹ]))"
)
_MATH_SPAN_MASK_RE: Final = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$")
_BOGUS_ESCAPED_DOLLAR_CMD_RE: Final = re.compile(r"\\+\$(?=(?:\\[A-Za-z]+|[=<>≤≥≠±+\-*/]))")
_UNESCAPED_SINGLE_DOLLAR_RE: Final = re.compile(r"(?<!\\)(?<!\$)\$(?!\$)")
_DISPLAY_DOLLAR_BLOCK_RE: Final = re.compile(r"(?<!\\)\$\$([\s\S]*?)(?<!\\)\$\$")


def _has_malformed_latex_delimiters(text: str) -> bool:
    if not text or "$" not in text:
        return False
    if _BOGUS_ESCAPED_DOLLAR_CMD_RE.search(text):
        return True
    for m in _DISPLAY_DOLLAR_BLOCK_RE.finditer(text):
        if _UNESCAPED_SINGLE_DOLLAR_RE.search(m.group(1)):
            return True
    stripped = _DISPLAY_DOLLAR_BLOCK_RE.sub("", text)
    if re.search(r"(?<!\\)\$\$", stripped):
        return True
    return len(_UNESCAPED_SINGLE_DOLLAR_RE.findall(stripped)) % 2 == 1
PROMPT_CUE_RE: Final = re.compile(
    r"(?:\?|tính|tìm|xác\s+định|chọn|hãy|cho\s+biết|nào\s+sau\s+đây|bao\s+nhiêu|"
    r"đúng\s+hay\s+sai|khẳng\s+định|phát\s+biểu|mệnh\s+đề|giá\s+trị|trung\s+bình|"
    r"trung\s+vị|tứ\s+phân\s+vị|mốt|phương\s+sai|độ\s+lệch\s+chuẩn|là:\s*$)",
    re.IGNORECASE,
)
IMAGE_ONLY_STUB_END_RE: Final = re.compile(
    r"(?:như\s+hình\s+(?:vẽ\s+)?(?:sau|bên|dưới\s+đây)|hình\s+vẽ\s+sau)\s*[.:]?\s*$",
    re.IGNORECASE,
)
ESSAY_ASK_RE: Final = re.compile(
    r"(?:\b(?:chứng\s+minh|biểu\s+thị|biến\s+đổi|chỉ\s+ra|nêu|viết|giải|so\s+sánh|"
    r"biện\s+luận|khảo\s+sát|rút\s+gọn|lập|hỏi)\b|bằng\s*$)",
    re.IGNORECASE,
)
STATS_ONLY_CUE_RE: Final = re.compile(
    r"(?:mẫu\s+số\s+liệu|khoảng\s+biến\s+thiên|tứ\s+phân\s+vị|độ\s+lệch\s+chuẩn|phương\s+sai|sải\s+cánh)",
    re.IGNORECASE,
)
FUNC_GEOM_CUE_RE: Final = re.compile(
    r"(?:hàm\s+số|đồ\s+thị|parabol|tam\s+thức|tập\s+xác\s+định|vectơ|đường\s+thẳng|đường\s+tròn|elip)",
    re.IGNORECASE,
)
P12_CHAPTER_DOMAIN_RES: Final[dict[str, tuple[re.Pattern[str], re.Pattern[str]]]] = {
    "c1": (
        re.compile(
            r"(?:nhiệt\s+động\s+lực|nội\s+năng|nhiệt\s+dung\s+riêng|nhiệt\s+nóng\s+chảy|nhiệt\s+hóa\s+hơi|"
            r"chuyển\s+thể|thể\s+lỏng|thể\s+rắn|độ\s+không\s+tuyệt\s+đối|thang\s+nhiệt\s+độ|nhiệt\s+độ\s+tuyệt\s+đối|"
            r"nhiệt\s+kế|nhiệt\s+lượng)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:nhiệt\s+động\s+lực|nội\s+năng|nhiệt\s+dung\s+riêng|nhiệt\s+nóng\s+chảy|nhiệt\s+hóa\s+hơi|"
            r"thể\s+lỏng|độ\s+không\s+tuyệt\s+đối|nhiệt\s+độ\s+tuyệt\s+đối)",
            re.IGNORECASE,
        ),
    ),
    "c2": (
        re.compile(
            r"(?:khí\s+lí\s+tưởng|boyle|bôi-lơ|charles|sác-lơ|đẳng\s+nhiệt|đẳng\s+áp|đẳng\s+tích|"
            r"phương\s+trình\s+trạng\s+thái|áp\s+suất|thể\s+tích|xilanh|piston|thuyết\s+động\s+học\s+phân\s+tử|"
            r"động\s+năng\s+trung\s+bình\s+của\s+phân\s+tử|\bphân\s+tử\b|boltzmann|\bkhí\b)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:khí\s+lí\s+tưởng|boyle|bôi-lơ|charles|sác-lơ|đẳng\s+nhiệt|đẳng\s+áp|đẳng\s+tích|"
            r"phương\s+trình\s+trạng\s+thái|thuyết\s+động\s+học\s+phân\s+tử)",
            re.IGNORECASE,
        ),
    ),
    "c3": (
        re.compile(
            r"(?:từ\s+trường|cảm\s+ứng\s+từ|lực\s+từ|từ\s+thông|cảm\s+ứng\s+điện\s+từ|"
            r"suất\s+điện\s+động\s+cảm\s+ứng|dòng\s+điện\s+xoay\s+chiều|máy\s+biến\s+áp|sóng\s+điện\s+từ|"
            r"điện\s+từ\s+trường|đường\s+sức\s+từ)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:từ\s+trường|cảm\s+ứng\s+từ|lực\s+từ|từ\s+thông|cảm\s+ứng\s+điện\s+từ|"
            r"dòng\s+điện\s+xoay\s+chiều|máy\s+biến\s+áp|sóng\s+điện\s+từ)",
            re.IGNORECASE,
        ),
    ),
    "c4": (
        re.compile(
            r"(?:hạt\s+nhân|phóng\s+xạ|độ\s+hụt\s+khối|năng\s+lượng\s+liên\s+kết|nucleon|nuclôn|"
            r"proton|neutron|nơtron|đồng\s+vị|chu\s+kì\s+bán\s+rã|hằng\s+số\s+phóng\s+xạ|phân\s+hạch|"
            r"nhiệt\s+hạch|tia\s+alpha|tia\s+beta|tia\s+gamma|becquerel)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:hạt\s+nhân|phóng\s+xạ|độ\s+hụt\s+khối|năng\s+lượng\s+liên\s+kết|"
            r"chu\s+kì\s+bán\s+rã|phân\s+hạch|nhiệt\s+hạch|đồng\s+vị)",
            re.IGNORECASE,
        ),
    ),
}
FORBIDDEN_MEDIA_KINDS: Final = frozenset({"EQUATION_ONLY", "TEXT_DUPLICATE"})
MIN_IMAGE_SIDE: Final = 10

ROUNDING_RULE_RE: Final = re.compile(
    r"làm tròn|chính xác đến|đến hàng|đến chữ số|chữ số thập phân|xấp xỉ|gần đúng|kết quả lấy|lấy .{0,15}chữ số",
    re.IGNORECASE,
)
COUNT_TRUE_RE: Final = re.compile(
    r"(mệnh đề|phát biểu|khẳng định|nhận định|ý)\s+(nào\s+)?đúng|"
    r"có bao nhiêu .{0,40}(?:đúng|sai|(?:là(?:\s+một)?|không\s+phải\s+là)\s+mệnh\s+đề)",
    re.IGNORECASE,
)
LISTED_ITEMS_RE: Final = re.compile(r"(?:^|\s)a\s*[).]\s.+?(?:^|\s)b\s*[).]\s", re.IGNORECASE | re.DOTALL)
COMPUTATION_RE: Final = re.compile(
    r"tham số|giá trị của\s+\$?[a-z]|giá trị của\s+biểu\s+thức|"
    r"tìm\s+\$?[a-z]\$?(?:\s|,|$)|"
    r"tìm\s+(?:tất\s+cả\s+)?(?:các\s+)?(?:giá\s+trị|số\s+nguyên|nhiệt|cường\s+độ|điện\s+trở|"
    r"suất\s+điện\s+động|năng\s+lượng|áp\s+suất|thể\s+tích|quãng\s+đường|vận\s+tốc|tốc\s+độ|gia\s+tốc|thời\s+gian|"
    r"khối\s+lượng|hệ\s+số|tổng|tích|số\s+nghiệm|nghiệm|xác\s+suất|độ\s+lớn|số\s+điểm)|"
    r"giải\s+(hệ\s+)?(bất\s+)?phương trình|"
    r"\btính\b|tính toán|xác định\s+(giá trị|độ lớn|cường độ|khối lượng|vận tốc|gia tốc|lực|công|nhiệt|góc)|"
    r"cực trị|cực đại|cực tiểu|đồng biến|nghịch biến|tiệm cận|đạo hàm|tiếp tuyến|diện tích|thể tích|"
    r"số\s+trung\s+(?:bình|vị)|trung\s+(?:bình|vị)|tứ\s+phân\s+vị|khoảng\s+biến\s+thiên|"
    r"khoảng\s+tứ\s+phân\s+vị|phương\s+sai|độ\s+lệch\s+chuẩn|\bmốt\b|"
    r"khoảng cách|chu kì|tần số|bước sóng|độ cứng|moment|bằng bao nhiêu|là bao nhiêu|xác suất để|"
    r"bao nhiêu\s+(?:điểm|cặp|quyển|ngày|cách|lần|nghiệm|mol|gam|g|kg|mg|lít|ml|"
    r"cm|centimét|xentimét|mm|milimét|m|mét|km|kilômét|giây|s|phút|giờ|h|độ|rad|"
    r"J|kJ|W|kW|V|kV|A|mA|N|Pa|atm|K|Hz|kHz|MHz|phần\s+tử|triệu|tỉ)|tối đa bao nhiêu",
    re.IGNORECASE,
)
DRAW_RE: Final = re.compile(
    r"(?:hãy\s+vẽ\s+hình\s+minh\s+họa|"
    r"vẽ\s+(?:phác\s+(?:trên\s+cùng\s+một\s+)?)?"
    r"(?:đồ\s+thị|bảng\s+biến\s+thiên|sơ\s+đồ\s+mạch|đường\s+đặc\s+trưng))",
    re.IGNORECASE,
)
OTHER_ASK_RE: Final = re.compile(r"\b(tính|tìm|xác định|giải|chứng minh|biện luận|khảo sát)\b", re.IGNORECASE)
VISUAL_CUE_RE: Final = re.compile(
    r"(?:hình|đồ thị|bảng biến thiên|bảng xét dấu|sơ đồ|biểu đồ|bên dưới|bên cạnh|như sau|"
    r"dưới đây|miền không|gạch chéo|mặt phẳng nghiêng|mạch điện|thí nghiệm|quan sát|kí hiệu|"
    r"biển báo|vẽ\s+hình|trên\s+trục)",
    re.IGNORECASE,
)
_REQUIRED_FIGURE_RE: Final = re.compile(
    r"(?:\b(?:như|ở|trong)\s+hình(?!\s*(?:chiếu|vuông|chữ\s+nhật|thoi|bình\s+hành|thang|tròn|nón|trụ|cầu|"
    r"chóp|hộp|lăng\s+trụ|tam\s+giác|tứ\s+giác|ngũ\s+giác|lục\s+giác|phẳng|học|dạng|thành))"
    r"(?:\s+(?:bên|vẽ|dưới|sau|trên|\d+(?:\.\d+)?))?\b"
    r"|\bhình\s+(?:vẽ\s+)?bên(?:\s+dưới)?\b"
    r"|\bđồ\s+thị\s+như\s+hình\b|\bbảng\s+biến\s+thiên\s+như\s+hình\b|\bsơ\s+đồ\s+(?:mạch\s+điện\s+)?(?:như\s+hình|bên)\b)",
    re.IGNORECASE,
)

Fingerprint = tuple[str, tuple[str, ...], int, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class AssetProbe:
    """What the gatekeeper learned about one stored image (None in the probe map: missing / unreadable)."""

    width: int
    height: int
    asset_role: str | None = None


# Codes of crawled (CRW-), uploaded-PDF (PDF-), generated (SIM-) and legacy (LEG-) origin: their OWNED or
# ALLOWED_DERIVATIVE would be a self-declaration, so no machine step ever grants it (gate, public promotion).
THIRD_PARTY_ORIGIN_PREFIXES = ("CRW-", "PDF-", "SIM-", "LEG-")


@dataclass(frozen=True, slots=True)
class GateSnapshot:
    """One draft version as the gate sees it (read by `questions.internal.gate_hooks`)."""

    tenant_id: uuid.UUID
    question_id: uuid.UUID
    version_id: uuid.UUID
    stable_code: str
    item_type: str
    exam_framework_tags: tuple[str, ...]
    taxonomy_node_id: uuid.UUID | None
    taxonomy_node_type: str | None
    stem_json: Mapping[str, Any]
    options_json: tuple[Mapping[str, Any], ...]
    option_row_keys: tuple[str, ...]
    answer_schema: Mapping[str, Any]
    rationale: Mapping[str, Any]
    asset_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    is_immutable: bool = False
    publication_status: str = "DRAFT"
    taxonomy_code_path: str | None = None
    rights_status: str = "PENDING_REVIEW"

    @property
    def rights_held(self) -> bool:
        """A PENDING_REVIEW question of crawled or self-declared origin: the gate may verify it, never clear its
        rights (a person decides those) nor publish it."""
        return self.rights_status == "PENDING_REVIEW" and self.stable_code.startswith(THIRD_PARTY_ORIGIN_PREFIXES)

    @property
    def stem_text(self) -> str:
        return str(self.stem_json.get("text", ""))

    @property
    def drag_drop(self) -> Mapping[str, Any] | None:
        value = self.stem_json.get("drag_drop")
        return value if isinstance(value, Mapping) else None


@dataclass(frozen=True, slots=True)
class Violation:
    rule: int
    code: str
    message: str
    disposition: str = REVIEW


@dataclass(frozen=True, slots=True)
class Classification:
    item_type: str
    answer_schema: dict[str, Any]
    tags: tuple[str, ...]
    changed: bool


# --- text helpers ---------------------------------------------------------------------------------


def normalize_text(value: str) -> str:
    """Lower-case NFC text with collapsed whitespace: the comparison form of the duplicate fingerprint."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def fingerprint_of_json(stem_json: Mapping[str, Any], options_json: Sequence[Mapping[str, Any]]) -> Fingerprint:
    """`(normalized_stem, normalized_options, media_count, drag_drop_slots)` of a stored version."""
    drag = stem_json.get("drag_drop")
    slots = drag.get("slots", ()) if isinstance(drag, Mapping) else ()
    return (
        normalize_text(str(stem_json.get("text", ""))),
        tuple(normalize_text(str(o.get("text", ""))) for o in options_json),
        len(stem_json.get("media") or ()),
        tuple(normalize_text(str(x.get("prompt", ""))) for x in slots if isinstance(x, Mapping)),
    )


# --- classification SHORT_NUMERIC <-> ESSAY ---------------------------------------------------------


ESSAY_NON_NUMERIC_CUE_RE: Final = re.compile(
    r"\b(?:chứng\s+minh|giải\s+thích|vì\s+sao|tại\s+sao|so\s+sánh|nêu|kể\s+tên|phát\s+biểu)\b",
    re.IGNORECASE,
)
_RUBRIC_DISQUALIFIER_RE: Final = re.compile(r"[;<>±]|hoặc|(?:\ba\)|\bb\))|\\le|\\ge|\\ne", re.IGNORECASE)
_RUBRIC_FRAC_RE: Final = re.compile(r"\\d?frac\{\s*(-?\d+)\s*\}\{\s*(\d+)\s*\}")
_RUBRIC_SINGLE_NUM_RE: Final = re.compile(
    r"^\s*(?:(?:[A-Za-z][A-Za-z0-9_']*(?:\([^()\n]{1,12}\))?(?:\s+[A-Za-z][A-Za-z0-9_']*(?:\([^()\n]{1,12}\))?){0,2}|"
    r"Đáp\s*(?:số|án)|Kết\s*quả|"
    r"(?:Giá\s*trị|Tổng(?:\s+bình\s+phương)?|Số(?:\s+(?:ngày|lần|điểm|trung\s+(?:bình|vị)))?|"
    r"Trung\s+(?:bình|vị)|Tứ\s+phân\s+vị(?:\s+thứ\s+\S+)?|Mốt|Phương\s+sai|Độ\s+lệch\s+chuẩn|"
    r"Khoảng\s+(?:biến\s+thiên|tứ\s+phân\s+vị)|"
    r"Chiều\s+dài|Tốc\s+độ|Vận\s+tốc|Gia\s+tốc|Góc|Cường\s+độ|Khối\s+lượng|Thể\s+tích|Độ\s+tăng)"
    r"(?:\s+.{1,60}?)?)\s*(?:=|\\approx|≈|:|bằng|là)\s*"
    r"(?:[A-Za-z][A-Za-z0-9_']*(?:\([^()\n]{1,12}\))?(?:\s+[A-Za-z][A-Za-z0-9_']*)?\s*(?:=|\\approx|≈)\s*)?)?"
    r"(-?\d+(?:[.,]\d+)?)\s*"
    r"(?:\(?(?:%|cm/s\^?2|m/s\^?2|m\^?3|cm\^?3|cm|mm|m|km|kg|gam|g|mg|s|giây|phút|giờ|h|J|kJ|W|kW|V|kV|A|mA|N/m|N|C|"
    r"Hz|kHz|MHz|m/s|cm/s|lít|mol|Pa|atm|K|eV|MeV|Omega|\^?\\circ|độ|điểm\s+cực\s+trị|lần)\)?)?\s*$",
    re.IGNORECASE,
)


def _short_value(answer_schema: Mapping[str, Any]) -> str | None:
    raw = answer_schema.get("value")
    if raw is None or isinstance(raw, bool):
        return None
    return str(raw).strip().replace(",", ".").replace("−", "-")


def extract_single_number_from_rubric(rubric: Any) -> str | None:
    """Extract one unambiguous scalar number from a concise 1-part ESSAY rubric, or None."""
    if not isinstance(rubric, str):
        return None
    text = rubric.strip()
    if not text or len(text) > 120 or _RUBRIC_DISQUALIFIER_RE.search(text):
        return None
    text = re.sub(r"\\text\{([^{}]*)\}", r"\1", text)
    text = _RUBRIC_FRAC_RE.sub(lambda m: str(int(m.group(1)) / int(m.group(2))).rstrip("0").rstrip("."), text)
    text = re.sub(r"\^\s*\{\s*\\circ\s*\}|\^\\circ|°", " độ", text)
    text = (
        text.replace("{,}", ".")
        .replace("\\approx", " ≈ ")
        .replace("$", "")
        .replace("^\\circ", " độ")
        .replace("\\", "")
        .replace("{", "")
        .replace("}", "")
        .strip()
        .rstrip(".")
    )
    m = _RUBRIC_SINGLE_NUM_RE.fullmatch(text)
    if m is None:
        return None
    norm = m.group(1).replace(",", ".").replace("−", "-")
    return norm if SHORT_VALUE_RE.match(norm) else None


def is_count_true_statements(stem_text: str) -> bool:
    """A 'how many of a), b), c), d) are true' question: a counting answer, not a computation."""
    return bool(COUNT_TRUE_RE.search(stem_text)) or bool(LISTED_ITEMS_RE.search(stem_text))


def is_computation(stem_text: str) -> bool:
    return bool(COMPUTATION_RE.search(stem_text)) and not is_count_true_statements(stem_text)


def qualifies_as_short_numeric(value: str, stem_text: str) -> bool:
    """One plain number of at most 4 characters; a long decimal needs a rounding rule in the stem."""
    if not SHORT_VALUE_RE.match(value) or len(value) > MAX_SHORT_CHARS:
        return False
    fraction = value.partition(".")[2]
    return not (len(fraction) >= 3 and not ROUNDING_RULE_RE.search(stem_text))


def qualifies_essay_for_short_numeric(value: str, stem_text: str) -> bool:
    """4-box GDPT 2018 rule for promoting a 1-part ESSAY to SHORT_NUMERIC + ALSO_ESSAY:
    single-part computation only; total length <= 4 chars (`-999..9999` or decimals <= 4 chars)."""
    if LISTED_ITEMS_RE.search(stem_text) or ESSAY_NON_NUMERIC_CUE_RE.search(stem_text):
        return False
    return qualifies_as_short_numeric(value, stem_text)


def classify_short_answer(
    *,
    item_type: str,
    stem_text: str,
    answer_schema: Mapping[str, Any],
    rationale: Mapping[str, Any],
    tags: Sequence[str],
) -> Classification:
    """Decide item type, answer shape and the `ALSO_ESSAY` tag of a single-number answer.

    Unified 4-box GDPT 2018 bounds (<= 4 chars: integers `-999..9999`, reals <= 4 chars counting `-` and `.`):
    for 1-part ESSAY drafts carrying an unambiguous scalar numeric value/rubric, promotes when
    `qualifies_essay_for_short_numeric` and `is_computation` both hold.
    """
    current_tags = tuple(dict.fromkeys(tags))
    if item_type not in ("SHORT_NUMERIC", "ESSAY") or DRAG_DROP_TAG in current_tags:
        return Classification(item_type, dict(answer_schema), current_tags, False)
    value = _short_value(answer_schema)
    if item_type == "ESSAY" and value is None:
        value = extract_single_number_from_rubric(answer_schema.get("rubric"))
    if value is None:
        return Classification(item_type, dict(answer_schema), current_tags, False)

    base_tags = tuple(t for t in current_tags if t != ALSO_ESSAY)
    is_multi_part_essay = bool(LISTED_ITEMS_RE.search(stem_text) and not COUNT_TRUE_RE.search(stem_text))
    if item_type == "ESSAY":
        promote = qualifies_essay_for_short_numeric(value, stem_text) and is_computation(stem_text)
    else:
        promote = not is_multi_part_essay and qualifies_as_short_numeric(value, stem_text)

    if promote:
        new_type, schema = "SHORT_NUMERIC", {"value": value}
        new_tags = (*base_tags, ALSO_ESSAY) if is_computation(stem_text) else base_tags
    else:
        kept = answer_schema.get("rubric")
        if isinstance(kept, str) and kept.strip():  # an ESSAY keeps the rubric and points it already has
            schema: dict[str, Any] = {"rubric": kept, "max_points": answer_schema.get("max_points", ESSAY_SHORT_POINTS)}
        else:
            steps = str(rationale.get("solution_steps") or "").strip()
            rubric = f"Đáp số: {value}." + (f" {steps}" if steps else " Trình bày đầy đủ các bước tính toán.")
            schema = {"rubric": rubric, "max_points": ESSAY_SHORT_POINTS}
        new_type, new_tags = "ESSAY", base_tags
    changed = (new_type, schema, new_tags) != (item_type, dict(answer_schema), current_tags)
    return Classification(new_type, schema, new_tags, changed)


# --- the 12 rules ------------------------------------------------------------------------------------


def _texts(s: GateSnapshot) -> list[str]:
    out = [s.stem_text, *(str(o.get("text", "")) for o in s.options_json)]
    if isinstance(s.answer_schema.get("rubric"), str):
        out.append(str(s.answer_schema["rubric"]))
    drag = s.drag_drop
    if drag:
        out.extend(c for c in drag.get("bank", ()) if isinstance(c, str))
        out.extend(str(x.get("prompt", "")) for x in drag.get("slots", ()) if isinstance(x, Mapping))
    return out


def _rule_choice(s: GateSnapshot, out: list[Violation]) -> None:
    keys = tuple(str(o.get("key")) for o in s.options_json)
    if keys != ("A", "B", "C", "D") or s.option_row_keys != ("A", "B", "C", "D"):
        out.append(Violation(3, "CHOICE_OPTIONS_NOT_ABCD", "SINGLE_CHOICE needs exactly the options A, B, C, D"))
    for option in s.options_json:
        text = str(option.get("text", ""))
        if OPTION_PREFIX_RE.match(text):
            out.append(Violation(3, "OPTION_HAS_LETTER_PREFIX", f"option {option.get('key')} repeats its letter"))
        if ILLUSTRATION_PLACEHOLDER in text:
            out.append(Violation(3, "OPTION_IS_FIGURE_PLACEHOLDER", f"option {option.get('key')} is a placeholder"))
        if PLACEHOLDER_ONLY_OPTION_RE.fullmatch(text):
            out.append(
                Violation(
                    9,
                    "MISSING_FORMULA_HOLE",
                    f"option {option.get('key')} contains only a placeholder ellipsis",
                )
            )
    if (
        len(s.options_json) >= 2
        and not s.stem_json.get("media")
        and all(BARE_OPTION_LETTER_RE.fullmatch(str(o.get("text", ""))) for o in s.options_json)
    ):
        out.append(
            Violation(
                9,
                "MISSING_FORMULA_HOLE",
                "options are bare letters A..D without content or attached diagram",
            )
        )
    if has_figure_only_options(
        [str(o.get("text", "")) for o in s.options_json],
        has_media=bool(s.stem_json.get("media") or s.asset_ids),
    ):
        out.append(
            Violation(
                11,
                "MISSING_REQUIRED_FIGURE",
                "options reference Hình A..D / Đồ thị A..D without an attached figure",
            )
        )
    if s.answer_schema.get("correct_option") not in ("A", "B", "C", "D"):
        out.append(Violation(3, "NO_UNIQUE_CORRECT_OPTION", "correct_option must be one of A, B, C, D"))


_CLUSTER_ESSAY_TAIL_RE: Final = re.compile(
    r"(?:^|[.?!]\s*|\n\s*)(?:Hãy\s+)?(?:Giải|Chứng\s+(?:minh|tỏ)|Tính|Tìm|Viết|Lập|Vẽ)\b[^.?!\n]{0,40}:\s*$",
    re.IGNORECASE,
)
_CLUSTER_ESSAY_INLINE_SUB_RE: Final = re.compile(r"(?m)^\s*a\)\s+\S")
_CLUSTER_TF_CUE_RE: Final = re.compile(
    r"(?:đúng\s+hay\s+sai|đúng\s*/\s*sai|khẳng\s+định|mệnh\s+đề|phát\s+biểu|nhận\s+định|nhận\s+xét)",
    re.IGNORECASE,
)


def has_figure_only_options(option_texts: Sequence[str], *, has_media: bool) -> bool:
    """Return True when MCQ options only name Hình A..D / Đồ thị A..D without an attached figure."""
    return (
        len(option_texts) >= 2
        and not has_media
        and all(FIG_OPTION_PLACEHOLDER_RE.fullmatch(t) for t in option_texts)
    )


def is_cluster_essay_subparts(stem_text: str) -> bool:
    """Return True when a CLUSTER_TRUE_FALSE stem poses essay calculation/proof subparts."""
    return (
        bool(_CLUSTER_ESSAY_TAIL_RE.search(stem_text) or _CLUSTER_ESSAY_INLINE_SUB_RE.search(stem_text))
        and not _CLUSTER_TF_CUE_RE.search(stem_text)
    )


def is_pure_drawing_task(stem_text: str) -> bool:
    """Return True when stem asks purely to draw/sketch a graph, table, or circuit."""
    if not DRAW_RE.search(stem_text):
        return False
    sentences = re.split(r"[.?!;\n]", stem_text)
    return not any(OTHER_ASK_RE.search(x) for x in sentences if not DRAW_RE.search(x))


def _rule_cluster(s: GateSnapshot, out: list[Violation]) -> None:
    keys = tuple(str(o.get("key")) for o in s.options_json)
    if keys != ("a", "b", "c", "d") or s.option_row_keys != ("a", "b", "c", "d"):
        out.append(Violation(4, "CLUSTER_STATEMENTS_NOT_ABCD", "CLUSTER_TRUE_FALSE needs exactly a, b, c, d"))
    for option in s.options_json:
        if PLACEHOLDER_ONLY_OPTION_RE.fullmatch(str(option.get("text", ""))):
            out.append(
                Violation(
                    9,
                    "MISSING_FORMULA_HOLE",
                    f"statement {option.get('key')} contains only a placeholder ellipsis",
                )
            )
    if (
        len(s.options_json) >= 2
        and not s.stem_json.get("media")
        and all(BARE_OPTION_LETTER_RE.fullmatch(str(o.get("text", ""))) for o in s.options_json)
    ):
        out.append(
            Violation(
                9,
                "MISSING_FORMULA_HOLE",
                "cluster statements are bare letters a..d without content or attached diagram",
            )
        )
    if is_cluster_essay_subparts(s.stem_text):
        out.append(
            Violation(
                4,
                "CLUSTER_IS_ESSAY_SUBPARTS",
                "CLUSTER_TRUE_FALSE stem has essay calculation/proof subparts without True/False wording",
            )
        )
    statements = s.answer_schema.get("statements")
    ok = (
        set(s.answer_schema) == {"statements"}
        and isinstance(statements, Mapping)
        and set(statements) == {"a", "b", "c", "d"}
        and all(isinstance(v, bool) for v in statements.values())
    )
    if not ok:
        out.append(Violation(4, "CLUSTER_ANSWER_SCHEMA_INVALID", 'answer_schema must be {"statements": {a..d: bool}}'))


def _rule_short(s: GateSnapshot, out: list[Violation]) -> None:
    if s.options_json or s.option_row_keys:
        out.append(Violation(5, "SHORT_HAS_OPTIONS", "SHORT_NUMERIC must have no options"))
    value = s.answer_schema.get("value")
    if not isinstance(value, str) or not SHORT_VALUE_RE.match(value) or len(value) > MAX_SHORT_CHARS:
        out.append(Violation(5, "SHORT_VALUE_INVALID", "value must be a plain number of at most 4 characters"))


def _rule_essay(s: GateSnapshot, out: list[Violation]) -> None:
    if s.options_json or s.option_row_keys:
        out.append(Violation(6, "ESSAY_HAS_OPTIONS", "ESSAY must have no options"))
    if ALSO_ESSAY in s.exam_framework_tags:
        out.append(Violation(6, "ESSAY_TAGGED_ALSO_ESSAY", "an ESSAY must not carry ALSO_ESSAY"))
    rubric = s.answer_schema.get("rubric")
    if not isinstance(rubric, str) or not rubric.strip():
        out.append(Violation(6, "ESSAY_RUBRIC_EMPTY", "ESSAY needs a rubric"))
    else:
        if any(marker.lower() in rubric.lower() for marker in BAD_RUBRIC_MARKERS) or rubric.strip().lower() in (
            "đúng",
            "sai",
            "đ",
            "s",
            "true",
            "false",
        ):
            out.append(Violation(6, "ESSAY_RUBRIC_PLACEHOLDER", "the rubric is a placeholder"))
        if (
            re.fullmatch(
                r"(?:(?:chọn|đáp\s*án|phương\s*án|câu|đúng|là)\s+)*(?:[:\-]\s*)?[A-H](?:\s*\.)?",
                rubric.strip(),
                re.IGNORECASE,
            )
            or re.search(
                r"\bchọn\s+phương\s+án\s+[A-H]\b|\bcác\s+lựa\s+chọn\s+[A-H]\s*,",
                rubric,
                re.IGNORECASE,
            )
        ):
            out.append(
                Violation(
                    6,
                    "ESSAY_MCQ_LETTER_RUBRIC",
                    "an ESSAY rubric must not be a bare multiple-choice letter such as 'Chọn D'",
                )
            )
        if MCQ_IN_TEXT_RE.search(rubric):
            out.append(
                Violation(
                    6,
                    "ESSAY_RUBRIC_IS_ANOTHER_MCQ",
                    "the essay rubric holds a stray A./B. multiple-choice question from another item",
                )
            )
        if DRAG_DROP_TAG not in s.exam_framework_tags and (
            len(ESSAY_TF_VERDICT_RE.findall(rubric)) >= 2
            or (
                re.search(r"(?m)^\s*a\)\s+.+\n+\s*b\)\s+", s.stem_text) is not None
                and re.search(
                    r"(?:^\s*|(?:\b[a-d]\)\s*)|[;\n,.]\s*)(?:Đúng|Sai)\s*(?:$|[;\n,.])",
                    rubric,
                    re.IGNORECASE,
                )
                is not None
                and "$" not in rubric[:20]
            )
            or (
                re.search(
                    r"\|[^\n]*\b(?:Phát\s*biểu|Mệnh\s*đề|Khẳng\s*định)\b[^\n]*(?:Đúng|Sai)",
                    s.stem_text,
                    re.IGNORECASE,
                )
                is not None
            )
        ):
            out.append(
                Violation(
                    6,
                    "ESSAY_LEAKED_TRUE_FALSE",
                    "an ESSAY contains True/False sub-items a)..d) and must be CLUSTER_TRUE_FALSE or reviewed",
                )
            )


def _rule_drag_drop(s: GateSnapshot, out: list[Violation]) -> None:
    def bad(code: str, message: str) -> None:
        out.append(Violation(7, code, message))

    if s.item_type != "ESSAY":
        bad("DRAG_DROP_NOT_ESSAY", "a drag-and-drop question is stored as ESSAY")
    if DRAG_DROP_TAG not in s.exam_framework_tags:
        bad("DRAG_DROP_TAG_MISSING", "exam_framework_tags must contain DRAG_DROP")
    drag = s.drag_drop
    if drag is None:
        bad("DRAG_DROP_MISSING", "stem_json.drag_drop is missing")
        return
    if "answers" in drag:
        bad("DRAG_DROP_ANSWERS_LEAK", "stem_json.drag_drop must not contain the answers")
    if BLANK in s.stem_text:
        bad("DRAG_DROP_BLANK_IN_TEXT", "stem_json.text must not contain {{blank}}")
    kind = drag.get("kind")
    raw_bank = list(drag.get("bank", ()))
    bank = [c for c in raw_bank if isinstance(c, str)]
    slots = [x for x in drag.get("slots", ()) if isinstance(x, Mapping)]
    if kind not in ("FILL_BLANK", "MATCHING") or not slots or len(bank) != len(raw_bank):
        bad("DRAG_DROP_SHAPE_INVALID", "drag_drop needs kind FILL_BLANK|MATCHING, a bank of strings and slots")
        return
    slot_keys = [str(x.get("key", "")) for x in slots]
    if not all(slot_keys) or len(set(slot_keys)) != len(slot_keys):
        bad("DRAG_DROP_SLOT_KEYS_INVALID", "slot keys must be unique and not empty")
    if kind == "FILL_BLANK":
        if len(bank) < 3:
            bad("DRAG_DROP_BANK_TOO_SMALL", "FILL_BLANK needs at least 3 chips in the bank")
        for slot in slots:
            if str(slot.get("prompt", "")).count(BLANK) != 1:
                bad("DRAG_DROP_SLOT_BLANK_COUNT", f"slot {slot.get('key')} must contain exactly one {BLANK}")
    answers = s.answer_schema.get("drag_drop_answers")
    if not isinstance(answers, Mapping) or set(answers) != set(slot_keys):
        bad("DRAG_DROP_ANSWERS_MISSING", "answer_schema.drag_drop_answers must name every slot")
        return
    needed = Counter(str(v) for v in answers.values())
    have = Counter(bank)
    if any(chip not in have for chip in needed):
        bad("DRAG_DROP_ANSWER_NOT_IN_BANK", "every answer must be a chip of the bank")
    elif any(have[chip] < n for chip, n in needed.items()):
        bad("DRAG_DROP_BANK_SHORT_OF_CHIPS", "the bank holds fewer copies of a chip than the answers use")


def _rule_assets(s: GateSnapshot, probes: Mapping[uuid.UUID, AssetProbe | None], out: list[Violation]) -> None:
    media = [m for m in (s.stem_json.get("media") or ()) if isinstance(m, Mapping)]
    ids: set[uuid.UUID] = set()
    for m in media:
        try:
            ids.add(uuid.UUID(str(m.get("asset_id"))))
        except ValueError:
            out.append(Violation(11, "MEDIA_ASSET_ID_INVALID", "a media entry has no valid asset_id"))
        kinds = {str(m.get(k, "")).upper() for k in ("kind", "role", "classification", "tag")}
        if kinds & FORBIDDEN_MEDIA_KINDS:
            out.append(Violation(11, "MEDIA_NOT_A_FIGURE", f"media {m.get('asset_id')} is not a real figure"))
    if len(ids) != len(media) or ids != set(s.asset_ids):
        out.append(Violation(11, "MEDIA_ASSETS_OUT_OF_SYNC", "stem_json.media and question_assets must match 1:1"))
    for asset_id in ids:
        probe = probes.get(asset_id)
        if probe is None or probe.width < MIN_IMAGE_SIDE or probe.height < MIN_IMAGE_SIDE:
            out.append(Violation(11, "MEDIA_IMAGE_UNUSABLE", f"asset {asset_id} is missing, unreadable or under 10x10"))
        elif (probe.asset_role or "").upper() in FORBIDDEN_MEDIA_KINDS:
            out.append(Violation(11, "MEDIA_NOT_A_FIGURE", f"asset {asset_id} is {probe.asset_role}"))
    if len(media) >= 2:
        combined_text = " ".join(
            [s.stem_text, *(str(o.get("text", "")) for o in s.options_json)]
        )
        if not VISUAL_CUE_RE.search(combined_text):
            out.append(
                Violation(
                    11,
                    "MEDIA_SPURIOUS_MULTI_FIGURE",
                    "purely textual question unexpectedly carries multiple attached images",
                )
            )
    if not media and _REQUIRED_FIGURE_RE.search(s.stem_text) and not re.search(r"\|\s*---", s.stem_text):
        out.append(
            Violation(
                11,
                "MISSING_REQUIRED_FIGURE",
                "the stem explicitly refers to an accompanying figure ('như hình', 'ở hình bên') but media is empty",
            )
        )
    combined_figs_text = " ".join([s.stem_text, *(str(o.get("text", "")) for o in s.options_json)])
    fig_nums = {int(m.group(1)) for m in re.finditer(r"\bHình\s+(\d+)\b", combined_figs_text, re.IGNORECASE)}
    if fig_nums and len(fig_nums) >= 2 and (
        (len(media) >= 2 and len(media) < len(fig_nums))
        or (len(fig_nums) >= 3 and bool(set(range(1, max(fig_nums) + 1)) - fig_nums))
    ):
        out.append(
            Violation(
                11,
                "MISSING_REFERENCED_FIGURES",
                "numbered figures referenced in the question are missing or skipped",
            )
        )


def check_zero_defect(
    s: GateSnapshot,
    *,
    asset_probes: Mapping[uuid.UUID, AssetProbe | None] | None = None,
    published_fingerprints: frozenset[Fingerprint] = frozenset(),
) -> tuple[Violation, ...]:
    """Apply the 12 hard rules; every violation is reported, none is short-circuited."""
    out: list[Violation] = []
    if s.taxonomy_node_id is None or s.taxonomy_node_type != "SKILL":  # 1
        out.append(Violation(1, "TAXONOMY_NOT_SKILL", "primary_taxonomy_node_id must exist and be a SKILL node"))
    if SGK_TAG not in s.exam_framework_tags:  # 2
        out.append(Violation(2, "SGK_TAG_MISSING", "exam_framework_tags must contain SGK_KNTT"))
    if s.item_type == "SINGLE_CHOICE":  # 3
        _rule_choice(s, out)
    elif s.item_type == "CLUSTER_TRUE_FALSE":  # 4
        _rule_cluster(s, out)
    elif s.item_type == "SHORT_NUMERIC":  # 5
        _rule_short(s, out)
    elif s.item_type == "ESSAY":  # 6
        _rule_essay(s, out)
    else:
        out.append(Violation(0, "ITEM_TYPE_NOT_AUTO_PUBLISHABLE", f"{s.item_type} is not published automatically"))
    if DRAG_DROP_TAG in s.exam_framework_tags or s.drag_drop is not None:  # 7
        _rule_drag_drop(s, out)
    texts = _texts(s)
    stem_and_opts = [s.stem_text, *(str(o.get("text", "")) for o in s.options_json)]
    if any(marker in t for t in texts for marker in LEAK_MARKERS) or any(
        STEM_ONLY_LEAK_RE.search(t) for t in stem_and_opts
    ):  # 8
        out.append(Violation(8, "SOLUTION_LEAK", "the question text contains a solution marker"))
    if (
        any(rx.search(t) for t in texts for rx in BROKEN_ESCAPE_RES)
        or any("$" not in t and GLUED_TRIG_NO_MATH_RE.search(t) for t in texts)
        or any(_has_ocr_or_escape_debris(t) for t in texts)
    ):  # 9
        out.append(
            Violation(9, "BROKEN_ESCAPE", "the text contains a control character, OCR debris, or broken LaTeX")
        )
    if STEM_QUESTION_PREFIX_RE.search(s.stem_text):
        out.append(
            Violation(9, "STEM_HAS_QUESTION_PREFIX", "the stem still starts with a 'Câu N'/'Bài N' source prefix")
        )
    if (
        MERGED_QUESTION_RE.search(s.stem_text)
        or len(re.findall(r"(?m)^\|\s*:?-{2,}:?\s*\|", s.stem_text)) >= 2
        or (s.item_type in ("SHORT_NUMERIC", "ESSAY") and MCQ_STEM_CORRUPTED_RE.search(s.stem_text))
    ):
        out.append(
            Violation(
                9,
                "MERGED_ADJACENT_QUESTION",
                "the stem merged text or table cells from an adjacent question",
            )
        )
    if EMPTY_SUBITEM_RE.search(s.stem_text):
        out.append(
            Violation(9, "MISSING_FORMULA_HOLE", "the stem has an empty sub-item missing its mathematical expression")
        )
    if any(BROKEN_TABLE_SEP_RE.search(t) for t in texts):
        out.append(Violation(9, "BROKEN_MARKDOWN_TABLE", "a Markdown table separator was mangled into ';'"))
    if any("$" not in t and UNFORMATTED_POLY_RE.search(t) for t in texts):
        out.append(
            Violation(9, "UNFORMATTED_POLYNOMIAL", "polynomial superscripts like x3 must be formatted as $x^3$")
        )
    if any(EXTERNAL_URL_RE.search(t) for t in texts):
        out.append(
            Violation(9, "EXTERNAL_URL_IN_TEXT", "external HTTP/Markdown image URLs are not allowed in question text")
        )
    if any(MISSING_FORMULA_HOLE_RE.search(t) or DROPPED_MID_FORMULA_RE.search(t) for t in texts):
        out.append(Violation(9, "MISSING_FORMULA_HOLE", "the text has a blank gap where a math formula was dropped"))
    if any(
        FLATTENED_PHYS_SCI_RE.search(_MATH_SPAN_MASK_RE.sub(" ", t))
        or FLATTENED_PHYS_UNIT_RE.search(_MATH_SPAN_MASK_RE.sub(" ", t))
        or INLINE_FLATTENED_SCI_RE.search(t)
        for t in texts
    ):
        out.append(
            Violation(
                9,
                "FLATTENED_SCIENTIFIC_NOTATION",
                "flattened scientific notation or SI unit exponent (e.g. 1028, 10-19, m-3, m/s2) must use LaTeX",
            )
        )
    if any(_has_malformed_latex_delimiters(t) or EMPTY_VEC_CMD_RE.search(t) for t in texts):
        out.append(
            Violation(
                9,
                "MALFORMED_LATEX_DELIMITERS",
                "unbalanced '$' / '$$' delimiters or stray '\\$' inside math spans break KaTeX rendering",
            )
        )
    stem_stripped = s.stem_text.strip()
    if (
        (stem_stripped.endswith("|") and not PROMPT_CUE_RE.search(stem_stripped))
        or (not s.options_json and INCOMPLETE_COLON_COMMAND_RE.search(stem_stripped))
        or (
            IMAGE_ONLY_STUB_END_RE.search(stem_stripped)
            and not PROMPT_CUE_RE.search(stem_stripped)
            and not ESSAY_ASK_RE.search(stem_stripped)
        )
    ):
        out.append(
            Violation(
                9,
                "STEM_INCOMPLETE_NO_PROMPT",
                "the stem ends on a table or image reference without asking a question",
            )
        )
    cp = s.taxonomy_code_path or ""
    joined = " ".join(stem_and_opts)
    if cp.startswith(("k12.math.toan_10.c6", "k12.math.toan_10.c7")):
        if STATS_ONLY_CUE_RE.search(joined) and not FUNC_GEOM_CUE_RE.search(joined):
            out.append(
                Violation(1, "TOPIC_TEXT_MISMATCH", "statistics question text contradicts functions/geometry topic")
            )
    elif cp.startswith("k12.physics.vat_li_12."):
        parts = cp.split(".")
        chap = parts[3] if len(parts) > 3 else ""
        own_pair = P12_CHAPTER_DOMAIN_RES.get(chap)
        if own_pair is not None:
            own_rx, _ = own_pair
            other_strict = any(
                strict_rx.search(joined)
                for other_chap, (_, strict_rx) in P12_CHAPTER_DOMAIN_RES.items()
                if other_chap != chap
            )
            if other_strict and not own_rx.search(joined):
                out.append(
                    Violation(1, "TOPIC_TEXT_MISMATCH", f"physics 12 text contradicts assigned chapter {chap}")
                )
    if is_pure_drawing_task(s.stem_text):
        out.append(Violation(10, "DRAWING_TASK", "a pure drawing task cannot be answered or graded", QUARANTINE))  # 10
    _rule_assets(s, asset_probes or {}, out)  # 11
    if fingerprint_of_json(s.stem_json, s.options_json) in published_fingerprints:  # 12
        out.append(Violation(12, "DUPLICATE_OF_PUBLISHED", "an identical question is already published", QUARANTINE))
    return tuple(out)
