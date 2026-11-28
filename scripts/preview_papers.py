"""Read the transcribed papers (authoring/papers/out/*.json) as a printed paper, before they are imported.

    .venv\\Scripts\\python scripts\\preview_papers.py                 # this checkout's papers, opens the browser
    .venv\\Scripts\\python scripts\\preview_papers.py --dir authoring\\papers\\out --dir ..\\exam-authoring\\authoring\\papers\\out

One page per run (authoring/papers/preview/index.html, not committed): every paper with its standard title,
the checks `authoring_import.py papers` would report, each question as printed (options, key, solution) and its
variants folded under it. Formulas are typeset with KaTeX.
"""

# ruff: noqa: E501  (the inlined stylesheet)
from __future__ import annotations

import argparse
import html
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from authoring_import import parse_paper  # noqa: E402

TYPE_LABEL = {
    "SINGLE_CHOICE": "Trắc nghiệm",
    "CLUSTER_TRUE_FALSE": "Đúng/Sai",
    "SHORT_NUMERIC": "Trả lời ngắn",
    "ESSAY": "Tự luận",
}
KIND_LABEL = {
    "REWORD": "Đổi cách hỏi",
    "NEW_NUMBERS": "Đổi số liệu",
    "NEW_ANGLE": "Góc nhìn mới",
    "HARDER": "Khó hơn",
    "TO_TRUE_FALSE": "Thành Đúng/Sai",
    "TO_SHORT_ANSWER": "Thành trả lời ngắn",
}

CSS = """
:root{--bg:#f6f7fb;--card:#fff;--ink:#0f172a;--muted:#64748b;--line:#e2e8f0;--blue:#2563eb;--ok:#047857;--bad:#be123c}
@media (prefers-color-scheme:dark){:root{--bg:#0b1020;--card:#111827;--ink:#e5e7eb;--muted:#94a3b8;--line:#1f2937;--blue:#60a5fa;--ok:#34d399;--bad:#fb7185}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:900px;margin:0 auto;padding:24px 16px 80px}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 24px}nav a{padding:6px 12px;border:1px solid var(--line);border-radius:999px;color:var(--blue);text-decoration:none;font-size:13px;font-weight:600;background:var(--card)}
.paper{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:24px;margin-bottom:32px}
.paper h2{margin:0 0 4px;font-size:20px}.src{color:var(--muted);font-size:12px;word-break:break-all}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}.chip{font-size:12px;font-weight:700;padding:2px 10px;border-radius:999px;background:#eef2ff;color:#3730a3}
@media (prefers-color-scheme:dark){.chip{background:#1e1b4b;color:#c7d2fe}}
.ok{color:var(--ok);font-weight:700}.errs{border:1px solid var(--bad);border-radius:12px;padding:10px 14px;color:var(--bad);font-size:13px}
.q{border-top:1px solid var(--line);padding:16px 0}.qh{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.qn{font-weight:800;color:var(--blue)}.meta{color:var(--muted);font-size:12px}
.opts{display:grid;grid-template-columns:1fr 1fr;gap:6px 16px;margin:8px 0;padding:0;list-style:none}
@media (max-width:640px){.opts{grid-template-columns:1fr}}
.opts li{padding:6px 10px;border:1px solid var(--line);border-radius:10px}.opts li.key{border-color:var(--ok);font-weight:600}
.ans{font-size:14px;margin-top:6px}.ans b{color:var(--ok)}.sol{color:var(--muted);font-size:14px;margin-top:4px}
details{margin-top:8px}summary{cursor:pointer;color:var(--blue);font-size:13px;font-weight:600}
.var{margin:8px 0 0 12px;padding:10px 12px;border-left:3px solid var(--line)}
.flag{color:var(--bad);font-size:12px;font-weight:700}
.figs{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}.fig{max-height:220px;max-width:100%;background:#fff;border-radius:8px;padding:4px}
table.mt{border-collapse:collapse;margin:6px 0}table.mt th,table.mt td{border:1px solid var(--line);padding:3px 10px;text-align:center}
"""


