---
id: toan12-c1-b1-example
title: Tính đơn điệu của hàm số – Lý thuyết trọng tâm (bài mẫu)
type: LESSON
node: toan-12.c1.b1
summary: Định nghĩa đồng biến, nghịch biến; điều kiện theo dấu đạo hàm và quy trình xét tính đơn điệu.
---

## Lý thuyết trọng tâm

Cho hàm số $y = f(x)$ xác định trên khoảng $K$.

- $f$ **đồng biến** trên $K$ nếu với mọi $x_1 < x_2$ thuộc $K$ thì $f(x_1) < f(x_2)$.
- $f$ **nghịch biến** trên $K$ nếu với mọi $x_1 < x_2$ thuộc $K$ thì $f(x_1) > f(x_2)$.

## Công thức cần nhớ

Nếu $f'(x) > 0$ với mọi $x \in K$ thì $f$ đồng biến trên $K$; nếu $f'(x) < 0$ với mọi $x \in K$ thì $f$ nghịch biến trên $K$. Kết luận vẫn đúng khi $f'(x) = 0$ tại hữu hạn điểm của $K$.

## Phương pháp xét tính đơn điệu

1. Tìm tập xác định $D$.
2. Tính $f'(x)$, tìm các điểm làm $f'(x) = 0$ hoặc $f'(x)$ không xác định.
3. Lập bảng xét dấu $f'(x)$.
4. Kết luận các khoảng đồng biến, nghịch biến.

## Ví dụ 1

Tìm các khoảng đơn điệu của hàm số $y = x^3 - 3x + 2$.

### Lời giải

$D = \mathbb{R}$, $y' = 3x^2 - 3 = 0 \Leftrightarrow x = \pm 1$. Ta có $y' > 0$ trên $(-\infty; -1)$ và $(1; +\infty)$, $y' < 0$ trên $(-1; 1)$. Vậy hàm số đồng biến trên $(-\infty; -1)$ và $(1; +\infty)$, nghịch biến trên $(-1; 1)$.

## Sai lầm thường gặp

Không được kết luận "hàm số đồng biến trên $(-\infty; -1) \cup (1; +\infty)$". Phải viết riêng từng khoảng.
