"""The teacher's PDF -> paper flow, steps 2–5 of the reader plan:

* step 4, review before publishing: `review=true` stores DRAFT questions and answers with the questions and their keys
  (the teacher's own paper only); the teacher fixes one, then confirms, and only then is the paper published. The
  draft token is signed and bound to the teacher: altered, foreign or a learner's calls are refused;
* step 2, reading in batches: when the file prints the keys and the solutions, the question pictures are read
  `READ_BATCH` per AI call instead of one call per question, and the formulas are stored as the model read them;
* step 3, post-check: a reading whose digits differ from the text layer, or whose answer differs from the printed
  key, is kept but flagged for the teacher (`needs_review`);
* step 5, Word papers: the equations are read from the file by pandoc (LaTeX), with no AI call at all.
"""

from __future__ import annotations

import io

from app.infrastructure.ai_solver import READ_BATCH, digits_agree
from app.modules.parsers.internal.docx_math import parse_docx_markdown, read_docx_formulas
from tests.ai_fakes import fake_solver, no_ai_settings
from tests.pdf_fixtures import A4, PdfSketch
from tests.test_question_bank_api_db import _login
from tests.test_teacher_pdf_to_exam_room_db import _q, _upload, world  # noqa: F401  (fixture)

DRAFT = "/api/v1/teacher/assessments/draft"


def _papers() -> int:
    return _q("SELECT count(*) AS n FROM assessments WHERE exam_type_code = 'TEACHER_PDF'")[0]["n"]


# --- step 4: review before publishing ---------------------------------------------------------------------------------


def test_review_shows_the_keys_publishes_nothing_and_confirm_publishes_the_corrected_paper(client, world):  # noqa: F811
    teacher = world["teacher"]
    made = _upload(client, world, review="true", class_id=world["class_id"])
    assert made.status_code == 201, made.text
    draft = made.json()
    assert draft["status"] == "DRAFT" and draft["question_count"] == 3 and draft["skipped_question_count"] == 1
    assert _papers() == 0, "nothing is published while the teacher reviews"
    pdf_questions = _q("SELECT publication_status AS s FROM questions WHERE stable_code LIKE 'PDF-%'")
    assert pdf_questions and {r["s"] for r in pdf_questions} == {"DRAFT"}
    by_stem = {q["stem_text"]: q for q in draft["questions"]}
    biggest = next(q for s, q in by_stem.items() if "lon nhat" in s)
    assert biggest["answer"] == {"correct_option": "C"} and biggest["source"] == "EXISTING"

    again = client.post(f"{DRAFT}/view", headers=teacher, json={"draft_token": draft["draft_token"]})
    assert again.status_code == 200 and again.json()["question_count"] == 3

    edit = {
        "draft_token": draft["draft_token"],
        "stem_text": "Giá trị lớn nhất của $f(x) = -x^2 + 4$ trên $\\mathbb{R}$ là:",
        "options": ["$2$", "$3$", "$4$", "$5$"],
        "answer": "C",
    }
    fixed = client.patch(f"{DRAFT}/questions/{biggest['position']}", headers=teacher, json=edit)
    assert fixed.status_code == 200, fixed.text
    corrected = next(q for q in fixed.json()["questions"] if q["position"] == biggest["position"])
    assert corrected["stem_text"] == edit["stem_text"] and corrected["source"] == "TEACHER"
    token = fixed.json()["draft_token"]
    assert token != draft["draft_token"]

    confirmed = client.post(f"{DRAFT}/confirm", headers=teacher, json={"draft_token": token})
    assert confirmed.status_code == 201, confirmed.text
    paper = confirmed.json()
    assert paper["question_count"] == 3 and paper["assignment_id"], paper
    assert _papers() == 1
    published = {r["t"] for r in _q(
        "SELECT v.stem_json->>'text' AS t FROM assessment_items i "
        "JOIN question_versions v ON v.id = i.question_version_id"
    )}  # fmt: skip
    assert edit["stem_text"] in published, "the corrected question is the one in the paper"


