"""MathType equations (MTEF v5, the `Equation Native` stream of a Word OLE object) as LaTeX, no AI.

Most Vietnamese exam papers type their formulas with MathType. pandoc only sees the equation's WMF preview picture,
so a reader had to look at page images. The equation itself is stored in the OLE object as MTEF bytes (MathType
Equation Format, Design Science); this module decodes MTEF v5 (MathType 5-7, `Equation.DSMT4`) into LaTeX.

`mtef_to_latex(ole_bytes)` returns the LaTeX of one equation, or None when the object is not MTEF v5 or holds a
construct this reader does not know: the caller then keeps a marker so the formula is read off the page image
instead. Wrong LaTeX is worse than none, so anything unknown gives None rather than a guess.

Record layout (MTEF v5): a header (version 5, platform, product, versions, application key, options), then records
tagged by one byte: END 0, LINE 1, CHAR 2, TMPL 3, PILE 4, MATRIX 5, EMBELL 6, RULER 7, FONT_STYLE_DEF 8, SIZE 9,
FULL..SUBSYM 10-14, COLOR 15, COLOR_DEF 16, FONT_DEF 17, EQN_PREFS 18, ENCODING_DEF 19, future records >= 100.
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from dataclasses import dataclass, field

# record tags
END, LINE, CHAR, TMPL, PILE, MATRIX, EMBELL, RULER = 0, 1, 2, 3, 4, 5, 6, 7
FONT_STYLE_DEF, SIZE, FULL, SUB, SUB2, SYM, SUBSYM, COLOR, COLOR_DEF, FONT_DEF, EQN_PREFS, ENCODING_DEF = range(8, 20)

# option bits
OPT_NUDGE = 0x08
OPT_CHAR_EMBELL = 0x01
OPT_CHAR_FUNC_START = 0x02
OPT_CHAR_ENC_CHAR_8 = 0x04
OPT_CHAR_ENC_CHAR_16 = 0x10
OPT_CHAR_ENC_NO_MTCODE = 0x20
OPT_LINE_NULL = 0x01
OPT_LP_RULER = 0x02
OPT_LINE_LSPACE = 0x04

# typefaces (CHAR records store typeface + 128)
FN_TEXT, FN_FUNCTION, FN_VARIABLE, FN_LCGREEK, FN_UCGREEK, FN_SYMBOL, FN_VECTOR, FN_NUMBER = 1, 2, 3, 4, 5, 6, 7, 8
FN_MTEXTRA, FN_SPACE, FN_EXPAND, FN_MARKER = 11, 24, 22, 23


class MtefError(ValueError):
    """The bytes are not MTEF v5, or hold a construct this reader does not convert."""


@dataclass
class Char:
    typeface: int
    code: int
    embells: list[int] = field(default_factory=list)


@dataclass
class TexSource:
    latex: str


@dataclass
class Line:
    items: list[object] | None  # None: an empty (null) slot


@dataclass
class Tmpl:
    selector: int
    variation: int
    children: list[object]


@dataclass
class Pile:
    lines: list[Line]


@dataclass
class Matrix:
    rows: int
    cols: int
    cells: list[Line]


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.b = io.BytesIO(data)

    def byte(self) -> int:
        raw = self.b.read(1)
        if not raw:
            raise MtefError("unexpected end of MTEF data")
        return raw[0]

    def u16(self) -> int:
        raw = self.b.read(2)
        if len(raw) < 2:
            raise MtefError("unexpected end of MTEF data")
        return struct.unpack("<H", raw)[0]

    def cstr(self) -> str:
        out = bytearray()
        while (c := self.byte()) != 0:
            out.append(c)
        return out.decode("latin-1")

    def nudge(self) -> None:
        dx, dy = self.byte(), self.byte()
        if dx == 128 and dy == 128:
            self.u16()
            self.u16()

    def nibble_dims(self, count: int) -> None:
        """EQN_PREFS dimension arrays: per value a unit nibble, digits, terminated by nibble 0xF."""
        done, high, cur = 0, True, 0
        while done < count:
            if high:
                cur = self.byte()
                nib = cur >> 4
            else:
                nib = cur & 0x0F
            high = not high
            if nib == 0x0F:
                done += 1

    def future_length(self) -> int:
        length = self.byte()
        return self.u16() if length == 0xFF else length

    def optional_ruler(self) -> None:
        """A line's or pile's tab ruler: a RULER record, or (as MathType 7 writes it) the ruler body alone."""
        first = self.byte()
        count = self.byte() if first == RULER else first
        for _ in range(count):
            self.byte()
            self.u16()

    def ruler(self) -> None:
        for _ in range(self.byte()):
            self.byte()
            self.u16()

    def skip_definition(self, tag: int) -> bool:
        """Records that only define or change formatting: read past them. True when `tag` was one."""
        if tag == FONT_STYLE_DEF:
            self.byte()
            self.byte()
        elif tag == SIZE:
            first = self.byte()
            if first == 101:
                self.u16()
            elif first == 100:
                self.byte()
                self.u16()
            else:
                self.byte()
        elif tag in (FULL, SUB, SUB2, SYM, SUBSYM):
            pass
        elif tag == COLOR:
            self.byte()
        elif tag == COLOR_DEF:
            options = self.byte()
            for _ in range(4 if options & 0x01 else 3):
                self.u16()
            if options & 0x04:
                self.cstr()
        elif tag == FONT_DEF:
            self.byte()
            self.cstr()
        elif tag == EQN_PREFS:
            self.byte()
            self.nibble_dims(self.byte())  # sizes
            self.nibble_dims(self.byte())  # spaces
            for _ in range(self.byte()):  # styles
                if self.byte() != 0:
                    self.byte()
        elif tag == ENCODING_DEF:
            self.cstr()
        elif tag == RULER:
            self.ruler()
        elif tag >= 100:
            self.b.read(self.future_length())  # a future record says its own length
        else:
            return False
        return True

    # --- structure ---------------------------------------------------------------------------------------------

    def objects(self) -> list[object]:
        """An object list, up to its END record."""
        items: list[object] = []
        while True:
            tag = self.byte()
            if tag == END:
                return items
            if self.skip_definition(tag):
                continue
            items.append(self.record(tag))

    def record(self, tag: int) -> object:
        if tag == LINE:
            return self.line()
        if tag == CHAR:
            return self.char()
        if tag == TMPL:
            return self.tmpl()
        if tag == PILE:
            return self.pile()
        if tag == MATRIX:
            return self.matrix()
        raise MtefError(f"record {tag} not expected here")

    def line(self) -> Line:
        options = self.byte()
        if options & OPT_NUDGE:
            self.nudge()
        if options & OPT_LINE_LSPACE:
            self.u16()
        if options & OPT_LP_RULER:
            self.optional_ruler()
        if options & OPT_LINE_NULL:
            return Line(None)
        return Line(self.objects())

    def char(self) -> Char:
        options = self.byte()
        if options & OPT_NUDGE:
            self.nudge()
        typeface = self.byte() - 128
        code = 0
        if not options & OPT_CHAR_ENC_NO_MTCODE:
            code = self.u16()
        if options & OPT_CHAR_ENC_CHAR_8:
            pos = self.byte()
            code = code or pos
        if options & OPT_CHAR_ENC_CHAR_16:
            pos = self.u16()
            code = code or pos
        embells: list[int] = []
        if options & OPT_CHAR_EMBELL:
            while True:
                tag = self.byte()
                if tag == END:
                    break
                if tag != EMBELL:
                    if self.skip_definition(tag):  # a colour or size change inside the list
                        continue
                    raise MtefError("embellishment expected")
                emb_options = self.byte()
                if emb_options & OPT_NUDGE:
                    self.nudge()
                embells.append(self.byte())
        return Char(typeface, code, embells)

    def tmpl(self) -> Tmpl:
        options = self.byte()
        if options & OPT_NUDGE:
            self.nudge()
        selector = self.byte()
        variation = self.byte()
        if variation & 0x80:
            variation = (variation & 0x7F) | (self.byte() << 7)
        self.byte()  # template-specific options
        return Tmpl(selector, variation, self.objects())

    def pile(self) -> Pile:
        options = self.byte()
        if options & OPT_NUDGE:
            self.nudge()
        self.byte()  # halign
        self.byte()  # valign
        if options & OPT_LP_RULER:
            self.optional_ruler()
        lines = [x for x in self.objects() if isinstance(x, Line)]
        return Pile(lines)

    def matrix(self) -> Matrix:
        options = self.byte()
        if options & OPT_NUDGE:
            self.nudge()
        self.byte()  # valign
        self.byte()  # h_just
        self.byte()  # v_just
        rows, cols = self.byte(), self.byte()
        self.b.read((2 * (rows + 1) + 7) // 8)  # row partition lines
        self.b.read((2 * (cols + 1) + 7) // 8)  # column partition lines
        cells = [x for x in self.objects() if isinstance(x, Line)]
        return Matrix(rows, cols, cells)


def parse_mtef(data: bytes) -> list[object]:
    """The equation's top-level objects (normally one LINE or PILE)."""
    r = _Reader(data)
    if r.byte() != 5:
        raise MtefError("not MTEF v5")
    r.byte()  # platform
    r.byte()  # product
    r.byte()  # product version
    r.byte()  # product subversion
    r.cstr()  # application key
    r.byte()  # equation options
    items: list[object] = []
    while True:
        raw = r.b.read(1)
        if not raw or raw[0] == END:
            return items
        tag = raw[0]
        if tag >= 100:
            body = r.b.read(r.future_length())
            name, _, rest = body.partition(b"\x00")
            if name == b"TeX Input Language" and rest.rstrip(b"\x00"):
                # typed in MathType's TeX input mode: the author's own LaTeX, better than any decoding
                items.append(TexSource(rest.rstrip(b"\x00").decode("utf-8", "replace")))
            continue
        if r.skip_definition(tag):
            continue
        items.append(r.record(tag))


