"""Readable names for exam papers harvested from the public THPT Drive (pure, no I/O).

Drive file names are noisy: `07. TRƯỜNG THCS -THPT NGUYỄN KHUYẾN - TPHCM (Thi thử TN THPT 2025 môn Toán)_j1t1c2sPPp
.docx`, `01 - Thi Thử THPT 2025 - Trần Thị Tách - Hải Dương.docx`, `2025_ĐỀ SỐ 1_GDKT-PL12_TikTok@thptqg2025.pdf`. This
module turns one into a catalogue title in the style of the big Vietnamese exam sites:

    Đề thi thử TN THPT 2025 môn Toán – Trường THCS-THPT Nguyễn Khuyến (TP Hồ Chí Minh)

plus a URL slug, a group key that collapses the re-uploads of one paper (`_j1t1c2sPPp`, `(1)`, en-dash vs hyphen,
`_DE`/`_DA`/`(GV)`/`(HS)` companions, the `mã đề` permutations) and a source class that decides where it may go:

* ``SCHOOL_EXAM``: set by a school, a provincial department (Sở), a cluster or the Ministry (Bộ). Their authors publish
  these openly, so the product owner cleared them for the public catalogue (always with the source named).
* ``REVIEW_SET``: practice sets by teachers, publishers or channels (`Đề số 3 - Tổ 2`, `Bộ 10 đề…`). Internal study
  material only: edited and re-branded before learners see them.

Every rule matches an accent-folded copy of the name (`_fold`, one character per character) so the spans it finds can
be cut out of the original text with its diacritics intact.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

SCHOOL_EXAM = "SCHOOL_EXAM"
REVIEW_SET = "REVIEW_SET"

KIND_LABELS: dict[str, str] = {
    "CHINH_THUC": "Đề thi chính thức TN THPT",
    "THAM_KHAO": "Đề tham khảo TN THPT",
    "MINH_HOA": "Đề minh họa TN THPT",
    "THI_THU": "Đề thi thử TN THPT",
    "KSCL": "Đề khảo sát chất lượng TN THPT",
    "ON_THI": "Đề ôn thi TN THPT",
    "BO_DE": "Bộ đề ôn thi TN THPT",
    "HSG": "Đề thi học sinh giỏi lớp 12",
    "HOC_KY": "Đề kiểm tra học kì lớp 12",
}
# A `BO_DE` file holds many papers, so it never becomes one assessment (its questions still feed the bank).
SINGLE_PAPER_KINDS = frozenset(KIND_LABELS) - {"BO_DE"}
_SCHOOL_KINDS = frozenset({"CHINH_THUC", "THAM_KHAO", "MINH_HOA", "THI_THU", "KSCL", "HSG", "HOC_KY"})

_PROVINCES = (
    "An Giang", "Bà Rịa - Vũng Tàu", "Bạc Liêu", "Bắc Giang", "Bắc Kạn", "Bắc Ninh", "Bến Tre", "Bình Dương",
    "Bình Định", "Bình Phước", "Bình Thuận", "Cà Mau", "Cao Bằng", "Cần Thơ", "Đà Nẵng", "Đắk Lắk", "Đắk Nông",
    "Điện Biên", "Đồng Nai", "Đồng Tháp", "Gia Lai", "Hà Giang", "Hà Nam", "Hà Nội", "Hà Tĩnh", "Hải Dương",
    "Hải Phòng", "Hậu Giang", "Hòa Bình", "Hưng Yên", "Khánh Hòa", "Kiên Giang", "Kon Tum", "Lai Châu", "Lâm Đồng",
    "Lạng Sơn", "Lào Cai", "Long An", "Nam Định", "Nghệ An", "Ninh Bình", "Ninh Thuận", "Phú Thọ", "Phú Yên",
    "Quảng Bình", "Quảng Nam", "Quảng Ngãi", "Quảng Ninh", "Quảng Trị", "Sóc Trăng", "Sơn La", "Tây Ninh",
    "Thái Bình", "Thái Nguyên", "Thanh Hóa", "Thừa Thiên Huế", "Huế", "Tiền Giang", "TP Hồ Chí Minh", "Trà Vinh",
    "Tuyên Quang", "Vĩnh Long", "Vĩnh Phúc", "Yên Bái",
)  # fmt: skip
_PROVINCE_ALIASES = {
    "hcm": "TP Hồ Chí Minh", "tphcm": "TP Hồ Chí Minh", "tp hcm": "TP Hồ Chí Minh", "tp.hcm": "TP Hồ Chí Minh",
    "tp. hcm": "TP Hồ Chí Minh", "ho chi minh": "TP Hồ Chí Minh", "tp ho chi minh": "TP Hồ Chí Minh",
    "hn": "Hà Nội", "na": "Nghệ An", "bg": "Bắc Giang", "brvt": "Bà Rịa - Vũng Tàu", "br-vt": "Bà Rịa - Vũng Tàu",
    "ba ria vung tau": "Bà Rịa - Vũng Tàu", "vung tau": "Bà Rịa - Vũng Tàu", "tth": "Thừa Thiên Huế",
    "daklak": "Đắk Lắk",
}  # fmt: skip
_PROVINCE_KEYS: dict[str, str] = {}

# Tokens kept upper-case when an ALL-CAPS name is re-cased.
_ACRONYMS = frozenset(
    {"THPT", "THCS", "PTDTNT", "DTNT", "GDTX", "GDNN", "GD&ĐT", "GD", "ĐT", "TP", "HCM", "KHTN", "ĐHKHTN", "ĐHSP",
     "ĐHQG", "ĐHQGHN", "ĐHV", "ĐH", "PT", "TT", "KSCL", "KTCL", "TN", "HSG", "PTNK", "II", "III", "IV", "VI",
     "NQA", "GVC", "THCS-THPT"}
)  # fmt: skip

_SUBJECT_WORDS = (
    r"toan(?: hoc)?", r"vat l[iy]", r"hoa hoc", r"sinh hoc", r"sinhhoc", r"lich su", r"dia l[iy]", r"tieng anh",
    r"anh van", r"gdkt ?-? ?pl(?: ?12)?", r"giao duc kinh te(?: va| &)? phap luat", r"tin hoc", r"ngu van",
    r"cong nghe(?: nn| cn| nong nghiep| cong nghiep)?", r"ta ?12", r"ls ?12", r"su ?-? ?12",
)  # fmt: skip

# Phrases that describe the file rather than the paper.
_NOISE = (
    r"tik ?tok ?@? ?\S*", r"@\s?\S+", r"\(?\s*(?:da\s+)?phan\s+bien\s*\)?", r"\(?\s*hoan\s+thien\s*\)?",
    r"-?\s*da\s+tham\s+dinh", r"\.?\s*ban\s+sua(?:\s+sau\s+pb)?", r"\bnop\s+hdbm\b", r"\bfix\b[\w-]*",
    r"\bn?gvtvn\b", r"\bnhom\b", r"\bcopy of\b", r"\bban sao cua\b", r"\(\s*co dap an\s*\)",
    r"\bfile word co loi giai\b", r"\bco loi giai\b", r"\bloi giai\b", r"\bco dap an\b", r"\bdap an\b",
    r"\bcau truc moi\b", r"\(?\s*sach on luyen[^()]*\)?", r"\bde mau\b", r"\bmoi nhat\b", r"\bnew\b",
    r"\bfile word\b", r"\bword\b", r"\bk12\b", r"\blop 12\b", r"(?<![\w.])12(?![\w.+])", r"\bto\s*\d+\b",
    r"\bkiem tra\b", r"\bhd ?cham\b", r"\bhuong dan cham\b", r"\bhdc\b[\s\d\-]*", r"\bnop so\b", r"\bthu nghiem\b",
    r"\bbam sat\b", r"\bphat trien\b", r"\bbien soan theo form moi\b", r"\bminhhoa\b", r"(?:^|[\s\-])pb\s*$",
    r"\(?\s*(?:da\s+)?phanr?\s+bien\b\s*\)?", r"\(\s*da\s*$", r"\[[^\]]*\]?", r"^[^\[]*\]", r"\bmuc \d+d\+?",
    r"\bdapan\b", r"\bmatran\b", r"\bchi tiet\b", r"\bma le\b", r"\bma chan\b", r"\bgoc\b", r"\bv\d\b",
    r"\btap huan(?: thi)?\b", r"\bdoc lap xet tuyen.*$", r"(?<=\s)\d{1,2}\s*-\s*\d{1,2}\s*$",
    r"\bthi\s+\d{1,2}\.\d{1,2}\.?\s*", r"\bnh\s*$",
)  # fmt: skip
# Words that mark a teacher / channel set even inside a "trường, sở" folder.
_REVIEW_MARKERS = re.compile(r"\bseries\b|strong|\bvd-vdc\b|\bnhom\b|\bgv\b|\bdemo\b|\bgrammar\b|student")
_KIND_WORDS = (
    r"\b(?:tn|tot nghiep|ky thi)\s+thpt(?:\s*qg)?\b", r"\bthpt\s*qg\b", r"\bthptqg\d*\b", r"\btnthpt\b",
    r"\bde thi chinh thuc\b", r"\bchinh thuc\b", r"\bde tham khao\b", r"\btham khao\b", r"\bde minh hoa\b",
    r"\bdeminhhoa\b", r"\bminh hoa\b", r"\bde thi thu\b", r"\bthi thu\b", r"\bkhao sat chat luong\b",
    r"\bkiem tra chat luong\b", r"\bkhao sat\b", r"\bkscl\b", r"\bktcl\b", r"\btot nghiep\b", r"\btnpt\b",
    r"\btn\b", r"\bky thi\b", r"\bde thi\b", r"\bde on luyen\b", r"\bdeonluyen\b", r"\bde on thi\b", r"\bon thi\b",
    r"\bde\b", r"\bmon\b", r"\bformat\b", r"\bcua bo\b",
)  # fmt: skip
# What is left of a name that named nobody; merged with the province when there is one, else dropped.
_GENERIC_ORGS = frozenset(
    {"thpt", "truong", "truong thpt", "so", "so gd&dt", "chuyen", "thpt chuyen", "truong thpt chuyen", "cum",
     "lien truong", "cum truong", "cum truong thpt", "cum cac truong thpt", "thcs-thpt", "truong thcs-thpt"}
)  # fmt: skip
_VARIANT_TAIL = re.compile(r"(?:[\s\-(]+(?:de\s*da|de|da|key|gv|hs|hdg|ch|r)\)?)+\s*$", re.I)
_RANDOM_SUFFIX = re.compile(r"_(?=[A-Za-z0-9]*[A-Z])(?=[A-Za-z0-9]*[a-z0-9])[A-Za-z0-9]{10}(?=$|\s|\()")
_SKIP_FILE = re.compile(
    r"ma tran|\bbb gop y\b|ckhh|admin dang soan|quan trong can doc|huong dan lay|ban quyen|\bbia\b|muc luc|"
    r"\.ds_store|^~\$|^\._|dac ta|dinh chinh|^\s*\d*\s*$"
)


@dataclass(frozen=True, slots=True)
class ExamName:
    title: str
    slug: str
    group_key: str
    kind: str
    year: int
    subject_label: str
    organizer: str | None
    province: str | None
    attempt: int | None
    paper_no: int | None
    paper_code: str | None
    source_class: str  # SCHOOL_EXAM | REVIEW_SET

    @property
    def single_paper(self) -> bool:
        return self.kind in SINGLE_PAPER_KINDS

    @property
    def public_eligible(self) -> bool:
        return self.source_class == SCHOOL_EXAM and self.single_paper

    def as_metadata(self) -> dict[str, object]:
        return {
            "title": self.title, "slug": self.slug, "group_key": self.group_key, "kind": self.kind,
            "year": self.year, "subject_label": self.subject_label, "organizer": self.organizer,
            "province": self.province, "attempt": self.attempt, "paper_no": self.paper_no,
            "paper_code": self.paper_code, "source_class": self.source_class,
            "public_eligible": self.public_eligible,
        }  # fmt: skip


def _fold_char(c: str) -> str:
    if c in "đĐ":
        return "d"
    if c in "–—−":
        return "-"
    base = unicodedata.normalize("NFD", c)[0].lower()
    return base if len(base) == 1 else c


def _fold(text: str) -> str:
    """Accent-free lower-case copy of `text`, the same length, so match spans index the original."""
    return "".join(_fold_char(c) for c in text)


def slugify(text: str, max_len: int = 150) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-")
    return slug[:max_len].rstrip("-")


def _cut(text: str, pattern: str) -> tuple[str, list[re.Match[str]]]:
    """Remove every match of `pattern` (matched on the folded text) from `text`; return the rest and the matches."""
    matches = list(re.finditer(pattern, _fold(text)))
    for m in reversed(matches):
        text = text[: m.start()] + " " + text[m.end() :]
    return text, matches


def _tidy(text: str) -> str:
    text = re.sub(r"\(\s*[-_,.;\s]*\)", " ", text)
    text = re.sub(r"\(\s*$|^\s*\)", " ", text)
    text = re.sub(r"\s*-\s*(?:-\s*)+", " - ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" -_,.;:()[]+")


def _recase(segment: str) -> str:
    """Title-case a mostly upper-case (or all lower-case) segment, keeping acronyms (THPT, GD&ĐT…) upper-case."""
    letters = [c for c in segment if c.isalpha()]
    if not letters:
        return segment
    upper_ratio = sum(c.isupper() for c in letters) / len(letters)
    if 0 < upper_ratio < 0.7:
        return segment
    parts = re.split(r"([\s\-]+)", segment)
    return "".join(p if (not p.strip(" -") or p.upper() in _ACRONYMS) else p[:1].upper() + p[1:].lower() for p in parts)


def _match_province(segment: str) -> str | None:
    if not _PROVINCE_KEYS:
        for p in _PROVINCES:
            _PROVINCE_KEYS[_fold(p)] = p
            _PROVINCE_KEYS[_fold(p).replace(" - ", " ")] = p
        _PROVINCE_KEYS.update(_PROVINCE_ALIASES)
    key = re.sub(r"\s+", " ", _fold(segment)).strip(" .-()")
    if key in _PROVINCE_KEYS:
        return _PROVINCE_KEYS[key]
    key = re.sub(r"^(?:tinh|thanh pho|tp\.?)\s+", "", key)
    return _PROVINCE_KEYS.get(key)


def _trailing_province(text: str) -> tuple[str, str | None]:
    """Split a province named at the end (after `-`, `,`, in parentheses or as the last words) off `text`."""
    paren = re.search(r"\(([^()]+)\)\s*$", text)
    if paren and (p := _match_province(paren.group(1))):
        return text[: paren.start()].strip(" -,"), p
    parts = re.split(r"\s+-\s+|\s*,\s*|\s+-(?=\S)|(?<=\S)-\s+", text)
    if len(parts) > 1 and (p := _match_province(parts[-1])):
        return " - ".join(parts[:-1]).strip(" -,"), p
    words = text.split()
    for n in (4, 3, 2, 1):  # "THPT Sóc Sơn Hà Nội": a province as the last words
        if len(words) >= n and (p := _match_province(" ".join(words[-n:]))):
            if n == 1 and _fold(words[-1]) not in _PROVINCE_ALIASES:
                continue
            return " ".join(words[:-n]), p
    return text, None


_SO_PREFIX = re.compile(
    r"^(?:so\s+giao\s+duc(?:\s+(?:va|&))?(?:\s+dao\s+tao)?|so\s+gd\s*(?:&|va)?\s*dt|so\s+gd|sgd(?:\s*&?\s*dt)?)(?=\s|$)"
)


def _normalize_organizer(org: str, *, school_folder: bool) -> tuple[str, bool]:
    """`SỞ GIÁO DỤC NINH BÌNH` -> `Sở GD&ĐT Ninh Bình`, `CHUYÊN VINH` -> `THPT Chuyên Vinh`; and whether the
    organizer is school-side (a school, department, cluster or the Ministry)."""
    org = _tidy(org)
    if not org:
        return "", False
    folded = _fold(org)
    if m := _SO_PREFIX.match(folded):
        return f"Sở GD&ĐT {_recase(_tidy(org[m.end() :]))}".strip(), True
    if folded == "so":
        return "Sở GD&ĐT", True
    if folded.startswith("so ") and _match_province(org[3:]):
        return f"Sở GD&ĐT {_match_province(org[3:])}", True
    org = re.sub(r"\bTHCS\s*-\s*THPT\b\s*-?\s*", "THCS-THPT ", _recase(org)).strip()
    folded = _fold(org)
    if folded.startswith("chuyen ") or folded == "chuyen":
        return f"THPT {org}", True
    if _REVIEW_MARKERS.search(folded):
        return org, False
    if folded.startswith(("thpt ", "thcs ", "thcs-thpt", "thcs - thpt", "pt ", "ptdtnt", "pt dtnt")):
        return f"Trường {re.sub(r'^THCS\s*-\s*THPT\s*-?\s*', 'THCS-THPT ', org)}", True
    school_words = ("truong", "cum ", "lien truong", "lien cum", "huyen ", "thi xa ", "tt gdnn", "trung tam",
                    "bo gd", "chuyen", "thpt", "so gd")  # fmt: skip
    if any(w in folded for w in school_words):
        return org[:1].upper() + org[1:], True
    # a real name has a word of 3+ letters with a vowel: `Kẻ Sặt` yes, the group codes `HXN`, `HH3` no
    real_words = [
        w for w in re.split(r"[\s\-]+", org) if re.fullmatch(r"[^\W\d_]{3,}", w) and re.search(r"[aeiouy]", _fold(w))
    ]
    if school_folder and re.match(r"^[A-ZĐÀ-Ỹ]", org) and len(org.split()) <= 8 and real_words:
        # a bare school name in a "trường, sở" folder: `Lương Thế Vinh`, `Đô Lương 1 - Yên Thành 3`
        return (f"Liên trường THPT {org}" if " - " in org else f"Trường THPT {org}"), True
    return org, False


def parse_exam_name(
    filename: str,
    *,
    subject_label: str,
    default_year: int,
    default_kind: str = "THI_THU",
    folder_path: str = "",
    school_folder: bool = False,
) -> ExamName | None:
    """A catalogue name for one exam file, or None for a file that is not a paper (matrix, note, cover…).

    `school_folder`: the folder collects school / department papers, so a bare name (`Kẻ Sặt - Hải Dương`) is one.
    """
    base = re.sub(r"(?:\.(?:pdf|docx?|pptx?))+$", "", unicodedata.normalize("NFC", filename).strip(), flags=re.I)
    if _SKIP_FILE.search(_fold(base)):
        return None
    base = _RANDOM_SUFFIX.sub("", base)
    base = re.sub(r"\s*\(\d\)\s*$", "", base)
    base = base.replace("_", " ")
    # a school-year span (`NH-24-25`, `2024-2025`) keeps its hyphen while word hyphens become spaces
    base = re.sub(r"(?<!\d)(\d{2}|20\d\d)-(\d{2}|20\d\d)(?!\d)", r"\1~\2", base)
    if len(re.findall(r"(?<=\w)-(?=\w)", base)) >= 3:  # `CHUYÊN-HÙNG-VƯƠNG-PHÚ-THỌ`
        base = re.sub(r"(?<=\w)-(?=\w)", " ", base)
    elif " " not in base.strip():
        base = base.replace("-", " ")
    # `SGD-TUYÊN-QUANG`, `SỞ-ĐẮK-LẮK`, `SGD-Bắc Giang`: a department name hyphenated to its province
    base = re.sub(
        r"(?i)\b(sgd|sở(?:\s+gd(?:&?đt)?)?)\s*-\s*([^\W\d_]+(?:-[^\W\d_]+)?)",
        lambda m: f"{m.group(1)} {m.group(2).replace('-', ' ')}",
        base,
    )
    base = base.replace("~", "-")
    base = re.sub(r"\s+", " ", "".join("-" if c in "–—−" else c for c in base)).strip()

    ordinal = None
    if (m := re.match(r"^\s*(\d{1,3})(?:\.\d+)?\s*(?:[.\-)]\s*|\s+(?=\D))", base)) and not re.match(
        r"^\s*20\d\d\b", base
    ):
        ordinal = int(m.group(1))
        base = base[m.end() :]
    # internal collection codes: `DĐGVT-23-`, `MD08-`, `Tổ 27- đợt 9- 1.`
    base, _ = _cut(base, r"^\s*(?:ddgvt|md)\s*-?\s*\d+\s*[.\-]?|^\s*to\s*\d+\s*-\s*dot\s*\d+\s*-\s*\d+\.?")
    paper_code = None
    base, found = _cut(base, r"\b(?:ma\s*de|made|ma)\s*-?\s*(\d{2,4})\b")
    if found:
        paper_code = found[0].group(1)
    base, _ = _cut(base, r"\bnam(?:\s+hoc)?\s*(?=20\d\d|2\d\s*-\s*2\d)")

    folded = _fold(base)
    year = default_year
    if m := re.search(r"\b20(2\d)\s*-\s*20(2\d)\b", folded):
        year = 2000 + int(m.group(2))
    elif m := re.search(r"\b(?:nh\s*)?(2\d)\s*-\s*(2\d)\b", folded):
        year = 2000 + int(m.group(2))
    elif m := re.search(r"(?<![\d.])(202\d)(?![\d.])", folded):
        year = int(m.group(1))
    base, _ = _cut(base, r"\b20(?:2\d)\s*-\s*20(?:2\d)\b|\b(?:nh\s*)?2\d\s*-\s*2\d\b|(?<![\d.])20[12]\d(?![\d.])")

    f = _fold(base)
    is_ministry = bool(re.search(r"cua bo\b|\bbo gd|\bbgd", f))
    if re.search(r"\bbo \d+ de\b|\bbo de\b|\bkhoa luyen de\b|\bde vip\b|\bve dich\b|\d+ de\b", f):
        kind = "BO_DE"
    elif "chinh thuc" in f and "thi thu" not in f:
        kind = "CHINH_THUC"
    elif "tham khao" in f:
        kind = "THAM_KHAO"
    elif re.search(r"minh ?hoa", f):
        kind = "MINH_HOA"
    elif re.search(r"\bhsg\b|hoc sinh gioi", f):
        kind = "HSG"
    elif re.search(r"\bchk ?i|cuoi (?:hoc )?ki|giua (?:hoc )?ki|\bhoc ki\b|\bhk ?[12i]\b", f):
        kind = "HOC_KY"
    elif re.search(r"kscl|ktcl|khao sat|kiem tra chat luong", f):
        kind = "KSCL"
    elif "thi thu" in f:
        kind = "THI_THU"
    elif re.search(r"\bde mau\b|on thi|on luyen", f):
        kind = "ON_THI"
    else:
        kind = default_kind

    attempt = None
    base, found = _cut(base, r"\(?\b(?:lan|l)\s*\.?\s*0?(\d{1,2}|iv|i{1,3}|v)\b\)?")
    if found:
        token = found[0].group(1)
        attempt = int(token) if token.isdigit() else {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}[token]
    paper_no = None
    # `(ĐỀ CƠ BẢN SỐ 2)`, `(ĐỀ NÂNG CAO SỐ 3,4)`: a school's set of papers by level
    level, level_extra = None, None
    base, found = _cut(
        base, r"\(?\s*de\s+(co ban|nang cao|van dung cao|van dung)\s+so\s*(\d{1,3})(?:\s*[,&+]\s*(\d{1,3}))?\s*\)?"
    )
    if found:
        levels = {"co ban": "cơ bản", "nang cao": "nâng cao", "van dung": "vận dụng", "van dung cao": "vận dụng cao"}
        level = levels[found[0].group(1)]
        paper_no, level_extra = int(found[0].group(2)), found[0].group(3)
    else:
        base, found = _cut(base, r"\bde\s*(?:so\s*)?(\d{1,3})\b(?!\s*-\s*\d)")
        if not found:
            base, found = _cut(base, r"(?:^|(?<=[\s\-]))so\s*(\d{1,3})\b")
        if found:
            paper_no = int(found[0].group(1))
    if kind == "BO_DE":
        base, _ = _cut(base, r"\bbo (?:\d+ )?de\b|\b\d+ de\b|\bkhoa luyen de\b|\bde vip\b(?: \d+\+?)?|\bve dich\b")

    base, _ = _cut(base, r"\(\s*(?:thi thu|de thi|kscl|ktcl)[^()]*\)")
    for pattern in _NOISE:
        base, _ = _cut(base, pattern)
    base, _ = _cut(base, r"\bmon\s+(?:" + "|".join(_SUBJECT_WORDS) + r")\b")
    base, _ = _cut(base, r"(?:^|(?<=[\s(\-]))(?:" + "|".join(_SUBJECT_WORDS) + r")\b")
    base, _ = _cut(base, r"^\s*(?:sinh|su|ls|hoa|anh)\b|(?:^|(?<=[\s(\-]))(?:sinh|su|ls)(?=\s*[-(]|\s*$)")
    for pattern in _KIND_WORDS:
        base, _ = _cut(base, pattern)
    base, _ = _cut(base, r"^\s*thpt\s*(?=-)")  # what `Thi thử THPT 2025 - Trần Thị Tách` leaves
    base = _VARIANT_TAIL.sub("", base)
    base = re.sub(r"\(\s*(?:gv|hs|de|da|key)\s*\)", " ", base, flags=re.I)
    base = _tidy(base)

    org_text, province = _trailing_province(base)
    organizer, school_side = _normalize_organizer(org_text, school_folder=school_folder)
    generic = re.sub(r"\s+", " ", _fold(organizer)).strip()
    if generic in _GENERIC_ORGS:
        if province and generic.startswith("so"):
            organizer, province = f"Sở GD&ĐT {province}", None
        elif province and "chuyen" in generic:
            organizer, province = f"THPT Chuyên {province}", None
        elif province and generic != "thpt" and generic != "truong thpt":
            organizer, province = f"{organizer} {province}", None
        else:
            organizer = ""
        school_side = True
    if organizer.strip() == "Sở GD&ĐT":
        organizer = f"Sở GD&ĐT {province}" if province else ""
        province = None
    if is_ministry and kind in ("THAM_KHAO", "MINH_HOA", "CHINH_THUC"):
        organizer, school_side = "Bộ GD&ĐT", True
    elif not organizer and kind in ("CHINH_THUC", "THAM_KHAO") and not province:
        organizer, school_side = "Bộ GD&ĐT", True
    if organizer and province and _fold(province) in _fold(organizer):
        province = None
    if organizer and re.fullmatch(r"[\d\s\-+.]*", organizer):
        organizer = ""
    if not organizer and province:
        organizer, province, school_side = f"Sở GD&ĐT {province}", None, True  # `104. Sở Hải Dương` style

    if kind == "THI_THU" and not school_side:
        kind = "ON_THI"
    source_class = SCHOOL_EXAM if school_side and kind in _SCHOOL_KINDS else REVIEW_SET

    title = f"{KIND_LABELS[kind]} {year} môn {subject_label}"
    if kind == "BO_DE":
        # `20 ĐỀ VỀ ĐÍCH…`: the leading number counts the papers, it is not an ordinal
        if count := re.search(r"\b(\d{1,3})\s*de\b", _fold(filename)):
            title = f"Bộ {int(count.group(1))} đề ôn thi TN THPT {year} môn {subject_label}"
            ordinal = None
        elif paper_no is None:
            ordinal = None
    if organizer:
        title += f" – {organizer}"
    if province:
        title += f" ({province})"
    if attempt:
        title += f" – Lần {attempt}"
    number = paper_no if paper_no is not None else (ordinal if not organizer else None)
    if level and paper_no is not None:
        title += f" – Đề {level} số {paper_no}" + (f", {int(level_extra)}" if level_extra else "")
    elif number is not None:
        title += f" – Đề số {number}"
    group_slug = slugify(title)
    if paper_code:
        title += f" – Mã đề {paper_code}"
    return ExamName(
        title=title[:255], slug=slugify(title), group_key=f"{ordinal if ordinal is not None else '-'}:{group_slug}",
        kind=kind, year=year, subject_label=subject_label, organizer=organizer or None, province=province,
        attempt=attempt, paper_no=paper_no, paper_code=paper_code, source_class=source_class,
    )  # fmt: skip
