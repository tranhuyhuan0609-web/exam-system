"""Đại học đại cương: đề thi kết thúc học phần (khung tham chiếu `DHDC`, version `2026.1`).

Mỗi học phần là một subject của framework `DHDC`, với đề cuối kỳ thang 10 theo khung phổ biến của các trường kỹ
thuật / kinh tế. Đây là **khung tham chiếu**: mỗi trường có đề cương riêng, nên giảng viên sao chép blueprint mẫu vào
tenant của trường và chỉnh số câu, thời gian, trọng số theo đề cương của mình (blueprint là dữ liệu theo tenant).

* Toán – Kỹ thuật (Giải tích 1, Giải tích 2, Đại số tuyến tính, Xác suất thống kê, Vật lý đại cương):
  90 phút, 20 câu trắc nghiệm × 0,25 + 4 câu tự luận × 1,25.
* CNTT (Lập trình C, Lập trình Python, Cấu trúc dữ liệu và giải thuật):
  90 phút, 20 câu trắc nghiệm × 0,25 + 2 bài viết mã × 2,5.
* Kinh tế (Kinh tế vi mô, Kinh tế vĩ mô, Nguyên lý kế toán):
  60 phút, 30 câu trắc nghiệm × 0,2 + 2 bài tập × 2.

Đề cương chương của từng học phần là cây chủ đề `DHDC.<HỌC_PHẦN>.<CHƯƠNG>` mà ma trận đề và ngân hàng câu hỏi dùng.
"""

from __future__ import annotations

from app.contracts.enums import QuestionItemType
from app.domain.packs.model import AcademicPack, BlueprintTemplate, framework, section, topic_tree, topics_of

T = QuestionItemType
DHDC_CODE = "DHDC"
VERSION = "2026.1"

GROUP_MATH_ENGINEERING = "TOAN_KY_THUAT"
GROUP_IT = "CNTT"
GROUP_ECONOMICS = "KINH_TE"

