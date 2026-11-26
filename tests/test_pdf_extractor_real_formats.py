"""Unit tests covering complex Vietnamese exam PDF/DOCX extraction patterns."""

from __future__ import annotations

import io
from pathlib import Path

import docx

from app.modules.parsers.internal.document_converter import (
    _normalize_ocr_line,
    extract_docx_hdc_questions,
    extract_docx_plain_text,
)
from app.modules.parsers.internal.pdf_extractor import (
    _normalize_line_text,
    extract_pdf_exam_structure,
)
from tests.pdf_fixtures import A4, PdfSketch


def test_tcvn3_decoding_preserves_utf8_vietnamese() -> None:
    assert _normalize_line_text("ÑEÀ KIEÅM TRA 12") == "ĐỀ KIỂM TRA 12"
    # Must NOT corrupt normal UTF-8 lines that happen to contain uppercase "Ý" or "Ê"
    utf8_line = "PHẦN II. Câu trắc nghiệm đúng sai (3 điểm). Ý a), b), c), d) ở mỗi câu."
    assert _normalize_line_text(utf8_line) == utf8_line


def test_ocr_prefix_normalization() -> None:
    assert _normalize_ocr_line("Chu 4 (4 điểm):") == "Câu 4 (4 điểm):"
    assert _normalize_ocr_line("Cu 5 (3 diém): Cho một ca nước") == "Câu 5 (3 điểm): Cho một ca nước"
    assert _normalize_ocr_line("Caw $ G3 diém): Test") == "Câu 5 (3 điểm): Test"


def test_hsg_roman_numerals_and_explicit_points() -> None:
    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 30, "KY THI CHON HOC SINH GIOI LOP 10", size=12)
    p1.text(48, 130, "Câu I. (4,0 điểm) CƠ HỌC CHẤT ĐIỂM", size=11)
    p1.text(48, 150, "1. Bỏ qua sức cản không khí.", size=10)
    p1.text(48, 168, "a. Tính vận tốc chạm đất.", size=10)
    p1.text(48, 186, "b. Tính bán kính chính khúc.", size=10)
    p1.text(48, 220, "Câu II (4,0 điểm) CƠ HỌC VẬT RẮN", size=11)
    p1.text(48, 240, "Một thanh cứng đồng chất có khối lượng m.", size=10)

    p2 = sketch.new_page(*A4)
    p2.text(48, 48, "Câu III. (4,0 điểm) NHIỆT HỌC", size=11)
    p2.text(48, 68, "Một bình kín chia làm 2 ngăn.", size=10)
    p2.text(48, 110, "Câu IV (4,0 điểm) THIÊN THỂ", size=11)
    p2.text(48, 130, "Xét sao chổi P chuyển động parabol.", size=10)
    p2.text(48, 170, "Câu V. (4,0 điểm) PHƯƠNG ÁN THỰC HÀNH", size=11)
    p2.text(48, 190, "Thiết lập phương án đo gia tốc trọng trường.", size=10)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 5
    assert [q.original_question_label for q in qs] == ["Câu I", "Câu II", "Câu III", "Câu IV", "Câu V"]
    assert all(q.item_type == "ESSAY" for q in qs)
    assert [q.points for q in qs] == [4.0, 4.0, 4.0, 4.0, 4.0]


