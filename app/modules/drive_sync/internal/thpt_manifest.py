"""Deterministic THPT Drive-to-Taxonomy & Curriculum manifest + smart file pairing/deduplication.

Prevents topic and difficulty drift by mapping each Drive root, subfolder, and filename pattern to the exact
KNTT `taxonomy_nodes.code_path` (at lesson `cX.bY` level when known, else chapter `cX`, else subject root) and
explicit cognitive-level hints (`NB`, `TH`, `VD`, `VDC`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.modules.drive_sync.internal.exam_naming import ExamName, parse_exam_name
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
    # Exam-bank roots only (`THPT_EXAM_ROOTS`): every file is one paper, named by `exam_naming.parse_exam_name`.
    exam_year: int | None = None
    subject_label: str = ""
    exam_default_kind: str = "THI_THU"
    school_folder: bool = False  # the folder collects school / Sở papers, so a bare `Kẻ Sặt - Hải Dương` is one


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
    exam: ExamName | None = None  # set for exam-bank roots: the paper's catalogue name and source class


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


def _exam_root(
    key: str, label: str, folder_id: str, subject: str, *, year: int, kind: str = "THI_THU", school: bool = False
) -> SubjectRootSpec:
    subject_code, subject_label, taxonomy_root, curriculum = _EXAM_SUBJECTS[subject]
    return SubjectRootSpec(
        key=key, label=label, folder_id=folder_id, subject_code=subject_code, taxonomy_root=taxonomy_root,
        curriculum_version_code=curriculum, exam_year=year, subject_label=subject_label, exam_default_kind=kind,
        school_folder=school,
    )  # fmt: skip


# subject -> (subject_code, label used in exam titles, grade-12 taxonomy root, KNTT curriculum version)
_EXAM_SUBJECTS: dict[str, tuple[str, str, str, str]] = {
    "MATH": ("MATH", "Toán", "k12.math.toan_12", "kntt-toan-12"),
    "PHYS": ("PHYSICS", "Vật lí", "k12.physics.vat_li_12", "kntt-vat-li-12"),
    "CHEM": ("CHEMISTRY", "Hóa học", "k12.chemistry.hoa_hoc_12", "kntt-hoa-hoc-12"),
    "BIO": ("BIOLOGY", "Sinh học", "k12.biology.sinh_hoc_12", "kntt-sinh-hoc-12"),
    "HIST": ("HIST", "Lịch sử", "k12.hist.lich_su_12", "kntt-lich-su-12"),
    "ENG": ("ENG", "Tiếng Anh", "k12.eng.tieng_anh_12", "kntt-tieng-anh-12"),
    "CIVIC": (
        "CIVIC", "GDKT-PL", "k12.civic.giao_duc_kinh_te_va_phap_luat_12", "kntt-giao-duc-kinh-te-va-phap-luat-12"
    ),  # fmt: skip
    "INFO": ("INFO", "Tin học", "k12.info.tin_hoc_12", "kntt-tin-hoc-12"),
}

# Exam banks on the public THPT Drive (school-year 2024-25 and 2025-26 papers). Each file is one whole paper: its
# questions go to the bank (filed by the AI under the grade-12 tree) and the paper itself is rebuilt as a named exam
# by `scripts/build_drive_exams.py`. `school=True` folders hold school / Sở papers (public-eligible); the others are
# teacher or channel review sets (internal material, re-branded before use).
# Not covered yet: Địa lí 2025 (every paper is a .zip), Ngữ văn (essays), Công nghệ (no grade-12 taxonomy).
THPT_EXAM_ROOTS: dict[str, SubjectRootSpec] = {
    spec.key: spec
    for spec in (
        _exam_root("EXAM25_MATH", "Kho đề thi thử TN THPT 2025 – Toán", "1roK0y6vdGjQQhuawvz5RTq8wxcFZUUF-", "MATH",
                   year=2025, school=True),
        _exam_root("EXAM26_MATH", "Kho đề thi thử TN THPT 2026 – Toán", "1juMHbQJVPqqh2lmrbXoGBVCi3zLbocWS", "MATH",
                   year=2026, school=True),
        _exam_root("EXAM25_PHYS", "Đề trường, sở 2025 – Vật lí", "1mO1MNwr19Tytu5mgE-O_9Hjyv4dJtG35", "PHYS",
                   year=2025, school=True),
        _exam_root("EXAM25_PHYS_SETS", "Đề ôn THPTQG – Vật lí", "1JUPH4fE8diGyyGxqaiF0tFtTR0hCJzbk", "PHYS",
                   year=2025, kind="ON_THI"),
        _exam_root("EXAM25_CHEM", "Kho đề thi TN THPT – Hóa học", "105jWVBWSUOOQwl3xWTdL-7g1utv5rYxs", "CHEM",
                   year=2025),
        _exam_root("EXAM25_BIO", "Đề 2025 – Sinh học", "16GSEaH64-1sSSj_G5Hn52cvYJNL-89ly", "BIO",
                   year=2025, school=True),
        _exam_root("EXAM25_HIST", "Kho đề thi THPTQG 2025 – Lịch sử", "13czXhrCpvxmgIVr60q2gZWnnS6ZL4wc0", "HIST",
                   year=2025, school=True),
        _exam_root("EXAM26_HIST", "Kho đề thi THPTQG 2026 – Lịch sử", "1uzj7QhMxWbLZEdP3luEmuEih6v4CSWIK", "HIST",
                   year=2026, school=True),
        _exam_root("EXAM25_ENG", "Kho đề thi TN THPT – Tiếng Anh", "1iClXMZVoHSBQpEL2OE8xakEDk2kyweFf", "ENG",
                   year=2025, kind="ON_THI"),
        _exam_root("EXAM26_ENG", "Bộ đề trường, sở 2026 – Tiếng Anh", "1lgJ-KInVDEhrVM3t-mKkkcdB7ASGK-P8", "ENG",
                   year=2026, school=True),
        _exam_root("EXAM25_CIVIC", "Luyện đề trường, sở 2025 – GDKT-PL", "1hdExIrTRwnmgjq4rTJMn8z7e79nsxc6t", "CIVIC",
                   year=2025, kind="ON_THI"),
        _exam_root("EXAM26_CIVIC", "Luyện đề trường, sở 2026 – GDKT-PL", "1Jje9Q-ymh7Q-jtG7c8WmQ7-rHHNvmcOp", "CIVIC",
                   year=2026, school=True),
        _exam_root("EXAM25_INFO", "Kho đề thi tốt nghiệp – Tin học", "1G-zQHdXxBpntS0BVfgt_-Tt01pFmkX3c", "INFO",
                   year=2025, kind="ON_THI"),
    )  # fmt: skip
}

# Học sinh giỏi lớp 12 banks, kept for the planned HSG section (not ingested yet).
THPT_HSG_FOLDERS: dict[str, str] = {
    "MATH": "1G7eBNPs2RNTxR8REL0hk05S1KFd6qi7i",
    "PHYS": "17GHBXQWuBhj6JSvTnvSbH0aEkz1MnIfo",
    "BIO": "1PzSa7-2nB7mcdohJF8U1pY8lFhek1MLc",
    "HIST": "1X7KhxXd9LPLN1A95RBykMXUOeWXvL6yP",
    "GEO": "1jeE8GUf6Kzya_DyI06vP47idu6huYl0V",
    "CIVIC": "1uSZf-1WW2HqXewAyl285O9yeC6I5XkoM",
    "DUYEN_HAI_DBBB_2024": "1ViVX7t_AmWK6Q1USwfA7rciuHgZ0W5Jq",
}

_TOPIC_SUBJECTS: dict[str, tuple[str, str, str, str]] = {
    # key -> (subject_code, label, taxonomy root without the grade, curriculum code without the grade)
    "CHEM": ("CHEMISTRY", "Hóa học", "k12.chemistry.hoa_hoc", "kntt-hoa-hoc"),
    "BIO": ("BIOLOGY", "Sinh học", "k12.biology.sinh_hoc", "kntt-sinh-hoc"),
    "HIST": ("HIST", "Lịch sử", "k12.hist.lich_su", "kntt-lich-su"),
    "GEO": ("GEO", "Địa lí", "k12.geo.dia_li", "kntt-dia-li"),
    "CIVIC": ("CIVIC", "GDKT-PL", "k12.civic.giao_duc_kinh_te_va_phap_luat", "kntt-giao-duc-kinh-te-va-phap-luat"),
    "INFO": ("INFO", "Tin học", "k12.info.tin_hoc", "kntt-tin-hoc"),
    "ENG": ("ENG", "Tiếng Anh", "k12.eng.tieng_anh", "kntt-tieng-anh"),
    "LIT": ("LIT", "Ngữ văn", "k12.lit.ngu_van", "kntt-ngu-van"),
}
# subject -> Drive folder per grade (10, 11, 12) under "1/2/3. Khối 1x - Chương trình mới"
_TOPIC_FOLDERS: dict[str, dict[int, str]] = {
    "CHEM": {10: "1C2bFF4coKOUHlLx_GdfU2qjMTFe1QGpm", 11: "1TRfj69VMoQs8dhZD7KbN58l4gpR1rmgo",
             12: "1ln33OiloY0p8YXSZWhm71uekVt8ooS95"},
    "BIO": {10: "1pgS4ZxDsUUTfPpyB4dF9cL_9BwlxUmWy", 11: "15p8u4P6wQpNkGIciPCkVMZ8xGKPAwmVG",
            12: "1oHYfRNe4PU0154-OVu6S5XkiBhN0pPvx"},
    "HIST": {10: "1Jq0qeJY1Frj12ntildNi-VRru0FT7sai", 11: "1YYYkrs6Nh1QYUktE5J4yghbREm_qF5IT",
             12: "1HSw2xtRF8rlmj892BMVWNCtRGjdgeFow"},
    "GEO": {10: "1ByLErmbn99W1QLxruAbltXNemujudhio", 11: "1iboC1jZgsh7RIRh-RAaw6cM_fh3QtqEa",
            12: "1bq_vx3lOGuOvdB27AeqtQWXUMDYWLpYj"},
    "CIVIC": {10: "1raM1Q0SUWb61iASyd67TIYl6_qRI4opX", 11: "1zm6McIOhiKc3GtHpDkDcW_cIjBnr5VNE",
              12: "1cUXsDjpJtd2fWtTekchL7AEwrtUZPIst"},
    "INFO": {11: "1satwqe9oYSnY-gQyis5nYphBLR3c2ue8", 12: "1ol0ct4PnvzGfnq5iRh8ClGYmROOyZTHK"},
    "ENG": {10: "1QwsElQMsRpFv9ulhBJcn0lx5CSy7AAaz", 11: "1HHBPcsYF9xb-lW98fd9o2wAdtLHZNkwV",
            12: "1yAZpwZNfF2_YHzYAPu32nXO48OrcCZqB"},
    "LIT": {10: "1uyzU_RN2YP212vhLWPlK5o1LCWMDTx42", 11: "1TT7XqTw7gxr7Vxii2OgzvNkwK0yxmjGJ",
            12: "1scT96J8FH9jFAI2eUSdfJgyPQ17AVpXe"},
}  # fmt: skip

# Topic roots of the other subjects: no keyword map yet, so a file lands on the grade's subject root and the AI picks
# each question's lesson inside that grade (`_resolve_target_ids` scopes the hints to the whole grade tree).
THPT_TOPIC_ROOTS: dict[str, SubjectRootSpec] = {
    f"{key}_{grade}": SubjectRootSpec(
        key=f"{key}_{grade}", label=f"{label} {grade} (CTM)", folder_id=folder_id, subject_code=code,
        taxonomy_root=f"{tax}_{grade}", curriculum_version_code=f"{curr}-{grade}",
    )  # fmt: skip
    for key, (code, label, tax, curr) in _TOPIC_SUBJECTS.items()
    for grade, folder_id in _TOPIC_FOLDERS[key].items()
}

ALL_DRIVE_ROOTS: dict[str, SubjectRootSpec] = {**THPT_PRIORITY_ROOTS, **THPT_TOPIC_ROOTS, **THPT_EXAM_ROOTS}

# Folders an exam root owns: the topic roots (MATH_12, PHYS_12 walk them recursively) leave them alone, so a paper
# is never ingested twice, once as loose questions and once as a named exam.
_EXAM_FOLDER_MARKERS = ("kho de thi thptqg2025", "kho de thi thptqg2026", "bo de truong, so vat li 2025",
                        "kho de thi thi thptqg vl12", "kho de thi tn thpt", "kho de thi tot nghiep",
                        "/2025 sinh thpt", "bo de truong so nam 2026", "khoa luyen de truong, so")  # fmt: skip
# Folders the topic roots of the other subjects never take: cross-subject contribution dumps, slide decks, essay
# models and lesson plans (no questions to bank), and the old programme.
_TOPIC_SKIP_MARKERS = ("dong gop", "giao an", "ppt", "chuong trinh cu", "admin up")

_ROMAN ={"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}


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
    if spec.exam_year is not None:
        return _classify_exam_item(spec, folder_path=folder_path, filename=filename, mime_type=mime_type)
    doc_role = _detect_doc_role(folder_path, filename, mime_type)
    norm_folder = strip_accents_lower(folder_path)
    if any(m in norm_folder for m in _EXAM_FOLDER_MARKERS):
        doc_role = "SKIP"  # an exam root's folder: ingested as named papers (`THPT_EXAM_ROOTS`)
    if spec.key in THPT_TOPIC_ROOTS and any(m in norm_folder for m in _TOPIC_SKIP_MARKERS):
        doc_role = "SKIP"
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


def _classify_exam_item(spec: SubjectRootSpec, *, folder_path: str, filename: str, mime_type: str) -> MappedDriveTarget:
    """A file of an exam-bank root: one whole paper filed under the grade-12 tree (the AI picks each question's
    lesson), grouped with its re-uploads and `_DE`/`_DA` companions by the paper's catalogue name."""
    exam = (
        parse_exam_name(
            filename, subject_label=spec.subject_label, default_year=spec.exam_year or 2025,
            default_kind=spec.exam_default_kind, folder_path=folder_path, school_folder=spec.school_folder,
        )  # fmt: skip
        if mime_type in (PDF_MIME, DOCX_MIME)
        else None
    )
    return MappedDriveTarget(
        subject_key=spec.key,
        taxonomy_code_path=spec.taxonomy_root,
        curriculum_version_code=spec.curriculum_version_code,
        curriculum_node_code=None,
        difficulty_hint=None,
        doc_role="QUESTIONS" if exam is not None else "SKIP",
        canonical_group=exam.group_key if exam is not None else normalize_group_key(filename),
        variant_kind=_detect_variant(filename),
        exam=exam,
    )


