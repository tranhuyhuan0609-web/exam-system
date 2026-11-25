"""Tables of contents of two more SGK series for THPT Toán, Vật lí, Hóa học 10-12: Chân trời sáng tạo (CTST) and
Cánh diều (CD), in the shape of `k12_curriculum_data.get_master_k12_catalog()` subjects.

EDITORIAL STATUS: DRAFT. These were written from general knowledge of the books, not copied from an official
source; chapter and lesson titles and their order may differ from the printed edition. They are seeded as DRAFT
curriculum versions (invisible to visitors) and must be checked against the physical books by an editor before a
version is moved to PUBLISHED (`seed-k12` reports every lesson and the KNTT lesson it was mapped to).

Tiếng Anh is deliberately absent: the three series use three different courses (Global Success, Friends Global,
Explore New Worlds...), whose units do not correspond one to one, so mapping them onto one topic tree would be wrong.
"""

from __future__ import annotations

from typing import Any

BOOK_SERIES: dict[str, dict[str, str]] = {
    "kntt": {"label": "KNTT", "name": "Kết nối tri thức", "code_prefix": "kntt"},
    "ctst": {"label": "CTST", "name": "Chân trời sáng tạo", "code_prefix": "ctst"},
    "canh-dieu": {"label": "CANH_DIEU", "name": "Cánh diều", "code_prefix": "canh-dieu"},
}


def _book(slug: str, name: str, subject_code: str, grade: int, chapters: list[tuple[str, list[str]]]) -> dict[str, Any]:
    out = []
    for c_idx, (c_title, lessons) in enumerate(chapters, start=1):
        out.append(
            {
                "id": f"c{c_idx}",
                "title": c_title,
                "lessons": [{"id": f"b{l_idx}", "title": t} for l_idx, t in enumerate(lessons, start=1)],
            }
        )
    return {"slug": slug, "name": name, "subject_code": subject_code, "grade": grade, "chapters": out}


