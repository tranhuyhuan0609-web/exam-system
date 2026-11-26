"""Kỳ thi Đánh giá năng lực / Đánh giá tư duy: HSA (ĐHQG Hà Nội), V-ACT (ĐHQG-HCM), TSA (ĐH Bách khoa Hà Nội).

Cấu trúc theo đề minh họa công bố cho kỳ thi 2025 (version `2025.1`). Các tổ chức thi điều chỉnh hằng năm: khi có cấu
trúc mới, thêm một version mới (không sửa version đã có đề gắn vào).

* **HSA** — 150 câu / 195 phút, 3 phần thi bắt buộc làm lần lượt: (1) Toán học và Xử lý số liệu 50 câu / 75 phút,
  (2) Văn học – Ngôn ngữ 50 câu / 60 phút, (3) chọn **Khoa học** (Lý, Hóa, Sinh, Sử, Địa) **hoặc Tiếng Anh**, 50 câu /
  60 phút. 1 điểm/câu, thang 150. Ngoài 2 đề trọn bộ (`FULL_KHOA_HOC`, `FULL_TIENG_ANH`) có đề luyện từng phần.
* **V-ACT** — 120 câu / 150 phút, toàn bộ trắc nghiệm 4 lựa chọn: Sử dụng ngôn ngữ (Tiếng Việt 30, Tiếng Anh 30),
  Toán học 30, Tư duy khoa học 30 (logic, phân tích số liệu, suy luận khoa học). Thang 1.200: điểm chính thức được tính
  theo trọng số độ khó của từng câu (IRT), nên 10 điểm/câu ở đây là **điểm danh nghĩa** của đề luyện (`estimate`).
  Kỳ thi không chia giờ theo phần: đề luyện từng phần dùng thời gian tỉ lệ theo số câu (1,25 phút/câu).
* **TSA** — 150 phút, 3 phần: Tư duy Toán học 40 câu / 60 phút, Tư duy Đọc hiểu 20 câu / 30 phút, Tư duy Khoa học /
  Giải quyết vấn đề 40 câu / 60 phút; thang 100, 1 điểm/câu. Dạng câu: nhiều lựa chọn, đúng/sai, điền đáp án, kéo thả
  (ghép cặp). Mã framework `DGTD_TSA` (Đánh giá tư duy).
"""

from __future__ import annotations

from app.contracts.enums import QuestionItemType
from app.domain.packs.model import AcademicPack, BlueprintTemplate, framework, section, topic_tree, topics_of

T = QuestionItemType
VERSION = "2025.1"

# --- HSA -------------------------------------------------------------------------------------------------------------

HSA_CODE = "DGNL_HSA"
_HSA_MATH_TYPES = (T.SINGLE_CHOICE, T.MULTIPLE_SELECT, T.CLUSTER_TRUE_FALSE, T.SHORT_NUMERIC, T.FILL_IN_BLANK)
_HSA_SCIENCE_TYPES = (T.SINGLE_CHOICE, T.MULTIPLE_SELECT, T.CLUSTER_TRUE_FALSE, T.SHORT_NUMERIC)
_HSA_TEXT_TYPES = (T.SINGLE_CHOICE, T.FILL_IN_BLANK)

HSA_TOPICS = topic_tree(
    "HSA",
    "ĐGNL ĐHQG Hà Nội (HSA)",
    {
        "TOAN": (
            "Toán học và Xử lý số liệu",
            (
                ("DAI_SO", "Đại số và hàm số"),
                ("GIAI_TICH", "Giải tích"),
                ("HINH_HOC", "Hình học và đo lường"),
                ("XAC_SUAT_THONG_KE", "Xác suất – Thống kê"),
                ("XU_LY_SO_LIEU", "Xử lý số liệu, biểu đồ"),
            ),
        ),
        "VAN": (
            "Văn học – Ngôn ngữ",
            (
                ("VAN_HOC", "Kiến thức văn học"),
                ("TIENG_VIET", "Tiếng Việt: từ, câu, phong cách"),
                ("DOC_HIEU", "Đọc hiểu văn bản"),
            ),
        ),
        "KHOA_HOC": (
            "Khoa học",
            (
                ("VAT_LY", "Vật lí"),
                ("HOA_HOC", "Hóa học"),
                ("SINH_HOC", "Sinh học"),
                ("LICH_SU", "Lịch sử"),
                ("DIA_LY", "Địa lí"),
            ),
        ),
        "TIENG_ANH": (
            "Tiếng Anh",
            (
                ("NGU_PHAP", "Grammar"),
                ("TU_VUNG", "Vocabulary"),
                ("DOC_HIEU", "Reading comprehension"),
            ),
        ),
    },
)