def test_a_draft_token_is_the_teachers_own_and_cannot_be_altered(client, world):  # noqa: F811
    made = _upload(client, world, review="true")
    token = made.json()["draft_token"]
    body, _, signature = token.partition(".")
    altered = client.post(f"{DRAFT}/confirm", headers=world["teacher"], json={"draft_token": f"{body}x.{signature}"})
    assert altered.status_code == 422 and altered.json()["reason"] == "DRAFT_INVALID"
    admin = _login(client, "tenant_admin@h2edu.demo")
    foreign = client.post(f"{DRAFT}/confirm", headers=admin, json={"draft_token": token})
    assert foreign.status_code == 422 and foreign.json()["reason"] == "DRAFT_INVALID", "another user's draft"
    assert client.post(f"{DRAFT}/view", headers=world["learner"], json={"draft_token": token}).status_code == 403
    missing = client.patch(
        f"{DRAFT}/questions/99", headers=world["teacher"],
        json={"draft_token": token, "stem_text": "x", "options": [], "answer": "1"},
    )  # fmt: skip
    assert missing.status_code == 404 and missing.json()["reason"] == "DRAFT_QUESTION_NOT_FOUND"
    assert _papers() == 0


# --- steps 2 and 3: batched reading, post-check ----------------------------------------------------------------------

POINTS = "ABCDEFGH"


def _printed_keys_pdf(count: int) -> bytes:
    """A MathType-like paper (vector arrows as 'uuur'): every question prints its key and a worked solution."""
    sketch = PdfSketch()
    page = sketch.new_page(*A4)
    y = 40
    for n in range(1, count + 1):
        if y > 760:
            page, y = sketch.new_page(*A4), 40
        page.text(48, y, f"Câu {n}. Cho vectơ uuur A{POINTS[n]}, độ dài của nó bằng:", size=11)
        page.text(48, y + 18, "A. 1   B. 2   C. 3   D. 4", size=11)
        page.text(48, y + 36, "[Dap an: B]", size=10)
        page.text(48, y + 54, "Lời giải", size=10)
        page.text(48, y + 72, f"Ta tính độ dài vectơ A{POINTS[n]} theo định nghĩa.", size=10)
        y += 110
    return sketch.tobytes()


def _batch_reply(count: int, *, wrong_digit_at: int | None = None, other_key_at: int | None = None) -> dict:
    items = []
    for index in range(count):
        stem = f"Cho vectơ $\\vec{{A{POINTS[index + 1]}}}$, độ dài của nó bằng:"
        if index == wrong_digit_at:
            stem = f"Cho vectơ $\\vec{{A{POINTS[index + 1]}}}$, độ dài của nó bằng $7$:"
        items.append({
            "index": index, "stem_latex": stem, "options_latex": ["$1$", "$2$", "$3$", "$4$"],
            "answer": "C" if index == other_key_at else "B",
        })  # fmt: skip
    return {"items": items}


def test_printed_keys_and_solutions_are_read_in_batches_and_checked(client, world):  # noqa: F811
    count = READ_BATCH + 1
    solver, gemini = fake_solver({"ẢNH 1": _batch_reply(count, wrong_digit_at=2, other_key_at=4)})
    world["state"]["solver"] = solver
    made = _upload(client, world, _printed_keys_pdf(count), review="true", title="Đọc theo lô")
    assert made.status_code == 201, made.text
    draft = made.json()
    assert draft["question_count"] == count and draft["skipped_question_count"] == 0, draft
    assert len(gemini.calls) == 2, "two batched calls for seven questions, no call per question"
    assert gemini.image_counts == [READ_BATCH, 1]
    stems = [q["stem_text"] for q in draft["questions"]]
    # the model's `\vec{AB}` is stored in the canonical form of a multi-letter vector (app/domain/latex.py)
    assert all("\\overrightarrow{A" in s and "uuur" not in s for s in stems), "stored as the model read the pictures"
    flagged = [q["position"] for q in draft["questions"] if q["needs_review"]]
    assert flagged == [3, 5], "a digit that appeared (3) and an answer that differs from the printed key (5)"
    assert all(q["answer"] == {"correct_option": "B"} for q in draft["questions"]), "the printed key still wins"


