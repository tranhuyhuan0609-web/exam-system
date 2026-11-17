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


def test_the_solution_printed_in_the_file_is_given_to_the_model() -> None:
    from app.infrastructure.ai_solver import SolveRequest, build_prompt

    with_solution = build_prompt(
        SolveRequest(stem_text="Cho P(H)=0,47.", item_type="SHORT_NUMERIC", source_solution="Ta có P(H)=0,47<0,5.")
    )
    assert "Lời giải in sẵn trong file" in with_solution and "Ta có P(H)=0,47<0,5." in with_solution
    assert "Lời giải in sẵn" not in build_prompt(SolveRequest(stem_text="x", item_type="SHORT_NUMERIC"))


def test_options_the_model_left_half_marked_up_are_made_renderable() -> None:
    assert ensure_math_delimiters("u_1 = 2; d = 2.") == "$u_1 = 2; d = 2.$"
    assert (
        ensure_math_delimiters("M(t) = M_0 t - 5e^{-0,1t^2} + C với C là hằng số.")
        == "$M(t) = M_0 t - 5e^{-0,1t^2} + C$ với C là hằng số."
    )
    sentence = "Năng lượng còn lại sau 6 giờ đầu là 197 J"
    assert ensure_math_delimiters(sentence) == sentence
    assert ensure_math_delimiters("$Năng lượng còn lại sau 6 giờ đầu$ là 197 J") == sentence
    assert clean_transcription(r"$-\6$") == "$-6$"
    assert clean_transcription(r"Tính $x$ và $y$ biết $\frac{1}{2}$") == r"Tính $x$ và $y$ biết $\frac{1}{2}$"
