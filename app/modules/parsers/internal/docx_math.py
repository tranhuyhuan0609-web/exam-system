"""The formulas of a Word paper, read from the file itself (no AI): pandoc turns Word equations (OMML, `w:oMath`)
into LaTeX, which the PDF text layer of the same paper (LibreOffice export) scrambles like any MathType PDF.

`read_docx_formulas(raw)` gives, for each question of the paper, keyed by (part, number) — `("PART_II", 3)` for
"PHẦN II … Câu 3", `("", 3)` when the paper has no parts — its stem and its options / statements as Markdown with
`$...$` formulas. It is a *reading* (`SolveRequest.reading`): the question split, the keys and the points still come
from the reader of the BBox review, this only replaces the text of the formulas.

A question whose formulas are old MathType objects is not read here: pandoc gives them as WMF / EMF pictures, not
text. That question is left out of the result, so the caller falls back to the page images. A file pandoc cannot
read gives an empty result; nothing is raised.
"""

from __future__ import annotations

import logging
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

_MATH = re.compile(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", re.S)
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)(\{[^}]*\})?")
_PART = re.compile(r"(?im)^[\s#*>]*ph[aầ]n\s+(iii|ii|i|[123])\b")
_QUESTION = re.compile(r"(?im)^[\s>#*]*c[âa]u\s*(\d{1,3})\s*[.:)]\s*")
_SOLUTION = re.compile(r"(?im)^[\s*#>]*(?:lời\s*giải|hướng\s*dẫn\s*giải)(?:\s*chi\s*tiết)?\s*(?::|\.|\*|$)")
_OPTION = re.compile(r"(?<![\w\\$])([A-D])\s*[.)]\s*(?=\S)")
_STATEMENT = re.compile(r"(?<![\w\\$])([a-d])\)\s+")
_PART_CODES = {"i": "PART_I", "1": "PART_I", "ii": "PART_II", "2": "PART_II", "iii": "PART_III", "3": "PART_III"}


@dataclass(frozen=True, slots=True)
class DocxReading:
    stem_latex: str
    options_latex: tuple[str, ...]


def _clean(markdown: str) -> str:
    """Pandoc Markdown -> plain text with its formulas kept: emphasis and escapes are dropped outside `$...$`."""
    out = []
    for i, part in enumerate(_MATH.split(markdown)):
        if i % 2:
            out.append(part)
            continue
        part = re.sub(r"\*{1,3}|(?<!\w)_{1,3}|_{1,3}(?!\w)", "", part)
        part = re.sub(r"\\([^\w\s])", r"\1", part).replace("\\\n", "\n")
        part = re.sub(r"\[([^\]]*)\]\{[^}]*\}", r"\1", part)  # [text]{.underline}
        out.append(part)
    return unicodedata.normalize("NFC", "".join(out))


def _tidy(text: str) -> str:
    text = " ".join(text.split())
    return text[:-1].rstrip() if text.endswith((".", ";")) and not text.endswith("..") else text


def _split_choices(block: str) -> tuple[str, tuple[str, ...]]:
    """(stem, options A–D or statements a–d) of one question block; no choices when the four are not all there."""
    for pattern, labels in ((_OPTION, "ABCD"), (_STATEMENT, "abcd")):
        marks = [m for m in pattern.finditer(block)]
        first = next((k for k, m in enumerate(marks) if m.group(1) == labels[0]), None)
        if first is None:
            continue
        chosen, seen = [], set()
        for m in marks[first:]:
            if m.group(1) in seen:
                break
            chosen.append(m)
            seen.add(m.group(1))
            if len(seen) == 4:
                break
        if len(seen) < 4:
            continue
        ends = [m.start() for m in chosen[1:]] + [len(block)]
        texts = {m.group(1): _tidy(block[m.end() : end]) for m, end in zip(chosen, ends, strict=True)}
        return _tidy(block[: chosen[0].start()]), tuple(texts[label] for label in labels)
    return _tidy(block), ()


def parse_docx_markdown(markdown: str) -> dict[tuple[str, int], DocxReading]:
    """The readings of a paper's pandoc Markdown (pure: tested without pandoc)."""
    text = _clean(markdown)
    parts = [(m.start(), _PART_CODES[m.group(1).casefold()]) for m in _PART.finditer(text)]
    starts = list(_QUESTION.finditer(text))
    out: dict[tuple[str, int], DocxReading] = {}
    for k, start in enumerate(starts):
        end = starts[k + 1].start() if k + 1 < len(starts) else len(text)
        end = min([end, *(at for at, _ in parts if start.start() < at < end)])
        block = text[start.end() : end]
        if solution := _SOLUTION.search(block):
            block = block[: solution.start()]
        pictures = [path for path, _ in _IMAGE.findall(block)]
        if any(p.lower().endswith((".wmf", ".emf")) for p in pictures):
            continue  # MathType objects come out as pictures: read this question from the page images instead
        block = _IMAGE.sub(" ", block)
        part = next((code for at, code in reversed(parts) if at < start.start()), "")
        stem, options = _split_choices(block)
        if stem and "$" in stem + "".join(options):  # only a question that has formulas needs this reading
            out.setdefault((part, int(start.group(1))), DocxReading(stem, options))
    return out


def read_docx_formulas(raw_bytes: bytes) -> dict[tuple[str, int], DocxReading]:
    """See the module docstring. Blocking (pandoc): run it in a thread."""
    markdown = _pandoc_docx_markdown(raw_bytes)
    return parse_docx_markdown(markdown) if markdown else {}


def _pandoc_docx_markdown(raw_bytes: bytes) -> str:
    try:
        import pypandoc
    except ImportError:  # pragma: no cover - pypandoc is a runtime dependency
        return ""
    with tempfile.TemporaryDirectory(prefix="docx-math-") as tmp:
        path = Path(tmp) / "paper.docx"
        path.write_bytes(raw_bytes)
        try:
            return pypandoc.convert_file(
                str(path), to="markdown-simple_tables-multiline_tables-grid_tables", extra_args=["--wrap=none"]
            )
        except (RuntimeError, OSError) as exc:
            log.info("pandoc could not read the Word paper: %s", exc)
            return ""


def extract_docx_study_markdown(raw_bytes: bytes) -> str:
    """Convert a Word study guide to clean Markdown while preserving Word OMML (`$...$`) formulas.

    Returns empty string when pandoc is unavailable or produces no readable text (caller falls back to
    `extract_docx_plain_text`). Blocking (pandoc): call via `asyncio.to_thread` from async code."""
    markdown = _pandoc_docx_markdown(raw_bytes)
    if not markdown:
        return ""
    cleaned = _clean(markdown)
    # Strip pandoc image links (`![](media/image1.png){...}`), heading `#` prefixes, and quote markers.
    cleaned = _IMAGE.sub(" ", cleaned)
    lines = []
    for raw_line in cleaned.splitlines():
        line = re.sub(r"^\s{0,3}(?:#{1,6}|>+)\s*", "", raw_line).rstrip()
        lines.append(line)
    text = "\n".join(lines).strip()
    return text if "$" in text else ""
