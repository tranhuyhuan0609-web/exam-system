"""Tests for public THPT Google Drive listing, manifest topic lock, CH+DA pairing, and DRAFT ingestion."""

from __future__ import annotations

import asyncio
import uuid

import httpx
from sqlalchemy import text

from app.db import SessionLocal
from app.infrastructure.ai_solver import SolveRequest, TaxonomyHint
from app.modules.curriculum.public import seed_kntt_math_physics
from app.modules.drive_sync.public import (
    THPT_PRIORITY_ROOTS,
    PublicDriveClient,
    PublicDriveEntry,
    classify_drive_item,
    ingest_thpt_subject,
    plan_ingest_units,
)
from app.ops.seed_demo import seed_demo
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction
from tests.ai_fakes import fake_solver
from tests.pdf_fixtures import A4, PdfSketch

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _sample_hybrid_pdf() -> bytes:
    sketch = PdfSketch()
    page = sketch.new_page(*A4)
    page.text(48, 50, "TOM TAT LY THUYET", size=13)
    page.text(48, 72, "Ham so y = f(x) dong bien tren (a; b) neu f'(x) >= 0 voi moi x thuoc (a; b).", size=10)
    page.text(48, 94, "PHUONG PHAP GIAI", size=12)
    page.text(48, 114, "Buoc 1: Tinh dao ham y'. Buoc 2: Lap bang bien thien va ket luan khoang don dieu.", size=10)
    page.text(48, 146, "BAI TAP TRAC NGHIEM", size=12)
    page.text(48, 168, "Cau 1. Ham so y = x^3 - 3x nghich bien tren khoang nao duoi day?", size=10)
    page.text(48, 186, "A. (-1; 1).    B. (-vo cuc; -1).    C. (1; +vo cuc).    D. R.", size=10)
    page.text(48, 212, "Cau 2. Tim gia tri cuc dai cua ham so y = x^3 - 3x + 2.", size=10)
    page.text(48, 230, "A. 4.    B. 0.    C. 2.    D. -2.", size=10)
    page.text(48, 260, "DAP AN: 1.A  2.A", size=10)
    return sketch.tobytes()


def test_public_drive_html_parser_and_virus_confirm_download():
    root_fid = THPT_PRIORITY_ROOTS["PHYS_12"].folder_id
    html_root = (
        '<div class="flip-entry" id="entry-folderC1_1234567890">'
        '<a href="https://drive.google.com/drive/folders/folderC1_1234567890">'
        '<div class="flip-entry-title">CHUONG 1 - VAT LI NHIET</div></a></div>'
        '<div class="flip-entry" id="entry-fileTomTat12345678">'
        '<a href="https://drive.google.com/file/d/fileTomTat12345678/view">'
        '<div class="flip-entry-title">[VL12] Tom tat ly thuyet.pdf</div></a></div>'
    )
    html_sub = (
        '<div class="flip-entry" id="entry-fileCD1_1234567890">'
        '<a href="https://drive.google.com/file/d/fileCD1_1234567890/view">'
        '<div class="flip-entry-title">[VL12] CD1. VAT LI NHIET (GV).pdf</div></a></div>'
    )
    pdf_bytes = b"%PDF-1.4\n%fake-pdf-payload\n"

    def handler(req: httpx.Request) -> httpx.Response:
        if "embeddedfolderview" in req.url.path and req.url.params.get("id") == root_fid:
            return httpx.Response(200, text=html_root)
        if "embeddedfolderview" in req.url.path and req.url.params.get("id") == "folderC1_1234567890":
            return httpx.Response(200, text=html_sub)
        if req.url.path == "/uc":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    '<form action="https://drive.usercontent.google.com/download" method="get">'
                    '<input type="hidden" name="id" value="fileCD1_1234567890">'
                    '<input type="hidden" name="confirm" value="t">'
                    "</form>"
                ),
            )
        if "usercontent.google.com" in str(req.url) and req.url.params.get("confirm") == "t":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf_bytes)
        return httpx.Response(404)

    async def run():
        client = PublicDriveClient(transport=httpx.MockTransport(handler))
        entries = await client.list_folder(root_fid, folder_path="/PHYS_12", recursive=True, max_depth=2)
        assert [(e.name, e.folder_path) for e in entries] == [
            ("[VL12] Tom tat ly thuyet.pdf", "/PHYS_12"),
            ("[VL12] CD1. VAT LI NHIET (GV).pdf", "/PHYS_12/CHUONG 1 - VAT LI NHIET"),
        ]
        downloaded = await client.download("fileCD1_1234567890")
        assert downloaded == pdf_bytes

    asyncio.run(run())


def test_thpt_manifest_dedupes_hs_prefers_pdf_and_pairs_ch_da():
    spec_m10 = THPT_PRIORITY_ROOTS["MATH_10"]
    m10_dir = "/MATH_10/Chương 1. Mệnh đề, tập hợp/Bài 01. Mệnh đề"
    entries_m10 = [
        PublicDriveEntry("id_gv_docx", "Bài 01_Dạng 01. Mệnh đề_GV.docx", False, DOCX_MIME, m10_dir),
        PublicDriveEntry("id_gv_pdf", "Bài 01_Dạng 01. Mệnh đề_GV.pdf", False, PDF_MIME, m10_dir),
        PublicDriveEntry("id_hs_pdf", "Bài 01_Dạng 01. Mệnh đề_HS.pdf", False, PDF_MIME, m10_dir),
        PublicDriveEntry("id_mac", "._Bài 01_Dạng 01. Mệnh đề_GV.docx", False, DOCX_MIME, m10_dir),
    ]
    units_m10, skipped_m10 = plan_ingest_units(spec_m10, entries_m10)
    assert len(skipped_m10) == 1 and skipped_m10[0].id == "id_mac"
    assert len(units_m10) == 1
    assert units_m10[0].primary.id == "id_gv_pdf"
    assert units_m10[0].target.taxonomy_code_path == "k12.math.toan_10.c1.b1"

    spec_m11 = THPT_PRIORITY_ROOTS["MATH_11"]
    entries_m11 = [
        PublicDriveEntry("m11_ch", "C1_Bài 1. Giá Trị Lượng Giác -CH.docx", False, DOCX_MIME, "/MATH_11"),
        PublicDriveEntry("m11_da", "C1_Bài 1. Giá Trị Lượng Giác -DA-TN.docx", False, DOCX_MIME, "/MATH_11"),
    ]
    units_m11, _ = plan_ingest_units(spec_m11, entries_m11)
    assert len(units_m11) == 1
    assert units_m11[0].primary.id == "m11_ch"
    assert units_m11[0].solution_companion is not None and units_m11[0].solution_companion.id == "m11_da"
    assert units_m11[0].target.taxonomy_code_path == "k12.math.toan_11.c1.b1"

    spec_m12 = THPT_PRIORITY_ROOTS["MATH_12"]
    wrong_grade = classify_drive_item(
        spec_m12,
        folder_path="/MATH_12",
        filename="[TOÁN 11] - HỆ THỐNG LÝ THUYẾT TOÁN 11.pdf",
        mime_type=PDF_MIME,
    )
    assert wrong_grade.doc_role == "SKIP"
    hsg_m12 = classify_drive_item(
        spec_m12,
        folder_path="/MATH_12/Bộ 1. CĐ Bồi dưỡng HSG Toán 12",
        filename="Tính đơn điệu và cực trị.docx",
        mime_type=DOCX_MIME,
    )
    assert hsg_m12.taxonomy_code_path == "k12.math.toan_12.c1.b1"
    assert hsg_m12.difficulty_hint == "VDC"


def test_ai_solver_topic_lock_and_difficulty_hint_prevent_drift():
    b1 = TaxonomyHint(uuid.uuid4(), "k12.math.toan_12.c1.b1", "Bài 1: Tính đơn điệu của hàm số")
    b2 = TaxonomyHint(uuid.uuid4(), "k12.math.toan_12.c1.b2", "Bài 2: Cực trị của hàm số")
    outside_id = str(uuid.uuid4())
    solver, _ = fake_solver(
        {
            "Tim M": {
                "answer": "A",
                "solution_steps": "Giải chi tiết...",
                "taxonomy_node_id": outside_id,
                "difficulty_level": "BAD_VALUE",
            }
        }
    )
    res = asyncio.run(
        solver.solve(
            SolveRequest(
                stem_text="Tim M = a + b voi a = 1, b = 2",
                item_type="SINGLE_CHOICE",
                options=(("A", "1"), ("B", "2"), ("C", "3"), ("D", "4")),
                taxonomy_nodes=(b2, b1),
                difficulty_hint="VD",
                topic_lock=True,
            )
        )
    )
    assert res.taxonomy_node_id in (b1.id, b2.id)
    assert res.topic_source == "LOCKED"
    assert res.difficulty_level == "VD"


