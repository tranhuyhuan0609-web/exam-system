"""Third-party branding is removed from harvested question text, math is left alone."""

from __future__ import annotations

import pytest

from app.domain.third_party_scrub import scrub_options, scrub_third_party


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Cho hàm số $y=x^3-3x$. TikTok @thptqg2025", "Cho hàm số $y=x^3-3x$."),
        ("(Sở GD&ĐT Hà Tĩnh – 2025) Cho hình chóp $S.ABCD$.", "Cho hình chóp $S.ABCD$."),
        ("Câu 5: [Chuyên Vinh L1] Tính $\\int_0^1 x\\,dx$.", "Câu 5: Tính $\\int_0^1 x\\,dx$."),
        ("Tìm cực trị của hàm số (Đề thi thử THPT Quế Võ 1 lần 2).", "Tìm cực trị của hàm số"),
        ("Lời giải\nChọn B.\nNhóm Word Toán THPT\nSĐT: 0912 345 678", "Lời giải\nChọn B."),
        ("Xem thêm tại https://thuvienhoclieu.com/de-thi nhé", "Xem thêm tại nhé"),
        ("Liên hệ zalo 0987654321 để lấy file", "Liên hệ zalo để lấy file"),
        ("Facebook: Toán Thầy X\nĐáp án: $\\frac{1}{2}$", "Đáp án: $\\frac{1}{2}$"),
    ],
)
def test_marks_are_removed(raw: str, clean: str) -> None:
    assert scrub_third_party(raw) == clean


@pytest.mark.parametrize(
    "text",
    [
        "Giải phương trình $(x-1)(x+2)=0$ (với $x>0$).",
        "Cho tam giác $ABC$ (vuông tại $A$) có $AB=3$.",
        "Một vật dao động với chu kì $T = 2\\pi\\sqrt{\\frac{m}{k}}$ (s).",
        "Số $0{,}1234567891$ gần đúng bằng bao nhiêu?",
        "Năm 2025 dân số tăng 1,2%. Tính dân số năm 2030.",
    ],
)
def test_math_and_ordinary_text_untouched(text: str) -> None:
    assert scrub_third_party(text) == text


def test_none_and_options() -> None:
    assert scrub_third_party(None) is None
    assert scrub_options(["$x=1$", "$x=2$ @thptqg2025"]) == ("$x=1$", "$x=2$")


def test_made_up_image_links_are_removed() -> None:
    from app.domain.third_party_scrub import strip_fake_image_links

    stem = (
        "Cho hàm số $y = f(x)$ có đồ thị như hình vẽ.\n\n$![](https://lh3.googleusercontent.com/d/1-0_P11_2)$\n\n"
        "Giá trị lớn nhất bằng"
    )
    assert strip_fake_image_links(stem) == "Cho hàm số $y = f(x)$ có đồ thị như hình vẽ.\n\nGiá trị lớn nhất bằng"
    assert strip_fake_image_links("Xem ![Đồ thị](https://i.imgur.com/3Q5zW5p.png) bên dưới.") == "Xem bên dưới."
    kept = r"Tính $\int_0^1 f(x)\,dx$ với $[a](b)$."
    assert strip_fake_image_links(kept) == kept
    assert strip_fake_image_links(None) is None


def test_flow2_heal_drops_wrapped_fake_image_and_lone_dollar_lines() -> None:
    from app.modules.quality.internal.repairer import clean_stem_text

    wrapped = "Như hình vẽ.\n\n$![](https://lh3.googleusercontent.com/d/1-0_P11_2)$\n\nGiá trị lớn nhất bằng"
    assert "$" not in clean_stem_text(wrapped)
    assert clean_stem_text("Như hình vẽ.\n\n$\n$\n\nGiá trị lớn nhất bằng") == "Như hình vẽ.\n\nGiá trị lớn nhất bằng"
    display = r"Tính $$\int_0^1 x\,dx$$ và $a+b$."
    assert clean_stem_text(display) == display
