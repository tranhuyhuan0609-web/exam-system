"""TCVN3 (ABC, ".VnTime") text in a PDF is read back as Unicode Vietnamese; nothing else is touched.

The golden corpus of real papers is git-ignored and is run separately (`tests/golden`); these cases pin the rules.
"""

from __future__ import annotations

import pytest

from app.modules.parsers.internal.pdf_extractor import _normalize_line_text
from app.modules.parsers.internal.tcvn3 import looks_like_tcvn3, repair_tcvn3_text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Mét vËt cã ®iÖn tÝch q = 2 C ®Æt trong ®iÖn tr­êng", "Một vật có điện tích q = 2 C đặt trong điện trường"),
        ("C©u 1: Hµm sè y = x^2", "Câu 1: Hàm số y = x^2"),
        ("§¹o hµm cña hµm sè", "Đạo hàm của hàm số"),
    ],
)
def test_tcvn3_lines_become_unicode(raw, expected):
    assert looks_like_tcvn3(raw)
    assert _normalize_line_text(raw) == expected


@pytest.mark.parametrize(
    "line",
    [
        "Tụ điện 5 µF và 3 µF",  # a unit is not a letter
        "Công suất 3 ® của nhãn hiệu",  # one stray sign
        "Cho hàm số y = x^2 + 1",
        "Đạo hàm của hàm số tại một điểm",
        "Điện trở R = 5 Ω",
    ],
)
def test_correct_text_is_left_alone(line):
    assert not looks_like_tcvn3(line)
    assert _normalize_line_text(line) == line


def test_the_older_digraph_table_still_runs_first_and_lines_are_kept_apart():
    assert _normalize_line_text("ÑEÀ KIEÅM TRA") == "ĐỀ KIỂM TRA"
    mixed = "®iÖn trë\nĐiện trở\n5 µF"
    assert repair_tcvn3_text(mixed) == "điện trở\nĐiện trở\n5 µF"
