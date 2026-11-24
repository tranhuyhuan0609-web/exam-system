"""A05 study guides cut per "Dạng": method, notes and worked examples (statement and solution apart)."""

from __future__ import annotations

from app.modules.parsers.public import clean_study_guide_text, split_study_guide, split_study_guide_by_dang

GUIDE = """CHUYÊN ĐỀ: ĐƯỜNG HYPEBOL
A. TÓM TẮT LÝ THUYẾT
Hypebol là tập hợp các điểm M thỏa mãn |MF1 - MF2| = 2a.
Công thức:
$c^2 = a^2 + b^2$
G
N
Ơ
Trang 1/15
B. PHÂN DẠNG VÀ PHƯƠNG PHÁP GIẢI
Dạng 1: Xác định các yếu tố của hypebol
1. Phương pháp giải
Bước 1: Đưa về dạng chính tắc. Bước 2: Đọc a, b rồi tính c.
Chú ý: tiêu cự là 2c.
2. Ví dụ minh họa
Ví dụ 1: Tìm tiêu cự của hypebol $\\frac{x^2}{9} - \\frac{y^2}{16} = 1$.
Lời giải:
Ta có $c^2 = 9 + 16 = 25$ nên $2c = 10$.
Ví dụ 2. Giải phương trình đường tiệm cận của hypebol trên.
Hướng dẫn giải
Tiệm cận là $y = \\pm \\frac{4}{3} x$.
3. Bài tập vận dụng
Câu 1: Tiêu cự của hypebol $x^2 - y^2 = 1$ là
DẠNG 02 - Viết phương trình chính tắc
Phương pháp: dùng hệ thức $c^2 = a^2 + b^2$.
VD 1: Viết phương trình hypebol có $a = 3$, $c = 5$.
Giải: $b^2 = 16$.
Dạng III. Bài toán thực tế
Ví dụ: Tháp làm mát có mặt cắt là hypebol.
BÀI TẬP TỰ LUYỆN
Câu 1: Hypebol $\\frac{x^2}{4} - y^2 = 1$ có a bằng
"""