def test_ingest_thpt_subject_stores_theory_and_questions_in_draft_with_exact_mappings():
    seeded = asyncio.run(seed_demo())

    async def _seed_curr():
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            await seed_kntt_math_physics(session)

    asyncio.run(_seed_curr())
    tenant_id = uuid.UUID(seeded["tenant"]["id"])
    async def _get_admin() -> uuid.UUID:
        async with SessionLocal() as s:
            return (
                await s.execute(
                    text("SELECT user_id FROM memberships WHERE tenant_id = :t ORDER BY created_at LIMIT 1"),
                    {"t": tenant_id},
                )
            ).scalar_one()

    admin_id = asyncio.run(_get_admin())

    root_fid = THPT_PRIORITY_ROOTS["MATH_12"].folder_id
    pdf_bytes = _sample_hybrid_pdf()
    html_root = (
        '<div class="flip-entry" id="entry-folderCh1_1234567890">'
        '<a href="https://drive.google.com/drive/folders/folderCh1_1234567890">'
        '<div class="flip-entry-title">Chương 1</div></a></div>'
    )
    html_ch1 = (
        '<div class="flip-entry" id="entry-m12b1file12345678">'
        '<a href="https://drive.google.com/file/d/m12b1file12345678/view">'
        '<div class="flip-entry-title">Chuyen de 1 Don dieu ham so GV.pdf</div></a></div>'
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if "embeddedfolderview" in req.url.path and req.url.params.get("id") == root_fid:
            return httpx.Response(200, text=html_root)
        if "embeddedfolderview" in req.url.path and req.url.params.get("id") == "folderCh1_1234567890":
            return httpx.Response(200, text=html_ch1)
        if req.url.path == "/uc" and req.url.params.get("id") == "m12b1file12345678":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf_bytes)
        return httpx.Response(404)

    solver, _ = fake_solver(
        {
            "nghich bien": {
                "answer": "A",
                "difficulty_level": "NB",
                "solution_steps": "y' = 3x^2 - 3 <= 0 <=> x in (-1;1)",
            },
            "cuc dai": {"answer": "A", "difficulty_level": "TH", "solution_steps": "x_CD = -1 => y = 4"},
        }
    )

    report = asyncio.run(
        ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=solver,
            transport=httpx.MockTransport(handler),
        )
    )
    assert report.planned_units == 1
    assert report.created_questions_total == 2
    assert report.content_items_total == 1
    out = report.outcomes[0]
    assert out.taxonomy_code_path == "k12.math.toan_12.c1.b1"

    async def check_db():
        async with SessionLocal() as s:
            qrows = (
                await s.execute(
                    text(
                        "SELECT q.publication_status, q.difficulty_level, tn.code_path::text, cn.code AS curr_code "
                        "FROM questions q "
                        "LEFT JOIN taxonomy_nodes tn ON tn.id = q.primary_taxonomy_node_id "
                        "LEFT JOIN curriculum_nodes cn ON cn.id = q.curriculum_node_id "
                        "WHERE q.tenant_id = :t AND q.stable_code LIKE 'GDRIVE-m12b1file123%' "
                        "ORDER BY q.stable_code"
                    ),
                    {"t": tenant_id},
                )
            ).all()
            crows = (
                await s.execute(
                    text(
                        "SELECT c.publication_status, c.content_type, tn.code_path::text, cn.code AS curr_code "
                        "FROM content_items c "
                        "LEFT JOIN taxonomy_nodes tn ON tn.id = c.primary_taxonomy_node_id "
                        "LEFT JOIN curriculum_nodes cn ON cn.id = c.curriculum_node_id "
                        "WHERE c.id = :cid"
                    ),
                    {"cid": out.content_item_id},
                )
            ).all()
            return qrows, crows

    qrows, crows = asyncio.run(check_db())
    assert len(qrows) == 2
    assert all(r.publication_status == "DRAFT" for r in qrows)
    assert all(r.code_path == "k12.math.toan_12.c1.b1" for r in qrows)
    assert all(r.curr_code == "c1.b1" for r in qrows)
    assert {r.difficulty_level for r in qrows} == {"NB", "TH"}
    assert len(crows) == 1
    assert crows[0].publication_status == "DRAFT"
    assert crows[0].content_type == "LESSON"
    assert crows[0].code_path == "k12.math.toan_12.c1.b1"
    assert crows[0].curr_code == "c1.b1"

    # Re-running the same subject skips cleanly with 0 duplicates.
    again = asyncio.run(
        ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=solver,
            transport=httpx.MockTransport(handler),
        )
    )
    assert again.created_questions_total == 0
    assert again.outcomes[0].reason == "ALREADY_INGESTED"


