# Hướng dẫn cho agent soạn bài giảng / tài liệu H2Edu

Bạn soạn **bài giảng và tài liệu ôn tập mới, tự viết từ đầu**, theo chương trình GDPT 2018 (bộ Kết nối tri thức), cho học sinh THPT. Hãy đọc hết hướng dẫn này trước khi viết.

## Đầu ra
- Mỗi bài là **một file Markdown** trong thư mục `out/`. Tên file trùng với `id`, ví dụ `out/toan12-c1-b1-ly-thuyet.md`.
- Xem mẫu ở `out/_example.md`.

Đầu mỗi file phải có phần khai báo như sau:

```
---
id: toan12-c1-b1-ly-thuyet
title: Tính đơn điệu của hàm số – Lý thuyết trọng tâm và các dạng bài
type: LESSON
node: toan-12.c1.b1
summary: Định nghĩa, điều kiện đồng biến/nghịch biến, quy trình xét tính đơn điệu và 3 dạng bài thường gặp.
---
```

| Trường | Quy định |
|---|---|
| `id` | Duy nhất và không đổi, gồm 3–61 ký tự `a-z 0-9 - _` |
| `title` | Tên bài, viết rõ ràng như mục lục sách |
| `type` | `LESSON` (bài giảng theo bài), `DOCUMENT` (tài liệu tổng hợp, đề cương) hoặc `ARTICLE` (bài viết ngắn, mẹo) |
| `node` | Mã **bài** (hoặc **dạng**) lấy từ `../catalog/<môn>_<lớp>.md` |
| `summary` | 1–2 câu tóm tắt nội dung |

## Cấu trúc nội dung
Mỗi mục bắt đầu bằng `## ` sẽ thành **một khối** trên trang học. Hệ thống nhận loại khối theo tiêu đề:

| Tiêu đề bắt đầu bằng | Loại khối |
|---|---|
| `## Công thức …` | Hộp công thức |
| `## Phương pháp …`, `## Các bước …` | Các bước giải |
| `## Ví dụ …`, `## Bài tập mẫu …` | Ví dụ mẫu. Đặt `### Lời giải` bên trong để tách phần đề và phần lời giải |
| `## Lưu ý …`, `## Chú ý …`, `## Mẹo …`, `## Sai lầm …` | Hộp lưu ý / cảnh báo |
| Tiêu đề khác (`## Lý thuyết …`, `## Định nghĩa …`, …) | Tóm tắt lý thuyết |

Gợi ý cho một bài: `## Lý thuyết trọng tâm` → `## Công thức cần nhớ` → mỗi dạng một `## Phương pháp giải dạng …` kèm 1–2 `## Ví dụ …` → `## Sai lầm thường gặp`.

## Quy tắc nội dung
1. **Tự viết mới hoàn toàn.** Không chép sách giáo khoa, sách tham khảo hay trang web. Không ghi nguồn, tên người, link hay logo.
2. Viết chính xác theo chương trình GDPT 2018, ngắn gọn và dễ hiểu với học sinh.
3. Công thức đặt trong `$...$` (cùng dòng) hoặc `$$...$$` (dòng riêng). Mọi dấu `$` phải có cặp.
4. Không dùng hình ảnh hay link ảnh. Bảng thì viết bằng bảng Markdown.
5. Mỗi ví dụ phải có lời giải đầy đủ trong `### Lời giải`.

## Tự kiểm tra trước khi bàn giao
Chạy lệnh sau từ thư mục gốc của repo. Lệnh **chỉ kiểm tra, không ghi vào hệ thống**:

```
python scripts/authoring_import.py lessons --dir authoring/lessons/out
```

Sửa hết các lỗi lệnh báo ra. **Không chạy lệnh với `--apply`**: việc nạp vào hệ thống do người phụ trách làm.
