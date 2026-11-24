import json

import pytest

from app.domain.latex import needs_repair, repair_latex


def test_repairs_the_real_broken_question():
    # Exactly what a JSON decoder made of "\textColor{black}{^\text{o}}\text{C}" (single backslashes).
    broken = "nhiệt độ $20\textColor{black}{^\text{o}}\text{C}$. Thêm $6$ ca"
    assert "\t" in broken
    assert repair_latex(broken) == r"nhiệt độ $20^\text{o}\text{C}$. Thêm $6$ ca"


@pytest.mark.parametrize(
    ("model_wrote", "expected"),
    [
        (r"$\frac{1}{2}$", r"$\frac{1}{2}$"),
        (r"$\beta = \theta$", r"$\beta = \theta$"),
        (r"$\vec{v}$", r"$\vec{v}$"),
        (r"$\left( \right)$", r"$\left( \right)$"),
        (r"$a \neq b$, $\nabla f$", r"$a \neq b$, $\nabla f$"),
        (r"$\times 10^5$", r"$\times 10^5$"),
        (r"$\color{red} x$", "$x$"),
    ],
)
def test_round_trip_through_lenient_json(model_wrote, expected):
    # Simulate the model emitting single backslashes inside a JSON string.
    raw = '{"s": "' + model_wrote.replace('"', '\\"') + '"}'
    try:
        decoded = json.loads(raw)["s"]
    except json.JSONDecodeError:  # e.g. "\c" or "\l" are invalid escapes; providers then keep them as-is
        decoded = model_wrote
    assert repair_latex(decoded) == expected


def test_real_line_breaks_and_clean_text_are_untouched():
    text = "Dòng 1\nDòng 2: $v = \\omega A$\nnhiệt độ tăng"
    assert repair_latex(text) == text
    assert not needs_repair(text)
    assert repair_latex(None) is None and repair_latex("") == ""


def test_wraps_bare_escaped_set_braces_outside_math():
    assert repair_latex(r"\{1; 3\}") == r"$\{1; 3\}$"
    already_wrapped = r"Cho tập hợp $X = \{1; 5\}, Y = \{1; 3; 5\}$."
    assert repair_latex(already_wrapped) == already_wrapped
    assert not needs_repair(already_wrapped)


def test_heals_physics_dot_pow10_bare_pow10_and_triple_dollar_delimiters():
    from app.domain.latex import heal_broken_math_delimiters, heal_physics_and_vectors

    assert (
        heal_broken_math_delimiters(r"với $$$A_{MN} \$$\neq 0 và $U_{MN}$")
        == r"với $A_{MN} \neq 0$ và $U_{MN}$"
    )
    assert heal_physics_and_vectors("Điện tích q = 1,6.10-19 C và Q = 10-6 C.") == (
        r"Điện tích q = $1{,}6\times 10^{-19}$ C và Q = $10^{-6}$ C."
    )
    assert heal_physics_and_vectors("Cường độ 25.105 (V/m), công 107 J, tổng hợp 2.104 V/m.") == (
        r"Cường độ $25\times 10^{5}$ (V/m), công $10^{7}$ J, tổng hợp $2\times 10^{4}$ V/m."
    )
    assert heal_physics_and_vectors("Tốc độ là x.10-7 rad/s.") == r"Tốc độ là $x\times 10^{-7}$ rad/s."
    # Plain decimal numbers without unit-exponent context stay untouched
    assert heal_physics_and_vectors("Giá trị là 2.104.") == "Giá trị là 2.104."

