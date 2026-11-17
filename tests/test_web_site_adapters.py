"""The V1 crawler's pure parts, ported to A05 `parsers` (Pha 3): MathML -> LaTeX, HTML content, plain-text math, the
four site adapters (vietjack, loigiaihay, hoc247, tuyensinh247) and the table-of-contents links of a listing page.

The fixtures and assertions are the V1 tests' own (`test_pipeline.py`, `test_pipeline_toc.py`, `test_pipeline_sources.py`,
`test_parser_english.py`, `test_vietjack_english.py`, `test_plain_math.py`), with the imports moved; the Scrapy spider
tests are rewritten on `discover_links`. HTML fixtures are hand-written in the shape of the source sites.
"""

import pytest

from app.modules.parsers.public import (
    SiteConfig,
    TocRules,
    all_site_parsers,
    discover_links,
    has_plain_math,
    mathml_to_latex,
    normalize_plain_math,
    site_configs,
    to_content,
)

parse = all_site_parsers()["vietjack_quiz"]


def all_parsers():
    return all_site_parsers()


LGH_PAGE = """<html><head><title>Trắc nghiệm vật lí 11 bài 1 kết nối tri thức có đáp án</title></head><body>
<div id="sub-question-1"><p>Đề bài</p></div>
<div id="sub-question-2"><p id="question-title-idx-2"><strong>Lời giải và đáp án</strong></p>
 <div class="question c1"><div class="question-content"><div class="question-content-inner">
   <strong class="question-index-number"><a href="/bai-tap-900001.html">Câu 1</a> : </strong>
   <p>Chu kì của con lắc phụ thuộc vào</p></div></div>
  <ul class="dapan rows-4">
   <li><span class="span-answer">A.</span><div> khối lượng.</div></li>
   <li><span class="span-answer">B.</span><div> chiều dài dây.</div></li>
   <li><span class="span-answer">C.</span><div> biên độ.</div></li>
   <li><span class="span-answer">D.</span><div> pha ban đầu.</div></li></ul>
  <div class="loigiai"><p><b>Đáp án : B</b></p>
   <div class="solution-suggesstion"><div class="solution-suggesstion-title">Phương pháp giải : </div>
     <div><p>Dùng công thức chu kì.</p></div></div>
   <div class="solution-detail"><div class="solution-detail-title">Lời giải chi tiết : </div>
     <div><p>Chu kì chỉ phụ thuộc chiều dài và gia tốc trọng trường.</p></div></div></div></div>
 <div class="question c2"><div class="question-content"><div class="question-content-inner">
   <strong class="question-index-number"><a href="/bai-tap-900002.html">Câu 2</a> : </strong>
   <p>Một vật dao động với biên độ 4 cm. Quãng đường trong một chu kì là</p></div></div>
  <ul class="dapan rows-4">
   <li><span class="span-answer">A.</span><div>4 cm</div></li><li><span class="span-answer">B.</span><div>8 cm</div></li>
   <li><span class="span-answer">C.</span><div>12 cm</div></li><li><span class="span-answer">D.</span><div>16 cm</div></li></ul>
  <div class="loigiai"><p><b>Đáp án : D</b></p>
   <div class="solution-detail"><div class="solution-detail-title">Lời giải chi tiết : </div><div><p>Đáp án: D</p></div></div>
  </div></div>
</div></body></html>"""


