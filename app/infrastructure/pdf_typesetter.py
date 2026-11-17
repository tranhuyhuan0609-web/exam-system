"""Typeset papers as clean A4 PDFs, rebrand an uploaded PDF, and cut a 2-page preview (ADR-010 PDF engine).

Ported from the V1 `app/application/exam_pdf.py` and `app/application/pdf_preview.py` with no ORM: callers hand in
plain `PrintedPart` / `PrintedQuestion` values (what to print, already answer-free unless `solutions` is asked for)
and get bytes back.

* `exam_html` + `chromium_pdf` (or `render_exam_pdf`): HTML from `templates/exam_pdf.html`, formulas by KaTeX as in
  the exam room, printed to A4 by headless Chromium (Playwright). Figures are data URIs: the page needs nothing but
  the KaTeX CDN.
* `rebrand_pdf_preserve_exam_title`: removes the old watermark ("PRO: admin@...") and the old teacher footer (name,
  phone) by redaction, keeps an exam header ("KỲ THI ...") and stamps the platform's logo and footer.
* `slice_pdf_preview`: the first `max_pages` pages with a "preview" banner, for a FREE account.
"""

from __future__ import annotations

import asyncio
import io
import logging
import sys
import zipfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.infrastructure.pdf_engine import (
    ImageStamp,
    LineStamp,
    PDFEngineAdapter,
    Rect,
    Stamp,
    TextStamp,
    extend_page_top,
    redact_pdf,
    slice_pdf,
    stamp_pages,
)

log = logging.getLogger(__name__)

PREVIEW_MAX_PAGES = 2
DEFAULT_BRAND_FOOTER = "H2Edu · Hệ thống luyện thi & ngân hàng đề"
PART_TITLES = {
    "SINGLE_CHOICE": "Câu trắc nghiệm nhiều phương án lựa chọn",
    "CLUSTER_TRUE_FALSE": "Câu trắc nghiệm đúng sai",
    "SHORT_NUMERIC": "Câu trắc nghiệm trả lời ngắn",
    "ESSAY": "Tự luận",
}
SECTION_ORDER = {"SINGLE_CHOICE": 0, "MULTIPLE_SELECT": 1, "CLUSTER_TRUE_FALSE": 2, "SHORT_NUMERIC": 3, "ESSAY": 4}
ROMAN = ("I", "II", "III", "IV", "V", "VI")
Renderer = Callable[[str, str], Awaitable[bytes]]  # (html, footer text) -> PDF bytes

_TEMPLATES = Environment(
    loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
    autoescape=select_autoescape(["html"]),
    trim_blocks=False,
)


class PdfTypesetError(RuntimeError):
    """Chromium could not print the paper."""


@dataclass(frozen=True, slots=True)
class PrintedQuestion:
    number: int
    kind: str  # SINGLE_CHOICE | CLUSTER_TRUE_FALSE | SHORT_NUMERIC | ESSAY | MULTIPLE_SELECT
    content: str
    choices: Sequence[str] = ()
    figures: Sequence[str] = ()  # data: URIs
    answer: str = ""  # printed only with solutions
    truths: Sequence[bool] = ()  # CLUSTER_TRUE_FALSE, printed only with solutions
    explanation: str = ""  # printed only with solutions

    @property
    def columns(self) -> int:
        """Options per row: short options sit side by side as in printed papers."""
        longest = max((len(c) for c in self.choices), default=0)
        return 4 if longest <= 22 else 2 if longest <= 48 else 1


@dataclass(frozen=True, slots=True)
class PrintedPart:
    title: str
    questions: Sequence[PrintedQuestion] = field(default_factory=tuple)


def part_title(kind: str, index: int, part_count: int) -> str:
    title = PART_TITLES.get(kind, "Câu hỏi")
    return f"PHẦN {ROMAN[index]}. {title}" if part_count > 1 and index < len(ROMAN) else title


def exam_html(
    *, title: str, subtitle: str, minutes: int, source: str, parts: Sequence[PrintedPart], solutions: bool
) -> str:
    return _TEMPLATES.get_template("exam_pdf.html").render(
        title=title, subtitle=subtitle, minutes=minutes, source=source, parts=list(parts), solutions=solutions
    )


async def chromium_pdf(html: str, footer: str) -> bytes:
    """Print HTML to A4 with headless Chromium, once KaTeX has typeset the formulas. Playwright starts Chromium as a
    subprocess, which a selector event loop (Windows) cannot do: there the printing runs in a thread with a
    loop of its own."""
    if sys.platform == "win32" and not isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):

        def in_thread() -> bytes:
            loop = asyncio.ProactorEventLoop()
            try:
                return loop.run_until_complete(_chromium_pdf(html, footer))
            finally:
                loop.close()

        return await asyncio.to_thread(in_thread)
    return await _chromium_pdf(html, footer)


