# Làm dày ngân hàng bằng Antigravity (2 tài khoản Gemini Pro)

## 4 nguồn nhân câu hỏi
| # | Nguồn | Ra gì | Ai làm | Hướng dẫn |
|---|---|---|---|---|
| 1 | **Chép nguyên đề trường/sở** (ví dụ Sở GD&ĐT Hà Tĩnh) | Đề có tên trong kho đề + các câu gốc trong ngân hàng | Pro #1 | `papers/AGENTS.md` |
| 2 | **Nhân bản từng câu của đề đó** (đổi lời, đổi số liệu, đổi cách hỏi, nâng độ khó, chuyển sang Đúng/Sai hoặc Trả lời ngắn) | 2–4 câu mới cho mỗi câu gốc | Pro #1 | `papers/AGENTS.md` (mảng `variants`) |
| 3 | **Nhân bản câu Drive đã có trong kho** (mã `GDRIVE-…`, xem trong tập tham khảo) | Câu mới có `variant_of` | Pro #1 | `questions/AGENTS.md` |
| 4 | **AI tự soạn theo dạng** để bù chỗ thiếu trong bảng độ phủ | Câu mới hoàn toàn | Pro #1 | `questions/AGENTS.md` |

Pro #2 lo **dựng dạng** cho các bài chưa có (việc này đi trước nguồn 3 và 4) và viết **bài giảng, tài liệu**: xem `lessons/AGENTS.md`.

Một đề 22 câu, mỗi câu 3–4 biến thể, cho khoảng **90–110 câu**. Kho đang còn khoảng 530 đề trường/sở chưa có (Toán 275, Lý 100, Sử 128, Sinh 28…). Bộ cào hằng ngày cũng đang nạp các đề này từ đầu bên kia của danh sách.

## Các lệnh hỗ trợ cho agent (chỉ đọc hoặc chỉ kiểm tra)
```
.venv/Scripts/python scripts/authoring_import.py papers --todo --exam-root EXAM25_MATH   # đề chưa có -> papers/todo_EXAM25_MATH.md
.venv/Scripts/python scripts/authoring_import.py reference --node toan-12.c1.b1          # tập tham khảo -> reference/<mã>.md
.venv/Scripts/python scripts/authoring_import.py catalog --subject toan_12               # mã bài/dạng -> catalog/toan_12.md
.venv/Scripts/python scripts/authoring_import.py papers    --dir authoring/papers/out    # kiểm tra
.venv/Scripts/python scripts/authoring_import.py questions --dir authoring/questions/out
.venv/Scripts/python scripts/authoring_import.py skills    --dir authoring/skills/out
.venv/Scripts/python scripts/authoring_import.py lessons   --dir authoring/lessons/out
```
Các thư mục `reference/` và `papers/todo_*.md` chứa nội dung hoặc tên bên thứ ba nên **không đưa lên git**.

## Thiết lập mỗi tài khoản (một lần)
0. **Mở đúng thư mục `C:\Gitrepos\exam-authoring`.** Đây là thư mục riêng cho việc soạn nội dung, trên nhánh `content/authoring`, dùng chung môi trường Python và DB với hệ thống. Không mở thư mục code chính.
1. Mở Antigravity bằng tài khoản Google tương ứng, rồi **Open Folder** vào thư mục của repo.
2. Thêm các file `AGENTS.md` của mảng mình vào **Rules** của workspace. Pro #1 thêm `papers/AGENTS.md` và `questions/AGENTS.md`; Pro #2 thêm `lessons/AGENTS.md`.
3. Cho agent quyền chạy lệnh terminal (các lệnh ở trên, **không có** `--apply` hoặc `--build`) và quyền dùng trình duyệt để mở Drive.

Việc giao đầu tiên nằm trong `TASKS.md`.

## Nạp vào hệ thống (bạn làm)
```
.venv/Scripts/python scripts/authoring_import.py skills    --dir authoring/skills/out    --apply   # dạng mới
.venv/Scripts/python scripts/authoring_import.py papers    --dir authoring/papers/out    --apply   # câu gốc + biến thể
.venv/Scripts/python scripts/authoring_import.py questions --dir authoring/questions/out --apply
.venv/Scripts/python scripts/authoring_import.py lessons   --dir authoring/lessons/out   --apply
.venv/Scripts/python scripts/authoring_import.py papers    --dir authoring/papers/out    --build   # khi câu đã qua Flow 3
```
- Mọi câu vào kho ở dạng **Nháp**, qua Flow 2/3 kiểm chứng đáp án (trường `sympy` được kiểm bằng SymPy, không tốn lượt AI), rồi mới được dùng.
- Quyền: câu tự soạn gắn `OWNED`; câu chép đề, biến thể và câu có tham khảo gắn `ALLOWED_DERIVATIVE`.
- `--build` ghép đề trường/sở **có tên chuẩn**, xuất bản trong kho nội bộ, gói miễn phí. Việc đưa đề lên **trang công khai** là một bước riêng, làm khi bạn quyết định mở.
- Một đề đã chép thì bộ cào không nạp lại, và đề bộ cào đang nạp thì lệnh `papers` bỏ qua. Nạp lại nhiều lần vẫn an toàn.
- File bắt đầu bằng `_` là mẫu: lệnh vẫn kiểm tra nhưng không bao giờ nạp.
