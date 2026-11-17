"""What a model's transcription becomes before it is stored: real newlines, no figure placeholders, maths in `$`."""

from app.infrastructure.ai_solver import clean_transcription, ensure_math_delimiters


def test_literal_newlines_and_figure_tags_are_cleaned_but_latex_commands_survive() -> None:
    raw = r"Cho bảng sau:\n\n| a | b |\n[[FIG_P1_0]] Tính $x \neq y$ và $\nu$."
    cleaned = clean_transcription(raw)
    assert cleaned.startswith("Cho bảng sau:\n\n| a | b |\n")
    assert "[[FIG_" not in cleaned
    assert r"\neq" in cleaned and r"\nu" in cleaned


def test_a_bare_latex_option_is_wrapped_and_a_plain_one_is_not() -> None:
    assert ensure_math_delimiters(r"S = \int_{0}^{2} 3^x \mathrm{d}x") == r"$S = \int_{0}^{2} 3^x \mathrm{d}x$"
    assert ensure_math_delimiters("(-1;3)") == "(-1;3)"
    assert ensure_math_delimiters(r"Giá trị $\pi$") == r"Giá trị $\pi$"
