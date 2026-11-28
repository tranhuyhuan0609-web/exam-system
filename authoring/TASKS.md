# Việc giao đầu tiên (dán nguyên văn vào Antigravity)

Mục đích của đợt đầu là **kiểm tra chất lượng**. Bạn đọc kết quả, chỉnh hướng dẫn nếu cần, rồi mới giao số lượng lớn.

---

## Pro #1: Chép 1 đề + nhân bản (Toán 2025)

```
Đọc và làm theo authoring/papers/AGENTS.md và authoring/questions/AGENTS.md.

1. Chạy: .venv/Scripts/python scripts/authoring_import.py papers --todo --exam-root EXAM25_MATH --limit 20
2. Mở authoring/papers/todo_EXAM25_MATH.md, lấy ĐỀ ĐẦU TIÊN. Mở link Drive của đề (và file đáp án nếu có) bằng trình duyệt.
3. Chép đầy đủ mọi câu theo đúng thứ tự vào authoring/papers/out/<drive_file_id>.json; đáp án theo đáp án chính thức; lời giải viết lại từng bước; gắn đúng mã dạng (tra authoring/catalog/toan_10.md, toan_11.md, toan_12.md).
4. Với MỖI câu, viết 3 biến thể khác nhau thật sự, ưu tiên HARDER, TO_TRUE_FALSE, TO_SHORT_ANSWER; câu tính toán phải có trường sympy.
5. Chạy: .venv/Scripts/python scripts/authoring_import.py papers --dir authoring/papers/out — sửa đến khi hết lỗi.
6. Báo lại: số câu gốc, số biến thể, các câu bỏ qua và lý do (hình vẽ không mô tả được…).
Không chạy --apply hoặc --build.
```

## Pro #1, việc 2: Nhân bản câu Drive và bù độ phủ (Toán 12 – Bài 1)

```
Đọc và làm theo authoring/questions/AGENTS.md.

1. Chạy: .venv/Scripts/python scripts/authoring_import.py reference --node toan-12.c1.b1
2. Đọc authoring/reference/toan-12.c1.b1.md: bảng độ phủ và các câu mẫu.
3. Viết 30 câu vào authoring/questions/out/toan-12.c1.b1.jsonl:
   - 15 câu nhân bản từ các câu mẫu hay nhất (ghi variant_of = mã ref của câu gốc, variant_kind phù hợp);
   - 15 câu tự soạn bù chỗ thiếu: Dạng 1 cần câu VD/VDC và câu Đúng/Sai; Dạng 3 cần câu NB và câu Phần I;
   - mỗi dạng có ít nhất 1 cụm Đúng/Sai và 2 câu trả lời ngắn; nhiều câu có bối cảnh thực tế.
4. Chạy: .venv/Scripts/python scripts/authoring_import.py questions --dir authoring/questions/out — sửa đến khi hết lỗi.
Không chạy --apply.
```

---

## Pro #2: Dựng dạng cho Hóa học 12

```
Đọc và làm theo authoring/lessons/AGENTS.md (phần "Việc 1: Dựng dạng").

1. Mở authoring/catalog/hoa_hoc_12.md: mọi bài ở đó chưa có dạng.
2. Với từng bài: chạy .venv/Scripts/python scripts/authoring_import.py reference --node <mã bài>, mở thư mục Drive của môn (link trong file reference) để xem các chuyên đề chia dạng thế nào.
3. Ghi authoring/skills/out/<mã bài>.json cho từng bài (3–8 dạng, theo kiểu bài/kỹ năng, dễ -> khó).
4. Chạy: .venv/Scripts/python scripts/authoring_import.py skills --dir authoring/skills/out — sửa đến khi hết lỗi.
Không chạy --apply.
```

## Pro #2, việc 2: Bài giảng mẫu (Toán 12 – Bài 2: Cực trị)

```
Đọc và làm theo authoring/lessons/AGENTS.md (phần "Việc 2: Viết bài giảng").

1. Chạy: .venv/Scripts/python scripts/authoring_import.py reference --node toan-12.c1.b2
2. Viết authoring/lessons/out/toan12-c1-b2.md: lý thuyết trọng tâm, công thức cần nhớ, phương pháp cho TỪNG dạng (mã trong catalog), mỗi dạng 2–3 ví dụ tăng dần độ khó có lời giải, sai lầm thường gặp, mẹo làm nhanh trắc nghiệm.
3. Chạy: .venv/Scripts/python scripts/authoring_import.py lessons --dir authoring/lessons/out — sửa đến khi hết lỗi.
Không chạy --apply.
```

---

## Sau khi agent xong (bạn làm)
1. Đọc thử: mở file trong `out/`, chấm khoảng 10 câu hoặc 1 bài (đúng không, hay không, có đa dạng không).
2. Nạp:
   ```
   .venv/Scripts/python scripts/authoring_import.py skills    --dir authoring/skills/out    --apply
   .venv/Scripts/python scripts/authoring_import.py catalog   --subject hoa_hoc_12
   .venv/Scripts/python scripts/authoring_import.py papers    --dir authoring/papers/out    --apply
   .venv/Scripts/python scripts/authoring_import.py questions --dir authoring/questions/out --apply
   .venv/Scripts/python scripts/authoring_import.py lessons   --dir authoring/lessons/out   --apply
   ```
3. Theo dõi hằng ngày:
   ```
   .venv/Scripts/python scripts/authoring_import.py status
   ```
   Lệnh cho biết:
   - mỗi nguồn (chép đề / biến thể / tự soạn) có bao nhiêu câu, bao nhiêu % đã xuất bản;
   - mức độ và loại câu;
   - **lý do gác cổng giữ lại** những câu chưa đạt, kèm mã câu;
   - đề nào đã đủ câu để `--build`.
4. Khi `status` báo "ready for --build", chạy `papers --dir authoring/papers/out --build` để ghép đề có tên.
5. Ghi lại những điểm chưa đạt, rồi sửa `AGENTS.md` cho đợt sau.
