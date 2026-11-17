import asyncio

import pytest

from app.ai.pipeline import _trim_cross_question_overlap, clean_choice, run_pipeline
from app.ai.provider import AIError, FigureImage, PageImage
from app.ai.schemas import BoundingBox, ExtractedChoice, ExtractedQuestion, Solution
from app.infrastructure.storage import LocalStorage
from tests.factories import make_tree
from tests.pdf_fixtures import PdfSketch


def make_pdf(pages: int = 2) -> bytes:
    sketch = PdfSketch()
    for i in range(pages):
        page = sketch.new_page()
        page.text(72, 72, f"Cau {i + 1}: trang {i + 1}")
        page.rect(300, 300, 500, 450, width=2)  # a "figure"
    return sketch.tobytes()


def mcq(number, page=1, figure=False, kind="MULTIPLE_CHOICE"):
    return ExtractedQuestion(
        number=number,
        page=page,
        type=kind,
        content=f"Câu hỏi {number}: tính $p_{number}$",
        choices=[ExtractedChoice(label=label, content=f"${number}{label}\\text{{ lít.}}$") for label in "ABCD"]
        if kind == "MULTIPLE_CHOICE"
        else [],
        figure_bbox=BoundingBox(ymin=350, xmin=480, ymax=550, xmax=820) if figure else None,
    )


class FakeProvider:
    """Mimics the model: page 1 has Câu 1 (with figure) and 2; page 2 has Câu 3 (short answer)."""

    def __init__(self, fail_solve=False):
        self.extract_calls: list[list[PageImage]] = []
        self.solve_calls: list[tuple[list[ExtractedQuestion], list[FigureImage]]] = []
        self.fail_solve = fail_solve

    @property
    def models_used(self):
        return {"fake-model"}

    async def extract(self, pages):
        self.extract_calls.append(pages)
        # Câu 2 is returned twice (once per chunk would happen with overlap) to exercise de-duplication.
        return [mcq(1, figure=True), mcq(2), mcq(2), mcq(3, page=2, kind="SHORT_ANSWER")]

    async def solve(self, questions, figures):
        self.solve_calls.append((questions, figures))
        if self.fail_solve:
            raise AIError("boom")
        out = []
        for q in questions:
            if q.type == "SHORT_ANSWER":
                out.append(
                    Solution(
                        number=q.number,
                        step_by_step_solution="$h = 30$ m",
                        final_value="30 m",
                        matches_an_option=False,
                        correct_label=None,
                        short_answer="30 m",
                        difficulty="APPLICATION",
                    )
                )
            else:
                out.append(
                    Solution(
                        number=q.number,
                        step_by_step_solution=f"Lời giải câu {q.number}",
                        final_value="8 lít",
                        matches_an_option=q.number != 2,
                        correct_label="C",
                        short_answer=None,
                        difficulty="UNDERSTANDING",
                    )
                )
        return out


async def _noop_progress(stage, done, total):
    return None


def test_clean_choice_strips_labels_and_trailing_dots():
    assert clean_choice("$11\\text{ lít.}$") == "$11\\text{ lít}$"
    assert clean_choice("A. 8,9 lít.") == "8,9 lít"
    assert clean_choice("$1{,}3V.$") == "$1{,}3V$"
    assert clean_choice("đi qua vị trí cân bằng") == "đi qua vị trí cân bằng"


def test_extraction_does_not_append_next_question_to_essay():
    first = ExtractedQuestion(
        number=2,
        page=1,
        type="ESSAY",
        content="Cho đa thức P(x). Chứng minh bất đẳng thức. Cho tam giác nhọn ABC nội tiếp đường tròn (O) có AB < AC.",
        choices=[],
    )
    second = ExtractedQuestion(
        number=3,
        page=1,
        type="ESSAY",
        content="Cho tam giác nhọn ABC nội tiếp đường tròn (O) có AB < AC. Gọi H là trực tâm tam giác ABC.",
        choices=[],
    )
    _trim_cross_question_overlap([first, second])
    assert first.content.endswith("Chứng minh bất đẳng thức.")


