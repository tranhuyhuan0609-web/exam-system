"""Standard SGK/KNTT `SKILL` (`Dạng`) sub-topics per Lesson for Math & Physics Grades 10-12.

Covers all 123 KNTT lessons across:
- Toán 10 (`k12.math.toan_10`, 25 lessons)
- Toán 11 (`k12.math.toan_11`, 30 lessons)
- Toán 12 (`k12.math.toan_12`, 18 lessons)
- Vật lí 10 (`k12.physics.vat_li_10`, 18 lessons)
- Vật lí 11 (`k12.physics.vat_li_11`, 17 lessons)
- Vật lí 12 (`k12.physics.vat_li_12`, 15 lessons)

Existing DB `d*` codes and titles are preserved verbatim so published questions stay anchored.
"""

from __future__ import annotations

DEFAULT_KNTT_DANGS: dict[str, tuple[tuple[str, str], ...]] = {
    # =========================================================================
    # TOÁN 10 (25 lessons)
    # =========================================================================
    "k12.math.toan_10.c1.b1": (
        ("d1", "Dạng 1: Nhận diện, xét tính đúng sai của mệnh đề, mệnh đề chứa biến"),
        ("d2", "Dạng 2: Phủ định của một mệnh đề"),
        ("d3", "Dạng 3: Mệnh đề kéo theo, mệnh đề đảo, mệnh đề tương đương"),
        ("d4", "Dạng 4: Mệnh đề với kí hiệu mọi, tồn tại"),
    ),
    "k12.math.toan_10.c1.b2": (
        ("d1", "Dạng 1: Tập hợp và các phần tử của tập hợp"),
        ("d2", "Dạng 2: Tập hợp con và hai tập hợp bằng nhau"),
        ("d3", "Dạng 3: Xác định giao và hợp của hai tập hợp"),
        ("d4", "Dạng 4: Xác định hiệu và phần bù của hai tập hợp"),
        ("d5", "Dạng 5: Dùng biểu đồ Ven và công thức tính số phần tử của tập hợp giải toán thực tế"),
    ),
    "k12.math.toan_10.c2.b3": (
        ("d1", "Dạng 1: Nhận diện và tìm nghiệm của bất phương trình bậc nhất hai ẩn"),
        ("d2", "Dạng 2: Biểu diễn miền nghiệm của bất phương trình bậc nhất hai ẩn"),
    ),
    "k12.math.toan_10.c2.b4": (
        ("d1", "Dạng 1: Biểu diễn miền nghiệm của hệ bất phương trình bậc nhất hai ẩn"),
        ("d2", "Dạng 2: Tìm giá trị lớn nhất, giá trị nhỏ nhất và các bài toán thực tế"),
        ("d3", "Dạng 3: Tìm giá trị lớn nhất, giá trị nhỏ nhất và các bài toán thực tế"),
    ),
    "k12.math.toan_10.c3.b5": (
        ("d1", "Dạng 1: Lí thuyết và tính các giá trị của biểu thức lượng giác"),
        ("d2", "Dạng 2: Cho một giá trị lượng giác, tính các giá trị còn lại"),
        ("d3", "Dạng 3: Rút gọn các biểu thức lượng giác"),
    ),
    "k12.math.toan_10.c3.b6": (
        ("d1", "Dạng 1: Lí thuyết và áp dụng định lí côsin trong tam giác"),
        ("d2", "Dạng 2: Áp dụng định lí sin trong tam giác"),
        ("d3", "Dạng 3: Tính diện tích và một số yêu tố khác của tam giác"),
        ("d4", "Dạng 4: Ứng dụng hệ thức lượng để giải bài toán thực tế"),
    ),
    "k12.math.toan_10.c3.b7": (
        ("d1", "Dạng 1: Tính diện tích tam giác và bán kính đường tròn nội, ngoại tiếp"),
        ("d2", "Dạng 2: Giải tam giác và ứng dụng thực tế đo đạc"),
    ),
    "k12.math.toan_10.c4.b8": (
        ("d1", "Dạng 1: Xác định vectơ, phương, hướng và độ dài của vectơ"),
        ("d2", "Dạng 2: Hai vectơ bằng nhau và điểm thoả mãn đẳng thức vectơ"),
        ("d3", "Dạng 3: Điểm thoả mãn đẳng thức vectơ"),
    ),
    "k12.math.toan_10.c4.b9": (
        ("d1", "Dạng 1: Tính tổng và hiệu của hai vectơ theo quy tắc ba điểm, hình bình hành"),
        ("d2", "Dạng 2: Chứng minh đẳng thức vectơ và bài toán tính độ dài tổng, hiệu"),
    ),
    "k12.math.toan_10.c4.b10": (
        ("d1", "Dạng 1: Tích của một số với một vectơ và biểu diễn vectơ"),
        ("d2", "Dạng 2: Chứng minh ba điểm thẳng hàng, trung điểm và trọng tâm"),
    ),
    "k12.math.toan_10.c4.b11": (
        ("d1", "Dạng 1: Xác định góc giữa hai vectơ và tính tích vô hướng"),
        ("d2", "Dạng 2: Chứng minh vuông góc và ứng dụng tích vô hướng"),
    ),
    "k12.math.toan_10.c5.b12a": (
        ("d1", "Dạng 1: Số gần đúng, sai số tuyệt đối và sai số tương đối"),
        ("d2", "Dạng 2: Quy tròn số gần đúng và xác định chữ số chắc"),
    ),
    "k12.math.toan_10.c5.b12": (
        ("d1", "Dạng 1: Xác định số trung bình và trung vị của mẫu số liệu không ghép nhóm"),
        ("d2", "Dạng 2: Xác định tứ phân vị và mốt của mẫu số liệu không ghép nhóm"),
    ),
    "k12.math.toan_10.c5.b13": (
        ("d1", "Dạng 1: Xác định khoảng biến thiên và khoảng tứ phân vị của mẫu số liệu"),
        ("d2", "Dạng 2: Xác định phương sai, độ lệch chuẩn và phát hiện giá trị bất thường"),
    ),
    "k12.math.toan_10.c6.b14": (
        ("d1", "Dạng 1: Tìm tập xác định và tính giá trị của hàm số"),
        ("d2", "Dạng 2: Xét sự đồng biến, nghịch biến và đọc đồ thị hàm số"),
    ),
    "k12.math.toan_10.c6.b15": (
        ("d1", "Dạng 1: Xác định đỉnh, trục đối xứng, đồ thị và bảng biến thiên hàm số bậc hai"),
        ("d2", "Dạng 2: Lập phương trình parabol và bài toán thực tế cực trị bậc hai"),
        ("d3", "Dạng 3: Đọc đồ thị và bảng biến thiên của hàm số bậc hai"),
        ("d4", "Dạng 4: Giá trị lớn nhất, nhỏ nhất và các bài toán liên quan đến hàm số bậc hai"),
    ),
    "k12.math.toan_10.c6.b16": (
        ("d1", "Dạng 1: Xét dấu tam thức bậc hai và giải bất phương trình bậc hai một ẩn"),
        ("d2", "Dạng 2: Giải phương trình quy về phương trình bậc hai (chứa căn) và tham số"),
    ),
    "k12.math.toan_10.c7.b17": (
        ("d1", "Dạng 1: Xác định toạ độ điểm và toạ độ của vectơ trên mặt phẳng Oxy"),
        ("d2", "Dạng 2: Biểu thức toạ độ của các phép toán vectơ và tích vô hướng"),
    ),
    "k12.math.toan_10.c7.b18": (
        ("d1", "Dạng 1: Xác định vectơ pháp tuyến, chỉ phương và các yếu tố đường thẳng"),
        ("d2", "Dạng 2: Lập phương trình tham số và phương trình tổng quát đường thẳng"),
    ),
    "k12.math.toan_10.c7.b19": (
        ("d1", "Dạng 1: Xét vị trí tương đối giữa hai đường thẳng"),
        ("d2", "Dạng 2: Tính góc giữa hai đường thẳng và khoảng cách từ điểm đến đường thẳng"),
    ),
    "k12.math.toan_10.c7.b20": (
        ("d1", "Dạng 1: Xác định tâm, bán kính và viết phương trình đường tròn"),
        ("d2", "Dạng 2: Phương trình tiếp tuyến của đường tròn và vị trí tương đối"),
        ("d3", "Dạng 3: Vị trí tương đối của đường tròn"),
    ),
    "k12.math.toan_10.c7.b21": (
        ("d1", "Dạng 1: Xác định các yếu tố và phương trình chính tắc của Elip"),
        ("d2", "Dạng 2: Xác định các yếu tố và phương trình của Hypebol, Parabol"),
        ("d3", "Dạng 3: Phương trình hypebol"),
    ),
    "k12.math.toan_10.c8.b22": (
        ("d1", "Dạng 1: Áp dụng quy tắc cộng để đếm số phương án"),
        ("d2", "Dạng 2: Áp dụng quy tắc nhân và sơ đồ hình cây"),
    ),
    "k12.math.toan_10.c8.b23": (
        ("d1", "Dạng 1: Bài toán đếm sử dụng hoán vị và chỉnh hợp"),
        ("d2", "Dạng 2: Bài toán đếm sử dụng tổ hợp và bài toán chọn đối tượng"),
    ),
    "k12.math.toan_10.c8.b24": (
        ("d1", "Dạng 1: Khai triển nhị thức Newton với số mũ n <= 5"),
        ("d2", "Dạng 2: Tìm hệ số, số hạng chứa x^k và tính tổng hệ số nhị thức"),
    ),
    "k12.math.toan_10.c8.b25": (
        ("d1", "Dạng 1: Xác định không gian mẫu, biến cố và tính xác suất cổ điển"),
        ("d2", "Dạng 2: Tính xác suất bằng biến cố đối và tổ hợp"),
    ),
    # =========================================================================
    # TOÁN 11 (30 lessons)
    # =========================================================================
    "k12.math.toan_11.c1.b1": (
        ("d1", "Dạng 1: Đơn vị đo góc"),
        ("d2", "Dạng 2: Giá trị lượng giác của góc lượng giác và hệ thức cơ bản"),
    ),
    "k12.math.toan_11.c1.b2": (
        ("d1", "Dạng 1: Áp dụng công thức cộng và tính giá trị lượng giác"),
        ("d2", "Dạng 2: Công thức nhân đôi, hạ bậc và biến đổi tổng – tích"),
        ("d3", "Dạng 3: Chứng minh đẳng thức, rút gọn biểu thức và ứng dụng thực tế"),
    ),
    "k12.math.toan_11.c1.b3": (
        ("d1", "Dạng 1: Tìm tập xác định và điều kiện của hàm số lượng giác"),
        ("d2", "Dạng 2: Xét tính tuần hoàn và tìm chu kì của hàm số lượng giác"),
        ("d3", "Dạng 3: Xét tính chẵn, lẻ của hàm số lượng giác"),
        ("d4", "Dạng 4: Xét sự biến thiên (tính đơn điệu) của hàm số lượng giác"),
        ("d5", "Dạng 5: Tìm tập giá trị, giá trị lớn nhất và nhỏ nhất của hàm số lượng giác"),
        ("d6", "Dạng 6: Nhận diện và đọc đồ thị của hàm số lượng giác"),
    ),
    "k12.math.toan_11.c1.b4": (
        ("d1", "Dạng 1: Phương trình tương đương và điều kiện xác định"),
        ("d2", "Dạng 2: Giải phương trình lượng giác cơ bản (sin, cos, tan, cot)"),
        ("d3", "Dạng 3: Giải phương trình lượng giác quy về cơ bản và chứa tham số"),
    ),
    "k12.math.toan_11.c2.b5": (
        ("d1", "Dạng 1: Xác định số hạng và công thức tổng quát của dãy số"),
        ("d2", "Dạng 2: Dãy số truy hồi, tính đơn điệu, bị chặn và giới hạn"),
    ),
    "k12.math.toan_11.c2.b6": (
        ("d1", "Dạng 1: Nhận diện cấp số cộng, tìm số hạng đầu và công sai d"),
        ("d2", "Dạng 2: Tính số hạng tổng quát và tổng n số hạng đầu của cấp số cộng"),
    ),
    "k12.math.toan_11.c2.b7": (
        ("d1", "Dạng 1: Nhận diện cấp số nhân, tìm số hạng đầu và công bội q"),
        ("d2", "Dạng 2: Tính số hạng tổng quát và tổng n số hạng đầu của cấp số nhân"),
    ),
    "k12.math.toan_11.c3.b8": (
        ("d1", "Dạng 1: Lập và đọc bảng phân bố tần số mẫu số liệu ghép nhóm"),
        ("d2", "Dạng 2: Xác định đại diện nhóm và tần số tích lũy mẫu ghép nhóm"),
    ),
    "k12.math.toan_11.c3.b9": (
        ("d1", "Dạng 1: Tính số trung bình cộng của mẫu số liệu ghép nhóm"),
        ("d2", "Dạng 2: Tính trung vị, tứ phân vị và mốt của mẫu số liệu ghép nhóm"),
    ),
    "k12.math.toan_11.c4.b10": (
        ("d1", "Dạng 1: Xác định giao tuyến của hai mặt phẳng"),
        ("d2", "Dạng 2: Tìm giao điểm đường thẳng với mặt phẳng và chứng minh đồng phẳng"),
    ),
    "k12.math.toan_11.c4.b11": (
        ("d1", "Dạng 1: Xác định vị trí tương đối của hai đường thẳng trong không gian"),
        ("d2", "Dạng 2: Chứng minh hai đường thẳng song song và xác định thiết diện"),
    ),
    "k12.math.toan_11.c4.b12": (
        ("d1", "Dạng 1: Chứng minh đường thẳng song song với mặt phẳng"),
        ("d2", "Dạng 2: Tìm giao tuyến và thiết diện song song với đường thẳng"),
    ),
    "k12.math.toan_11.c4.b13": (
        ("d1", "Dạng 1: Chứng minh hai mặt phẳng song song và định lí Thales không gian"),
        ("d2", "Dạng 2: Phép chiếu song song và thiết diện song song mặt phẳng"),
    ),
    "k12.math.toan_11.c5.b14": (
        ("d1", "Dạng 1: Tính giới hạn hữu hạn của dãy số (phân thức, căn thức)"),
        ("d2", "Dạng 2: Giới hạn vô cực và tổng cấp số nhân lùi vô hạn"),
    ),
    "k12.math.toan_11.c5.b15": (
        ("d1", "Dạng 1: Tính giới hạn hàm số tại một điểm và khử dạng vô định 0/0"),
        ("d2", "Dạng 2: Giới hạn một bên và giới hạn hàm số tại vô cực"),
    ),
    "k12.math.toan_11.c5.b16": (
        ("d1", "Dạng 1: Xét tính liên tục của hàm số tại một điểm và trên một khoảng"),
        ("d2", "Dạng 2: Tìm tham số m để hàm số liên tục và chứng minh tồn tại nghiệm"),
    ),
    "k12.math.toan_11.c6.b17": (
        ("d1", "Dạng 1: Tính giá trị và rút gọn biểu thức lũy thừa, căn thức"),
        ("d2", "Dạng 2: So sánh các lũy thừa và điều kiện tồn tại"),
    ),
    "k12.math.toan_11.c6.b18": (
        ("d1", "Dạng 1: Tính giá trị biểu thức lôgarit và điều kiện xác định"),
        ("d2", "Dạng 2: Biến đổi, rút gọn và biểu diễn lôgarit theo tham số"),
    ),
    "k12.math.toan_11.c6.b19": (
        ("d1", "Dạng 1: Tính chất và đồ thị của hàm số mũ, hàm số lôgarit"),
    ),
    "k12.math.toan_11.c6.b20": (
        ("d1", "Dạng 1: Giải phương trình mũ và lôgarit"),
        ("d2", "Dạng 2: Giải bất phương trình mũ và lôgarit"),
    ),
    "k12.math.toan_11.c7.b21": (
        ("d1", "Dạng 1: Tính đạo hàm bằng định nghĩa"),
        ("d2", "Dạng 2: Phương trình tiếp tuyến và ý nghĩa của đạo hàm"),
    ),
    "k12.math.toan_11.c7.b22": (
        ("d1", "Dạng 1: Tính đạo hàm của hàm đa thức, phân thức và căn thức"),
        ("d2", "Dạng 2: Tính đạo hàm hàm lượng giác, hàm mũ, lôgarit và hàm hợp"),
        ("d3", "Dạng 3: Giải phương trình, bất phương trình đạo hàm và tiếp tuyến"),
    ),
    "k12.math.toan_11.c7.b23": (
        ("d1", "Dạng 1: Tính đạo hàm cấp hai của hàm số sơ cấp"),
        ("d2", "Dạng 2: Ứng dụng đạo hàm cấp hai tính gia tốc và chứng minh đẳng thức"),
    ),
    "k12.math.toan_11.c8.b24": (
        ("d1", "Dạng 1: Tính góc giữa hai đường thẳng trong không gian"),
        ("d2", "Dạng 2: Chứng minh hai đường thẳng vuông góc bằng vectơ hoặc hình học"),
    ),
    "k12.math.toan_11.c8.b25": (
        ("d1", "Dạng 1: Chứng minh đường thẳng vuông góc với mặt phẳng"),
        ("d2", "Dạng 2: Tính góc giữa đường thẳng và mặt phẳng, phép chiếu vuông góc"),
    ),
    "k12.math.toan_11.c8.b26": (
        ("d1", "Dạng 1: Chứng minh hai mặt phẳng vuông góc và xác định góc nhị diện"),
        ("d2", "Dạng 2: Tính góc giữa hai mặt phẳng trong lăng trụ và hình chóp"),
    ),
    "k12.math.toan_11.c8.b27": (
        ("d1", "Dạng 1: Tính khoảng cách từ một điểm đến một mặt phẳng"),
        ("d2", "Dạng 2: Tính khoảng cách giữa đường thẳng song song và giữa hai đường thẳng chéo nhau"),
    ),
    "k12.math.toan_11.c8.b28": (
        ("d1", "Dạng 1: Tính thể tích khối lăng trụ đứng và lăng trụ xiên"),
        ("d2", "Dạng 2: Tính thể tích khối chóp và khối chóp cụt đều"),
    ),
    "k12.math.toan_11.c9.b29": (
        ("d1", "Dạng 1: Xác định biến cố giao và xét tính độc lập của hai biến cố"),
        ("d2", "Dạng 2: Áp dụng quy tắc nhân xác suất cho hai biến cố độc lập"),
    ),
    "k12.math.toan_11.c9.b30": (
        ("d1", "Dạng 1: Xác định biến cố hợp và hai biến cố xung khắc"),
        ("d2", "Dạng 2: Áp dụng quy tắc cộng xác suất cho hai biến cố bất kì"),
    ),
    # =========================================================================
    # TOÁN 12 (18 lessons)
    # =========================================================================
    "k12.math.toan_12.c1.b1": (
        ("d1", "Dạng 1: Xét tính đơn điệu qua bảng biến thiên, bảng xét dấu đạo hàm và đồ thị"),
        ("d2", "Dạng 2: Tìm khoảng đồng biến, nghịch biến của hàm số cho bởi công thức"),
        ("d3", "Dạng 3: Tìm tham số m để hàm số đơn điệu (bậc 3, phân thức, hàm hợp)"),
    ),
    "k12.math.toan_12.c1.b2": (
        ("d1", "Dạng 1: Tìm cực trị qua bảng biến thiên và đồ thị"),
        ("d2", "Dạng 2: Cực trị hàm hợp và hàm chứa dấu giá trị tuyệt đối"),
        ("d3", "Dạng 3: Tìm tham số m liên quan đến cực trị của hàm số"),
        ("d4", "Dạng 4: Tìm cực trị của hàm số cho bởi biểu thức"),
        ("d5", "Dạng 5: Cực trị của hàm số bậc ba"),
        ("d6", "Dạng 6: Cực trị của hàm số trùng phương"),
    ),
    "k12.math.toan_12.c1.b3": (
        ("d1", "Dạng 1: Tìm GTLN, GTNN của hàm số trên một đoạn hoặc qua đồ thị, BBT"),
        ("d2", "Dạng 2: Tìm GTLN, GTNN chứa tham số m và bài toán tối ưu thực tế"),
        ("d3", "Dạng 3: Bài toán tối ưu, thực tế liên quan đến max min"),
    ),
    "k12.math.toan_12.c1.b4": (
        ("d1", "Dạng 1: Tìm tiệm cận đứng và tiệm cận ngang của đồ thị hàm số"),
        ("d2", "Dạng 2: Tìm tiệm cận xiên và bài toán tiệm cận chứa tham số"),
        ("d3", "Dạng 3: Bài toán về đường tiệm cận của ĐTHS có chứa tham số"),
    ),
    "k12.math.toan_12.c1.b5": (
        ("d1", "Dạng 1: Khảo sát và nhận diện đồ thị hàm số bậc ba, phân thức hữu tỉ"),
        ("d2", "Dạng 2: Tương giao đồ thị và ứng dụng khảo sát hàm số giải toán thực tiễn"),
        ("d3", "Dạng 3: Khảo sát và vẽ đồ thị hàm số phân thức hữu tỉ bậc hai trên bậc nhất"),
    ),
    "k12.math.toan_12.c2.b6": (
        ("d1", "Dạng 1: Tổng, hiệu, tích một số với vectơ trong không gian"),
        ("d2", "Dạng 2: Góc giữa hai vectơ và tích vô hướng trong không gian"),
    ),
    "k12.math.toan_12.c2.b7": (
        ("d1", "Dạng 1: Xác định toạ độ điểm và toạ độ vectơ trong hệ trục Oxyz"),
        ("d2", "Dạng 2: Toạ độ hoá hình học không gian và bài toán hình chiếu"),
    ),
    "k12.math.toan_12.c2.b8": (
        ("d1", "Dạng 1: Toạ độ của tổng, hiệu, độ dài vectơ và trung điểm, trọng tâm"),
        ("d2", "Dạng 2: Tích vô hướng trong Oxyz tính góc, độ dài và kiểm tra vuông góc"),
    ),
    "k12.math.toan_12.c3.b9": (
        ("d1", "Dạng 1: Tính khoảng biến thiên của mẫu số liệu ghép nhóm"),
        ("d2", "Dạng 2: Tính tứ phân vị và khoảng tứ phân vị của mẫu số liệu ghép nhóm"),
    ),
    "k12.math.toan_12.c3.b10": (
        ("d1", "Dạng 1: Tính phương sai của mẫu số liệu ghép nhóm"),
        ("d2", "Dạng 2: Tính độ lệch chuẩn và so sánh mức độ phân tán của mẫu số liệu"),
    ),
    "k12.math.toan_12.c4.b11": (
        ("d1", "Dạng 1: Tìm nguyên hàm cơ bản của hàm đa thức, luỹ thừa, lượng giác, mũ"),
        ("d2", "Dạng 2: Tìm nguyên hàm thoả mãn điều kiện đầu F(x0) = C và ứng dụng"),
        ("d3", "Dạng 3: Nguyên hàm của hàm số mũ"),
        ("d4", "Dạng 4: Ứng dụng nguyên hàm giải bài toán thực tế"),
    ),
    "k12.math.toan_12.c4.b12": (
        ("d1", "Dạng 1: Tính tích phân cơ bản bằng định nghĩa và tính chất tuyến tính"),
        ("d2", "Dạng 2: Tích phân hàm chứa dấu giá trị tuyệt đối và hàm cho bởi nhiều công thức"),
        ("d3", "Dạng 3: Tích phân của hàm số cho bởi nhiều công thức"),
    ),
    "k12.math.toan_12.c4.b13": (
        ("d1", "Dạng 1: Ứng dụng tích phân tính diện tích hình phẳng"),
        ("d2", "Dạng 2: Ứng dụng tích phân tính thể tích vật thể và khối tròn xoay"),
        ("d4", "Dạng 4: Ứng dụng tích phân giải bài toán thực tế"),
    ),
    "k12.math.toan_12.c5.b14": (
        ("d1", "Dạng 1: Xác định vectơ pháp tuyến và viết phương trình mặt phẳng"),
        ("d2", "Dạng 2: Khoảng cách từ điểm đến mặt phẳng và vị trí tương đối hai mặt phẳng"),
    ),
    "k12.math.toan_12.c5.b15": (
        ("d1", "Dạng 1: Xác định vectơ chỉ phương và viết phương trình đường thẳng Oxyz"),
        ("d2", "Dạng 2: Vị trí tương đối và góc giữa đường thẳng, mặt phẳng trong Oxyz"),
        ("d3", "Dạng 3: Góc và khoảng cách trong không gian"),
    ),
    "k12.math.toan_12.c5.b16": (
        ("d1", "Dạng 1: Xác định tâm, bán kính và viết phương trình mặt cầu"),
        ("d2", "Dạng 2: Vị trí tương đối của mặt cầu với mặt phẳng, đường thẳng"),
        ("d3", "Dạng 3: Vị trí tương đối liên quan đến mặt cầu và ứng dụng thực tế"),
    ),
    "k12.math.toan_12.c6.b17": (
        ("d1", "Dạng 1: Tính xác suất có điều kiện bằng công thức định nghĩa"),
        ("d2", "Dạng 2: Áp dụng sơ đồ hình cây và quy tắc nhân cho xác suất có điều kiện"),
    ),
    "k12.math.toan_12.c6.b18": (
        ("d1", "Dạng 1: Bài toán áp dụng công thức xác suất toàn phần"),
        ("d2", "Dạng 2: Bài toán suy luận ngược theo công thức Bayes"),
    ),
    # =========================================================================
    # VẬT LÍ 10 (18 lessons)
    # =========================================================================
    "k12.physics.vat_li_10.c1.b1": (
        ("d1", "Dạng 1: Đối tượng, mục tiêu nghiên cứu và các lĩnh vực Vật lí"),
        ("d2", "Dạng 2: Phương pháp thực nghiệm, mô hình và vai trò của Vật lí"),
    ),
    "k12.physics.vat_li_10.c1.b2": (
        ("d1", "Dạng 1: Quy tắc an toàn trong phòng thí nghiệm và kí hiệu cảnh báo"),
        ("d2", "Dạng 2: Phép đo trực tiếp, phép đo gián tiếp và tính sai số"),
    ),
    "k12.physics.vat_li_10.c2.b3": (
        ("d1", "Dạng 1: Phân biệt quãng đường và độ dịch chuyển; tốc độ và vận tốc"),
        ("d2", "Dạng 2: Đọc đồ thị độ dịch chuyển – thời gian và tổng hợp vận tốc"),
    ),
    "k12.physics.vat_li_10.c2.b4": (
        ("d1", "Dạng 1: Gia tốc, tính chất chuyển động thẳng biến đổi đều và đồ thị v – t"),
        ("d2", "Dạng 2: Các công thức v, d, hệ thức độc lập thời gian v^2 - v0^2 = 2ad"),
    ),
    "k12.physics.vat_li_10.c2.b5": (
        ("d1", "Dạng 1: Đặc điểm và phương trình sự rơi tự do"),
        ("d2", "Dạng 2: Tính thời gian rơi, vận tốc chạm đất và thực hành đo gia tốc rơi tự do"),
    ),
    "k12.physics.vat_li_10.c2.b6": (
        ("d1", "Dạng 1: Chuyển động ném ngang (tầm xa, thời gian chạm đất, quỹ đạo)"),
        ("d2", "Dạng 2: Chuyển động ném xiên (độ cao cực đại, tầm bay xa)"),
    ),
    "k12.physics.vat_li_10.c3.b7": (
        ("d1", "Dạng 1: Tổng hợp và phân tích các lực đồng quy"),
        ("d2", "Dạng 2: Quy tắc mômen lực và điều kiện cân bằng vật rắn có trục quay"),
    ),
    "k12.physics.vat_li_10.c3.b8": (
        ("d1", "Dạng 1: Định luật I, III Newton và khái niệm quán tính, cặp lực trực đối"),
        ("d2", "Dạng 2: Áp dụng định luật II Newton (F = ma) tính gia tốc và lực"),
    ),
    "k12.physics.vat_li_10.c3.b9": (
        ("d1", "Dạng 1: Trọng lực, lực căng dây và lực ma sát (nghỉ, trượt)"),
        ("d2", "Dạng 2: Lực cản và lực đẩy Archimedes trong chất lưu"),
    ),
    "k12.physics.vat_li_10.c4.b10": (
        ("d1", "Dạng 1: Tính công cơ học A = F.s.cos(alpha) và xét dấu của công"),
        ("d2", "Dạng 2: Tính công suất trung bình và công suất tức thời P = A/t = F.v"),
    ),
    "k12.physics.vat_li_10.c4.b11": (
        ("d1", "Dạng 1: Động năng, định lí động năng và thế năng trọng trường"),
        ("d2", "Dạng 2: Cơ năng và sự chuyển hoá giữa động năng và thế năng"),
    ),
    "k12.physics.vat_li_10.c4.b12": (
        ("d1", "Dạng 1: Áp dụng định luật bảo toàn cơ năng trong trọng trường"),
        ("d2", "Dạng 2: Tính hiệu suất truyền năng lượng và hao phí cơ năng"),
    ),
    "k12.physics.vat_li_10.c5.b13": (
        ("d1", "Dạng 1: Định nghĩa, biểu thức động lượng p = m.v của một vật và hệ vật"),
        ("d2", "Dạng 2: Xung lượng của lực F.dt và độ biến thiên động lượng"),
    ),
    "k12.physics.vat_li_10.c5.b14": (
        ("d1", "Dạng 1: Định luật bảo toàn động lượng (chuyển động phản lực, đạn nổ)"),
        ("d2", "Dạng 2: Bài toán va chạm mềm và va chạm đàn hồi"),
    ),
    "k12.physics.vat_li_10.c6.b15": (
        ("d1", "Dạng 1: Chuyển động tròn đều, đơn vị rad và mối liên hệ s = R.theta"),
        ("d2", "Dạng 2: Tính tốc độ góc, tốc độ dài, chu kì và tần số chuyển động tròn"),
    ),
    "k12.physics.vat_li_10.c6.b16": (
        ("d1", "Dạng 1: Xác định gia tốc hướng tâm a_ht = v^2/R = omega^2.R"),
        ("d2", "Dạng 2: Xác định lực hướng tâm trong các bài toán thực tế (xe qua cầu, đường vòng)"),
    ),
    "k12.physics.vat_li_10.c7.b17": (
        ("d1", "Dạng 1: Lực đàn hồi của lò xo và định luật Hooke"),
        ("d2", "Dạng 2: Đồ thị lực đàn hồi – độ biến dạng và bài toán lò xo treo"),
    ),
    "k12.physics.vat_li_10.c7.b18": (
        ("d1", "Dạng 1: Tính khối lượng riêng rho = m/V và áp suất p = F/S"),
        ("d2", "Dạng 2: Áp suất chất lỏng p = p0 + rho.g.h và sự chênh lệch áp suất"),
    ),
    # =========================================================================
    # VẬT LÍ 11 (17 lessons)
    # =========================================================================
    "k12.physics.vat_li_11.c1.b1": (
        ("d1", "Dạng 1: Khái niệm dao động cơ, dao động tuần hoàn và dao động điều hòa"),
        ("d2", "Dạng 2: Phương trình li độ, biên độ, chu kì, tần số và pha dao động"),
    ),
    "k12.physics.vat_li_11.c1.b2": (
        ("d1", "Dạng 1: Xác định các đại lượng đặc trưng của dao động điều hòa"),
        ("d2", "Dạng 2: Xác định độ lệch pha giữa hai dao động cùng chu kì"),
    ),
    "k12.physics.vat_li_11.c1.b3": (
        ("d1", "Dạng 1: Vận tốc, gia tốc và tính chất biến thiên điều hòa"),
        ("d2", "Dạng 2: Tính toán vận tốc, gia tốc cực đại và hệ thức độc lập thời gian"),
        ("d3", "Dạng 3: Xác định các đại lượng dựa vào đồ thị x – v – a"),
    ),
    "k12.physics.vat_li_11.c1.b4": (
        ("d1", "Dạng 1: Lí thuyết sự biến thiên động năng, thế năng và cơ năng"),
        ("d2", "Dạng 2: Tính toán động năng, thế năng và cơ năng trong dao động điều hòa"),
    ),
    "k12.physics.vat_li_11.c1.b5": (
        ("d1", "Dạng 1: Đặc điểm và ứng dụng của dao động tắt dần, dao động duy trì"),
        ("d2", "Dạng 2: Dao động cưỡng bức và hiện tượng cộng hưởng cơ"),
    ),
    "k12.physics.vat_li_11.c2.b6": (
        ("d1", "Dạng 1: Khái niệm sóng cơ, sóng ngang, sóng dọc và các đại lượng đặc trưng"),
        ("d2", "Dạng 2: Bước sóng, tốc độ truyền sóng và phương trình truyền sóng"),
    ),
    "k12.physics.vat_li_11.c2.b7": (
        ("d1", "Dạng 1: Bản chất, tính chất truyền và công thức lambda = c/f của sóng điện từ"),
        ("d2", "Dạng 2: Phân loại các bức xạ trong thang sóng điện từ (từ sóng vô tuyến đến tia gamma)"),
    ),
    "k12.physics.vat_li_11.c2.b8": (
        ("d1", "Dạng 1: Điều kiện giao thoa, vị trí cực đại, cực tiểu giao thoa sóng cơ"),
        ("d2", "Dạng 2: Thí nghiệm Young về giao thoa ánh sáng (khoảng vân, vị trí vân sáng, tối)"),
    ),
    "k12.physics.vat_li_11.c2.b9": (
        ("d1", "Dạng 1: Đặc điểm nút sóng, bụng sóng và sóng dừng trên sợi dây"),
        ("d2", "Dạng 2: Điều kiện có sóng dừng với hai đầu cố định và một đầu tự do"),
    ),
    "k12.physics.vat_li_11.c3.b10": (
        ("d1", "Dạng 1: Tương tác giữa hai điện tích điểm và định luật Coulomb"),
        ("d2", "Dạng 2: Nguyên lí chồng chất lực điện và cân bằng điện tích điểm"),
    ),
    "k12.physics.vat_li_11.c3.b11": (
        ("d1", "Dạng 1: Khái niệm điện trường, đường sức điện và cường độ điện trường E"),
        ("d2", "Dạng 2: Tổng hợp cường độ điện trường và điện trường đều giữa hai bản phẳng"),
    ),
    "k12.physics.vat_li_11.c3.b12": (
        ("d1", "Dạng 1: Công của lực điện A = qEd và thế năng của điện tích trong điện trường"),
        ("d2", "Dạng 2: Điện thế V, hiệu điện thế U và liên hệ E = U/d"),
    ),
    "k12.physics.vat_li_11.c3.b13": (
        ("d1", "Dạng 1: Khái niệm tụ điện, điện dung C = Q/U và ghép tụ điện"),
        ("d2", "Dạng 2: Tính năng lượng điện trường của tụ điện W = 1/2 CU^2"),
    ),
    "k12.physics.vat_li_11.c4.b14": (
        ("d1", "Dạng 1: Cường độ dòng điện I = q/t và dòng điện không đổi"),
        ("d2", "Dạng 2: Vận tốc trôi của hạt tải điện I = S.n.v.e"),
    ),
    "k12.physics.vat_li_11.c4.b15": (
        ("d1", "Dạng 1: Định luật Ohm cho đoạn mạch, điện trở và đường đặc trưng V – A"),
        ("d2", "Dạng 2: Sự phụ thuộc điện trở vào nhiệt độ, điện trở nhiệt và quang điện trở"),
    ),
    "k12.physics.vat_li_11.c4.b16": (
        ("d1", "Dạng 1: Suất điện động E, điện trở trong r và định luật Ohm toàn mạch"),
        ("d2", "Dạng 2: Công suất điện P = UI, điện năng tiêu thụ và định luật Joule – Lenz"),
    ),
    "k12.physics.vat_li_11.c4.b17": (
        ("d1", "Dạng 1: Sơ đồ mạch điện, phương pháp và dụng cụ đo suất điện động E và r"),
        ("d2", "Dạng 2: Xử lí số liệu thực hành vẽ đồ thị U theo I xác định E và r"),
    ),
    # =========================================================================
    # VẬT LÍ 12 (15 lessons)
    # =========================================================================
    "k12.physics.vat_li_12.c1.b1": (
        ("d1", "Dạng 1: Mô hình động học phân tử và cấu trúc chất rắn, lỏng, khí"),
        ("d2", "Dạng 2: Sự chuyển thể (nóng chảy, đông đặc, bay hơi, sôi) và đồ thị nhiệt độ"),
    ),
    "k12.physics.vat_li_12.c1.b2": (
        ("d1", "Dạng 1: Nội năng và định luật I nhiệt động lực học"),
        ("d2", "Dạng 2: Bài toán tính công, nhiệt lượng và độ biến thiên nội năng"),
    ),
    "k12.physics.vat_li_12.c1.b3": (
        ("d1", "Dạng 1: Chiều truyền nhiệt lượng, cân bằng nhiệt và nhiệt kế"),
        ("d2", "Dạng 2: Quy đổi thang nhiệt độ Celsius và thang nhiệt độ tuyệt đối Kelvin"),
    ),
    "k12.physics.vat_li_12.c1.b4": (
        ("d1", "Dạng 1: Tính nhiệt lượng thu vào/toả ra Q = m.c.deltaT và phương trình cân bằng nhiệt"),
        ("d2", "Dạng 2: Bài toán nhiệt nóng chảy riêng lambda và nhiệt hoá hơi riêng L"),
    ),
    "k12.physics.vat_li_12.c2.b5": (
        ("d1", "Dạng 1: Thuyết động học phân tử chất khí và tính chất của khí lí tưởng"),
        ("d2", "Dạng 2: Chuyển động nhiệt, áp suất chất khí và quá trình biến đổi đẳng nhiệt/đẳng tích"),
    ),
    "k12.physics.vat_li_12.c2.b6": (
        ("d1", "Dạng 1: Quá trình đẳng nhiệt (Boyle), đẳng áp (Charles) và đồ thị trạng thái"),
        ("d2", "Dạng 2: Phương trình trạng thái khí lí tưởng pV/T = const và pV = nRT"),
    ),
    "k12.physics.vat_li_12.c2.b7": (
        ("d1", "Dạng 1: Áp suất khí theo mô hình động học phân tử p = (1/3)mu.m.v^2"),
        ("d2", "Dạng 2: Động năng tịnh tiến trung bình của phân tử khí và hằng số Boltzmann"),
    ),
    "k12.physics.vat_li_12.c3.b8": (
        ("d1", "Dạng 1: Tương tác từ, từ phổ và tính chất đường sức từ"),
        ("d2", "Dạng 2: Chiều đường sức từ của dòng điện thẳng, tròn và ống dây (quy tắc nắm tay phải)"),
    ),
    "k12.physics.vat_li_12.c3.b9": (
        ("d1", "Dạng 1: Xác định phương, chiều (quy tắc bàn tay trái) và độ lớn lực từ F = BIl.sin(alpha)"),
        ("d2", "Dạng 2: Cảm ứng từ B, cân bằng đoạn dây mang dòng điện và khung dây trong từ trường"),
    ),
    "k12.physics.vat_li_12.c3.b10": (
        ("d1", "Dạng 1: Tính từ thông Phi = BS.cos(alpha) và quy tắc xác định chiều dòng điện cảm ứng (Lenz)"),
        ("d2", "Dạng 2: Tính suất điện động cảm ứng theo định luật Faraday |e| = |dPhi/dt|"),
    ),
    "k12.physics.vat_li_12.c3.b11": (
        ("d1", "Dạng 1: Đại lượng đặc trưng dòng điện xoay chiều (tần số, giá trị cực đại, hiệu dụng)"),
        ("d2", "Dạng 2: Nguyên tắc tạo dòng xoay chiều, máy phát điện, máy biến áp và sóng điện từ"),
    ),
    "k12.physics.vat_li_12.c4.b12": (
        ("d1", "Dạng 1: Thành phần cấu tạo hạt nhân (proton, neutron, nucleon) và kí hiệu hạt nhân"),
        ("d2", "Dạng 2: Đồng vị, đơn vị khối lượng nguyên tử (u) và kích thước hạt nhân"),
    ),
    "k12.physics.vat_li_12.c4.b13": (
        ("d1", "Dạng 1: Bản chất, đặc điểm và phương trình phân rã tia alpha, beta+, beta-, gamma"),
        ("d2", "Dạng 2: Định luật phóng xạ N(t) = N0.2^(-t/T), độ phóng xạ H(t) và xác định tuổi mẫu vật"),
    ),
    "k12.physics.vat_li_12.c4.b14": (
        ("d1", "Dạng 1: Các định luật bảo toàn và năng lượng toả/thu của phản ứng hạt nhân"),
        ("d2", "Dạng 2: Đặc điểm và bài toán năng lượng phản ứng phân hạch, nhiệt hạch"),
    ),
    "k12.physics.vat_li_12.c4.b15": (
        ("d1", "Dạng 1: Quy tắc an toàn phóng xạ và che chắn tia phóng xạ"),
        ("d2", "Dạng 2: Ứng dụng đồng vị phóng xạ và công nghệ hạt nhân trong y tế, công nghiệp"),
    ),
}
