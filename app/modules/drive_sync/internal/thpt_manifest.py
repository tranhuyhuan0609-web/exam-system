"""Deterministic THPT Drive-to-Taxonomy & Curriculum manifest + smart file pairing/deduplication.

Prevents topic and difficulty drift by mapping each Drive root, subfolder, and filename pattern to the exact
KNTT `taxonomy_nodes.code_path` (at lesson `cX.bY` level when known, else chapter `cX`, else subject root) and
explicit cognitive-level hints (`NB`, `TH`, `VD`, `VDC`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.modules.drive_sync.internal.public_drive import DOC_MIME, DOCX_MIME, PDF_MIME, PublicDriveEntry

ROOT_DRIVE_FOLDER_ID = "1kYsUS6BtdAH6TTcStJx5AJK4N5DTGJv4"


@dataclass(frozen=True, slots=True)
class SubjectRootSpec:
    key: str
    label: str
    folder_id: str
    subject_code: str
    taxonomy_root: str
    curriculum_version_code: str


@dataclass(frozen=True, slots=True)
class MappedDriveTarget:
    subject_key: str
    taxonomy_code_path: str
    curriculum_version_code: str
    curriculum_node_code: str | None  # relative part after taxonomy_root, e.g. "c1" or "c1.b1"
    difficulty_hint: str | None  # NB | TH | VD | VDC | None
    doc_role: str  # THEORY | QUESTIONS | HYBRID | ANSWER_KEY | SKIP
    canonical_group: str
    variant_kind: str  # GV | DA | HDG | DE | HS | PLAIN
    skill_slug: str | None = None
    skill_code_path: str | None = None


@dataclass(frozen=True, slots=True)
class DriveIngestUnit:
    """One logical file (or CH+DA / DE+HDG pair) to ingest without duplicating _HS/_GV or .docx/.pdf."""

    primary: PublicDriveEntry
    solution_companion: PublicDriveEntry | None
    target: MappedDriveTarget


THPT_PRIORITY_ROOTS: dict[str, SubjectRootSpec] = {
    "MATH_10": SubjectRootSpec(
        key="MATH_10",
        label="Toán 10 (CTM)",
        folder_id="1la7xWeiuLa_uQwJnXV1aQch-ynyJvbpn",
        subject_code="MATH",
        taxonomy_root="k12.math.toan_10",
        curriculum_version_code="kntt-toan-10",
    ),
    "MATH_11": SubjectRootSpec(
        key="MATH_11",
        label="Toán 11 (CTM)",
        folder_id="1lOrtjtjC1dwtF4YumTDEhzJKQlSbrKnS",
        subject_code="MATH",
        taxonomy_root="k12.math.toan_11",
        curriculum_version_code="kntt-toan-11",
    ),
    "MATH_12": SubjectRootSpec(
        key="MATH_12",
        label="Toán 12 (CTM)",
        folder_id="1EaSsFe5RmCMoEQWwbJrcO7rreWVWkjzs",
        subject_code="MATH",
        taxonomy_root="k12.math.toan_12",
        curriculum_version_code="kntt-toan-12",
    ),
    "PHYS_10": SubjectRootSpec(
        key="PHYS_10",
        label="Vật lí 10 (CTM)",
        folder_id="19tbjaa7FgPqpdhJrR02NBgHfCKUWS-E_",
        subject_code="PHYSICS",
        taxonomy_root="k12.physics.vat_li_10",
        curriculum_version_code="kntt-vat-li-10",
    ),
    "PHYS_11": SubjectRootSpec(
        key="PHYS_11",
        label="Vật lí 11 (CTM)",
        folder_id="1fwhhihrtRgTFIwqDjaub7muxQiYIppUS",
        subject_code="PHYSICS",
        taxonomy_root="k12.physics.vat_li_11",
        curriculum_version_code="kntt-vat-li-11",
    ),
    "PHYS_12": SubjectRootSpec(
        key="PHYS_12",
        label="Vật lí 12 (CTM)",
        folder_id="1z24P0o9q56EoyiA4-n0L5qyQHNjkrgU7",
        subject_code="PHYSICS",
        taxonomy_root="k12.physics.vat_li_12",
        curriculum_version_code="kntt-vat-li-12",
    ),
}

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}


def strip_accents_lower(text: str) -> str:
    plain = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(c for c in plain if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"\s+", " ", plain).strip()


def _detect_variant(name: str) -> str:
    up = " " + strip_accents_lower(name).upper() + " "
    if re.search(
        r"(?:[\s_\-\[(](?:DA(?:\s*-?\s*(?:TN|TL))?|HDG)|DAP AN|LOI GIAI|HUONG DAN GIAI)(?=[\s_.\-\])]|$)",
        up,
        re.I,
    ):
        return "DA"
    if re.search(r"(\(gv\)|_gv\b|-gv\b|giao vien|file gv\b)", up, re.I):
        return "GV"
    if re.search(r"(\(hs\)|_hs\b|-hs\b|hoc sinh|file hs\b|\bhs\.pdf|\bhs\.docx)", up, re.I):
        return "HS"
    if re.search(r"(?:[\s_\-\[(](?:CH|DE)|DE BAI)(?=[\s_.\-\])]|$)", up, re.I):
        return "DE"
    return "PLAIN"


def normalize_group_key(name: str) -> str:
    """Collapse `_GV`/`_HS`/`-CH`/`-DA-TN`/`_DE`/`_HDG` and extension variants of the same resource."""
    stem = re.sub(r"\.(pdf|docx|doc|pptx)$", "", name.strip(), flags=re.I)
    s = strip_accents_lower(stem)
    s = re.sub(r"\b(tiktok\s*@?thptqg2025|ban plus2026|ban quyen|fix loi)\b", " ", s)
    s = re.sub(r"\b\d+\s*trang\b", " ", s)
    s = re.sub(r"\b(file\s+)?(giao vien|hoc sinh|loi giai|dap an|de bai)\b", " ", s)
    s = re.sub(r"[\[(]\s*(gv|hs|da|hdg|de|ch)\s*[\])]", " ", s)
    s = re.sub(r"(?:_|-|\s)+(gv|hs|da\s*-?\s*tn|da\s*-?\s*tl|da|hdg|de|ch)$", " ", s)
    s = re.sub(r"(?:_|-|\s)+(gv|hs|da\s*-?\s*tn|da\s*-?\s*tl|da|hdg|de|ch)(?=\s|$|_|-)", " ", s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "file"


def _extract_roman_or_int(token: str) -> int | None:
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return _ROMAN.get(token)


def _match_topic_keywords(norm: str, rules: tuple[tuple[tuple[str, ...], str], ...]) -> str | None:
    spaced = re.sub(r"[-_]+", " ", norm)
    for keywords, node_code in rules:
        if any(kw in norm or kw in spaced for kw in keywords):
            return node_code
    return None


def _match_file_then_dir(norm_file: str, norm_dir: str, rules: tuple[tuple[tuple[str, ...], str], ...]) -> str | None:
    """Match filename keywords first so chapter folder names (e.g. 'Mệnh đề, tập hợp') never shadow lesson files."""
    return _match_topic_keywords(norm_file, rules) or _match_topic_keywords(norm_dir, rules)


# Keyword -> KNTT node_code mappings (ordered most-specific first!)
_MATH_10_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("menh de",), "c1.b1"),
    (("tap hop",), "c1.b2"),
    (("he bat phuong trinh", "he bpt"), "c2.b4"),
    (
        (
            "bat phuong trinh bac nhat hai an",
            "bat phuong trinh bac nhat 2 an",
            "bat phuong trinh bat nhat hai an",
            "bpt bac nhat hai an",
            "bpt bac nhat 2 an",
        ),
        "c2.b3",
    ),
    (("gia tri luong giac", "gtlg"), "c3.b5"),
    (("dinh li cosin", "dinh ly cosin", "dinh li sin", "he thuc luong"), "c3.b6"),
    (("dien tich tam giac", "giai tam giac"), "c3.b7"),
    (("tich vo huong",), "c4.b11"),
    (
        (
            "tich cua mot so voi mot vecto",
            "tich cua mot so voi mot vec to",
            "tich mot so voi vecto",
            "tich cua mot vecto voi mot so",
        ),
        "c4.b10",
    ),
    (("tong va hieu", "tong hieu"), "c4.b9"),
    (("vecto trong mat phang toa do", "toa do cua vecto", "toa do vecto"), "c7.b17"),
    (("khai niem mo dau", "khai niem vecto", "phuong, huong, do dai"), "c4.b8"),
    (
        (
            "khoang bien thien",
            "khoang tu phan vi",
            "do phan tan",
            "mau phan tan",
            "so lieu dac trung",
            "phuong sai",
            "do lech chuan",
        ),
        "c5.b13",
    ),
    (("so gan dung", "sai so"), "c5.b12a"),
    (
        (
            "trung binh",
            "trung vi",
            "xu the trung tam",
            "mau so lieu",
            "mo ta va bieu dien du lieu",
            "mo ta va bie dien du kieu",
            "mo ta va bieu dien du kieu",
        ),
        "c5.b12",
    ),
    (("ba duong conic", "phuong trinh parabol", "elip", "hyperbol", "hypebol"), "c7.b21"),
    (("ham so bac hai", "parabol"), "c6.b15"),
    (
        (
            "tam thuc bac hai",
            "tam thuc bac 2",
            "dau cua ttb2",
            "bat phuong trinh bac hai",
            "bpt bac hai",
            "bpt bac 2",
            "quy ve phuong trinh bac hai",
            "quy ve bac hai",
            "quy ve pt bac 2",
            "pt quy ve b",
        ),
        "c6.b16",
    ),
    (("ham so",), "c6.b14"),
    (("phuong trinh duong thang", "pt duong thang"), "c7.b18"),
    (("vi tri tuong doi cua duong tron", "duong tron"), "c7.b20"),
    (
        (
            "vi tri tuong doi",
            "vt tuong doi",
            "goc va khoang cach",
            "khoang cach",
        ),
        "c7.b19",
    ),
    (("ba duong conic", "elip", "hyperbol", "parabol"), "c7.b21"),
    (("nhi thuc newton", "nhi thuc niuton"), "c8.b24"),
    (("hoan vi", "chinh hop", "to hop"), "c8.b23"),
    (("quy tac dem", "quy tac cong", "quy tac nhan"), "c8.b22"),
    (("xac suat", "khong gian mau", "bien co"), "c8.b25"),
)

_MATH_11_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("gia tri luong giac",), "c1.b1"),
    (("cong thuc luong giac",), "c1.b2"),
    (("ham so luong giac",), "c1.b3"),
    (("phuong trinh luong giac", "ptlg"), "c1.b4"),
    (("cap so cong",), "c2.b6"),
    (("cap so nhan",), "c2.b7"),
    (("gioi han cua day",), "c5.b14"),
    (("gioi han cua ham",), "c5.b15"),
    (("ham so lien tuc",), "c5.b16"),
    (("day so",), "c2.b5"),
    (("xu the trung tam", "trung vi", "tu phan vi"), "c3.b9"),
    (("mau so lieu ghep nhom",), "c3.b8"),
    (("hai duong thang song song",), "c4.b11"),
    (("duong thang song song voi mat phang", "song song vs mat phang"), "c4.b12"),
    (("hai mat phang song song", "hai mp song song", "phep chieu song song"), "c4.b13"),
    (("duong thang va mat phang", "quan he song song"), "c4.b10"),
    (("luy thua",), "c6.b17"),
    (("phuong trinh mu", "bat phuong trinh mu", "phuong trinh logarit"), "c6.b20"),
    (("ham so mu", "ham so logarit"), "c6.b19"),
    (("logarit",), "c6.b18"),
    (("dao ham cap hai", "dao ham cap 2"), "c7.b23"),
    (("quy tac tinh dao ham", "quy tat tinh dao ham"), "c7.b22"),
    (("dao ham",), "c7.b21"),
    (("hai duong thang vuong goc",), "c8.b24"),
    (("duong thang vuong goc voi mat phang", "duong thang vuong goc voi mp", "goc duong thang voi mp"), "c8.b25"),
    (("hai mat phang vuong goc",), "c8.b26"),
    (("khoang cach trong khong gian", "khoang cach"), "c8.b27"),
    (("the tich", "khoi da dien"), "c8.b28"),
    (("bien co giao", "quy tac nhan", "cong thuc nhan xac suat", "hop, giao, doc lap"), "c9.b29"),
    (("bien co hop", "quy tac cong", "cong thuc cong xac suat"), "c9.b30"),
)

_MATH_12_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("don dieu", "uddh"), "c1.b1"),
    (("cuc tri",), "c1.b2"),
    (("gtln", "gtnn", "gia tri lon nhat", "gia tri nho nhat"), "c1.b3"),
    (("tiem can",), "c1.b4"),
    (("khao sat", "kshs", "ve do thi"), "c1.b5"),
    (("bieu thuc toa do", "tich vo huong"), "c2.b8"),
    (("he toa do", "he truc toa do", "toa do hoa", "oxyz"), "c2.b7"),
    (("vecto trong khong gian", "vec to trong khong gian"), "c2.b6"),
    (("phuong sai", "do lech chuan"), "c3.b10"),
    (("khoang bien thien", "khoang tu phan vi", "so trung binh", "trung vi", "tu phan vi"), "c3.b9"),
    (("ung dung tich phan", "udtp", "dien tich hinh phang", "the tich vat the", "the tich"), "c4.b13"),
    (("tich phan",), "c4.b12"),
    (("nguyen ham",), "c4.b11"),
    (("mat phang",), "c5.b14"),
    (("goc va khoang cach trong khong gian", "duong thang"), "c5.b15"),
    (("mat cau",), "c5.b16"),
    (("bayes", "xac suat toan phan"), "c6.b18"),
    (("xac suat co dieu kien", "xac suat"), "c6.b17"),
)

# Physics 10 Drive KNTT lesson number (Bài 1..34) -> KNTT DB node_code (`c1.b1`..`c7.b18`)
_PHYS_10_LESSON_MAP: dict[int, str] = {
    1: "c1.b1",
    2: "c1.b2",
    3: "c1.b2",
    4: "c2.b3",
    5: "c2.b3",
    6: "c2.b3",
    7: "c2.b3",
    8: "c2.b4",
    9: "c2.b4",
    10: "c2.b5",
    11: "c2.b5",
    12: "c2.b6",
    13: "c3.b7",
    14: "c3.b8",
    15: "c3.b8",
    16: "c3.b8",
    17: "c3.b9",
    18: "c3.b9",
    19: "c3.b9",
    20: "c3.b8",
    21: "c3.b7",
    22: "c3.b9",
    23: "c4.b10",
    24: "c4.b10",
    25: "c4.b11",
    26: "c4.b12",
    27: "c4.b12",
    28: "c5.b13",
    29: "c5.b14",
    30: "c5.b14",
    31: "c6.b15",
    32: "c6.b16",
    33: "c7.b17",
    34: "c7.b18",
}

_PHYS_10_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("khai quat", "lam quen voi vat li", "lam quen voi vat ly"), "c1.b1"),
    (("an toan", "sai so"), "c1.b2"),
    (("do thi dich chuyen", "toc do va van toc", "do dich chuyen", "quang duong", "do toc do", "van toc"), "c2.b3"),
    (("roi tu do",), "c2.b5"),
    (("bien doi deu", "gia toc"), "c2.b4"),
    (("chuyen dong nem", "bi nem"), "c2.b6"),
    (("tong hop", "phan tich luc", "momen", "moment", "can bang", "tinh hoc"), "c3.b7"),
    (("dinh luat 1 newton", "dinh luat 2 newton", "dinh luat 3 newton", "newton", "niu ton", "niu-ton"), "c3.b8"),
    (("trong luc", "luc cang", "ma sat", "luc can", "luc nang"), "c3.b9"),
    (("cong suat", "cong co hoc", "nang luong. cong"), "c4.b10"),
    (("dong nang", "the nang"), "c4.b11"),
    (("co nang", "hieu suat"), "c4.b12"),
    (("bao toan dong luong", "va cham"), "c5.b14"),
    (("dong luong",), "c5.b13"),
    (("luc huong tam", "gia toc huong tam"), "c6.b16"),
    (("chuyen dong tron deu",), "c6.b15"),
    (("bien dang", "hooke"), "c7.b17"),
    (("khoi luong rieng", "ap suat chat long"), "c7.b18"),
    (("dong luc hoc",), "c3"),
    (("dong hoc",), "c2"),
)

_PHYS_11_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("mo ta dao dong",), "c1.b2"),
    (("van toc, gia toc",), "c1.b3"),
    (("nang luong trong dao dong",), "c1.b4"),
    (("tat dan", "cong huong", "cuong buc"), "c1.b5"),
    (("dao dong dieu hoa", "con lac", "dao dong"), "c1.b1"),
    (("song dien tu",), "c2.b7"),
    (("giao thoa",), "c2.b8"),
    (("song dung",), "c2.b9"),
    (("mo ta song", "song ngang", "song doc", "song co", "song am", "toc do truyen am"), "c2.b6"),
    (("cu-long", "coulomb", "tuong tac giua hai dien tich"), "c3.b10"),
    (("cuong do dien truong", "khai niem dien truong", "dien truong deu"), "c3.b11"),
    (("the nang dien", "dien the"), "c3.b12"),
    (("tu dien",), "c3.b13"),
    (("do suat dien dong",), "c4.b17"),
    (("suat dien dong", "nguon dien", "nang luong dien", "cong suat dien", "nang luong va cong suat dien"), "c4.b16"),
    (("dien tro", "dinh luat ohm", "om"), "c4.b15"),
    (("cuong do dong dien", "dong dien"), "c4.b14"),
)

_PHYS_12_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("cau truc cua chat", "su chuyen the", "nhap mon nhiet"), "c1.b1"),
    (("noi nang", "dinh luat i", "dinh luat 1"), "c1.b2"),
    (("nhiet do", "thang nhiet do"), "c1.b3"),
    (("nhiet dung rieng", "nong chay", "hoa hoi"), "c1.b4"),
    (("mo hinh dong hoc phan tu", "bai tap ve khi ly tuong", "bai tap ve khi li tuong"), "c2.b5"),
    (
        (
            "boi-lo",
            "boyle",
            "sac lo",
            "charles",
            "phuong trinh trang thai",
            "dang tich",
            "dang nhiet",
            "dang ap",
            "do thi chat khi",
        ),
        "c2.b6",
    ),
    (("ap suat khi",), "c2.b7"),
    (("xoay chieu", "dien tu truong", "song dien tu"), "c3.b11"),
    (("cam ung dien tu", "faraday", "may phat dien"), "c3.b10"),
    (("luc tu", "lorentz"), "c3.b9"),
    (("cam ung tu", "chu de 1 - tu truong", "chu de 1 tu truong"), "c3.b8"),
    (("cong nghiep hat nhan", "an toan phong xa"), "c4.b15"),
    (("phan ung hat nhan", "phan hach", "nhiet hach"), "c4.b14"),
    (("cau tao hat nhan", "cau truc hat nhan", "nang luong lien ket"), "c4.b12"),
    (("phong xa",), "c4.b13"),
    (("vat li nhiet", "vat ly nhiet"), "c1"),
    (("khi li tuong", "khi ly tuong"), "c2"),
    (("tu truong",), "c3"),
    (("vat li hat nhan", "vat ly hat nhan"), "c4"),
)


def _math10_chapter_num(norm_path: str) -> int | None:
    m = re.search(r"\b(?:chuong|c)\s*[-_.]?\s*([0-9]+|ix|viii|vii|vi|iv|iii|ii|i)\b", norm_path)
    return _extract_roman_or_int(m.group(1)) if m else None


_DANG_HEADING_RE = re.compile(
    r"(?:^|[\s_\-])(?:Dạng|Dang)\s+0*(\d+(?:\.\d+)?)\s*[:.\-_]?\s*(.*)$",
    re.IGNORECASE,
)


_NOISE_DANG_TAIL_RE = re.compile(
    r"^(?:năng\s*lực|nang\s*luc|"
    r"(?:câu\s*hỏi\s*)?(?:điền\s*khuyết|nối\s*cột|tự\s*luận|trắc\s*nghiệm|đúng[\s/]*sai|trả\s*lời\s*ngắn)|"
    r"bài\s*tập|ví\s*dụ)$",
    re.IGNORECASE,
)


_PROPER_DANG_TOKENS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:gtln)\b", re.I), "GTLN"),
    (re.compile(r"\b(?:gtnn)\b", re.I), "GTNN"),
    (re.compile(r"\b(?:vtcb)\b", re.I), "VTCB"),
    (re.compile(r"\b(?:thpt)\b", re.I), "THPT"),
    (re.compile(r"\b(?:oxyz)\b", re.I), "Oxyz"),
    (re.compile(r"\b(?:oxy)\b", re.I), "Oxy"),
    (re.compile(r"\bvật\s+lí\b", re.I), "Vật lí"),
    (re.compile(r"\bven\b", re.I), "Ven"),
    (re.compile(r"\bhooke\b", re.I), "Hooke"),
    (re.compile(r"\bnewton\b", re.I), "Newton"),
    (re.compile(r"\bfaraday\b", re.I), "Faraday"),
    (re.compile(r"\blorentz\b", re.I), "Lorentz"),
    (re.compile(r"\bcoulomb\b", re.I), "Coulomb"),
    (re.compile(r"\bbayes\b", re.I), "Bayes"),
    (re.compile(r"\bboyle\b", re.I), "Boyle"),
    (re.compile(r"\bcharles\b", re.I), "Charles"),
    (re.compile(r"\bohm\b", re.I), "Ohm"),
)


def _normalize_dang_tail(tail: str) -> str:
    """Convert ALL-CAPS Dạng headings to consistent sentence case & KNTT spelling."""
    tail = re.sub(r"^(?:riêng\s+về)\s+", "", tail, flags=re.IGNORECASE).strip()
    letters = [c for c in tail if c.isalpha()]
    if len(letters) >= 4 and sum(1 for c in letters if c.isupper()) / len(letters) >= 0.75:
        tail = tail.lower()
        for pat, repl in _PROPER_DANG_TOKENS:
            tail = pat.sub(repl, tail)
    tail = re.sub(r"\blý\s+thuyết\b", "lí thuyết", tail, flags=re.IGNORECASE)
    tail = re.sub(r"\bđịnh\s+lý\b", "định lí", tail, flags=re.IGNORECASE)
    tail = re.sub(r"\b(?:logarit|lô-?ga-?rit)\b", "lôgarit", tail, flags=re.IGNORECASE)
    tail = re.sub(r"\bcosin\b", "côsin", tail, flags=re.IGNORECASE)
    tail = re.sub(r"\bgiao\s*[-–]\s*hợp\b", "giao và hợp", tail, flags=re.IGNORECASE)
    if tail:
        tail = tail[0].upper() + tail[1:]
    return tail


def extract_dang_spec(title_or_heading: str | None) -> tuple[str, str] | None:
    """Extract normalized `(slug_suffix, display_name)` e.g. `('d5', 'Dạng 5: Cực trị hàm bậc 3')`."""
    if not title_or_heading:
        return None
    clean = re.sub(r"\.(pdf|docx|doc|pptx)$", "", title_or_heading.strip(), flags=re.I)
    clean = re.sub(r"(?:_|-|\s)+(?:GV|HS|DE|CH|DA(?:-TN|-TL)?|HDG(?:_CHI_TIET)?)$", "", clean, flags=re.I).strip()
    m = _DANG_HEADING_RE.search(clean)
    if m is None:
        return None
    raw_num = m.group(1)
    slug = "d" + raw_num.replace(".", "_")
    tail = re.sub(r"[_]+", " ", m.group(2))
    tail = re.sub(r"(?:\u2026|\.{2,}).*$", "", tail)
    tail = re.sub(r"\s+", " ", tail).strip(" .:-–_")
    if tail and _NOISE_DANG_TAIL_RE.fullmatch(tail):
        return None
    tail = _normalize_dang_tail(tail)[:85].rstrip(" .:-–_")
    display = f"Dạng {raw_num}: {tail}" if tail else f"Dạng {raw_num}"
    return slug, display


def _resolve_node_code(subject_key: str, folder_path: str, filename: str) -> str | None:
    norm_file = strip_accents_lower(filename)
    norm_dir = strip_accents_lower(folder_path)
    full_norm = f"{norm_dir} / {norm_file}"

    if subject_key == "MATH_10":
        if kw := _match_file_then_dir(norm_file, norm_dir, _MATH_10_KEYWORDS):
            return kw
        if "chan troi sang tao" in norm_dir and "chuong-vi" in norm_dir:
            return "c5"
        ch = _math10_chapter_num(norm_file) or _math10_chapter_num(norm_dir)
        if ch is not None:
            if ch == 9:
                return "c8.b25"
            if 1 <= ch <= 8:
                return f"c{ch}"
        return None

    if subject_key == "MATH_11":
        if kw := _match_file_then_dir(norm_file, norm_dir, _MATH_11_KEYWORDS):
            return kw
        m_c = re.search(r"\bc([1-9])_", norm_file)
        if m_c:
            return f"c{m_c.group(1)}"
        if "nhom 2 hhkg" in norm_dir:
            return "c4"
        if "nhom 4 day so" in norm_dir:
            return "c2"
        if "nhom 6-ptlg" in norm_dir:
            return "c1"
        if "nhom 7-dai-so-to-hop" in norm_dir:
            return "c9"
        return None

    if subject_key == "MATH_12":
        if kw := _match_file_then_dir(norm_file, norm_dir, _MATH_12_KEYWORDS):
            return kw
        m_c = re.search(r"\b(?:chuong|cd|chuyen de)\s*[-_.]?\s*0?([1-6]|iv|vi|v|iii|ii|i)\b", full_norm)
        if m_c:
            cnum = _extract_roman_or_int(m_c.group(1))
            if cnum and 1 <= cnum <= 6:
                return f"c{cnum}"
        m_short = re.search(r"\bc([1-6])[-_ ]", norm_file)
        if m_short:
            return f"c{m_short.group(1)}"
        return None

    if subject_key == "PHYS_10":
        m_bai = re.search(r"\bbai\s*0?(\d{1,2})\b", norm_file)
        if m_bai:
            bnum = int(m_bai.group(1))
            if bnum in _PHYS_10_LESSON_MAP:
                return _PHYS_10_LESSON_MAP[bnum]
        if kw := _match_file_then_dir(norm_file, norm_dir, _PHYS_10_KEYWORDS):
            return kw
        m_c = re.search(r"\bchuong\s*([1-7])\b", full_norm)
        if m_c:
            return f"c{m_c.group(1)}"
        return None

    if subject_key == "PHYS_11":
        if kw := _match_file_then_dir(norm_file, norm_dir, _PHYS_11_KEYWORDS):
            return kw
        if "dao dong" in full_norm:
            return "c1"
        if "song" in full_norm:
            return "c2"
        if "dien truong" in full_norm or "dien tich" in full_norm:
            return "c3"
        if "dong dien" in full_norm or "mach dien" in full_norm:
            return "c4"
        return None

    if subject_key == "PHYS_12":
        if kw := _match_file_then_dir(norm_file, norm_dir, _PHYS_12_KEYWORDS):
            return kw
        m_c = re.search(r"\b(?:chuong|cd|chuyen de)\s*0?([1-4]|iv|iii|ii|i)\b", full_norm)
        if m_c:
            cnum = _extract_roman_or_int(m_c.group(1))
            if cnum and 1 <= cnum <= 4:
                return f"c{cnum}"
        return None

    return None


def _detect_difficulty_hint(folder_path: str, filename: str) -> str | None:
    norm = strip_accents_lower(f"{folder_path} / {filename}")
    if any(k in norm for k in ("hsg", "6 cau cuoi", "van dung cao", "tu duy sang tao")):
        return "VDC"
    if "vd-vdc" in norm:
        return "VD"
    if any(
        k in norm
        for k in (
            "tom tat ly thuyet",
            "tom tat kien thuc",
            "he thong ly thuyet",
            "he thong kien thuc",
            "phan a. ly thuyet",
            "can quet li thuyet",
        )
    ):
        return "NB"
    return None


def _detect_doc_role(folder_path: str, filename: str, mime_type: str) -> str:
    base = filename.strip()
    if base.startswith(("._", "~$")) or base.lower() in ("ban quyen tiktok @thptqg2025.png", "quan trong can doc.docx"):
        return "SKIP"
    # Skip off-subject "ĐÓNG GÓP Ở ĐÂY" cross-subject contributions unless directly matching
    norm_path = strip_accents_lower(folder_path)
    norm_file = strip_accents_lower(filename)
    if "0. dong gop" in norm_path and "toan" in norm_path and "phys" in norm_path:
        return "SKIP"
    if mime_type not in (PDF_MIME, DOCX_MIME):
        return "SKIP"
    if "bia-" in norm_file or "muc luc" in norm_file or "video giai" in norm_file or "ban quyen" in norm_file:
        return "SKIP"
    variant = _detect_variant(filename)
    if any(
        k in norm_file
        for k in (
            "tom tat ly thuyet",
            "tom tat kien thuc",
            "he thong ly thuyet",
            "he thong kien thuc",
            "phan a. ly thuyet",
            "kien thuc trong tam",
            "cong thuc toan thpt",
            "ly thuyet dai so",
            "ly thuyet hinh hoc",
        )
    ):
        return "THEORY"
    if variant == "DA":
        return "ANSWER_KEY"
    if any(
        k in norm_file
        for k in (
            "chuyen de",
            "cd1",
            "cd2",
            "cd3",
            "cd4",
            "dang 0",
            "dang 1",
            "dang 2",
            "chu de ",
            "bai giang",
            "bai 0",
            "bai 1",
            "bai 2",
            "bai 3",
            "kntt_c",
        )
    ):
        return "HYBRID"
    return "QUESTIONS"


def classify_drive_item(
    spec: SubjectRootSpec,
    *,
    folder_path: str,
    filename: str,
    mime_type: str,
) -> MappedDriveTarget:
    doc_role = _detect_doc_role(folder_path, filename, mime_type)
    # Skip wrong-grade or non-Math cross-uploads sitting inside MATH_12 root
    norm_file = strip_accents_lower(filename)
    spaced_file = re.sub(r"[-_]+", " ", norm_file)
    norm_dir = strip_accents_lower(folder_path)
    if spec.key == "MATH_12":
        non_math_subjects = (
            "vat ly",
            "vat li",
            "hoa hoc",
            "ngu van",
            "sinh hoc",
            "tieng anh",
            "lich su",
            "dia li",
        )
        if (
            "[toan 11]" in norm_file
            or "hsg 11-" in norm_file
            or "lop 11" in spaced_file
            or "/11-tap " in norm_dir
            or "giai de hsg 11" in norm_dir
        ):
            doc_role = "SKIP"
        elif any(k in spaced_file for k in non_math_subjects) and "toan" not in spaced_file:
            doc_role = "SKIP"
    if spec.key == "PHYS_12" and ("0. dong gop" in norm_dir):
        doc_role = "SKIP"

    node_code = _resolve_node_code(spec.key, folder_path, filename)
    code_path = f"{spec.taxonomy_root}.{node_code}" if node_code else spec.taxonomy_root
    dang_spec = extract_dang_spec(filename) or extract_dang_spec(folder_path)
    skill_slug = dang_spec[0] if dang_spec and node_code and ".b" in node_code else None
    norm_ctx = strip_accents_lower(f"{folder_path} {filename}")
    if code_path == "k12.math.toan_10.c6.b16":
        if any(k in norm_ctx for k in ("quy ve phuong trinh", "pt quy ve", "chua can")):
            skill_slug = "d2"
        elif any(k in norm_ctx for k in ("tam thuc bac hai", "dau cua ttb2", "bat phuong trinh bac hai")):
            skill_slug = "d1"
    elif code_path == "k12.math.toan_10.c8.b25":
        if "khong gian mau" in norm_ctx and not any(k in norm_ctx for k in ("bien co doi", "to hop")):
            skill_slug = "d1"
    skill_code_path = f"{code_path}.{skill_slug}" if skill_slug else None
    return MappedDriveTarget(
        subject_key=spec.key,
        taxonomy_code_path=code_path,
        curriculum_version_code=spec.curriculum_version_code,
        curriculum_node_code=node_code,
        difficulty_hint=_detect_difficulty_hint(folder_path, filename),
        doc_role=doc_role,
        canonical_group=normalize_group_key(filename),
        variant_kind=_detect_variant(filename),
        skill_slug=skill_slug,
        skill_code_path=skill_code_path,
    )


def _logical_folder_scope(folder_path: str) -> str:
    """Collapse sibling format folders like `.../FILE PDF CHO HS` and `.../FILE WORD CHO GV` into one group."""
    last = folder_path.rstrip("/").rsplit("/", 1)[-1]
    norm_last = strip_accents_lower(last)
    if re.fullmatch(r"(file|ban)\s+(pdf|word)(\s+cho)?(\s+(hs|gv))?", norm_last):
        return folder_path.rstrip("/").rsplit("/", 1)[0] or "/"
    return folder_path


def plan_ingest_units(
    spec: SubjectRootSpec,
    entries: list[PublicDriveEntry],
) -> tuple[list[DriveIngestUnit], list[PublicDriveEntry]]:
    """Group folder entries, suppress _HS / legacy .doc / .pdf+.docx duplicates, and pair CH+DA / DE+HDG."""
    classified: list[tuple[PublicDriveEntry, MappedDriveTarget]] = []
    skipped: list[PublicDriveEntry] = []

    groups: dict[tuple[str, str], list[tuple[PublicDriveEntry, MappedDriveTarget]]] = {}
    for entry in entries:
        if entry.is_folder:
            continue
        target = classify_drive_item(
            spec, folder_path=entry.folder_path, filename=entry.name, mime_type=entry.mime_type
        )
        if target.doc_role == "SKIP" or entry.mime_type == DOC_MIME:
            skipped.append(entry)
            continue
        classified.append((entry, target))
        groups.setdefault((_logical_folder_scope(entry.folder_path), target.canonical_group), []).append(
            (entry, target)
        )

    units: list[DriveIngestUnit] = []
    for _, items in groups.items():
        # Filter out HS blank copies if ANY non-HS variant exists in the same canonical group.
        non_hs = [(e, t) for e, t in items if t.variant_kind != "HS"]
        pool = non_hs if non_hs else items

        # Identify companion answer keys (-DA-TN / -DA / _HDG) and question stems (-CH / _DE / _GV).
        answers = [(e, t) for e, t in pool if t.variant_kind == "DA"]
        gv_or_plain = [(e, t) for e, t in pool if t.variant_kind in ("GV", "PLAIN")]
        de_ch = [(e, t) for e, t in pool if t.variant_kind == "DE"]

        def _pick_best(
            cands: list[tuple[PublicDriveEntry, MappedDriveTarget]],
        ) -> tuple[PublicDriveEntry, MappedDriveTarget]:
            # Prefer PDF over DOCX for identical content (faster, exact Vision reading on MathType).
            return min(
                cands,
                key=lambda pair: (
                    0 if pair[0].mime_type == PDF_MIME else 1,
                    0 if pair[1].variant_kind == "GV" else 1,
                    pair[0].name,
                ),
            )

        if gv_or_plain:
            primary_e, primary_t = _pick_best(gv_or_plain)
            companion = _pick_best(answers)[0] if answers else None
            units.append(DriveIngestUnit(primary=primary_e, solution_companion=companion, target=primary_t))
        elif de_ch:
            primary_e, primary_t = _pick_best(de_ch)
            # For `-DA-TN.docx` + `-DA-TL.docx`, prefer DA-TN or PDF answer key as companion.
            companion = None
            if answers:
                answers_sorted = sorted(
                    answers,
                    key=lambda pair: (
                        0 if "-tn" in pair[0].name.lower() else 1,
                        0 if pair[0].mime_type == PDF_MIME else 1,
                        pair[0].name,
                    ),
                )
                companion = answers_sorted[0][0]
            units.append(DriveIngestUnit(primary=primary_e, solution_companion=companion, target=primary_t))
        elif answers:
            # Answer/HDG-only file (often contains full stems + solutions).
            primary_e, primary_t = _pick_best(answers)
            units.append(DriveIngestUnit(primary=primary_e, solution_companion=None, target=primary_t))
        else:
            primary_e, primary_t = _pick_best(pool)
            units.append(DriveIngestUnit(primary=primary_e, solution_companion=None, target=primary_t))

    # Prioritize specific lesson/chapter modules & PDFs before bulky root mock-exam dumps.
    def _unit_rank(u: DriveIngestUnit) -> tuple[int, int, int, str, str]:
        role_rank = {"HYBRID": 0, "THEORY": 1, "QUESTIONS": 2, "ANSWER_KEY": 3}.get(u.target.doc_role, 9)
        code = u.target.curriculum_node_code or ""
        specificity = 0 if ".b" in code else (1 if code else 2)
        fmt_rank = 0 if u.primary.mime_type == PDF_MIME else 1
        return (specificity, role_rank, fmt_rank, u.target.taxonomy_code_path, u.primary.name)

    units.sort(key=_unit_rank)
    return units, skipped