_CTST: list[dict[str, Any]] = [
    _book("toan-10", "Toán 10", "MATH", 10, [
        ("Chương I. Mệnh đề và tập hợp", ["Bài 1. Mệnh đề", "Bài 2. Tập hợp", "Bài 3. Các phép toán trên tập hợp"]),
        ("Chương II. Bất phương trình và hệ bất phương trình bậc nhất hai ẩn", [
            "Bài 1. Bất phương trình bậc nhất hai ẩn", "Bài 2. Hệ bất phương trình bậc nhất hai ẩn"]),
        ("Chương III. Hàm số bậc hai và đồ thị", ["Bài 1. Hàm số và đồ thị", "Bài 2. Hàm số bậc hai"]),
        ("Chương IV. Hệ thức lượng trong tam giác", [
            "Bài 1. Giá trị lượng giác của một góc từ 0° đến 180°", "Bài 2. Định lí côsin và định lí sin",
            "Bài 3. Giải tam giác và ứng dụng thực tế"]),
        ("Chương V. Vectơ", [
            "Bài 1. Khái niệm vectơ", "Bài 2. Tổng và hiệu của hai vectơ", "Bài 3. Tích của một số với một vectơ",
            "Bài 4. Tích vô hướng của hai vectơ"]),
        ("Chương VI. Thống kê", [
            "Bài 1. Số gần đúng và sai số", "Bài 2. Mô tả và biểu diễn dữ liệu trên các bảng và biểu đồ",
            "Bài 3. Các số đặc trưng đo xu thế trung tâm của mẫu số liệu",
            "Bài 4. Các số đặc trưng đo mức độ phân tán của mẫu số liệu"]),
        ("Chương VII. Bất phương trình bậc hai một ẩn", [
            "Bài 1. Dấu của tam thức bậc hai", "Bài 2. Giải bất phương trình bậc hai một ẩn",
            "Bài 3. Phương trình quy về phương trình bậc hai"]),
        ("Chương VIII. Đại số tổ hợp", [
            "Bài 1. Quy tắc cộng và quy tắc nhân", "Bài 2. Hoán vị, chỉnh hợp và tổ hợp", "Bài 3. Nhị thức Newton"]),
        ("Chương IX. Phương pháp toạ độ trong mặt phẳng", [
            "Bài 1. Toạ độ của vectơ", "Bài 2. Đường thẳng trong mặt phẳng toạ độ",
            "Bài 3. Đường tròn trong mặt phẳng toạ độ", "Bài 4. Ba đường conic trong mặt phẳng toạ độ"]),
        ("Chương X. Xác suất", ["Bài 1. Không gian mẫu và biến cố", "Bài 2. Xác suất của biến cố"]),
    ]),
    _book("toan-11", "Toán 11", "MATH", 11, [
        ("Chương I. Hàm số lượng giác và phương trình lượng giác", [
            "Bài 1. Góc lượng giác", "Bài 2. Giá trị lượng giác của một góc lượng giác",
            "Bài 3. Các công thức lượng giác", "Bài 4. Hàm số lượng giác và đồ thị",
            "Bài 5. Phương trình lượng giác cơ bản"]),
        ("Chương II. Dãy số. Cấp số cộng. Cấp số nhân", ["Bài 1. Dãy số", "Bài 2. Cấp số cộng", "Bài 3. Cấp số nhân"]),
        ("Chương III. Giới hạn. Hàm số liên tục", [
            "Bài 1. Giới hạn của dãy số", "Bài 2. Giới hạn của hàm số", "Bài 3. Hàm số liên tục"]),
        ("Chương IV. Đường thẳng và mặt phẳng. Quan hệ song song trong không gian", [
            "Bài 1. Điểm, đường thẳng và mặt phẳng trong không gian", "Bài 2. Hai đường thẳng song song",
            "Bài 3. Đường thẳng và mặt phẳng song song", "Bài 4. Hai mặt phẳng song song", "Bài 5. Phép chiếu song song"]),
        ("Chương V. Các số đặc trưng đo xu thế trung tâm cho mẫu số liệu ghép nhóm", [
            "Bài 1. Số trung bình và mốt của mẫu số liệu ghép nhóm",
            "Bài 2. Trung vị và tứ phân vị của mẫu số liệu ghép nhóm"]),
        ("Chương VI. Hàm số mũ và hàm số lôgarit", [
            "Bài 1. Phép tính luỹ thừa", "Bài 2. Phép tính lôgarit", "Bài 3. Hàm số mũ. Hàm số lôgarit",
            "Bài 4. Phương trình, bất phương trình mũ và lôgarit"]),
        ("Chương VII. Đạo hàm", ["Bài 1. Đạo hàm", "Bài 2. Các quy tắc tính đạo hàm"]),
        ("Chương VIII. Quan hệ vuông góc trong không gian. Phép chiếu vuông góc", [
            "Bài 1. Hai đường thẳng vuông góc", "Bài 2. Đường thẳng vuông góc với mặt phẳng",
            "Bài 3. Hai mặt phẳng vuông góc", "Bài 4. Khoảng cách trong không gian",
            "Bài 5. Góc giữa đường thẳng và mặt phẳng. Góc nhị diện"]),
        ("Chương IX. Xác suất", [
            "Bài 1. Biến cố giao và quy tắc nhân xác suất", "Bài 2. Biến cố hợp và quy tắc cộng xác suất"]),
    ]),
    _book("toan-12", "Toán 12", "MATH", 12, [
        ("Chương I. Ứng dụng đạo hàm để khảo sát và vẽ đồ thị hàm số", [
            "Bài 1. Tính đơn điệu và cực trị của hàm số", "Bài 2. Giá trị lớn nhất, giá trị nhỏ nhất của hàm số",
            "Bài 3. Đường tiệm cận của đồ thị hàm số", "Bài 4. Khảo sát và vẽ đồ thị hàm số"]),
        ("Chương II. Vectơ và hệ trục toạ độ trong không gian", [
            "Bài 1. Vectơ và các phép toán trong không gian", "Bài 2. Toạ độ của vectơ trong không gian",
            "Bài 3. Biểu thức toạ độ của các phép toán vectơ"]),
        ("Chương III. Các số đặc trưng đo mức độ phân tán cho mẫu số liệu ghép nhóm", [
            "Bài 1. Khoảng biến thiên và khoảng tứ phân vị", "Bài 2. Phương sai và độ lệch chuẩn"]),
        ("Chương IV. Nguyên hàm và tích phân", [
            "Bài 1. Nguyên hàm", "Bài 2. Tích phân", "Bài 3. Ứng dụng hình học của tích phân"]),
        ("Chương V. Phương trình mặt phẳng, đường thẳng, mặt cầu trong không gian", [
            "Bài 1. Phương trình mặt phẳng", "Bài 2. Phương trình đường thẳng trong không gian",
            "Bài 3. Phương trình mặt cầu"]),
        ("Chương VI. Xác suất có điều kiện", [
            "Bài 1. Xác suất có điều kiện", "Bài 2. Công thức xác suất toàn phần và công thức Bayes"]),
    ]),
    _book("vat-li-10", "Vật lí 10", "PHYSICS", 10, [
        ("Chương 1. Mở đầu", [
            "Bài 1. Khái quát về môn Vật lí", "Bài 2. Vấn đề an toàn trong Vật lí",
            "Bài 3. Đơn vị và sai số trong Vật lí"]),
        ("Chương 2. Mô tả chuyển động", ["Bài 4. Chuyển động thẳng", "Bài 5. Chuyển động tổng hợp"]),
        ("Chương 3. Chuyển động biến đổi", [
            "Bài 6. Gia tốc – Chuyển động thẳng biến đổi đều", "Bài 7. Thực hành đo gia tốc rơi tự do",
            "Bài 8. Chuyển động ném"]),
        ("Chương 4. Ba định luật Newton. Một số lực trong thực tiễn", [
            "Bài 9. Định luật 1 Newton", "Bài 10. Định luật 2 Newton", "Bài 11. Định luật 3 Newton",
            "Bài 12. Một số lực trong thực tiễn", "Bài 13. Tổng hợp lực – Phân tích lực"]),
        ("Chương 5. Moment lực. Điều kiện cân bằng", ["Bài 14. Moment lực. Điều kiện cân bằng của vật"]),
        ("Chương 6. Năng lượng", [
            "Bài 15. Năng lượng và công", "Bài 16. Công suất – Hiệu suất",
            "Bài 17. Động năng và thế năng. Định luật bảo toàn cơ năng"]),
        ("Chương 7. Động lượng", [
            "Bài 18. Động lượng và định luật bảo toàn động lượng", "Bài 19. Các loại va chạm"]),
        ("Chương 8. Chuyển động tròn", ["Bài 20. Động học của chuyển động tròn",
                                         "Bài 21. Động lực học của chuyển động tròn. Lực hướng tâm"]),
        ("Chương 9. Biến dạng của vật rắn. Áp suất chất lỏng", [
            "Bài 22. Biến dạng của vật rắn. Đặc tính của lò xo", "Bài 23. Định luật Hooke",
            "Bài 24. Áp suất chất lỏng"]),
    ]),
    _book("vat-li-11", "Vật lí 11", "PHYSICS", 11, [
        ("Chương 1. Dao động", [
            "Bài 1. Mô tả dao động", "Bài 2. Phương trình dao động điều hoà",
            "Bài 3. Năng lượng trong dao động điều hoà", "Bài 4. Dao động tắt dần và hiện tượng cộng hưởng"]),
        ("Chương 2. Sóng", [
            "Bài 5. Sóng và sự truyền sóng", "Bài 6. Các đặc trưng vật lí của sóng", "Bài 7. Sóng điện từ",
            "Bài 8. Giao thoa sóng", "Bài 9. Sóng dừng"]),
        ("Chương 3. Điện trường", [
            "Bài 11. Định luật Coulomb về tương tác tĩnh điện", "Bài 12. Điện trường",
            "Bài 13. Điện thế và thế năng điện", "Bài 14. Tụ điện"]),
        ("Chương 4. Dòng điện không đổi", [
            "Bài 15. Dòng điện. Cường độ dòng điện", "Bài 16. Điện trở. Định luật Ohm", "Bài 17. Nguồn điện",
            "Bài 18. Năng lượng điện. Công suất điện"]),
    ]),
    _book("vat-li-12", "Vật lí 12", "PHYSICS", 12, [
        ("Chương 1. Vật lí nhiệt", [
            "Bài 1. Sự chuyển thể", "Bài 2. Nội năng. Định luật I của nhiệt động lực học",
            "Bài 3. Nhiệt độ. Thang nhiệt độ – nhiệt kế", "Bài 4. Nhiệt dung riêng",
            "Bài 5. Nhiệt nóng chảy riêng", "Bài 6. Nhiệt hoá hơi riêng"]),
        ("Chương 2. Khí lí tưởng", [
            "Bài 7. Mô hình động học phân tử chất khí", "Bài 8. Định luật Boyle", "Bài 9. Định luật Charles",
            "Bài 10. Phương trình trạng thái khí lí tưởng",
            "Bài 11. Áp suất khí theo mô hình động học phân tử. Quan hệ giữa động năng phân tử và nhiệt độ"]),
        ("Chương 3. Từ trường", [
            "Bài 12. Từ trường", "Bài 13. Lực từ tác dụng lên dây dẫn mang dòng điện. Cảm ứng từ",
            "Bài 14. Từ thông. Hiện tượng cảm ứng điện từ", "Bài 15. Đặc trưng của dòng điện xoay chiều"]),
        ("Chương 4. Vật lí hạt nhân", [
            "Bài 16. Cấu trúc hạt nhân", "Bài 17. Năng lượng liên kết hạt nhân", "Bài 18. Hiện tượng phóng xạ"]),
    ]),
    _book("hoa-hoc-10", "Hóa học 10", "CHEMISTRY", 10, [
        ("Chương 1. Cấu tạo nguyên tử", [
            "Bài 1. Nhập môn hoá học", "Bài 2. Thành phần của nguyên tử", "Bài 3. Nguyên tố hoá học",
            "Bài 4. Mô hình nguyên tử và orbital nguyên tử"]),
        ("Chương 2. Bảng tuần hoàn các nguyên tố hoá học", [
            "Bài 5. Cấu tạo của bảng tuần hoàn các nguyên tố hoá học",
            "Bài 6. Xu hướng biến đổi một số tính chất của nguyên tử các nguyên tố trong một chu kì và trong một nhóm",
            "Bài 7. Định luật tuần hoàn – Ý nghĩa của bảng tuần hoàn các nguyên tố hoá học"]),
        ("Chương 3. Liên kết hoá học", [
            "Bài 8. Quy tắc octet", "Bài 9. Liên kết ion", "Bài 10. Liên kết cộng hoá trị",
            "Bài 11. Liên kết hydrogen và tương tác van der Waals"]),
        ("Chương 4. Phản ứng oxi hoá – khử", ["Bài 12. Phản ứng oxi hoá – khử và ứng dụng trong cuộc sống"]),
        ("Chương 5. Năng lượng hoá học", [
            "Bài 13. Enthalpy tạo thành và biến thiên enthalpy của phản ứng hoá học",
            "Bài 14. Tính biến thiên enthalpy của phản ứng hoá học"]),
        ("Chương 6. Tốc độ phản ứng hoá học", [
            "Bài 15. Phương trình tốc độ phản ứng và hằng số tốc độ của phản ứng",
            "Bài 16. Các yếu tố ảnh hưởng đến tốc độ phản ứng hoá học"]),
        ("Chương 7. Nguyên tố nhóm VIIA – Halogen", [
            "Bài 17. Tính chất vật lí và hoá học các đơn chất nhóm VIIA",
            "Bài 18. Hydrogen halide và một số phản ứng của ion halide"]),
    ]),
    _book("hoa-hoc-11", "Hóa học 11", "CHEMISTRY", 11, [
        ("Chương 1. Cân bằng hoá học", [
            "Bài 1. Khái niệm về cân bằng hoá học", "Bài 2. Cân bằng trong dung dịch nước"]),
        ("Chương 2. Nitrogen và sulfur", [
            "Bài 3. Đơn chất nitrogen", "Bài 4. Ammonia và một số hợp chất ammonium",
            "Bài 5. Một số hợp chất với oxygen của nitrogen", "Bài 6. Sulfur và sulfur dioxide",
            "Bài 7. Sulfuric acid và muối sulfate"]),
        ("Chương 3. Đại cương hoá học hữu cơ", [
            "Bài 8. Hợp chất hữu cơ và hoá học hữu cơ", "Bài 9. Phương pháp tách và tinh chế hợp chất hữu cơ",
            "Bài 10. Công thức phân tử hợp chất hữu cơ", "Bài 11. Cấu tạo hoá học của hợp chất hữu cơ"]),
        ("Chương 4. Hydrocarbon", ["Bài 12. Alkane", "Bài 13. Hydrocarbon không no", "Bài 14. Arene (Hydrocarbon thơm)"]),
        ("Chương 5. Dẫn xuất halogen – Alcohol – Phenol", [
            "Bài 15. Dẫn xuất halogen", "Bài 16. Alcohol", "Bài 17. Phenol"]),
        ("Chương 6. Hợp chất carbonyl – Carboxylic acid", ["Bài 18. Hợp chất carbonyl", "Bài 19. Carboxylic acid"]),
    ]),
    _book("hoa-hoc-12", "Hóa học 12", "CHEMISTRY", 12, [
        ("Chương 1. Ester – Lipid", ["Bài 1. Ester – Lipid", "Bài 2. Xà phòng và chất giặt rửa"]),
        ("Chương 2. Carbohydrate", [
            "Bài 3. Giới thiệu về carbohydrate. Glucose và fructose", "Bài 4. Saccharose và maltose",
            "Bài 5. Tinh bột và cellulose"]),
        ("Chương 3. Hợp chất chứa nitrogen", ["Bài 6. Amine", "Bài 7. Amino acid và peptide", "Bài 8. Protein và enzyme"]),
        ("Chương 4. Polymer", [
            "Bài 9. Đại cương về polymer", "Bài 10. Chất dẻo và vật liệu composite",
            "Bài 11. Tơ – Cao su – Keo dán tổng hợp"]),
        ("Chương 5. Pin điện và điện phân", ["Bài 12. Thế điện cực và nguồn điện hoá học", "Bài 13. Điện phân"]),
        ("Chương 6. Đại cương về kim loại", [
            "Bài 14. Đặc điểm cấu tạo và liên kết kim loại. Tính chất kim loại", "Bài 15. Các phương pháp tách kim loại",
            "Bài 16. Hợp kim – Sự ăn mòn kim loại"]),
        ("Chương 7. Nguyên tố nhóm IA và nhóm IIA", ["Bài 17. Nguyên tố nhóm IA", "Bài 18. Nguyên tố nhóm IIA"]),
        ("Chương 8. Sơ lược về dãy kim loại chuyển tiếp thứ nhất và phức chất", [
            "Bài 19. Đại cương về kim loại chuyển tiếp dãy thứ nhất", "Bài 20. Sơ lược về phức chất"]),
    ]),
]  # fmt: skip

