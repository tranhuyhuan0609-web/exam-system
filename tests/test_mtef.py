"""MathType equations (MTEF v5) decoded to LaTeX: app/modules/parsers/internal/mtef.py, from hand-built records."""

from __future__ import annotations

import struct

from app.modules.parsers.internal.mtef import MtefError, TexSource, _Latex, _tidy, parse_mtef

HEADER = bytes([5, 1, 0, 7, 4]) + b"DSMT7\x00" + bytes([1])


def char(c: str, typeface: int = 3, options: int = 0, embell: int | None = None) -> bytes:
    out = bytes([2, options | (0x01 if embell else 0), typeface + 128]) + struct.pack("<H", ord(c))
    if embell:
        out += bytes([6, 0, embell, 0])
    return out


def line(*objs: bytes) -> bytes:
    return bytes([1, 0]) + b"".join(objs) + b"\x00"


def tmpl(selector: int, variation: int, *subs: bytes) -> bytes:
    return bytes([3, 0, selector, variation, 0]) + b"".join(subs) + b"\x00"


def latex(body: bytes) -> str:
    """Spaces dropped: they never change how LaTeX typesets these formulas."""
    items = parse_mtef(HEADER + body)
    return _tidy(_Latex().items(items)).replace(" ", "")


def test_fraction_root_scripts_and_fences() -> None:
    frac = tmpl(11, 0, line(char("x"), char("+"), char("2", 8)), line(char("x"), char("\u2212"), char("1", 8)))
    assert latex(line(char("y"), char("="), frac)) == r"y=\frac{x+2}{x-1}"
    root = tmpl(10, 0, line(char("x")), bytes([1, 1]))  # sqrt, empty index line
    assert latex(line(root)) == r"\sqrt{x}"
    sup = tmpl(28, 0, bytes([1, 1]), line(char("3", 8)))
    assert latex(line(char("x"), sup)) == "x^{3}"
    paren = tmpl(1, 3, line(char("1", 8), char(";"), char("2", 8)), char("("), char(")"))
    assert latex(line(char("A"), paren)) == r"A\left(1;2\right)"


def test_greek_symbols_functions_and_vectors() -> None:
    body = line(
        char("c", 2), char("o", 2), char("s", 2), char("x"), char("="), char("\u03c0", 4), char("\u2265"),
        char("a", embell=24),
    )  # fmt: skip
    assert latex(body) == r"\cosx=\pi\ge\overrightarrow{a}"


def test_absolute_value_bars_and_reals() -> None:
    bars = tmpl(4, 3, line(char("x")), char("\uec07", 11), char("\uec08", 11))
    assert latex(line(bars, char("\u2208"), char("\u211d", 6))) == r"\left|x\right|\in\mathbb{R}"


def test_tex_input_source_wins() -> None:
    tex = b"TeX Input Language\x00y=\\frac{1}{x}\x00"
    items = parse_mtef(HEADER + bytes([102, len(tex)]) + tex + line(char("z")))
    assert any(isinstance(x, TexSource) and x.latex == r"y=\frac{1}{x}" for x in items)


def test_unknown_constructs_are_refused_not_guessed() -> None:
    private = line(char("\ue123", 11))
    try:
        latex(private)
    except MtefError:
        pass
    else:  # pragma: no cover
        raise AssertionError("a private MathType character must not be guessed")
    try:
        latex(line(tmpl(99, 0, line(char("x")))))
    except MtefError:
        pass
    else:  # pragma: no cover
        raise AssertionError("an unknown template must not be guessed")