def _logical_folder_scope(folder_path: str) -> str:
    """Collapse sibling format folders like `.../FILE PDF CHO HS` and `.../FILE WORD CHO GV` into one group."""
    last = folder_path.rstrip("/").rsplit("/", 1)[-1]
    norm_last = strip_accents_lower(last)
    if re.fullmatch(r"(file|ban)\s+(pdf|word)(\s+cho)?(\s+(hs|gv))?", norm_last):
        return folder_path.rstrip("/").rsplit("/", 1)[0] or "/"
    return folder_path


# Subjects whose papers are mostly prose: their Word files are read from the text layer, no Vision call needed.
TEXT_SUBJECT_CODES = frozenset({"HIST", "GEO", "CIVIC", "ENG", "LIT", "BIOLOGY", "INFO"})


def _format_rank(spec: SubjectRootSpec, mime_type: str) -> int:
    preferred = DOCX_MIME if spec.subject_code in TEXT_SUBJECT_CODES else PDF_MIME
    return 0 if mime_type == preferred else 1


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
            # Formula subjects: PDF over DOCX for identical content (exact Vision reading of MathType). Text subjects:
            # DOCX, whose text layer is read without any AI call.
            return min(
                cands,
                key=lambda pair: (
                    _format_rank(spec, pair[0].mime_type),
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
                        _format_rank(spec, pair[0].mime_type),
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
        if (exam := u.target.exam) is not None:
            # exam banks: whole school / Sở papers first, then review papers, many-paper files last
            exam_rank = 0 if exam.public_eligible else (1 if exam.single_paper else 2)
            return (exam_rank, 0 if u.solution_companion else 1, _format_rank(spec, u.primary.mime_type),
                    exam.slug, u.primary.name)  # fmt: skip
        role_rank = {"HYBRID": 0, "THEORY": 1, "QUESTIONS": 2, "ANSWER_KEY": 3}.get(u.target.doc_role, 9)
        code = u.target.curriculum_node_code or ""
        specificity = 0 if ".b" in code else (1 if code else 2)
        fmt_rank = 0 if u.primary.mime_type == PDF_MIME else 1
        return (specificity, role_rank, fmt_rank, u.target.taxonomy_code_path, u.primary.name)

    units.sort(key=_unit_rank)
    return units, skipped
