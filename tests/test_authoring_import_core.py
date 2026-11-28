"""Authored question / lesson files (scripts/authoring_import.py): parsing and checks, no database."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("authoring_import", ROOT / "scripts" / "authoring_import.py")
assert _spec and _spec.loader
ai = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ai
_spec.loader.exec_module(ai)


def _q(**over: object) -> dict:
    base = {
        "id": "toan12-c1b1d2-001", "skill": "toan-12.c1.b1.d2", "item_type": "SINGLE_CHOICE", "difficulty": "TH",
        "stem": "Hàm số $y = x^3 - 3x$ nghịch biến trên khoảng nào?", "options": ["$(-1;1)$", "a", "b", "c"],
        "answer": "A", "solution": "Ta có $y' = 3x^2 - 3 < 0$ khi $-1 < x < 1$.",
    }  # fmt: skip
    return {**base, **over}


def test_the_shipped_examples_are_valid() -> None:
    lines = (ROOT / "authoring/questions/out/_example.jsonl").read_text(encoding="utf-8").splitlines()
    parsed = [ai.parse_question(json.loads(line)) for line in lines if line.strip()]
    assert [q.errors for q in parsed] == [[], [], []]
    assert parsed[0].stable_code == "AUTH-TOAN12-C1B1D2-EX01"
    lesson = ai.parse_lesson((ROOT / "authoring/lessons/out/_example.md").read_text(encoding="utf-8"))
    assert lesson.errors == []
    assert [b for b, _ in lesson.blocks] == [
        "THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "WORKED_EXAMPLE", "TIP_WARNING",
    ]  # fmt: skip
    example = lesson.blocks[3][1]
    assert example["text"].startswith("Tìm các khoảng đơn điệu") and "solution_md" in example


def test_question_checks() -> None:
    assert ai.parse_question(_q()).errors == []
    assert any("answer" in e for e in ai.parse_question(_q(answer="E")).errors)
    assert any("options" in e for e in ai.parse_question(_q(options=["x", "y", "z"])).errors)
    assert any("unpaired" in e for e in ai.parse_question(_q(stem="Tính $x + 1 với x = 2.")).errors)
    assert any("solution" in e for e in ai.parse_question(_q(solution="")).errors)
    assert any("id" in e for e in ai.parse_question(_q(id="A B")).errors)
    tf = ai.parse_question(_q(item_type="CLUSTER_TRUE_FALSE", answer="ĐSĐS", options=["p", "q", "r", "s"]))
    assert tf.errors == []
    short = ai.parse_question(_q(item_type="SHORT_NUMERIC", options=[], answer="0,25", sympy="Rational(1,4)"))
    assert short.errors == [] and short.sympy == "Rational(1,4)"
    too_long = ai.parse_question(_q(item_type="SHORT_NUMERIC", options=[], answer="12345"))
    assert any("answer" in e for e in too_long.errors)


def test_marks_and_made_up_images_are_cleaned() -> None:
    q = ai.parse_question(_q(stem="Cho hàm số như sau. TikTok @thptqg2025\n$![](https://x.com/a.png)$\nTính $y'$."))
    assert "TikTok" not in q.stem and "https" not in q.stem


def test_lesson_checks() -> None:
    bad = ai.parse_lesson("---\nid: X\n---\nchỉ có chữ")
    assert any(e.startswith("id") for e in bad.errors)
    assert any(e.startswith("title") for e in bad.errors)
    assert any(e.startswith("node") for e in bad.errors)


def test_inspired_questions_are_marked_derivative() -> None:
    assert ai.parse_question(_q()).rights is None
    q = ai.parse_question(_q(inspired_by="GDRIVE-1OP6oCxTHNsS-Q003"))
    assert q.errors == [] and q.rights == "ALLOWED_DERIVATIVE"
    lesson = ai.parse_lesson("---\nid: hoa12-b1\ntitle: Ester – lý thuyết\nnode: hoa-hoc-12.c1.b1\n"
                             "inspired_by: Chuyên đề ester.docx\n---\n## Lý thuyết\nEster là ...")  # fmt: skip
    assert lesson.errors == [] and lesson.inspired_by == "Chuyên đề ester.docx"


def test_skill_proposals() -> None:
    example = json.loads((ROOT / "authoring/skills/out/_example.json").read_text(encoding="utf-8"))
    ok = ai.parse_skills(example)
    assert ok.errors == [] and ok.skills[0] == ("d1", "Dạng 1: Cấu tạo, đồng phân và danh pháp ester")
    renamed = ai.parse_skills({"lesson": "x", "skills": [{"name": "Dạng 7: Bài toán đốt cháy"}, "Nhận biết chất béo"]})
    assert [s for _, s in renamed.skills] == ["Dạng 1: Bài toán đốt cháy", "Dạng 2: Nhận biết chất béo"]
    assert ai.parse_skills({"lesson": "x", "skills": ["Chỉ một dạng"]}).errors
    dup = ai.parse_skills({"lesson": "x", "skills": ["Nhận biết ester", "nhận biết ESTER"]})
    assert any("duplicate" in e for e in dup.errors)