def test_quality_regression_fixes_for_tf_table_cleanups_and_topic_priority():
    from app.infrastructure.ai_solver import clean_transcription
    from app.modules.drive_sync.internal.thpt_ingest import _filter_inline_equation_figures
    from app.modules.parsers.internal.pdf_extractor import (
        _assemble_exam_artifact,
        _parse_tf_table,
        extract_exam_from_text_lines,
    )
    from app.modules.parsers.public import normalize_document_text

    # 1. Math 10 lesson filename wins over chapter title ("Mệnh đề, tập hợp" -> Bài 02 Tập hợp)
    spec_m10 = THPT_PRIORITY_ROOTS["MATH_10"]
    c_tap_hop = classify_drive_item(
        spec_m10,
        folder_path="/MATH_10/Chương 1. Mệnh đề, tập hợp",
        filename="Bài 02. Tập hợp và các phép toán trên tập hợp.pdf",
        mime_type=PDF_MIME,
    )
    assert c_tap_hop.taxonomy_code_path == "k12.math.toan_10.c1.b2"
    c_bpt = classify_drive_item(
        spec_m10,
        folder_path="/MATH_10/Chương 2. BPT và hệ BPT bậc nhất hai ẩn",
        filename="Bài 01. Bất phương trình bậc nhất hai ẩn.pdf",
        mime_type=PDF_MIME,
    )
    assert c_bpt.taxonomy_code_path == "k12.math.toan_10.c2.b3"

    # 2. Theory text repair fixes Symbol PUA glyphs, TCVN3, and drops TikTok/Page footer watermarks
    repaired = normalize_document_text(
        "TikTok @thptqg2025\nKh«ng chuyÓn thÓ\n\uf022x \uf0ce \u211d\uf0de y = 1\nPage 158"
    )
    assert "\uf022" not in repaired and "\uf0ce" not in repaired and "\uf0de" not in repaired
    assert "TikTok" not in repaired and "Page 158" not in repaired
    assert "∀x ∈ ℝ⇒ y = 1" in repaired

    # 3. Markdown True/False table parsed cleanly into 4 TF statements
    tf_md = (
        "| Khẳng định | Đúng | Sai |\n"
        "| --- | --- | --- |\n"
        "| a) Hàm số có 3 cực trị. | | |\n"
        "| b) a < 0. | | |\n"
        "| c) b > 0. | | |\n"
        "| d) c > 0. | | |"
    )
    parsed_tf = _parse_tf_table(tf_md)
    assert parsed_tf == {
        "a": "Hàm số có 3 cực trị.",
        "b": "a < 0.",
        "c": "b > 0.",
        "d": "c > 0.",
    }
    _ = _assemble_exam_artifact  # imported cleanly from internal extractor

    # 4. Page footer + empty-dot MCQ options keep SINGLE_CHOICE shape instead of falling back to ESSAY
    art = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Câu 11. Hàm số có bao nhiêu điểm cực trị?", (50.0, 100.0, 500.0, 120.0)),
                    ("A. .   B. .   C. .   D. .", (50.0, 130.0, 500.0, 150.0)),
                    ("Page 158", (280.0, 810.0, 340.0, 825.0)),
                ],
            )
        ]
    )
    q11 = art.sections[0].questions[0]
    assert q11.item_type == "SINGLE_CHOICE"
    assert len(q11.options_md) == 4
    assert all("Page 158" not in o for o in q11.options_md)

    # 5. clean_transcription removes picture stubs & trailing Kết quả:
    cleaned = clean_transcription("Cho hàm số $y = x^2$.\\begin{picture}(0,0)\\end{picture}\nKết quả:")
    assert "\\begin{picture}" not in cleaned
    assert not cleaned.endswith("Kết quả:")

    # 6. Equation-sized figure bbox dropped when stem_latex has no diagram reference, real graph kept
    eq_box = ({"page_no": 1, "x0": 100.0, "y0": 100.0, "x1": 160.0, "y1": 140.0},)
    assert _filter_inline_equation_figures((b"png1",), eq_box, "Cho hàm số $y=\\frac{x}{2^x}$.") == ()
    assert _filter_inline_equation_figures((b"png1",), eq_box, "Cho đồ thị như hình vẽ bên.") == (b"png1",)
    wide_eq = ({"page_no": 1, "x0": 48.0, "y0": 100.0, "x1": 546.0, "y1": 136.0},)
    multiline_eq = ({"page_no": 1, "x0": 48.0, "y0": 100.0, "x1": 342.0, "y1": 173.0},)
    assert _filter_inline_equation_figures((b"eq",), wide_eq, "Xét dãy giá trị như sau: 1, 2, 100.") == ()
    assert _filter_inline_equation_figures((b"eq",), multiline_eq, "Chiều cao liệt kê ở bảng sau:") == ()

    # 7. Glued .B. / .D. options split cleanly and semicolon-only OLE option stubs trigger fail-closed
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.questions.internal.machine_ingest import unreadable_text_layer

    art_glued = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Câu 1. Hạt nhân có mấy proton?", (50.0, 100.0, 500.0, 120.0)),
                    ("A. 14 proton và 6 neutron.B. 6 proton và 14 neutron.", (50.0, 130.0, 500.0, 150.0)),
                    ("C. 6 proton và 8 neutron.D. 8 proton và 6 neutron.", (50.0, 155.0, 500.0, 175.0)),
                ],
            )
        ]
    )
    q1 = art_glued.sections[0].questions[0]
    assert q1.item_type == "SINGLE_CHOICE"
    assert q1.options_md == (
        "14 proton và 6 neutron.",
        "6 proton và 14 neutron.",
        "6 proton và 8 neutron.",
        "8 proton và 6 neutron.",
    )
    res_no_opts = SolveResult(
        answer_schema={"kind": "CLUSTER_TRUE_FALSE"},
        solved_answer={"a": True, "b": False, "c": True, "d": False},
        solution_steps=None,
        difficulty_level="TH",
        taxonomy_node_id=None,
        answer_source="AI",
        topic_source="AI",
    )
    assert unreadable_text_layer("Cho hàm số", ["và ;", "và ;", "và ;", "và ."], res_no_opts) == "OPTIONS_UNREADABLE"

    # 8. Repair \\x0c/\\t/\\n LaTeX escapes, split mixed prose-math, extract Dạng N, and convert 1..4/pipe TF
    from app.modules.drive_sync.internal.thpt_manifest import extract_dang_spec

    bad_latex = clean_transcription("Cho hàm số $y = \\\x0crac{1}{3}mx^3 + 1 với m là tham số$, $\\\text{MeV}/c$.")
    assert "\\frac{1}{3}" in bad_latex
    assert "\\text{MeV}/c" in bad_latex
    assert "với m là tham số" in bad_latex and "$y = \\frac{1}{3}mx^3 + 1$ với m là tham số" in bad_latex

    assert extract_dang_spec("DẠNG 5: RIÊNG VỀ CỰC TRỊ HÀM BẬC 3") == ("d5", "Dạng 5: Cực trị hàm bậc 3")
    assert extract_dang_spec("Bài 01_Dạng 01. Xác định mệnh đề_GV.pdf") == ("d1", "Dạng 1: Xác định mệnh đề")

    art_word = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Dạng 2: Từ trường dòng điện thẳng", (50.0, 60.0, 400.0, 75.0)),
                    ("Câu 1. Phát biểu nào sau đây đúng?", (50.0, 90.0, 500.0, 105.0)),
                    ("1. Hướng lên trên.", (50.0, 110.0, 300.0, 125.0)),
                    ("2. Hướng xuống dưới.", (50.0, 130.0, 300.0, 145.0)),
                    ("3. Hướng sang trái.", (50.0, 150.0, 300.0, 165.0)),
                    ("4. Hướng sang phải. Hướng dẫn: Quy tắc nắm tay phải.", (50.0, 170.0, 500.0, 185.0)),
                    ("2. Trắc nghiệm đúng sai", (50.0, 200.0, 300.0, 215.0)),
                    ("Câu 2. Hãy chỉ ra đúng, sai:", (50.0, 225.0, 400.0, 240.0)),
                    ("| Mệnh đề | Đúng | Sai |", (50.0, 250.0, 500.0, 265.0)),
                    ("| --- | --- | --- |", (50.0, 268.0, 500.0, 280.0)),
                    ("| a) Ý một | Đ | |", (50.0, 285.0, 500.0, 300.0)),
                    ("| b) Ý hai | | S |", (50.0, 305.0, 500.0, 320.0)),
                    ("| c) Ý ba | Đ | |", (50.0, 325.0, 500.0, 340.0)),
                    ("| d) Ý bốn | | S |", (50.0, 345.0, 500.0, 360.0)),
                    ("Chủ đề 2. LỰC TỪ", (50.0, 380.0, 300.0, 395.0)),
                    ("Tóm tắt lý thuyết không nên lọt vào câu 2.", (50.0, 400.0, 450.0, 415.0)),
                ],
            )
        ]
    )
    wqs = [q for s in art_word.sections for q in s.questions]
    assert len(wqs) == 2
    assert wqs[0].item_type == "SINGLE_CHOICE"
    assert wqs[0].options_md == ("Hướng lên trên.", "Hướng xuống dưới.", "Hướng sang trái.", "Hướng sang phải.")
    assert wqs[0].subtopic_title == "Dạng 2: Từ trường dòng điện thẳng"
    assert "Quy tắc" in (wqs[0].solution_md or "") and "Hướng dẫn" not in wqs[0].options_md[3]
    assert wqs[1].item_type == "CLUSTER_TRUE_FALSE"
    assert wqs[1].options_md == ("Ý một", "Ý hai", "Ý ba", "Ý bốn")
    assert wqs[1].paired_answer == "ĐSĐS"
    assert "Tóm tắt lý thuyết" not in wqs[1].stem_md

    # 9. Strip (MĐ ...)/(SGK ...) prefix tags, repair literal \na) newlines, split TF stem, detect holes
    from app.infrastructure.ai_solver import extract_tf_statements_from_stem, text_layer_artefacts

    assert clean_transcription("(MĐ 2021 – ĐỢT 2) Hàm số nào?") == "Hàm số nào?"
    assert clean_transcription("(SGK - KNTT 11 - Tập 2) Giải:\na)\nb)").startswith("Giải:")
    repaired_nl = clean_transcription("Giải phương trình sau:\\na) \\cos x = 0\\nb) \\sin x = 1")
    assert "\na)" in repaired_nl and "\nb)" in repaired_nl and "\\na)" not in repaired_nl
    assert "\\neq" in clean_transcription("$a \\neq 0$")
    assert text_layer_artefacts("Giải mỗi bất phương trình sau:\na)\nb)")
    assert text_layer_artefacts("Giải các phương trình sau:")
    assert text_layer_artefacts("Xét tính hội tụ của dãy sau tùy theo giá trị của :")
    assert text_layer_artefacts("Hàm số nghịch biến trên")
    tf_split = extract_tf_statements_from_stem(
        "Cho hàm số.\nKhẳng định Đúng hay Sai cho mỗi ý a), b), c), d):\na) Ý 1.\nb) Ý 2.\nc) Ý 3.\nd) Ý 4."
    )
    assert tf_split == ("Cho hàm số.", ("Ý 1.", "Ý 2.", "Ý 3.", "Ý 4."))

    # 10. Regressions: page-split T/F table, leading solution, inline 1..4 MCQ, essay a..d stay ESSAY.
    from app.modules.parsers.internal.pdf_extractor import (
        ExtractedQuestionDraft,
        ExtractedSectionDraft,
        PdfExtractionArtifact,
        _is_tf_fragment_table,
    )
    from app.modules.parsers.internal.service import _rendered_text_is_unusable

    assert _is_tf_fragment_table(type("T", (), {"rows": (("d)", "Hàm số đồng biến", "", ""),)})()) is True

    fake_qs_many = tuple(
        ExtractedQuestionDraft(
            question_no=i + 1,
            page_number=1,
            points=0.25,
            item_type="SINGLE_CHOICE",
            stem_md="Một câu có (cid:3)" if i < 2 else f"Câu bình thường số {i + 1}",
            options_md=("A", "B", "C", "D"),
            paired_answer=None,
            bbox_json={"x0": 40.0, "y0": 50.0, "x1": 500.0, "y1": 120.0},
            original_question_label=f"Câu {i + 1}",
        )
        for i in range(20)
    )
    art_mostly_good = PdfExtractionArtifact(
        pages=(),
        sections=(ExtractedSectionDraft(section_code="PART_I", title="Phần I", questions=fake_qs_many),),
        raw_line_count=20,
    )
    assert _rendered_text_is_unusable(art_mostly_good) is False

    art_broken = PdfExtractionArtifact(
        pages=(),
        sections=(ExtractedSectionDraft(section_code="PART_I", title="Phần I", questions=fake_qs_many[:4]),),
        raw_line_count=4,
    )
    assert _rendered_text_is_unusable(art_broken) is True

    art_regressions = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Câu 1. Hình nào đúng?", (50.0, 50.0, 400.0, 65.0)),
                    ("A. Hình 1.", (50.0, 70.0, 200.0, 85.0)),
                    ("B. Hình 2.", (250.0, 70.0, 400.0, 85.0)),
                    ("C. Hình 3.", (50.0, 90.0, 200.0, 105.0)),
                    ("D. B là cực dương.", (250.0, 90.0, 450.0, 105.0)),
                    ("Hướng dẫn: Quy tắc nắm tay phải.", (50.0, 110.0, 450.0, 125.0)),
                    ("Câu 2. Chọn hình vẽ đúng tương ứng với các số sau đây.", (50.0, 140.0, 500.0, 155.0)),
                    ("1. Hình a. 2. Hình b. 3. Hình c. 4. Hình d.", (50.0, 160.0, 500.0, 175.0)),
                    ("Câu 3. Chọn phát biểu đúng.", (50.0, 190.0, 400.0, 205.0)),
                    ("1. A là Bắc.", (50.0, 210.0, 300.0, 225.0)),
                    ("2. A là Nam.", (50.0, 230.0, 300.0, 245.0)),
                    ("3. Đều Bắc.", (50.0, 250.0, 300.0, 265.0)),
                    ("4. Đều Nam. Hãy chọn đáp án đúng tương ứng với các số trên đây.", (50.0, 270.0, 520.0, 285.0)),
                    ("Câu 4. Giải các phương trình sau:", (50.0, 300.0, 400.0, 315.0)),
                    ("a) 3^{2x}=9", (50.0, 320.0, 300.0, 335.0)),
                    ("b) 5^x=25", (50.0, 340.0, 300.0, 355.0)),
                    ("c) 2^x=8", (50.0, 360.0, 300.0, 375.0)),
                    ("d) 4^x=16", (50.0, 380.0, 300.0, 395.0)),
                    ("e) 7^x=49", (50.0, 400.0, 300.0, 415.0)),
                    ("Câu 5. Cho hàm số bậc ba:", (50.0, 440.0, 400.0, 455.0)),
                    ("| Khẳng định |  | Đúng | Sai |", (50.0, 470.0, 500.0, 485.0)),
                    ("| --- | --- | --- | --- |", (50.0, 490.0, 500.0, 502.0)),
                    ("| a) | Ý A | | |", (50.0, 505.0, 500.0, 520.0)),
                    ("| b) | Ý B | | |", (50.0, 525.0, 500.0, 540.0)),
                    ("| c) | Ý C | | |", (50.0, 545.0, 500.0, 560.0)),
                ],
            ),
            (
                595.0,
                842.0,
                [
                    ("| d) | Ý D | | |", (50.0, 60.0, 500.0, 75.0)),
                ],
            ),
        ]
    )
    rqs = [q for s in art_regressions.sections for q in s.questions]
    assert len(rqs) == 5
    assert rqs[0].item_type == "SINGLE_CHOICE"
    assert rqs[0].options_md[3] == "B là cực dương."
    assert "Quy tắc" in (rqs[0].solution_md or "")
    assert rqs[1].item_type == "SINGLE_CHOICE" and rqs[1].options_md == ("Hình a.", "Hình b.", "Hình c.", "Hình d.")
    assert rqs[2].item_type == "SINGLE_CHOICE" and rqs[2].options_md[3] == "Đều Nam."
    assert rqs[3].item_type == "ESSAY" and "a)" in rqs[3].stem_md
    assert rqs[4].item_type == "CLUSTER_TRUE_FALSE" and rqs[4].options_md == ("Ý A", "Ý B", "Ý C", "Ý D")
    assert extract_tf_statements_from_stem("Cho:\na) Đúng. Ý 1\nb) Sai. Ý 2\nc) Đúng. Ý 3\nd) Sai. Ý 4") is None

    # 11. Regressions: 0-area grid lines inside T/F table excluded; 'So sánh...' -> ESSAY; 'có bao nhiêu' -> MCQ.
    from app.infrastructure.pdf_engine import Rect
    from app.modules.parsers.internal.pdf_extractor import _drawing_on_table, _table_to_markdown

    tbl_box = Rect(89.4, 679.9, 528.8, 769.2)
    h_line = Rect(92.1, 682.9, 526.0, 682.9)  # area == 0
    v_line = Rect(92.4, 680.0, 92.4, 765.0)   # area == 0
    cubic_curve = Rect(260.0, 570.0, 390.0, 665.0)
    assert _drawing_on_table(h_line, tbl_box) is True
    assert _drawing_on_table(v_line, tbl_box) is True
    assert _drawing_on_table(cubic_curve, tbl_box) is False

    compact_md = _table_to_markdown((("1. Ý A", None, "", ""), ("2. Ý B", "", "", "")))
    assert compact_md == ["| 1. Ý A |", "| --- |", "| 2. Ý B |"]

    art_more = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Câu 1. So sánh các cặp số sau:", (50.0, 50.0, 400.0, 65.0)),
                    ("a) 2^3 và 3^2", (50.0, 70.0, 300.0, 85.0)),
                    ("b) 5^2 và 2^5", (50.0, 90.0, 300.0, 105.0)),
                    ("c) 7^2 và 2^7", (50.0, 110.0, 300.0, 125.0)),
                    ("d) 4^3 và 3^4", (50.0, 130.0, 300.0, 145.0)),
                    ("Câu 2. Trong các câu sau, có bao nhiêu câu là mệnh đề?", (50.0, 170.0, 480.0, 185.0)),
                    ("a. Ý một. b. Ý hai. c. Ý ba.", (50.0, 190.0, 450.0, 205.0)),
                    ("a) $3$.", (50.0, 210.0, 150.0, 225.0)),
                    ("b) $2$.", (170.0, 210.0, 270.0, 225.0)),
                    ("c) $4$.", (290.0, 210.0, 390.0, 225.0)),
                    ("d) $1$.", (410.0, 210.0, 510.0, 225.0)),
                ],
            )
        ]
    )
    mqs = [q for s in art_more.sections for q in s.questions]
    assert len(mqs) == 2
    assert mqs[0].item_type == "ESSAY" and "a) 2^3" in mqs[0].stem_md
    assert mqs[1].item_type == "SINGLE_CHOICE" and mqs[1].options_md == ("$3$.", "$2$.", "$4$.", "$1$.")

    from app.infrastructure.ai_solver import SolveRequest, _read_transcription

    tf_req = SolveRequest(
        stem_text="Cho hàm số $y=x^2$.",
        item_type="CLUSTER_TRUE_FALSE",
        options=(("a", "$m=0$"), ("b", "$m=1$"), ("c", "$m=2$"), ("d", "$m=3$")),
    )
    tf_stem, tf_opts = _read_transcription(
        {
            "stem_latex": (
                "Cho hàm số $y=x^2$.\n"
                "| Khẳng định | Đúng | Sai |\n"
                "| --- | --- | --- |\n"
                "| a) $m=0$ | | |\n"
                "| b) $m=1$ | | |\n"
            ),
            "options_latex": ["$m=0$", "$m=1$", "$m=2$", "$m=3$"],
        },
        tf_req,
    )
    assert tf_stem == "Cho hàm số $y=x^2$."
    assert "|" not in tf_stem
    assert len(tf_opts) == 4

    # 12. Regressions: math delimiters, \\", swallowed prose in $...$, and counting-MCQ a..d subparts preserved
    from app.infrastructure.ai_solver import clean_transcription, ensure_math_delimiters

    assert ensure_math_delimiters(
        r"$\exists n \in \mathbb{N}, n^2 + 3 \text{ chia$ hết cho } 4."
    ) == r"$\exists n \in \mathbb{N}, n^2 + 3 \text{ chia hết cho } 4$."
    assert ensure_math_delimiters(
        r"Tổng bình phương trong $\Delta MNP$ bằng \frac{657}{2}."
    ) == r"Tổng bình phương trong $\Delta MNP$ bằng $\frac{657}{2}$."
    cleaned_q14 = ensure_math_delimiters(
        r'$B : \text{\"Phương trình } x^2 + 3x = 0 \text{ có nghiệm\"}$'
    )
    assert '\\"' not in cleaned_q14 and r'\text{"Phương trình }' in cleaned_q14

    swallowed_sun = clean_transcription(
        "trong đó $m = 2$ nếu $356 \\le N \\le 365.\n"
        "Hãy áp dụng công thức tại vĩ độ \\varphi = 20^\\circ$ là $a^\\circ "
        "(chính xác tới \\pm 0,5^\\circ). Tính P = \\tan a + \\cot a$."
    )
    assert "Hãy áp dụng công thức" in swallowed_sun
    assert swallowed_sun.count("$") % 2 == 0
    assert "$356 \\le N \\le 365$" in swallowed_sun
    assert "$\\varphi = 20^\\circ$" in swallowed_sun
    assert "$P = \\tan a + \\cot a$" in swallowed_sun

    art_count_mcq = extract_exam_from_text_lines(
        [
            (
                595.0,
                842.0,
                [
                    ("Câu 4. Trong các câu sau, có bao nhiêu câu là mệnh đề?", (50.0, 50.0, 480.0, 65.0)),
                    ("a) Cố lên, sắp đói rồi!", (50.0, 70.0, 300.0, 85.0)),
                    ("b) Số 15 là số nguyên tố.", (50.0, 90.0, 300.0, 105.0)),
                    ("c) Tổng các góc của một tam giác là 180°.", (50.0, 110.0, 380.0, 125.0)),
                    ("d) x là số nguyên dương.", (50.0, 130.0, 300.0, 145.0)),
                    ("A. 3.", (50.0, 155.0, 140.0, 170.0)),
                    ("B. 2.", (170.0, 155.0, 260.0, 170.0)),
                    ("C. 4.", (290.0, 155.0, 380.0, 170.0)),
                    ("D. 1.", (410.0, 155.0, 500.0, 170.0)),
                ],
            )
        ]
    )
    cq4 = art_count_mcq.sections[0].questions[0]
    assert cq4.item_type == "SINGLE_CHOICE"
    assert cq4.options_md == ("3.", "2.", "4.", "1.")
    assert "a) Cố lên, sắp đói rồi!" in cq4.stem_md
    assert "d) x là số nguyên dương." in cq4.stem_md

    # 13. Regressions: read_many preserves per-question difficulty_level instead of file difficulty_hint
    import json

    from app.infrastructure.ai_solver import AiSolver, ReadItem
    from tests.ai_fakes import ai_settings

    batch_payload = json.dumps(
        {
            "items": [
                {
                    "index": 0,
                    "stem_latex": "Hàm số nào đồng biến trên $\\mathbb{R}$?",
                    "options_latex": ["$y=x^3+x$", "$y=x^2$", "$y=-x$", "$y=x^4$"],
                    "answer": "A",
                    "difficulty_level": "NB",
                }
            ]
        }
    )

    def _mock_gemini(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": batch_payload}]}}]},
        )

    async def _check_read_many_difficulty() -> None:
        solver = AiSolver(
            settings=ai_settings(gemini_api_key="key-1"),
            transport=httpx.MockTransport(_mock_gemini),
        )
        readings = await solver.read_many(
            [
                ReadItem(
                    index=0,
                    item_type="SINGLE_CHOICE",
                    stem_text="Hàm số nào đồng biến trên R?",
                    option_count=4,
                    image_png=b"\x89PNG\r\n\x1a\n",
                )
            ]
        )
        reading, prov = readings[0]
        assert reading["difficulty_level"] == "NB"
        res = await solver.solve(
            SolveRequest(
                stem_text="Hàm số nào đồng biến trên R?",
                item_type="SINGLE_CHOICE",
                options=(("A", "y=x^3+x"), ("B", "y=x^2"), ("C", "y=-x"), ("D", "y=x^4")),
                existing_answer="A",
                source_solution="Ta có y' = 3x^2 + 1 > 0 với mọi x.",
                difficulty_hint="VDC",
                reading=reading,
                reading_provider=prov,
            )
        )
        assert res.difficulty_level == "NB"

    asyncio.run(_check_read_many_difficulty())

    # 14. Regressions: extract_dang_spec & topic/type guardrails prevent future classification drift
    from app.modules.drive_sync.internal.thpt_manifest import extract_dang_spec
    from app.modules.questions.internal.machine_ingest import RawQuestion, solve_raw

    assert extract_dang_spec("Dạng 2: Xác định độ lệch pha............") == ("d2", "Dạng 2: Xác định độ lệch pha")
    assert extract_dang_spec("Dạng 4: TÌM CỰC TRỊ CỦA HÀM SỐ CHO BỞI BIỂU THỨC") == (
        "d4",
        "Dạng 4: Tìm cực trị của hàm số cho bởi biểu thức",
    )
    assert extract_dang_spec("Dạng 1: Lý thuyết và áp dụng định lý cosin") == (
        "d1",
        "Dạng 1: Lí thuyết và áp dụng định lí côsin",
    )
    assert extract_dang_spec("Dạng 1: Giải phương trình mũ và logarit") == (
        "d1",
        "Dạng 1: Giải phương trình mũ và lôgarit",
    )
    assert extract_dang_spec("Dạng 5: năng lực") is None
    assert extract_dang_spec("Dạng 1: Câu hỏi điền khuyết") is None
    assert extract_dang_spec("Dạng 2: Nối cột") is None
    assert extract_dang_spec("Dạng 3: Câu hỏi tự luận") is None

    h_mono = TaxonomyHint(
        uuid.uuid4(), "k12.math.toan_12.c1.b1", "Bài 1: Tính đơn điệu của hàm số", (), "k12.math.toan_12.c1.b1"
    )
    h_ext = TaxonomyHint(
        uuid.uuid4(), "k12.math.toan_12.c1.b2", "Bài 2: Cực trị của hàm số", (), "k12.math.toan_12.c1.b2"
    )
    h_d5 = TaxonomyHint(
        uuid.uuid4(), "k12.math.toan_12.c1.b1.d5", "Dạng 5: RIÊNG VỀ CỰC TRỊ HÀM BẬC 3", (), "k12.math.toan_12.c1.b1.d5"
    )
    h_seq = TaxonomyHint(
        uuid.uuid4(), "k12.math.toan_11.c2.b5", "Bài 5: Dãy số và cách cho dãy số", (), "k12.math.toan_11.c2.b5"
    )
    h_trig = TaxonomyHint(
        uuid.uuid4(), "k12.math.toan_11.c1.b4", "Bài 4: Phương trình lượng giác cơ bản", (), "k12.math.toan_11.c1.b4"
    )

    solver_guard, _ = fake_solver(
        {
            "cực trị": {"answer": "C", "taxonomy_node_id": str(h_mono.id), "difficulty_level": "TH"},
            "nghịch biến": {"answer": "A", "taxonomy_node_id": str(h_d5.id), "difficulty_level": "TH"},
            "cos x": {"answer": "Nghiệm", "taxonomy_node_id": str(h_seq.id), "difficulty_level": "VD"},
        }
    )

    async def _check_guardrails() -> None:
        p1 = await solve_raw(
            solver_guard,
            RawQuestion(
                item_type="ESSAY",
                stem_text=(
                    "Tìm số điểm cực trị của hàm số $y = x^4 - 2x^2 + 1$:\n"
                    "A. 1\nB. 2\nD. 0"
                ),
                source_answer="C",
            ),
            (h_mono, h_ext, h_d5),
            topic_lock=True,
        )
        assert p1.item_type == "SINGLE_CHOICE" and len(p1.options) == 4
        assert p1.solve is not None and p1.solve.taxonomy_node_id == h_ext.id

        p2 = await solve_raw(
            solver_guard,
            RawQuestion(
                item_type="SINGLE_CHOICE",
                stem_text="Hàm số $y = x^3 - 3x$ nghịch biến trên khoảng nào?",
                options=("(-1;1)", "(-oo;-1)", "(1;+oo)", "R"),
                source_answer="A",
            ),
            (h_mono, h_ext, h_d5),
            topic_lock=True,
        )
        assert p2.solve is not None and p2.solve.taxonomy_node_id == h_mono.id

        p3 = await solve_raw(
            solver_guard,
            RawQuestion(
                item_type="ESSAY",
                stem_text=r"Giải phương trình lượng giác: $\cos x - \sin 2x = 0$.",
                source_answer="Trình bày lời giải",
            ),
            (h_seq, h_trig),
            topic_lock=True,
        )
        assert p3.solve is not None and p3.solve.taxonomy_node_id == h_trig.id

        p4 = await solve_raw(
            solver_guard,
            RawQuestion(
                item_type="CLUSTER_TRUE_FALSE",
                stem_text="Cho các câu sau đây:\na) “Phan-xi-păng là ngọn núi cao nhất Việt Nam”.",
                options=(
                    "“Phan-xi-păng là ngọn núi cao nhất Việt Nam”.",
                    "“$\\pi^2 < 9,86$”.",
                    "“Học Toán thật vui!”.",
                    "“Cậu cho tớ hỏi câu 2 ra bao nhiêu?”. Hỏi có bao nhiêu câu là mệnh đề?",
                ),
                source_answer="2",
            ),
            (h_mono,),
        )
        assert p4.item_type == "SHORT_NUMERIC" and p4.options == ()
        assert p4.raw.stem_text.count("Phan-xi-păng") == 1
        assert "Hỏi có bao nhiêu câu là mệnh đề?" in p4.raw.stem_text

        from app.infrastructure.ai_solver import text_layer_artefacts

        assert text_layer_artefacts("Cho dãy xác định như sau: . Tìm .")
        assert text_layer_artefacts("Rút gọn biểu thức: ...")
        assert text_layer_artefacts("Chọn công thức đúng:\n1 1 1 1")
        assert text_layer_artefacts("S = bcsinB. 2 2 2 2")
        assert text_layer_artefacts("S = bcsinA.")
        p_stub = await solve_raw(solver_guard, RawQuestion(item_type="ESSAY", stem_text="(SBT – CTST)"), (h_mono,))
        assert p_stub.skipped_reason == "EMPTY_STEM"

        h_mono_d2 = TaxonomyHint(
            uuid.uuid4(),
            "k12.math.toan_12.c1.b1.d2",
            "Dạng 2: Tìm khoảng đồng biến, nghịch biến của hàm số cho bởi công thức",
            (),
            "k12.math.toan_12.c1.b1.d2",
        )
        p_dang = await solve_raw(
            solver_guard,
            RawQuestion(
                item_type="SINGLE_CHOICE",
                stem_text="Hàm số $y = x^3 - 3x$ nghịch biến trên khoảng nào?",
                options=("(-1;1)", "(-oo;-1)", "(1;+oo)", "R"),
                source_answer="A",
            ),
            (h_mono, h_mono_d2),
            topic_lock=True,
        )
        assert p_dang.solve is not None and p_dang.solve.taxonomy_node_id == h_mono_d2.id

    asyncio.run(_check_guardrails())


