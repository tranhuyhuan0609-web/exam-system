"""Catalogue names of Drive exam files (pure) and the exam-bank manifest roots."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from app.modules.drive_sync.internal.exam_naming import REVIEW_SET, SCHOOL_EXAM, parse_exam_name, slugify
from app.modules.drive_sync.internal.public_drive import DOCX_MIME, PDF_MIME, PublicDriveEntry
from app.modules.drive_sync.internal.thpt_manifest import (
    THPT_EXAM_ROOTS,
    THPT_PRIORITY_ROOTS,
    classify_drive_item,
    plan_ingest_units,
)


def _name(filename: str, subject: str = "Toán", **kw: object):  # type: ignore[no-untyped-def]
    parsed = parse_exam_name(filename, subject_label=subject, default_year=2025, **kw)  # type: ignore[arg-type]
    assert parsed is not None, filename
    return parsed


@pytest.mark.parametrize(
    ("filename", "title"),
    [
        (
            "07. TRƯỜNG THCS -THPT NGUYỄN KHUYẾN - TPHCM (Thi thử TN THPT 2025 môn Toán)_j1t1c2sPPp.docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THCS-THPT Nguyễn Khuyến (TP Hồ Chí Minh)",
        ),
        (
            "12. CHUYÊN VĨNH PHÚC (Lần 1) (Thi thử TN THPT 2025 môn Toán).docx",
            "Đề thi thử TN THPT 2025 môn Toán – THPT Chuyên Vĩnh Phúc – Lần 1",
        ),
        (
            "11. SỞ GIÁO DỤC NINH BÌNH (Thi thử TN THPT 2025 môn Toán).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Ninh Bình",
        ),
        (
            "34. THPT CHUYÊN HẠ LONG - QUẢNG NINH - L1 - (Thi thử TN THPT 2025 môn Toán).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Chuyên Hạ Long (Quảng Ninh) – Lần 1",
        ),
        (
            "25. THPT Lê Thánh Tông - TP HCM (Lần 2) (Thi thử TN THPT 2025 môn Toán).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Lê Thánh Tông (TP Hồ Chí Minh) – Lần 2",
        ),
        (
            "28. THPT Trực Ninh - Nam Định (Thi thử TN THPT 2025 môn Toán).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Trực Ninh (Nam Định)",
        ),
        (
            "08. THPT VĂN GIANG - HƯNG YÊN (Thi thử TN THPT 2025 môn Toán)_9SkEwzwcFi (ĐỀ CƠ BẢN SỐ 2).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Văn Giang (Hưng Yên) – Đề cơ bản số 2",
        ),
        (
            "107. THPT TRẦN QUỐC TUẤN - PHÚ YÊN (Thi thử TN THPT 2025 môn Toán)_q3E86h0xMa(ĐỀ CƠ BẢN SỐ 3,4).docx",
            "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Trần Quốc Tuấn (Phú Yên) – Đề cơ bản số 3, 4",
        ),
        ("62. SGD-TUYÊN-QUANG (L2) (Thi thử TN THPT năm 2025 môn Toán).docx",
         "Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Tuyên Quang – Lần 2"),
        ("114. SỞ-ĐẮK-LẮK (Thi thử TN THPT 2025 môn Toán)_uHWBhupuDx.docx",
         "Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Đắk Lắk"),
        ("66-LỚP-12-LẦN-1-SỞ-PHÚ-THỌ-NH-24-25-NHÓM-GVTVN.docx",
         "Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Phú Thọ – Lần 1"),
    ],
)
def test_school_mock_titles(filename: str, title: str) -> None:
    parsed = _name(filename, school_folder=True)
    assert parsed.title == title
    assert parsed.source_class == SCHOOL_EXAM
    assert parsed.public_eligible
    assert parsed.kind == "THI_THU"
    assert parsed.year == 2025


def test_reuploads_of_one_paper_share_a_group_key() -> None:
    a = _name("1. THPT Quế Võ 1 – Bắc Ninh (Thi thử TN THPT 2025 môn Toán).docx", school_folder=True)
    b = _name("1. THPT Quế Võ 1 - Bắc Ninh (Thi thử TN THPT 2025 môn Toán)_Icu600Ewxd.docx", school_folder=True)
    assert a.group_key == b.group_key
    assert a.title == "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Quế Võ 1 (Bắc Ninh)"
    other = _name("2. THPT Lương Tài 2 – Bắc Ninh (Thi thử TN THPT 2025 môn Toán).docx", school_folder=True)
    assert other.group_key != a.group_key


def test_de_and_answer_companions_share_a_group_key() -> None:
    de = _name("LS_DEONLUYEN_THPT-CHUYEN-BAC-NINH_DE.pdf", "Lịch sử", school_folder=True)
    da = _name("LS_DEONLUYEN_THPT-CHUYEN-BAC-NINH_DA.pdf", "Lịch sử", school_folder=True)
    assert de.group_key == da.group_key


def test_bare_school_names_in_a_school_folder() -> None:
    parsed = _name("34. Kẻ Sặt - Hải Dương.docx", "Vật lí", school_folder=True)
    assert parsed.title == "Đề thi thử TN THPT 2025 môn Vật lí – Trường THPT Kẻ Sặt (Hải Dương)"
    assert parsed.source_class == SCHOOL_EXAM
    so = _name("40. Sở Hà Nam.docx", "Vật lí", school_folder=True)
    assert so.title == "Đề thi thử TN THPT 2025 môn Vật lí – Sở GD&ĐT Hà Nam"


def test_ministry_reference_paper() -> None:
    parsed = _name("10. Đề tham khảo của bộ 2025.docx", "Vật lí", school_folder=True)
    assert parsed.title == "Đề tham khảo TN THPT 2025 môn Vật lí – Bộ GD&ĐT"
    assert parsed.kind == "THAM_KHAO"
    assert parsed.source_class == SCHOOL_EXAM


def test_review_sets_stay_internal() -> None:
    tổ = _name("Đề số 19 - Tổ 11.docx", "Vật lí", default_kind="ON_THI")
    assert tổ.title == "Đề ôn thi TN THPT 2025 môn Vật lí – Đề số 19"
    assert tổ.source_class == REVIEW_SET
    assert not tổ.public_eligible
    teacher = _name("01 - Thi Thử THPT 2025 - Trần Thị Tách - Hải Dương.docx", "Hóa học")
    assert teacher.source_class == REVIEW_SET
    assert teacher.kind == "ON_THI"
    assert teacher.title == "Đề ôn thi TN THPT 2025 môn Hóa học – Trần Thị Tách (Hải Dương)"
    channel = _name("2025_ĐỀ SỐ 3_GDKT-PL12_TikTok@thptqg2025.pdf", "GDKT-PL", default_kind="ON_THI")
    assert channel.title == "Đề ôn thi TN THPT 2025 môn GDKT-PL – Đề số 3"
    assert channel.source_class == REVIEW_SET


def test_collections_are_not_one_paper() -> None:
    parsed = _name("Bộ 10 đề tham khảo Format 2025 môn Tiếng Anh (có đáp án) @thpt2025.docx", "Tiếng Anh")
    assert parsed.kind == "BO_DE"
    assert not parsed.single_paper
    assert not parsed.public_eligible


def test_school_year_and_paper_code() -> None:
    parsed = _name("MD23-THI-THỬ-LẦN-1-kỳ-thi-THPT-2025-THPT-Trực-Ninh-Nam-ĐỊnh-mã-đề-101-HS.docx", school_folder=True)
    assert parsed.paper_code == "101"
    assert parsed.attempt == 1
    assert parsed.title.endswith("– Lần 1 – Mã đề 101")
    year = _name("04 - Thi Thử THPT 2024-2025- Nguyễn Thùy Linh - Hà Nam.docx", "Hóa học")
    assert year.year == 2025


def test_decomposed_unicode_names_are_normalised() -> None:
    import unicodedata

    nfd = unicodedata.normalize("NFD", "04. Sở GD&ĐT Ninh Bình (Thi thử Tốt Nghiệp THPT 2025 môn Lịch Sử).docx")
    assert _name(nfd, "Lịch sử", school_folder=True).title == "Đề thi thử TN THPT 2025 môn Lịch sử – Sở GD&ĐT Ninh Bình"


@pytest.mark.parametrize("filename", ["MA TRẬN đề bình thuận 1.docx", "Quan trọng cần đọc.docx", "BB góp ý.docx"])
def test_non_papers_are_skipped(filename: str) -> None:
    assert parse_exam_name(filename, subject_label="Toán", default_year=2025) is None


def test_slug_is_ascii() -> None:
    slug = slugify("Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Hà Tĩnh")
    assert slug == "de-thi-thu-tn-thpt-2025-mon-toan-so-gd-dt-ha-tinh"


def _entry(name: str, folder: str = "/EXAM25_MATH", mime: str = DOCX_MIME) -> PublicDriveEntry:
    return PublicDriveEntry(
        id=f"id-{abs(hash(name)) % 10**8}", name=name, is_folder=False, mime_type=mime, folder_path=folder
    )


def test_exam_root_classifies_and_collapses_reuploads() -> None:
    spec = THPT_EXAM_ROOTS["EXAM25_MATH"]
    target = classify_drive_item(
        spec, folder_path="/EXAM25_MATH",
        filename="11. SỞ GIÁO DỤC NINH BÌNH (Thi thử TN THPT 2025 môn Toán).docx", mime_type=DOCX_MIME,
    )  # fmt: skip
    assert target.doc_role == "QUESTIONS"
    assert target.taxonomy_code_path == "k12.math.toan_12"
    assert target.exam is not None and target.exam.title.endswith("Sở GD&ĐT Ninh Bình")
    units, _ = plan_ingest_units(
        spec,
        [
            _entry("1. THPT Quế Võ 1 – Bắc Ninh (Thi thử TN THPT 2025 môn Toán).docx"),
            _entry("1. THPT Quế Võ 1 - Bắc Ninh (Thi thử TN THPT 2025 môn Toán)_Icu600Ewxd.docx"),
            _entry("1. THPT Quế Võ 1 - Bắc Ninh (Thi thử TN THPT 2025 môn Toán).pdf", mime=PDF_MIME),
            _entry("MA TRẬN đề thi thử.docx"),
        ],
    )
    assert len(units) == 1
    assert units[0].primary.mime_type == PDF_MIME


def test_topic_roots_leave_exam_folders_to_the_exam_roots() -> None:
    target = classify_drive_item(
        THPT_PRIORITY_ROOTS["MATH_12"], folder_path="/MATH_12/[TOAN12] - KHO ĐỀ THI THPTQG2025",
        filename="08. THPT VĂN GIANG - HƯNG YÊN (Thi thử TN THPT 2025 môn Toán).docx", mime_type=DOCX_MIME,
    )  # fmt: skip
    assert target.doc_role == "SKIP"


def _load_builder():  # type: ignore[no-untyped-def]
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_drive_exams.py"
    spec = importlib.util.spec_from_file_location("build_drive_exams", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_paper_plan_keeps_order_and_thpt_points() -> None:
    b = _load_builder()
    vids = [uuid.uuid4() for _ in range(4)]
    qs = [
        b.BankQuestion(3, vids[2], "SHORT_NUMERIC", True),
        b.BankQuestion(1, vids[0], "SINGLE_CHOICE", True),
        b.BankQuestion(2, vids[1], "CLUSTER_TRUE_FALSE", True),
        b.BankQuestion(4, vids[3], "SINGLE_CHOICE", False),
    ]
    exam = {"title": "T", "slug": "t", "source_class": "SCHOOL_EXAM", "kind": "THI_THU"}
    plan = b.plan_paper(
        source_document_id=uuid.uuid4(), exam=exam, subject_code="MATH", questions=qs, expected=4,
        min_ratio=0.7, min_questions=3,
    )  # fmt: skip
    assert plan.skipped_reason is None
    assert plan.items == [(vids[0], Decimal("0.25")), (vids[1], Decimal("1.00")), (vids[2], Decimal("0.50"))]
    assert plan.publish
    assert b.points_for("SHORT_NUMERIC", "PHYSICS") == Decimal("0.25")
    strict = b.plan_paper(
        source_document_id=uuid.uuid4(), exam=exam, subject_code="MATH", questions=qs, expected=4,
        min_ratio=0.9, min_questions=3,
    )  # fmt: skip
    assert strict.skipped_reason == "INCOMPLETE:3/4"
    bo_de = b.plan_paper(
        source_document_id=uuid.uuid4(), exam={**exam, "kind": "BO_DE"}, subject_code="MATH", questions=qs,
        expected=4, min_ratio=0.5, min_questions=1,
    )  # fmt: skip
    assert bo_de.skipped_reason == "MANY_PAPERS_IN_ONE_FILE"
    review = b.plan_paper(
        source_document_id=uuid.uuid4(), exam={**exam, "source_class": "REVIEW_SET"}, subject_code="MATH",
        questions=qs, expected=4, min_ratio=0.5, min_questions=1,
    )  # fmt: skip
    assert not review.publish


def test_unique_slug_numbers_a_second_round() -> None:
    b = _load_builder()
    taken = {"de-a"}
    assert b.unique_slug("de-a", taken) == "de-a-2"
    assert b.unique_slug("de-a", taken) == "de-a-3"
    assert b.unique_slug("de-b", taken) == "de-b"


def test_collection_count_is_not_an_ordinal() -> None:
    parsed = _name("20 DE VE DICH ON THI TOT NGHIEP MUC 5Đ+.pdf")
    assert parsed.kind == "BO_DE"
    assert parsed.title.startswith("Bộ 20 đề ôn thi TN THPT 2025 môn Toán")
    assert "Đề số" not in parsed.title


def test_exam_units_put_school_papers_first() -> None:
    units, _ = plan_ingest_units(
        THPT_EXAM_ROOTS["EXAM25_MATH"],
        [
            _entry("20 DE VE DICH ON THI TOT NGHIEP MUC 5Đ+.pdf", mime=PDF_MIME),
            _entry("ĐỀ SỐ 08-TN THPT QG 2025-HDG.docx"),
            _entry("11. SỞ GIÁO DỤC NINH BÌNH (Thi thử TN THPT 2025 môn Toán).docx"),
        ],
    )
    assert [u.target.exam.source_class for u in units if u.target.exam] == ["SCHOOL_EXAM", "REVIEW_SET", "REVIEW_SET"]
    assert units[-1].target.exam is not None and units[-1].target.exam.kind == "BO_DE"


def test_internal_review_titles_are_numbered() -> None:
    b = _load_builder()
    taken = {"Đề ôn THPTQG 2026 môn Toán – Đề số 1", "Đề ôn THPTQG 2026 môn Toán – Đề số 3"}
    exam = {"year": 2026, "subject_label": "Toán"}
    assert b.internal_title(exam, taken) == "Đề ôn THPTQG 2026 môn Toán – Đề số 2"
    assert b.internal_title(exam, taken) == "Đề ôn THPTQG 2026 môn Toán – Đề số 4"
    physics = b.internal_title({"year": 2026, "subject_label": "Vật lí"}, taken)
    assert physics == "Đề ôn THPTQG 2026 môn Vật lí – Đề số 1"
    assert b.ACCESS_TIER == {"SCHOOL_EXAM": "FREE", "REVIEW_SET": "STUDENT_PRO"}


def test_topic_roots_cover_the_other_subjects() -> None:
    from app.modules.drive_sync.internal.thpt_manifest import ALL_DRIVE_ROOTS, THPT_TOPIC_ROOTS

    wanted = {"CHEM_10", "BIO_12", "HIST_11", "GEO_12", "CIVIC_10", "INFO_12", "ENG_11", "LIT_12"}
    assert wanted <= set(THPT_TOPIC_ROOTS)
    assert THPT_TOPIC_ROOTS["CHEM_12"].taxonomy_root == "k12.chemistry.hoa_hoc_12"
    assert THPT_TOPIC_ROOTS["CHEM_12"].curriculum_version_code == "kntt-hoa-hoc-12"
    assert set(THPT_PRIORITY_ROOTS) | set(THPT_TOPIC_ROOTS) | set(THPT_EXAM_ROOTS) == set(ALL_DRIVE_ROOTS)
    spec = THPT_TOPIC_ROOTS["CHEM_12"]
    lesson = classify_drive_item(
        spec, folder_path="/CHEM_12/1. Bộ 1. CHUYÊN ĐỀ ÔN THI ĐẠI HỌC HÓA HỌC 12 (NEW)",
        filename="CĐ 1. ESTER - LIPID.docx", mime_type=DOCX_MIME,
    )  # fmt: skip
    assert lesson.doc_role != "SKIP"
    assert lesson.taxonomy_code_path == "k12.chemistry.hoa_hoc_12"
    for folder in ("/CHEM_12/ĐÓNG GÓP Ở ĐÂY", "/CHEM_12/3. Bộ 3. KHO ĐỀ THI TN THPT (NEW)"):
        skipped = classify_drive_item(spec, folder_path=folder, filename="a.docx", mime_type=DOCX_MIME)
        assert skipped.doc_role == "SKIP", folder


def test_text_subjects_prefer_word_files_formula_subjects_pdf() -> None:
    from app.modules.drive_sync.internal.thpt_manifest import THPT_TOPIC_ROOTS

    pair = [
        _entry("04. Sở GD&ĐT Ninh Bình (Thi thử Tốt Nghiệp THPT 2025 môn Lịch Sử).docx", "/EXAM25_HIST"),
        _entry("04. Sở GD&ĐT Ninh Bình (Thi thử Tốt Nghiệp THPT 2025 môn Lịch Sử).pdf", "/EXAM25_HIST", PDF_MIME),
    ]
    hist, _ = plan_ingest_units(THPT_EXAM_ROOTS["EXAM25_HIST"], pair)
    assert [u.primary.mime_type for u in hist] == [DOCX_MIME]
    chem = [_entry("CĐ 1. ESTER.docx", "/CHEM_12/A"), _entry("CĐ 1. ESTER.pdf", "/CHEM_12/A", PDF_MIME)]
    units, _ = plan_ingest_units(THPT_TOPIC_ROOTS["CHEM_12"], chem)
    assert [u.primary.mime_type for u in units] == [PDF_MIME]


def test_lite_first_orders_flash_lite_models_first() -> None:
    from app.cli import lite_first

    assert lite_first("gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite") == (
        "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3-flash-preview"
    )


def test_group_codes_are_not_school_names() -> None:
    hxn = _name("ĐỀ SỐ 05-TN THPT QG 2025-HXN-HDG.docx", school_folder=True)
    assert hxn.source_class == REVIEW_SET
    assert "Trường" not in hxn.title
    assert _name("34. Kẻ Sặt - Hải Dương.docx", "Vật lí", school_folder=True).source_class == SCHOOL_EXAM


def test_weekly_report_flags_code_like_titles() -> None:
    path = Path(__file__).resolve().parents[1] / "scripts" / "drive_ingest_report.py"
    spec = importlib.util.spec_from_file_location("drive_ingest_report", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    assert mod.flag_title("Đề thi thử TN THPT 2025 môn Toán – Trường THPT Hxn – Đề số 1")
    assert mod.flag_title("Đề thi thử TN THPT 2025 môn Toán – Trường THPT Hh3")
    assert not mod.flag_title("Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Ninh Bình – Lần 2")
    assert not mod.flag_title("Đề thi thử TN THPT 2025 môn Vật lí – Trường THPT Kẻ Sặt (Hải Dương)")
