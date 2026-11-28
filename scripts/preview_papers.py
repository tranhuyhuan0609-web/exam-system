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
"""


def esc(text: Any) -> str:
    return html.escape(str(text or ""))


def render_question(label: str, raw: dict[str, Any], errors: list[str]) -> str:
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
        items.append(f'<li class="{"key" if is_key else ""}">{letters[i:i+1]}) {esc(opt)}{tf}</li>')
    meta = f'{TYPE_LABEL.get(item_type, item_type)} · {esc(raw.get("difficulty"))} · {esc(raw.get("skill"))}'
    kind = KIND_LABEL.get(str(raw.get("kind") or "").upper())
    flag = "".join(f'<div class="flag">⚠ {esc(e)}</div>' for e in errors)
    return (
        f'<div class="qh"><span class="qn">{esc(label)}</span>'
        + (f'<span class="chip">{esc(kind)}</span>' if kind else "")
        + f'<span class="meta">{meta}</span></div>'
        f"<div>{esc(raw.get('stem'))}</div>"
        + (f'<ul class="opts">{"".join(items)}</ul>' if items else "")
        + f'<div class="ans">Đáp án: <b>{esc(answer)}</b></div>'
        + (f'<div class="sol">{esc(raw.get("solution"))}</div>' if raw.get("solution") else "")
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
        body = render_question(f"Câu {number}.", q, own_errors)
        variants = q.get("variants") or []
        if variants:
            vs = "".join(
                f'<div class="var">{render_question(f"Biến thể {k}", {"skill": q.get("skill"), **v}, [])}</div>'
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
    if not args.no_open:
        webbrowser.open(out.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
