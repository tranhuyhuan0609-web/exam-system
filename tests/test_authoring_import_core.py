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


def test_transcribed_paper_with_variants() -> None:
    raw = json.loads((ROOT / "authoring/papers/out/_example.json").read_text(encoding="utf-8"))
    paper = ai.parse_paper(raw)
    assert paper.errors == []
    assert paper.exam.title == "Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Ninh Bình"
    assert len(paper.questions) == 5 and len(paper.variants) == 4
    assert paper.stable_code(1) == "AUTH-P-EXAMPLE_ONLY_not_a_real_drive_id_0001-Q001"
    assert paper.variant_code(1, 3) == "AUTH-V-EXAMPLE_ONLY_not_a_real_drive_id_0001-Q001-V3"
    kinds = [v.variant_kind for _, _, v in paper.variants]
    assert kinds == ["NEW_NUMBERS", "HARDER", "TO_TRUE_FALSE", "TO_SHORT_ANSWER"]
    assert all(v.rights == "ALLOWED_DERIVATIVE" for _, _, v in paper.variants)


def test_paper_checks() -> None:
    raw = json.loads((ROOT / "authoring/papers/out/_example.json").read_text(encoding="utf-8"))
    review = ai.parse_paper({**raw, "drive_file_name": "Đề số 3 - Tổ 2.docx", "exam_root": "EXAM25_PHYS_SETS"})
    assert any("not a school" in e for e in review.errors)
    renumbered = [{**q, "number": 6} if q["number"] == 5 else q for q in raw["questions"]]
    gap = ai.parse_paper({**raw, "questions": renumbered})
    assert any("without gaps" in e for e in gap.errors)
    same = json.loads(json.dumps(raw))
    same["questions"][0]["variants"][0]["stem"] = same["questions"][0]["stem"]
    assert any("same stem" in e for e in ai.parse_paper(same).errors)
    bad_kind = json.loads(json.dumps(raw))
    bad_kind["questions"][0]["variants"][0]["kind"] = "COPY"
    assert any("variant_kind" in e for e in ai.parse_paper(bad_kind).errors)


def test_paper_figures_must_be_pictures_of_the_fetched_paper(tmp_path: Path, monkeypatch) -> None:
    raw = json.loads((ROOT / "authoring/papers/out/_example.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(ai, "PAPER_SRC", tmp_path)
    media = tmp_path / raw["drive_file_id"] / "media"
    media.mkdir(parents=True)
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 3), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.save(str(media / "image3.jpg"))

    with_figure = json.loads(json.dumps(raw))
    with_figure["questions"][0]["figures"] = ["media\\image3.jpg"]  # a Windows path is accepted as written
    paper = ai.parse_paper(with_figure)
    assert paper.errors == []
    assert paper.questions[0][1].figures == ["media/image3.jpg"]
    png = ai.figure_png(raw["drive_file_id"], "media/image3.jpg")
    assert png.startswith(b"\x89PNG")  # stored as PNG whatever the paper used

    missing = json.loads(json.dumps(raw))
    missing["questions"][0]["figures"] = ["media/image9.png"]
    assert any("not found" in e for e in ai.parse_paper(missing).errors)
    outside = json.loads(json.dumps(raw))
    outside["questions"][0]["variants"][0]["figures"] = ["../../secret.png"]
    assert any("must be media/" in e for e in ai.parse_paper(outside).errors)


def test_transcribed_topic_documents(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ai, "TOPIC_SRC", tmp_path)
    drive_id = "1RN4T7gTKpTMgeHZBXSUddiqqxSOzN35t"
    harder = {**_q(), "kind": "HARDER", "difficulty": "VD", "stem": "Hàm số $y = x^3 - 12x$ nghịch biến ở đâu?"}
    raw = {"drive_file_id": drive_id, "root": "MATH_12", "questions": [{**_q(), "number": 1, "variants": [harder]}]}
    missing = ai.parse_topic_doc(raw)
    assert any("was not fetched" in e for e in missing.errors)
    (tmp_path / "MATH_12" / drive_id).mkdir(parents=True)
    doc = ai.parse_topic_doc(raw)
    assert doc.errors == []
    assert doc.stable_code(1) == f"AUTH-T-{drive_id}-Q001"
    assert doc.variant_code(1, 1) == f"AUTH-V-{drive_id}-Q001-V1"
    assert doc.variants[0][2].rights == "ALLOWED_DERIVATIVE"


def test_letter_balance_and_heading_codes() -> None:
    assert ai.letter_balance_warning(["A"] * 6 + ["B"] * 2) is not None
    assert ai.letter_balance_warning(list("ABCDABCDAB")) is None
    assert ai.letter_balance_warning(["A", "A"]) is None
    lesson = ai.parse_lesson("---\nid: t-1\ntitle: Cực trị của hàm số\nnode: toan-12.c1.b2\n---\n"
                             "## Phương pháp Dạng 1: Tìm cực trị (`toan-12.c1.b2.d1`)\n1. Tính đạo hàm.")  # fmt: skip
    assert lesson.blocks[0][1]["heading"] == "Phương pháp Dạng 1: Tìm cực trị"


def test_review_verdicts() -> None:
    original = {"code": "GDRIVE-X-Q001", "skill": "toan-10.c5.b12.d2", "item_type": "SHORT_NUMERIC", "difficulty": "TH",
                "stem": "Tìm tứ phân vị thứ nhất của mẫu số liệu $21; 35; 17; 43; 8; 59; 72; 119$.", "options": [],
                "answer": "19", "solution": "Sắp xếp rồi lấy trung vị nửa dưới: $(17 + 21)/2 = 19$."}  # fmt: skip
    ok = ai.parse_review({"code": "GDRIVE-X-Q001", "verdict": "OK", "sympy": "19"}, original)
    assert ok.errors == [] and ok.fixed is not None and ok.fixed.answer == "19" and ok.fixed.sympy == "19"
    fix = ai.parse_review({"code": "GDRIVE-X-Q001", "verdict": "FIX", "answer": "20"}, original)
    assert fix.errors == [] and fix.fixed.answer == "20" and fix.fixed.stem == original["stem"]
    assert ai.parse_review({"code": "GDRIVE-X-Q001", "verdict": "REJECT"}, original).errors  # a reason is required
    assert ai.parse_review({"code": "NOPE", "verdict": "OK"}, None).errors
    assert ai.parse_review({"code": "GDRIVE-X-Q001", "verdict": "MAYBE"}, original).errors
    assert ai._source_link({"provenance": {"label": "Câu 5", "drive_file_id": "abc"}}) == (
        "Câu 5 – https://drive.google.com/file/d/abc/view"
    )