# --------------------------------------------------------------------------------------------------- LaTeX ---

SYMBOLS = {
    0x2212: "-", 0x00B1: "\\pm ", 0x2213: "\\mp ", 0x00D7: "\\times ", 0x00F7: "\\div ", 0x22C5: "\\cdot ",
    0x00B7: "\\cdot ", 0x2219: "\\cdot ", 0x2264: "\\le ", 0x2265: "\\ge ", 0x2260: "\\ne ", 0x2248: "\\approx ",
    0x2261: "\\equiv ", 0x223C: "\\sim ", 0x2245: "\\cong ", 0x221E: "\\infty ", 0x2192: "\\to ",
    0x2190: "\\leftarrow ", 0x2194: "\\leftrightarrow ", 0x21D2: "\\Rightarrow ", 0x21D0: "\\Leftarrow ",
    0x21D4: "\\Leftrightarrow ", 0x2208: "\\in ", 0x2209: "\\notin ", 0x220B: "\\ni ", 0x2282: "\\subset ",
    0x2283: "\\supset ", 0x2286: "\\subseteq ", 0x2287: "\\supseteq ", 0x222A: "\\cup ", 0x2229: "\\cap ",
    0x2205: "\\varnothing ", 0x2200: "\\forall ", 0x2203: "\\exists ", 0x00B0: "^\\circ ", 0x2032: "'",
    0x2033: "''", 0x2206: "\\Delta ", 0x2207: "\\nabla ", 0x2202: "\\partial ", 0x211D: "\\mathbb{R}",
    0x2115: "\\mathbb{N}", 0x2124: "\\mathbb{Z}", 0x211A: "\\mathbb{Q}", 0x2102: "\\mathbb{C}", 0x2026: "\\ldots ",
    0x22EF: "\\cdots ", 0x22EE: "\\vdots ", 0x22F1: "\\ddots ", 0x2220: "\\angle ", 0x22A5: "\\perp ",
    0x2225: "\\parallel ", 0x2223: "\\mid ", 0x2227: "\\wedge ", 0x2228: "\\vee ", 0x00AC: "\\neg ",
    0x2218: "\\circ ", 0x221A: "\\surd ", 0x222B: "\\int ", 0x2211: "\\sum ", 0x220F: "\\prod ", 0x2016: "\\|",
    0x27E8: "\\langle ", 0x27E9: "\\rangle ", 0x2329: "\\langle ", 0x232A: "\\rangle ", 0x2234: "\\therefore ",
    0x2235: "\\because ", 0x2197: "\\nearrow ", 0x2198: "\\searrow ", 0x2191: "\\uparrow ", 0x2193: "\\downarrow ",
    0x226A: "\\ll ", 0x226B: "\\gg ", 0x221D: "\\propto ", 0x2295: "\\oplus ", 0x25B3: "\\triangle ",
    0x2206 + 0: "\\Delta ", 0x2044: "/", 0x2215: "/", 0x2032 + 0: "'", 0x00A0: "~", 0x2009: "\\,", 0x200A: "\\,",
    0x2002: "\\;", 0x2003: "\\quad ", 0x2005: "\\,", 0x2006: "\\,", 0x200B: "", 0x2061: "", 0x2062: "",
    0x2063: "", 0x0025: "\\%", 0x0023: "\\#", 0x0026: "\\&", 0x005F: "\\_", 0x007B: "\\{", 0x007D: "\\}",
    0x0024: "\\$", 0x005C: "\\backslash ", 0x007E: "\\sim ", 0x005E: "\\hat{}", 0x00AF: "\\overline{}",
}  # fmt: skip
GREEK = {
    0x03B1: "alpha", 0x03B2: "beta", 0x03B3: "gamma", 0x03B4: "delta", 0x03B5: "varepsilon", 0x03F5: "epsilon",
    0x03B6: "zeta", 0x03B7: "eta", 0x03B8: "theta", 0x03D1: "vartheta", 0x03B9: "iota", 0x03BA: "kappa",
    0x03BB: "lambda", 0x03BC: "mu", 0x03BD: "nu", 0x03BE: "xi", 0x03C0: "pi", 0x03C1: "rho", 0x03C3: "sigma",
    0x03C2: "varsigma", 0x03C4: "tau", 0x03C5: "upsilon", 0x03C6: "varphi", 0x03D5: "phi", 0x03C7: "chi",
    0x03C8: "psi", 0x03C9: "omega", 0x0393: "Gamma", 0x0394: "Delta", 0x0398: "Theta", 0x039B: "Lambda",
    0x039E: "Xi", 0x03A0: "Pi", 0x03A3: "Sigma", 0x03A5: "Upsilon", 0x03A6: "Phi", 0x03A8: "Psi", 0x03A9: "Omega",
}  # fmt: skip
# MathType's private-use characters (MT Extra and spacing) seen in exam papers
PRIVATE = {
    0xEB05: "", 0xEB04: "\\,", 0xEB08: "", 0xEF00: "", 0xEF01: "\\,", 0xEF02: "\\,", 0xEF03: "\\;",
    0xEF04: "\\,", 0xEF05: "\\quad ", 0xEF08: "", 0xEC00: "\\ldots ", 0xEC01: "\\cdots ", 0xEC02: "\\vdots ",
    0xEC03: "\\ddots ", 0xEB00: "", 0xEB01: "", 0xEB02: "", 0xEB03: "", 0xE98F: "\\mathbb{R}",
    0xF052: "\\mathbb{R}", 0xF04E: "\\mathbb{N}", 0xF05A: "\\mathbb{Z}", 0xF051: "\\mathbb{Q}",
    0xEB1A: "\\mathbb{R}", 0xEB1B: "\\mathbb{N}", 0xEB1C: "\\mathbb{Z}", 0xEB1D: "\\mathbb{Q}",
    0xEB1E: "\\mathbb{C}", 0xE100: "\\rightharpoonup ", 0xEB0D: "\\vec{}",
}  # fmt: skip
FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lg", "exp", "lim", "max", "min", "sup", "inf",
    "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "det", "deg", "gcd", "dim", "ker", "arg",
}  # fmt: skip
EMBELL_LATEX = {
    2: "\\dot{%s}", 3: "\\ddot{%s}", 4: "\\dddot{%s}", 5: "%s'", 6: "%s''", 7: "{}'%s", 8: "\\tilde{%s}",
    9: "\\hat{%s}", 11: "\\overrightarrow{%s}", 12: "\\overleftarrow{%s}", 13: "\\overleftrightarrow{%s}",
    14: "\\overrightarrow{%s}", 15: "\\overleftarrow{%s}", 16: "\\bar{%s}", 17: "\\overline{%s}", 18: "%s'''",
    19: "\\overset{\\frown}{%s}", 24: "\\overrightarrow{%s}", 25: "\\vec{%s}", 26: "\\bar{%s}",
}  # fmt: skip
FENCE = {
    "(": "(", ")": ")", "[": "[", "]": "]", "{": "\\{", "}": "\\}", "|": "|", "‖": "\\|", "⟨": "\\langle",
    "⟩": "\\rangle", "〈": "\\langle", "〉": "\\rangle", "⌊": "\\lfloor", "⌋": "\\rfloor",
    "⌈": "\\lceil", "⌉": "\\rceil",
}  # fmt: skip