VJ_PAGE = """<html><head><title>Trắc nghiệm Vật Lí 11 Kết nối tri thức Bài 1 (có đáp án): Dao động</title></head>
<body><div class="middle-col"><div class="content">
<p><strong>Phần I. Trắc nghiệm nhiều lựa chọn</strong></p>
<p><strong>Câu 1: </strong>Pha của dao động <math><mfrac><mi>π</mi><mn>2</mn></mfrac></math> rad nghĩa là</p>
<div class="ads_ads ads_1"><script>ads()</script></div>
<p>A. vật ở biên.</p><p>B. vật ở vị trí cân bằng.</p><p>C. vật dừng lại.</p><p>D. vật đổi chiều.</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<p><strong>Đáp án đúng là B.</strong></p><p>Khi pha bằng π/2 thì li độ bằng 0.</p></div></section>
<p><strong>Câu 2:</strong> Đơn vị của tần số góc là</p>
<p>A. rad/s           B. Hz       C. s         D. m</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<p><strong>Đáp án đúng là A.</strong></p></div></section>
<p><strong>Phần II. Câu trắc nghiệm đúng sai</strong></p>
<p><strong>Câu hỏi:</strong> Một vật dao động theo phương trình x = 5cos(2πt) cm.</p>
<table><tr><td></td><td>Phát biểu</td><td>Đúng</td><td>Sai</td></tr>
<tr><td>a</td><td>Biên độ là 5 cm</td><td></td><td></td></tr><tr><td>b</td><td>Chu kì là 2 s</td><td></td><td></td></tr>
<tr><td>c</td><td>Tần số là 1 Hz</td><td></td><td></td></tr><tr><td>d</td><td>Pha ban đầu là π</td><td></td><td></td></tr></table>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<table><tr><td></td><td>Phát biểu</td><td>Đúng</td><td>Sai</td></tr>
<tr><td>a</td><td>Biên độ là 5 cm</td><td>Đ</td><td></td></tr><tr><td>b</td><td>Chu kì là 2 s</td><td></td><td>S</td></tr>
<tr><td>c</td><td>Tần số là 1 Hz</td><td>Đ</td><td></td></tr><tr><td>d</td><td>Pha ban đầu là π</td><td></td><td>S</td></tr></table>
<p>T = 2π/ω = 1 s.</p></div></section>
<p><strong>Phần III. Câu trắc nghiệm trả lời ngắn</strong></p>
<p><strong>Câu 1:</strong> Tính chu kì (s) của vật có ω = 4π rad/s.</p>
<p><img src="images/hinh-1.png" alt="hình"></p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<p>T = 2π/ω</p><p><strong>Đáp án: 0,5</strong></p></div></section>
</div></div></body></html>"""


LGH_URL = "https://loigiaihay.com/trac-nghiem-vat-li-11-bai-1-ket-noi-tri-thuc-co-dap-an-a1.html"


VJ_URL = "https://vietjack.com/vat-li-11-kn/trac-nghiem-bai-1-dao-dong.jsp"


VJ_LISTING = """<html><body>
<div class="left-menu"><a href="/toan-11-kn/trac-nghiem-bai-1-gia-tri.jsp">Bài 1 (menu)</a></div>
<div class="middle-col"><h2>1000 Bài tập trắc nghiệm Toán 11 Kết nối tri thức (có đáp án)</h2>
<h3><a href="/toan-11-kn/trac-nghiem-chuong-1-ham-so.jsp">Trắc nghiệm Chương 1: Hàm số lượng giác</a></h3>
<p><a href="/toan-11-kn/trac-nghiem-bai-1-gia-tri.jsp">Trắc nghiệm Bài 1: Giá trị lượng giác của góc lượng giác</a></p>
<p><a href="/toan-11-kn/trac-nghiem-bai-2-cong-thuc.jsp">Trắc nghiệm Bài 2: Công thức lượng giác</a></p>
<p><a href="/toan-11-kn/trac-nghiem-bai-tap-cuoi-chuong-1.jsp">Bài tập trắc nghiệm tổng hợp Toán 11 Chương 1</a></p>
<h3><a href="/toan-11-kn/trac-nghiem-chuong-2-day-so.jsp">Trắc nghiệm Chương 2: Dãy số</a></h3>
<p><a href="/toan-11-kn/trac-nghiem-bai-5-day-so.jsp">Trắc nghiệm Bài 5: Dãy số</a></p>
<p><a href="/toan-10-kn/trac-nghiem-bai-1-menh-de.jsp">Trắc nghiệm Bài 1: Mệnh đề (sách khác)</a></p>
</div></body></html>"""


LGH_CHAPTER = """<html><body>
<div class="n-left-menu"><a href="/trac-nghiem-vat-li-10-bai-1-chu-de-5-canh-dieu-co-dap-an-a9.html">Bài 1. Chuyển động tròn</a></div>
<div class="left left-3col"><h1>Bài tập trắc nghiệm Chủ đề 1. Mô tả chuyển động</h1>
<div class="n-form-exercise"><a href="/trac-nghiem-vat-li-10-bai-1-canh-dieu-co-dap-an-a1.html">Bài 1. Tốc độ, độ dịch chuyển và vận tốc Luyện tập và củng cố kiến thức Bài 1</a></div>
<div class="n-form-exercise"><a href="/trac-nghiem-vat-li-10-bai-2-canh-dieu-co-dap-an-a2.html">Bài 2. Đồ thị độ dịch chuyển - thời gian Luyện tập và củng cố</a></div>
</div></body></html>"""