def test_gdpt2025_three_part_section_reset_and_essay_scientist_guard() -> None:
    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 36, "PHẦN I. Câu trắc nghiệm nhiều phương án lựa chọn", size=11)
    p1.text(48, 60, "Câu 1: Nhiệt độ tăng thì động năng phân tử", size=10)
    p1.text(48, 78, "A. tăng.   B. giảm.   C. không đổi.   D. bằng 0.", size=10)
    p1.text(48, 110, "PHẦN II. Câu trắc nghiệm đúng sai", size=11)
    p1.text(48, 132, "Câu 1: Một bình hình trụ có pít-tông:", size=10)
    p1.text(48, 150, "a) Khí biến đổi đẳng nhiệt.", size=10)
    p1.text(48, 166, "b) Áp suất tăng 2 lần.", size=10)
    p1.text(48, 182, "c) Thể tích giảm 2 lần.", size=10)
    p1.text(48, 198, "d) Lực tác dụng bằng 250 N.", size=10)
    p1.text(48, 224, "PHẦN III. Câu trắc nghiệm trả lời ngắn", size=11)
    p1.text(48, 246, "Câu 1: Nhiệt độ cuối cùng bằng bao nhiêu độ C?", size=10)
    p1.text(48, 280, "Câu 2. (2,0 điểm): Giải Nobel trao cho A. Hodgkin, A. Huxley và C. Eccles.", size=10)
    p1.text(48, 298, "1. Xác định điện thế nghỉ.", size=10)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 4
    # Strictly increasing global question_no even though source restarts at Câu 1 in Parts II and III
    assert [q.question_no for q in qs] == [1, 2, 3, 4]
    assert [q.item_type for q in qs] == ["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"]


def test_inline_detailed_solutions_pair_without_duplication() -> None:
    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 40, "Câu 1: (5,0 điểm) Một nêm trượt trên mặt phẳng ngang.", size=10)
    p1.text(48, 60, "Tính gia tốc của nêm.", size=10)
    p1.text(48, 85, "Câu 2: (5,0 điểm) Một vật trượt không ma sát.", size=10)
    p1.text(48, 105, "Tính vận tốc tại chân dốc.", size=10)
    p1.text(48, 140, "Đáp án", size=11)
    p1.text(48, 160, "Câu 1: Gia tốc a = g*sin(alpha).", size=10)
    p1.text(48, 185, "Câu 2: Áp dụng 2. a = 5 m/s^2 => v = 4 m/s.", size=10)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 2
    assert qs[0].paired_answer == "Gia tốc a = g*sin(alpha)."
    assert qs[1].paired_answer == "Áp dụng 2. a = 5 m/s^2 => v = 4 m/s."


def test_docx_hdc_table_and_plain_fallback_extraction() -> None:
    d = docx.Document()
    tbl = d.add_table(rows=5, cols=3)
    rows = [
        ("Câu", "Nội dung", "Điểm"),
        ("I", "Câu 1. (4 điểm)", ""),
        ("1", "Tính vận tốc v = 5 m/s", "2,0"),
        ("2", "Tính động năng E = 12,5 J", "2,0"),
        ("II", "Câu 2. (6 điểm)", "6,0"),
    ]
    for r_i, row in enumerate(rows):
        for c_i, val in enumerate(row):
            tbl.cell(r_i, c_i).text = val
    buf = io.BytesIO()
    d.save(buf)
    raw = buf.getvalue()

    hdc = extract_docx_hdc_questions(raw)
    assert hdc is not None
    assert len(hdc) == 2
    assert hdc[0]["points"] == 4.0
    assert "v = 5 m/s" in hdc[0]["content_md"]
    assert hdc[1]["points"] == 6.0

    # Ensure plain OOXML text extractor emits Markdown table cleanly
    md_text = extract_docx_plain_text(raw)
    assert "| Câu | Nội dung | Điểm |" in md_text


def test_optional_real_physics10_hsg_if_present() -> None:
    sample = Path(
        r"C:\Users\admin\.gemini\antigravity\brain\8ad406a8-04ad-4b8f-87f5-eecc70413b70\.user_uploaded\media_1794769825349_76e1929e.pdf"
    )
    if not sample.exists():
        return
    art = extract_pdf_exam_structure(sample.read_bytes())
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 5
    assert [q.original_question_label for q in qs] == ["Câu I", "Câu II", "Câu III", "Câu IV", "Câu V"]
    assert sum(q.points for q in qs) == 20.0


def test_a_constant_c_in_a_formula_is_not_option_c_and_wrapped_lines_are_not_section_headers() -> None:
    from app.modules.parsers.internal.pdf_extractor import _SECTION_HEADER_RE, _extract_mcq_options_from_line

    _, options = _extract_mcq_options_from_line(
        "A. x + C . B. y + C . C. z + C . D. 2w + C .", allow_non_a_start=False
    )
    assert [k for k, _ in options] == ["A", "B", "C", "D"]
    assert options[1][1].startswith("y")  # B keeps its own text, the integral constant stays inside it
    assert _SECTION_HEADER_RE.match("phần của vi mạch giảm đi 15 pm") is None
    assert _SECTION_HEADER_RE.match("PHẦN III. Thí sinh trả lời từ câu 1 đến câu 6") is not None


