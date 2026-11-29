# Dựng cây dạng bài cho các môn

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/skills/out/`. Không sửa file nào khác của repo, không `git commit`/`git push`, không cài thêm thư viện. **Không mở trình duyệt.**

Mỗi bài trong SGK (mã `…cN.bM`) cần một **danh sách dạng bài**: các kiểu câu hỏi, kiểu bài tập mà học sinh gặp ở bài đó trong đề kiểm tra và đề thi THPT 2025+. Câu hỏi và bài giảng gắn vào dạng, nên dạng phải **đủ, không trùng nhau và đúng thực tế ra đề**.

## Lấy tư liệu (không mở Drive)
1. `authoring/catalog/<môn>_<lớp>.md`: các bài của môn. Bài nào **chưa có dòng `…dN`** bên dưới là bài cần dựng.
2. `authoring/topics/todo_<ROOT>.md` (ví dụ `todo_CHEM_12.md`, `todo_HIST_11.md`): **tên mọi tài liệu chuyên đề trên Drive** của môn, kèm thư mục Drive (chương, bài) và mã bài (`bài: …cN.bM`). Tên file và tên thư mục thường đã ghi sẵn dạng, ví dụ "Dạng 02. Tìm tham số m…", "Chủ đề 3 – …".
3. Tài liệu đã tải (`✓ đã tải`): mở `authoring/topics/src/<ROOT>/<id>/de.md`, xem các tiêu đề "Dạng …", "Loại …", "Vấn đề …".
4. Đề thi đã tải `authoring/papers/src/<id>/de.md` (đề trường/sở của môn đó): xem câu hỏi thực tế thuộc bài nào.

Mã thư mục: Hóa `CHEM_10..12`, Sinh `BIO_10..12`, Sử `HIST_10..12`, Địa `GEO_10..12`, GDKT-PL `CIVIC_10..12`, Tin `INFO_11..12`, Anh `ENG_10..12`, Văn `LIT_10..12`.

## Viết dạng cho mỗi bài
- Mỗi bài một file `authoring/skills/out/<mã bài>.json`, ví dụ `hoa-hoc-11.c2.b5.json` (xem `_example.json`):
  ```json
  {"lesson": "hoa-hoc-11.c2.b5", "skills": [{"name": "Cân bằng hóa học và hằng số cân bằng Kc"}, {"name": "..."}]}
  ```
- **3–6 dạng mỗi bài**, đặt tên ngắn, đúng thuật ngữ SGK, đủ để phân biệt (không viết "Dạng 1", hệ thống tự đánh số).
- Bao phủ cả **lý thuyết** (nhận biết, so sánh, giải thích) và **bài tập/vận dụng** (tính toán, đọc bảng/biểu đồ, tình huống thực tế), theo đúng cách đề 2025 hỏi môn đó.
- Ưu tiên dạng **có trong tài liệu Drive** (tên file, tiêu đề); bổ sung dạng mà đề thi thực tế hay hỏi nhưng tài liệu chưa có.
- Môn xã hội (Sử, Địa, GDKT-PL, Văn): dạng theo **kỹ năng và nội dung** (ví dụ "Nguyên nhân, diễn biến, kết quả…", "Đọc và xử lý bảng số liệu", "Nhận xét biểu đồ", "Đọc hiểu văn bản nghị luận"…).
- Tiếng Anh: dạng theo **kỹ năng đề thi** (phát âm, trọng âm, ngữ pháp theo chủ điểm của bài, từ vựng theo chủ đề Unit, đọc điền, đọc hiểu, sắp xếp câu…).

## Thứ tự làm
Hóa 10 → Hóa 11 → Sinh 12 → Sinh 11 → Sinh 10 → Sử 12 → Sử 11 → Sử 10 → Địa 12 → Địa 11 → Địa 10 → GDKT-PL 12 → 11 → 10 → Tin 12 → 11 → 10 → Anh 12 → 11 → 10 → Văn 12 → 11 → 10. (Hóa 12 đã có dạng.)

## Kiểm tra
```
.venv/Scripts/python scripts/authoring_import.py skills --dir authoring/skills/out
```
Sửa đến khi hết lỗi. **Không chạy `--apply`** (người phụ trách nạp sau khi duyệt).
