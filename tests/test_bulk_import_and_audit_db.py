"""Pha 1.5, 1.6, 1.7 and the PDF helpers of 1.1.

* 1.7 bulk import (no AI): every sample template imports cleanly; `preview` reports each question's errors and its
  duplicates (in the file and in the bank) and stores nothing; `confirm` stores DRAFTs, dedups, queues reviews;
  only an author or an administrator may use it;
* 1.5 Job 1 repairs TCVN3 text and broken formulas of a new draft for free; Job 2 solves its stem again without the
  key: the same answer -> AUTO_VERIFIED, another -> DISPUTED and a review task in the DISPUTED_ANSWER queue;
* 1.6 a topic file is cut into THEORY_SUMMARY / FORMULA_BOX / METHOD_STEPS / TIP_WARNING blocks;
* 1.1 the 2-page preview and the rebranding of an uploaded PDF.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.infrastructure.pdf_engine import PDFEngineAdapter
from app.infrastructure.pdf_typesetter import (
    PrintedPart,
    PrintedQuestion,
    exam_html,
    rebrand_pdf_preserve_exam_title,
    slice_pdf_preview,
)
from app.modules.drive_sync.internal.auto_ingest import study_guide_blocks
from app.modules.parsers.public import bulk_import_template, parse_bulk_import_file, split_study_guide
from app.modules.quality.public import AuditState, heal_text, run_job1_healer, run_job2_double_blind
from app.ops.seed_demo import seed_demo
from tests.ai_fakes import fake_solver
from tests.pdf_fixtures import A4, PdfSketch
from tests.test_question_bank_api_db import _login, _make_tenant_with_teacher

PREVIEW = "/api/v1/questions/bulk-import/preview"
CONFIRM = "/api/v1/questions/bulk-import/confirm"


async def _rows(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).mappings().all()


def _q(sql: str, **params):
    return asyncio.run(_rows(sql, **params))


# --- 1.7 the parser and its templates (no database) ------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["xlsx", "docx", "txt"])
def test_every_sample_template_imports_cleanly(kind):
    parsed = parse_bulk_import_file(f"mau.{kind}", bulk_import_template(kind))
    assert [q.item_type for q in parsed] == ["SINGLE_CHOICE", "SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"]
    assert all(q.ok for q in parsed), [(q.label, q.errors) for q in parsed]
    assert parsed[0].answer_schema() == {"correct_option": "A"}
    assert parsed[2].answer_schema() == {"statements": {"a": True, "b": False, "c": True, "d": False}}
    assert parsed[3].answer_schema() == {"value": "3"}


def test_the_text_format_reads_stars_inline_options_essays_and_reports_errors():
    raw = (
        "ĐỀ ÔN TẬP\n"
        "Câu 1: $1 + 1$ bằng\nA. 1\t*B. 2\tC. 3\tD. 4\nMức độ: Nhận biết\n"
        "Câu 2: Câu thiếu đáp án\nA. x\nB. y\n"
        "Câu 3 (Tự luận): Chứng minh $a^2 \\ge 0$ (2 điểm)\nĐáp án: Xét hai trường hợp của $a$ (2 điểm)\n"
    ).encode()
    one, two, three = parse_bulk_import_file("de.txt", raw)
    assert one.ok and one.answer_schema() == {"correct_option": "B"} and one.difficulty_level == "NB"
    assert not two.ok and any("Chưa có đáp án" in e for e in two.errors)
    assert three.item_type == "ESSAY" and three.ok and three.answer_schema()["max_points"] == 2.0


# --- 1.7 the API -----------------------------------------------------------------------------------------------------


@pytest.fixture
def world(client):
    seeded = asyncio.run(seed_demo())
    return {
        "tenant_id": uuid.UUID(seeded["tenant"]["id"]),
        "author": _login(client, "content_author@h2edu.demo"),
        "teacher": _login(client, "teacher@h2edu.demo"),
    }


FILE = (
    "Câu 1: Số nguyên tố chẵn duy nhất là\nA. 0\nB. 1\nC. 2\nD. 4\nĐáp án: C\n"
    "Câu 2: Câu hỏi hỏng\nA. x\nB. y\n"
    "Câu 3: Số nguyên tố chẵn duy nhất là\nA. 0\nB. 1\nC. 2\nD. 4\nĐáp án: C\n"
    "Câu 4: Nghiệm của $2x = 5$ là bao nhiêu?\nĐáp án: 2,5\n"
)


def _preview(client, headers, data: str = FILE):
    return client.post(PREVIEW, headers=headers, files={"file": ("cau-hoi.txt", data.encode(), "text/plain")})


def test_preview_checks_every_question_and_stores_nothing_then_confirm_stores_drafts(client, world):
    before = _q("SELECT count(*) AS n FROM questions WHERE tenant_id = :t", t=world["tenant_id"])[0]["n"]
    preview = _preview(client, world["author"])
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["total_count"], body["importable_count"], body["error_count"], body["duplicate_count"]) == (4, 2, 1, 1)
    q1, q2, q3, q4 = body["questions"]
    assert q1["importable"] and q1["answer_schema"] == {"correct_option": "C"}
    assert q2["errors"] and not q2["importable"]
    assert q3["duplicate_of_index"] == 0 and q4["answer_schema"] == {"value": "2,5"}
    assert _q("SELECT count(*) AS n FROM questions WHERE tenant_id = :t", t=world["tenant_id"])[0]["n"] == before

    keep = [{k: q[k] for k in ("label", "item_type", "stem_text", "options", "answer_schema", "difficulty_level",
                               "explanation")} for q in (q1, q4)]  # fmt: skip
    confirmed = client.post(
        CONFIRM, headers=world["author"], json={"questions": keep, "rights_status": "OWNED", "submit_for_review": True}
    )
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()
    assert (result["created_count"], result["duplicate_count"], result["rejected_count"]) == (2, 0, 0)
    assert len(result["review_task_ids"]) == 2
    stored = _q(
        "SELECT publication_status, verification_status, rights_status FROM questions WHERE id = ANY(:ids)",
        ids=[uuid.UUID(i) for i in result["question_ids"]],
    )
    assert {tuple(r.values()) for r in stored} == {("DRAFT", "UNCHECKED", "OWNED")}

    again = client.post(CONFIRM, headers=world["author"], json={"questions": keep})
    assert (again.json()["created_count"], again.json()["duplicate_count"]) == (0, 2)
    assert _preview(client, world["author"]).json()["questions"][0]["duplicate_question_id"] in result["question_ids"]

    # a question edited badly in the preview is refused on confirm, never trusted
    broken = {**keep[1], "answer_schema": {"value": "2,5000"}}
    refused = client.post(CONFIRM, headers=world["author"], json={"questions": [broken]}).json()
    assert refused["rejected_count"] == 1 and "NUMERIC_ANSWER_TOO_LONG" in refused["rejected"][0]["reason"]


def test_only_authors_and_administrators_bulk_import(client, world):
    template = client.get("/api/v1/questions/bulk-import/template.xlsx", headers=world["author"])
    assert template.status_code == 200 and template.content[:2] == b"PK"
    assert client.get("/api/v1/questions/bulk-import/template.txt", headers=world["teacher"]).status_code == 403
    assert _preview(client, world["teacher"]).status_code == 403
    assert client.get("/api/v1/questions/bulk-import/template.txt").status_code == 401
    # the 2-page preview of a content item answers 404 when there is no published item with a PDF
    assert client.get(f"/api/v1/content/{uuid.uuid4()}/preview.pdf", headers=world["teacher"]).status_code == 404
    bad = client.post(PREVIEW, headers=world["author"], files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")})
    assert bad.status_code == 422 and bad.json()["reason"] == "INVALID_IMPORT_FILE"


# --- 1.5 Job 1 and Job 2 ---------------------------------------------------------------------------------------------


def _import(client, world, questions: list[dict]) -> list[str]:
    response = client.post(CONFIRM, headers=world["author"], json={"questions": questions})
    assert response.status_code == 200 and response.json()["created_count"] == len(questions), response.text
    return response.json()["question_ids"]


def _choice(stem: str, key: str) -> dict:
    options = [{"key": k, "text": f"Phương án {k}"} for k in "ABCD"]
    return {
        "item_type": "SINGLE_CHOICE",
        "stem_text": stem,
        "options": options,
        "answer_schema": {"correct_option": key},
    }


def test_job1_repairs_tcvn3_text_and_broken_formulas_of_a_new_draft(client, world):
    [qid] = _import(client, world, [_choice("Mét vËt cã ®iÖn tÝch $2$ C, $0_{max}$ = 4 rad/s. Chän ®¸p ¸n ®óng", "A")])
    stats = asyncio.run(run_job1_healer(world["tenant_id"], batch_size=500))
    assert stats.healed >= 1
    stem = _q("SELECT v.stem_json->>'text' AS t FROM question_versions v WHERE v.question_id = :q", q=uuid.UUID(qid))[
        0
    ]["t"]
    assert stem == "Một vật có điện tích $2$ C, $\\omega_{max}$ = 4 rad/s. Chọn đáp án đúng"
    assert heal_text(stem) == stem, "healing is idempotent"


def test_job2_verifies_what_an_independent_solve_confirms_and_queues_what_it_disputes(client, world):
    agree, disagree = _import(
        client, world, [_choice("Câu kiểm tra đồng thuận", "A"), _choice("Câu kiểm tra lệch đáp án", "B")]
    )
    solver, gemini = fake_solver({"đồng thuận": {"answer": "A"}, "lệch đáp án": {"answer": "C"}})
    state = AuditState()
    stats = asyncio.run(run_job2_double_blind(world["tenant_id"], solver, state=state, batch_size=500))
    assert (stats.auto_verified, stats.disputed) == (1, 1)
    status = {
        str(r["id"]): r["verification_status"]
        for r in _q(
            "SELECT id, verification_status FROM questions WHERE id = ANY(:ids)",
            ids=[uuid.UUID(agree), uuid.UUID(disagree)],
        )  # fmt: skip
    }
    assert status == {agree: "AUTO_VERIFIED", disagree: "DISPUTED"}
    tasks = _q(
        "SELECT t.queue_name, t.severity FROM review_tasks t JOIN question_versions v ON v.id = t.entity_id "
        "WHERE v.question_id = :q",
        q=uuid.UUID(disagree),
    )
    assert [(t["queue_name"], t["severity"]) for t in tasks] == [("DISPUTED_ANSWER", "HIGH")]
    # the key was never in a prompt: the solver read the stem and its options only
    prompts = [p for _, p in gemini.calls if "lệch đáp án" in p]
    assert prompts and all("correct_option" not in p for p in prompts)


# --- 1.6 study guides ------------------------------------------------------------------------------------------------

GUIDE = """CHUYÊN ĐỀ: ĐẠO HÀM
Đạo hàm của hàm số tại một điểm là giới hạn của tỉ số gia số.
Công thức:
(x^n)' = n x^(n-1)
Phương pháp giải:
Bước 1: Tìm tập xác định. Bước 2: Tính y'.
Chú ý: Nhớ nhân với đạo hàm của hàm trong.
BÀI TẬP TRẮC NGHIỆM
Câu 1: Đạo hàm của x^2 là"""


def test_a_topic_file_is_cut_into_the_four_theory_blocks():
    split = split_study_guide(GUIDE)
    assert [b.block_type for b in split.blocks] == ["THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "TIP_WARNING"]
    assert split.blocks[1].text == "(x^n)' = n x^(n-1)" and split.exercises_text.startswith("BÀI TẬP TRẮC NGHIỆM")
    blocks = study_guide_blocks(GUIDE, title="Đạo hàm", source={"drive_file_id": "f1"})
    assert [b.block_order for b in blocks] == [0, 1, 2, 3]
    assert blocks[2].payload_json["heading"] == "Phương pháp giải" and blocks[2].payload_json["source"]["drive_file_id"]
    plain = study_guide_blocks("Một đoạn văn không có tiêu đề.", title="X", source={})
    assert len(plain) == 1 and plain[0].block_type == "THEORY_SUMMARY"


# --- 1.1 PDF helpers -------------------------------------------------------------------------------------------------


def _pdf(pages: int, *, header: str | None = None) -> bytes:
    sketch = PdfSketch()
    for n in range(pages):
        page = sketch.new_page(*A4)
        if header and n == 0:
            page.text(48, 20, header, size=9)
        page.text(48, 200, f"Cau {n + 1}. Noi dung trang {n + 1}", size=11)
    return sketch.tobytes()


def test_the_preview_keeps_two_pages_and_the_rebrand_removes_the_old_watermark():
    preview, total = slice_pdf_preview(_pdf(3))
    with PDFEngineAdapter.open(preview) as pdf:
        assert (pdf.page_count, total) == (2, 3)
    rebranded = rebrand_pdf_preserve_exam_title(_pdf(1, header="PRO: admin@example.com"), brand_footer="H2Edu")
    with PDFEngineAdapter.open(rebranded) as pdf:
        assert not pdf.find_text(0, "admin@example.com") and pdf.find_text(0, "H2Edu")


def test_the_paper_html_escapes_text_and_prints_answers_only_with_solutions():
    parts = [
        PrintedPart(
            "PHẦN I",
            [PrintedQuestion(1, "SINGLE_CHOICE", "x < 3 <script>", ("1", "2", "3", "4"), answer="B", explanation="vì")],
        )
    ]
    clean = exam_html(title="Đề", subtitle="Trường", minutes=45, source="", parts=parts, solutions=False)
    assert "&lt;script&gt;" in clean and "<script>alert" not in clean and "Đáp án: B" not in clean
    keyed = exam_html(title="Đề", subtitle="Trường", minutes=45, source="", parts=parts, solutions=True)
    assert "Đáp án: B" in keyed and "<td>B</td>" in keyed


# --- the crawler sources of /admin/sources -----------------------------------------------------------------------


def test_the_crawler_sources_are_listed_for_the_callers_tenant_only(client, world):
    body = {"name": "VietJack Vật lí 11", "base_uri": "https://vietjack.com", "allowed_domains": ["vietjack.com"],
            "rights_status": "LICENSED"}  # fmt: skip
    made = client.post("/api/v1/crawler/sources", headers=world["author"], json=body)
    assert made.status_code == 201, made.text
    listed = client.get("/api/v1/crawler/sources", headers=world["author"])
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 1 and page["items"][0]["id"] == made.json()["id"]
    assert page["items"][0]["url_count"] == 0 and page["items"][0]["last_fetched_at"] is None
    assert page["items"][0]["allowed_domains"] == ["vietjack.com"]
    status = page["items"][0]["policy_status"]
    assert client.get(f"/api/v1/crawler/sources?policy_status={status}", headers=world["author"]).json()["total"] == 1
    assert client.get("/api/v1/crawler/sources?policy_status=NONE", headers=world["author"]).json()["total"] == 0
    assert client.get("/api/v1/crawler/sources", headers=world["teacher"]).status_code == 403

    asyncio.run(_make_tenant_with_teacher("truong-khac", role="CONTENT_AUTHOR", local="author"))
    other = _login(client, "author@truong-khac.test", tenant_slug="truong-khac")
    assert client.get("/api/v1/crawler/sources", headers=other).json()["total"] == 0


# --- the seed of the Pha 2 run ---------------------------------------------------------------------------------------


def test_the_demo_seed_has_a_previewable_pdf_handout_and_a_paper_with_an_essay(client, world):
    asyncio.run(seed_demo(e2e_samples=True))  # what `python -m app.ops.seed_demo` does by default
    handout = _q("SELECT id, access_tier FROM content_items WHERE slug = 'de-cuong-on-tap-toan-12'")
    assert handout and handout[0]["access_tier"] == "STUDENT_PRO"
    learner = _login(client, "learner@h2edu.demo")
    preview = client.get(f"/api/v1/content/{handout[0]['id']}/preview.pdf", headers=learner)
    assert preview.status_code == 200, preview.text
    assert preview.headers["x-total-pages"] == "4" and preview.content.startswith(b"%PDF")
    with PDFEngineAdapter.open(preview.content) as pdf:
        assert pdf.page_count == 2

    paper = _q(
        "SELECT a.id, s.reveal_policy, s.class_id, "
        "       (SELECT count(*) FROM assessment_items i JOIN question_versions v ON v.id = i.question_version_id "
        "        JOIN questions q ON q.id = v.question_id "
        "        WHERE i.assessment_version_id = a.current_version_id AND q.item_type = 'ESSAY') AS essays "
        "FROM assessments a JOIN assessment_assignments s ON s.assessment_version_id = a.current_version_id "
        "WHERE a.title = 'Kiểm tra 15 phút Toán 12 có tự luận (demo)'"
    )
    assert paper and paper[0]["reveal_policy"] == "IMMEDIATE" and paper[0]["essays"] == 1
    assert _q("SELECT invite_code FROM classes WHERE id = :c", c=paper[0]["class_id"])[0]["invite_code"]

    again = asyncio.run(seed_demo(e2e_samples=True))["created"]
    assert again["handout_pdf"] is False and again["essay_paper"] is False, "the seed is idempotent"
