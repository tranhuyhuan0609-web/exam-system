# Hướng dẫn cho agent soạn câu hỏi H2Edu

Bạn soạn **câu hỏi trắc nghiệm mới, tự viết từ đầu**, theo chương trình GDPT 2018 và cấu trúc đề thi tốt nghiệp THPT từ năm 2025. Hãy đọc hết hướng dẫn này trước khi viết.

## Đầu ra
- Ghi vào thư mục `out/`, mỗi file một dạng (một mã `skill`), tên file đặt theo mã đó, ví dụ `out/toan-12.c1.b1.d2.jsonl`.
- **Mỗi dòng là một đối tượng JSON** (định dạng JSON Lines), mã hóa UTF-8, không có dấu phẩy giữa các dòng.
- Xem mẫu ở `out/_example.jsonl`.

```json
{"id": "toan12-c1b1d2-001", "skill": "toan-12.c1.b1.d2", "item_type": "SINGLE_CHOICE", "difficulty": "TH",
 "stem": "Hàm số $y = x^3 - 3x$ nghịch biến trên khoảng nào dưới đây?",
 "options": ["$(-\\infty; -1)$", "$(-1; 1)$", "$(1; +\\infty)$", "$(-\\infty; +\\infty)$"],
 "answer": "B", "solution": "Ta có $y' = 3x^2 - 3$ ...", "sympy": null}
```

| Trường | Bắt buộc | Quy định |
|---|---|---|
| `id` | có | Duy nhất và không đổi, gồm 3–61 ký tự `a-z 0-9 - _`. Nên đặt theo mẫu `<môn><lớp>-<cXbYdZ>-<số>` |
| `skill` | có | Mã **dạng** lấy từ `../catalog/<môn>_<lớp>.md`. Môn nào chưa có dạng thì dùng mã **bài** |
| `item_type` | có | `SINGLE_CHOICE` (Phần I), `CLUSTER_TRUE_FALSE` (Phần II) hoặc `SHORT_NUMERIC` (Phần III) |
| `difficulty` | có | `NB`, `TH`, `VD` hoặc `VDC` |
| `stem` | có | Đề bài viết bằng Markdown, công thức đặt trong `$...$` |
| `options` | tùy loại | `SINGLE_CHOICE` cần đúng 4 phương án, viết **không kèm chữ A., B.** ở đầu. `CLUSTER_TRUE_FALSE` cần đúng 4 mệnh đề a–d, viết **không kèm a), b)** ở đầu. `SHORT_NUMERIC` để `[]` |
| `answer` | có | `SINGLE_CHOICE` ghi `"A"`–`"D"`. `CLUSTER_TRUE_FALSE` ghi `"ĐSĐĐ"` theo thứ tự a–d. `SHORT_NUMERIC` ghi một số **tối đa 4 ký tự**, kể cả dấu `-` và dấu `,` (ví dụ `"0,25"`, `"-12"`, `"3,5"`) |
| `solution` | có | Lời giải từng bước, đủ để học sinh tự hiểu |
| `sympy` | **nên có** với câu tính toán | Biểu thức SymPy cho ra **giá trị của đáp án**, ví dụ `"Rational(1,4)"` hoặc `"sqrt(2)/2"`. Với `SINGLE_CHOICE` thì đó là giá trị của phương án đúng. Câu lý thuyết để `null` |

## Quy tắc nội dung
1. **Tự viết mới hoàn toàn.** Không chép và không viết lại câu từ sách, đề thi hay trang web nào. Không ghi nguồn, tên trường, tên người, link hay logo.
2. Mỗi câu chỉ có **một đáp án đúng**. Ba phương án nhiễu phải hợp lý, tức là sai theo những lỗi học sinh hay mắc.
3. **Câu tự đứng được, không cần hình.** Không viết "như hình vẽ". Bảng biến thiên hoặc bảng số liệu thì viết bằng bảng Markdown hoặc mô tả bằng lời.
4. Dùng LaTeX đúng chuẩn: `\frac`, `\sqrt`, `\infty`. Trong JSON phải viết `\\frac` (dấu `\` nhân đôi). Mọi dấu `$` phải có cặp.
5. Câu Đúng/Sai (Phần II) có một đoạn dẫn chung và 4 mệnh đề độ khó tăng dần (NB → VDC). Nên có cả mệnh đề đúng lẫn mệnh đề sai.
6. Câu trả lời ngắn (Phần III) có đáp án là một số gọn, tối đa 4 ký tự. Nếu cần làm tròn, ghi rõ trong đề, ví dụ "làm tròn đến hàng phần trăm".
7. Phân bố mức độ gợi ý cho mỗi dạng: khoảng 30% NB, 40% TH, 20% VD, 10% VDC.
8. **Tự giải lại từng câu** trước khi ghi. Với câu tính toán, ghi `sympy` để hệ thống tự kiểm chứng đáp án.

## Tự kiểm tra trước khi bàn giao
Chạy lệnh sau từ thư mục gốc của repo. Lệnh **chỉ kiểm tra, không ghi vào hệ thống**:

```
python scripts/authoring_import.py questions --dir authoring/questions/out
```

Sửa hết các lỗi lệnh báo ra. **Không chạy lệnh với `--apply`**: việc nạp vào hệ thống do người phụ trách làm.