VJ_TOAN = """<html><body><div class="middle-col"><div class="content">
<p><strong>PHẦN I. TRẮC NGHIỆM NHIỀU LỰA CHỌN</strong></p>
<p><strong>Câu 1. </strong>Chu kì của hàm số y = cos3x là</p>
<p><strong>A. </strong>2π/3.</p><p><strong>B. </strong>π.</p><p><strong>C. </strong>3π.</p><p><strong>D. </strong>2π.</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content"><p><strong>Đáp án đúng là: A</strong></p></div></section>
<p><strong>PHẦN II. TRẮC NGHIỆM ĐÚNG – SAI</strong></p>
<p><strong>Câu hỏi. </strong>Cho hàm số f(x) = tan 2x - 1.</p>
<p><strong>a)</strong> f(π/8) = 0.</p><p><strong>b)</strong> f là hàm số chẵn.</p>
<p><strong>c)</strong> f xác định trên ℝ.</p><p><strong>d)</strong> f tuần hoàn.</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<p>Ta có f(-x) = -tan 2x - 1.</p>
<p><em><strong>Đáp án:</strong></em> <strong>a)</strong> <strong>Đúng</strong>, <strong>b) Sai</strong>, <strong>c) Sai</strong>, <strong>d) Đúng</strong>.</p>
</div></section>
<p><strong>PHẦN III. TRẢ LỜI NGẮN</strong></p>
<p><strong>Câu 1. </strong>Mẫu số liệu có bao nhiêu nhóm?</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content"><p>Đếm các nhóm.</p><p>Trả lời: 5.</p></div></section>
</div></div></body></html>"""


HOC_QUESTION = r"""<html><body><div id="cauhoi"><ul class="dsch"><li class="lch">
<strong>Câu hỏi:</strong> <!--<p>old</p>--> <p>Góc có số đo \(150^\circ \) đổi sang radian là?</p>
<ul class="339 dstl" id="dstl900"><li><input type="radio"><span class="cautl">A.</span> <span>\(\frac{5\pi }{6}\)</span></li>
<li><input type="radio"><span class="cautl">B.</span> <span>\(\frac{2\pi }{3}\)</span></li>
<li><input type="radio"><span class="cautl">C.</span> <span>\(\frac{3\pi }{4}\)</span></li>
<li><input type="radio"><span class="cautl">D.</span> <span>\(\frac{\pi }{2}\)</span></li></ul>
<div class="_traloi displaynone" id="answer_900"><p><b>Lời giải tham khảo:</b></p>
<p><strong>Đáp án đúng: A</strong></p><div class="loigiai"><p>Ta có \(150^\circ = \frac{5\pi}{6}\).</p><p><strong>Đáp án </strong><strong>A</strong></p></div></div>
</li></ul>
<ul class="dsch"><li class="lch"><p>Câu liên quan khác</p><ul class="dstl" id="dstl901"><li><span>X</span></li></ul></li></ul>
</div></body></html>"""


TS_QUESTION = """<html><body><div class="extra-question-item">
<div class="extra-question-title"><div class="extra-question-number">Câu hỏi số 555:</div>
<span class="level-2 level-question">Thông hiểu</span></div>
<div class="extra-question-body"><div class="question-desc"><p>Năng lượng của phản ứng
<img src="http://img.example/555_1.gif" alt="_{1}^{2}\\textrm{D} + _{1}^{2}\\textrm{D}\\rightarrow _{2}^{3}\\textrm{He} + n"> là</p></div>
<div class="mab5 right-anwser"><label class="checkcontainer"><strong> A.</strong> 3,26MeV <input type="radio"><span class="radiobtn"></span></label></div>
<div class="mab5"><label class="checkcontainer"><strong> B.</strong> 0,25MeV <input type="radio"></label></div>
<div class="mab5"><label class="checkcontainer"><strong> C.</strong> 0,32MeV <input type="radio"></label></div>
<div class="mab5"><label class="checkcontainer"><strong> D.</strong> 1,55MeV <input type="radio"></label></div>
<div class="answer-result"><p><span>Đáp án đúng là: A</span></p></div></div>
<div class="extra-question-guide" id="qg_555">
<div class="extra-question-answer-vip-main"><div class="extra-title-info-box"><span>Phương pháp giải</span></div>
<div class="extra-answer-vip-detail"><p>Dùng năng lượng liên kết.</p></div></div>
<div class="extra-question-answer-vip-main"><div class="extra-title-info-box"><span>Giải chi tiết</span></div>
<div class="extra-answer-vip-detail"><p>W<sub>tỏa</sub> = 7,62 – 2.2,18 = 3,26 MeV</p></div></div></div>
</div></body></html>"""


