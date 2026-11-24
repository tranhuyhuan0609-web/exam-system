"""AI study-guide synthesis helpers (pure Python, no DB).

Supports two complementary flows:
1. Authoring original (`OWNED`) 5-block study guides for empty K12 `SKILL` ("Dạng") nodes, anchored on taxonomy
   context and sample bank questions (Zero Answer Leak: fresh examples matching bank style).
2. Rewriting/synthesizing raw Drive-ingested guides (`ALLOWED_DERIVATIVE`) into unified KaTeX 5-block lessons
   while preserving essential formulas, methods, traps, and worked examples.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.modules.content.internal.versioning import ContentBlockDraft, ContentBlockType

MAX_FORMULAS = 6
MAX_EXAMPLES = 3
MIN_TOTAL_TEXT_CHARS = 180
_MAX_SOURCE_CONTEXT_CHARS = 14_000
_SURROUNDING_DOLLARS = re.compile(r"^\$+|\$+$")
_SLASH_PAREN_MATH = re.compile(r"\\\((.+?)\\\)", re.DOTALL)
_SLASH_BRACKET_MATH = re.compile(r"\\\[(.+?)\\\]", re.DOTALL)
_LITERAL_NEWLINE = re.compile(r"\\n(?![a-zA-Z])")
_STEP_PREFIX = re.compile(r"^(?:Bước\s*\d+|\d+[.)])\s*[:.\-]?\s*", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SynthesisQuestionHint:
    item_type: str
    difficulty_level: str
    stem_latex: str
    options_latex: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SkillStudyTarget:
    taxonomy_node_id: uuid.UUID
    code: str
    code_path: str
    skill_name: str
    lesson_name: str | None
    chapter_name: str | None
    grade_label: str
    subject_label: str
    curriculum_node_id: uuid.UUID | None
    sample_questions: tuple[SynthesisQuestionHint, ...] = ()


@dataclass(frozen=True, slots=True)
class DriveRewriteTarget:
    item_id: uuid.UUID
    version_id: uuid.UUID
    version_status: str
    is_immutable: bool
    slug: str
    title: str
    taxonomy_code_path: str | None
    skill_name: str | None
    source_text: str
    source_meta: Mapping[str, Any]


def skill_study_slug(code_path: str, code: str) -> str:
    """Deterministic idempotent slug (`ai-skill-...`) for an AI-authored SKILL lesson."""
    raw = (code_path or code).replace("đ", "d").replace("Đ", "D")
    if raw.startswith("k12."):
        parts = raw.split(".", 2)
        raw = parts[2] if len(parts) == 3 else raw
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    body = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-") or "skill"
    return f"ai-skill-{body}"[:255].rstrip("-")


def _clean_text(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _LITERAL_NEWLINE.sub("\n", text)
    text = _SLASH_PAREN_MATH.sub(lambda m: f"${m.group(1).strip()}$", text)
    text = _SLASH_BRACKET_MATH.sub(lambda m: f"$${m.group(1).strip()}$$", text)
    return text.strip()


def _format_sample_questions(samples: Sequence[SynthesisQuestionHint]) -> str:
    if not samples:
        return "(Chưa có câu hỏi mẫu trong ngân hàng — biên soạn bám sát chuẩn chương trình GDPT 2018.)"
    lines: list[str] = []
    for idx, q in enumerate(samples[:4], start=1):
        stem = q.stem_latex.strip().replace("\n", " ")[:500]
        opts = ""
        if q.options_latex:
            labels = "ABCD"
            joined = " | ".join(
                f"{labels[i] if i < 4 else str(i + 1)}. {o[:120]}" for i, o in enumerate(q.options_latex[:4])
            )
            opts = f"\n   Phương án: {joined}"
        lines.append(f"{idx}. [{q.item_type} - {q.difficulty_level}] {stem}{opts}")
    return "\n".join(lines)


_JSON_SCHEMA_INSTRUCTION = """Trả về DUY NHẤT một JSON object hợp lệ (không markdown code fence) theo đúng schema:
{
  "title": "Tên bài học ngắn gọn rõ Dạng bài (tối đa 160 ký tự)",
  "summary_md": "Tóm tắt 1-2 câu về mục tiêu và trọng tâm của dạng bài.",
  "theory_md": "Kiến thức nền tảng, định nghĩa, điều kiện áp dụng (Markdown chi tiết, công thức bọc trong $...$).",
  "formulas": ["công thức LaTeX thuần KHÔNG có dấu $ bao quanh, tối đa 6 công thức quan trọng nhất"],
  "method_steps": ["Bước 1: ...", "Bước 2: ...", "Bước 3: ..."],
  "tips": ["Lưu ý sai lầm thường gặp hoặc mẹo làm nhanh 1", "Lưu ý 2"],
  "examples": [
    {
      "heading": "Ví dụ minh họa 1 (Thông hiểu)",
      "problem_md": "Đề bài đầy đủ, rõ ràng (bọc công thức trong $...$).",
      "solution_md": "Lời giải chi tiết từng bước + đáp số cuối cùng (bọc công thức trong $...$)."
    },
    {
      "heading": "Ví dụ minh họa 2 (Vận dụng)",
      "problem_md": "...",
      "solution_md": "..."
    }
  ]
}
Quy tắc KaTeX BẮT BUỘC: dùng $...$ cho công thức inline và $$...$$ cho công thức khối; mọi cặp ngoặc `{}` và `$`
phải đóng mở cân xứng; KHÔNG dùng \\href, \\url, \\newcommand, \\includegraphics."""


def build_skill_authoring_prompt(target: SkillStudyTarget) -> str:
    """Prompt AI to author an original `OWNED` per-SKILL study guide anchored on taxonomy & sample questions."""
    breadcrumb = " > ".join(
        part
        for part in (
            target.subject_label,
            target.grade_label,
            target.chapter_name,
            target.lesson_name,
            target.skill_name,
        )
        if part
    )
    return (
        "Bạn là giáo viên luyện thi THPT Quốc gia xuất sắc tại Việt Nam (chương trình GDPT 2018).\n"
        f"Hãy biên soạn tài liệu học liệu CHI TIẾT, CHẤT LƯỢNG CAO cho Dạng bài:\n"
        f"- Vị trí chương trình: {breadcrumb}\n"
        f"- Tên Dạng (SKILL): {target.skill_name}\n\n"
        "Các câu hỏi thực tế đang gắn với Dạng bài này trong ngân hàng (CHỈ tham khảo kiểu ra đề, mức độ "
        "và phong cách toán/lí; TUYỆT ĐỐI KHÔNG chép nguyên văn đề thi và KHÔNG tiết lộ đáp án của các câu này; "
        "hãy sáng tạo 2 ví dụ minh họa MỚI có số liệu/tình huống riêng cùng dạng và giải chi tiết từng bước):\n"
        f"{_format_sample_questions(target.sample_questions)}\n\n"
        "Yêu cầu nội dung:\n"
        "1. Lý thuyết ngắn gọn nhưng đủ bản chất, nêu rõ điều kiện áp dụng và ý nghĩa đại lượng (nếu là Vật lí).\n"
        "2. Phương pháp giải gồm các bước hành động cụ thể giúp học sinh nhìn đề là làm được ngay.\n"
        "3. Có ít nhất 2 lưu ý/bẫy hay sai khi làm trắc nghiệm 4 lựa chọn, Đúng/Sai hoặc Trả lời ngắn.\n"
        "4. Đưa ra 2 ví dụ minh họa mới (1 Thông hiểu, 1 Vận dụng) với lời giải chi tiết từng bước.\n\n"
        + _JSON_SCHEMA_INSTRUCTION
    )


def build_drive_rewrite_prompt(target: DriveRewriteTarget) -> str:
    """Prompt AI to rewrite & structure a raw Drive study guide cleanly as `ALLOWED_DERIVATIVE`."""
    excerpt = target.source_text.strip()[:_MAX_SOURCE_CONTEXT_CHARS]
    topic_info = target.skill_name or target.title
    return (
        "Bạn là biên tập viên học liệu THPT (Toán / Vật lí) tại Việt Nam.\n"
        f"Hãy biên tập và chuẩn hóa lại tài liệu giảng dạy dưới đây cho chuyên đề/dạng: **{topic_info}**"
        + (f" (`{target.taxonomy_code_path}`)" if target.taxonomy_code_path else "")
        + ".\nYêu cầu BẮT BUỘC:\n"
        "1. GIỮ ĐẦY ĐỦ giá trị thực chiến của tài liệu gốc: mọi công thức chuẩn, các bước giải từng dạng/trường hợp, "
        "mẹo giải nhanh, chú ý và ít nhất 2–3 ví dụ minh họa kèm lời giải chi tiết từng bước (nếu tài liệu gốc có).\n"
        "2. DIỄN ĐẠT LẠI mạch lạc, sư phạm bằng văn phong thống nhất (tạo tài liệu phái sinh sạch bản quyền); "
        "loại bỏ hoàn toàn tên giáo viên, số điện thoại, quảng cáo, số trang, hoặc ký tự PDF bị vỡ.\n"
        "3. Mọi công thức toán/lí bị vỡ hoặc thiếu dấu `$` phải được viết lại chuẩn KaTeX (`$...$` / `$$...$$`).\n\n"
        f"NỘI DUNG NGUỒN THAM KHẢO:\n{excerpt}\n\n"
        + _JSON_SCHEMA_INSTRUCTION
    )


def _filter_katex(text: str, validator: Callable[[str], Sequence[Any]] | None) -> bool:
    if not text.strip():
        return False
    if validator is None:
        return True
    return len(list(validator(text))) == 0


def synthesis_json_to_blocks(
    parsed: Mapping[str, Any],
    *,
    fallback_title: str,
    source_meta: Mapping[str, Any] | None = None,
    katex_validator: Callable[[str], Sequence[Any]] | None = None,
) -> tuple[str, str, tuple[ContentBlockDraft, ...]] | None:
    """Validate and map synthesized JSON into ordered Study Hub `ContentBlockDraft` items."""
    if not isinstance(parsed, Mapping):
        return None
    title = _clean_text(parsed.get("title") or fallback_title)[:500] or fallback_title[:500]
    summary_md = _clean_text(parsed.get("summary_md"))[:1000]
    if summary_md and not _filter_katex(summary_md, katex_validator):
        summary_md = ""

    raw_src = dict(source_meta) if source_meta else {}
    src_payload: dict[str, Any] = {**raw_src, "synthesized_by_ai": True} if raw_src else {"synthesized_by_ai": True}

    def mk_payload(**fields: Any) -> dict[str, Any]:
        return {k: v for k, v in fields.items() if v not in (None, "", [])} | {"source": dict(src_payload)}

    drafts: list[ContentBlockDraft] = []

    theory_md = _clean_text(parsed.get("theory_md"))
    if theory_md and _filter_katex(theory_md, katex_validator):
        drafts.append(
            ContentBlockDraft(
                block_order=len(drafts),
                block_type=ContentBlockType.THEORY_SUMMARY,
                payload_json=mk_payload(heading="Tóm tắt lý thuyết", text=theory_md),
            )
        )

    raw_formulas = parsed.get("formulas")
    if isinstance(raw_formulas, Sequence) and not isinstance(raw_formulas, (str, bytes)):
        valid_formulas: list[str] = []
        for item in raw_formulas[:MAX_FORMULAS]:
            expr = _SURROUNDING_DOLLARS.sub("", _clean_text(item)).strip()
            if not expr:
                continue
            wrapped = f"$${expr}$$"
            if _filter_katex(wrapped, katex_validator):
                valid_formulas.append(wrapped)
        if valid_formulas:
            drafts.append(
                ContentBlockDraft(
                    block_order=len(drafts),
                    block_type=ContentBlockType.FORMULA_BOX,
                    payload_json=mk_payload(heading="Công thức cần nhớ", text="\n".join(valid_formulas)),
                )
            )

    raw_steps = parsed.get("method_steps")
    if isinstance(raw_steps, Sequence) and not isinstance(raw_steps, (str, bytes)):
        clean_steps = [_STEP_PREFIX.sub("", _clean_text(s)) for s in raw_steps]
        clean_steps = [s for s in clean_steps if s and _filter_katex(s, katex_validator)]
        if clean_steps:
            numbered = "\n".join(f"{idx}. {step}" for idx, step in enumerate(clean_steps, start=1))
            drafts.append(
                ContentBlockDraft(
                    block_order=len(drafts),
                    block_type=ContentBlockType.METHOD_STEPS,
                    payload_json=mk_payload(heading="Phương pháp giải", text=numbered, steps=clean_steps),
                )
            )

    raw_tips = parsed.get("tips")
    if isinstance(raw_tips, Sequence) and not isinstance(raw_tips, (str, bytes)):
        clean_tips = [_clean_text(t).lstrip("-• ").strip() for t in raw_tips]
        clean_tips = [t for t in clean_tips if t and _filter_katex(t, katex_validator)]
        if clean_tips:
            drafts.append(
                ContentBlockDraft(
                    block_order=len(drafts),
                    block_type=ContentBlockType.TIP_WARNING,
                    payload_json=mk_payload(
                        heading="Lưu ý & bẫy thường gặp",
                        text="\n".join(f"- {t}" for t in clean_tips),
                    ),
                )
            )

    raw_examples = parsed.get("examples")
    if isinstance(raw_examples, Sequence) and not isinstance(raw_examples, (str, bytes)):
        ex_count = 0
        for ex in raw_examples:
            if ex_count >= MAX_EXAMPLES or not isinstance(ex, Mapping):
                continue
            prob = _clean_text(ex.get("problem_md") or ex.get("text"))
            sol = _clean_text(ex.get("solution_md") or ex.get("solution"))
            head = _clean_text(ex.get("heading")) or f"Ví dụ minh họa {ex_count + 1}"
            if not prob or not _filter_katex(prob, katex_validator):
                continue
            if sol and not _filter_katex(sol, katex_validator):
                sol = ""
            drafts.append(
                ContentBlockDraft(
                    block_order=len(drafts),
                    block_type=ContentBlockType.WORKED_EXAMPLE,
                    payload_json=mk_payload(heading=head[:180], text=prob, solution_md=sol),
                )
            )
            ex_count += 1

    total_chars = sum(
        len(str(b.payload_json.get("text") or "")) + len(str(b.payload_json.get("solution_md") or ""))
        for b in drafts
    )
    if len(drafts) < 2 or total_chars < MIN_TOTAL_TEXT_CHARS:
        return None
    if not summary_md:
        first_txt = str(drafts[0].payload_json.get("text") or title)
        summary_md = (first_txt[:420] + "…") if len(first_txt) > 420 else first_txt
    return title, summary_md, tuple(drafts)