def test_the_digit_check():
    assert digits_agree("5 2 x 2 + 5 x + 4 = 2 5", "$5^{2x^2+5x+4}=25$")
    assert digits_agree("Cho hàm số f ( x ) = e x − s i n x", "Cho hàm số $f(x)=e^x-\\sin x$")
    assert not digits_agree("1 3 5 / 9 5", "$135/96$")
    assert digits_agree("Câu hỏi không có số", "Câu hỏi có $\\frac{a}{b}$")
    assert digits_agree("x [[FIG_P3_0]] = 1", "$x = 1$"), "a figure tag of the reader is not a digit of the question"
    assert not digits_agree("Độ dài của nó bằng:", "Độ dài của nó bằng $7$:"), "a digit the model added"
    assert digits_agree("", "$x^2$"), "no text layer (a scan): nothing to compare"
    assert digits_agree("…", "(-1; 1)"), "unreadable option ellipsis placeholder has no digits to compare"
    assert digits_agree("Cho hàm số:", "Câu 2. Cho hàm số:"), "leading Câu N. label from crop is not a formula digit"


# --- step 5: the formulas of a Word paper -----------------------------------------------------------------------------

MARKDOWN = """PHẦN I. Trắc nghiệm

**Câu 1:** Nguyên hàm của $f(x)=e^{x}-\\sin x$ là

A. $e^{x}+\\cos x+C$. B. $e^{x}-\\cos x+C$. C. $e^{x}-\\sin x$. D. $e^{x}+\\sin x$.

Lời giải

Ta có $\\int (e^x - \\sin x)\\,dx$.

**Câu 2:** Thủ đô của Việt Nam là

A. Hà Nội. B. Huế. C. Đà Nẵng. D. Vinh.

PHẦN II. Đúng sai

**Câu 1:** Cho hàm số $y=x^{3}$.

a) $y' = 3x^{2}$. b) Hàm số nghịch biến. c) $y(1)=1$. d) $y(0) = 0$.

**Câu 2:** Hình vẽ ![](media/image1.wmf)
"""


def test_a_word_papers_formulas_come_from_the_file():
    readings = parse_docx_markdown(MARKDOWN)
    assert set(readings) == {("PART_I", 1), ("PART_II", 1)}, "no formula in I.2, a MathType picture in II.2"
    first = readings[("PART_I", 1)]
    assert first.stem_latex == "Nguyên hàm của $f(x)=e^{x}-\\sin x$ là"
    assert first.options_latex == ("$e^{x}+\\cos x+C$", "$e^{x}-\\cos x+C$", "$e^{x}-\\sin x$", "$e^{x}+\\sin x$")
    assert "Lời giải" not in first.stem_latex
    assert readings[("PART_II", 1)].options_latex[0] == "$y' = 3x^{2}$"