TS_TOPIC = """<html><body><h1>Luyện chuyên đề Vật lý hạt nhân</h1>
<div><input onclick="checkOption(555,1);"><input onclick="checkOption(555,1);"><input onclick="checkOption(556,1);"></div>
<a href="/luyen-chuyen-de-vat-ly-hat-nhan-tq6-page2.html?tab_id=0&q_level=0">2</a>
<a href="/luyen-chuyen-de-song-anh-sang-tq1-page2.html">khác</a></body></html>"""


# --- pure conversion and the site adapters ---------------------------------------------------


def test_mathml_to_latex():
    assert mathml_to_latex("<math><mfrac><mi>π</mi><mn>2</mn></mfrac></math>") == r"\dfrac{\pi }{2}"
    assert mathml_to_latex("<math><msub><mi>v</mi><mi>max</mi></msub><mo>=</mo><mi>ω</mi><mi>A</mi></math>") == (
        r"v_{\max}=\omega A"
    )
    assert mathml_to_latex("<math><msqrt><mn>2</mn></msqrt><mo>≤</mo><mn>0,5</mn></math>") == r"\sqrt{2}\le 0{,}5"
    assert mathml_to_latex("<math><mover><mi>F</mi><mo>→</mo></mover></math>") == r"\vec{F}"
    assert mathml_to_latex("<math><msup><mi>s</mi><mn>2</mn></msup><mtext>cm</mtext></math>") == r"s^2\text{cm}"


def test_html_to_content_handles_scripts_images_and_ads():
    content = to_content(
        '<p>a<sup>2</sup> + b<sub>1</sub> <math><mi>π</mi></math></p><div class="ads_x">QC</div>'
        '<p><img src="/x.png"></p><script>bad()</script>',
        "https://site.test/page.html",
    )
    assert content.text == "a$^{2}$ + b$_{1}$ $\\pi$\n[[img:0]]"
    assert content.images[0].src == "https://site.test/x.png"
    assert has_plain_math("x = 4cos(3πt)") and not has_plain_math("Tính $x = 4\\cos(3\\pi t)$ theo cm")


def test_loigiaihay_parser():
    page = all_parsers()["loigiaihay_quiz"](LGH_PAGE, LGH_URL)
    assert [q.external_id for q in page.questions] == ["900001", "900002"]
    q1, q2 = page.questions
    assert q1.content == "Chu kì của con lắc phụ thuộc vào"
    assert [c["content"] for c in q1.choices] == ["khối lượng.", "chiều dài dây.", "biên độ.", "pha ban đầu."]
    assert [c["is_correct"] for c in q1.choices] == [False, True, False, False]
    assert q1.explanation == (
        "Phương pháp giải: Dùng công thức chu kì.\nLời giải chi tiết: Chu kì chỉ phụ thuộc chiều dài và gia tốc trọng trường."
    )
    assert q2.choices[3]["is_correct"] and q2.explanation == "" and not q2.issues  # "Đáp án: D" alone is dropped


def test_vietjack_parser_reads_all_three_parts():
    page = all_parsers()["vietjack_quiz"](VJ_PAGE, VJ_URL)
    mc1, mc2, tf, sa = page.questions
    assert (mc1.question_type, mc1.content) == ("MULTIPLE_CHOICE", r"Pha của dao động $\dfrac{\pi }{2}$ rad nghĩa là")
    assert [c["is_correct"] for c in mc1.choices] == [False, True, False, False]
    assert mc1.explanation == "Khi pha bằng π/2 thì li độ bằng 0."
    assert [c["content"] for c in mc2.choices] == ["rad/s", "Hz", "s", "m"] and mc2.choices[0]["is_correct"]
    assert tf.question_type == "TRUE_FALSE" and [c["is_correct"] for c in tf.choices] == [True, False, True, False]
    assert [c["content"] for c in tf.choices][1] == "Chu kì là 2 s" and tf.explanation == "T = 2π/ω = 1 s."
    assert (sa.question_type, sa.accepted_answers, sa.explanation) == ("SHORT_ANSWER", ["0,5"], "T = 2π/ω")
    assert sa.images == ["https://vietjack.com/vat-li-11-kn/images/hinh-1.png"] and "[[img:0]]" in sa.content
    assert len({q.external_id for q in page.questions}) == 4 and not any(q.issues for q in page.questions)


def test_hoc247_question_page():
    page = all_parsers()["hoc247_question"](HOC_QUESTION, "https://hoc247.net/cau-hoi-goc-co-so-do-qid900.html")
    (q,) = page.questions
    assert (q.external_id, q.content) == ("900", r"Góc có số đo \(150^\circ \) đổi sang radian là?")
    assert [c["content"] for c in q.choices][0] == r"\(\frac{5\pi }{6}\)" and q.choices[0]["is_correct"]
    assert q.explanation == r"Ta có \(150^\circ = \frac{5\pi}{6}\)." and not q.issues