def test_answer_box_label_does_not_swallow_the_rest_of_the_paper() -> None:
    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 80, "PHẦN III. Thí sinh trả lời từ câu 1 đến câu 3", size=11)
    p1.text(48, 110, "Câu 1: Tính 2 + 3 bằng bao nhiêu?", size=10)
    p1.text(48, 140, "Đáp án:", size=11)
    p1.text(48, 190, "Câu 2: Tính 4 + 5 bằng bao nhiêu?", size=10)
    p1.text(48, 220, "Đáp án:", size=11)
    p1.text(48, 270, "Câu 3: Tính 6 + 7 bằng bao nhiêu?", size=10)
    p1.text(48, 300, "Đáp án:", size=11)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert [q.original_question_label for q in qs] == ["Câu 1", "Câu 2", "Câu 3"]
    assert {q.item_type for q in qs} == {"SHORT_NUMERIC"}
    assert all(q.paired_answer is None for q in qs)


def test_a_paper_with_its_own_solutions_gives_its_keys_and_keeps_the_solution_out_of_the_stem() -> None:
    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 80, "PHẦN I. Thí sinh trả lời từ câu 1 đến câu 2. Mỗi câu chỉ chọn một phương án.", size=10)
    p1.text(48, 110, "Câu 1: Tính 1 + 2 bằng bao nhiêu?", size=10)
    for x, label in ((48, "A. 1"), (140, "B. 2"), (230, "C. 3"), (320, "D. 4")):
        p1.text(x, 135, label, size=10)
    p1.line((230, 138), (240, 138), width=0.6)  # the underlined C: the key of the paper
    p1.text(230, 160, "Lời giải", size=10)
    p1.text(48, 180, "Ta có 1 + 2 = 3 nên chọn đáp án phù hợp.", size=10)
    p1.text(48, 230, "PHẦN II. Thí sinh trả lời từ câu 1 đến câu 1. Mỗi ý chọn đúng hoặc sai.", size=10)
    p1.text(48, 260, "Câu 1: Cho hàm số y = x.", size=10)
    for k, line in enumerate(("a) Hàm số đồng biến", "b) Hàm số nghịch biến", "c) Có cực trị", "d) Đi qua gốc tọa độ")):
        p1.text(48, 280 + 18 * k, line, size=10)
    p1.text(230, 360, "Lời giải", size=10)
    for k, line in enumerate(("a) Đúng: y' = 1", "b) Sai: y' > 0", "c) Sai: không có", "d) Đúng: f(0) = 0")):
        p1.text(48, 380 + 18 * k, line, size=10)
    p1.text(48, 470, "PHẦN III. Thí sinh trả lời từ câu 1 đến câu 1", size=10)
    p1.text(48, 500, "Câu 1: Tính 5 chia 2 (làm tròn đến hàng phần mười).", size=10)
    p1.text(230, 530, "Lời giải", size=10)
    p1.text(48, 550, "Ta có 5 : 2 = 2,5.", size=10)
    p1.text(48, 580, "Đáp án:", size=10)
    p1.text(400, 600, "2 , 5", size=10)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert [q.item_type for q in qs] == ["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"]
    assert [q.paired_answer for q in qs] == ["C", "ĐSSĐ", "2.5"]
    assert all("Lời giải" not in q.stem_md and "Ta có" not in q.stem_md for q in qs)
    assert qs[0].solution_md and "1 + 2 = 3" in qs[0].solution_md
    assert qs[1].options_md[0].startswith("Hàm số đồng biến")