def _char(c: Char) -> str:
    code = c.code
    if c.typeface == FN_SPACE or 0xEF00 <= code <= 0xEFFF and code in PRIVATE:
        return PRIVATE.get(code, "")
    if code in GREEK:
        out = "\\" + GREEK[code] + " "
    elif code in SYMBOLS:
        out = SYMBOLS[code]
    elif code in PRIVATE:
        out = PRIVATE[code]
    elif code in (0x09, 0x0A, 0x0D):
        out = " "  # a tab or line break used to align: a plain space in LaTeX
    elif 0x20 <= code < 0x7F:
        ch = chr(code)
        out = ch
    elif 0xE000 <= code <= 0xF8FF:
        raise MtefError(f"private character U+{code:04X}")
    elif code >= 0xA0:
        out = chr(code)  # a letter with diacritics (Vietnamese text inside the equation) and the like
    else:
        raise MtefError(f"control character {code}")
    for emb in c.embells:
        if emb not in EMBELL_LATEX:
            raise MtefError(f"embellishment {emb}")
        out = EMBELL_LATEX[emb] % out.strip()
    return out


def _fence(ch: object, side: str) -> str:
    if not isinstance(ch, Char):
        return "\\left." if side == "left" else "\\right."
    # MathType draws |x| and ||x|| of the bar templates with its own glyphs
    s = {0xEC07: "|", 0xEC08: "|", 0xEC09: "‖", 0xEC0A: "‖"}.get(ch.code) or chr(ch.code)
    if s not in FENCE:
        raise MtefError(f"fence {ch.code:04X}")
    return ("\\left" if side == "left" else "\\right") + FENCE[s]


