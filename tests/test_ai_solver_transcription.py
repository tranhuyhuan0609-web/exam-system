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


def test_matrix_double_backslash_and_true_false_words_survive() -> None:
    from app.infrastructure.ai_solver import normalize_true_false

    sys_opt = r"$\left\{\begin{matrix} x+y-1\ge 0\\ 2x-y+4\le 0 \end{matrix}\right.$"
    assert ensure_math_delimiters(sys_opt) == sys_opt
    assert clean_transcription(sys_opt) == sys_opt
    assert r'\"' not in ensure_math_delimiters(r'$A : \text{\"phân số\"}$')
    assert clean_transcription(r'$6\\\text{ cm}$') == r'$6\text{ cm}$'
    assert (
        clean_transcription(r"Cho bảng sau:\na. Hình 1\nb. Hình 2$\ni$) Ý i")
        == "Cho bảng sau:\na. Hình 1\nb. Hình 2\ni) Ý i"
    )
    assert normalize_true_false("a) Sai; b) Đúng; c) Sai; d) Đúng") == {
        "a": False,
        "b": True,
        "c": False,
        "d": True,
    }


def test_decimal_commas_and_single_row_stat_tables_are_preserved() -> None:
    from app.modules.quality.internal.repairer import clean_stem_text

    assert clean_transcription(r"$78,71$ và $2,4$; $\{10; 8; 6\}$") == r"$78{,}71$ và $2{,}4$; $\{10; 8; 6\}$"
    stem = clean_stem_text("Số ôtô đếm được:\n\n| 83 | 74 | 71 | 79 |\n\nPhương sai là")
    assert "| 83 | 74 | 71 | 79 |\n| --- | --- | --- | --- |" in stem
    assert "83; 74" not in stem
    cleaned_freq = clean_stem_text("| Tiền thưởng ($x$) | $2$ | $|$\n| --- | --- | --- |\n| Tần số | $5$ | $n = 5$ |")
    assert "$|$" not in cleaned_freq

    multi_no_sep = clean_stem_text("Bảng số liệu:\n| Vận tốc | 60 | 62 |\n| Tần số | 2 | 3 |")
    assert "| Vận tốc | 60 | 62 |\n| --- | --- | --- |\n| Tần số | 2 | 3 |" in multi_no_sep

    colspan_header = clean_stem_text(
        "Bảng:\n| Nhóm | Số máy | Sản xuất |\n"
        "| :---: | :---: | :---: | :---: |\n"
        "| | | Loại I | Loại II |\n"
        "| A | 10 | 2 | 2 |"
    )
    first_row = [ln for ln in colspan_header.splitlines() if ln.startswith("| Nhóm")][0]
    assert first_row.count("|") == 5


def test_gemini_missing_parts_does_not_crash_read_many() -> None:
    import asyncio

    import httpx

    from app.config import Settings
    from app.infrastructure.ai_solver import AiSolver, ReadItem

    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"role": "model"}, "finishReason": "MAX_TOKENS"}]},
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": '{"items": [{"index": 0, "stem_latex": "Cho $x=1$."}]}'}],
                        }
                    }
                ]
            },
        )

    settings = Settings(gemini_api_key="test-key", gemini_models="m1,m2", gemini_extract_models="m1,m2")
    solver = AiSolver(settings=settings, transport=httpx.MockTransport(handler))
    item = ReadItem(index=0, item_type="SINGLE_CHOICE", stem_text="Cho x=1", option_count=4, image_png=b"png")
    result = asyncio.run(solver.read_many([item]))
    assert calls == 2
    assert result[0][0]["stem_latex"] == "Cho $x=1$."


def test_digits_agree_and_essay_mcq_rubric_guards() -> None:
    from app.infrastructure.ai_solver import answer_schema_for, digits_agree

    assert digits_agree("(SGK-KNTT 11-Tập 1) a) Chia cho 5 dư 1.", "a) Chia cho 5 dư 1.")
    assert digits_agree("[Mức độ 2] Bảng số liệu:\n| 3 | 4 |\n| --- | --- |", "Bảng số liệu:\n| 3 | 4 |\n| --- | --- |")
    assert digits_agree("Tính quãng đường?\nĐáp án: 1 2 , 5", "Tính quãng đường?")
    assert digits_agree("(TN 2013). Dao động với biên độ A.", "Dao động với biên độ $A$.")
    assert digits_agree("Khi tà0ng chiê(cid:28)u dà(cid:8)i 4 lần", "Khi tăng chiều dài lên 4 lần")
    assert digits_agree("Cho hàm số y = .\n-x+1", r"Cho hàm số $y = \frac{2x+1}{-x+1}$.")
    assert digits_agree(
        "Một vật có độ dài quỹ đạo L = 10 cm; tốc độ góc . Vận tốc cực đại bằng bao nhiêu?\nĐáp số: 25",
        (
            r"Một vật có độ dài quỹ đạo $L = 10\text{ cm}$; tốc độ góc $\omega = 5\text{ rad/s}$. "
            "Vận tốc cực đại bằng bao nhiêu?"
        ),
    )
    assert not digits_agree("Cho 5 số liệu.", "Cho 7 số liệu.")
    assert answer_schema_for("ESSAY", "Chọn D") is None
    assert answer_schema_for("ESSAY", "Chọn đáp án C.") is None
    assert answer_schema_for("ESSAY", "C") is None




