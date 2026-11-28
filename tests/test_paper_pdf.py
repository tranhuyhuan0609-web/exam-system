"""Printable PDFs of a public paper (app/modules/assembly/internal/paper_pdf.py): the HTML that Chromium prints."""

from __future__ import annotations

import uuid

from app.modules.assembly.internal.paper_pdf import (
    PrintItem,
    PrintPaper,
    _key_text,
    file_name,
    key_html,
    paper_html,
    rich,
)


def _paper(*, locked: bool = False) -> PrintPaper:
    items = [
        PrintItem(1, "I", "SINGLE_CHOICE", "AUTH-P-X-Q001", uuid.uuid4(), "Cho $y=x^3$. Hỏi gì?",
                  ["$1$", "$2$", "$3$", "$4$"], [], figures=[("image/png", b"\x89PNG fake")], key="B",
                  solution="Ta có $y'=3x^2$.", locked=locked),
        PrintItem(1, "II", "CLUSTER_TRUE_FALSE", "AUTH-P-X-Q002", uuid.uuid4(), "Xét các mệnh đề.",
                  ["a1", "b1", "c1", "d1"], [], key="a)Đ b)S c)Đ d)S", solution="a) Đúng ..."),
    ]  # fmt: skip
    return PrintPaper("Đề thi thử TN THPT 2025 môn Toán – Trường THPT A (B)", "de-a", uuid.uuid4(), 90, items)


def test_keys_of_each_item_type() -> None:
    assert _key_text("SINGLE_CHOICE", {"correct_option": "c"}) == "C"
    assert _key_text("CLUSTER_TRUE_FALSE", {"statements": {"a": True, "b": False, "c": True, "d": False}}) == (
        "a)Đ b)S c)Đ d)S"
    )
    assert _key_text("SHORT_NUMERIC", {"value": "42.7"}) == "42.7"
    assert _key_text("SHORT_NUMERIC", None) is None


def test_the_paper_has_parts_figures_and_no_key() -> None:
    html = paper_html(_paper())
    assert "PHẦN I." in html and "PHẦN II." in html and "Câu 1." in html
    assert 'class="fig" src="data:image/png;base64,' in html
    assert "Thời gian làm bài: 90 phút" in html
    assert "Ta có" not in html  # the solution belongs to the key file only


def test_the_key_prints_answers_in_italics_and_hides_locked_ones() -> None:
    html = key_html(_paper())
    assert "<td><i>B</i></td>" in html and "Ta có" in html
    locked = key_html(_paper(locked=True))
    assert "<td><i>đang ẩn</i></td>" in locked and "Ta có" not in locked
    assert "tạm ẩn đáp án" in locked


def test_markdown_tables_and_file_names() -> None:
    assert "<table><tr><th>x</th><th>1</th></tr><tr><td>y</td><td>2</td></tr></table>" in rich(
        "Bảng:\n| x | 1 |\n|---|---|\n| y | 2 |"
    )
    paper = _paper()
    assert file_name(paper, "de").endswith("Trường THPT A (B).pdf")
    assert file_name(paper, "dap-an").endswith("– Đáp án và lời giải.pdf")
    assert paper.cache_key("de") != paper.cache_key("dap-an")
