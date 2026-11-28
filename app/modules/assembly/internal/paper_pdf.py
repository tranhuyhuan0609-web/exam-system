"""Printable PDFs of a public paper (C04): the paper, and its key with the worked solutions, as two A4 files with the
H2Edu header, typeset by headless Chromium (Playwright, already used for the clean exam PDFs).

`load_paper_for_print` reads a public paper (system tenant: PUBLISHED, SYSTEM_PUBLIC, FREE) with each question's
version, figures and public answer. An answer is printed only when the question's own public page would show it:
`get_public_answers` (whitelisted key fields and the solution, never provenance) and not while any school has the
question in an assignment open now (`locked_codes`, read as the `public_answer_guard` job, fail closed). A locked
question's key reads "đang ẩn" in the key PDF.

`render_paper_pdf` turns that into PDF bytes. Built files are kept on disk by (paper version, part, template, the
locked set), so a paper is typeset once, not per download.
"""

from __future__ import annotations

import base64
import hashlib
import html
import logging
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

TEMPLATE_VERSION = "1"
CACHE_DIR = Path(tempfile.gettempdir()) / "h2edu-paper-pdf"
LOGO = Path(__file__).with_name("static") / "logo.png"
PART_OF_SECTION = {"SINGLE_CHOICE": "I", "CLUSTER_TRUE_FALSE": "II", "SHORT_NUMERIC": "III"}
PART_TITLES = {
    "I": "PHẦN I. Câu trắc nghiệm nhiều phương án lựa chọn. Thí sinh chọn một phương án.",
    "II": "PHẦN II. Câu trắc nghiệm đúng sai. Trong mỗi ý a), b), c), d) ở mỗi câu, thí sinh chọn đúng hoặc sai.",
    "III": "PHẦN III. Câu trắc nghiệm trả lời ngắn.",
    "IV": "PHẦN IV. Tự luận.",
}


@dataclass(slots=True)
class PrintItem:
    number: int  # within its part
    part: str
    item_type: str
    stable_code: str
    version_id: uuid.UUID
    stem: str
    options: list[str]
    figure_ids: list[uuid.UUID]
    figures: list[tuple[str, bytes]] = field(default_factory=list)  # (mime, bytes)
    key: str | None = None
    solution: str | None = None
    locked: bool = False


@dataclass(slots=True)
class PrintPaper:
    title: str
    slug: str
    version_id: uuid.UUID
    duration_minutes: int
    items: list[PrintItem]

    def cache_key(self, part: str) -> str:
        locked = ",".join(sorted(i.stable_code for i in self.items if i.locked))
        digest = hashlib.sha256(f"{self.version_id}|{part}|{TEMPLATE_VERSION}|{locked}".encode()).hexdigest()
        return digest[:32]


def _media_ids(stem: dict[str, Any]) -> list[uuid.UUID]:
    out = []
    for m in stem.get("media") or []:
        try:
            out.append(uuid.UUID(str((m or {}).get("asset_id"))))
        except ValueError:
            continue
    return out


def _key_text(item_type: str, key: dict[str, Any] | None) -> str | None:
    """The printed key of one question from its public answer fields."""
    if not key:
        return None
    if item_type == "SINGLE_CHOICE":
        return str(key.get("correct_option") or "").strip().upper() or None
    if item_type == "CLUSTER_TRUE_FALSE":
        truth = key.get("statements") or key.get("truth_values") or key.get("correct_statements")
        if isinstance(truth, dict):
            return " ".join(f"{k}){'Đ' if v else 'S'}" for k, v in sorted(truth.items()))
        if isinstance(truth, list):
            return " ".join(f"{'abcd'[i]}){'Đ' if bool(v) else 'S'}" for i, v in enumerate(truth[:4]))
    value = key.get("value") or key.get("correct_value")
    return str(value) if value not in (None, "") else None