def test_missing_one_mcq_option_and_explicit_tf_stem_do_not_drop_to_essay() -> None:
    from app.modules.parsers.internal.pdf_extractor import _rescue_embedded_abcd_mcq

    sketch = PdfSketch()
    p1 = sketch.new_page(*A4)
    p1.text(48, 60, "Câu 1: Dao động duy trì là dao động tắt dần mà người ta đã:", size=10)
    p1.text(48, 80, "A. Làm mất lực cản của môi trường đối với vật chuyển động.", size=10)
    p1.text(48, 98, "B. Tác dụng vào vật một ngoại lực biến đổi điều hòa.", size=10)
    p1.text(48, 116, "D. Kích thích lại dao động sau khi tắt hẳn.", size=10)
    p1.text(48, 150, "Câu 2: Cho mệnh đề P(x). Với mỗi giá trị x, nhận được mệnh đề đúng hay sai?", size=10)
    p1.text(48, 170, "a) x = 0.", size=10)
    p1.text(48, 186, "b) x = -1.", size=10)
    p1.text(48, 202, "c) x = 1.", size=10)
    p1.text(48, 218, "d) x = 2.", size=10)

    art = extract_pdf_exam_structure(sketch.tobytes())
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 2
    assert qs[0].item_type == "SINGLE_CHOICE" and len(qs[0].options_md) == 4
    assert qs[1].item_type == "CLUSTER_TRUE_FALSE" and len(qs[1].options_md) == 4

    rescued = _rescue_embedded_abcd_mcq(
        "Chọn một đáp án sai khi nói về từ trường\n"
        "| A. | Các đường | sức | từ là đường cong. |\n| --- | --- | --- | --- |\n"
        "B. Không cắt nhau.\nC. Tác dụng lực.\nD. Duy nhất."
    )
    assert rescued is not None
    assert rescued[0] == "Chọn một đáp án sai khi nói về từ trường"
    assert len(rescued[1]) == 4 and rescued[1][0].startswith("Các đường")

    # Trailing counting question glued onto `d)` promotes to SHORT_NUMERIC and keeps prompt intact
    sketch2 = PdfSketch()
    pg = sketch2.new_page(*A4)
    pg.text(48, 60, "Câu 1: Cho các phát biểu sau đây:", size=10)
    pg.text(48, 78, "a) 17 là số nguyên tố.", size=10)
    pg.text(48, 94, "b) Tam giác vuông có đường trung tuyến bằng nửa cạnh huyền.", size=10)
    pg.text(48, 110, "c) Các em cố gắng học tập nhé!", size=10)
    pg.text(
        48,
        126,
        "d) Mọi hình chữ nhật đều nội tiếp được đường tròn. Hỏi có bao nhiêu phát biểu là mệnh đề?",
        size=10,
    )
    art2 = extract_pdf_exam_structure(sketch2.tobytes())
    cq = art2.sections[0].questions[0]
    assert cq.item_type == "SHORT_NUMERIC"
    assert cq.options_md == ()
    assert cq.stem_md.endswith("Hỏi có bao nhiêu phát biểu là mệnh đề?")
    assert "d) Mọi hình chữ nhật đều nội tiếp được đường tròn." in cq.stem_md


