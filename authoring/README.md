# Soạn nội dung bằng Antigravity (2 tài khoản Gemini Pro)

Hai tài khoản chia việc như sau:

| Tài khoản | Mở thư mục | Soạn ra | Hướng dẫn cho agent |
|---|---|---|---|
| **Pro #1: Câu hỏi** | `authoring/questions/` | file `out/*.jsonl` | `authoring/questions/AGENTS.md` |
| **Pro #2: Bài giảng / tài liệu** | `authoring/lessons/` | file `out/*.md` | `authoring/lessons/AGENTS.md` |

Mã bài/dạng để gắn nội dung nằm trong `authoring/catalog/<môn>_<lớp>.md`. Nếu taxonomy thay đổi, tạo lại bằng lệnh:
`python scripts/authoring_import.py catalog --subject toan_12`

## Thiết lập mỗi tài khoản (một lần)
1. Mở Antigravity bằng tài khoản Google tương ứng, rồi **Open Folder** vào thư mục của repo.
2. Đưa nội dung `AGENTS.md` của mảng mình vào **Rules** của workspace (Customizations → Rules). Hoặc nói thẳng với agent trong câu lệnh đầu tiên: "Đọc và làm theo `authoring/questions/AGENTS.md`".
3. Cho agent quyền chạy lệnh terminal, để nó tự chạy bước kiểm tra (lệnh **không có** `--apply`).

## Mẫu câu lệnh giao việc
- Câu hỏi: *"Theo `authoring/questions/AGENTS.md`, soạn 20 câu cho dạng `toan-12.c1.b1.d2` (8 câu Phần I, 2 cụm Đúng/Sai, 4 câu trả lời ngắn), ghi vào `out/toan-12.c1.b1.d2.jsonl`, rồi chạy lệnh kiểm tra và sửa đến khi hết lỗi."*
- Bài giảng: *"Theo `authoring/lessons/AGENTS.md`, viết bài giảng cho `toan-12.c1.b2` (Cực trị của hàm số): lý thuyết, công thức, phương pháp từng dạng, mỗi dạng 2 ví dụ có lời giải, sai lầm thường gặp. Ghi vào `out/toan12-c1-b2.md` rồi chạy lệnh kiểm tra."*

## Nạp vào hệ thống (bạn làm)
```
python scripts/authoring_import.py questions --dir authoring/questions/out            # kiểm tra
python scripts/authoring_import.py questions --dir authoring/questions/out --apply    # nạp
python scripts/authoring_import.py lessons   --dir authoring/lessons/out   --apply
```
- Mọi nội dung vào **kho nội bộ ở dạng Nháp**, quyền `OWNED` vì là nội dung tự soạn. Lệnh này **không xuất bản và không đưa lên kho công khai**.
- Câu hỏi đi qua Flow 2 (chuẩn hóa) và Flow 3 (kiểm chứng đáp án; câu có trường `sympy` được kiểm bằng SymPy, không tốn lượt AI). Bài giảng chờ biên tập viên duyệt.
- Nạp lại nhiều lần vẫn an toàn: câu trùng nội dung chỉ bị báo, bài trùng `id` thì bỏ qua.
- File bắt đầu bằng `_` (ví dụ `_example.jsonl`) là mẫu: lệnh vẫn kiểm tra nhưng không bao giờ nạp.

## Lưu ý
- Chỉ dùng nội dung **tự soạn mới**. Không đưa đề hay sách của bên khác vào để agent "viết lại".
- Nội dung có nhiều chữ số dễ sai. Lời giải là bắt buộc, và nên có trường `sympy` cho mọi câu tính toán.