async def load_paper_for_print(session: AsyncSession, slug: str) -> PrintPaper | None:
    """A public paper with everything to print it, or None. Run in the system tenant."""
    from app.modules.questions.public import get_public_answers

    head = (
        await session.execute(
            text(
                "SELECT a.title, a.slug, v.id, v.duration_seconds FROM assessments a "
                "JOIN assessment_versions v ON v.id = a.current_version_id "
                "WHERE a.tenant_id = :t AND a.slug = :s AND a.visibility_scope = 'SYSTEM_PUBLIC' "
                "AND a.publication_status = 'PUBLISHED' AND a.access_tier = 'FREE'"
            ),
            {"t": "00000000-0000-0000-0000-000000000000", "s": slug},
        )
    ).first()
    if head is None:
        return None
    rows = (
        await session.execute(
            text(
                "SELECT i.sequence_order, q.item_type, q.stable_code, qv.id, qv.stem_json, qv.options_json "
                "FROM assessment_items i JOIN question_versions qv ON qv.id = i.question_version_id "
                "JOIN questions q ON q.id = qv.question_id WHERE i.assessment_version_id = :v "
                "ORDER BY i.sequence_order"
            ),
            {"v": head[2]},
        )
    ).all()
    counters: dict[str, int] = {}
    items = []
    for r in rows:
        part = PART_OF_SECTION.get(r[1], "IV")
        counters[part] = counters.get(part, 0) + 1
        stem = dict(r[4] or {})
        options = [str((o or {}).get("text") or "") for o in (r[5] or [])]
        items.append(PrintItem(counters[part], part, r[1], r[2], r[3], str(stem.get("text") or ""), options,
                               _media_ids(stem)))  # fmt: skip
    answers = await get_public_answers(session, [i.version_id for i in items])
    for item in items:
        found = answers.get(item.version_id)
        if found is not None:
            item.key = _key_text(item.item_type, found.correct_answer)
            item.solution = found.solution_summary
    return PrintPaper(head[0], head[1], head[2], max(1, int(head[3] or 5400) // 60), items)


async def locked_codes(codes: set[str]) -> set[str]:
    """The questions whose answer must not be printed now: in an assignment open in any school. Fail closed."""
    from app.modules.assembly.internal.answer_guard import assessment_versions_using
    from app.modules.assignments.public import any_open_assignment
    from app.modules.questions.public import guard_question_version_ids
    from app.platform.tenancy import SystemJob, system_job_transaction

    if not codes:
        return set()
    try:
        async with system_job_transaction(SystemJob.PUBLIC_ANSWER_GUARD) as session:
            locked = set()
            for code in sorted(codes):
                versions = await guard_question_version_ids(session, stable_code=code)
                if await any_open_assignment(session, await assessment_versions_using(session, versions)):
                    locked.add(code)
            return locked
    except Exception:  # noqa: BLE001 - no key is printed rather than one that should be hidden
        log.exception("public answer guard failed for a paper PDF")
        return set(codes)


# --------------------------------------------------------------------------------------------------- HTML ---

CSS = """
@page{size:A4;margin:16mm 16mm 18mm}
body{font:12pt/1.5 "Times New Roman",Times,serif;color:#000;margin:0}
h1{font-size:15pt;text-align:center;margin:0 0 2pt;text-transform:uppercase}
.sub{text-align:center;font-size:11pt;margin:0 0 4pt}.rule{border:0;border-top:1px solid #000;margin:6pt 0 10pt}
h2{font-size:12.5pt;margin:12pt 0 6pt}
.q{margin:0 0 8pt;break-inside:avoid}.q b{white-space:nowrap}
.opts{display:grid;grid-template-columns:repeat(4,1fr);gap:2pt 10pt;margin:3pt 0 0 14pt}
.opts.two{grid-template-columns:1fr 1fr}.opts.one{grid-template-columns:1fr}
.tf{margin:3pt 0 0 14pt}
.figs{text-align:center;margin:4pt 0}.fig{max-height:58mm;max-width:80%;margin:0 6pt}
table{border-collapse:collapse;margin:4pt auto}
td,th{border:1px solid #000;padding:2pt 6pt;text-align:center;font-size:11pt}
table.keyt{width:100%;margin:4pt 0 10pt}table.keyt th:first-child{width:52pt;background:#f1f5f9}
.part{font-weight:700;margin:6pt 0 0}
.sol{margin:0 0 6pt;break-inside:avoid}
.foot{text-align:center;font-size:10pt;margin-top:10pt}
.brand{display:flex;align-items:center;gap:8pt;border-bottom:1.5pt solid #1d4ed8;padding-bottom:5pt;margin-bottom:10pt}
.brand img{height:30pt;width:30pt}.brand b{font:700 14pt Arial,sans-serif;color:#1d4ed8}
.brand span{font:9pt Arial,sans-serif;color:#475569}
.brand .site{margin-left:auto;font:700 10pt Arial,sans-serif;color:#1d4ed8}
"""
_TYPESET = (
    "renderMathInElement(document.body,{delimiters:[{left:'$$',right:'$$',display:true},"
    "{left:'$',right:'$',display:false}],throwOnError:false});"
    "document.querySelectorAll('.katex-display').forEach(d=>{const w=d.clientWidth,"
    "r=Math.max(...[...d.querySelectorAll('.katex-html .base')].map(b=>b.getBoundingClientRect().right))"
    "-d.getBoundingClientRect().left;"
    "if(r>w){d.style.fontSize=(w/r*96).toFixed(1)+'%';}});window.__typeset=true;"
)


def _esc(value: Any) -> str:
    return html.escape(str(value or ""))


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def rich(value: Any) -> str:
    """Question text as HTML: line breaks kept, markdown tables (`| a | b |` rows) drawn as tables."""
    out: list[str] = []
    rows: list[str] = []

    def flush() -> None:
        body = [r for r in rows if not set(r.replace("|", "").strip()) <= set("-: ")]
        if body:
            head, *rest = body
            out.append(
                "<table><tr>" + "".join(f"<th>{_esc(c)}</th>" for c in _cells(head)) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in _cells(r)) + "</tr>" for r in rest)
                + "</table>"
            )  # fmt: skip
        rows.clear()

    for line in str(value or "").splitlines():
        if line.strip().startswith("|") and line.strip().endswith("|"):
            rows.append(line)
            continue
        flush()
        out.append(_esc(line) + "<br>")
    flush()
    joined = "".join(out)
    return joined[:-4] if joined.endswith("<br>") else joined