def test_repairer_rubric_keeps_multipart_labels_and_drive_ingest_filters_spurious_inputs():
    from app.modules.drive_sync.internal.thpt_ingest import (
        _filter_inline_equation_figures,
        _is_compatible_source_answer,
    )
    from app.modules.parsers.internal.pdf_extractor import _lookup_answer, _WorkingQuestion
    from app.modules.quality.internal.repairer import clean_rubric_text

    # 1. clean_rubric_text keeps leading `a)` in multi-part essay rubrics while fixing LaTeX escapes
    raw_rubric = "a) $360^\\circ = 2\\pi$ rad\nb) $3\\pi = 540^\\circ$"
    assert clean_rubric_text(raw_rubric) == raw_rubric

    # 2. _is_compatible_source_answer rejects `-DA-TN` MCQ letter `'B'` on ESSAY and prose essays on SINGLE_CHOICE
    assert _is_compatible_source_answer("ESSAY", "B") is None
    assert _is_compatible_source_answer("ESSAY", "ĐSĐS") is None
    assert _is_compatible_source_answer("SINGLE_CHOICE", "B") == "B"
    assert _is_compatible_source_answer("SINGLE_CHOICE", "Một hệ thực hiện công 80 J...\nĐáp án: 130 J") is None
    assert _is_compatible_source_answer("SHORT_NUMERIC", "B") is None
    assert _is_compatible_source_answer("SHORT_NUMERIC", "-3") == "-3"

    # 3. _lookup_answer never attaches multi-line essay solution prose as MCQ paired_answer
    wq = _WorkingQuestion(
        question_no=2,
        source_qno=2,
        label="Câu 2",
        section_idx=1,
        section_code="PART_I_MCQ",
        section_title="Trắc nghiệm",
        page_number=1,
        page_width=595.0,
        page_height=842.0,
        points=None,
        stem_lines=["Cách nào sau đây không làm thay đổi nội năng?"],
        options_by_key={"A": "a", "B": "b", "C": "c", "D": "d"},
        option_order=["A", "B", "C", "D"],
        tf_by_key={},
        paired_answer=None,
        primary_rects=[],
        figure_rects=[],
    )
    short_ans, sol = _lookup_answer(wq, {}, {2: "Một hệ thực hiện công 80 J...\nĐáp án: 130 J"})
    assert short_ans is None
    assert sol is not None

    # 4. _filter_inline_equation_figures drops multi-clipart decorative options on purely textual stems
    boxes = (
        {"page_no": 3, "x0": 68.0, "y0": 250.0, "x1": 178.0, "y1": 325.0},
        {"page_no": 3, "x0": 188.0, "y0": 250.0, "x1": 299.0, "y1": 325.0},
    )
    assert (
        _filter_inline_equation_figures(
            (b"img1", b"img2"),
            boxes,
            "Trường hợp làm biến đổi nội năng không do thực hiện công là?\n[[FIG_P3_0]]\n[[FIG_P3_1]]",
            ("Đun nóng nước.", "Viên bi rơi.", "Nén khí.", "Cọ xát."),
        )
        == ()
    )
    assert (
        _filter_inline_equation_figures(
            (b"img1", b"img2"),
            boxes,
            "Quan sát hình vẽ bên dưới:\n[[FIG_P3_0]]\n[[FIG_P3_1]]",
        )
        == (b"img1", b"img2")
    )


