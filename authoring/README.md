# Soạn nội dung bằng Antigravity (2 tài khoản Gemini Pro)

| Tài khoản | Việc | Đầu ra | Hướng dẫn cho agent |
|---|---|---|---|
| **Pro #1: Câu hỏi** | Soạn câu hỏi theo dạng, bù vào chỗ kho còn thiếu | `questions/out/*.jsonl` | `questions/AGENTS.md` |
| **Pro #2: Tài liệu** | ① Dựng **dạng** cho bài chưa có (ưu tiên) ② Viết bài giảng, tài liệu | `skills/out/*.json`, `lessons/out/*.md` | `lessons/AGENTS.md` |

Cả hai agent dùng **kho Drive làm tư liệu tham khảo** để học cách ra đề, các dạng bài và độ khó, rồi **tự viết nội dung mới, đa dạng và hay**.

Lệnh tạo tập tham khảo cho một bài:
```
python scripts/authoring_import.py reference --node <mã bài>
```
Lệnh này ghi ra `reference/<mã>.md`, gồm:
- bảng độ phủ (dạng nào thiếu câu loại nào, mức độ nào);
- câu mẫu kèm đáp án;
- link file và thư mục Drive;
- các bài giảng đã có.

Thư mục `reference/` chứa nội dung bên thứ ba nên **không đưa lên git**.

Mã bài/dạng nằm trong `catalog/<môn>_<lớp>.md`. Sau khi nạp dạng mới, tạo lại catalog bằng:
`python scripts/authoring_import.py catalog --subject hoa_hoc_12`

## Thứ tự nên làm
1. **Pro #2** dựng dạng cho môn và lớp cần làm (Hóa, Sinh, Sử, Địa, GDKT-PL, Tin, Anh, Văn chưa có dạng).
2. **Bạn** kiểm tra và nạp dạng (`skills --apply`), rồi tạo lại catalog.
3. **Pro #1** soạn câu theo dạng. **Pro #2** viết bài giảng theo bài và dạng.
4. **Bạn** đọc thử khoảng 10–20 câu đầu, chỉnh hướng dẫn nếu chưa đạt, rồi mới giao số lượng lớn.

## Thiết lập mỗi tài khoản (một lần)
1. Mở Antigravity bằng tài khoản Google tương ứng, rồi **Open Folder** vào thư mục của repo.
2. Đưa `AGENTS.md` của mảng mình vào **Rules** của workspace. Hoặc dặn ngay ở câu lệnh đầu: "Đọc và làm theo `authoring/questions/AGENTS.md`".
3. Cho agent quyền chạy lệnh terminal (lệnh `reference` và các lệnh kiểm tra không có `--apply`) và quyền dùng trình duyệt để mở Drive.

## Mẫu câu lệnh giao việc
- **Pro #2, dựng dạng:** *"Theo `authoring/lessons/AGENTS.md`, dựng dạng cho mọi bài của Hóa học 12 chưa có dạng. Mỗi bài chạy `reference` và mở thư mục Drive của môn để tham khảo cách chia dạng, ghi `authoring/skills/out/<mã bài>.json`, rồi chạy kiểm tra."*
- **Pro #1, soạn câu:** *"Theo `authoring/questions/AGENTS.md`, chạy `reference --node toan-12.c1.b1`, xem bảng độ phủ rồi soạn 30 câu bù vào chỗ thiếu: ưu tiên VD/VDC cho Dạng 1, câu NB và Phần I cho Dạng 3, mỗi dạng có ít nhất 1 cụm Đúng/Sai và 2 câu trả lời ngắn, nhiều câu có bối cảnh thực tế. Ghi `out/<mã dạng>.jsonl`, chạy kiểm tra và sửa hết lỗi."*
- **Pro #2, bài giảng:** *"Theo `authoring/lessons/AGENTS.md`, chạy `reference --node toan-12.c1.b2`, rồi viết bài giảng Cực trị của hàm số: lý thuyết, công thức, phương pháp từng dạng, mỗi dạng 2–3 ví dụ tăng dần độ khó, sai lầm thường gặp, mẹo làm nhanh."*

## Nạp vào hệ thống (bạn làm)
```
python scripts/authoring_import.py skills    --dir authoring/skills/out    --apply
python scripts/authoring_import.py questions --dir authoring/questions/out --apply
python scripts/authoring_import.py lessons   --dir authoring/lessons/out   --apply
```
- Câu hỏi và bài giảng vào **kho nội bộ ở dạng Nháp**. Nội dung tự soạn được gắn quyền `OWNED`; nội dung có `inspired_by` (viết dựa trên tư liệu) được gắn `ALLOWED_DERIVATIVE`. Lệnh **không xuất bản và không đưa lên kho công khai**.
- Dạng mới được thêm vào cây chủ đề dùng chung, đúng như cách bộ cào Drive vẫn làm.
- Câu hỏi đi tiếp qua Flow 2/3: trường `sympy` được kiểm bằng SymPy, không tốn lượt AI. Bài giảng chờ biên tập viên duyệt.
- Nạp lại nhiều lần vẫn an toàn. File bắt đầu bằng `_` là file mẫu: lệnh vẫn kiểm tra nhưng không bao giờ nạp.