_CANH_DIEU: list[dict[str, Any]] = [
    _book("toan-10", "Toán 10", "MATH", 10, [
        ("Chương I. Mệnh đề toán học. Tập hợp", [
            "§1. Mệnh đề toán học", "§2. Tập hợp. Các phép toán trên tập hợp"]),
        ("Chương II. Bất phương trình và hệ bất phương trình bậc nhất hai ẩn", [
            "§1. Bất phương trình bậc nhất hai ẩn", "§2. Hệ bất phương trình bậc nhất hai ẩn"]),
        ("Chương III. Hàm số và đồ thị", [
            "§1. Hàm số và đồ thị", "§2. Hàm số bậc hai. Đồ thị hàm số bậc hai và ứng dụng",
            "§3. Dấu của tam thức bậc hai", "§4. Bất phương trình bậc hai một ẩn",
            "§5. Hai dạng phương trình quy về phương trình bậc hai"]),
        ("Chương IV. Hệ thức lượng trong tam giác. Vectơ", [
            "§1. Giá trị lượng giác của một góc từ 0° đến 180°. Định lí côsin và định lí sin trong tam giác",
            "§2. Giải tam giác. Tính diện tích tam giác", "§3. Khái niệm vectơ", "§4. Tổng và hiệu của hai vectơ",
            "§5. Tích của một số với một vectơ", "§6. Tích vô hướng của hai vectơ"]),
        ("Chương V. Đại số tổ hợp", [
            "§1. Quy tắc cộng. Quy tắc nhân. Sơ đồ hình cây", "§2. Hoán vị. Chỉnh hợp", "§3. Tổ hợp",
            "§4. Nhị thức Newton"]),
        ("Chương VI. Một số yếu tố thống kê và xác suất", [
            "§1. Số gần đúng. Sai số", "§2. Các số đặc trưng đo xu thế trung tâm cho mẫu số liệu không ghép nhóm",
            "§3. Các số đặc trưng đo mức độ phân tán cho mẫu số liệu không ghép nhóm",
            "§4. Xác suất của biến cố trong một số trò chơi đơn giản", "§5. Xác suất của biến cố"]),
        ("Chương VII. Phương pháp toạ độ trong mặt phẳng", [
            "§1. Toạ độ của vectơ", "§2. Biểu thức toạ độ của các phép toán vectơ", "§3. Phương trình đường thẳng",
            "§4. Vị trí tương đối và góc giữa hai đường thẳng. Khoảng cách từ một điểm đến một đường thẳng",
            "§5. Phương trình đường tròn", "§6. Ba đường conic"]),
    ]),
    _book("toan-11", "Toán 11", "MATH", 11, [
        ("Chương I. Hàm số lượng giác và phương trình lượng giác", [
            "§1. Góc lượng giác. Giá trị lượng giác của góc lượng giác", "§2. Các phép biến đổi lượng giác",
            "§3. Hàm số lượng giác và đồ thị", "§4. Phương trình lượng giác cơ bản"]),
        ("Chương II. Dãy số. Cấp số cộng và cấp số nhân", ["§1. Dãy số", "§2. Cấp số cộng", "§3. Cấp số nhân"]),
        ("Chương III. Giới hạn. Hàm số liên tục", [
            "§1. Giới hạn của dãy số", "§2. Giới hạn của hàm số", "§3. Hàm số liên tục"]),
        ("Chương IV. Quan hệ song song trong không gian", [
            "§1. Đường thẳng và mặt phẳng trong không gian", "§2. Hai đường thẳng song song trong không gian",
            "§3. Đường thẳng và mặt phẳng song song", "§4. Hai mặt phẳng song song", "§5. Hình lăng trụ và hình hộp",
            "§6. Phép chiếu song song. Hình biểu diễn của một hình không gian"]),
        ("Chương V. Một số yếu tố thống kê và xác suất", [
            "§1. Các số đặc trưng đo xu thế trung tâm cho mẫu số liệu ghép nhóm",
            "§2. Biến cố hợp và biến cố giao. Biến cố độc lập. Các quy tắc tính xác suất"]),
        ("Chương VI. Hàm số mũ và hàm số lôgarit", [
            "§1. Phép tính luỹ thừa với số mũ thực", "§2. Phép tính lôgarit", "§3. Hàm số mũ. Hàm số lôgarit",
            "§4. Phương trình, bất phương trình mũ và lôgarit"]),
        ("Chương VII. Đạo hàm", [
            "§1. Định nghĩa đạo hàm. Ý nghĩa hình học của đạo hàm", "§2. Các quy tắc tính đạo hàm",
            "§3. Đạo hàm cấp hai"]),
        ("Chương VIII. Quan hệ vuông góc trong không gian. Phép chiếu vuông góc", [
            "§1. Hai đường thẳng vuông góc", "§2. Đường thẳng vuông góc với mặt phẳng",
            "§3. Góc giữa đường thẳng và mặt phẳng. Góc nhị diện", "§4. Hai mặt phẳng vuông góc", "§5. Khoảng cách"]),
    ]),
    _book("toan-12", "Toán 12", "MATH", 12, [
        ("Chương I. Ứng dụng đạo hàm để khảo sát và vẽ đồ thị của hàm số", [
            "§1. Tính đơn điệu của hàm số", "§2. Giá trị lớn nhất và giá trị nhỏ nhất của hàm số",
            "§3. Đường tiệm cận của đồ thị hàm số", "§4. Khảo sát sự biến thiên và vẽ đồ thị của hàm số"]),
        ("Chương II. Toạ độ của vectơ trong không gian", [
            "§1. Vectơ và các phép toán vectơ trong không gian", "§2. Toạ độ của vectơ",
            "§3. Biểu thức toạ độ của các phép toán vectơ"]),
        ("Chương III. Các số đặc trưng đo mức độ phân tán cho mẫu số liệu ghép nhóm", [
            "§1. Khoảng biến thiên, khoảng tứ phân vị", "§2. Phương sai, độ lệch chuẩn"]),
        ("Chương IV. Nguyên hàm. Tích phân", [
            "§1. Nguyên hàm", "§2. Nguyên hàm của một số hàm số sơ cấp", "§3. Tích phân",
            "§4. Ứng dụng hình học của tích phân"]),
        ("Chương V. Phương trình mặt phẳng, đường thẳng, mặt cầu", [
            "§1. Phương trình mặt phẳng", "§2. Phương trình đường thẳng", "§3. Phương trình mặt cầu"]),
        ("Chương VI. Một số yếu tố xác suất", [
            "§1. Xác suất có điều kiện", "§2. Công thức xác suất toàn phần. Công thức Bayes"]),
    ]),
    _book("vat-li-10", "Vật lí 10", "PHYSICS", 10, [
        ("Chủ đề 1. Mô tả chuyển động", [
            "Bài 1. Tốc độ, độ dịch chuyển và vận tốc", "Bài 2. Đồ thị độ dịch chuyển theo thời gian",
            "Bài 3. Gia tốc và đồ thị vận tốc – thời gian", "Bài 4. Chuyển động thẳng biến đổi đều",
            "Bài 5. Chuyển động ném"]),
        ("Chủ đề 2. Lực và chuyển động", [
            "Bài 1. Tổng hợp và phân tích lực", "Bài 2. Định luật 1 Newton", "Bài 3. Định luật 2 Newton",
            "Bài 4. Khối lượng riêng. Áp suất chất lỏng", "Bài 5. Định luật 3 Newton",
            "Bài 6. Moment lực. Điều kiện cân bằng của vật"]),
        ("Chủ đề 3. Năng lượng", ["Bài 1. Năng lượng và công", "Bài 2. Bảo toàn và chuyển hoá năng lượng"]),
        ("Chủ đề 4. Động lượng", [
            "Bài 1. Động lượng và định luật bảo toàn động lượng", "Bài 2. Động lượng và năng lượng trong va chạm"]),
        ("Chủ đề 5. Chuyển động tròn và biến dạng", ["Bài 1. Chuyển động tròn", "Bài 2. Sự biến dạng"]),
    ]),
    _book("vat-li-11", "Vật lí 11", "PHYSICS", 11, [
        ("Chủ đề 1. Dao động", [
            "Bài 1. Dao động điều hoà", "Bài 2. Một số dao động điều hoà thường gặp",
            "Bài 3. Năng lượng trong dao động điều hoà",
            "Bài 4. Dao động tắt dần, dao động cưỡng bức và hiện tượng cộng hưởng"]),
        ("Chủ đề 2. Sóng", [
            "Bài 1. Mô tả sóng", "Bài 2. Sóng dọc và sóng ngang", "Bài 3. Giao thoa sóng kết hợp",
            "Bài 4. Sóng dừng", "Bài 5. Đo tốc độ truyền âm"]),
        ("Chủ đề 3. Điện trường", [
            "Bài 1. Lực tương tác giữa các điện tích", "Bài 2. Điện trường",
            "Bài 3. Điện thế, hiệu điện thế, tụ điện"]),
        ("Chủ đề 4. Dòng điện, mạch điện", [
            "Bài 1. Cường độ dòng điện", "Bài 2. Điện trở", "Bài 3. Nguồn điện, năng lượng điện và công suất điện"]),
    ]),
    _book("vat-li-12", "Vật lí 12", "PHYSICS", 12, [
        ("Chủ đề 1. Vật lí nhiệt", [
            "Bài 1. Sự chuyển thể", "Bài 2. Thang nhiệt độ", "Bài 3. Nội năng. Định luật 1 của nhiệt động lực học",
            "Bài 4. Nhiệt dung riêng, nhiệt nóng chảy riêng, nhiệt hoá hơi riêng"]),
        ("Chủ đề 2. Khí lí tưởng", [
            "Bài 1. Mô hình động học phân tử chất khí", "Bài 2. Định luật Boyle. Định luật Charles",
            "Bài 3. Phương trình trạng thái khí lí tưởng", "Bài 4. Áp suất và động năng phân tử chất khí"]),
        ("Chủ đề 3. Từ trường", [
            "Bài 1. Từ trường", "Bài 2. Lực từ tác dụng lên đoạn dây dẫn mang dòng điện. Cảm ứng từ",
            "Bài 3. Từ thông. Hiện tượng cảm ứng điện từ", "Bài 4. Dòng điện xoay chiều"]),
        ("Chủ đề 4. Vật lí hạt nhân và phóng xạ", [
            "Bài 1. Cấu trúc hạt nhân", "Bài 2. Năng lượng hạt nhân", "Bài 3. Phóng xạ"]),
    ]),
    _book("hoa-hoc-10", "Hóa học 10", "CHEMISTRY", 10, [
        ("Chủ đề 1. Cấu tạo nguyên tử", [
            "Bài 1. Nhập môn hoá học", "Bài 2. Thành phần của nguyên tử", "Bài 3. Nguyên tố hoá học",
            "Bài 4. Mô hình nguyên tử và orbital nguyên tử", "Bài 5. Lớp, phân lớp và cấu hình electron"]),
        ("Chủ đề 2. Bảng tuần hoàn các nguyên tố hoá học", [
            "Bài 6. Cấu tạo của bảng tuần hoàn các nguyên tố hoá học",
            "Bài 7. Xu hướng biến đổi một số tính chất của nguyên tử các nguyên tố trong một chu kì và nhóm",
            "Bài 8. Định luật tuần hoàn và ý nghĩa của bảng tuần hoàn các nguyên tố hoá học"]),
        ("Chủ đề 3. Liên kết hoá học", [
            "Bài 9. Quy tắc octet", "Bài 10. Liên kết ion", "Bài 11. Liên kết cộng hoá trị",
            "Bài 12. Liên kết hydrogen và tương tác van der Waals"]),
        ("Chủ đề 4. Phản ứng oxi hoá – khử", ["Bài 13. Phản ứng oxi hoá – khử"]),
        ("Chủ đề 5. Năng lượng hoá học", [
            "Bài 14. Phản ứng hoá học và enthalpy",
            "Bài 15. Ý nghĩa và cách tính biến thiên enthalpy phản ứng hoá học"]),
        ("Chủ đề 6. Tốc độ phản ứng hoá học", ["Bài 16. Tốc độ phản ứng hoá học"]),
        ("Chủ đề 7. Nguyên tố nhóm VIIA (Halogen)", [
            "Bài 17. Nguyên tố và đơn chất halogen", "Bài 18. Hydrogen halide và hydrohalic acid"]),
    ]),
    _book("hoa-hoc-11", "Hóa học 11", "CHEMISTRY", 11, [
        ("Chủ đề 1. Cân bằng hoá học", [
            "Bài 1. Mở đầu về cân bằng hoá học",
            "Bài 2. Sự điện li trong dung dịch nước. Thuyết Brønsted – Lowry về acid – base",
            "Bài 3. pH của dung dịch. Chuẩn độ acid – base"]),
        ("Chủ đề 2. Nitrogen và sulfur", [
            "Bài 4. Nitrogen", "Bài 5. Một số hợp chất quan trọng của nitrogen", "Bài 6. Sulfur và sulfur dioxide",
            "Bài 7. Sulfuric acid và muối sulfate"]),
        ("Chủ đề 3. Đại cương về hoá học hữu cơ", [
            "Bài 8. Hợp chất hữu cơ và hoá học hữu cơ", "Bài 9. Phương pháp tách biệt và tinh chế hợp chất hữu cơ",
            "Bài 10. Công thức phân tử hợp chất hữu cơ", "Bài 11. Cấu tạo hoá học của hợp chất hữu cơ"]),
        ("Chủ đề 4. Hydrocarbon", ["Bài 12. Alkane", "Bài 13. Hydrocarbon không no", "Bài 14. Hydrocarbon thơm"]),
        ("Chủ đề 5. Dẫn xuất halogen – Alcohol – Phenol", [
            "Bài 15. Dẫn xuất halogen", "Bài 16. Alcohol", "Bài 17. Phenol"]),
        ("Chủ đề 6. Hợp chất carbonyl – Carboxylic acid", ["Bài 18. Hợp chất carbonyl", "Bài 19. Carboxylic acid"]),
    ]),
    _book("hoa-hoc-12", "Hóa học 12", "CHEMISTRY", 12, [
        ("Chủ đề 1. Ester – Lipid", ["Bài 1. Ester – Lipid", "Bài 2. Xà phòng và chất giặt rửa tổng hợp"]),
        ("Chủ đề 2. Carbohydrate", [
            "Bài 3. Giới thiệu về carbohydrate. Glucose và fructose", "Bài 4. Saccharose và maltose",
            "Bài 5. Tinh bột và cellulose"]),
        ("Chủ đề 3. Hợp chất chứa nitrogen", ["Bài 6. Amine", "Bài 7. Amino acid và peptide", "Bài 8. Protein và enzyme"]),
        ("Chủ đề 4. Polymer", [
            "Bài 9. Đại cương về polymer", "Bài 10. Chất dẻo và vật liệu composite",
            "Bài 11. Tơ, cao su và keo dán tổng hợp"]),
        ("Chủ đề 5. Pin điện và điện phân", ["Bài 12. Thế điện cực và nguồn điện hoá học", "Bài 13. Điện phân"]),
        ("Chủ đề 6. Đại cương về kim loại", [
            "Bài 14. Đặc điểm cấu tạo và liên kết kim loại", "Bài 15. Tính chất vật lí và hoá học của kim loại",
            "Bài 16. Điều chế kim loại", "Bài 17. Hợp kim và sự ăn mòn kim loại"]),
        ("Chủ đề 7. Nguyên tố nhóm IA và nhóm IIA", ["Bài 18. Nguyên tố nhóm IA", "Bài 19. Nguyên tố nhóm IIA"]),
        ("Chủ đề 8. Sơ lược về kim loại chuyển tiếp dãy thứ nhất và phức chất", [
            "Bài 20. Kim loại chuyển tiếp dãy thứ nhất", "Bài 21. Phức chất"]),
    ]),
]  # fmt: skip


def get_other_book_catalog() -> dict[str, list[dict[str, Any]]]:
    """{series key: [book, ...]} for the series other than KNTT (DRAFT data, see the module docstring)."""
    return {"ctst": _CTST, "canh-dieu": _CANH_DIEU}
