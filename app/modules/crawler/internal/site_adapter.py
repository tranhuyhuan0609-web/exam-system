"""A02 site adapters: the questions a source's site adapter (A05 `parsers.public.parse_site_page`) reads from a page,
in the shape C01's machine intake takes (`RawQuestion`).

A crawler source names its adapter by `adapter_key` = the `site_id` of ``configs/sites/<site_id>.yaml``. The page's
own key is kept (`source_answer`: the AI keeps it and only tags topic and difficulty, or flags a disagreement), its
worked solution too (`source_solution`), and formulas typed as plain text become LaTeX (`normalize_plain_math`).

A question that shows a picture on the source is not imported yet: its images would have to be fetched one by one
through the crawl guards and stored as assets; it is reported (`HAS_REMOTE_IMAGES`) so the source can be reviewed.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.modules.parsers.public import ParsedPage, ParsedQuestion, normalize_plain_math, parse_site_page, site_config
from app.modules.questions.public import RawQuestion

ITEM_TYPES = {"MULTIPLE_CHOICE": "SINGLE_CHOICE", "TRUE_FALSE": "CLUSTER_TRUE_FALSE", "SHORT_ANSWER": "SHORT_NUMERIC"}
_LETTERS = "ABCDEFGH"


@dataclass(frozen=True, slots=True)
class AdaptedPage:
    questions: tuple[RawQuestion, ...]
    skipped: tuple[tuple[str, str], ...]  # (label, reason)
    title: str


def has_site_adapter(adapter_key: str | None) -> bool:
    return site_config(adapter_key) is not None


def _answer(q: ParsedQuestion, item_type: str) -> str | None:
    if item_type == "SINGLE_CHOICE":
        right = [i for i, c in enumerate(q.choices) if c.get("is_correct")]
        return _LETTERS[right[0]] if len(right) == 1 else None
    if item_type == "CLUSTER_TRUE_FALSE":
        return " ".join("Đ" if c.get("is_correct") else "S" for c in q.choices) if len(q.choices) == 4 else None
    return q.accepted_answers[0] if q.accepted_answers else None


def raw_questions(page: ParsedPage, url: str) -> AdaptedPage:
    out: list[RawQuestion] = []
    skipped: list[tuple[str, str]] = []
    for q in page.questions:
        label = q.external_id or url
        item_type = ITEM_TYPES.get(q.question_type)
        if item_type is None:
            skipped.append((label, f"UNSUPPORTED_TYPE:{q.question_type}"))
            continue
        if q.images or "[[img:" in q.content:
            skipped.append((label, "HAS_REMOTE_IMAGES"))
            continue
        out.append(
            RawQuestion(
                item_type=item_type,
                stem_text=normalize_plain_math(q.content),
                options=tuple(normalize_plain_math(str(c.get("content", ""))) for c in q.choices)
                if item_type != "SHORT_NUMERIC"
                else (),
                source_answer=_answer(q, item_type),
                source_label=label,
                source_solution=normalize_plain_math(q.explanation) or None,
            )
        )
    return AdaptedPage(tuple(out), tuple(skipped), page.title)


def read_site_page(adapter_key: str, body: bytes, url: str) -> AdaptedPage:
    """Parse a fetched detail page with the source's adapter (pure, no I/O)."""
    html = body.decode("utf-8", errors="replace")
    return raw_questions(parse_site_page(adapter_key, html, url), url)