def test_tuyensinh247_question_page_with_level_and_latex_alt():
    page = all_parsers()["tuyensinh247_question"](TS_QUESTION, "https://tuyensinh247.com/bai-tap-555.html")
    (q,) = page.questions
    assert (
        q.content
        == r"Năng lượng của phản ứng $_{1}^{2}\textrm{D} + _{1}^{2}\textrm{D}\rightarrow _{2}^{3}\textrm{He} + n$ là"
    )
    assert [c["content"] for c in q.choices] == ["3,26MeV", "0,25MeV", "0,32MeV", "1,55MeV"] and q.choices[0][
        "is_correct"
    ]
    assert q.difficulty == "UNDERSTANDING" and q.images == []  # the formula image became LaTeX: no download, no AI
    assert (
        q.explanation
        == "Phương pháp giải: Dùng năng lượng liên kết.\nGiải chi tiết: W$_{\\text{tỏa}}$ = 7,62 – 2.2,18 = 3,26 MeV"
    )


def test_vietjack_toan_layout_with_inline_true_false():
    page = all_parsers()["vietjack_quiz"](VJ_TOAN, "https://vietjack.com/toan-11-kn/trac-nghiem-bai-3-ham-so.jsp")
    mc, tf, sa = page.questions
    assert mc.question_type == "MULTIPLE_CHOICE" and mc.choices[0]["is_correct"] and not mc.issues
    assert tf.question_type == "TRUE_FALSE" and not tf.issues
    assert [c["content"] for c in tf.choices] == [
        "f(π/8) = 0.",
        "f là hàm số chẵn.",
        "f xác định trên ℝ.",
        "f tuần hoàn.",
    ]
    assert [c["is_correct"] for c in tf.choices] == [True, False, False, True]
    assert tf.explanation == "Ta có f(-x) = -tan 2x - 1."
    assert (sa.question_type, sa.accepted_answers, sa.explanation) == ("SHORT_ANSWER", ["5"], "Đếm các nhóm.")


# --- English quizzes (vietjack_english) -------------------------------------------------------

ENG_PAGE = """<html><body><div class="middle-col">
<p>HOT Phòng luyện đề thi tất cả các môn lớp 1-12</p>
<h3 class="sub-title">Choose the letter A, B, C or D the word that has the underlined part different from others.</h3>
<p><b>Question 1:</b> </p>
<p><b>A.</b> ph<u>o</u>ne</p><p><b>B.</b> ph<u>o</u>to</p>
<p><b>C.</b> badmint<u>o</u>n</p><p><b>D.</b> <ins>o</ins>pen</p>
<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">
<p><b>Chọn đáp án: </b> C</p><p><b>Giải thích:</b> C phát âm là /ə/.</p></div></section>
<ins class="982a9496" data-key="ad"></ins>
<p>Questions 2-3. Read the following passage and mark the letter A, B, C, or D.</p>
<p>The family in Britain is changing. Discipline also (3) ____ from family to family.</p>
<p>Question 2. What is the passage about?</p>
<p>A. Families</p><p>B. Schools</p><p>C. Sports</p><p>D. Music</p>
<section class="toggle"><div class="toggle-content"><p>Đáp án đúng là: A</p><p>Nói về gia đình.</p>
</div></section>
<p>Quảng cáo</p>
<p>Question 3.</p>
<p>A. changes</p><p>B. alters</p><p>C. varies</p><p>D. adjusts</p>
<section class="toggle"><div class="toggle-content"><p>Đáp án đúng là: C</p>
<p>Questions 4-5. Read the following passage and mark the letter A, B, C, or D to fill each blank.</p>
<p>Each family forms its own values. Discipline also (4) ____ between families.</p>
</div></section>
<p>Quảng cáo</p>
<p>Question 4.</p>
<p>A. changes</p><p>B. alters</p><p>C. varies</p><p>D. adjusts</p>
<section class="toggle"><div class="toggle-content"><p>Đáp án đúng là: C</p></div></section>
</div></body></html>"""