def test_detect_variant_and_pairing_handles_spaced_da_tn_and_ch() -> None:
    from app.modules.drive_sync.internal.public_drive import DOCX_MIME, PublicDriveEntry
    from app.modules.drive_sync.internal.thpt_manifest import THPT_PRIORITY_ROOTS, plan_ingest_units

    spec = THPT_PRIORITY_ROOTS["MATH_11"]
    entries = [
        PublicDriveEntry(
            id="id_ch",
            name="C7_Bài-25-Hai Mat Phang Vuong Goc - CH.docx",
            is_folder=False,
            mime_type=DOCX_MIME,
            folder_path="/MATH_11",
        ),
        PublicDriveEntry(
            id="id_da",
            name="C7_Bài-25-Hai Mat Phang Vuong Goc - DA TN.docx",
            is_folder=False,
            mime_type=DOCX_MIME,
            folder_path="/MATH_11",
        ),
    ]
    units, _ = plan_ingest_units(spec, entries)
    assert len(units) == 1
    assert units[0].primary.id == "id_ch"
    assert units[0].solution_companion is not None and units[0].solution_companion.id == "id_da"


def test_drive_one_to_one_dang_mapping_and_keyword_precedence() -> None:
    from app.modules.curriculum.internal.default_dangs import DEFAULT_KNTT_DANGS

    spec_m10 = THPT_PRIORITY_ROOTS["MATH_10"]
    circle_rel = classify_drive_item(
        spec_m10,
        folder_path="/MATH_10/Chương 7. Phương pháp tọa độ trong mặt phẳng/Bài 03. Phương trình đường tròn",
        filename="Bài 03_Dạng 03_Vị trí tương đối của đường tròn_GV.pdf",
        mime_type=PDF_MIME,
    )
    assert circle_rel.taxonomy_code_path == "k12.math.toan_10.c7.b20"
    assert circle_rel.skill_slug == "d3"
    assert circle_rel.skill_code_path == "k12.math.toan_10.c7.b20.d3"

    spec_m12 = THPT_PRIORITY_ROOTS["MATH_12"]
    space_line = classify_drive_item(
        spec_m12,
        folder_path="/MATH_12/Chương 05. Phương pháp tọa độ trong không gian/Bài 02. Phương trình đường thẳng",
        filename="Bài 03_Dạng 03. Góc và khoảng cách trong không gian_GV.pdf",
        mime_type=PDF_MIME,
    )
    assert space_line.taxonomy_code_path == "k12.math.toan_12.c5.b15"
    assert space_line.skill_slug == "d3"
    assert space_line.skill_code_path == "k12.math.toan_12.c5.b15.d3"

    for cp, slug in (
        ("k12.math.toan_10.c2.b4", "d3"),
        ("k12.math.toan_10.c3.b6", "d4"),
        ("k12.math.toan_10.c4.b8", "d3"),
        ("k12.math.toan_10.c6.b15", "d4"),
        ("k12.math.toan_10.c7.b20", "d3"),
        ("k12.math.toan_10.c7.b21", "d3"),
        ("k12.math.toan_12.c1.b3", "d3"),
        ("k12.math.toan_12.c1.b4", "d3"),
        ("k12.math.toan_12.c1.b5", "d3"),
        ("k12.math.toan_12.c4.b11", "d4"),
        ("k12.math.toan_12.c4.b12", "d3"),
        ("k12.math.toan_12.c4.b13", "d4"),
        ("k12.math.toan_12.c5.b15", "d3"),
        ("k12.math.toan_12.c5.b16", "d3"),
    ):
        assert slug in dict(DEFAULT_KNTT_DANGS[cp])


def test_store_prepared_digits_agree_guards() -> None:
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.questions.internal.machine_ingest import PreparedQuestion, RawQuestion, store_prepared
    from app.platform.models import Tenant

    async def go() -> None:
        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            tenant = Tenant(slug=f"mi-{suffix}", name="MachineIngest")
            session.add(tenant)
            await session.flush()
            user_id = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
            skill_id = (
                await session.execute(
                    text(
                        "INSERT INTO taxonomy_nodes (tenant_id, node_type, code, code_path) "
                        "VALUES (:t, 'SKILL', :c, CAST(:p AS ltree)) RETURNING id"
                    ),
                    {"t": tenant.id, "c": f"SK_{suffix}", "p": f"SK_{suffix}"},
                )
            ).scalar_one()

        async with tenant_transaction(tenant.id, role=DbRole.APP_RW) as session:
            # 1. Statistics data list tail must NOT be stripped when comparing digits
            stats_raw = RawQuestion(
                item_type="SINGLE_CHOICE",
                stem_text="Cho mẫu số liệu:\n3 4 6 7 8 9 10 12 13 16",
                options=("5", "6", "7", "8"),
                source_answer="A",
            )
            stats_res = SolveResult(
                answer_schema={"correct_option": "A"},
                solved_answer="A",
                solution_steps="Q1 = 5",
                difficulty_level="NB",
                taxonomy_node_id=skill_id,
                answer_source="EXISTING",
                topic_source="LOCKED",
                provider="test",
                numeric_check=None,
                answer_conflict=False,
                unresolved_reason=None,
                stem_latex="Cho mẫu số liệu: $3; 4; 6; 7; 8; 9; 10; 12; 13; 16$",
                options_latex=("5", "6", "7", "8"),
                key_confidence="FILE",
                key_votes=("A",),
                needs_review=False,
            )
            stats_out = await store_prepared(
                session,
                prepared=PreparedQuestion(
                    stats_raw, "SINGLE_CHOICE", tuple(zip("ABCD", stats_raw.options, strict=True)), stats_res, None
                ),
                tenant_id=tenant.id,
                created_by=user_id,
                stable_code=f"MI-STATS-{suffix}",
            )
            assert stats_out.stored and stats_out.ingested is not None
            stats_rat = await session.scalar(
                text(
                    "SELECT a.rationale_json FROM question_version_answers a "
                    "JOIN question_versions v ON v.id = a.question_version_id WHERE v.question_id = :qid"
                ),
                {"qid": stats_out.ingested.question.id},
            )
            assert "TRANSCRIPTION_DIGITS_DIFFER:STEM" not in (stats_rat.get("warnings") or [])

            # 2. Single leaked option digit `\n1` at end of stem + multi-line bracket options recover cleanly
            br_raw = RawQuestion(
                item_type="SINGLE_CHOICE",
                stem_text="Tìm $m$ để $x^2 + y^2 + 2mx = 0$ có bán kính nhỏ nhất.\n1",
                options=("m = 2", "m = 1", "m ≤ 1\nm ≥ 4", "m < 1\nm > 4"),
                source_answer="D",
            )
            br_res = SolveResult(
                answer_schema={"correct_option": "D"},
                solved_answer="D",
                solution_steps="OK",
                difficulty_level="TH",
                taxonomy_node_id=skill_id,
                answer_source="EXISTING",
                topic_source="LOCKED",
                provider="test",
                numeric_check=None,
                answer_conflict=False,
                unresolved_reason=None,
                stem_latex="Tìm $m$ để $x^2 + y^2 + 2mx = 0$ có bán kính nhỏ nhất.",
                options_latex=(
                    r"$m = \frac{1}{2}$",
                    "$m = 1$",
                    r"$\left[\begin{array}{l} m \le 1 \\ m \ge 4 \end{array}\right.$",
                    r"$\left[\begin{array}{l} m < 1 \\ m > 4 \end{array}\right.$",
                ),
                key_confidence="FILE",
                key_votes=("D",),
                needs_review=False,
            )
            br_out = await store_prepared(
                session,
                prepared=PreparedQuestion(
                    br_raw, "SINGLE_CHOICE", tuple(zip("ABCD", br_raw.options, strict=True)), br_res, None
                ),
                tenant_id=tenant.id,
                created_by=user_id,
                stable_code=f"MI-BR-{suffix}",
            )
            assert br_out.stored and br_out.ingested is not None
            br_rat = await session.scalar(
                text(
                    "SELECT a.rationale_json FROM question_version_answers a "
                    "JOIN question_versions v ON v.id = a.question_version_id WHERE v.question_id = :qid"
                ),
                {"qid": br_out.ingested.question.id},
            )
            assert not br_rat.get("needs_review")
            assert not br_rat.get("warnings")

    asyncio.run(go())