def test_page_image_can_carry_text_context():
    page = PageImage(number=1, png=b"png", text_context="Câu 1. Nội dung chính")
    assert page.text_context == "Câu 1. Nội dung chính"


def test_pipeline_builds_drafts_with_figures_flags_and_answers(tmp_path):
    storage = LocalStorage(tmp_path)
    asyncio.run(storage.put("raw/de.pdf", make_pdf()))
    provider = FakeProvider()
    pages, drafts = asyncio.run(
        run_pipeline(
            job_id=7,
            source_key="raw/de.pdf",
            storage=storage,
            provider=provider,
            soffice="soffice",
            default_difficulty="RECOGNITION",
            progress=_noop_progress,
        )
    )
    assert pages == 2
    assert [d["number"] for d in drafts] == [1, 2, 3]  # duplicate Câu 2 removed
    first, second, third = drafts
    assert first["choices"] == ["$1A\\text{ lít}$", "$1B\\text{ lít}$", "$1C\\text{ lít}$", "$1D\\text{ lít}$"]
    assert first["correct"] == 2 and first["flags"] == [] and first["difficulty"] == "UNDERSTANDING"
    assert first["figure"].startswith("figures/7-1-")
    assert asyncio.run(storage.exists(first["figure"]))
    assert second["flags"] == ["no_match"]
    assert third["type"] == "SHORT_ANSWER" and third["flags"] == []
    assert third["answers"] == ["30"]  # unit stripped from the model's "30 m"
    # The solver sees the cropped figure of Câu 1.
    ((_, figures),) = provider.solve_calls
    assert [f.question_number for f in figures] == [1]
    # Page images are rendered for the review screen.
    assert asyncio.run(storage.exists("pages/7/page-002.png"))


def test_pipeline_keeps_questions_when_solving_fails(tmp_path):
    storage = LocalStorage(tmp_path)
    asyncio.run(storage.put("raw/de.pdf", make_pdf(1)))
    _, drafts = asyncio.run(
        run_pipeline(
            job_id=1,
            source_key="raw/de.pdf",
            storage=storage,
            provider=FakeProvider(fail_solve=True),
            soffice="soffice",
            default_difficulty="RECOGNITION",
            progress=_noop_progress,
        )
    )
    assert drafts and all("no_solution" in d["flags"] for d in drafts)
    assert all(d["correct"] is None for d in drafts)


# ---------------------------------------------------------------- end to end through the web + worker


@pytest.fixture
def chapter_scope(db):
    async def _make(s):
        t = await make_tree(s, {"Vật lí 10": {"Chương 5: Khí lí tưởng": {}}})
        return f"c:{t['Chương 5: Khí lí tưởng'].id}"

    return db(_make)


def upload(client, scope, data=None, filename="de.pdf"):
    return client.post(
        "/admin/ai-imports",
        data={"scope": scope, "default_difficulty": "UNDERSTANDING"},
        files={"file": (filename, data or make_pdf(), "application/pdf")},
        follow_redirects=False,
    )










def test_a_whole_exam_is_read_in_one_call_and_split_only_when_that_fails(tmp_path):
    from app.ai.pipeline import _extract
    from app.ai.provider import PageImage

    class Picky(FakeProvider):
        async def extract(self, pages):
            self.extract_calls.append(pages)
            if len([p for p in pages if not p.context_only]) > 2:
                raise AIError("cut-off answer")
            return [mcq(pages[0].number, page=pages[0].number)]

    provider = Picky()
    pages = [PageImage(number=n, png=b"p") for n in range(1, 5)]
    questions = asyncio.run(_extract(provider, pages))
    assert [len(c) for c in provider.extract_calls] == [4, 3, 2]  # whole, then halves (with a context page)
    assert [q.number for q in questions] == [1, 3]