def test_english_english_groups_keep_their_instruction_passage_and_underlining():
    questions = parse(ENG_PAGE, "https://vietjack.com/trac-nghiem-tieng-anh-6-moi/unit-1-reading.jsp").questions
    assert [q.issues for q in questions] == [[], [], [], []]
    first, reading, same_passage, cloze = questions
    # The instruction is the question; underlined letters stay (<u> and a bare <ins>, not an ad slot)
    assert first.content.startswith("Choose the letter") and "HOT" not in first.content
    assert [c["content"] for c in first.choices][3] == r"$\underline{\text{o}}$pen"
    assert [c["is_correct"] for c in first.choices] == [False, False, True, False]  # "Chọn đáp án: C"
    assert reading.content.startswith("Questions 2-3. Read") and reading.content.endswith("What is the passage about?")
    assert "Questions 4-5" not in same_passage.explanation  # the next passage was nested in this answer: cut out
    # "Quảng cáo" between two questions is not a new passage: question 3 keeps the passage of 2-3
    assert "(3) ____" in same_passage.content and same_passage.content.endswith("chỗ trống (3).")
    assert cloze.content.startswith("Questions 4-5.") and cloze.content.endswith("chỗ trống (4).")
    assert "Quảng cáo" not in cloze.content


VJE_URL = "https://vietjack.com/trac-nghiem-tieng-anh-8-moi/unit-3-vocabulary-and-grammar.jsp"


def _answer(*paragraphs: str) -> str:
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    return f'<section class="toggle"><label>Hiển thị đáp án</label><div class="toggle-content">{body}</div></section>'


VJE_PAGE = (
    "<html><body><div class='content'>"
    "<p><strong>Câu 1. Use the correct form of the words.</strong></p>"
    "<p>When you grow up, you will have more independence and more "
    '<input size="14" type="text" /> as well. (responsible)</p>'
    + _answer(
        "<strong>When you grow up, you will have more independence and more ________ as well. (responsible)</strong>",
        "<strong>Giải thích:</strong> independence là danh từ",
        "<strong>Đáp án:</strong> When you grow up, you will have more independence and more "
        "<strong><ins>responsibility</ins></strong> as well.",
    )
    + "<p><strong>Câu 2. Use the correct form of the words.</strong></p>"
    '<p>She is no longer in her <input size="14" type="text" /> (adolescent).</p>'
    + _answer(
        "<strong>She is no longer in her..................... (adolescent).</strong>",
        "<strong>Đáp án: adolescence</strong>",
    )
    + "<p><strong>Câu 3. Chọn từ có phần gạch chân đọc khác các từ còn lại</strong></p>"
    "<p>a. r<ins>e</ins>member</p><p>b. b<ins>e</ins>come</p><p>c. d<ins>e</ins>sign</p><p>d. diff<ins>e</ins>rent</p>"
    + _answer("r<ins>e</ins>member /rɪˈmɛmbə/", "Đáp án D đọc là /ə/", "Đáp án cần chọn là: d")
    + "<p><strong>Câu 4. Choose the best answer:</strong></p>"
    "<p><strong>Question 4. </strong> She has been _______ because she has a big assignment to complete.</p>"
    "<p>A. frustration</p><p>B. frustrated</p><p>C. frustrating</p><p>D. frustratedly</p>"
    + _answer("=&gt; She has been <strong>frustrated</strong>.", "<strong>Đáp án: B</strong>")
    + "</div></body></html>"
)


def test_vj_english_english_gaps_options_and_answers_are_read_without_ai():
    questions = {q.external_id.rsplit("#", 1)[1]: q for q in parse(VJE_PAGE, VJE_URL).questions}
    assert sorted(questions) == ["mu1", "mu2", "mu3", "mu5"]  # one question; the id it had when read as two

    gap = questions["mu1"]
    assert gap.question_type == "SHORT_ANSWER" and gap.accepted_answers == ["responsibility"] and not gap.issues
    assert "more ________ as well" in gap.content  # students see where to write
    assert "________" not in gap.explanation and "independence là danh từ" in gap.explanation
    assert (
        questions["mu2"].accepted_answers == ["adolescence"] and "her ________ (adolescent)" in questions["mu2"].content
    )

    sounds = questions["mu3"]
    assert [c["content"] for c in sounds.choices] == [
        r"r$\underline{\text{e}}$member",
        r"b$\underline{\text{e}}$come",
        r"d$\underline{\text{e}}$sign",
        r"diff$\underline{\text{e}}$rent",
    ]
    assert [c["is_correct"] for c in sounds.choices] == [False, False, False, True] and not sounds.issues
    assert sounds.content == "Chọn từ có phần gạch chân đọc khác các từ còn lại"  # the options are not in the stem

    best = questions["mu5"]
    assert best.content == "Choose the best answer:\nShe has been _______ because she has a big assignment to complete."
    assert [c["is_correct"] for c in best.choices] == [False, True, False, False] and not best.issues