def _word_paper_with_an_equation() -> bytes:
    from docx import Document
    from docx.oxml import parse_xml

    document = Document()
    stem = document.add_paragraph("Câu 1. Đạo hàm của hàm số ")
    stem._p.append(parse_xml(
        '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>y=</m:t></m:r>'
        "<m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sup><m:r><m:t>3</m:t></m:r></m:sup></m:sSup></m:oMath>"
    ))  # fmt: skip
    stem.add_run(" là:")
    for line in (
        "A. 3x^2", "B. x^2", "C. 3x", "D. x^3", "Dap an: A", "Lời giải", "Áp dụng công thức đạo hàm.",
        "Câu 2. Thủ đô của Việt Nam là thành phố nào?", "A. Hà Nội", "B. Huế", "C. Đà Nẵng", "D. Vinh",
        "Dap an: A", "Lời giải", "Hà Nội là thủ đô của Việt Nam.",
    ):  # fmt: skip
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_a_word_paper_with_its_key_and_solution_needs_no_ai_and_keeps_its_equation(client, world):  # noqa: F811
    solver, gemini = fake_solver(settings=no_ai_settings())  # no AI at all: the file has all it takes
    world["state"]["solver"] = solver
    made = client.post(
        "/api/v1/teacher/assessments/from-pdf",
        headers=world["teacher"],
        files={"file": ("de-word.docx", _word_paper_with_an_equation(),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"title": "Đề Word có công thức", "subject_code": "math", "duration_minutes": "15", "review": "true"},
    )  # fmt: skip
    assert made.status_code == 201, made.text
    first, second = made.json()["questions"]
    assert "x^{3}" in first["stem_text"] and first["answer"] == {"correct_option": "A"}, first
    assert "Thủ đô" in second["stem_text"] and second["answer"] == {"correct_option": "A"}
    assert gemini.calls == [], "the equation came from the file, the keys and the solutions too: no AI call"


def test_pandoc_reads_a_word_equation_as_latex():
    readings = read_docx_formulas(_word_paper_with_an_equation())
    assert readings, "pandoc read the file"
    stem = next(iter(readings.values())).stem_latex
    assert "$y = x^{3}$" in stem or "$y=x^{3}$" in stem, stem


# --- a question left out is shown as its picture (review only) -------------------------------------------------------


def test_a_question_left_out_of_the_review_comes_with_its_picture(client, world):  # noqa: F811
    made = _upload(client, world, review="true")
    assert made.status_code == 201, made.text
    draft = made.json()
    (left_out,) = draft["skipped_questions"]
    assert left_out["reason"] == "OPTIONS_NOT_FOUND" and left_out["label"] == "Cau 4"
    asset_id = left_out["image_asset_id"]
    assert asset_id, "the picture of the printed question is stored"
    (asset,) = _q("SELECT tenant_id, asset_role, mime_type FROM assets WHERE id = :i", i=asset_id)
    assert (asset["asset_role"], asset["mime_type"]) == ("FIGURE_CROP", "image/png")
    assert str(asset["tenant_id"]) == str(world["tenant_id"]), "tenant-private: only the teacher's school"

    # the picture survives a reload and an edit (it travels in the signed draft token)
    again = client.post(f"{DRAFT}/view", headers=world["teacher"], json={"draft_token": draft["draft_token"]})
    assert again.status_code == 200
    assert again.json()["skipped_questions"][0]["image_asset_id"] == asset_id
    first = draft["questions"][0]
    edit = {"draft_token": draft["draft_token"], "stem_text": first["stem_text"], "options": first["options"],
            "answer": "A"}  # fmt: skip
    fixed = client.patch(f"{DRAFT}/questions/{first['position']}", headers=world["teacher"], json=edit)
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["skipped_questions"][0]["image_asset_id"] == asset_id


def test_without_a_review_nothing_is_stored_for_a_left_out_question(client, world):  # noqa: F811
    before = _q("SELECT count(*) AS n FROM assets WHERE asset_role = 'FIGURE_CROP'")[0]["n"]
    made = _upload(client, world)  # the one-shot flow: the response keeps its shape, no picture, no asset
    assert made.status_code == 201, made.text
    (left_out,) = made.json()["skipped_questions"]
    assert left_out["image_asset_id"] is None
    assert _q("SELECT count(*) AS n FROM assets WHERE asset_role = 'FIGURE_CROP'")[0]["n"] == before


def test_each_question_left_out_gets_its_own_picture(client, world):  # noqa: F811
    sketch = PdfSketch()
    page = sketch.new_page(*A4)
    for y in (60, 160):  # two questions with two options each: both are left out, each with its own region
        page.text(48, y, "Cau 1. Chon dap an dung: log2(8) bang", size=11)
        page.text(48, y + 20, "A. 2   B. 3", size=11)
    page.text(48, 260, "Cau 3. Phuong trinh x^2 - 5x + 6 = 0 co nghiem lon nhat bang bao nhieu?", size=11)
    page.text(48, 280, "[Dap an: 3]", size=10)
    made = _upload(client, world, sketch.tobytes(), review="true", title="Hai câu thiếu phương án")
    assert made.status_code == 201, made.text
    left_out = made.json()["skipped_questions"]
    assert [s["reason"] for s in left_out] == ["OPTIONS_NOT_FOUND"] * 2, left_out
    ids = [s["image_asset_id"] for s in left_out]
    assert all(ids) and ids[0] != ids[1], "each question has the picture of its own region"