def test_docx_numpr_plain_text_and_hdg_tf_answer_extraction() -> None:
    import io
    import zipfile

    from app.modules.parsers.internal.document_converter import extract_docx_plain_text
    from app.modules.parsers.internal.pdf_extractor import _parse_tf_table_full, _rescue_embedded_abcd_mcq
    from app.modules.parsers.internal.service import _build_artifact_from_plain_text

    # 1. Pure Đ/S 2-col table must NEVER become TF statement options ('S','Đ','Đ','S')
    assert _parse_tf_table_full("| a) | S |\n| --- | --- |\n| b) | Đ |\n| c) | Đ |\n| d) | S |") is None

    # 2. Inline MCQ without space after A./B./C. rescues cleanly
    rescued = _rescue_embedded_abcd_mcq("Sau 15 s hai xe cách nhau\nA.22,5 m. B.45 m. C.20,5 m. D. 50,6 m.")
    assert rescued is not None and rescued[1] == ("22,5 m.", "45 m.", "20,5 m.", "50,6 m.")

    # 3. DOCX XML with <w:numPr> ('Câu %1.') + 'Lời giải' + 1x4 Đ/S verdict row + blank c) statement
    buf = io.BytesIO()
    numbering_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:abstractNum w:abstractNumId="1">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="Câu %1."/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="9"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="9"/></w:numPr></w:pPr>'
        "<w:r><w:t>Cho hàm số bậc ba có bảng biến thiên.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>a) Hàm số đồng biến trên (0; 1).</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>b) Cực đại bằng 3.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>c)</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>d) Hàm số liên tục trên R.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Lời giải</w:t></w:r></w:p>"
        "<w:tbl><w:tr>"
        "<w:tc><w:p><w:r><w:t>a) Đúng</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>b) Sai</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>c) Đúng</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>d) Đúng</w:t></w:r></w:p></w:tc>"
        "</w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/numbering.xml", numbering_xml)
        zf.writestr("word/document.xml", document_xml)

    plain = extract_docx_plain_text(buf.getvalue())
    assert "Câu 1. Cho hàm số bậc ba" in plain
    art = _build_artifact_from_plain_text(plain)
    qs = [q for s in art.sections for q in s.questions]
    assert len(qs) == 1
    assert qs[0].item_type == "CLUSTER_TRUE_FALSE"
    assert len(qs[0].options_md) == 4
    assert qs[0].paired_answer == "ĐSĐĐ"
    assert qs[0].solution_md and "a) Đúng" in qs[0].solution_md

    # 4. Dotted TF table rows (`a.`, `b.`, `c.`, `d.`) parse cleanly, and cross-section solution collision is blocked
    from app.modules.parsers.internal.pdf_extractor import _lookup_answer, _WorkingQuestion

    tf_dot = _parse_tf_table_full(
        "| Phát biểu | Đúng | Sai |\n"
        "| --- | --- | --- |\n"
        "| a. Chiều dài quỹ đạo bằng 12 cm | Đ | |\n"
        "| b. Tần số bằng 2π Hz | | S |\n"
        "| c. Vật đi theo chiều dương | S | |\n"
        "| d. Tốc độ cực đại bằng 12π cm/s | Đ | |"
    )
    assert tf_dot is not None and len(tf_dot[0]) == 4
    wq_q1 = _WorkingQuestion(
        question_no=9,
        source_qno=1,
        label="Câu 1",
        section_idx=1,
        section_code="PART_I",
        section_title="",
        page_number=1,
        page_width=595.0,
        page_height=842.0,
        points=None,
        stem_lines=["Người ta thực hiện công 200 J để nén khí trong xilanh. Độ biến thiên nội năng là bao nhiêu?"],
        options_by_key={},
        option_order=[],
        tf_by_key={},
        paired_answer=None,
        primary_rects=[],
        figure_rects=[],
    )
    short_ans, sol_text = _lookup_answer(
        wq_q1,
        {},
        {
            1: (
                "Một hệ thực hiện công 80 J lên môi trường và nội năng tăng 50 J. "
                "Nhiệt lượng là bao nhiêu?\nĐáp án: 130 J"
            )
        },
    )
    assert short_ans is None and sol_text is None

    # 5. Plain-text DOCX fallback inherits true physical page/bbox from rendered PDF so crops never misalign
    from app.modules.parsers.internal.pdf_extractor import (
        ExtractedPageMetric,
        ExtractedQuestionDraft,
        ExtractedSectionDraft,
        PdfExtractionArtifact,
    )
    from app.modules.parsers.internal.service import _align_fallback_bboxes

    real_bbox = {"x0": 30.0, "y0": 716.0, "x1": 580.0, "y1": 768.0, "page_width": 595.3, "page_height": 841.9}
    fake_bbox = {"x0": 40.0, "y0": 70.0, "x1": 555.0, "y1": 100.0, "page_width": 595.0, "page_height": 842.0}
    pdf_art = PdfExtractionArtifact(
        pages=(ExtractedPageMetric(page_no=2, width_pt=595.3, height_pt=841.9, heading="p2"),),
        sections=(
            ExtractedSectionDraft(
                section_code="PART_I",
                title="Phần I",
                questions=(
                    ExtractedQuestionDraft(
                        question_no=1,
                        page_number=2,
                        points=0.25,
                        item_type="SINGLE_CHOICE",
                        stem_md="Mọ(cid:11)t vạ(cid:4)t",
                        options_md=("A", "B", "C", "D"),
                        paired_answer=None,
                        bbox_json=real_bbox,
                        original_question_label="Câu 1",
                    ),
                ),
            ),
        ),
        raw_line_count=10,
    )
    fb_art = PdfExtractionArtifact(
        pages=(),
        sections=(
            ExtractedSectionDraft(
                section_code="PART_I",
                title="Phần I",
                questions=(
                    ExtractedQuestionDraft(
                        question_no=1,
                        page_number=1,
                        points=0.25,
                        item_type="SINGLE_CHOICE",
                        stem_md="Một vật dao động điều hòa",
                        options_md=("a", "b", "c", "d"),
                        paired_answer=None,
                        bbox_json=fake_bbox,
                        original_question_label="Câu 1",
                    ),
                ),
            ),
        ),
        raw_line_count=10,
    )
    aligned = _align_fallback_bboxes(pdf_art, fb_art)
    aq = aligned.sections[0].questions[0]
    assert aq.page_number == 2 and aq.bbox_json == real_bbox
    assert len(aligned.pages) == 1 and aligned.pages[0].page_no == 2