# --- plain-text formulas ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Một vật dao động theo phương trình x = 4cos(3πt + 0,5π) (cm).",
            r"Một vật dao động theo phương trình $x = 4\cos(3\pi t + 0{,}5\pi)$ (cm).",
        ),
        (
            "Lấy π$^{2}$ = 10. Gia tốc cực đại là 360 (cm/s$^{2}$)",
            r"Lấy $\pi^{2} = 10$. Gia tốc cực đại là 360 (cm/s$^{2}$)",
        ),
        ("T = 2π/ω = 1 s.", r"$T = 2\pi/\omega = 1$ s."),
        ("Cho hàm số f(x) = tan 2x - 1.", r"Cho hàm số $f(x) = \tan 2x - 1$."),
        ("Vật có khối lượng m = 100 g và A = 4 cm.", "Vật có khối lượng $m = 100$ g và $A = 4$ cm."),
        ("Chọn đáp án đúng về pha ban đầu φ.", r"Chọn đáp án đúng về pha ban đầu $\varphi$."),
        ("Khi x ≥ 0 thì √x xác định.", r"Khi $x \ge 0$ thì $\sqrt{x}$ xác định."),
        (
            r"Biết $\sin a = \frac{8}{17}$ và a, b là các góc nhọn.",
            r"Biết $\sin a = \frac{8}{17}$ và a, b là các góc nhọn.",
        ),
        ("Câu 1: Tìm phát biểu đúng.", "Câu 1: Tìm phát biểu đúng."),
        ("Độ lớn vận tốc cực đại là 12π m/s", r"Độ lớn vận tốc cực đại là $12\pi$ m/s"),
    ],
)
def test_normalize_plain_math(text, expected):
    out = normalize_plain_math(text)
    assert out == expected
    assert not has_plain_math(out)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"Cho P = sin($\alpha$).cos($\beta$) và Q = 1.", r"Cho $P = \sin( \alpha ).\cos( \beta )$ và $Q = 1$."),
        ("u$_{n}$ = 2 - 3n với n ≥ 1.", r"$u_{n} = 2 - 3n$ với $n \ge 1$."),
        ("Lấy g = 10 m/s$^{2}$.", "Lấy $g = 10$ m/s$^{2}$."),
        (r"Biết $\sin a = \frac{8}{17}$ và $\cos b = 0$.", r"Biết $\sin a = \frac{8}{17}$ và $\cos b = 0$."),
    ],
)
def test_plain_text_next_to_existing_formulas_becomes_one_formula(text, expected):
    out = normalize_plain_math(text)
    assert out == expected
    assert "$$" not in out


# --- the listing pages (was the Scrapy spider) ----------------------------------------------------------------------


def _site(site_id: str) -> SiteConfig:
    return site_configs()[site_id]


def test_the_repo_site_configs_are_usable_adapters():
    configs = site_configs()
    assert set(configs) >= {"vietjack", "vietjack_english", "loigiaihay", "hoc247", "tuyensinh247"}
    for c in configs.values():
        assert c.rate_limit.delay_sec >= 2 and c.respect_robots and c.parser in all_site_parsers()


def test_listing_follows_the_rules_on_the_sites_own_host():
    body = (
        '<a href="/trac-nghiem-vat-li-11-bai-1-x-a1.html">1</a>'
        '<a href="/khac.html">x</a><a href="https://evil.test/trac-nghiem-vat-li-11-bai-3-x-a3.html">3</a>'
        '<a href="/bai-tap-trac-nghiem-chuong-ii-song-e2.html">ch</a>'
    )
    site = SiteConfig.model_validate({**_site("loigiaihay").model_dump(), "auto_toc": False})
    links = discover_links(site, f"<html><body>{body}</body></html>", "https://loigiaihay.com/c1.html")
    assert [(link.url, link.kind) for link in links] == [
        ("https://loigiaihay.com/trac-nghiem-vat-li-11-bai-1-x-a1.html", "detail"),
        ("https://loigiaihay.com/bai-tap-trac-nghiem-chuong-ii-song-e2.html", "listing"),
    ]


def test_toc_rules():
    toc = TocRules()
    assert toc.chapter_of("Trắc nghiệm Chương 1: Hàm số lượng giác") == "Chương 1: Hàm số lượng giác"
    assert toc.chapter_of("Bài tập trắc nghiệm Chủ đề 1. Mô tả chuyển động") == "Chủ đề 1. Mô tả chuyển động"
    assert toc.lesson_of("Bài 2. Đồ thị độ dịch chuyển - thời gian Luyện tập và củng cố") == (
        "Bài 2. Đồ thị độ dịch chuyển - thời gian"
    )
    assert toc.lesson_of("Bài tập trắc nghiệm tổng hợp Toán 11 Chương 1") is None