def test_questions_of_every_dang_are_solved_together_with_their_own_hints_and_in_order() -> None:
    """A file with several `Dạng`: one concurrency limit for the whole file (no waiting for a slow group), each
    question solved with its own Dạng's SKILL node only, and the results in the order of the file."""
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.drive_sync.internal.thpt_ingest import _solve_by_dang
    from app.modules.questions.public import RawQuestion
    from tests.ai_fakes import ai_settings

    def hint(code: str) -> TaxonomyHint:
        return TaxonomyHint(id=uuid.uuid4(), code=code, name=code)

    scoped = (hint("lesson"), hint("lesson.other"))
    skills = {"1": hint("lesson.dang1"), "2": hint("lesson.dang2"), "3": hint("lesson.dang3")}
    dangs = [("1", "a"), ("2", "b"), ("1", "a"), None, ("3", "c"), ("9", "unknown"), ("2", "b")]
    raws = [RawQuestion("SINGLE_CHOICE", f"Câu {i} hỏi gì?", ("x", "y", "z", "t")) for i in range(len(dangs))]

    class Solver:
        settings = ai_settings(gemini_api_key="", gemini_api_keys="k1,k2,k3,k4")
        in_flight = 0
        peak = 0
        seen: dict[str, tuple[uuid.UUID, ...]] = {}

        async def solve(self, req: SolveRequest) -> SolveResult:
            Solver.in_flight += 1
            Solver.peak = max(Solver.peak, Solver.in_flight)
            Solver.seen[req.stem_text] = tuple(n.id for n in req.taxonomy_nodes)
            # the first Dạng-1 question is the slow one: the old loop made every other Dạng wait for it
            await asyncio.sleep(0.05 if req.stem_text.startswith("Câu 0 ") else 0.005)
            Solver.in_flight -= 1
            return SolveResult(
                answer_schema={"correct_option": "A"}, solved_answer="A", solution_steps=None,
                difficulty_level="TH", taxonomy_node_id=req.taxonomy_nodes[0].id, answer_source="AI",
                topic_source="AI",
            )  # fmt: skip

    prepared = asyncio.run(_solve_by_dang(Solver(), raws, dangs, skills, scoped, difficulty_hint=None))

    assert [p.raw.stem_text for p in prepared] == [r.stem_text for r in raws]  # the file's order
    expected = [skills["1"], skills["2"], skills["1"], None, skills["3"], None, skills["2"]]
    for raw, want in zip(raws, expected, strict=True):
        ids = Solver.seen[raw.stem_text]
        assert ids == ((want.id,) if want is not None else tuple(h.id for h in scoped))
    assert Solver.peak == len(raws)  # all 7 at once (limit 8 with 4 keys): no Dạng waited for another


def test_store_prepared_retries_and_skips_stable_code_conflict(monkeypatch) -> None:
    """`store_prepared` retries once with a random suffix on `STABLE_CODE_TAKEN` and never aborts the batch."""
    from unittest.mock import MagicMock

    import app.modules.questions.internal.machine_ingest as mi
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.questions.internal.machine_ingest import PreparedQuestion, RawQuestion, store_prepared
    from app.modules.questions.internal.service import QuestionConflictError

    opts = ("(0;+\\infty)", "(-\\infty;0)", "R", "(-1;1)")
    prepared = PreparedQuestion(
        raw=RawQuestion("SINGLE_CHOICE", "Hàm số $y=x^2$ đồng biến trên khoảng nào?", opts),
        item_type="SINGLE_CHOICE",
        options=(("A", "(0;+\\infty)"), ("B", "(-\\infty;0)"), ("C", "R"), ("D", "(-1;1)")),
        solve=SolveResult(
            answer_schema={"correct_option": "A"}, solved_answer="A", solution_steps="y'=2x>0 khi x>0",
            difficulty_level="NB", taxonomy_node_id=None, answer_source="AI", topic_source="AI",
        ),  # fmt: skip
        skipped_reason=None,
    )
    seen_codes: list[str] = []
    sentinel = object()

    async def retry_succeeds(session, **kwargs):
        seen_codes.append(kwargs["stable_code"])
        if len(seen_codes) == 1:
            raise QuestionConflictError("STABLE_CODE_TAKEN", "taken twice")
        return sentinel

    monkeypatch.setattr(mi, "ingest_question", retry_succeeds)
    out = asyncio.run(
        store_prepared(
            MagicMock(),
            prepared=prepared,
            tenant_id=uuid.uuid4(),
            created_by=uuid.uuid4(),
            stable_code="GDRIVE-1mlkXf0wP9q4-Q010",
            rights_status="ALLOWED_DERIVATIVE",
        )
    )
    assert out.skipped_reason is None
    assert out.ingested is sentinel
    assert seen_codes[0] == "GDRIVE-1mlkXf0wP9q4-Q010"
    assert seen_codes[1].startswith("GDRIVE-1mlkXf0wP9q4-Q010-")

    async def always_conflicts(session, **kwargs):
        raise QuestionConflictError("STABLE_CODE_TAKEN", "taken")

    monkeypatch.setattr(mi, "ingest_question", always_conflicts)
    skipped = asyncio.run(
        store_prepared(
            MagicMock(),
            prepared=prepared,
            tenant_id=uuid.uuid4(),
            created_by=uuid.uuid4(),
            stable_code="GDRIVE-1mlkXf0wP9q4-Q010",
            rights_status="ALLOWED_DERIVATIVE",
        )
    )
    assert skipped.ingested is None
    assert skipped.skipped_reason == "CONFLICT:STABLE_CODE_TAKEN"


def test_match_file_dang_hint_preview_truncation_and_placeholder_guard() -> None:
    """Semantic Dạng matching overrides number collisions, preview truncation keeps math intact, and placeholder
    image stems are rejected cleanly."""
    from unittest.mock import MagicMock

    from app.infrastructure.ai_solver import SolveResult
    from app.modules.content.internal.bank import _truncate_preserving_math
    from app.modules.drive_sync.internal.study_dang import match_file_dang_hint
    from app.modules.questions.internal.machine_ingest import PreparedQuestion, RawQuestion, store_prepared

    children = (
        TaxonomyHint(
            id=uuid.uuid4(),
            code="d1",
            name="Dạng 1: Xác định các yếu tố và phương trình chính tắc của Elip",
            code_path="k12.math.toan_10.c7.b21.d1",
        ),
        TaxonomyHint(
            id=uuid.uuid4(),
            code="d2",
            name="Dạng 2: Xác định các yếu tố và phương trình của Hypebol, Parabol",
            code_path="k12.math.toan_10.c7.b21.d2",
        ),
    )
    matched = match_file_dang_hint("Dạng 2: Phương trình elip", children)
    assert matched is not None and matched.code == "d1"

    text_with_math = (
        "Giải thích bước đầu tiên khá dài " * 4
        + "ta được $$\\frac{x^2}{25} + \\frac{y^2}{9} = 1$$ rồi suy ra."
    )
    clipped = _truncate_preserving_math(text_with_math, text_with_math.index("\\frac"))
    assert not clipped.endswith("$$…")
    assert clipped.count("$$") % 2 == 0

    bad = PreparedQuestion(
        raw=RawQuestion(
            "SINGLE_CHOICE",
            "Cho các mệnh đề sau:\n(Chưa có nội dung cụ thể trong ảnh)",
            ("4", "3", "2", "5"),
        ),
        item_type="SINGLE_CHOICE",
        options=(("A", "4"), ("B", "3"), ("C", "2"), ("D", "5")),
        solve=SolveResult(
            answer_schema={"correct_option": "A"}, solved_answer="A", solution_steps="ok",
            difficulty_level="TH", taxonomy_node_id=None, answer_source="AI", topic_source="AI",
        ),  # fmt: skip
        skipped_reason=None,
    )
    outcome = asyncio.run(
        store_prepared(MagicMock(), prepared=bad, tenant_id=uuid.uuid4(), created_by=uuid.uuid4(), stable_code="X-1")
    )
    assert outcome.ingested is None and outcome.skipped_reason == "TEXT_UNREADABLE"