_HSA_MATH = section("TOAN_XU_LY_SO_LIEU", T.SINGLE_CHOICE, 50, "1", _HSA_MATH_TYPES)
_HSA_LIT = section("VAN_HOC_NGON_NGU", T.SINGLE_CHOICE, 50, "1", _HSA_TEXT_TYPES)
_HSA_SCI = section("KHOA_HOC", T.SINGLE_CHOICE, 50, "1", _HSA_SCIENCE_TYPES)
_HSA_ENG = section("TIENG_ANH", T.SINGLE_CHOICE, 50, "1", _HSA_TEXT_TYPES)

HSA_FRAMEWORKS = (
    framework(HSA_CODE, "FULL_KHOA_HOC", 195, (_HSA_MATH, _HSA_LIT, _HSA_SCI)),
    framework(HSA_CODE, "FULL_TIENG_ANH", 195, (_HSA_MATH, _HSA_LIT, _HSA_ENG)),
    framework(HSA_CODE, "TOAN_XU_LY_SO_LIEU", 75, (_HSA_MATH,)),
    framework(HSA_CODE, "VAN_HOC_NGON_NGU", 60, (_HSA_LIT,)),
    framework(HSA_CODE, "KHOA_HOC", 60, (_HSA_SCI,)),
    framework(HSA_CODE, "TIENG_ANH", 60, (_HSA_ENG,)),
)
_HSA_SECTION_TOPICS = {
    "TOAN_XU_LY_SO_LIEU": topics_of(HSA_TOPICS, "HSA.TOAN"),
    "VAN_HOC_NGON_NGU": topics_of(HSA_TOPICS, "HSA.VAN"),
    "KHOA_HOC": topics_of(HSA_TOPICS, "HSA.KHOA_HOC"),
    "TIENG_ANH": topics_of(HSA_TOPICS, "HSA.TIENG_ANH"),
}

HSA_PACK = AcademicPack(
    code="DGNL_HSA",
    name="Đánh giá năng lực ĐHQG Hà Nội (HSA)",
    taxonomy_root_prefix="HSA",
    framework_code=HSA_CODE,
    framework_name="HSA – Đánh giá năng lực ĐHQG Hà Nội (150 câu / 195 phút)",
    version_code=VERSION,
    scoring_code="DGNL_HSA_RAW_150",
    scoring_rules={
        "framework_code": HSA_CODE,
        "scale": "0-150",
        "points_per_question": "1",
        "parts": ["TOAN_XU_LY_SO_LIEU", "VAN_HOC_NGON_NGU", "KHOA_HOC|TIENG_ANH"],
    },
    frameworks=HSA_FRAMEWORKS,
    topics=HSA_TOPICS,
    blueprints=tuple(
        BlueprintTemplate(
            name=f"HSA {VERSION} – {spec.subject_code}",
            subject_code=spec.subject_code,
            topics_by_section={s.section_code: _HSA_SECTION_TOPICS[s.section_code] for s in spec.sections},
        )
        for spec in HSA_FRAMEWORKS
    ),
    extra_manifest={"organizer": "ĐHQG Hà Nội", "exam_family": "DGNL", "choice_part": ["KHOA_HOC", "TIENG_ANH"]},
)

# --- V-ACT -----------------------------------------------------------------------------------------------------------

