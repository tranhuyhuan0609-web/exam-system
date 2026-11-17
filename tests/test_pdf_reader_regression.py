"""scripts/pdf_reader_regression.py on synthetic papers: snapshot, compare, and the TCVN3 on/off check."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from tests.pdf_fixtures import A4, PdfSketch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "pdf_reader_regression.py"
spec = importlib.util.spec_from_file_location("pdf_reader_regression", SCRIPT)
tool = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
spec.loader.exec_module(tool)  # type: ignore[union-attr]


def _paper(second_option: str = "B. 4", first_line: str = "Cau 1. Tinh 2 + 2") -> bytes:
    sketch = PdfSketch()
    page = sketch.new_page(*A4)
    page.text(48, 60, first_line, size=11)
    page.text(48, 80, f"A. 3   {second_option}   C. 5   D. 6", size=11)
    page.text(48, 130, "Cau 2. Tinh 3 + 3", size=11)
    page.text(48, 150, "A. 5   B. 6   C. 7   D. 8", size=11)
    return sketch.tobytes()


@pytest.fixture
def corpus(tmp_path):
    folder = tmp_path / "corpus"
    folder.mkdir()
    (folder / "de-1.pdf").write_bytes(_paper())
    return folder


def test_snapshot_then_compare_is_the_same_until_the_reader_changes(corpus, capsys):
    assert tool.main(["snapshot", "--corpus", str(corpus)]) == 0
    stored = json.loads((corpus / "_reader_baseline" / "de-1.pdf.json").read_text(encoding="utf-8"))
    assert len(stored["questions"]) == 2 and stored["lines"]
    assert tool.main(["compare", "--corpus", str(corpus)]) == 0
    assert "de-1.pdf: same" in capsys.readouterr().out

    (corpus / "de-1.pdf").write_bytes(
        _paper(first_line="Cau 1. Tinh 2 + 3")
    )  # the paper moved: a line reads differently
    assert tool.main(["compare", "--corpus", str(corpus)]) == 1
    out = capsys.readouterr().out
    assert "DIFFERENT" in out and "line(s) read differently" in out and "sha256" in out


def test_compare_without_a_baseline_and_an_empty_or_missing_corpus_are_reported(corpus, tmp_path, capsys):
    assert tool.main(["compare", "--corpus", str(corpus)]) == 1
    assert "no baseline" in capsys.readouterr().out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert tool.main(["snapshot", "--corpus", str(empty)]) == 2
    assert tool.main(["snapshot", "--corpus", str(tmp_path / "missing")]) == 2


def test_the_tcvn3_check_changes_nothing_in_a_unicode_paper(corpus, capsys):
    assert tool.main(["tcvn3", "--corpus", str(corpus)]) == 0
    out = capsys.readouterr().out
    assert "changed by TCVN3 0; questions 2, changed 0" in out and "TOTAL lines" in out
    lines, changed_lines, questions, changed_questions = tool.tcvn3_ab(_paper())
    assert (changed_lines, changed_questions) == (0, 0) and lines > 0 and questions == 2