def test_docx_ole_study_guide_detection_dedup_and_vision_recovery(monkeypatch) -> None:
    """Broken/OLE DOCX study guides skip `<mc:Fallback>` duplicates and convert to PDF for Vision OCR recovery."""
    from lxml import etree

    import app.modules.drive_sync.internal.thpt_ingest as ti
    from app.modules.drive_sync.internal.public_drive import DOCX_MIME
    from app.modules.parsers.internal.document_converter import _extract_docx_omml_fallback_text
    from app.modules.parsers.public import has_broken_study_math

    broken = (
        "Cho hình bình hành , gọi là giao điểm giữa . "
        "Gọi là trung điểm của . Hai tàu đi từ vị trí , tạo với nhau một góc . "
        "Độ dài bằng ; . A. . B. ."
    )
    assert has_broken_study_math(broken) is True
    assert has_broken_study_math("Lý thuyết thuần chữ bình thường", raw_bytes=b"PK..oleObject..") is True
    assert has_broken_study_math("Hàm số $y=x^2$ liên tục trên $\\mathbb{R}$.", raw_bytes=b"PK..oleObject..") is False

    xml = etree.fromstring(
        '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        "<mc:AlternateContent>"
        "<mc:Choice><w:r><w:t>Định lí cosin</w:t></w:r></mc:Choice>"
        "<mc:Fallback><w:r><w:t>Định lí cosin</w:t></w:r></mc:Fallback>"
        "</mc:AlternateContent>"
        "</w:p>"
    )
    assert _extract_docx_omml_fallback_text(xml) == "Định lí cosin"

    called: dict[str, object] = {}

    class VisionSolver:
        has_vision = True

        async def read_study_guide_pages(self, page_pngs, *, title: str, text_hint: str) -> str:
            called["pages"] = len(page_pngs)
            called["title"] = title
            return "### Định lí cosin\n\n$a^2 = b^2 + c^2 - 2bc\\cos A$"

    monkeypatch.setattr(ti, "convert_office_bytes_to_pdf", lambda raw, *, filename: b"%PDF-fake")
    monkeypatch.setattr(ti, "render_study_guide_pages_for_ai", lambda pdf, max_pages=6: [b"png1", b"png2"])

    recovered = asyncio.run(
        ti.extract_study_guide_text_for_ai(
            b"PK..oleObject",
            DOCX_MIME,
            filename="vecto.docx",
            doc_text=broken,
            solver=VisionSolver(),
        )
    )
    assert "$a^2 = b^2 + c^2 - 2bc\\cos A$" in recovered
    assert called == {"pages": 2, "title": "vecto.docx"}