def test_shared_stimulus_grouped_solutions_exam_banner_and_bare_tf_table():
    """Shared stimuli, grouped solutions, exam banners, answer boxes, and bare a..d TF tables parse cleanly."""
    from app.modules.parsers.internal.pdf_extractor import _parse_tf_table_full
    from app.modules.parsers.internal.service import _build_artifact_from_plain_text

    bare_tf = _parse_tf_table_full(
        "|  | Phát biểu |  | Đúng | Sai |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| a | Thể tích khối lập phương là 20,25 m3 |  |  | S |\n"
        "| b | Áp suất lên mặt dưới là 2250 Pa |  | Đ |  |\n"
        "| c | Trọng lượng riêng nước 10000 N/m3 |  | Đ |  |\n"
        "| d | Lực đẩy Ác-si-mét 202,5 N |  | Đ |  |"
    )
    assert bare_tf is not None
    assert bare_tf[0]["a"] == "Thể tích khối lập phương là 20,25 m3"
    assert bare_tf[1] == "SĐĐĐ"

    plain = "\n".join(
        [
            "Phần II. Câu trắc nghiệm đúng sai",
            "Câu 1. Một khối lập phương cạnh 0,30 m chìm 3/4 trong nước.",
            "|  | Phát biểu | Đúng | Sai |",
            "| --- | --- | --- | --- |",
            "| a | Thể tích bằng 20,25 m3 |  | S |",
            "| b | Áp suất mặt dưới 2250 Pa | Đ |  |",
            "| c | Trọng lượng riêng nước 10000 N/m3 | Đ |  |",
            "| d | Lực đáy 202,5 N | Đ |  |",
            "PHẦN III. Câu trắc nghiệm trả lời ngắn",
            "Dữ liệu Câu 1 – 2 Một khối đá hoa cương có kích thước 2,0 m x 3,0 m x 1,5 m, ρ = 2750 kg/m3.",
            "Câu 1. Thể tích hình hộp chữ nhật bằng bao nhiêu? (tính theo m3)",
            "| Đáp án: | 9 |  |  |  |",
            "| --- | --- | --- | --- | --- |",
            "Câu 2. Khối lượng của khối đá hoa cương bằng bao nhiêu? (tính theo 10^4 gam)",
            "| Đáp án: | 2 | 4 | 7 | 5 |",
            "| --- | --- | --- | --- | --- |",
            "Hướng dẫn giải",
            "Câu 1. Thể tích của hình hộp chữ nhật là 9 m3.",
            "V = 2.3.1,5 = 9 m3.",
            "Câu 2. Khối lượng của khối đá hoa cương là 2475.10^4 g.",
            "Dữ liệu Câu 3 - 4: Một chiếc tàu bị thủng lỗ ở độ sâu 2,8 m.",
            "Câu 3. Áp suất nước lên miếng vá là bao nhiêu? (10^3 Pa)",
            "Đáp án: 2 8",
            "Câu 4. Lực tối thiểu giữ miếng vá là bao nhiêu N?",
            "Đáp án: 4 2 0",
            "III – BÀI TẬP LUYỆN TẬP",
            "MÔN: VẬT LÍ 10",
            "Thời gian làm bài: 50 phút, không kể thời gian phát đề.",
            "Họ, tên thí sinh: ................................................",
            "Lớp: ............................................................",
        ]
    )
    art = _build_artifact_from_plain_text(plain)
    qs = [q for sec in art.sections for q in sec.questions]
    assert len(qs) == 5, [q.stem_md for q in qs]
    assert qs[0].item_type == "CLUSTER_TRUE_FALSE"
    assert qs[0].paired_answer == "SĐĐĐ"
    for q in qs[1:]:
        assert q.item_type == "SHORT_NUMERIC"
        assert "Đáp án" not in q.stem_md
        assert "MÔN: VẬT LÍ 10" not in q.stem_md
    assert "khối đá hoa cương" in qs[1].stem_md and "khối đá hoa cương" in qs[2].stem_md
    assert qs[1].paired_answer == "9" and qs[2].paired_answer == "2475"
    assert qs[1].solution_md and "9 m3" in qs[1].solution_md
    assert qs[2].solution_md and "2475" in qs[2].solution_md
    assert "thủng lỗ ở độ sâu 2,8 m" in qs[3].stem_md and "thủng lỗ ở độ sâu 2,8 m" in qs[4].stem_md
    assert qs[3].paired_answer == "28" and qs[4].paired_answer == "420"