class _Latex:
    def items(self, items: list[object] | None) -> str:
        if not items:
            return ""
        out: list[str] = []
        i = 0
        while i < len(items):
            it = items[i]
            if isinstance(it, Char) and it.typeface in (FN_FUNCTION, FN_TEXT):
                run = [it]
                while i + 1 < len(items) and isinstance(items[i + 1], Char) and items[i + 1].typeface == it.typeface:
                    i += 1
                    run.append(items[i])
                text = "".join(chr(c.code) if c.code < 0x10000 else "" for c in run)
                if it.typeface == FN_FUNCTION:
                    out.append(self.function(text, run))
                elif text.strip():
                    out.append("\\text{" + text.replace("\\", "").replace("{", "").replace("}", "") + "}")
                else:
                    out.append("\\ ")
            elif isinstance(it, Char):
                out.append(_char(it))
            elif isinstance(it, Tmpl):
                piece = self.tmpl(it)
                if piece.startswith(("_", "^")) and not "".join(out).strip():
                    piece = "{}" + piece
                out.append(piece)
            elif isinstance(it, Line):
                out.append(self.items(it.items))
            elif isinstance(it, Pile):
                out.append(self.pile(it))
            elif isinstance(it, Matrix):
                out.append(self.matrix(it))
            i += 1
        return "".join(out)

    def function(self, text: str, run: list[Char]) -> str:
        # a function name run may carry trailing digits or letters typed in the function style
        for name in sorted(FUNCTIONS, key=len, reverse=True):
            if text.startswith(name):
                rest = text[len(name) :]
                return f"\\{name} " + rest
        return "\\operatorname{" + text + "}" if text.isalpha() else "".join(_char(c) for c in run)

    def slot(self, children: list[object], index: int) -> str:
        lines = [c for c in children if isinstance(c, (Line, Pile))]
        if index >= len(lines):
            return ""
        node = lines[index]
        return self.pile(node) if isinstance(node, Pile) else self.items(node.items)

    def chars(self, children: list[object]) -> list[Char]:
        return [c for c in children if isinstance(c, Char)]

    def pile(self, p: Pile) -> str:
        return "\\begin{array}{l}" + " \\\\ ".join(self.items(line.items) for line in p.lines) + "\\end{array}"

    def matrix(self, m: Matrix) -> str:
        if m.rows * m.cols != len(m.cells):
            raise MtefError("matrix cell count")
        rows = [" & ".join(self.items(m.cells[r * m.cols + c].items) for c in range(m.cols)) for r in range(m.rows)]
        return "\\begin{array}{" + "c" * m.cols + "}" + " \\\\ ".join(rows) + "\\end{array}"

    def tmpl(self, t: Tmpl) -> str:
        s, v, ch = t.selector, t.variation, t.children
        main = self.slot(ch, 0)
        if s <= 9:  # fences: angle, paren, brace, bracket, bar, double bar, floor, ceiling, open bracket, interval
            fences = self.chars(ch)
            left = _fence(fences[0], "left") if fences and (v & 0x01 or s == 9) else "\\left."
            right_char = fences[-1] if fences and (v & 0x02 or s == 9) and (len(fences) > 1 or not v & 0x01) else None
            right = _fence(right_char, "right") if right_char is not None else "\\right."
            return f"{left} {main} {right}"
        if s == 10:  # root: sqrt or nth root
            index = self.slot(ch, 1)
            return f"\\sqrt[{index}]{{{main}}}" if v & 0x01 and index else f"\\sqrt{{{main}}}"
        if s == 11:  # fraction
            return f"\\frac{{{main}}}{{{self.slot(ch, 1)}}}"
        if s == 12:
            return f"\\underline{{{main}}}"
        if s == 13:
            return f"\\overline{{{main}}}"
        if s == 14:  # arrow with text over / under
            top, bottom = main, self.slot(ch, 1)
            return f"\\xrightarrow[{bottom}]{{{top}}}"
        if s in (15, 21):  # integrals: main, lower, upper, operator
            lower, upper = self.slot(ch, 1), self.slot(ch, 2)
            ops = self.chars(ch)
            sign = {0x222C: "\\iint", 0x222D: "\\iiint", 0x222E: "\\oint"}.get(ops[-1].code if ops else 0, "\\int")
            limits = (f"_{{{lower}}}" if lower else "") + (f"^{{{upper}}}" if upper else "")
            return f"{sign}{limits} {main}"
        if s in (16, 17, 18, 19, 20, 22):  # big operators: sum, product, coproduct, union, intersection
            op = {16: "\\sum", 17: "\\prod", 18: "\\coprod", 19: "\\bigcup", 20: "\\bigcap", 22: "\\sum"}[s]
            lower, upper = self.slot(ch, 1), self.slot(ch, 2)
            limits = (f"_{{{lower}}}" if lower else "") + (f"^{{{upper}}}" if upper else "")
            return f"{op}{limits} {main}"
        if s == 23:  # limit: main is "lim", lower under it
            lower, upper = self.slot(ch, 1), self.slot(ch, 2)
            head = main.strip() or "\\lim"
            return f"{head}_{{{lower}}}" + (f"^{{{upper}}}" if upper else "") + " "
        if s in (24, 25):  # horizontal brace / bracket with a label
            label = self.slot(ch, 1)
            core = "\\overbrace" if v & 0x01 else "\\underbrace"
            return f"{core}{{{main}}}" + ((("^" if v & 0x01 else "_") + f"{{{label}}}") if label else "")
        if s == 27:
            return f"_{{{main}}}"
        if s == 28:
            sup = self.slot(ch, 1) or main
            return f"^{{{sup}}}"
        if s == 29:
            return f"_{{{main}}}^{{{self.slot(ch, 1)}}}"
        if s == 31:  # vector arrow over
            return f"\\overrightarrow{{{main}}}"
        if s == 32:
            return f"\\widetilde{{{main}}}"
        if s == 33:
            return f"\\widehat{{{main}}}"
        if s == 34:
            return f"\\overset{{\\frown}}{{{main}}}"
        if s == 36:
            return main
        if s == 37:
            return f"\\boxed{{{main}}}"
        raise MtefError(f"template {s}")