VACT_CODE = "DGNL_VACT"
VACT_TOPICS = topic_tree(
    "VACT",
    "ĐGNL ĐHQG TP.HCM (V-ACT)",
    {
        "TIENG_VIET": (
            "Sử dụng ngôn ngữ – Tiếng Việt",
            (
                ("TU_VUNG_NGU_PHAP", "Từ vựng, ngữ pháp tiếng Việt"),
                ("DOC_HIEU", "Đọc hiểu văn bản"),
                ("VAN_HOC", "Văn học"),
            ),
        ),
        "TIENG_ANH": (
            "Sử dụng ngôn ngữ – Tiếng Anh",
            (("NGU_PHAP", "Grammar"), ("TU_VUNG", "Vocabulary"), ("DOC_HIEU", "Reading comprehension")),
        ),
        "TOAN": (
            "Toán học",
            (
                ("DAI_SO", "Đại số"),
                ("GIAI_TICH", "Giải tích"),
                ("HINH_HOC", "Hình học"),
                ("XAC_SUAT_THONG_KE", "Xác suất – Thống kê"),
            ),
        ),
        "TU_DUY_KHOA_HOC": (
            "Tư duy khoa học",
            (
                ("LOGIC", "Suy luận logic"),
                ("PHAN_TICH_SO_LIEU", "Phân tích số liệu"),
                ("SUY_LUAN_KHOA_HOC", "Suy luận khoa học (Lí, Hóa, Sinh)"),
            ),
        ),
    },
)
_VACT_VIET = section("TIENG_VIET", T.SINGLE_CHOICE, 30, "10")
_VACT_ENG = section("TIENG_ANH", T.SINGLE_CHOICE, 30, "10")
_VACT_MATH = section("TOAN_HOC", T.SINGLE_CHOICE, 30, "10")
_VACT_SCI = section("TU_DUY_KHOA_HOC", T.SINGLE_CHOICE, 30, "10")
_VACT_MIN_PER_Q = 150 / 120

VACT_FRAMEWORKS = (
    framework(VACT_CODE, "FULL", 150, (_VACT_VIET, _VACT_ENG, _VACT_MATH, _VACT_SCI), total_points="1200"),
    framework(VACT_CODE, "SU_DUNG_NGON_NGU", 60 * _VACT_MIN_PER_Q, (_VACT_VIET, _VACT_ENG)),
    framework(VACT_CODE, "TOAN_HOC", 30 * _VACT_MIN_PER_Q, (_VACT_MATH,)),
    framework(VACT_CODE, "TU_DUY_KHOA_HOC", 30 * _VACT_MIN_PER_Q, (_VACT_SCI,)),
)
_VACT_SECTION_TOPICS = {
    "TIENG_VIET": topics_of(VACT_TOPICS, "VACT.TIENG_VIET"),
    "TIENG_ANH": topics_of(VACT_TOPICS, "VACT.TIENG_ANH"),
    "TOAN_HOC": topics_of(VACT_TOPICS, "VACT.TOAN"),
    "TU_DUY_KHOA_HOC": topics_of(VACT_TOPICS, "VACT.TU_DUY_KHOA_HOC"),
}

VACT_PACK = AcademicPack(
    code="DGNL_VACT",
    name="Đánh giá năng lực ĐHQG TP.HCM (V-ACT)",
    taxonomy_root_prefix="VACT",
    framework_code=VACT_CODE,
    framework_name="V-ACT – Đánh giá năng lực ĐHQG-HCM (120 câu / 150 phút)",
    version_code=VERSION,
    scoring_code="DGNL_VACT_1200",
    scoring_rules={
        "framework_code": VACT_CODE,
        "scale": "0-1200",
        "nominal_points_per_question": "10",
        "estimate": True,  # the official score weights each item by difficulty (IRT); a practice score is nominal
    },
    frameworks=VACT_FRAMEWORKS,
    topics=VACT_TOPICS,
    blueprints=tuple(
        BlueprintTemplate(
            name=f"V-ACT {VERSION} – {spec.subject_code}",
            subject_code=spec.subject_code,
            topics_by_section={s.section_code: _VACT_SECTION_TOPICS[s.section_code] for s in spec.sections},
        )
        for spec in VACT_FRAMEWORKS
    ),
    extra_manifest={"organizer": "ĐHQG TP.HCM", "exam_family": "DGNL"},
)

