# Chép tài liệu chuyên đề trên Drive và nhân bản câu hỏi

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/topics/out/` (và các thư mục `out/` khác của `authoring/`). **Không sửa** code, giao diện, cấu hình, tài liệu khác; không `git commit`/`git push`; không cài thêm thư viện. **Không mở trình duyệt.**

Tài liệu chuyên đề trên Drive (bài tập theo dạng, lý thuyết kèm bài tập) là **tài liệu công khai**. Mỗi tài liệu cho hai thứ:
1. **Câu hỏi của tài liệu, chép nguyên văn** (đúng đề, đúng đáp án của tài liệu). Các câu này vào ngân hàng công khai.
2. **Biến thể** của từng câu (đổi số, khó hơn, chuyển Đúng/Sai, trả lời ngắn…). Các câu này vào ngân hàng nội bộ.


## Quy tắc chung (áp dụng cho mọi file)
- **Đầu mỗi lượt làm việc, đọc `authoring/auto_import_report.md`**: file nào bị ❌ từ chối thì **sửa đúng lỗi được ghi** rồi mới làm file mới. Câu được ghi "giữ lại để duyệt" thì kiểm tra lại đề bài và đáp án so với tài liệu gốc.
- **Mã dạng (`skill`) chỉ được chép từ `authoring/catalog/<môn>_<lớp>.md`, không tự đặt.** Nếu bài chưa có dạng nào trong catalog, dùng dạng gần nhất của **cùng chương** có trong catalog. Không bao giờ tự thêm `.d1`, `.d2` hay đoán số bài. Mã sai thì cả file bị từ chối.
- **Mỗi biến thể phải tự đứng được** như một câu hỏi riêng trong ngân hàng: chép lại ĐỦ dữ kiện (hàm số, bảng, số liệu, hình qua `figures`). **Cấm** viết "ở câu gốc", "câu trên", "đề bài trên", "giả thiết của câu…". Học sinh chỉ thấy đúng câu biến thể đó. Biến thể vi phạm sẽ bị lệnh kiểm tra báo lỗi.
- **Câu nhắc tới hình** ("như hình vẽ", "đồ thị bên", "hình dưới đây", "quan sát biểu đồ"…) **bắt buộc có `figures`** với đúng ảnh trong `media/`, cả câu gốc lẫn biến thể. Biến thể dùng lại hình thì ghi lại `figures`; không có hình phù hợp thì viết biến thể không cần hình (cho công thức, bảng). Thiếu hình thì cả file bị từ chối.
- **Phương án không ghi chữ cái đầu**: viết `"$(-3; -7; -9)$"`, không viết `"A. $(-3; -7; -9)$"`. Mệnh đề Đúng/Sai không ghi `a)`.
- **Làm song song không trùng việc:** ngay khi chọn một đề hoặc tài liệu, tạo ngay file `out/<drive_file_id>.json` (có thể chưa có câu nào) để giữ chỗ. Agent khác thấy file đã có thì bỏ qua và lấy cái tiếp theo.
- Nạp vào ngân hàng là việc của lệnh tự động (`scripts/auto_import.py`, chạy 30 phút một lần). Agent **không** chạy `--apply`.

## Quy trình cho mỗi tài liệu
1. **Chọn tài liệu** trong `authoring/topics/todo_<ROOT>.md` (ví dụ `todo_MATH_12.md`). Chỉ lấy mục **"✓ đã tải"**, làm từ trên xuống, bỏ qua tài liệu đã có file trong `authoring/topics/out/`.
2. **Đọc `authoring/topics/src/<ROOT>/<drive_file_id>/de.md`**:
   - công thức đã là LaTeX `$...$`: chép nguyên văn;
   - chỗ nào còn `⟦CT⟧` thì mở **ảnh trang** `pages/page-N.png`, chỉ trang chứa chỗ đó;
   - đáp án đúng thường được gạch chân `<u>…</u>`, tô `==…==`, hoặc nằm trong bảng đáp án hay lời giải cuối file;
   - có thư mục `loigiai/` thì đó là file lời giải đi kèm: đọc `loigiai/<id>/de.md`.
   - `info.json` cho biết bài (`meta_lesson`), vai trò của tài liệu (`meta_role`) và thư mục Drive.
3. **Chép HẾT mọi câu hỏi có đáp án** của tài liệu vào `authoring/topics/out/<drive_file_id>.json`, đánh số 1..N theo thứ tự trong tài liệu. **Không được chọn lọc** vài câu rồi bỏ phần còn lại.
   - Tài liệu dài (vài chục câu) thì **làm nhiều đợt**: mỗi đợt khoảng 10–15 câu kèm biến thể, chạy lệnh kiểm tra, rồi đợt sau **ghi tiếp vào cùng file** (số câu nối tiếp).
   - Khi đã chép tới câu cuối cùng của tài liệu, thêm `"complete": true` ở đầu file. Chưa có dòng này thì lệnh kiểm tra báo tài liệu **chưa xong**.
   - Ví dụ một tài liệu có Phần I 34 câu, Phần II 10 câu, Phần III 6 câu thì file phải có đủ 50 câu.
   - Phần lý thuyết thuần (không có câu hỏi) thì bỏ qua.
   - Câu tự luận dài không đổi được sang trắc nghiệm, Đúng/Sai hay trả lời ngắn thì bỏ qua.
   - Lời giải: **diễn đạt lại lời giải của tài liệu** bằng lời của bạn; chỉ tự giải khi tài liệu không có lời giải.
4. **Gắn mã dạng** (`skill`) từ `authoring/catalog/<môn>_<lớp>.md`, đúng bài ghi trong `info.json`.
5. **Câu có hình:** thêm `"figures": ["media/imageNN.png"]` (ảnh link trong `de.md`). Không tả hình bằng lời, không viết vào đề những gì phải đọc từ hình.
6. **Mỗi câu 5 biến thể** theo bảng kiểu biến thể trong `authoring/papers/AGENTS.md`: 1 `NEW_NUMBERS`, 1 `NEW_CONTEXT` hoặc `NEW_ANGLE`, 1 `HARDER`, 1 `TO_TRUE_FALSE` (câu gốc là Đúng/Sai thì `TO_SINGLE_CHOICE`), 1 `TO_SHORT_ANSWER`. Tự giải lại mọi biến thể, câu tính toán có `sympy`, đáp án trắc nghiệm rải đều A/B/C/D.
7. **Kiểm tra:**
   ```
   .venv/Scripts/python scripts/authoring_import.py topics --dir authoring/topics/out
   ```
   Sửa đến khi hết lỗi. **Không chạy `--apply`.**

## Định dạng file
Xem `authoring/topics/out/_example.json`.

```json
{
  "drive_file_id": "1RN4T7gTKpTMgeHZBXSUddiqqxSOzN35t",
  "root": "MATH_12",
  "complete": true,
  "questions": [
    {"number": 1, "skill": "toan-12.c1.b1.d1", "item_type": "SINGLE_CHOICE", "difficulty": "NB",
     "stem": "...", "options": ["...", "...", "...", "..."], "answer": "B", "solution": "...", "sympy": null,
     "figures": ["media/image3.png"],
     "variants": [{"kind": "HARDER", "item_type": "SINGLE_CHOICE", "difficulty": "VD", "stem": "...", "options": [...], "answer": "C", "solution": "..."}]}
  ]
}
```

- `root` và `drive_file_id` lấy đúng tên thư mục `src/<ROOT>/<drive_file_id>/`.
- Các trường của câu hỏi giống `authoring/questions/AGENTS.md`.
- **Trả lời ngắn (`SHORT_NUMERIC`)** tối đa 4 ký tự theo chuẩn đề 2025 (ví dụ `0,6`, `42,7`, `-1,5`). Nếu tài liệu ghi nhiều chữ số hơn thì làm tròn cho vừa 4 ô; `sympy` vẫn ghi giá trị đúng (ví dụ `128/3`).
- Không đưa tên tác giả, nhóm, trang web hay logo của bên thứ ba vào đề bài và lời giải.