def _tidy(latex: str) -> str:
    out = " ".join(latex.split())
    for a, b in (("{ ", "{"), (" }", "}"), ("( ", "("), (" )", ")")):
        out = out.replace(a, b)
    return out.strip()


def mtef_to_latex(ole_bytes: bytes) -> str | None:
    """The LaTeX of one MathType OLE object (`word/embeddings/oleObjectN.bin`), or None (see module docstring)."""
    try:
        import olefile
    except ImportError:  # pragma: no cover - olefile is a runtime dependency of this reader
        return None
    try:
        ole = olefile.OleFileIO(io.BytesIO(ole_bytes))
        if not ole.exists("Equation Native"):
            return None
        native = ole.openstream("Equation Native").read()
        header_len = struct.unpack("<H", native[:2])[0]
        items = parse_mtef(native[header_len:])
        tex = next((x.latex for x in items if isinstance(x, TexSource)), None)
        latex = _tidy(tex) if tex else _tidy(_Latex().items([x for x in items if not isinstance(x, TexSource)]))
    except (MtefError, OSError, struct.error, ValueError, IndexError):
        return None
    return latex or None


# --------------------------------------------------------------------------------------------- Word files ---

_OBJECT = re.compile(r"<w:object\b.*?</w:object>", re.S)
_OLE = re.compile(r'<o:OLEObject\b[^>]*ProgID="Equation\.DSMT4"[^>]*\br:id="(rId\d+)"')
_TARGET = re.compile(r'Id="(rId\d+)"[^>]*Target="([^"]+)"')
MARKER = "⟦M{}⟧"  # ⟦M12⟧: survives pandoc untouched


