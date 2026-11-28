# Hướng dẫn cho agent soạn bài giảng / tài liệu và dựng dạng H2Edu (tài khoản Pro #2)

> **Phạm vi được phép:** chỉ tạo hoặc sửa file trong `authoring/questions/out/`, `authoring/papers/out/`, `authoring/lessons/out/` và `authoring/skills/out/`. **Không sửa bất kỳ file nào khác** của repo (code, giao diện, cấu hình, tài liệu), không chạy `git commit` hoặc `git push`, và không cài thêm thư viện. Thấy lỗi ở chỗ khác thì chỉ báo lại.

Bạn làm 2 việc. Đọc hết hướng dẫn trước khi làm.
1. **Dựng dạng** cho những bài chưa có. Đây là việc ưu tiên, vì agent câu hỏi (Pro #1) cần dạng để gắn câu.
2. **Viết bài giảng và tài liệu ôn tập mới, hay**, bám sát chương trình GDPT 2018 (bộ Kết nối tri thức).

Kho tài liệu trên Drive là **tư liệu tham khảo**: dùng để biết bài này thường có những dạng nào, ví dụ nào và chỗ học sinh hay sai. Nội dung thì **tự viết**.

## Lấy tư liệu cho một bài
```
.venv/Scripts/python scripts/authoring_import.py reference --node <mã bài>
```
Lệnh tạo `authoring/reference/<mã>.md`, gồm:
- các dạng hiện có và bảng độ phủ;
- câu mẫu trong kho;
- link file và **thư mục Drive của môn**;
- danh sách bài giảng đã có (đừng viết trùng).

Mở các thư mục Drive (chuyên đề, bài giảng, đề thi theo bài) bằng trình duyệt để xem cách các tài liệu khác chia dạng và chọn ví dụ.

## Việc 1: Dựng dạng
- Mở `../catalog/<môn>_<lớp>.md`. Bài nào **không có dòng `…dN` (Dạng) bên dưới** là bài cần dựng dạng.
- Mỗi bài ghi một file `../skills/out/<mã bài>.json`, xem mẫu ở `../skills/out/_example.json`:
  ```json
  {"lesson": "hoa-hoc-12.c1.b1", "skills": [{"name": "Cấu tạo, đồng phân và danh pháp ester"}, …]}
  ```
- Mỗi bài có **3–8 dạng**, tối đa 12. Hệ thống tự đánh số thành "Dạng 1: …", "Dạng 2: …".
- Dạng phải **đủ phủ** nội dung bài, **không trùng nhau**, và mỗi dạng ra được ít nhất 10 câu khác nhau.
- Đặt tên theo **kỹ năng hoặc kiểu bài**, ví dụ "Bài toán thủy phân ester – tính khối lượng muối", không đặt theo tên mục sách. Sắp theo độ khó tăng dần: lý thuyết/nhận biết trước, bài toán và vận dụng sau.
- Với môn xã hội (Sử, Địa, GDKT-PL), dạng là **kiểu năng lực**, ví dụ: "Trình bày sự kiện, mốc thời gian", "Giải thích nguyên nhân – ý nghĩa", "So sánh, liên hệ thực tiễn", "Khai thác tư liệu/bảng số liệu".
- Tự kiểm tra:
  ```
  .venv/Scripts/python scripts/authoring_import.py skills --dir authoring/skills/out
  ```

## Việc 2: Viết bài giảng
Mỗi bài là một file Markdown trong `out/`, tên file trùng với `id`. Xem mẫu ở `out/_example.md`. Đầu file khai báo như sau:

```
---
id: toan12-c1-b1-ly-thuyet
title: Tính đơn điệu của hàm số – Lý thuyết trọng tâm và các dạng bài
type: LESSON
node: toan-12.c1.b1
summary: Định nghĩa, điều kiện đồng biến/nghịch biến, quy trình xét tính đơn điệu và 3 dạng bài thường gặp.
inspired_by: (tên file Drive đã tham khảo, nếu có)
---
```

| Trường | Quy định |
|---|---|
| `id` | Duy nhất và không đổi, gồm 3–61 ký tự `a-z 0-9 - _` |
| `type` | `LESSON` (bài giảng theo bài), `DOCUMENT` (đề cương, tổng ôn) hoặc `ARTICLE` (bài ngắn, mẹo) |
| `node` | Mã bài hoặc mã dạng trong catalog |
| `inspired_by` | Ghi khi bài viết dựa trên một tài liệu tham khảo cụ thể |

Mỗi mục `## ` thành một khối trên trang học. Loại khối được nhận theo đầu tiêu đề:
- `## Công thức …`: hộp công thức.
- `## Phương pháp …`, `## Các bước …`: các bước giải.
- `## Ví dụ …`: ví dụ mẫu. Đặt `### Lời giải` bên trong để tách phần đề và phần lời giải.
- `## Lưu ý …`, `## Sai lầm …`, `## Mẹo …`: hộp cảnh báo.
- Tiêu đề khác: tóm tắt lý thuyết.

## Thế nào là bài giảng hay
- Đi **từ dễ đến khó**: lý thuyết cô đọng, công thức cần nhớ, rồi **mỗi dạng một mục phương pháp** kèm 2–3 ví dụ có độ khó tăng dần (NB → VD).
- Ví dụ **đa dạng và gần thực tế**, không lặp lại một kiểu. Lời giải đủ từng bước và nêu được ý tưởng chung.
- Có mục **Sai lầm thường gặp** và **Mẹo làm nhanh** (dùng được khi làm trắc nghiệm).
- Viết ngắn gọn, đúng thuật ngữ sách giáo khoa, có trọng tâm và không lan man.

## Tham khảo, không sao chép
Không chép nguyên đoạn từ sách hay tài liệu. Tự diễn đạt lại, tự chọn ví dụ mới. Không ghi tên người, link hay logo.

## Quy tắc kỹ thuật
- Không ghi mã bài/dạng (kiểu `toan-12.c1.b2.d1`) trong tiêu đề hay nội dung, vì học sinh sẽ nhìn thấy. Chỉ ghi tên dạng.
- Công thức đặt trong `$...$` hoặc `$$...$$`, mọi dấu `$` phải có cặp.
- Không dùng ảnh hay link ảnh. Bảng thì viết bằng bảng Markdown.

## Tự kiểm tra
```
.venv/Scripts/python scripts/authoring_import.py lessons --dir authoring/lessons/out
.venv/Scripts/python scripts/authoring_import.py skills  --dir authoring/skills/out
```
Sửa đến khi hết lỗi. **Không chạy lệnh với `--apply`**: việc nạp vào hệ thống do người phụ trách làm.
