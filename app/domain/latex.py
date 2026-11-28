r"""Repair LaTeX that was damaged by JSON string escaping.

Models sometimes write a single backslash inside JSON strings, e.g. "\text{C}". A JSON decoder then reads
"\t" as TAB, "\f" as form feed, "\b" as backspace, "\r" as carriage return and "\n" as a newline, so
"\textcolor" becomes TAB + "extcolor" and "\frac" becomes FF + "rac". This module restores them, and
removes colour wrappers that only add noise (\textcolor{black}{X} -> X).
"""

import re

# Control characters that only appear in our text when a LaTeX command lost its backslash.
_CONTROL = {"\t": r"\t", "\x0c": r"\f", "\x08": r"\b", "\x0b": r"\v"}
# A backslash right before the control character is the model's own (it wrote "\\text" and the decoder read
# "\" + TAB): it belongs to the same command, so "\" + TAB + "ext" is "\text", never "\\text" (a LaTeX line break).
_CONTROL_RE = re.compile("\\\\?[\t\x0c\x08\x0b]")
# "\r" and "\n" are also legitimate line breaks, so only repair them when a LaTeX command follows.
_CR_COMMAND = re.compile(r"\r(?=(?:ho|ight|angle|m|ceil|floor|brace|brack|Rightarrow|ightarrow)\b|ight)")
_NL_COMMAND = re.compile(
    r"\n(?=(?:eq|abla|u|ot|eg|i|ewline|leq|geq|parallel|mid|subset|exists|ormalsize|earrow|warrow)(?![a-z]))"
)
# Arrows of a variation table (\nearrow, \nwarrow) are often outside $...$, and "earrow" starts no word
_NL_ARROW = re.compile(r"\n(?=[ew]arrow\b)")
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$", re.S)
_COLOR_WRAPPER = re.compile(r"\\(?:textcolor|textColor|color)\{[^{}]*\}\{((?:[^{}]|\{[^{}]*\})*)\}")
_COLOR_SWITCH = re.compile(r"\\color\{[^{}]*\}\s*")
# Standalone LaTeX set braces emitted outside `$...$` (`\{1; 3\}`): KaTeX only parses them inside math delimiters.
_BARE_ESCAPED_BRACES = re.compile(r"\\\{[^$\n]*?\\\}")


def _repair_math(segment: str) -> str:
    segment = _CR_COMMAND.sub(r"\\r", segment)
    segment = _NL_COMMAND.sub(r"\\n", segment)
    segment = _COLOR_WRAPPER.sub(r"\1", segment)
    return _COLOR_SWITCH.sub("", segment)


# A line break written as the two characters "\n" (JSON escaped twice by a model): "…cm$.\nĐộ lệch pha …".
# LaTeX commands starting with "n" are kept: \ne, \neq, \nu, \nabla, \neg, \ni, \notin, \newline, …
_LITERAL_NEWLINE = re.compile(
    r"\\n(?!(?:e|eq|u|abla|eg|i|mid|leq|geq|less|gtr|ot|otin|ewline|olimits|onumber|parallel|"
    r"subseteq|supseteq|exists|cong|sim|leftarrow|rightarrow|Leftarrow|Rightarrow|leftrightarrow|"
    r"earrow|warrow)(?![a-zA-Z]))"
)


def literal_newlines(text: str | None) -> str | None:
    return _LITERAL_NEWLINE.sub("\n", text) if text else text