async def _chromium_pdf(html: str, footer: str) -> bytes:
    try:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - playwright is a runtime dependency
        raise PdfTypesetError("playwright is not installed") from exc

    footer_html = (
        '<div style="width:100%;font-size:8px;color:#555;text-align:center;font-family:serif">'
        f'Trang <span class="pageNumber"></span>/<span class="totalPages"></span> · {_escape(footer)}</div>'
    )
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content(html, wait_until="networkidle", timeout=60_000)
                try:
                    await page.wait_for_function("window.mathDone === true", timeout=20_000)
                except PlaywrightError:
                    log.warning("KaTeX did not load; formulas are printed as typed")
                return await page.pdf(
                    format="A4",
                    margin={"top": "14mm", "bottom": "16mm", "left": "15mm", "right": "15mm"},
                    print_background=True,
                    display_header_footer=True,
                    header_template="<div></div>",
                    footer_template=footer_html,
                )
            finally:
                await browser.close()
    except PlaywrightError as exc:
        raise PdfTypesetError(f"Chromium could not print the PDF: {exc}") from exc


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def render_exam_pdf(
    *,
    title: str,
    subtitle: str,
    minutes: int,
    parts: Sequence[PrintedPart],
    solutions: bool,
    source: str = "",
    footer: str = DEFAULT_BRAND_FOOTER,
    renderer: Renderer | None = None,
) -> bytes:
    """The paper (or its marking scheme) as PDF bytes; `renderer` replaces Chromium in tests."""
    html = exam_html(title=title, subtitle=subtitle, minutes=minutes, source=source, parts=parts, solutions=solutions)
    return await (renderer or chromium_pdf)(html, footer)


# --- rebranding an uploaded PDF --------------------------------------------------------------------------------------


def rebrand_pdf_preserve_exam_title(
    data: bytes, *, logo_path: str | Path | None = None, brand_footer: str = DEFAULT_BRAND_FOOTER
) -> bytes:
    """Remove the old watermark and teacher footer, keep an exam header, stamp the platform's logo and footer.

    * the line "PRO: admin@..." at the top of every page and a footer with a teacher's name / phone at the bottom are
      taken out of the content stream (`redact_pdf`), not only covered;
    * page 1 with an exam header ("KỲ THI ..."): only its left block (old logo, old school) goes, the exam name stays;
    * page 1 that starts with "Câu 1" at the very top (a worksheet): the page grows 70pt at the top for a banner.
    """
    with PDFEngineAdapter.open(data) as src:
        page_count = src.page_count
        ky_thi_rects = src.find_text(0, "KỲ THI")
        cau1_rects = src.find_text(0, "Câu 1") + src.find_text(0, "Câu I") + src.find_text(0, "Chương ")
        has_header = bool(ky_thi_rects) or bool(cau1_rects and cau1_rects[0].y0 > 110)
        regions: dict[int, list[Rect]] = {}
        for idx in range(page_count):
            w, h = src.page_size(idx)
            areas = regions.setdefault(idx, [])
            areas += [Rect(0, 0, w, r.y1 + 3) for r in src.find_text(idx, "PRO:")]
            for keyword in ("GV.", "SĐT:", "Zalo:"):
                areas += [Rect(0, r.y0 - 4, w, h) for r in src.find_text(idx, keyword) if r.y0 > h - 65]
            if idx == 0 and has_header and ky_thi_rects:
                chinh_thuc = src.find_text(idx, "CHÍNH THỨC")
                bottom_limit = chinh_thuc[0].y0 - 4 if chinh_thuc else 130
                areas.append(Rect(0, 0, ky_thi_rects[0].x0 - 8, bottom_limit))

    pdf = redact_pdf(data, lambda idx, _w, _h: regions.get(idx, []))
    if not has_header:
        pdf = extend_page_top(pdf, 0, 70)
    logo = Path(logo_path) if logo_path and Path(str(logo_path)).exists() else None
    right_limit = ky_thi_rects[0].x0 - 8 if ky_thi_rects else 220

    def brand(idx: int, w: float, h: float) -> list[Stamp]:
        stamps: list[Stamp] = []
        if idx == 0 and has_header:
            cx = (30 + right_limit) / 2
            if logo:
                stamps.append(ImageStamp(logo, Rect(cx - 30, 35, cx + 30, 95)))
        elif idx == 0:
            if logo:
                stamps.append(ImageStamp(logo, Rect(40, 12, 90, 62)))
            stamps.append(TextStamp.at(105, 42, brand_footer.upper(), 10, max_width=w - 145))
            stamps.append(LineStamp(40, 68, w - 40, 68, (0.2, 0.3, 0.6), 1.0))
        stamps.append(TextStamp.at(40, h - 14, f"{brand_footer} • Trang {idx + 1}/{page_count}", 8, (0.45, 0.45, 0.45)))
        return stamps

    return stamp_pages(pdf, brand)


# --- the 2-page preview of a paid document ---------------------------------------------------------------------------


def slice_pdf_preview(pdf_bytes: bytes, max_pages: int = PREVIEW_MAX_PAGES) -> tuple[bytes, int]:
    """`(preview_pdf, total_page_count)`: at most the first `max_pages` pages, each with a preview banner."""
    with PDFEngineAdapter.open(pdf_bytes) as src:
        total_pages = src.page_count
    take = min(max(1, max_pages), total_pages)
    preview = slice_pdf(pdf_bytes, 0, take - 1)

    def banner(index: int, width: float, height: float) -> list[Stamp]:
        text = f"BẢN XEM THỬ ({index + 1}/{take} - Tổng {total_pages} trang) · Nâng cấp tài khoản để xem trọn bộ"
        footer = Rect(16, height - 22, width - 16, height - 4)
        return [TextStamp(text, footer, 8.5, (0.45, 0.18, 0.05), "center", background=(0.95, 0.96, 0.98))]

    return stamp_pages(preview, banner), total_pages


def count_pdf_pages(pdf_bytes: bytes) -> int:
    try:
        with PDFEngineAdapter.open(pdf_bytes) as src:
            return src.page_count
    except Exception:
        return 0


def docx_has_mathtype_or_shapes(docx_bytes: bytes) -> bool:
    """A Word file with MathType (OLE) formulas or drawn shapes, which a text reader cannot keep."""
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    except Exception:
        return False
    return any(t in xml for t in ("<w:object", "oleObject", "<v:shape", "<wps:wsp"))