def _brand() -> str:
    img = ""
    if LOGO.exists():
        img = f'<img src="data:image/png;base64,{base64.b64encode(LOGO.read_bytes()).decode()}" alt="">'
    return (
        f'<div class="brand">{img}<div><b>H2Edu</b><br><span>Học thông minh · Thi bứt phá</span></div>'
        '<div class="site">h2edu.vn</div></div>'
    )


def _page(title: str, body: str) -> str:
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>' + _esc(title) + "</title>"
        '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">'
        '<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>'
        '<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>'
        f"<style>{CSS}</style></head><body>{_brand()}{body}<script>{_TYPESET}</script></body></html>"
    )


def _layout(options: list[str]) -> str:
    longest = max((len(o) for o in options), default=0)
    return "" if longest <= 22 else "two" if longest <= 55 else "one"


def _figures(item: PrintItem) -> str:
    imgs = [
        f'<img class="fig" src="data:{mime};base64,{base64.b64encode(data).decode()}" alt="Hình">'
        for mime, data in item.figures
    ]
    return f'<div class="figs">{"".join(imgs)}</div>' if imgs else ""


def paper_html(paper: PrintPaper) -> str:
    body, current = [], None
    for item in paper.items:
        if item.part != current:
            current = item.part
            body.append(f"<h2>{_esc(PART_TITLES[item.part])}</h2>")
        block = f'<div class="q"><b>Câu {item.number}.</b> {rich(item.stem)}{_figures(item)}'
        if item.item_type == "SINGLE_CHOICE" and item.options:
            cells = "".join(f"<div><b>{'ABCD'[i]}.</b> {rich(o)}</div>" for i, o in enumerate(item.options[:4]))
            block += f'<div class="opts {_layout(item.options)}">{cells}</div>'
        elif item.item_type == "CLUSTER_TRUE_FALSE":
            block += "".join(f'<div class="tf">{"abcd"[i]}) {rich(o)}</div>' for i, o in enumerate(item.options[:4]))
        body.append(block + "</div>")
    head = (
        f'<h1>{_esc(paper.title)}</h1><p class="sub">Thời gian làm bài: {paper.duration_minutes} phút, '
        'không kể thời gian phát đề</p><hr class="rule">'
    )
    return _page(paper.title, head + "".join(body) + '<p class="foot">——— HẾT ———</p>')