def esc(text: Any) -> str:
    return html.escape(str(text or ""))


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def rich(text: Any) -> str:
    """Question text as HTML: line breaks kept, and markdown tables (`| a | b |` rows) drawn as tables."""
    out: list[str] = []
    rows: list[str] = []

    def flush() -> None:
        body = [r for r in rows if not set(r.replace("|", "").strip()) <= set("-: ")]  # drop |---| rules
        if body:
            head, *rest = body
            out.append(
                '<table class="mt"><tr>' + "".join(f"<th>{esc(c)}</th>" for c in _cells(head)) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in _cells(r)) + "</tr>" for r in rest)
                + "</table>"
            )  # fmt: skip
        rows.clear()

    for line in str(text or "").splitlines():
        if line.strip().startswith("|") and line.strip().endswith("|"):
            rows.append(line)
            continue
        flush()
        out.append(esc(line) + "<br>")
    flush()
    joined = "".join(out)
    return joined[:-4] if joined.endswith("<br>") else joined


SRC = ROOT / "authoring" / "papers" / "src"


def figures_html(drive_file_id: str, figures: Any, *, embed: bool = False) -> str:
    """The question's pictures from the paper's src folder: linked for the preview, embedded for a PDF."""
    import base64
    import mimetypes

    out = []
    for rel in figures or []:
        path = SRC / drive_file_id / str(rel).replace("\\", "/")
        if not path.is_file():
            out.append(f'<div class="flag">⚠ thiếu ảnh {esc(rel)}</div>')
            continue
        if embed:
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            src = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()
        else:
            src = path.as_uri()
        out.append(f'<img class="fig" src="{src}" alt="Hình">')
    return f'<div class="figs">{"".join(out)}</div>' if out else ""


def render_question(label: str, raw: dict[str, Any], errors: list[str], drive_file_id: str = "") -> str:
    item_type = str(raw.get("item_type") or "").upper()
    options = [str(o) for o in raw.get("options") or []]
    answer = str(raw.get("answer") or "")
    letters = "ABCD" if item_type == "SINGLE_CHOICE" else "abcd"
    items = []
    for i, opt in enumerate(options):
        is_key = item_type == "SINGLE_CHOICE" and answer.strip().upper() == "ABCD"[i : i + 1]
        tf = ""
        if item_type == "CLUSTER_TRUE_FALSE" and i < len(answer):
            tf = f" <b>({'Đúng' if answer[i].upper() in 'ĐD' else 'Sai'})</b>"
        items.append(f'<li class="{"key" if is_key else ""}">{letters[i : i + 1]}) {rich(opt)}{tf}</li>')
    meta = f"{TYPE_LABEL.get(item_type, item_type)} · {esc(raw.get('difficulty'))} · {esc(raw.get('skill'))}"
    kind = KIND_LABEL.get(str(raw.get("kind") or "").upper())
    flag = "".join(f'<div class="flag">⚠ {esc(e)}</div>' for e in errors)
    return (
        f'<div class="qh"><span class="qn">{esc(label)}</span>'
        + (f'<span class="chip">{esc(kind)}</span>' if kind else "")
        + f'<span class="meta">{meta}</span></div>'
        f"<div>{rich(raw.get('stem'))}</div>"
        + figures_html(drive_file_id, raw.get("figures"))
        + (f'<ul class="opts">{"".join(items)}</ul>' if items else "")
        + f'<div class="ans">Đáp án: <b>{esc(answer)}</b></div>'
        + (f'<div class="sol">{rich(raw.get("solution"))}</div>' if raw.get("solution") else "")
        + flag
    )


