# Duyệt câu hỏi bị giữ lại trong kho (agent duyệt)

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/review/out/`. **Không sửa bất kỳ file nào khác** của repo, không chạy `git commit` hoặc `git push`.

Các câu Drive và các câu đã soạn phải qua **gác cổng** trước khi xuất bản. Câu nào gác cổng chưa chắc chắn thì bị giữ lại; khoảng 1.400 câu đang ở tình trạng này. Việc của bạn: **kiểm tra lại từng câu như một giáo viên giỏi**. Câu nào đúng hoặc sửa được thì gác cổng chạy lại và xuất bản; câu hỏng thì loại.

## Quy trình
1. Lấy một lô câu (khoảng 50–100 câu):
   ```
   .venv/Scripts/python scripts/authoring_import.py review --export --limit 80
   ```
   Lệnh tạo `authoring/review/in/batch-xxxxxx.jsonl`. Mỗi dòng gồm:
   - `code`: mã câu;
   - `reasons`: vì sao câu bị giữ;
   - các trường của câu: `skill`, `item_type`, `difficulty`, `stem`, `options`;
   - `answer`: đáp án hiện tại;
   - `solution`: lời giải;
   - `ai_votes`: đáp án do AI giải độc lập;
   - `has_figure`: câu có hình hay không;
   - `source`: số câu và link tới đề gốc trên Drive.
2. Với **mỗi câu**, tự giải lại từ đầu. Mở `source` để xem đề gốc khi câu có hình (`has_figure: true`) hoặc đề có vẻ chép thiếu hay chép sai.
3. Ghi kết luận vào `authoring/review/out/<tên lô>.jsonl`, mỗi câu một dòng (xem mẫu ở `out/_example.jsonl`).
4. Kiểm tra:
   ```
   .venv/Scripts/python scripts/authoring_import.py review --dir authoring/review/out
   ```
   Sửa đến khi hết lỗi. **Không chạy lệnh với `--apply`**.

## Kết luận (`verdict`)
| verdict | Khi nào | Cần ghi |
|---|---|---|
| `OK` | Đề, phương án và đáp án đều đúng | `sympy` nếu là câu tính toán; `note` ngắn |
| `FIX` | Sửa được: đề chép thiếu hoặc sai ký hiệu, đáp án sai, lời giải hỏng, gắn sai dạng | **Chỉ ghi những trường cần sửa** (`stem`, `options`, `answer`, `solution`, `skill`, `difficulty`); thêm `sympy` và `note` (đã sửa gì) |
| `REJECT` | Câu hỏng không cứu được: thiếu dữ kiện, không có đáp án đúng, cần hình mà không có, trùng câu khác | `note` nêu lý do |
| `SKIP` | Chưa chắc, cần người xem | `note` |

## Quy tắc
- **Không tin đáp án sẵn có.** Tự giải lại. Nếu đáp án in trong đề khác với kết quả của AI (`ai_votes`), phải xác định đúng bên nào.
- Câu tính toán (đáp án là số, hoặc phương án đúng là một số) **phải có `sympy`**: biểu thức SymPy cho đúng giá trị của đáp án. Gác cổng tự kiểm bằng SymPy, nên biểu thức sai thì câu vẫn bị giữ.
- Gặp các lỗi chép phổ biến thì sửa bằng `FIX`:
  - mất số mũ (`104` → `10^4`, `m2` → `m^2`);
  - mất dấu âm hoặc phân số;
  - LaTeX hỏng (`\frac` thành ký tự lạ);
  - còn sót "Câu 5:" hay chữ "A." ở đầu phương án;
  - đề lẫn lời giải hoặc lẫn sang câu bên cạnh;
  - còn link hay tên người.
- `skill` phải là mã **dạng** trong `authoring/catalog`. Lý do `TAXONOMY_NOT_SKILL` nghĩa là câu đang gắn ở cấp bài hoặc chương, nên cần chọn đúng dạng.
- Không đổi bản chất câu hỏi. Duyệt là sửa cho đúng, không phải viết câu mới.