# course code -> (group, name, chapters)
COURSES: dict[str, tuple[str, str, tuple[tuple[str, str], ...]]] = {
    "GIAI_TICH_1": (
        GROUP_MATH_ENGINEERING,
        "Giải tích 1",
        (
            ("GIOI_HAN_LIEN_TUC", "Giới hạn và liên tục của hàm một biến"),
            ("DAO_HAM_VI_PHAN", "Đạo hàm và vi phân"),
            ("UNG_DUNG_DAO_HAM", "Ứng dụng của đạo hàm, khai triển Taylor"),
            ("TICH_PHAN_BAT_DINH", "Tích phân bất định"),
            ("TICH_PHAN_XAC_DINH", "Tích phân xác định và ứng dụng"),
            ("TICH_PHAN_SUY_RONG", "Tích phân suy rộng"),
            ("HAM_NHIEU_BIEN", "Hàm nhiều biến, đạo hàm riêng, cực trị"),
        ),
    ),
    "GIAI_TICH_2": (
        GROUP_MATH_ENGINEERING,
        "Giải tích 2",
        (
            ("TICH_PHAN_BOI", "Tích phân kép và tích phân bội ba"),
            ("TICH_PHAN_DUONG", "Tích phân đường"),
            ("TICH_PHAN_MAT", "Tích phân mặt"),
            ("LY_THUYET_TRUONG", "Lý thuyết trường"),
            ("CHUOI_SO", "Chuỗi số"),
            ("CHUOI_HAM", "Chuỗi hàm, chuỗi lũy thừa, chuỗi Fourier"),
            ("PHUONG_TRINH_VI_PHAN", "Phương trình vi phân"),
        ),
    ),
    "DAI_SO_TUYEN_TINH": (
        GROUP_MATH_ENGINEERING,
        "Đại số tuyến tính",
        (
            ("MA_TRAN_DINH_THUC", "Ma trận và định thức"),
            ("HE_PHUONG_TRINH", "Hệ phương trình tuyến tính"),
            ("KHONG_GIAN_VECTOR", "Không gian vector"),
            ("ANH_XA_TUYEN_TINH", "Ánh xạ tuyến tính"),
            ("TRI_RIENG_VECTOR_RIENG", "Trị riêng, vector riêng, chéo hóa"),
            ("DANG_TOAN_PHUONG", "Dạng toàn phương"),
            ("KHONG_GIAN_EUCLID", "Không gian Euclid"),
        ),
    ),
    "XAC_SUAT_THONG_KE": (
        GROUP_MATH_ENGINEERING,
        "Xác suất thống kê",
        (
            ("BIEN_CO_XAC_SUAT", "Biến cố và xác suất"),
            ("BIEN_NGAU_NHIEN", "Biến ngẫu nhiên"),
            ("PHAN_PHOI_THONG_DUNG", "Các phân phối xác suất thông dụng"),
            ("VECTOR_NGAU_NHIEN", "Vector ngẫu nhiên"),
            ("LUAT_SO_LON", "Luật số lớn và định lý giới hạn trung tâm"),
            ("UOC_LUONG_THAM_SO", "Ước lượng tham số"),
            ("KIEM_DINH_GIA_THUYET", "Kiểm định giả thuyết thống kê"),
            ("HOI_QUY_TUONG_QUAN", "Tương quan và hồi quy"),
        ),
    ),
    "VAT_LY_DAI_CUONG": (
        GROUP_MATH_ENGINEERING,
        "Vật lý đại cương",
        (
            ("DONG_HOC", "Động học chất điểm"),
            ("DONG_LUC_HOC", "Động lực học chất điểm"),
            ("CONG_NANG_LUONG", "Công, năng lượng và các định luật bảo toàn"),
            ("CO_HE_VAT_RAN", "Cơ hệ chất điểm và vật rắn"),
            ("NHIET_HOC", "Nhiệt học, nguyên lý nhiệt động lực học"),
            ("TRUONG_TINH_DIEN", "Trường tĩnh điện"),
            ("TU_TRUONG", "Từ trường"),
            ("CAM_UNG_DIEN_TU", "Cảm ứng điện từ"),
        ),
    ),
    "LAP_TRINH_C": (
        GROUP_IT,
        "Lập trình C",
        (
            ("KIEU_DU_LIEU_TOAN_TU", "Kiểu dữ liệu, biến, toán tử"),
            ("CAU_TRUC_DIEU_KHIEN", "Cấu trúc điều khiển"),
            ("HAM", "Hàm và phạm vi biến"),
            ("MANG_CHUOI", "Mảng và chuỗi ký tự"),
            ("CON_TRO", "Con trỏ và cấp phát động"),
            ("STRUCT", "Kiểu cấu trúc"),
            ("TEP_TIN", "Làm việc với tệp"),
        ),
    ),
    "LAP_TRINH_PYTHON": (
        GROUP_IT,
        "Lập trình Python",
        (
            ("CU_PHAP_KIEU_DU_LIEU", "Cú pháp và kiểu dữ liệu"),
            ("CAU_TRUC_DIEU_KHIEN", "Cấu trúc điều khiển"),
            ("HAM_MODULE", "Hàm và module"),
            ("LIST_DICT_SET", "List, tuple, dict, set"),
            ("CHUOI_TEP", "Xử lý chuỗi và tệp"),
            ("HUONG_DOI_TUONG", "Lập trình hướng đối tượng"),
            ("NGOAI_LE", "Xử lý ngoại lệ"),
        ),
    ),
    "CTDL_GIAI_THUAT": (
        GROUP_IT,
        "Cấu trúc dữ liệu và giải thuật",
        (
            ("DO_PHUC_TAP", "Độ phức tạp thuật toán"),
            ("DE_QUY", "Đệ quy"),
            ("DANH_SACH_LIEN_KET", "Danh sách liên kết"),
            ("NGAN_XEP_HANG_DOI", "Ngăn xếp và hàng đợi"),
            ("CAY", "Cây, cây nhị phân tìm kiếm"),
            ("SAP_XEP", "Các thuật toán sắp xếp"),
            ("TIM_KIEM_BAM", "Tìm kiếm và bảng băm"),
            ("DO_THI", "Đồ thị và duyệt đồ thị"),
        ),
    ),
    "MICROECONOMICS": (
        GROUP_ECONOMICS,
        "Kinh tế vi mô",
        (
            ("CUNG_CAU", "Cung, cầu và giá cả thị trường"),
            ("CO_GIAN", "Độ co giãn"),
            ("NGUOI_TIEU_DUNG", "Lý thuyết hành vi người tiêu dùng"),
            ("SAN_XUAT_CHI_PHI", "Lý thuyết sản xuất và chi phí"),
            ("CANH_TRANH_HOAN_HAO", "Thị trường cạnh tranh hoàn hảo"),
            ("DOC_QUYEN", "Độc quyền"),
            ("CANH_TRANH_KHONG_HOAN_HAO", "Cạnh tranh độc quyền và độc quyền nhóm"),
            ("THI_TRUONG_YEU_TO", "Thị trường các yếu tố sản xuất"),
        ),
    ),
    "MACROECONOMICS": (
        GROUP_ECONOMICS,
        "Kinh tế vĩ mô",
        (
            ("DO_LUONG_SAN_LUONG", "Đo lường sản lượng quốc gia (GDP, GNP)"),
            ("TONG_CAU_TAI_KHOA", "Tổng cầu và chính sách tài khóa"),
            ("TIEN_TE_NGAN_HANG", "Tiền tệ, ngân hàng và chính sách tiền tệ"),
            ("IS_LM", "Mô hình IS-LM"),
            ("TONG_CUNG_TONG_CAU", "Tổng cung, tổng cầu (AS-AD)"),
            ("LAM_PHAT_THAT_NGHIEP", "Lạm phát và thất nghiệp"),
            ("KINH_TE_MO", "Kinh tế vĩ mô của nền kinh tế mở"),
        ),
    ),
    "NGUYEN_LY_KE_TOAN": (
        GROUP_ECONOMICS,
        "Nguyên lý kế toán",
        (
            ("TONG_QUAN", "Tổng quan về kế toán"),
            ("BAO_CAO_TAI_CHINH", "Báo cáo tài chính"),
            ("TAI_KHOAN_GHI_SO_KEP", "Tài khoản và ghi sổ kép"),
            ("TINH_GIA", "Tính giá các đối tượng kế toán"),
            ("CHUNG_TU_KIEM_KE", "Chứng từ và kiểm kê"),
            ("QUA_TRINH_KINH_DOANH", "Kế toán các quá trình kinh doanh chủ yếu"),
            ("SO_KE_TOAN", "Sổ kế toán và hình thức kế toán"),
        ),
    ),
}