def test_align_fallback_bboxes_matches_by_stem_when_pdf_drops_question():
    """When LibreOffice PDF drops a question, remaining fallback questions still align to their own physical bbox."""
    from app.modules.parsers.internal.pdf_extractor import (
        ExtractedPageMetric,
        ExtractedQuestionDraft,
        ExtractedSectionDraft,
        PdfExtractionArtifact,
    )
    from app.modules.parsers.internal.service import _align_fallback_bboxes

    b2 = {"x0": 30.0, "y0": 400.0, "x1": 560.0, "y1": 500.0, "page_width": 595.0, "page_height": 842.0}
    pdf_art = PdfExtractionArtifact(
        pages=(ExtractedPageMetric(page_no=3, width_pt=595.0, height_pt=842.0, heading="p3"),),
        sections=(
            ExtractedSectionDraft(
                section_code="PART_I",
                title="Phần I",
                questions=(
                    ExtractedQuestionDraft(
                        question_no=1,
                        page_number=3,
                        points=1.0,
                        item_type="SINGLE_CHOICE",
                        stem_md="Một tàu ngầm đang di chuyển dưới biển sâu",
                        options_md=("A", "B", "C", "D"),
                        paired_answer=None,
                        bbox_json=b2,
                        original_question_label="Câu 1",
                    ),
                ),
            ),
        ),
        raw_line_count=5,
    )
    fb_box1 = {"x0": 40.0, "y0": 70.0, "x1": 555.0, "y1": 100.0, "page_width": 595.0, "page_height": 842.0}
    fb_box2 = {"x0": 40.0, "y0": 110.0, "x1": 555.0, "y1": 140.0, "page_width": 595.0, "page_height": 842.0}
    fb_art = PdfExtractionArtifact(
        pages=(),
        sections=(
            ExtractedSectionDraft(
                section_code="PART_I",
                title="Phần I",
                questions=(
                    ExtractedQuestionDraft(
                        question_no=1,
                        page_number=1,
                        points=1.0,
                        item_type="CLUSTER_TRUE_FALSE",
                        stem_md="Một khối hình lập phương bằng gỗ nổi trên nước",
                        options_md=("a", "b", "c", "d"),
                        paired_answer="ĐĐSĐ",
                        bbox_json=fb_box1,
                        original_question_label="Câu 1",
                    ),
                    ExtractedQuestionDraft(
                        question_no=2,
                        page_number=1,
                        points=1.0,
                        item_type="SINGLE_CHOICE",
                        stem_md="Một tàu ngầm đang di chuyển dưới biển sâu",
                        options_md=("A", "B", "C", "D"),
                        paired_answer=None,
                        bbox_json=fb_box2,
                        original_question_label="Câu 1",
                    ),
                ),
            ),
        ),
        raw_line_count=10,
    )
    aligned = _align_fallback_bboxes(pdf_art, fb_art)
    q_dropped, q_kept = aligned.sections[0].questions
    assert q_dropped.bbox_json == {}
    assert q_kept.page_number == 3 and q_kept.bbox_json == b2