def _make_simple_docx(paragraphs: list[str] | tuple[str, ...]) -> bytes:
    """Build a minimal valid DOCX zip buffer containing the given paragraphs."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    p_xml = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body></w:document>"
    )
    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def test_thpt_ingest_resumes_partial_429_and_honors_max_new_units_and_quota_stop() -> None:
    """Partial/429 files never get stamped complete; retries solve only missing Q{n:03d} and respect quota stops."""
    from app.config import Settings
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.drive_sync.public import ingest_thpt_subject

    seeded = asyncio.run(seed_demo())

    async def _seed_and_user() -> uuid.UUID:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            await seed_kntt_math_physics(session)
        async with SessionLocal() as s:
            return (
                await s.execute(
                    text("SELECT user_id FROM memberships WHERE tenant_id = :t ORDER BY created_at LIMIT 1"),
                    {"t": uuid.UUID(seeded["tenant"]["id"])},
                )
            ).scalar_one()

    tenant_id = uuid.UUID(seeded["tenant"]["id"])
    admin_id = asyncio.run(_seed_and_user())

    fid_a = "m12partA00000001"
    fid_b = "m12partB00000002"
    fid_c = "m12partC00000003"
    docx_a = _make_simple_docx(
        [
            "Chuyên đề: Tính đơn điệu hàm số",
            "Câu 1. Giá trị 1 + 1 bằng bao nhiêu?",
            "A. 1. B. 2. C. 3. D. 4.",
            "Câu 2. Giá trị 2 + 3 bằng bao nhiêu?",
            "A. 4. B. 5. C. 6. D. 7.",
        ]
    )
    docx_b = _make_simple_docx(
        [
            "Câu 1. Giá trị 3 + 3 bằng bao nhiêu?",
            "A. 5. B. 6. C. 7. D. 8.",
        ]
    )
    docx_4q = _make_simple_docx(
        [
            "Câu 1. 1+0? A. 1 B. 2 C. 3 D. 4",
            "Câu 2. 1+1? A. 1 B. 2 C. 3 D. 4",
            "Câu 3. 1+2? A. 1 B. 2 C. 3 D. 4",
            "Câu 4. 1+3? A. 1 B. 2 C. 3 D. 4",
        ]
    )
    root_fid = THPT_PRIORITY_ROOTS["MATH_12"].folder_id

    def make_drive_handler(files: list[tuple[str, str, bytes]]):
        html_root = "".join(
            f'<div class="flip-entry" id="entry-{fid}">'
            f'<a href="https://drive.google.com/file/d/{fid}/view">'
            f'<div class="flip-entry-title">{name}</div></a></div>'
            for fid, name, _ in files
        )
        blob_map = {fid: data for fid, _name, data in files}

        def handler(req: httpx.Request) -> httpx.Response:
            if "embeddedfolderview" in req.url.path and req.url.params.get("id") == root_fid:
                return httpx.Response(200, text=html_root)
            fid_param = req.url.params.get("id")
            if "uc" in req.url.path and fid_param in blob_map:
                return httpx.Response(
                    200,
                    content=blob_map[fid_param],
                    headers={"content-type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
                )
            return httpx.Response(404)

        return httpx.MockTransport(handler)

    class _PartialQuotaSolver:
        has_vision = False

        def __init__(self, *, fail_keywords: tuple[str, ...] = ()) -> None:
            self.settings = Settings()
            self.fail_keywords = fail_keywords
            self.solved_stems: list[str] = []

        async def solve(self, req: SolveRequest) -> SolveResult:
            self.solved_stems.append(req.stem_text)
            tax_id = req.taxonomy_nodes[0].id if req.taxonomy_nodes else None
            if any(k in req.stem_text for k in self.fail_keywords):
                return SolveResult(
                    answer_schema={},
                    solved_answer=None,
                    solution_steps=None,
                    difficulty_level="TH",
                    taxonomy_node_id=tax_id,
                    answer_source="UNRESOLVED",
                    topic_source="LOCKED",
                    unresolved_reason="QUOTA_EXHAUSTED",
                )
            return SolveResult(
                answer_schema={"correct_option": "B"},
                solved_answer="B",
                solution_steps="Tính trực tiếp thu được đáp án B.",
                difficulty_level="NB",
                taxonomy_node_id=tax_id,
                answer_source="AI",
                topic_source="LOCKED",
            )

    transport_two = make_drive_handler(
        [
            (fid_a, "Chuyen de 1 Don dieu ham so P1.docx", docx_a),
            (fid_b, "Chuyen de 1 Don dieu ham so P2.docx", docx_b),
        ]
    )

    async def _run_resume_flow() -> None:
        # 1. Pass 1: fail Q2 on file A; only 1 file allowed via max_new_units=1
        s1 = _PartialQuotaSolver(fail_keywords=("2 + 3",))
        rep1 = await ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=s1,  # type: ignore[arg-type]
            max_new_units=1,
            transport=transport_two,
        )
        assert rep1.stopped_reason == "MAX_NEW_UNITS"
        assert len(rep1.outcomes) == 1
        assert rep1.outcomes[0].created_questions == 1
        assert rep1.outcomes[0].unresolved_questions == 1
        assert rep1.partial_or_failed_units == 1

        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            meta1 = await session.scalar(
                text("SELECT inferred_metadata_json FROM source_documents WHERE tenant_id = :t AND external_id = :e"),
                {"t": tenant_id, "e": f"gdrive:{fid_a}"},
            )
            assert meta1 is not None and meta1.get("thpt_complete") is False

        # 2. Pass 2: healthy solver resumes ONLY Q2 of file A (`Q002`) without re-solving Q1, then consumes B
        s2 = _PartialQuotaSolver()
        rep2 = await ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=s2,  # type: ignore[arg-type]
            max_new_units=2,
            transport=transport_two,
        )
        assert rep2.outcomes[0].drive_file_id == fid_a
        assert rep2.outcomes[0].created_questions == 1
        assert rep2.outcomes[0].unresolved_questions == 0
        assert any("2 + 3" in st for st in s2.solved_stems)
        assert not any("1 + 1" in st for st in s2.solved_stems)
        assert rep2.outcomes[1].drive_file_id == fid_b
        assert rep2.outcomes[1].created_questions == 1

        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            meta2 = await session.scalar(
                text("SELECT inferred_metadata_json FROM source_documents WHERE tenant_id = :t AND external_id = :e"),
                {"t": tenant_id, "e": f"gdrive:{fid_a}"},
            )
            q_codes = (
                await session.execute(
                    text("SELECT stable_code FROM questions WHERE tenant_id = :t AND stable_code LIKE :pfx ORDER BY 1"),
                    {"t": tenant_id, "pfx": f"GDRIVE-{fid_a[:12]}-Q%"},
                )
            ).scalars().all()
            assert meta2 is not None and meta2.get("thpt_complete") is True
            assert q_codes == [f"GDRIVE-{fid_a[:12]}-Q001", f"GDRIVE-{fid_a[:12]}-Q002"]

        # 3. Pass 3: both complete files are skipped as ALREADY_INGESTED without AI calls
        s3 = _PartialQuotaSolver()
        rep3 = await ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=s3,  # type: ignore[arg-type]
            transport=transport_two,
        )
        assert rep3.skipped_already_ingested == 2
        assert s3.solved_stems == []

        # 4. Pass 4: stop_on_quota_exhaustion halts after 2 consecutive 4+ failure files
        transport_fail = make_drive_handler(
            [
                ("m12failfile000001", "Chuyen de 1 Don dieu F1.docx", docx_4q),
                ("m12failfile000002", "Chuyen de 1 Don dieu F2.docx", docx_4q),
                (fid_c, "Chuyen de 1 Don dieu F3.docx", docx_4q),
            ]
        )
        s4 = _PartialQuotaSolver(fail_keywords=("?",))
        rep4 = await ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=s4,  # type: ignore[arg-type]
            stop_on_quota_exhaustion=True,
            transport=transport_fail,
        )
        assert rep4.stopped_reason == "QUOTA_EXHAUSTED"
        assert len(rep4.outcomes) == 2

        # 5. Pass 5: expired deadline_monotonic stops cleanly before processing units with TIME_BUDGET
        import time

        rep5 = await ingest_thpt_subject(
            subject_key="MATH_12",
            tenant_id=tenant_id,
            created_by=admin_id,
            solver=s4,  # type: ignore[arg-type]
            deadline_monotonic=time.monotonic() - 1.0,
            transport=transport_fail,
        )
        assert rep5.stopped_reason == "TIME_BUDGET"
        assert len(rep5.outcomes) == 0

    asyncio.run(_run_resume_flow())


def test_telegram_notify_and_scheduled_harvest_helpers() -> None:
    """Verify Telegram chunking, HTML->plain fallback, missing-config safety, and report formatting."""
    import json

    from app.ops.telegram_notify import send_telegram_message, split_telegram_chunks
    from scripts.scheduled_harvest import choose_next_subject, format_telegram_report, ordered_subjects

    big = "\n".join(f"Line {i}: nội dung dài vừa phải" for i in range(60))
    chunks = split_telegram_chunks(big, limit=300)
    assert len(chunks) > 1
    assert all(len(c) <= 300 for c in chunks)
    assert "\n".join(chunks) == big

    sent_payloads: list[dict[str, object]] = []

    def tg_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        sent_payloads.append(body)
        if body.get("parse_mode") == "HTML":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    async def _run_tg() -> None:
        assert await send_telegram_message("hi", bot_token="", chat_id="123") is False
        ok = await send_telegram_message(
            "<b>Test &amp; Check</b>",
            bot_token="123:abc",
            chat_id="-100999",
            transport=httpx.MockTransport(tg_handler),
        )
        assert ok is True
        assert len(sent_payloads) == 2
        assert sent_payloads[0].get("parse_mode") == "HTML"
        assert "parse_mode" not in sent_payloads[1]

    asyncio.run(_run_tg())

    rot = ordered_subjects(["MATH_10", "MATH_11", "PHYS_10"], "MATH_11")
    assert rot == ["MATH_11", "PHYS_10", "MATH_10"]
    nxt = choose_next_subject(
        ["MATH_10", "MATH_11", "PHYS_10"],
        rot,
        {"MATH_11": {"stopped_reason": "COMPLETE"}, "PHYS_10": {"stopped_reason": "QUOTA_EXHAUSTED"}},
    )
    assert nxt == "PHYS_10"
    nxt_budget = choose_next_subject(
        ["MATH_10", "MATH_11", "PHYS_10"],
        rot,
        {"MATH_11": {"stopped_reason": "COMPLETE"}, "PHYS_10": {"stopped_reason": "TIME_BUDGET"}},
    )
    assert nxt_budget == "PHYS_10"

    report = format_telegram_report(
        {
            "mode": "apply",
            "duration_seconds": 12.5,
            "finished_at_ict": "2026-11-24 19:00 ICT",
            "stopped_reason": "COMPLETE",
            "next_subject": "MATH_12",
            "before": {
                "questions": {"q_published": 4600, "q_verified": 4600, "q_draft": 100, "q_archived": 5},
                "content_items": {"c_total": 500, "c_published": 10, "c_draft": 490},
            },
            "after": {
                "questions": {"q_published": 4650, "q_verified": 4650, "q_draft": 80, "q_archived": 5},
                "content_items": {"c_total": 520, "c_published": 10, "c_draft": 510},
                "outbox_pending": 0,
            },
            "subjects": {
                "MATH_10": {
                    "planned_units": 40,
                    "complete_after_run": 40,
                    "created_questions": 20,
                    "content_items": 5,
                    "partial_or_failed_units": 0,
                    "stopped_reason": None,
                }
            },
            "post_steps": {"flow2_processed": 10, "backfill_edited": 3, "synth_updated": 5},
            "daemons": {"worker": True, "repairer": True, "gatekeeper": True},
        }
    )
    assert "4650" in report and "+50" in report and "40/40 file (100%)" in report and "worker=ON" in report

    import sys
    from pathlib import Path

    from scripts.scheduled_harvest import _ensure_stdio_for_pythonw, hidden_python_executable

    tmp_dir = Path("logs/_pytest_pyw")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        fake_py = tmp_dir / "python.exe"
        fake_py.write_bytes(b"")
        fake_pyw = tmp_dir / "pythonw.exe"
        fake_pyw.write_bytes(b"")
        resolved = hidden_python_executable(str(fake_py))
        if sys.platform == "win32":
            assert Path(resolved).name.lower() == "pythonw.exe"
        log_f = tmp_dir / "out.log"
        orig_out, orig_err = sys.stdout, sys.stderr
        try:
            sys.stdout = None  # type: ignore[assignment]
            sys.stderr = None  # type: ignore[assignment]
            _ensure_stdio_for_pythonw(log_f)
            assert sys.stdout is not None and sys.stderr is not None
        finally:
            if sys.stdout not in (None, orig_out):
                sys.stdout.close()
            sys.stdout, sys.stderr = orig_out, orig_err
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()


def test_drive_manifest_parabol_niuton_roi_tu_do_and_gtln_keyword_matching() -> None:
    from app.infrastructure.ai_solver import TaxonomyHint, keyword_topic
    from app.modules.drive_sync.internal.thpt_manifest import THPT_PRIORITY_ROOTS, classify_drive_item

    m10 = THPT_PRIORITY_ROOTS["MATH_10"]
    t_parabol = classify_drive_item(
        m10,
        folder_path="/MATH_10/Chương 7",
        filename="Bài 04_Dạng 04_Phương trình parabol_GV.pdf",
        mime_type="application/pdf",
    )
    assert t_parabol.taxonomy_code_path == "k12.math.toan_10.c7.b21"

    t_niuton = classify_drive_item(
        m10,
        folder_path="/MATH_10/CHƯƠNG VIII ĐẠI SỐ TỔ HỢP",
        filename="Tổ-24-Đợt-1-CHƯƠNG VIII-ĐẠI SỐ TỔ HỢP-TOÁN 10-CTST-BÀI 3-NHỊ THỨC NIUTON.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert t_niuton.taxonomy_code_path == "k12.math.toan_10.c8.b24"

    p10 = THPT_PRIORITY_ROOTS["PHYS_10"]
    t_roi = classify_drive_item(
        p10,
        folder_path="/PHYS_10",
        filename="CHỦ ĐỀ 11 - THỰC HÀNH ĐO GIA TỐC RƠI TỰ DO - GV.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert t_roi.taxonomy_code_path == "k12.physics.vat_li_10.c2.b5"

    # GTLN / GTNN stems must pick `Dạng 5: Tập giá trị, min max...` rather than `Dạng 6: Đồ thị...`
    d5 = TaxonomyHint(
        uuid.uuid4(),
        "k12.math.toan_11.c1.b3.d5",
        "Dạng 5: Tập giá trị, min max của hàm số lượng giác",
        (),
        "k12.math.toan_11.c1.b3.d5",
    )
    d6 = TaxonomyHint(
        uuid.uuid4(),
        "k12.math.toan_11.c1.b3.d6",
        "Dạng 6: Đồ thị của hàm số lượng giác",
        (),
        "k12.math.toan_11.c1.b3.d6",
    )
    picked = keyword_topic(
        "Giá trị nhỏ nhất của hàm số $y = \\sin x \\sqrt{\\cos x} + \\cos x \\sqrt{\\sin x}$ là",
        (d6, d5),
    )
    assert picked == d5

    # Bài 03 (Dấu tam thức bậc hai) vs Bài 04 (PT quy về PT bậc hai) must map to c6.b16.d1 vs c6.b16.d2 cleanly
    spec10 = THPT_PRIORITY_ROOTS["MATH_10"]
    t_bpt = classify_drive_item(
        spec10,
        folder_path="/MATH_10/Chương 6. Hàm số, đồ thị và ứng dụng/Bài 03. Dấu của tam thức bậc hai",
        filename="Bài 03_Dạng 02_Bất phương trình bậc hai một ẩn_GV.pdf",
        mime_type="application/pdf",
    )
    assert t_bpt.skill_code_path == "k12.math.toan_10.c6.b16.d1"

    t_ptcan = classify_drive_item(
        spec10,
        folder_path="/MATH_10/Chương 6. Hàm số, đồ thị và ứng dụng/Bài 04. Phương trình quy về phương trình bậc hai",
        filename="Bài 04_Dạng 01_Phương trình chứa căn_GV.pdf",
        mime_type="application/pdf",
    )
    assert t_ptcan.skill_code_path == "k12.math.toan_10.c6.b16.d2"

    t_kgm = classify_drive_item(
        spec10,
        folder_path="/MATH_10/Chương 9. Tính xác suất theo định nghĩa cổ điển/Bài 01. Không gian mẫu và biến cố",
        filename="Bài 01_Dạng 02_Không gian mẫu_GV.pdf",
        mime_type="application/pdf",
    )
    assert t_kgm.skill_code_path == "k12.math.toan_10.c8.b25.d1"

    # Số gần đúng / sai số -> c5.b12a; CTST Chương VI / C7 Tam thức bậc 2 -> exact KNTT lesson
    t_ss = classify_drive_item(
        spec10,
        folder_path="/MATH_10/Chương 5/Bài 01. Số gần đúng và sai số",
        filename="Bài 01_Số gần đúng và sai số_GV.pdf",
        mime_type="application/pdf",
    )
    assert t_ss.taxonomy_code_path == "k12.math.toan_10.c5.b12a"
    t_ctst = classify_drive_item(
        spec10,
        folder_path="/MATH_10/BỘ 5. CĐ DẠY THÊM TOÁN 10 (New 2026)",
        filename="C7-B1-DẤU CỦA TAM THỨC BẬC 2-P1.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert t_ctst.taxonomy_code_path == "k12.math.toan_10.c6.b16"

    # MATH_12 skips misplaced Grade 11 folders and non-Math DGNL samples
    spec12 = THPT_PRIORITY_ROOTS["MATH_12"]
    m11_in_12 = classify_drive_item(
        spec12,
        folder_path="/MATH_12/TRỌN BỘ CĐ/11-TAP 1- CĐ DẠY THÊM CTM 2025/CHUONG 5",
        filename="C5-B1-GIOI HAN CUA DAY SO.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert m11_in_12.doc_role == "SKIP"
    phys_dgnl = classify_drive_item(
        spec12,
        folder_path="/MATH_12/Bộ 2. CĐ Tài liệu luyện thi DGNL 2025/ĐH Cần thơ",
        filename="2.-DE-MINH-HOA-VAT-LI_2025.pdf",
        mime_type="application/pdf",
    )
    assert phys_dgnl.doc_role == "SKIP"

    # Physics 10 & 12 keyword coverage (làm quen với vật lý, độ dịch chuyển, đẳng tích, điện từ trường)
    p10 = THPT_PRIORITY_ROOTS["PHYS_10"]
    assert classify_drive_item(
        p10,
        folder_path="/PHYS_10",
        filename="CHỦ ĐỀ 1 - LÀM QUEN VỚI VẬT LÝ - GV.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ).taxonomy_code_path == "k12.physics.vat_li_10.c1.b1"
    assert classify_drive_item(
        p10,
        folder_path="/PHYS_10",
        filename="CHỦ ĐỀ 4 - ĐỘ DỊCH CHUYỂN VÀ QUÃNG ĐƯỜNG ĐI ĐƯỢC - GV.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ).taxonomy_code_path == "k12.physics.vat_li_10.c2.b3"

    p12 = THPT_PRIORITY_ROOTS["PHYS_12"]
    assert classify_drive_item(
        p12,
        folder_path="/PHYS_12/CHƯƠNG 2 - KHÍ LÍ TƯỞNG",
        filename="chủ đề 4 - QUÁ TRÌNH ĐẲNG TÍCH - GV.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ).taxonomy_code_path == "k12.physics.vat_li_12.c2.b6"
    assert classify_drive_item(
        p12,
        folder_path="/PHYS_12/CHƯƠNG 3 - TỪ TRƯỜNG",
        filename="Chương 3 - Chủ đề 6 - Điện từ trường. Mô hình sóng điện từ - GV.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ).taxonomy_code_path == "k12.physics.vat_li_12.c3.b11"