GROUP_NAMES = {
    GROUP_MATH_ENGINEERING: "Toán – Kỹ thuật",
    GROUP_IT: "Công nghệ thông tin",
    GROUP_ECONOMICS: "Kinh tế",
}

# group -> (minutes, MCQ count, MCQ points, essay count, essay points)
_EXAM_SHAPE: dict[str, tuple[int, int, str, int, str]] = {
    GROUP_MATH_ENGINEERING: (90, 20, "0.25", 4, "1.25"),
    GROUP_IT: (90, 20, "0.25", 2, "2.5"),
    GROUP_ECONOMICS: (60, 30, "0.2", 2, "2"),
}

DHDC_TOPICS = topic_tree(
    "DHDC",
    "Đại học đại cương",
    {code: (name, chapters) for code, (_group, name, chapters) in COURSES.items()},
)


def _course_framework(code: str):
    group = COURSES[code][0]
    minutes, mcq, mcq_points, essays, essay_points = _EXAM_SHAPE[group]
    return framework(
        DHDC_CODE,
        code,
        minutes,
        (
            section("PART_I_MCQ", T.SINGLE_CHOICE, mcq, mcq_points, (T.SINGLE_CHOICE, T.MULTIPLE_SELECT)),
            section("PART_IV_ESSAY", T.ESSAY, essays, essay_points),
        ),
    )


DHDC_FRAMEWORKS = tuple(_course_framework(code) for code in COURSES)

DHDC_PACK = AcademicPack(
    code="DHDC",
    name="Đại học đại cương",
    taxonomy_root_prefix="DHDC",
    framework_code=DHDC_CODE,
    framework_name="Đại học đại cương – Đề thi kết thúc học phần (khung tham chiếu)",
    version_code=VERSION,
    scoring_code="DHDC_FINAL_10",
    scoring_rules={
        "framework_code": DHDC_CODE,
        "scale": "0-10",
        "PART_I_MCQ": {"points_per_question": "by course group"},
        "PART_IV_ESSAY": {"graded_by": "rubric (AI draft, teacher confirms)"},
        "groups": {g: {"minutes": s[0], "mcq": s[1], "essays": s[3]} for g, s in _EXAM_SHAPE.items()},
    },
    frameworks=DHDC_FRAMEWORKS,
    topics=DHDC_TOPICS,
    blueprints=tuple(
        BlueprintTemplate(
            name=f"ĐHĐC {VERSION} – {COURSES[spec.subject_code][1]}",
            subject_code=spec.subject_code,
            topics_by_section={
                s.section_code: topics_of(DHDC_TOPICS, f"DHDC.{spec.subject_code}") for s in spec.sections
            },
        )
        for spec in DHDC_FRAMEWORKS
    ),
    extra_manifest={
        "exam_family": "UNIVERSITY_GENERAL",
        "groups": {g: [c for c, (grp, _n, _c) in COURSES.items() if grp == g] for g in GROUP_NAMES},
        "reference_only": True,  # a school copies a template into its own tenant and adapts it
    },
)