def test_essay_tail_imperative_and_duplicate_tf_key_stripping():
    """Essay stems ending with 'Tính:' keep a..d sub-parts as ESSAY; duplicate 'd) ' in TF cell is stripped."""
    from app.modules.parsers.internal.pdf_extractor import _parse_tf_table_full
    from app.modules.parsers.internal.service import _build_artifact_from_plain_text

    plain = (
        "PHẦN B. BÀI TẬP TỰ LUẬN\n"
        "Câu 35. Cho khối tứ diện đều $ABCD$ cạnh $a$. Tính:\n"
        "a) Khoảng cách giữa hai đường thẳng $AB$ và $CD$;\n"
        "b) Chiều cao và thể tích của khối tứ diện đều;\n"
        "c) Côsin của góc giữa đường thẳng và mặt phẳng;\n"
        "d) Côsin của số đo góc nhị diện.\n"
    )
    art = _build_artifact_from_plain_text(plain)
    qs = [q for sec in art.sections for q in sec.questions]
    assert len(qs) == 1
    assert qs[0].item_type == "ESSAY"

    parsed = _parse_tf_table_full(
        "|  | Phát biểu | Đúng | Sai |\n"
        "| --- | --- | --- | --- |\n"
        "| a | Phát biểu 1 | Đ | |\n"
        "| b | Phát biểu 2 | | S |\n"
        "| c | c) Phát biểu 3 | Đ | |\n"
        "| d | d) Phát biểu 4 | | S |"
    )
    assert parsed is not None
    assert parsed[0]["c"] == "Phát biểu 3" and parsed[0]["d"] == "Phát biểu 4"


def test_docx_superscript_and_subscript_runs_preserve_exponents():
    import io
    import zipfile

    from app.modules.parsers.internal.document_converter import extract_docx_plain_text

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p>"
        "<w:r><w:t>Mật độ electron 8,50×10</w:t></w:r>"
        '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>28</w:t></w:r>'
        "<w:r><w:t> m</w:t></w:r>"
        '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>-3</w:t></w:r>'
        "<w:r><w:t>, gia tốc 9,8 m/s</w:t></w:r>"
        '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>2</w:t></w:r>'
        "<w:r><w:t>, N</w:t></w:r>"
        '<w:r><w:rPr><w:vertAlign w:val="subscript"/></w:rPr><w:t>A</w:t></w:r>'
        "</w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    plain = extract_docx_plain_text(buf.getvalue())
    assert "10^{28}" in plain
    assert "m^{-3}" in plain
    assert "m/s^{2}" in plain
    assert "N_{A}" in plain


def test_subtopic_dang_resets_when_entering_mixed_mcq_section():
    from app.modules.parsers.internal.service import _build_artifact_from_plain_text

    plain = (
        "B. PHÂN DẠNG\n"
        "Dạng 6: Đồ thị của hàm số lượng giác\n"
        "Câu 1. Từ đồ thị hàm số $y = \\tan x$, tìm $x$ sao cho $\\tan x = 0$.\n"
        "C. BÀI TẬP TRẮC NGHIỆM\n"
        "Câu 2. Giá trị lớn nhất của hàm số $y = 2\\sin x + 1$ là:\n"
        "A. 3\nB. 2\nC. 1\nD. 0\n"
    )
    art = _build_artifact_from_plain_text(plain)
    qs = [q for sec in art.sections for q in sec.questions]
    assert len(qs) == 2
    assert qs[0].subtopic_title is not None and "Dạng 6" in qs[0].subtopic_title
    assert qs[1].subtopic_title is None