# --- TSA -------------------------------------------------------------------------------------------------------------

TSA_CODE = "DGTD_TSA"
_TSA_TYPES = (T.SINGLE_CHOICE, T.MULTIPLE_SELECT, T.CLUSTER_TRUE_FALSE, T.SHORT_NUMERIC, T.FILL_IN_BLANK, T.MATCHING)
TSA_TOPICS = topic_tree(
    "TSA",
    "Đánh giá tư duy ĐH Bách khoa Hà Nội (TSA)",
    {
        "TOAN": (
            "Tư duy Toán học",
            (
                ("DAI_SO", "Đại số"),
                ("GIAI_TICH", "Giải tích"),
                ("HINH_HOC", "Hình học"),
                ("XAC_SUAT_THONG_KE", "Xác suất – Thống kê"),
            ),
        ),
        "DOC_HIEU": (
            "Tư duy Đọc hiểu",
            (("VAN_BAN_KHOA_HOC", "Văn bản khoa học"), ("VAN_BAN_XA_HOI", "Văn bản xã hội")),
        ),
        "KHOA_HOC": (
            "Tư duy Khoa học / Giải quyết vấn đề",
            (
                ("VAT_LY", "Vật lí"),
                ("HOA_HOC", "Hóa học"),
                ("SINH_HOC", "Sinh học"),
                ("GIAI_QUYET_VAN_DE", "Giải quyết vấn đề"),
            ),
        ),
    },
)
_TSA_MATH = section("TU_DUY_TOAN_HOC", T.SINGLE_CHOICE, 40, "1", _TSA_TYPES)
_TSA_READ = section("TU_DUY_DOC_HIEU", T.SINGLE_CHOICE, 20, "1", (T.SINGLE_CHOICE, T.CLUSTER_TRUE_FALSE, T.MATCHING))
_TSA_SCI = section("TU_DUY_KHOA_HOC", T.SINGLE_CHOICE, 40, "1", _TSA_TYPES)

TSA_FRAMEWORKS = (
    framework(TSA_CODE, "FULL", 150, (_TSA_MATH, _TSA_READ, _TSA_SCI)),
    framework(TSA_CODE, "TU_DUY_TOAN_HOC", 60, (_TSA_MATH,)),
    framework(TSA_CODE, "TU_DUY_DOC_HIEU", 30, (_TSA_READ,)),
    framework(TSA_CODE, "TU_DUY_KHOA_HOC", 60, (_TSA_SCI,)),
)
_TSA_SECTION_TOPICS = {
    "TU_DUY_TOAN_HOC": topics_of(TSA_TOPICS, "TSA.TOAN"),
    "TU_DUY_DOC_HIEU": topics_of(TSA_TOPICS, "TSA.DOC_HIEU"),
    "TU_DUY_KHOA_HOC": topics_of(TSA_TOPICS, "TSA.KHOA_HOC"),
}

TSA_PACK = AcademicPack(
    code="DGTD_TSA",
    name="Đánh giá tư duy ĐH Bách khoa Hà Nội (TSA)",
    taxonomy_root_prefix="TSA",
    framework_code=TSA_CODE,
    framework_name="TSA – Đánh giá tư duy ĐH Bách khoa Hà Nội (100 câu / 150 phút)",
    version_code=VERSION,
    scoring_code="DGTD_TSA_RAW_100",
    scoring_rules={"framework_code": TSA_CODE, "scale": "0-100", "points_per_question": "1"},
    frameworks=TSA_FRAMEWORKS,
    topics=TSA_TOPICS,
    blueprints=tuple(
        BlueprintTemplate(
            name=f"TSA {VERSION} – {spec.subject_code}",
            subject_code=spec.subject_code,
            topics_by_section={s.section_code: _TSA_SECTION_TOPICS[s.section_code] for s in spec.sections},
        )
        for spec in TSA_FRAMEWORKS
    ),
    extra_manifest={"organizer": "ĐH Bách khoa Hà Nội", "exam_family": "DGTD"},
)

DGNL_PACKS: tuple[AcademicPack, ...] = (HSA_PACK, VACT_PACK, TSA_PACK)
