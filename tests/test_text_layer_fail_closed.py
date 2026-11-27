"""Fail-closed on a broken PDF text layer (MathType / Equation Editor papers): their formulas are never stored, nor
shown in an exam room, as the text layer has them ("s i n x", "uuur AB", "5 2 x 2 + 5 x + 4 = 2 5").

* the detectors, on the very strings the reader gets from a real THPT 2026 paper;
* without an AI, a question with a formula in such a file is left out (`TEXT_UNREADABLE_NO_AI`), one without a
  formula still makes the paper, and a file that is all formulas is refused with a clear reason;
* with an AI that reads the page, the question is stored as the model read it (LaTeX), not as the text layer.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.infrastructure.ai_solver import SolveResult, looks_mathematical, text_layer_artefacts
from app.modules.assembly.internal.from_pdf import stored_text_is_unreadable, text_layer_is_broken
from app.modules.questions.internal.machine_ingest import unreadable_text_layer
from tests.ai_fakes import fake_solver, no_ai_settings
from tests.pdf_fixtures import A4, PdfSketch
from tests.test_teacher_pdf_to_exam_room_db import _q, _upload, world  # noqa: F401  (fixture)

# what PyMuPDF reads from 12.pdf (MathType), question by question
BROKEN = {
    "sin": "Cho hàm số f ( x ) = e x − s i n x . Khẳng định nào dưới dây là đúng?",
    "vector": "uA u urB − uA u ur C = uD u urB − uD u uC r .",
    "arrows": "Cho tứ diện ABCD. Mệnh đề nào dưới đây là mệnh đề đúng?\nuuur uuur uuur uuur",
    "symbol": "Cho hàm số y = f ( x ) xác định, liên tục trên ¡ và có bảng biến thiên",
}
SILENT = "Phương trình 5 2 x 2 + 5 x + 4 = 2 5 có tổng tất cả các nghiệm bằng:"  # 5^(2x²+5x+4) = 25, nothing odd
PLAIN = [
    "Thủ đô của Việt Nam là thành phố nào?",
    "Một người giao hàng đi qua 6 địa điểm, mỗi địa điểm đúng một lần.",
    "Cho hình chóp S.ABCD có đáy ABCD là hình vuông. Mặt phẳng nào vuông góc với (SBD)?",
]


def _result(stem_latex: str | None = None, options_latex: tuple[str, ...] = ()) -> SolveResult:
    return SolveResult(
        answer_schema={"correct_option": "A"}, solved_answer="A", solution_steps=None, difficulty_level="TH",
        taxonomy_node_id=None, answer_source="EXISTING", topic_source="NONE", provider=None,
        stem_latex=stem_latex, options_latex=options_latex,
    )  # fmt: skip


def test_the_marks_of_a_broken_formula_are_seen_and_plain_text_is_not():
    for label, text in BROKEN.items():
        assert text_layer_artefacts(text), label
    assert not text_layer_artefacts(SILENT), "a silent loss: only the file-wide rule catches it"
    for text in PLAIN:
        assert not text_layer_artefacts(text), text
    assert looks_mathematical(SILENT) and looks_mathematical("x = 1") and looks_mathematical("9 0")
    assert not looks_mathematical(PLAIN[0]) and not looks_mathematical(PLAIN[2])


def test_a_question_is_stored_from_its_text_only_when_that_text_can_be_trusted():
    # a broken stem needs the model's reading; a broken option too
    assert unreadable_text_layer(BROKEN["sin"], [], _result()) == "TEXT_UNREADABLE"
    assert unreadable_text_layer(BROKEN["sin"], [], _result("Cho hàm số $f(x)=e^x-\\sin x$.")) is None
    options = ["x = 1", BROKEN["vector"], "x = 3", "x = 4"]
    assert unreadable_text_layer("Chọn đáp án đúng", options, _result("Chọn đáp án đúng")) == "OPTIONS_UNREADABLE"
    read = _result("Chọn đáp án đúng", ("$x=1$", "$\\vec{AB}$", "$x=3$", "$x=4$"))
    assert unreadable_text_layer("Chọn đáp án đúng", options, read) is None
    # in a broken file every formula needs it, a sentence does not; a clean file keeps its text
    assert unreadable_text_layer(SILENT, [], _result(), untrusted=True) == "TEXT_UNREADABLE"
    assert unreadable_text_layer(SILENT, [], _result(), untrusted=False) is None
    assert unreadable_text_layer(PLAIN[0], ["Hà Nội", "Huế", "Đà Nẵng", "Vinh"], _result(), untrusted=True) is None


def test_a_file_is_broken_when_one_question_shows_it_and_old_broken_copies_are_spotted():
    draft = SimpleNamespace(stem_md=PLAIN[0], options_md=("Hà Nội", "Huế", "Đà Nẵng", "Vinh"))
    assert not text_layer_is_broken([draft])
    assert text_layer_is_broken([draft, SimpleNamespace(stem_md=BROKEN["arrows"], options_md=())])
    stored = SimpleNamespace(stem={"text": SILENT}, options=({"key": "A", "text": "− ."},))
    assert stored_text_is_unreadable(stored), "a formula stored without LaTeX"
    fixed = SimpleNamespace(stem={"text": "Phương trình $5^{2x^2+5x+4}=25$ có tổng các nghiệm bằng:"}, options=())
    assert not stored_text_is_unreadable(fixed)
    words = SimpleNamespace(stem={"text": PLAIN[0]}, options=({"key": "A", "text": "Hà Nội"},))
    assert not stored_text_is_unreadable(words)


def _mathtype_like_pdf(only_formulas: bool = False) -> bytes:
    """A paper whose text layer carries MathType marks; the keys are printed so no AI is needed to grade it."""
    sketch = PdfSketch()
    page = sketch.new_page(*A4)
    page.text(48, 36, "DE KIEM TRA - TOAN 12", size=12)
    page.text(48, 80, "Cau 1. Cho tu dien ABCD. Vecto uuur AB bang:", size=11)
    page.text(48, 100, "A. 1   B. 2   C. 3   D. 4", size=11)
    page.text(48, 118, "[Dap an: B]", size=10)
    page.text(48, 160, "Cau 2. Phuong trinh 5 2 x 2 + 5 x + 4 = 2 5 co tong cac nghiem bang:", size=11)
    page.text(48, 180, "A. 1   B. 2   C. 3   D. 4", size=11)
    page.text(48, 198, "[Dap an: A]", size=10)
    if not only_formulas:
        page.text(48, 240, "Cau 3. Thu do cua Viet Nam la thanh pho nao?", size=11)
        page.text(48, 260, "A. Ha Noi   B. Hue   C. Da Nang   D. Vinh", size=11)
        page.text(48, 278, "[Dap an: A]", size=10)
    return sketch.tobytes()


def test_without_an_ai_the_formulas_of_a_broken_file_never_reach_an_exam_room(client, world):  # noqa: F811
    world["state"]["solver"], _ = fake_solver(settings=no_ai_settings())
    made = _upload(client, world, _mathtype_like_pdf())
    assert made.status_code == 201, made.text
    body = made.json()
    assert (body["question_count"], body["skipped_question_count"]) == (1, 2), body
    assert sorted(s["reason"] for s in body["skipped_questions"]) == ["TEXT_UNREADABLE_NO_AI"] * 2
    stems = [r["t"] for r in _q("SELECT stem_json->>'text' AS t FROM question_versions")]
    assert not [s for s in stems if s and ("uuur" in s or "5 2 x 2" in s)], "no broken formula was stored"

    refused = _upload(client, world, _mathtype_like_pdf(only_formulas=True), title="Chỉ có công thức")
    assert refused.status_code == 422 and refused.json()["reason"] == "TEXT_UNREADABLE", refused.text
    assert "no AI key" in refused.json()["detail"]


def test_with_an_ai_reading_the_page_the_question_is_stored_as_latex(client, world):  # noqa: F811
    read = {
        "Vecto": {"answer": "B", "stem_latex": "Cho tứ diện $ABCD$. Vectơ $\\vec{AB}$ bằng:",
                  "options_latex": ["$1$", "$2$", "$3$", "$4$"]},
        "Phuong trinh": {"answer": "A", "stem_latex": "Phương trình $5^{2x^2+5x+4}=25$ có tổng các nghiệm bằng:",
                         "options_latex": ["$1$", "$2$", "$3$", "$4$"]},
        "Thu do": {"answer": "A"},
    }  # fmt: skip
    world["state"]["solver"], _ = fake_solver(read)
    made = _upload(client, world, _mathtype_like_pdf(), title="Có AI đọc ảnh")
    assert made.status_code == 201, made.text
    assert (made.json()["question_count"], made.json()["skipped_question_count"]) == (3, 0), made.json()
    stems = {r["t"] for r in _q("SELECT stem_json->>'text' AS t FROM question_versions")}
    # `\vec{AB}` as read, in the canonical form of a multi-letter vector (`_upgrade_multi_letter_vectors`)
    assert "Cho tứ diện $ABCD$. Vectơ $\\overrightarrow{AB}$ bằng:" in stems
    assert "Phương trình $5^{2x^2+5x+4}=25$ có tổng các nghiệm bằng:" in stems