def replace_mathtype_objects(docx_bytes: bytes) -> tuple[bytes, dict[str, str | None]]:
    """The Word file with every MathType equation replaced by a text marker, and each marker's LaTeX (None: not
    decoded, read it off the page image). Other parts of the file are copied unchanged."""
    src = zipfile.ZipFile(io.BytesIO(docx_bytes))
    doc = src.read("word/document.xml").decode("utf-8")
    rels = dict(_TARGET.findall(src.read("word/_rels/document.xml.rels").decode("utf-8")))
    found: dict[str, str | None] = {}

    def swap(m: re.Match[str]) -> str:
        ole = _OLE.search(m.group(0))
        target = rels.get(ole.group(1)) if ole else None
        if target is None:
            return m.group(0)  # not a MathType equation (an embedded sheet, a picture…)
        marker = MARKER.format(len(found) + 1)
        try:
            found[marker] = mtef_to_latex(src.read("word/" + target.lstrip("/").removeprefix("word/")))
        except KeyError:
            found[marker] = None
        return f'<w:t xml:space="preserve">{marker}</w:t>'

    new_doc = _OBJECT.sub(swap, doc)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = new_doc.encode("utf-8") if item.filename == "word/document.xml" else src.read(item.filename)
            dst.writestr(item, data)
    return out.getvalue(), found
