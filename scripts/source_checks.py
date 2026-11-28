"""Checks of a transcription against the document it was copied from (authoring/*/src/<id>/de.md), no AI.

An agent may misread, skip or invent; these checks compare what it wrote with the source text itself:

* `fidelity(stem, source)`: the share of the stem's 4-word phrases (formulas and punctuation set aside) that also
  occur in the source. A copied stem scores near 1; an invented one (another question's data) scores low.
* `marked_keys(source, stem)`: the answer letters the source marks for that question: <u>B</u>, ==B==, "Chọn B",
  "Đáp án: B", around every place the stem's opening words occur (the question and its worked solution).
* `answer_table(source)`: a printed key table (`**1.C** | **2.A** …`) of part I.
* `source_question_count(source)`: how many distinct questions the source holds, by part ("PHẦN I … Câu 12").
"""

from __future__ import annotations

import re
import unicodedata

_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$|⟦CT⟧", re.S)
_WORD = re.compile(r"[^\W\d_]{2,}", re.U)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = _MATH.sub(" ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)(\{[^}]*\})?|<[^>]+>|[*_=\\>#`|]", " ", text)
    return text.lower()


def _words(text: str) -> list[str]:
    return _WORD.findall(_plain(text))


def _shingles(words: list[str], n: int = 4) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(max(0, len(words) - n + 1))}


class SourceText:
    """A source document prepared once for many questions."""

    def __init__(self, markdown: str) -> None:
        self.raw = unicodedata.normalize("NFC", markdown or "")
        self.plain = _plain(self.raw)
        self.shingles = _shingles(_WORD.findall(self.plain))


def fidelity(stem: str, source: SourceText, options: list[str] | None = None) -> float | None:
    """Share of the question's 4-word phrases (stem, then options or statements) found in the source; None for a
    question with too few words to judge."""
    grams = _shingles(_words(stem)) | set().union(*(_shingles(_words(o)) for o in options or []))
    if len(grams) < 3:
        return None
    return sum(1 for g in grams if g in source.shingles) / len(grams)


_KEY_MARK = re.compile(
    r"<u>\s*\**\s*([A-D])\b|==\s*\**\s*(?:<u>)?\s*([A-D])\s*[.)]|ch[oọ]n\s+(?:đáp\s+án\s+)?\**([A-D])\b"
    r"|đáp\s+án\s*(?:đúng)?\s*(?:là)?\s*[:.]?\s*\**([A-D])\b",
    re.I,
)
# the next question: `**Câu 7.**`, or a numbered list item `7.  **\[2\]**` as pandoc writes Word numbering
_NEXT_QUESTION = re.compile(r"\n\s*(?:\**\s*c[âa]u\s*\d+\s*[.:]|\d{1,3}\.\s+\**\s*\\?\[)", re.I)


def locate(source: SourceText, stem: str) -> list[tuple[int, int]]:
    """Where this question sits in the source: (start, end) in the raw text of each place its most distinctive
    5-word phrase occurs (the question, and its worked solution). Empty when the stem has no phrase that occurs only
    once or twice (generic wording such as "Hàm số nghịch biến trên khoảng nào"): then nothing is checked rather than
    another question's text."""
    words = _words(stem)
    best: list[tuple[int, int]] = []
    for i in range(max(0, len(words) - 4)):
        probe = r"[\W_]+".join(re.escape(w) for w in words[i : i + 5])
        spans = [m.span() for m in re.finditer(probe, source.raw, re.I)]
        if 1 <= len(spans) <= 2 and (not best or len(spans) < len(best)):
            best = spans
            if len(spans) == 1:
                break
    return best


def _windows(source: SourceText, stem: str, limit: int = 3000) -> list[str]:
    out = []
    for start, end in locate(source, stem):
        # back to the start of the question (the phrase may sit mid-stem), then on to the next question
        head = source.raw.rfind("\n", 0, start)
        window = source.raw[head + 1 : end + limit]
        stop = _NEXT_QUESTION.search(window, end - head)
        out.append(window[: stop.start()] if stop else window)
    return out


def all_marked_keys(source: SourceText, stem: str) -> set[str]:
    """The option letters the source marks for this question: <u>B</u>, ==B.==, "Chọn B", "Đáp án: B", at every
    place the question occurs (the paper and its worked solution). Empty when it cannot be located for sure."""
    found: set[str] = set()
    for window in _windows(source, stem, 1800):
        for k in _KEY_MARK.finditer(window):
            found.add(next(g for g in k.groups() if g).upper())
    return found


_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])")


def _numbers(text: str) -> set[str]:
    """Numbers of a text as written values (`4,47` and `4.47` are one), two characters or more (single digits are
    everywhere: they prove nothing)."""
    out = set()
    for raw in _NUMBER.findall(text or ""):
        value = raw.replace(",", ".")
        if len(value.replace(".", "")) >= 2:
            out.add(value.rstrip("0").rstrip(".") if "." in value else value)
    return out


def question_windows(source: SourceText, stem: str) -> str:
    """The source text of this question (every place it is located, up to the next question)."""
    return "\n".join(_windows(source, stem))


def numbers_not_in_source(source: SourceText, stem: str) -> set[str] | None:
    """The stem's numbers that its own place in the source never shows (an invented datum); None when the question
    cannot be located in the source (its opening words are not there)."""
    window = question_windows(source, stem)
    if not window:
        return None
    return _numbers(stem) - _numbers(window)


def answer_table(source: SourceText) -> dict[int, str]:
    """Part I keys from a printed table `| **1.C** | **2.A** |` (first table only)."""
    at = source.raw.lower().find("bảng đáp án")
    if at < 0:
        return {}
    return {
        int(n): a.upper() for n, a in re.findall(r"\b(\d{1,2})\s*[.:]\s*\**\s*([A-D])\b", source.raw[at : at + 1500])
    }


_PART = re.compile(r"ph[ầa]n\s+(iv|iii|ii|i|[1-4])\b", re.I)
_QUESTION = re.compile(r"(?:^|\n)\s*(?:\d+\.\s+)?\**\s*(?:\\\[)?\s*c[âa]u\s*(\d{1,3})\s*[.:\]]", re.I)


def source_question_count(source: SourceText) -> int:
    """Distinct (part, number) questions of the source: a lower bound of what a full transcription holds."""
    seen: set[tuple[str, int]] = set()
    part = ""
    for line in source.raw.splitlines():
        if (p := _PART.search(line)) and len(line) < 400:
            part = p.group(1).lower()
        if q := _QUESTION.match("\n" + line):
            seen.add((part, int(q.group(1))))
    return len(seen)
