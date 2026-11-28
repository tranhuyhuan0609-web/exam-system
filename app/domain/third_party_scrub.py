"""Remove third-party branding from harvested question text (pure).

Papers on the public Drive carry their publishers' marks inside the questions themselves, not only in page headers
(which the PDF reader already drops): `TikTok @thptqg2025`, a group's name and phone number under a solution, a link
to a fan page, a source tag such as `(Sở GD Hà Tĩnh 2025 – Lần 1)` glued to a stem. Questions filed in H2Edu's own
bank keep none of them: the source stays only in the question's provenance (internal), and the learner-facing text
is clean, ready for H2Edu's own branding.

Only whole credit lines, handles, links, phone numbers and source tags are removed; math, parentheses holding an
expression and ordinary words are left alone.
"""

from __future__ import annotations

import re

# A whole line that is only a credit / promotion.
_CREDIT_LINE = re.compile(
    r"^\s*(?:[-–•*]\s*)?(?:"
    r"tik\s*tok\b.*|facebook\b.*|fb\s*[:.].*|fanpage\b.*|zalo\b.*|group\b\s*[:.].*|nhóm\s+zalo.*|youtube\b.*|"
    r"biên\s*soạn\s*[:.].*|người\s+soạn\s*[:.].*|giáo\s*viên\s*soạn.*|gv\s*(?:soạn\s*)?[:.].*|"
    r"tài\s+liệu\s+(?:được\s+)?(?:chia\s+sẻ|sưu\s+tầm|biên\s+soạn)\s+bởi.*|bản\s+quyền\s+(?:thuộc|của).*|"
    r"(?:sđt|đt|hotline|liên\s+hệ)\s*[:.]?\s*\+?\d[\d\s.\-]{7,}.*|"
    r"(?:nhóm|tổ)\s+(?:word|gv|giáo\s+viên)\b.*|strong\s+team\b.*|n?gvtvn\b.*|"
    r"(?:trang|page)\s+\d+(?:\s*(?:/|of)\s*\d+)?"
    r")\s*$",
    re.IGNORECASE | re.MULTILINE,
)
# Inline marks: handles, links, phone numbers.
_INLINE = (
    re.compile(r"\(?\s*tik\s*tok\s*:?\s*@\s?[\w.]+\s*\)?", re.IGNORECASE),
    re.compile(r"(?<![\w$\\])@[A-Za-z_][\w.]{2,}"),
    re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE),
    re.compile(r"\b[\w-]+\.(?:vn|com|net|edu\.vn|info)(?:/\S*)?\b", re.IGNORECASE),
    re.compile(r"(?<![\d.,])(?:\+84|0)(?:[\s.]?\d){9,10}(?![\d.,])"),
)
# A source tag at the start or the end of a stem: `(Sở GD&ĐT Hà Tĩnh – 2025)`, `[Chuyên Vinh L1]`.
_SOURCE_WORDS = (
    r"sở\s*(?:gd|giáo)|sgd|chuyên\s+\w|thpt|trường|liên\s+trường|cụm\b|đề\s+thi|thi\s+thử|kscl|ktcl|"
    r"lần\s*\d|minh\s+họa|tham\s+khảo|bgd|bộ\s+gd|quốc\s+gia|thptqg|20[12]\d"
)
_TAG = r"[\[(](?=[^\[\]()]*(?:" + _SOURCE_WORDS + r"))[^\[\]()$\\=^_{}]{3,90}[\])]"
_LEADING_TAG = re.compile(r"^(\s*(?:câu\s*\d+\s*[.:)]?\s*)?)" + _TAG + r"\s*[:.\-–]?\s*", re.IGNORECASE)
_TRAILING_TAG = re.compile(r"\s*" + _TAG + r"\s*\.?\s*$", re.IGNORECASE)


# A Markdown image pointing at an outside URL: `$![](https://lh3.googleusercontent.com/d/1-v_v_v…)$`. A model that
# reads a page sometimes writes one where the figure was; the real figure is always stored in the stem's `media`.
_FAKE_IMAGE_LINK = re.compile(r"\$?!\[[^\]\n]*\]\(\s*(?:https?:)?//[^)\s]*\s*\)\$?", re.IGNORECASE)


def strip_fake_image_links(text: str | None) -> str | None:
    """`text` without Markdown images that link outside (None stays None)."""
    if not text or "](" not in text:
        return text
    out = _FAKE_IMAGE_LINK.sub("", text)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"[ \t]+\n|\n[ \t]+", "\n", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def scrub_third_party(text: str | None) -> str | None:
    """`text` without third-party credits, handles, links, phone numbers or source tags (None stays None)."""
    if not text:
        return text
    out = _CREDIT_LINE.sub("", strip_fake_image_links(text) or "")
    for pattern in _INLINE:
        out = pattern.sub("", out)
    out = _LEADING_TAG.sub(r"\1", out, count=1)
    out = _TRAILING_TAG.sub("", out, count=1)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def scrub_options(options: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(scrub_third_party(o) or "" for o in options)