def test_vietjack_listing_gives_chapter_and_lesson_context_within_the_book():
    site = SiteConfig.model_validate(
        {
            "site_id": "vietjack", "name": "v", "base_url": "https://vietjack.com", "parser": "vietjack_quiz",
            "auto_toc": True, "toc": {"scope": ["//div[contains(@class, 'middle-col')]"]},
            "seeds": [{"url": "https://vietjack.com/toan-11-kn/index.jsp"}],
            "follow": [{"pattern": r"^https://vietjack\.com/toan-1[012]-kn/trac-nghiem-(?!chuong)[a-z0-9-]+\.jsp$"}],
        }
    )  # fmt: skip
    context = {"prefix": "https://vietjack.com/toan-11-kn/"}
    links = discover_links(site, VJ_LISTING, "https://vietjack.com/toan-11-kn/trac-nghiem-toan-11.jsp", context)
    assert [(link.url.rsplit("/", 1)[1], link.chapter, link.lesson) for link in links] == [
        (
            "trac-nghiem-bai-1-gia-tri.jsp",
            "Chương 1: Hàm số lượng giác",
            "Bài 1: Giá trị lượng giác của góc lượng giác",
        ),
        ("trac-nghiem-bai-2-cong-thuc.jsp", "Chương 1: Hàm số lượng giác", "Bài 2: Công thức lượng giác"),
        ("trac-nghiem-bai-tap-cuoi-chuong-1.jsp", "Chương 1: Hàm số lượng giác", ""),  # end-of-chapter quiz
        ("trac-nghiem-bai-5-day-so.jsp", "Chương 2: Dãy số", "Bài 5: Dãy số"),
    ]  # the left menu and the other book's link are ignored


def test_loigiaihay_chapter_page_uses_h1_and_skips_sidebars():
    site = SiteConfig.model_validate(
        {
            "site_id": "loigiaihay", "name": "l", "base_url": "https://loigiaihay.com", "parser": "loigiaihay_quiz",
            "auto_toc": True, "toc": {"scope": ["//div[contains(@class, 'left-3col')]"]},
            "seeds": [{"url": "https://loigiaihay.com/c1.html"}],
            "follow": [{"pattern": r"^https://loigiaihay\.com/trac-nghiem-vat-li-10-bai-[a-z0-9-]+-a\d+\.html$"}],
        }
    )  # fmt: skip
    links = discover_links(site, LGH_CHAPTER, "https://loigiaihay.com/e1.html")
    assert [(link.chapter, link.lesson) for link in links] == [
        ("Chủ đề 1. Mô tả chuyển động", "Bài 1. Tốc độ, độ dịch chuyển và vận tốc"),
        ("Chủ đề 1. Mô tả chuyển động", "Bài 2. Đồ thị độ dịch chuyển - thời gian"),
    ]


def test_topic_page_yields_question_urls_from_ids_and_its_own_pages():
    site = SiteConfig.model_validate(
        {
            "site_id": "tuyensinh247", "name": "t", "base_url": "https://tuyensinh247.com",
            "parser": "tuyensinh247_question", "auto_toc": True, "seeds": [{"url": "https://tuyensinh247.com/x"}],
            "follow": [
                {"pattern": r"^https://tuyensinh247\.com/luyen-chuyen-de-[a-z0-9-]+-tq\d+-page\d+\.html$",
                 "kind": "listing", "strip_query": True},
                {"pattern": r"^https://tuyensinh247\.com/bai-tap-\d+\.html$", "extract": r"checkOption\((\d+),",
                 "url": "https://tuyensinh247.com/bai-tap-{id}.html"},
            ],
        }
    )  # fmt: skip
    context = {
        "seed_chapter": "Vật lý hạt nhân",
        "chapter": "Vật lý hạt nhân",
        "prefix": "https://tuyensinh247.com/luyen-chuyen-de-vat-ly-hat-nhan-tq6-",
    }
    links = discover_links(site, TS_TOPIC, "https://tuyensinh247.com/luyen-chuyen-de-vat-ly-hat-nhan-tq6.html", context)
    assert [link.url for link in links] == [
        "https://tuyensinh247.com/luyen-chuyen-de-vat-ly-hat-nhan-tq6-page2.html",  # filters stripped
        "https://tuyensinh247.com/bai-tap-555.html",
        "https://tuyensinh247.com/bai-tap-556.html",
    ]
    assert all(link.chapter == "Vật lý hạt nhân" for link in links)
