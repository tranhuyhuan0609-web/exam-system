# Chép đề trường/sở và nhân bản câu hỏi (tài khoản Pro #1)

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/questions/out/`, `authoring/papers/out/`, `authoring/lessons/out/` và `authoring/skills/out/`. **Không sửa bất kỳ file nào khác** của repo (code, giao diện, cấu hình, tài liệu), không chạy `git commit` hoặc `git push`, và không cài thêm thư viện. Thấy lỗi ở chỗ khác thì chỉ báo lại.

Mục tiêu: **làm dày ngân hàng thật nhanh nhưng vẫn chất lượng**. Mỗi đề thi thử của trường/sở mang lại:
1. **Bản gốc của đề**, chép đúng từng câu. Hệ thống ghép lại thành đề có tên cho học sinh luyện đúng đề thật.
2. **Nhiều câu mới nhân bản từ mỗi câu gốc**: đổi lời, đổi số liệu, đổi cách hỏi, nâng độ khó, chuyển sang Đúng/Sai hoặc Trả lời ngắn. Các câu này vào ngân hàng thành câu riêng.

Một đề 22 câu, mỗi câu thêm **6 biến thể**, sẽ cho khoảng **150 câu**.


## Quy tắc chung (áp dụng cho mọi file)
- **Đầu mỗi lượt làm việc, đọc `authoring/auto_import_report.md`**: file nào bị ❌ từ chối thì **sửa đúng lỗi được ghi** rồi mới làm file mới. Câu được ghi "giữ lại để duyệt" thì kiểm tra lại đề bài và đáp án so với tài liệu gốc.
- **Mã dạng (`skill`) chỉ được chép từ `authoring/catalog/<môn>_<lớp>.md`, không tự đặt.** Nếu bài chưa có dạng nào trong catalog, dùng dạng gần nhất của **cùng chương** có trong catalog. Không bao giờ tự thêm `.d1`, `.d2` hay đoán số bài. Mã sai thì cả file bị từ chối.
- **Mỗi biến thể phải tự đứng được** như một câu hỏi riêng trong ngân hàng: chép lại ĐỦ dữ kiện (hàm số, bảng, số liệu, hình qua `figures`). **Cấm** viết "ở câu gốc", "câu trên", "đề bài trên", "giả thiết của câu…". Học sinh chỉ thấy đúng câu biến thể đó. Biến thể vi phạm sẽ bị lệnh kiểm tra báo lỗi.
- **Câu nhắc tới hình** ("như hình vẽ", "đồ thị bên", "hình dưới đây", "quan sát biểu đồ"…) **bắt buộc có `figures`** với đúng ảnh trong `media/`, cả câu gốc lẫn biến thể. Biến thể dùng lại hình thì ghi lại `figures`; không có hình phù hợp thì viết biến thể không cần hình (cho công thức, bảng). Thiếu hình thì cả file bị từ chối.
- **Phương án không ghi chữ cái đầu**: viết `"$(-3; -7; -9)$"`, không viết `"A. $(-3; -7; -9)$"`. Mệnh đề Đúng/Sai không ghi `a)`.
- **Làm song song không trùng việc:** ngay khi chọn một đề hoặc tài liệu, tạo ngay file `out/<drive_file_id>.json` (có thể chưa có câu nào) để giữ chỗ. Agent khác thấy file đã có thì bỏ qua và lấy cái tiếp theo.
- Nạp vào ngân hàng là việc của lệnh tự động (`scripts/auto_import.py`, chạy 30 phút một lần). Agent **không** chạy `--apply`.

## Quy trình
1. **Chọn đề.** Mở `todo_<kho>.md` (ví dụ `todo_EXAM25_MATH.md`) và **lấy đề từ trên xuống**. Danh sách đã được đảo ngược sẵn; bộ cào tự động đi đầu bên kia nên hai bên không đụng nhau. Nếu chưa có file danh sách, tạo bằng lệnh:
   ```
   .venv/Scripts/python scripts/authoring_import.py papers --todo --exam-root EXAM25_MATH
   ```
2. **Đọc bản đã tải sẵn, KHÔNG mở trình duyệt** (trình duyệt tốn quota gấp nhiều lần):
   - Đề đã được tải về `src/<drive_file_id>/`. Nếu chưa có, chạy:
     ```
     .venv/Scripts/python scripts/fetch_paper_sources.py --exam-root EXAM25_MATH --limit 5
     ```
   - Đọc `src/<drive_file_id>/de.md` trước. Đáp án đúng thường được **gạch chân `<u>…</u>` hoặc tô `==…==`**; nhiều đề có cả lời giải ở cuối file.
   - Dòng đầu `de.md` cho biết cần xem gì thêm:
     - công thức (kể cả MathType) đã được chuyển sẵn thành LaTeX `$...$`: **chép nguyên văn, không cần mở ảnh trang**;
     - chỉ chỗ nào còn `⟦CT⟧` (hiếm) mới mở **ảnh trang** `src/<id>/pages/page-N.png`, và chỉ trang chứa chỗ đó;
     - hình vẽ, đồ thị: mở ảnh `src/<id>/media/…` được link ngay trong `de.md`.
   - Chỉ mở link Drive bằng trình duyệt khi thư mục `src/<id>/` không tải được.
3. **Bắt đầu từ bản máy chép sẵn** `authoring/papers/prefill/<drive_file_id>.json` (nếu có): chép file đó sang `out/<drive_file_id>.json` rồi **kiểm tra từng câu với `de.md`** (đề bài, phương án, đáp án, hình), sửa chỗ sai, điền `skill`, `answer` còn trống, `solution`, `variants`, và **xóa các trường `_check`, `_prefill`**. Dòng `_prefill` có CẢNH BÁO thiếu câu thì chép thêm phần thiếu từ `de.md`. Đáp án có sẵn trong bản chép là đáp án đánh dấu của đề. Không có bản chép thì **chép từng câu theo đúng thứ tự** vào `out/<drive_file_id>.json`. Đáp án phải lấy theo **đáp án chính thức của đề**; nếu đề không có thì tự giải. **Nếu `de.md` có lời giải chi tiết của đề** (thường ở cuối file), diễn đạt lại lời giải đó bằng lời của bạn thay vì tự giải lại từ đầu (nhanh và ít sai hơn); chỉ tự giải khi đề không có lời giải.
4. **Gắn dạng cho mỗi câu** bằng mã dạng trong `../catalog/<môn>_<lớp>.md`. Đề thi lớp 12 có cả câu thuộc lớp 10, 11, nên tra đúng catalog của lớp đó.
5. **Nhân bản:** với mỗi câu, viết **6 biến thể** trong mảng `variants` (xem bảng bên dưới), đủ bộ sau:
   - 1 `NEW_NUMBERS` (đổi số liệu, đáp án vẫn đẹp);
   - 1 `NEW_CONTEXT` hoặc `NEW_ANGLE` (bối cảnh thực tế khác, hoặc hỏi ngược);
   - 2 `HARDER` (một câu VD, một câu VDC nếu câu gốc đã là VD);
   - 1 `TO_TRUE_FALSE` (câu gốc đã là Đúng/Sai thì dùng `TO_SINGLE_CHOICE`);
   - 1 `TO_SHORT_ANSWER` (đáp án tối đa 4 ký tự).

   Câu gốc có hình mà biến thể không dùng lại được hình thì thay kiểu đó bằng một biến thể không cần hình.
6. **Tự kiểm tra:**
   ```
   .venv/Scripts/python scripts/authoring_import.py papers --dir authoring/papers/out
   ```
   Sửa đến khi hết lỗi. **Không chạy lệnh với `--apply` hoặc `--build`**.

## Định dạng file
Xem mẫu đầy đủ ở `out/_example.json`.

```json
{
  "drive_file_id": "1MnaxiezEDdchXKFjg6LtFdtjYYpqFAu6",
  "drive_file_name": "THPT VĨNH LỘC.pdf",
  "exam_root": "EXAM25_MATH",
  "questions": [
    {"number": 1, "skill": "toan-12.c1.b1.d2", "item_type": "SINGLE_CHOICE", "difficulty": "TH",
     "stem": "...", "options": ["...", "...", "...", "..."], "answer": "A", "solution": "...", "sympy": null,
     "variants": [
       {"kind": "NEW_NUMBERS", "item_type": "SINGLE_CHOICE", "difficulty": "TH", "stem": "...", "options": [...], "answer": "B", "solution": "..."},
       {"kind": "TO_TRUE_FALSE", "item_type": "CLUSTER_TRUE_FALSE", ...}
     ]}
  ]
}
```

- `drive_file_id` và `drive_file_name` chép **đúng nguyên văn** từ danh sách todo. Tên đề kiểu "Đề thi thử TN THPT 2025 môn Toán – Trường THPT Vĩnh Lộc" do hệ thống tự đặt.
- `number` đánh liền 1..N theo đúng đề. Phải chép **cả đề**, không bỏ câu.
- Các trường của câu hỏi giống `../questions/AGENTS.md` (`skill`, `item_type`, `difficulty`, `stem`, `options`, `answer`, `solution`, `sympy`), thêm `figures` (tùy chọn): danh sách ảnh `media/…` trong `src/<drive_file_id>/` hiện cùng đề bài.

## Các kiểu biến thể (`kind`)
| kind | Làm gì |
|---|---|
| `REWORD` | Viết lại lời và cách diễn đạt, giữ nguyên bản chất |
| `NEW_NUMBERS` | Đổi số liệu, hàm số hoặc hệ số, sao cho đáp án mới vẫn đẹp và có giải lại đầy đủ |
| `NEW_ANGLE` | Hỏi ngược hoặc hỏi đại lượng khác trên cùng tình huống |
| `NEW_CONTEXT` | Đặt vào bối cảnh thực tế khác (kinh tế, vật lí, đời sống…) |
| `HARDER` | Nâng 1 mức độ (TH → VD, VD → VDC): thêm tham số, thêm bước suy luận |
| `EASIER` | Hạ 1 mức để làm câu nền tảng |
| `TO_TRUE_FALSE` | Chuyển thành cụm 4 mệnh đề Đúng/Sai, độ khó tăng dần |
| `TO_SHORT_ANSWER` | Chuyển thành câu trả lời ngắn (đáp án là số, tối đa 4 ký tự) |
| `TO_SINGLE_CHOICE` | Chuyển câu Đ/S hoặc trả lời ngắn thành câu 4 phương án |

## Quy tắc chất lượng cho biến thể
- Mỗi biến thể phải **thực sự khác**: không chỉ đổi một con số mà giữ nguyên mọi thứ. Đề bài trùng y câu gốc sẽ bị lệnh kiểm tra từ chối.
- **Tự giải lại** mọi biến thể. Câu tính toán phải có `sympy`.
- Ưu tiên `HARDER`, `TO_TRUE_FALSE`, `TO_SHORT_ANSWER`, vì kho đang thiếu câu vận dụng và hai loại câu mới của đề 2025.
- **Câu có hình (đồ thị, hình học, sơ đồ): gắn ảnh thật, KHÔNG tả hình bằng lời.** Thêm `"figures": ["media/imageNN.png"]` (đúng tên ảnh được link trong `de.md`, tối đa 4 ảnh). Đề bài giữ nguyên câu chữ gốc kiểu "có đồ thị như hình vẽ"; **tuyệt đối không viết vào đề những gì người làm phải tự đọc từ hình** (ví dụ "nghịch biến trên $(0;2)$"), vì như vậy là lộ đáp án.
- Bảng biến thiên, bảng số liệu: chép thành bảng markdown, mỗi hàng một dòng (không cần ảnh).
- Biến thể của câu có hình: kiểu `REWORD`, `NEW_ANGLE`, `TO_TRUE_FALSE` dùng **cùng ảnh** (ghi lại `figures`) nếu vẫn đúng với hình đó. `NEW_NUMBERS` / `HARDER` làm thay đổi hình thì chuyển sang dạng không cần hình (cho công thức hàm số, bảng biến thiên) hoặc bỏ qua.
- Không đưa tên trường, tên người hay logo vào đề bài.
- **Rải đều đáp án đúng** của các biến thể `SINGLE_CHOICE` qua A, B, C, D. Câu gốc của đề thì giữ nguyên đáp án chính thức.