def test_every_dang_gets_its_method_notes_and_worked_examples_in_order() -> None:
    sections, exercises = split_study_guide_by_dang(GUIDE)
    assert [(s.dang_index, s.dang_title) for s in sections] == [
        (None, "Tóm tắt lý thuyết & Công thức trọng tâm"),
        (1, "Dạng 1: Xác định các yếu tố của hypebol"),
        (2, "Dạng 2: Viết phương trình chính tắc"),
        (3, "Dạng 3: Bài toán thực tế"),
    ]
    common, first, second, third = sections
    assert [b.block_type for b in common.blocks] == ["THEORY_SUMMARY", "THEORY_SUMMARY", "FORMULA_BOX"]
    assert all("PHÂN DẠNG" not in b.text and "Trang 1" not in b.text for b in common.blocks)
    assert [b.block_type for b in first.blocks] == ["METHOD_STEPS", "TIP_WARNING", "WORKED_EXAMPLE", "WORKED_EXAMPLE"]
    one, two = first.blocks[2], first.blocks[3]
    assert one.heading == "Ví dụ 1" and one.problem.startswith("Tìm tiêu cự") and one.solution.endswith("$2c = 10$.")
    assert two.problem.startswith("Giải phương trình")  # "Giải phương trình" is a statement, not a solution heading
    assert two.solution == "Tiệm cận là $y = \\pm \\frac{4}{3} x$."
    assert "Bài tập vận dụng" not in "".join(b.text for b in first.blocks)
    assert [b.block_type for b in second.blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE"]
    assert second.blocks[1].solution == "$b^2 = 16$."
    assert [b.block_type for b in third.blocks] == ["WORKED_EXAMPLE"] and third.blocks[0].solution is None
    # the exercises of a Dạng and those of the file go to the exam reader, untouched
    assert exercises.startswith("3. Bài tập vận dụng\nCâu 1: Tiêu cự") and "BÀI TẬP TỰ LUYỆN\nCâu 1" in exercises


def test_the_margin_watermark_and_page_numbers_are_dropped_but_short_runs_are_kept() -> None:
    assert clean_study_guide_text("Đầu\nG\nN\nƠ\nTrang 2 / 15\n\n\n\nCuối") == "Đầu\n\nCuối"
    assert clean_study_guide_text("Đáp án\nA\nB\nHết") == "Đáp án\nA\nB\nHết"  # two letters are content


def test_a_file_without_dang_is_one_section_and_the_old_split_still_reads_examples() -> None:
    sections, exercises = split_study_guide_by_dang("Lý thuyết:\nĐịnh nghĩa.\nBÀI TẬP TRẮC NGHIỆM\nCâu 1: x")
    assert len(sections) == 1 and sections[0].dang_index is None and exercises.startswith("BÀI TẬP TRẮC NGHIỆM")
    split = split_study_guide("Phương pháp giải:\nBước 1.\nVí dụ 1: Tính $1+1$.\nLời giải: Bằng $2$.")
    assert [b.block_type for b in split.blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE"]
    assert split.blocks[1].text == "Tính $1+1$.\n\nLời giải:\nBằng $2$."


def test_drive_ingest_stores_the_statement_and_the_solution_of_an_example_apart() -> None:
    from app.modules.drive_sync.internal.auto_ingest import study_guide_blocks

    blocks = study_guide_blocks("Ví dụ 1: Tính $1+1$.\nLời giải: Bằng $2$.", title="X", source={"drive_file_id": "f"})
    assert [b.block_type for b in blocks] == ["WORKED_EXAMPLE"]
    payload = blocks[0].payload_json
    assert payload["text"] == "Tính $1+1$." and payload["solution_md"] == "Bằng $2$."
    assert payload["heading"] == "Ví dụ 1"


def _hint(code_path: str, name: str):
    import uuid

    from app.infrastructure.ai_solver import TaxonomyHint

    return TaxonomyHint(id=uuid.uuid4(), code=code_path.replace(".", "_"), name=name, code_path=code_path)


def test_a_dang_is_matched_to_its_skill_node_by_title_then_by_number() -> None:
    from app.modules.drive_sync.internal.study_dang import match_dang_sections, skill_children

    lesson = _hint("k12.math.toan_10.c7.b22", "Ba đường conic")
    d1 = _hint("k12.math.toan_10.c7.b22.d1", "Dạng 1: Viết phương trình chính tắc của hypebol")
    d2 = _hint("k12.math.toan_10.c7.b22.d2", "Dạng 2: Xác định các yếu tố")
    other = _hint("k12.math.toan_10.c7.b23.d1", "Dạng 1: Bài khác")
    children = skill_children((d2, other, lesson, d1), lesson)
    assert children == (d1, d2)
    sections, _ = split_study_guide_by_dang(GUIDE)
    matches = {m.section.dang_index: (m.skill, m.by) for m in match_dang_sections(sections, children)}
    assert matches[1] == (d2, "TITLE"), "Dạng 1 of the file is about the elements: the node named so, not d1"
    assert matches[2] == (d1, "TITLE")
    assert matches[3] == (None, "NONE"), "no d3 yet: the caller creates it"


def test_the_ingest_plans_one_item_per_dang_and_one_for_a_file_named_after_a_dang() -> None:
    import asyncio

    from app.modules.drive_sync.internal.thpt_ingest import _plan_theory_items, _ScopeMaps

    lesson = _hint("k12.math.toan_10.c7.b22", "Hypebol")
    skills = [_hint(f"k12.math.toan_10.c7.b22.d{n}", f"Dạng {n}") for n in (1, 2, 3)]
    nodes = (lesson, *skills)
    maps = _ScopeMaps(nodes, {h.code_path: h.id for h in nodes}, {h.id: h for h in nodes}, {}, {})
    items = asyncio.run(
        _plan_theory_items(maps, entry_name="Hypebol_GV.pdf", doc_text=GUIDE, slug="hb", tax_id=lesson.id, curr_id=None)
    )
    assert [(i.slug, i.content_type) for i in items] == [("hb", None), ("hb-d1", "LESSON"), ("hb-d2", "LESSON"),
                                                         ("hb-d3", "LESSON")]  # fmt: skip
    assert [i.taxonomy_node_id for i in items] == [lesson.id, *(s.id for s in skills)]
    assert items[1].title == "Dạng 1: Xác định các yếu tố của hypebol"

    named = asyncio.run(
        _plan_theory_items(
            maps, entry_name="Bài 04_Dạng 03_Phương trình hypebol_GV.pdf", doc_text=GUIDE, slug="hb3",
            tax_id=lesson.id, curr_id=None,
        )
    )  # fmt: skip
    assert len(named) == 1 and named[0].taxonomy_node_id == skills[2].id, "the file names its Dạng: d3"


CIRCLE_NESTED_GUIDE = """Chương 7. ĐƯỜNG TRÒN
A. LÝ THUYẾT CẦN NHỚ
1. Phương trình đường tròn
$(x-a)^2 + (y-b)^2 = R^2$
2. Phương trình tiếp tuyến của đường tròn
Dạng 1: Tiếp tuyến tại điểm $M_0 \\in (C)$
Bước 1: Tìm tâm $I$.
Dạng 2: Tiếp tuyến song song đường thẳng $\\Delta$
3. Vị trí tương đối của đường tròn
2 GV. Phan Nhật Linh - SĐT: 0999999999
B. PHÂN DẠNG VÀ PHƯƠNG PHÁP GIẢI
Dạng 1: Xác định các yếu tố của đường tròn
Phương pháp giải:
Đưa phương trình về dạng $(x-a)^2 + (y-b)^2 = R^2$.
Ví dụ 1: Tìm tâm đường tròn $x^2 + y^2 - 2x + 4y - 4 = 0$.
Lời giải:
Bài 1: Ta có $I(1; -2)$ và $R = 3$.
BÀI TẬP TỰ LUYỆN
Dạng 1: Bài tập tự luyện đường tròn
Câu 1: Tìm bán kính.
"""


def test_nested_dangs_inside_theory_and_trailing_exercises_do_not_collide() -> None:
    sections, exercises = split_study_guide_by_dang(CIRCLE_NESTED_GUIDE)
    assert [(s.dang_index, s.dang_title) for s in sections] == [
        (None, "Tóm tắt lý thuyết & Công thức trọng tâm"),
        (1, "Dạng 1: Xác định các yếu tố của đường tròn"),
    ]
    common_text = "\n".join(b.text for b in sections[0].blocks)
    assert "Tiếp tuyến tại điểm" in common_text
    assert "Vị trí tương đối" in common_text
    assert "Phan Nhật Linh" not in common_text
    d1_blocks = sections[1].blocks
    assert [b.block_type for b in d1_blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE"]
    assert "R = 3" in (d1_blocks[1].solution or "")
    assert "BÀI TẬP TỰ LUYỆN" in exercises

    # Also verify split_study_guide does not truncate at "PHẦN I. TÓM TẮT LÝ THUYẾT" or "Bài 1:"
    ph_i = (
        "PHẦN I. TÓM TẮT LÝ THUYẾT\nĐịnh nghĩa vectơ.\n"
        "Ví dụ 1: Cho tam giác.\nLời giải:\nBài 1: Xét tổng.\nBÀI TẬP VẬN DỤNG\nCâu 1: Cho $a$."
    )
    split = split_study_guide(ph_i)
    assert "Định nghĩa vectơ" in split.blocks[0].text
    assert split.blocks[1].block_type == "WORKED_EXAMPLE" and "Xét tổng" in (split.blocks[1].solution or "")
    assert split.exercises_text.startswith("BÀI TẬP VẬN DỤNG")


def test_omnibus_duplicate_dang_numbers_get_unique_slugs() -> None:
    import asyncio

    from app.modules.drive_sync.internal.thpt_ingest import _plan_theory_items, _ScopeMaps

    omnibus = "Dạng 1: Đơn điệu\nPhương pháp: xét y'.\nDạng 1: Cực trị\nPhương pháp: lập BBT."
    lesson = _hint("k12.math.toan_12.c1.b1", "Đơn điệu")
    d1 = _hint("k12.math.toan_12.c1.b1.d1", "Dạng 1: Đơn điệu")
    nodes = (lesson, d1)
    maps = _ScopeMaps(nodes, {h.code_path: h.id for h in nodes}, {h.id: h for h in nodes}, {}, {})
    items = asyncio.run(
        _plan_theory_items(
            maps, entry_name="Tong_hop.pdf", doc_text=omnibus, slug="tong-hop", tax_id=lesson.id, curr_id=None
        )
    )
    slugs = [i.slug for i in items]
    assert slugs == ["tong-hop-d1", "tong-hop-d1-2"]


def test_solved_exercises_become_worked_examples_when_no_vi_du_exists() -> None:
    from app.modules.parsers.public import has_broken_study_math

    doc = (
        "Phương pháp:\nTính góc bằng công thức $\\cos \\varphi$.\n"
        "BÀI TẬP TỰ LUẬN\n"
        "Bài tập 1: Cho $d_1: x - y = 0$ và $d_2: x + y = 0$.\n"
        "Lời giải:\nHai đường thẳng vuông góc nên góc bằng $90^\\circ$.\n"
        "Bài tập 2: Cho $d: 2x + y - 1 = 0$.\n"
        "Lời giải:\nKhoảng cách bằng $\\frac{1}{\\sqrt{5}}$.\n"
    )
    split = split_study_guide(doc)
    assert [b.block_type for b in split.blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE", "WORKED_EXAMPLE"]
    assert split.blocks[1].solution == "Hai đường thẳng vuông góc nên góc bằng $90^\\circ$."
    assert not has_broken_study_math(doc)
    assert has_broken_study_math("Ta có:\nd\n1\n=\n2\n+\n3\nx\n.")


def test_study_guide_vision_reader_cleans_broken_pdf_pages() -> None:
    import asyncio
    import json

    import httpx

    from app.infrastructure.ai_solver import AiSolver
    from tests.ai_fakes import ai_settings

    reply = {
        "markdown": (
            "Dạng 1: Góc và khoảng cách\n"
            "Phương pháp giải:\n"
            "Áp dụng công thức $\\cos(d_1, d_2) = \\frac{|a_1a_2 + b_1b_2|}{\\sqrt{a_1^2+b_1^2}\\sqrt{a_2^2+b_2^2}}$.\n"
            "Ví dụ 1: Tính góc.\nLời giải:\nTa có $\\cos\\varphi = 0$ nên $\\varphi = 90^\\circ$."
        )
    }

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]})

    solver = AiSolver(ai_settings(), transport=httpx.MockTransport(handler))
    md = asyncio.run(solver.read_study_guide_pages([b"fake-png"], title="Bài 02 Góc", text_hint="c o s"))
    assert md is not None and "\\frac{|a_1a_2 + b_1b_2|}" in md
    sections, _ = split_study_guide_by_dang(md)
    assert len(sections) == 1 and [b.block_type for b in sections[0].blocks] == ["METHOD_STEPS", "WORKED_EXAMPLE"]
