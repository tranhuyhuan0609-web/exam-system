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

---

# Đợt 2: hàng loạt (sau khi đợt 1 đạt)

Gợi ý dùng hạn mức: hạn mức **Gemini** và hạn mức **Claude/GPT** trong Antigravity tính riêng. Chạy song song 3 cuộc trò chuyện để dùng hết cả hai.

## A. Duyệt kho đang bị giữ (model: **Claude Opus 5.5**, tài khoản nào cũng được)
```
Đọc và làm theo authoring/review/AGENTS.md.
Lặp lại cho đến khi hết hạn mức:
1. .venv/Scripts/python scripts/authoring_import.py review --export --limit 80
2. Duyệt từng câu trong lô mới nhất ở authoring/review/in/ (tự giải lại, mở link source nếu có hình), ghi authoring/review/out/<tên lô>.jsonl.
3. .venv/Scripts/python scripts/authoring_import.py review --dir authoring/review/out — sửa đến khi hết lỗi.
Báo lại sau mỗi lô: số OK / FIX / REJECT / SKIP và các lỗi chép hay gặp.
Không chạy --apply.
```

## B. Chép đề + nhân bản (Pro #1, model: **Gemini 4 Hydrogen**)
```
Đọc và làm theo authoring/papers/AGENTS.md.
Lặp lại cho đến khi hết hạn mức: lấy đề tiếp theo trong authoring/papers/todo_EXAM25_MATH.md (từ trên xuống, bỏ qua đề đã có file trong authoring/papers/out), chép đủ đề, mỗi câu 3 biến thể (đáp án A/B/C/D rải đều), kiểm tra bằng lệnh papers, sửa hết lỗi rồi sang đề sau.
Khi hết Toán thì chạy papers --todo --exam-root EXAM25_PHYS (rồi EXAM25_HIST, EXAM25_BIO) và làm tiếp.
Không chạy --apply hoặc --build.
```

## C. Bài giảng hàng loạt (Pro #2, model: **Gemini 4 Neon**)
```
Đọc và làm theo authoring/lessons/AGENTS.md.
Viết bài giảng cho LẦN LƯỢT từng bài (mã dạng cX.bY) trong authoring/catalog/toan_12.md, rồi toan_11.md, toan_10.md:
- với mỗi bài: chạy reference --node <mã bài>, xem các dạng và "Bài giảng đã có" (bỏ qua bài đã có), viết authoring/lessons/out/<id>.md (mỗi dạng: phương pháp + 2–3 ví dụ tăng dần độ khó có lời giải; sai lầm thường gặp; mẹo làm nhanh);
- kiểm tra bằng lệnh lessons, sửa hết lỗi rồi sang bài sau.
Khi xong Toán, làm tiếp vat_li_12, hoa_hoc_12 (sau khi dạng Hóa đã được nạp).
Không chạy --apply.
```

## Bạn làm mỗi ngày
```
.venv/Scripts/python scripts/authoring_import.py review    --dir authoring/review/out    --apply   # áp kết luận duyệt -> xuất bản
.venv/Scripts/python scripts/authoring_import.py papers    --dir authoring/papers/out    --apply
.venv/Scripts/python scripts/authoring_import.py lessons   --dir authoring/lessons/out   --apply
.venv/Scripts/python scripts/authoring_import.py status
```
Hoặc nhắn Claude Code "nạp đi" để làm tất cả và báo kết quả.