def render_paper(path: Path) -> tuple[str, str, str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    paper = parse_paper(raw)
    anchor = path.stem
    title = paper.exam.title if paper.exam is not None else (paper.drive_file_name or path.name)
    by_number = {int(q.get("number") or 0): q for q in raw.get("questions") or [] if isinstance(q, dict)}
    parsed = {n: q for n, q in paper.questions}
    counts: dict[str, int] = {}
    for q in by_number.values():
        t = TYPE_LABEL.get(str(q.get("item_type") or "").upper(), "?")
        counts[t] = counts.get(t, 0) + 1
    n_variants = sum(len(q.get("variants") or []) for q in by_number.values())
    status = (
        '<p class="ok">✓ Không có lỗi: sẵn sàng nạp.</p>'
        if not paper.errors
        else '<div class="errs"><b>Lỗi cần sửa trước khi nạp:</b><ul>'
        + "".join(f"<li>{esc(e)}</li>" for e in paper.errors)
        + "</ul></div>"
    )
    blocks = []
    for number in sorted(by_number):
        q = by_number[number]
        own_errors = parsed[number].errors if number in parsed else []
        body = render_question(f"Câu {number}.", q, own_errors, paper.drive_file_id)
        variants = q.get("variants") or []
        if variants:
            vs = "".join(
                f'<div class="var">{render_question(f"Biến thể {k}", {"skill": q.get("skill"), **v}, [], paper.drive_file_id)}</div>'
                for k, v in enumerate(variants, start=1)
            )
            body += f"<details><summary>{len(variants)} biến thể</summary>{vs}</details>"
        blocks.append(f'<div class="q">{body}</div>')
    chips = "".join(f'<span class="chip">{esc(k)}: {v}</span>' for k, v in counts.items())
    section = (
        f'<section class="paper" id="{esc(anchor)}"><h2>{esc(title)}</h2>'
        f'<div class="src">File Drive: {esc(paper.drive_file_name)} · {esc(paper.exam_root)} · {esc(paper.drive_file_id)}</div>'
        f'<div class="chips"><span class="chip">{len(by_number)} câu</span>{chips}'
        f'<span class="chip">{n_variants} biến thể</span></div>{status}{"".join(blocks)}</section>'
    )
    return anchor, title, section


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", action="append", help="a folder of transcribed papers (repeatable)")
    parser.add_argument("--out", default=str(ROOT / "authoring" / "papers" / "preview" / "index.html"))
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument(
        "--pdf", action="store_true", help="also write two A4 PDFs per paper: the paper, and its key with solutions"
    )
    args = parser.parse_args(argv)

    dirs = [Path(d) for d in (args.dir or [ROOT / "authoring" / "papers" / "out"])]
    files = sorted(p for d in dirs for p in d.glob("*.json") if not p.name.startswith("_"))
    if not files:
        print(f"Không có đề nào trong {', '.join(map(str, dirs))}")
        return 1
    papers = [render_paper(p) for p in files]
    links = "".join(f'<a href="#{esc(a)}">{esc(t)}</a>' for a, t, _ in papers)
    page = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Xem trước đề đã chép</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"
 onload="renderMathInElement(document.body,{{delimiters:[{{left:'$$',right:'$$',display:true}},{{left:'$',right:'$',display:false}}],throwOnError:false}})"></script>
<style>{CSS}</style></head><body><main>
<h1>Xem trước đề đã chép ({len(papers)} đề)</h1>
<p class="meta">Từ {esc(", ".join(map(str, dirs)))}. Đáp án đúng có viền xanh; ⚠ là lỗi lệnh nạp sẽ báo.</p>
<nav>{links}</nav>{"".join(s for _, _, s in papers)}</main></body></html>"""
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"Đã tạo {out} ({len(papers)} đề)")
    if args.pdf:
        pdf_dir = out.parent / "pdf"
        written = write_pdfs(files, pdf_dir)
        print(f"Đã xuất PDF của {written} đề vào {pdf_dir}")
        if not args.no_open:
            webbrowser.open(pdf_dir.as_uri())
    elif not args.no_open:
        webbrowser.open(out.as_uri())
    return 0


# ------------------------------------------------------------------------------------------------------- PDF ---

PRINT_CSS = """
@page{size:A4;margin:16mm 16mm 18mm}
body{font:12pt/1.5 "Times New Roman",Times,serif;color:#000;margin:0}
h1{font-size:15pt;text-align:center;margin:0 0 2pt;text-transform:uppercase}
.sub{text-align:center;font-size:11pt;margin:0 0 4pt}.rule{border:0;border-top:1px solid #000;margin:6pt 0 10pt}
h2{font-size:12.5pt;margin:12pt 0 6pt}
.q{margin:0 0 8pt;break-inside:avoid}.q b{white-space:nowrap}
.opts{display:grid;grid-template-columns:repeat(4,1fr);gap:2pt 10pt;margin:3pt 0 0 14pt}
.opts.two{grid-template-columns:1fr 1fr}.opts.one{grid-template-columns:1fr}
.tf{margin:3pt 0 0 14pt}
table{border-collapse:collapse;margin:4pt 0 10pt}td,th{border:1px solid #000;padding:2pt 6pt;text-align:center;font-size:11pt}
table.keyt{width:100%}table.keyt th:first-child{width:52pt;background:#f1f5f9}table.keyt td i{font-size:11.5pt}
.part{font-weight:700;margin:6pt 0 0}
.sol{margin:0 0 6pt;break-inside:avoid}
.foot{text-align:center;font-size:10pt;margin-top:10pt}
.figs{text-align:center;margin:4pt 0}.fig{max-height:58mm;max-width:80%;margin:0 6pt}
table.mt{margin:4pt auto}table.mt th,table.mt td{font-size:11pt}
.brand{display:flex;align-items:center;gap:8pt;border-bottom:1.5pt solid #1d4ed8;padding-bottom:5pt;margin-bottom:10pt}
.brand img{height:30pt;width:30pt}.brand b{font:700 14pt Arial,sans-serif;color:#1d4ed8}
.brand span{font:9pt Arial,sans-serif;color:#475569}.brand .site{margin-left:auto;font:700 10pt Arial,sans-serif;color:#1d4ed8}
"""

LOGO = ROOT / "frontend" / "public" / "img" / "logo_transparent_128.png"


def _brand() -> str:
    """The H2Edu header of every printed paper (logo embedded, so the PDF needs no network for it)."""
    import base64

    src = "data:image/png;base64," + base64.b64encode(LOGO.read_bytes()).decode() if LOGO.exists() else ""
    img = f'<img src="{src}" alt="">' if src else ""
    return (
        f'<div class="brand">{img}<div><b>H2Edu</b><br><span>Học thông minh · Thi bứt phá</span></div>'
        '<div class="site">h2edu.vn</div></div>'
    )


PART_TITLES = {
    "SINGLE_CHOICE": "PHẦN I. Câu trắc nghiệm nhiều phương án lựa chọn. Thí sinh chọn một phương án.",
    "CLUSTER_TRUE_FALSE": "PHẦN II. Câu trắc nghiệm đúng sai. Trong mỗi ý a), b), c), d) ở mỗi câu, thí sinh chọn đúng hoặc sai.",
    "SHORT_NUMERIC": "PHẦN III. Câu trắc nghiệm trả lời ngắn.",
    "ESSAY": "PHẦN IV. Tự luận.",
}


def _option_layout(options: list[str]) -> str:
    """Four short options on one line, medium ones two per line, long ones one per line (as printed papers do)."""
    longest = max((len(o) for o in options), default=0)
    return "" if longest <= 22 else "two" if longest <= 55 else "one"


def print_html(raw: dict[str, Any], title: str) -> tuple[str, str]:
    """The paper and its key as two printable pages."""
    questions = sorted(
        (q for q in raw.get("questions") or [] if isinstance(q, dict)), key=lambda q: int(q.get("number") or 0)
    )
    body: list[str] = []
    part_no: dict[str, int] = {}
    current = None
    for q in questions:
        item_type = str(q.get("item_type") or "").upper()
        if item_type != current:
            current = item_type
            body.append(f"<h2>{esc(PART_TITLES.get(item_type, item_type))}</h2>")
        part_no[item_type] = part_no.get(item_type, 0) + 1
        n = part_no[item_type]
        options = [str(o) for o in q.get("options") or []]
        block = f'<div class="q"><b>Câu {n}.</b> {rich(q.get("stem"))}'
        block += figures_html(str(raw.get("drive_file_id") or ""), q.get("figures"), embed=True)
        if item_type == "SINGLE_CHOICE" and options:
            cells = "".join(f"<div><b>{'ABCD'[i]}.</b> {rich(o)}</div>" for i, o in enumerate(options[:4]))
            block += f'<div class="opts {_option_layout(options)}">{cells}</div>'
        elif item_type == "CLUSTER_TRUE_FALSE" and options:
            block += "".join(f'<div class="tf">{"abcd"[i]}) {rich(o)}</div>' for i, o in enumerate(options[:4]))
        body.append(block + "</div>")

    # the key: one table per part (question numbers over italic answers), then the worked solutions
    by_part: dict[str, list[tuple[int, str]]] = {}
    sols: list[str] = []
    counters: dict[str, int] = {}
    for q in questions:
        item_type = str(q.get("item_type") or "").upper()
        counters[item_type] = counters.get(item_type, 0) + 1
        n = counters[item_type]
        part = {"SINGLE_CHOICE": "I", "CLUSTER_TRUE_FALSE": "II", "SHORT_NUMERIC": "III"}.get(item_type, "IV")
        by_part.setdefault(part, []).append((n, str(q.get("answer") or "")))
        if q.get("solution"):
            sols.append(f'<div class="sol"><b>Phần {part} – Câu {n}.</b> {rich(q.get("solution"))}</div>')
    tables = "".join(
        f'<p class="part">Phần {part}</p><table class="keyt"><tr><th>Câu</th>'
        + "".join(f"<th>{n}</th>" for n, _ in rows)
        + "</tr><tr><th>Đáp án</th>"
        + "".join(f"<td><i>{esc(_key_text(a))}</i></td>" for _, a in rows)
        + "</tr></table>"
        for part, rows in by_part.items()
    )
    paper_html = _page(
        title,
        f'<h1>{esc(title)}</h1><p class="sub">Thời gian làm bài: 90 phút, không kể thời gian phát đề</p>'
        f'<hr class="rule">{"".join(body)}<p class="foot">——— HẾT ———</p>',
    )
    key_html = _page(
        f"{title} – Đáp án",
        f'<h1>Đáp án và lời giải</h1><p class="sub">{esc(title)}</p><hr class="rule">'
        f"<h2>Bảng đáp án</h2>{tables}<h2>Lời giải chi tiết</h2>{''.join(sols)}",
    )
    return paper_html, key_html


def _key_text(answer: str) -> str:
    """`ĐĐSĐ` reads as a) Đ b) Đ c) S d) Đ in the key; other answers as given."""
    a = answer.strip()
    if len(a) == 4 and all(ch.upper() in "ĐDS" for ch in a):
        return " ".join(f"{'abcd'[i]}){'S' if ch.upper() == 'S' else 'Đ'}" for i, ch in enumerate(a))
    return a


def _page(title: str, content: str) -> str:
    return f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>{esc(title)}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>
<style>{PRINT_CSS}</style></head><body>{_brand()}{content}
<script>renderMathInElement(document.body,{{delimiters:[{{left:'$$',right:'$$',display:true}},{{left:'$',right:'$',display:false}}],throwOnError:false}});document.querySelectorAll('.katex-display').forEach(d=>{{const w=d.clientWidth,r=Math.max(...[...d.querySelectorAll('.katex-html .base')].map(b=>b.getBoundingClientRect().right))-d.getBoundingClientRect().left;if(r>w){{d.style.fontSize=(w/r*96).toFixed(1)+'%';}}}});window.__typeset=true;</script>
</body></html>"""


def _file_name(title: str) -> str:
    cleaned = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()
    return (cleaned[:150] or "de-thi") + ".pdf"


def write_pdfs(files: list[Path], pdf_dir: Path) -> int:
    """Two A4 PDFs per paper (the paper; its key and solutions), typeset by Chromium."""
    from playwright.sync_api import sync_playwright

    pdf_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        # the A4 text width (210 - 2 x 16 mm at 96 dpi), so formulas are measured at the width they print
        page = browser.new_page(viewport={"width": 672, "height": 1000})
        page.emulate_media(media="print")
        for path in files:
            raw = json.loads(path.read_text(encoding="utf-8"))
            paper = parse_paper(raw)
            title = paper.exam.title if paper.exam is not None else (paper.drive_file_name or path.stem)
            for html, name in zip(print_html(raw, title), (title, f"{title} – Đáp án và lời giải"), strict=True):
                html_path = pdf_dir / f"{path.stem}.html"
                html_path.write_text(html, encoding="utf-8")
                page.goto(html_path.as_uri(), wait_until="networkidle")
                page.wait_for_function("window.__typeset === true", timeout=30_000)
                page.pdf(
                    path=str(pdf_dir / _file_name(name)),
                    format="A4",
                    print_background=True,
                    display_header_footer=True,
                    header_template="<span></span>",
                    footer_template='<div style="width:100%;text-align:center;font-size:9pt;color:#475569">H2Edu · h2edu.vn — Trang <span class="pageNumber"></span>/<span class="totalPages"></span></div>',
                    margin={"top": "16mm", "bottom": "18mm", "left": "16mm", "right": "16mm"},
                )
                html_path.unlink()
            written += 1
            print(f"  ✓ {title}")
        browser.close()
    return written


if __name__ == "__main__":
    raise SystemExit(main())