def repair_latex(text: str | None) -> str | None:
    if not text:
        return text
    text = _CONTROL_RE.sub(lambda m: _CONTROL[m.group()[-1]], text)
    text = _NL_ARROW.sub(r"\\n", text)
    text = literal_newlines(text)
    parts = _MATH.split(text)
    if len(parts) == 1:
        return _BARE_ESCAPED_BRACES.sub(lambda m: f"${m.group(0)}$", text)
    # _MATH has no capturing group, so re-split capturing math segments cleanly
    out: list[str] = []
    pos = 0
    for m in _MATH.finditer(text):
        if m.start() > pos:
            out.append(_BARE_ESCAPED_BRACES.sub(lambda bm: f"${bm.group(0)}$", text[pos : m.start()]))
        out.append(_repair_math(m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append(_BARE_ESCAPED_BRACES.sub(lambda bm: f"${bm.group(0)}$", text[pos:]))
    return "".join(out)


_CENTER = re.compile(r"\\(?:begin|end)\{center\}")
_TABULAR = re.compile(r"\\begin\{tabular\}(?:\{(?:[^{}]|\{[^{}]*\})*\})?(.*?)\\end\{tabular\}", re.S)
_MATHY = re.compile(r"\\[a-zA-Z]+|[\^_]|'|\b[a-z]\(")


def _cell(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return " "  # an empty cell keeps its column (a line may start with one)
    if text.strip("|") == "":
        return "‖"  # the double bar of a variation table (not defined there): not a column separator
    if "$" in text or not _MATHY.search(text):
        return text
    return f"${text}$"  # -\infty, f'(x), \nearrow: typeset by KaTeX inside the table cell


def latex_tables(text: str | None, drop: bool = False) -> str | None:
    """\\begin{tabular} written by a model (a variation table, a data table) as "a | b" lines, which the site and
    the printed papers draw as tables; `drop` removes it (the table is already in the question's figure)."""
    if not text or "tabular" not in text:
        return text

    def rows(m: re.Match) -> str:
        if drop:
            return "\n"
        lines = []
        for row in re.split(r"\\\\", m.group(1)):
            row = re.sub(r"\\(?:hline|cline\{[^}]*\})", "", row)
            cells = [_cell(c) for c in re.split(r"(?<!\\)&", row)]
            if any(c.strip() for c in cells):
                lines.append(" | ".join(cells))
        return "\n" + "\n".join(lines) + "\n"

    text = _TABULAR.sub(rows, _CENTER.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]*\n[ \t]*", "\n", text)).strip()


def needs_repair(text: str | None) -> bool:
    return bool(text) and repair_latex(text) != text


_PHYS_MATH_MASK_RE = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$")
_VEC_MULTI_RE = re.compile(r"\\vec\{([A-Za-z][A-Za-z0-9']+)\}")
_BOGUS_ESCAPED_DOLLAR_RE = re.compile(
    r"\\+\$+(?=(?:\\[A-Za-z]+|[=<>≤≥≠±+\-*/]))"
)
_DISPLAY_SPAN_RE = re.compile(r"(?<!\\)\$\$([\s\S]*?)(?<!\\)\$\$")
_VIET_PROSE_RUN_RE = re.compile(r"[àáâãèéêìíòóôõùúýăđĩũơư\u1ea0-\u1ef9]", re.IGNORECASE)
_DANGLING_TAIL_WORD_DOLLAR_RE = re.compile(r"(?<=[^\W\d_\\])\$\s*$")
_UNESCAPED_SINGLE_DOLLAR_RE = re.compile(r"(?<!\\)(?<!\$)\$(?!\$)")
_SCI_NEG_EXP_RE = re.compile(
    r"(\d+(?:[.,]\d+)?|(?<![A-Za-z0-9\\])[A-Za-z])\s*([×x·*.])\s*10\s*(?:\^\{\s*([-−]\d{1,2})\s*\}|\^\s*([-−]\d{1,2})|([-−]\d{1,2}))\b"
)
_SCI_UNIT_LOOKAHEAD = (
    r"(?=(?:\s*(?:\^?\{?[-]?\d{1,2}\}?)?\s*"
    r"\(?\s*(?:kg/m|g/cm|m/s|cm/s|km/h|V/m|N/C|rad/s|mol|m|cm|mm|km|kg|g|C|J|kJ|W|kW|V|kV|A|mA|N|Hz|kHz|MHz|eV|MeV|Pa|atm|K"
    r"|electron|nguyên\s+tử|phân\s+tử|hạt|lần|giây|ngày|năm|tuần|giờ|phút)\b"
    r"|\s*[.,;?!)\]}]))"
)
_SCI_POS_EXP_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*([×x·*.])\s*10\s*(?:\^\{\s*(\d{1,2})\s*\}|\^\s*(\d)|([2-9]|1\d|2\d))\b"
    + _SCI_UNIT_LOOKAHEAD
)
_STRICT_SCI_UNIT_AFTER_RE = re.compile(
    r"\s*\(?\s*(?:kg/m|g/cm|m/s|cm/s|km/h|V/m|N/C|rad/s|mol|m|cm|mm|km|kg|g|C|J|kJ|W|kW|V|kV|A|mA|N|Hz|kHz|MHz|eV|MeV|Pa|atm|K"
    r"|electron|nguyên\s+tử|phân\s+tử|hạt)\b"
)
_BARE_SCI_NEG_EXP_RE = re.compile(
    r"(?<![A-Za-z0-9.,^\\])10([-−]\d{1,2})\b(?=\s*(?:\(?\s*(?:kg|g|m|cm|mm|km|s|C|J|kJ|W|V|A|N|Hz|eV|Pa|K|mol)\b|[.,;?!)\]}]))"
)
_BARE_SCI_POS_EXP_RE = re.compile(
    r"(?<![A-Za-z0-9.,^\\])10([5-9]|1\d|2\d)\b(?=\s*\(?\s*(?:V/m|N/C|kg|g|m|cm|mm|km|C|J|kJ|W|V|A|N|Hz|eV|Pa|K)\b)"
)
_COMPOUND_SLASH_UNIT_RE = re.compile(
    r"\b(kg|g|m|cm|mm|km|dm)\s*/\s*(s|h|m|cm|mm|dm)\s*(?:\^\{\s*([23])\s*\}|([23]))\b"
)
_NEG_UNIT_EXP_RE = re.compile(
    r"\b(mol|kg|km|cm|mm|dm|Hz|kHz|MHz|m|g|s|K|A|V|J|W|N)\s*(?:\^\{\s*(-[1-4])\s*\}|(-[1-4]))(?![0-9A-Za-zÀ-ỹ])"
)
_NUM_WITH_CARET_UNIT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s+(?:(kg|g|m|cm|mm|km|dm)\s*/\s*(s|h|m|cm|mm|dm)\^([23])|"
    r"(mol|kg|km|cm|mm|dm|Hz|kHz|MHz|m|g|s|K|A|V|J|W|N)\^\{(-[1-4])\})"
)


def _format_coeff(num_str: str) -> str:
    return re.sub(r"(\d),(\d)", r"\1{,}\2", num_str)


def _upgrade_multi_letter_vectors(segment: str) -> str:
    return _VEC_MULTI_RE.sub(r"\\overrightarrow{\1}", segment)


def heal_broken_math_delimiters(text: str) -> str:
    """Repair stray `\\$` before LaTeX commands (`\\$\\neq`), `$$$`, mismatched `$$x$`, and trailing orphan `$`."""
    if not text or "$" not in text:
        return text
    # 0. Collapse accidental 3+ dollar runs (`$$$A` -> `$A`).
    out = re.sub(r"(?<!\\)\${3,}", "$", text)
    # 1. `\$` or `\$$` directly before a LaTeX command or relation (`\$\neq`, `\$$\neq`) is never currency.
    out = _BOGUS_ESCAPED_DOLLAR_RE.sub("", out)

    # 2. Repair `$$ ... $ ... $$` spans that accidentally hold single `$` delimiters inside without prose.
    def _clean_display(m: re.Match[str]) -> str:
        inner = m.group(1)
        if _UNESCAPED_SINGLE_DOLLAR_RE.search(inner) and len(_VIET_PROSE_RUN_RE.findall(inner)) < 3:
            cleaned_inner = _UNESCAPED_SINGLE_DOLLAR_RE.sub("", inner).strip()
            return f"${cleaned_inner}$"
        return m.group(0)

    out = _DISPLAY_SPAN_RE.sub(_clean_display, out)
    # 3. Any remaining unmatched `$$` (odd `$$` count, e.g. `$$a_2$`) is an accidentally doubled inline `$`.
    masked_display = _DISPLAY_SPAN_RE.sub(lambda m: f"\x00D{len(m.group(0))}\x00", out)
    if "$$" in masked_display:
        spans_disp: list[str] = []

        def _stash_disp(m: re.Match[str]) -> str:
            spans_disp.append(m.group(0))
            return f"\x00D{len(spans_disp) - 1}\x00"

        out_masked = _DISPLAY_SPAN_RE.sub(_stash_disp, out)
        out_masked = re.sub(r"(?<!\\)\$\$", "$", out_masked)
        out = re.sub(r"\x00D(\d+)\x00", lambda m: spans_disp[int(m.group(1))], out_masked)

    # 4. Drop dangling trailing word `$` (`... khi$`) when single `$` count outside `$$...$$` is odd.
    no_disp = _DISPLAY_SPAN_RE.sub("", out)
    if len(_UNESCAPED_SINGLE_DOLLAR_RE.findall(no_disp)) % 2 == 1:
        if _DANGLING_TAIL_WORD_DOLLAR_RE.search(out):
            out = _DANGLING_TAIL_WORD_DOLLAR_RE.sub("", out)
        else:
            # Close an unclosed math opener before Vietnamese prose words (`$A_{MN} \neq 0 và ...`).
            dollar_positions = [m.start() for m in _UNESCAPED_SINGLE_DOLLAR_RE.finditer(out)]
            for idx in range(0, len(dollar_positions), 2):
                start = dollar_positions[idx]
                end = dollar_positions[idx + 1] if idx + 1 < len(dollar_positions) else len(out)
                seg = out[start + 1 : end]
                prose_m = re.search(r"([,;:]?\s+(?:[A-Za-z]*[àáâãèéêìíòóôõùúýăđĩũơư\u1ea0-\u1ef9]))", seg)
                if prose_m and prose_m.start() > 0:
                    math_part = seg[: prose_m.start()].rstrip(" ,;:")
                    rest_part = out[start + 1 + len(math_part) :]
                    out = f"{out[: start + 1]}{math_part}${rest_part}"
                    break
    return out


def heal_physics_and_vectors(text: str) -> str:
    """Restore flattened Physics scientific notation (`8,50×1028 m-3` -> `$8{,}50\\times 10^{28}\\text{ m}^{-3}$`),
    compound SI units (`m/s2`, `kg/m3`, `mol-1`), and multi-letter vector arrows."""
    if not text:
        return text
    text = heal_broken_math_delimiters(text)
    spans: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        spans.append(_upgrade_multi_letter_vectors(m.group(0)))
        return f"\x00P{len(spans) - 1}\x00"

    masked = _PHYS_MATH_MASK_RE.sub(_stash, text)

    def _repl_neg_sci(m: re.Match[str]) -> str:
        exp = (m.group(3) or m.group(4) or m.group(5) or "").replace("−", "-")
        return f"${_format_coeff(m.group(1))}\\times 10^{{{exp}}}$"

    def _repl_pos_sci(m: re.Match[str]) -> str:
        coeff = m.group(1)
        exp = m.group(3) or m.group(4) or m.group(5) or ""
        g5 = m.group(5)
        if g5 in ("2", "3", "4"):
            if not _STRICT_SCI_UNIT_AFTER_RE.match(m.string[m.end() :]):
                return m.group(0)
            if g5 in ("2", "3") and m.group(2) == "." and "," not in coeff:
                return m.group(0)
        # Require decimal comma/dot in coeff, 2-digit exp (`1018`), or dot product (`25.105`)
        if g5 is not None and len(exp) == 1 and "," not in coeff and "." not in coeff and m.group(2) != ".":
            return m.group(0)
        if not exp or re.fullmatch(r"0+", exp):
            return m.group(0)
        return f"${_format_coeff(coeff)}\\times 10^{{{exp}}}$"

    masked = _SCI_NEG_EXP_RE.sub(_repl_neg_sci, masked)
    masked = _SCI_POS_EXP_RE.sub(_repl_pos_sci, masked)
    masked = _BARE_SCI_NEG_EXP_RE.sub(lambda m: f"$10^{{{m.group(1).replace('−', '-')}}}$", masked)
    masked = _BARE_SCI_POS_EXP_RE.sub(lambda m: f"$10^{{{m.group(1)}}}$", masked)

    def _repl_slash_unit(m: re.Match[str]) -> str:
        exp = m.group(3) or m.group(4)
        return f"$\\text{{{m.group(1)}/{m.group(2)}}}^{{{exp}}}$"

    def _repl_neg_unit(m: re.Match[str]) -> str:
        exp = m.group(2) or m.group(3)
        return f"$\\text{{{m.group(1)}}}^{{{exp}}}$"

    def _repl_num_unit(m: re.Match[str]) -> str:
        coeff = _format_coeff(m.group(1))
        if m.group(2) and m.group(3) and m.group(4):
            return f"${coeff}\\text{{ {m.group(2)}/{m.group(3)}}}^{{{m.group(4)}}}$"
        return f"${coeff}\\text{{ {m.group(5)}}}^{{{m.group(6)}}}$"

    masked = _NUM_WITH_CARET_UNIT_RE.sub(_repl_num_unit, masked)
    masked = _COMPOUND_SLASH_UNIT_RE.sub(_repl_slash_unit, masked)
    masked = _NEG_UNIT_EXP_RE.sub(_repl_neg_unit, masked)
    # Collapse adjacent math tokens produced by `<num×10^exp> <unit>` -> single clean `$...$` span
    masked = re.sub(r"\$\s+\$\\text\{", r"\\text{ ", masked)
    masked = re.sub(r"\\text\{\s+", r"\\text{ ", masked)
    masked = re.sub(r"\x00P(\d+)\x00", lambda m: spans[int(m.group(1))], masked)
    return _upgrade_multi_letter_vectors(masked)