def key_html(paper: PrintPaper) -> str:
    by_part: dict[str, list[PrintItem]] = {}
    for item in paper.items:
        by_part.setdefault(item.part, []).append(item)
    tables = "".join(
        f'<p class="part">Phần {part}</p><table class="keyt"><tr><th>Câu</th>'
        + "".join(f"<th>{i.number}</th>" for i in items)
        + "</tr><tr><th>Đáp án</th>"
        + "".join(f"<td><i>{'đang ẩn' if i.locked else _esc(i.key or '—')}</i></td>" for i in items)
        + "</tr></table>"
        for part, items in by_part.items()
    )
    sols = "".join(
        f'<div class="sol"><b>Phần {i.part} – Câu {i.number}.</b> {rich(i.solution)}</div>'
        for i in paper.items
        if i.solution and not i.locked
    )
    locked = sum(1 for i in paper.items if i.locked)
    note = (
        f'<p class="sub"><i>{locked} câu đang được dùng trong bài kiểm tra của một trường nên tạm ẩn đáp án.</i></p>'
        if locked
        else ""
    )
    body = (
        f'<h1>Đáp án và lời giải</h1><p class="sub">{_esc(paper.title)}</p><hr class="rule">{note}'
        f"<h2>Bảng đáp án</h2>{tables}<h2>Lời giải chi tiết</h2>{sols}"
    )
    return _page(f"{paper.title} – Đáp án", body)


def file_name(paper: PrintPaper, part: str) -> str:
    base = re.sub(r'[\\/:*?"<>|]+', "", paper.title).strip()[:150] or "de-thi"
    return f"{base} – Đáp án và lời giải.pdf" if part == "dap-an" else f"{base}.pdf"


async def render_paper_pdf(paper: PrintPaper, part: str) -> bytes:
    """The PDF of one part ('de' or 'dap-an'), from the disk cache when this exact one was built before."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / f"{paper.cache_key(part)}.pdf"
    if cached.exists():
        return cached.read_bytes()
    from playwright.async_api import async_playwright

    page_html = key_html(paper) if part == "dap-an" else paper_html(paper)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            # the A4 text width (210 - 2 x 16 mm at 96 dpi): formulas are measured at the width they print
            page = await browser.new_page(viewport={"width": 672, "height": 1000})
            await page.emulate_media(media="print")
            await page.set_content(page_html, wait_until="networkidle")
            await page.wait_for_function("window.__typeset === true", timeout=30_000)
            data = await page.pdf(
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template="<span></span>",
                footer_template='<div style="width:100%;text-align:center;font-size:9pt;color:#475569">'
                'H2Edu · h2edu.vn — Trang <span class="pageNumber"></span>/<span class="totalPages"></span></div>',
                margin={"top": "16mm", "bottom": "18mm", "left": "16mm", "right": "16mm"},
            )
        finally:
            await browser.close()
    cached.write_bytes(data)
    return data
