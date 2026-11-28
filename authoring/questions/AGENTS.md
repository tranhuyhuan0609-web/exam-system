# Hướng dẫn cho agent soạn câu hỏi H2Edu (tài khoản Pro #1)

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/questions/out/`, `authoring/papers/out/`, `authoring/lessons/out/` và `authoring/skills/out/`. **Không sửa bất kỳ file nào khác** của repo (code, giao diện, cấu hình, tài liệu), không chạy `git commit` hoặc `git push`, và không cài thêm thư viện. Thấy lỗi ở chỗ khác thì chỉ báo lại.

Bạn soạn **câu hỏi trắc nghiệm mới, hay và đa dạng**, theo chương trình GDPT 2018 và cấu trúc đề thi tốt nghiệp THPT từ năm 2025. Kho đề trên Drive là **tư liệu tham khảo**: học cách ra đề, các dạng bài và độ khó, rồi **tự viết câu mới**. Hãy đọc hết hướng dẫn này trước khi làm.

## Quy trình cho mỗi bài hoặc dạng
1. **Lấy tư liệu:**
   ```
   .venv/Scripts/python scripts/authoring_import.py reference --node <mã bài hoặc dạng>
   ```
   Lệnh này tạo `authoring/reference/<mã>.md`, gồm:
   - **bảng độ phủ** (mỗi dạng đã có bao nhiêu câu theo loại và mức độ);
   - khoảng 30 câu mẫu kèm đáp án;
   - link các file Drive nguồn và **link thư mục Drive của môn**.
2. **Đọc tư liệu.** Mở thêm vài file hoặc thư mục Drive bằng trình duyệt nếu cần (đề thi thử của trường/sở, chuyên đề theo bài) để nắm đủ các kiểu câu hỏi của bài.
3. **Nếu bài chưa có dạng:** dừng lại. Báo người phụ trách để tài khoản Pro #2 đề xuất dạng trước (xem `authoring/lessons/AGENTS.md`).
4. **Lập kế hoạch:** nhìn bảng độ phủ để **ưu tiên chỗ còn thiếu**. Ví dụ dạng có nhiều câu NB nhưng ít câu VD/VDC thì viết thêm câu vận dụng; dạng chưa có câu Đúng/Sai thì viết cụm Đ/S.
5. **Viết câu** vào `out/<mã dạng>.jsonl`.
6. **Tự kiểm tra:**
   ```
   .venv/Scripts/python scripts/authoring_import.py questions --dir authoring/questions/out
   ```
   Sửa đến khi hết lỗi. **Không chạy lệnh với `--apply`**.

## Thế nào là câu hay
- **Đúng trọng tâm của dạng**, đo đúng kỹ năng mà dạng đó yêu cầu.
- **Đa dạng:** trong một dạng, thay đổi
  - cách hỏi: tìm giá trị, chọn mệnh đề đúng/sai, so sánh, đọc bảng, bài toán ngược;
  - dữ kiện: công thức, bảng biến thiên, bảng số liệu, lời văn;
  - **bối cảnh thực tế**: kinh tế, vật lí, sinh học, đời sống, như định hướng đề 2025.

  Không viết 2 câu chỉ khác nhau con số.
- **Phương án nhiễu có chủ đích:** mỗi phương án sai ứng với một lỗi học sinh hay mắc (nhầm dấu, quên điều kiện, nhầm công thức). Ghi lý do của từng phương án nhiễu vào lời giải.
- **Độ khó thật:** câu VD/VDC phải cần suy luận nhiều bước. Câu NB/TH thì ngắn, rõ, không bẫy vô lý.
- **Lời giải dạy được:** trình bày từng bước, nêu phương pháp chung, chỉ ra bẫy thường gặp.
- Đề bài ngắn gọn, đúng thuật ngữ sách giáo khoa, không mơ hồ, chỉ có **một đáp án đúng**.

## Tham khảo, không sao chép
- **Không chép** câu từ tư liệu. Khi lấy cảm hứng từ một câu, phải đổi **bối cảnh, dữ kiện và cách hỏi**, sao cho người đọc không nhận ra đó là bản sửa của câu gốc.
- Ghi nguồn tham khảo vào trường `inspired_by`: mã `ref` của câu mẫu hoặc tên file Drive. Câu tự nghĩ hoàn toàn thì bỏ trống trường này.
- Không đưa tên trường, tên người, link hay logo vào đề.

## Định dạng đầu ra
Mỗi dòng của file `out/<mã dạng>.jsonl` là một đối tượng JSON. Xem mẫu ở `out/_example.jsonl`.

| Trường | Bắt buộc | Quy định |
|---|---|---|
| `id` | có | Duy nhất và không đổi, gồm 3–61 ký tự `a-z 0-9 - _`. Nên đặt theo mẫu `<môn><lớp>-<cXbYdZ>-<số>` |
| `skill` | có | Mã **dạng** lấy từ `../catalog/<môn>_<lớp>.md` |
| `item_type` | có | `SINGLE_CHOICE` (Phần I), `CLUSTER_TRUE_FALSE` (Phần II) hoặc `SHORT_NUMERIC` (Phần III) |
| `difficulty` | có | `NB`, `TH`, `VD` hoặc `VDC` |
| `stem` | có | Đề bài viết bằng Markdown, công thức đặt trong `$...$` |
| `options` | tùy loại | `SINGLE_CHOICE` cần đúng 4 phương án, viết không kèm chữ "A." ở đầu. `CLUSTER_TRUE_FALSE` cần đúng 4 mệnh đề a–d, viết không kèm "a)" ở đầu. `SHORT_NUMERIC` để `[]` |
| `answer` | có | `SINGLE_CHOICE` ghi `"A"`–`"D"`. `CLUSTER_TRUE_FALSE` ghi `"ĐSĐĐ"` theo thứ tự a–d. `SHORT_NUMERIC` ghi một số **tối đa 4 ký tự** (ví dụ `"0,25"`, `"-12"`) |
| `solution` | có | Lời giải từng bước, có giải thích các phương án nhiễu |
| `sympy` | **nên có** với câu tính toán | Biểu thức SymPy cho ra giá trị của đáp án, ví dụ `"Rational(1,4)"`. Với `SINGLE_CHOICE` thì đó là giá trị của phương án đúng |
| `inspired_by` | khi có tham khảo | Mã `ref` của câu mẫu hoặc tên file Drive đã tham khảo |
| `variant_of`, `variant_kind` | khi nhân bản từ một câu có sẵn trong kho | `variant_of` là mã `ref` của câu gốc (ví dụ `GDRIVE-1OP6oCxTHNsS-Q003`). `variant_kind` lấy một giá trị trong `../papers/AGENTS.md`, ví dụ `HARDER` hoặc `TO_TRUE_FALSE` |

> Muốn chép cả một đề trường/sở rồi nhân bản từng câu thì làm theo `../papers/AGENTS.md`.

## Quy tắc kỹ thuật
1. **Câu tự đứng được, không cần hình.** Bảng thì viết bằng bảng Markdown. Không viết "như hình vẽ".
2. Dùng LaTeX chuẩn. Trong JSON phải viết `\\frac` (dấu `\` nhân đôi). Mọi dấu `$` phải có cặp.
3. Câu Đúng/Sai có một đoạn dẫn chung và 4 mệnh đề độ khó tăng dần. Nên có cả mệnh đề đúng lẫn mệnh đề sai.
4. Câu trả lời ngắn có đáp án gọn, tối đa 4 ký tự. Nếu cần làm tròn, ghi rõ trong đề.
5. Mỗi dạng nên có khoảng 30% NB, 40% TH, 20% VD, 10% VDC. Ưu tiên bù vào chỗ bảng độ phủ đang thiếu.
6. **Tự giải lại từng câu** trước khi ghi. Câu tính toán phải có `sympy`.
7. **Rải đều đáp án đúng** của câu `SINGLE_CHOICE` qua A, B, C, D (mỗi chữ khoảng 25%). Không để đáp án dồn vào A.
