"""One study lesson per TOPIC of the taxonomy, built from the question bank.

Run: ``python scripts/generate_k12_study_lessons.py --offline-fallback``.

For every active ``TOPIC`` node that has published questions (its own or under it), a ``LESSON`` content item with the
five Study Hub blocks is created as a DRAFT through ``content.public.create_content_item``:

* ``THEORY_SUMMARY``  what the topic covers, with the levels and question types the bank holds for it;
* ``FORMULA_BOX``     the formulas the topic's questions use most (KaTeX-checked);
* ``METHOD_STEPS``    a method for the dominant question type;
* ``WORKED_EXAMPLE``  an example in the style of the bank;
* ``TIP_WARNING``     the usual traps of these question types.

Each version is validated by the B02 Block Studio (``authoring.public.validate_content_version``) before it is
stored; a formula KaTeX refuses is dropped, a lesson that still fails is skipped and reported.

Safety rules:

* only PUBLISHED questions of the target tenant or of ``SYSTEM_PUBLIC`` are read, and never their answers or
  rationales: a lesson is public material and must not give away the key of a question used in a paper
  (Zero Answer Leak). The offline example therefore shows the question and the method, not its answer;
* with an LLM key (``gemini_api_key(s)`` / Groq / OpenRouter, through ``app.infrastructure.ai_solver``) the text is
  written by the model, which is asked for a NEW example of its own, solved step by step;
* lessons are created DRAFT with ``rights_status = PENDING_REVIEW``: a human reviews and publishes them (A09).

Idempotent: the slug is ``bai-hoc-<topic code>``; a topic whose lesson exists is skipped. ``--dry-run`` builds and
validates everything inside a transaction that is rolled back.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.modules.authoring.public import (  # noqa: E402
    collect_asset_references,
    load_asset_catalog,
    materialize_version_blocks,
    validate_content_version,
)
from app.modules.content.public import (  # noqa: E402
    ContentBlockDraft,
    ContentBlockType,
    ContentConflictError,
    ContentType,
    ContentVersionState,
    blocks_from_json,
    create_content_item,
    create_next_version,
    get_content_version,
    publish_version,
)
from app.modules.review.public import create_review_task, decide_review_task  # noqa: E402
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID  # noqa: E402
from app.platform.tenancy import DbRole, tenant_transaction  # noqa: E402
from scripts.k12_chapter_formulas import CHAPTER_FORMULAS  # noqa: E402

SLUG_PREFIX = "bai-hoc-"
CORRELATION = "generate-k12-lessons"
MIN_AUDIT_REASON = 10
MAX_AUDIT_REASON = 500
AUTHOR_ROLES = ("CONTENT_AUTHOR", "TENANT_ADMIN", "ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN")
SAMPLE_QUESTIONS = 40
MAX_FORMULAS = 4
LEVELS = {"NB": "Nhận biết", "TH": "Thông hiểu", "VD": "Vận dụng", "VDC": "Vận dụng cao"}
TYPES = {
    "SINGLE_CHOICE": "trắc nghiệm 4 lựa chọn",
    "MULTIPLE_SELECT": "trắc nghiệm nhiều đáp án",
    "CLUSTER_TRUE_FALSE": "đúng/sai (4 ý a–d)",
    "SHORT_NUMERIC": "trả lời ngắn (điền số)",
    "ESSAY": "tự luận",
    "GROUP_STEM": "chùm câu hỏi chung đề dẫn",
}
METHODS = {
    "SINGLE_CHOICE": [
        "Đọc kỹ đề, gạch chân dữ kiện và điều cần tìm.",
        "Xác định kiến thức của chủ đề được hỏi tới và viết công thức liên quan.",
        "Tính toán hoặc lập luận ra kết quả trước khi nhìn các phương án.",
        "So sánh kết quả với các phương án; loại trừ phương án sai đơn vị, sai dấu.",
        "Kiểm tra lại bằng cách thay ngược hoặc ước lượng nhanh.",
    ],
    "CLUSTER_TRUE_FALSE": [
        "Đọc đề dẫn chung, tóm tắt dữ kiện dùng cho cả 4 ý.",
        "Xét từng ý a), b), c), d) độc lập; ý sau có thể dùng kết quả ý trước.",
        "Với mỗi ý, tính hoặc chứng minh rồi kết luận Đúng hay Sai, không đoán.",
        "Chú ý các từ khóa “luôn”, “chỉ”, “tối đa”, “nhỏ nhất” và yêu cầu làm tròn.",
    ],
    "SHORT_NUMERIC": [
        "Tóm tắt dữ kiện, đổi về cùng đơn vị.",
        "Viết công thức hoặc lập phương trình theo yêu cầu của đề.",
        "Tính ra giá trị số; giữ nhiều chữ số ở các bước trung gian.",
        "Làm tròn đúng theo yêu cầu (hàng phần mười, phần trăm…) ở bước cuối.",
        "Ghi đáp số tối đa 4 ký tự (kể cả dấu “-” và dấu phẩy).",
    ],
    "ESSAY": [
        "Phân tích đề: dữ kiện, yêu cầu, kiến thức liên quan.",
        "Trình bày lời giải theo từng bước, có lập luận cho mỗi bước.",
        "Kết luận rõ ràng và kiểm tra lại điều kiện của bài toán.",
    ],
}
TIPS = {
    "SINGLE_CHOICE": "Phương án nhiễu thường là kết quả của lỗi sai dấu, nhầm đơn vị hoặc quên điều kiện xác định.",
    "CLUSTER_TRUE_FALSE": "Mỗi ý chấm riêng: đúng 1 ý được 0,1 điểm, 2 ý 0,25, 3 ý 0,5, cả 4 ý mới được 1 điểm.",
    "SHORT_NUMERIC": "Ô đáp án chỉ có 4 ký tự: làm tròn đúng chỗ và đừng quên dấu “-” của số âm.",
    "ESSAY": "Thiếu lập luận ở một bước có thể mất điểm cả phần sau: viết đủ ý, không nhảy bước.",
}
_MATH = re.compile(r"\$([^$]{3,120})\$")
_WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
_STOP = frozenset("trong những được không theo của các cho biết rằng thì giá trị bằng nào sau đây hàm số tính".split())


class _DryRun(Exception):
    pass


@dataclass
class Topic:
    id: uuid.UUID
    code: str
    path: str
    name: str
    subject: str
    question_count: int


@dataclass
class SampleQuestion:
    stem: str
    item_type: str
    level: str | None
    options: list[str]
    # what the lesson's publication is judged on (`sources_problem`): empty when not read
    rights: str = ""
    verification: str = ""
    tier: str = ""


# --- reading the bank (never an answer) ------------------------------------------------------------------------------

TOPICS_SQL = """
SELECT t.id, t.code, t.code_path::text, COALESCE(tv.name, t.code) AS name,
       COALESCE((SELECT COALESCE(sv.name, s.code) FROM taxonomy_nodes s
                 LEFT JOIN taxonomy_node_versions sv
                   ON sv.taxonomy_node_id = s.id AND sv.version_no = s.current_version_no
                 WHERE s.code_path = subltree(t.code_path, 0, 1) LIMIT 1), '') AS subject,
       count(DISTINCT q.id) AS questions
FROM taxonomy_nodes t
LEFT JOIN taxonomy_node_versions tv ON tv.taxonomy_node_id = t.id AND tv.version_no = t.current_version_no
JOIN taxonomy_nodes n ON n.code_path <@ t.code_path
JOIN questions q ON q.primary_taxonomy_node_id = n.id AND q.publication_status = 'PUBLISHED'
     AND (q.tenant_id = :tenant OR q.visibility_scope = 'SYSTEM_PUBLIC')
WHERE t.node_type = 'TOPIC' AND t.is_active
GROUP BY t.id, t.code, t.code_path, tv.name
HAVING count(DISTINCT q.id) >= :min_questions
ORDER BY count(DISTINCT q.id) DESC, t.code
"""
SAMPLES_SQL = """
SELECT v.stem_json, q.item_type, q.difficulty_level, v.options_json, q.rights_status, q.verification_status,
       q.access_tier
FROM questions q
JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id AND n.code_path <@ CAST(:path AS ltree)
JOIN question_versions v ON v.id = q.current_version_id
WHERE q.publication_status = 'PUBLISHED' AND (q.tenant_id = :tenant OR q.visibility_scope = 'SYSTEM_PUBLIC')
ORDER BY q.created_at DESC
LIMIT :n
"""


def _stem_text(stem: Any) -> str:
    if isinstance(stem, dict):
        for key in ("text", "markdown", "stem_md", "content"):
            if isinstance(stem.get(key), str):
                return stem[key].strip()
    return str(stem or "").strip()


def _option_texts(options: Any) -> list[str]:
    out = []
    for o in options if isinstance(options, list) else []:
        if isinstance(o, dict):
            value = o.get("text") or o.get("content") or ""
            out.append(_stem_text(value) if isinstance(value, dict) else str(value).strip())
    return [o for o in out if o]


async def read_topics(
    session: AsyncSession, tenant: uuid.UUID, *, min_questions: int, limit: int | None
) -> list[Topic]:
    rows = (await session.execute(text(TOPICS_SQL), {"tenant": tenant, "min_questions": min_questions})).all()
    topics = [Topic(r[0], r[1], r[2], r[3], r[4], int(r[5])) for r in rows]
    return topics[:limit] if limit else topics


async def read_samples(session: AsyncSession, tenant: uuid.UUID, topic: Topic) -> list[SampleQuestion]:
    params = {"tenant": tenant, "path": topic.path, "n": SAMPLE_QUESTIONS}
    rows = (await session.execute(text(SAMPLES_SQL), params)).all()
    return [
        SampleQuestion(
            stem=_stem_text(stem),
            item_type=item_type,
            level=level,
            options=_option_texts(options),
            rights=rights,
            verification=verification,
            tier=tier,
        )
        for stem, item_type, level, options, rights, verification, tier in rows
        if _stem_text(stem)
    ]


# --- the offline lesson ----------------------------------------------------------------------------------------------


_GENERIC_CODE = re.compile(r"c\d+")  # "c1": the chapter code repeats in every book, the book is in the path
_BOOK_LABELS = {"toan": "Toán", "vat_li": "Vật lí", "hoa_hoc": "Hóa học", "sinh_hoc": "Sinh học"}


def book_label(path: str) -> str | None:
    """`k12.math.toan_10.c1` -> "Toán 10" (the book a chapter code belongs to), or None when the path has no book."""
    parts = path.lower().split(".")
    if len(parts) < 2:
        return None
    match = re.fullmatch(r"([a-z_]+?)_(\d{1,2})", parts[-2])
    if match is None or match.group(1) not in _BOOK_LABELS:
        return None
    return f"{_BOOK_LABELS[match.group(1)]} {match.group(2)}"


def slug_for(topic_code: str, path: str | None = None) -> str:
    # a chapter code ("c1") is the same in every book: qualify it with the book of its path
    if path and _GENERIC_CODE.fullmatch(topic_code.lower()) and len(path.split(".")) >= 2:
        topic_code = f"{path.split('.')[-2]}-{topic_code}"
    # "đ" has no decomposition: it must become "d" before the accents are dropped, or it is lost
    plain = topic_code.replace("đ", "d").replace("Đ", "D")
    ascii_code = unicodedata.normalize("NFKD", plain).encode("ascii", "ignore").decode("ascii").lower()
    body = re.sub(r"[^a-z0-9]+", "-", ascii_code).strip("-") or "chu-de"
    return (SLUG_PREFIX + body)[:255].rstrip("-")


def common_formulas(samples: list[SampleQuestion]) -> list[str]:
    counted: Counter[str] = Counter()
    for s in samples:
        for found in _MATH.findall(s.stem):
            formula = found.strip()
            if "=" in formula and not formula.endswith("="):
                counted[formula] += 1
    return [f for f, _ in counted.most_common(MAX_FORMULAS)]


def key_terms(samples: list[SampleQuestion], topic: Topic) -> list[str]:
    own = {w.casefold() for w in _WORD.findall(topic.name)}
    words = Counter(
        w.casefold()
        for s in samples
        for w in _WORD.findall(_MATH.sub(" ", s.stem))
        if w.casefold() not in _STOP and w.casefold() not in own
    )
    return [w for w, n in words.most_common(8) if n >= 2]


def _block(kind: str, title: str, **payload: Any) -> dict[str, Any]:
    """One Study Hub block, with the keys the lesson page reads (`title`, `markdown`, `steps`, `solution_md`)."""
    return {"block_type": kind, "payload_json": {"title": title, **payload}}


def offline_lesson(topic: Topic, samples: list[SampleQuestion]) -> list[dict[str, Any]]:
    types = Counter(s.item_type for s in samples)
    levels = Counter(s.level for s in samples if s.level)
    main_type = types.most_common(1)[0][0] if types else "SINGLE_CHOICE"
    subject = f" (môn {topic.subject})" if topic.subject else ""
    level_text = ", ".join(f"{LEVELS.get(k, k)}: {n}" for k, n in levels.most_common()) or "chưa phân loại"
    type_text = ", ".join(f"{TYPES.get(k, k)}: {n}" for k, n in types.most_common())
    terms = key_terms(samples, topic)
    theory = [
        f"Chủ đề **{topic.name}**{subject}.",
        f"Ngân hàng H2Edu có {topic.question_count} câu đã duyệt cho chủ đề này. Mức độ: {level_text}. "
        f"Dạng câu: {type_text}.",
    ]
    if terms:
        theory.append("Các khái niệm hay gặp trong đề: " + ", ".join(terms) + ".")
    formulas = list(CHAPTER_FORMULAS.get(topic.path, ())) or common_formulas(samples)  # a chapter's own, if any
    formula_md = (
        "\n".join(f"$${f}$$" for f in formulas)
        if formulas
        else f"Ôn lại các định nghĩa, công thức và đơn vị của chủ đề {topic.name} trước khi luyện đề."
    )
    example = next(
        (s for s in samples if s.item_type == main_type and s.level in ("TH", "VD") and len(s.stem) <= 600),
        next((s for s in samples if len(s.stem) <= 600), samples[0] if samples else None),
    )
    example_md = "Chưa có câu mẫu."
    if example is not None:
        example_md = f"**Đề:** {example.stem}"
        if example.options:
            example_md += "\n\n" + "\n".join(f"{'ABCDEF'[i]}. {o}" for i, o in enumerate(example.options[:6]))
    tips = [TIPS[t] for t, _ in types.most_common() if t in TIPS]
    if levels.get("VDC", 0) + levels.get("VD", 0) > len(samples) / 2:
        tips.append("Chủ đề có nhiều câu vận dụng: luyện thêm các bài nhiều bước, đừng chỉ học thuộc công thức.")
    steps = METHODS.get(main_type, METHODS["SINGLE_CHOICE"])
    return [
        _block("THEORY_SUMMARY", "Tóm tắt lý thuyết", markdown="\n\n".join(theory)),
        _block("FORMULA_BOX", "Công thức cần nhớ", markdown=formula_md),
        _block("METHOD_STEPS", f"Phương pháp làm dạng {TYPES.get(main_type, main_type)}", steps=steps),
        _block("WORKED_EXAMPLE", "Ví dụ minh họa", markdown=example_md, steps=steps[:3]),
        _block("TIP_WARNING", "Lưu ý & bẫy thường gặp", markdown="\n".join(f"- {t}" for t in tips) or "-"),
    ]


# --- the LLM lesson (optional) ---------------------------------------------------------------------------------------

LLM_PROMPT = """Bạn là giáo viên giỏi THPT Việt Nam. Viết một bài học ngắn cho chủ đề "{topic}"{subject}, dựa trên phong
cách các câu hỏi mẫu dưới đây (chỉ để tham khảo dạng bài, KHÔNG giải lại chúng và KHÔNG chép chúng).

Câu hỏi mẫu:
{samples}

Trả về DUY NHẤT một JSON:
{{"theory_md": "tóm tắt lý thuyết (Markdown, 5-10 câu)",
  "formulas": ["công thức LaTeX không có dấu $", "..."],
  "method_steps": ["bước 1", "bước 2", "..."],
  "example_md": "một ví dụ MỚI do bạn tự đặt, cùng dạng với câu mẫu",
  "example_solution_md": "lời giải từng bước của ví dụ mới đó",
  "tips": ["lưu ý / bẫy thường gặp", "..."]}}
Công thức trong Markdown đặt trong $...$."""


async def llm_lesson(topic: Topic, samples: list[SampleQuestion]) -> list[dict[str, Any]] | None:
    """The lesson written by the configured model, or None (no key, no answer, or a malformed one)."""
    from app.infrastructure.ai_solver import AiSolver

    solver = AiSolver()
    if not solver.has_provider:
        return None
    shown = "\n".join(f"- {s.stem[:400]}" for s in samples[:6])
    prompt = LLM_PROMPT.format(
        topic=topic.name, subject=f" (môn {topic.subject})" if topic.subject else "", samples=shown
    )
    try:
        parsed, _model = await solver._ask(prompt)  # noqa: SLF001 - the shared solver's JSON call, no public wrapper yet
    except Exception:  # noqa: BLE001 - every provider failed: the caller decides on the offline fallback
        return None
    if not isinstance(parsed, dict) or not str(parsed.get("theory_md") or "").strip():
        return None

    def strings(key: str) -> list[str]:
        value = parsed.get(key)
        return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []

    formulas = strings("formulas")[:MAX_FORMULAS]
    tips = "\n".join(f"- {t}" for t in strings("tips")) or "-"
    return [
        _block("THEORY_SUMMARY", "Tóm tắt lý thuyết", markdown=str(parsed["theory_md"])),
        _block("FORMULA_BOX", "Công thức cần nhớ", markdown="\n".join(f"$${f}$$" for f in formulas) or "-"),
        _block("METHOD_STEPS", "Phương pháp", steps=strings("method_steps") or ["-"]),
        _block(
            "WORKED_EXAMPLE",
            "Ví dụ minh họa",
            markdown=str(parsed.get("example_md") or "-"),
            solution_md=str(parsed.get("example_solution_md") or ""),
        ),
        _block("TIP_WARNING", "Lưu ý & bẫy thường gặp", markdown=tips),
    ]


# --- validation and storage ------------------------------------------------------------------------------------------


def to_drafts(blocks: list[dict[str, Any]]) -> tuple[ContentBlockDraft, ...]:
    return tuple(
        ContentBlockDraft(block_order=i, block_type=ContentBlockType(b["block_type"]), payload_json=b["payload_json"])
        for i, b in enumerate(blocks)
    )


def validate(title: str, tenant: uuid.UUID, blocks: list[dict[str, Any]]) -> list[str]:
    state = ContentVersionState(
        content_item_id=str(uuid.uuid4()),
        tenant_id=str(tenant),
        content_type=ContentType("LESSON"),
        version_no=1,
        title=title,
        summary_md="",
        blocks=to_drafts(blocks),
    )
    report = validate_content_version(state, asset_catalog={})
    return [] if report.valid and not report.issues else [f"{i.block_order}:{i.code}" for i in report.issues]


def repaired(title: str, tenant: uuid.UUID, blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Drop the formulas KaTeX refuses, then any block that still fails; the issues left are returned."""
    issues = validate(title, tenant, blocks)
    if not issues:
        return blocks, []
    formula = next((b for b in blocks if b["block_type"] == "FORMULA_BOX"), None)
    if formula is not None:
        lines = [ln for ln in str(formula["payload_json"].get("markdown") or "").splitlines() if ln.strip()]
        kept = [ln for ln in lines if not validate(title, tenant, [{**formula, "payload_json": {"markdown": ln}}])]
        formula["payload_json"] = {**formula["payload_json"], "markdown": "\n".join(kept) or "-"}
    blocks = [b for b in blocks if not validate(title, tenant, [b])]
    return blocks, validate(title, tenant, blocks)


async def find_author(session: AsyncSession, tenant: uuid.UUID) -> uuid.UUID | None:
    return await session.scalar(
        text(
            "SELECT user_id FROM memberships WHERE tenant_id = :t AND roles && CAST(:r AS varchar[]) "
            "ORDER BY created_at LIMIT 1"
        ),
        {"t": tenant, "r": list(AUTHOR_ROLES)},
    )


async def resolve_tenant(slug: str | None) -> uuid.UUID | None:
    if not slug:
        return SYSTEM_PUBLIC_TENANT_ID
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        return await session.scalar(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug})


# --- publishing (opt-in): offline lessons whose every source question is ours, checked and free -------------------


def sources_problem(samples: list[SampleQuestion]) -> str | None:
    """Why a lesson may not be published, or None. It quotes and counts the questions it was built from, so each of
    them must be OWNED (H2Edu's own), VERIFIED by a review and FREE (a free public lesson never quotes a paid
    question). One that is not (ALLOWED_DERIVATIVE crawled material, a paid HSG question) keeps the lesson a DRAFT."""
    if not samples:
        return "NO_SOURCES"
    bad = [s for s in samples if (s.rights, s.verification, s.tier) != ("OWNED", "VERIFIED", "FREE")]
    return f"SOURCES_NOT_OWNED_VERIFIED_FREE:{len(bad)}_OF_{len(samples)}" if bad else None


async def publish_owned_lesson(
    session: AsyncSession, *, tenant: uuid.UUID, item_id: uuid.UUID, version_id: uuid.UUID, publisher: uuid.UUID,
    audit_reason: str,
) -> None:  # fmt: skip
    """The ordinary publish of one lesson (B02 validation, blocks as rows, the freeze), preceded by what the gate
    needs: a review decision on the version that carries the operator's `audit_reason` (the audit record), then the
    VERIFIED / OWNED statuses it stands for. Any failure raises: the caller's savepoint leaves the lesson a DRAFT."""
    task = await create_review_task(
        session, tenant_id=tenant, entity_type="CONTENT_VERSION", entity_id=version_id,
        queue_name="lesson-owned-sources",
    )  # fmt: skip
    await decide_review_task(
        session, task.id, tenant_id=tenant, reviewer_id=publisher, decision="APPROVE", reason=audit_reason
    )
    await session.execute(
        text("UPDATE content_items SET verification_status = 'VERIFIED', rights_status = 'OWNED' WHERE id = :i"),
        {"i": item_id},
    )
    existing = await get_content_version(session, version_id)
    if existing is None:
        raise LookupError("content version not found")
    blocks = blocks_from_json(existing.blocks)
    catalog = await load_asset_catalog(session, collect_asset_references(blocks))

    def validator(state: ContentVersionState) -> Any:
        return validate_content_version(state, asset_catalog=catalog)

    own = [uuid.UUID(k) for k, entry in catalog.items() if entry.tenant_id == str(tenant)]
    await materialize_version_blocks(session, tenant_id=tenant, version_id=existing.id, blocks=blocks)
    await publish_version(
        session, version_id, published_by=publisher, validator=validator, own_asset_ids=own, correlation_id=CORRELATION
    )


def _reason(exc: Exception) -> str:
    codes = getattr(exc, "codes", None)
    code = getattr(exc, "code", None)
    label = type(exc).__name__ + (f":{','.join(codes)}" if codes else f":{code}" if code else "")
    return f"{label} {str(exc)[:200]}".strip()


def check_args(args: argparse.Namespace) -> str | None:
    """The reason the options cannot be run, or None. `--publish-owned` is a decision of the operator and says so."""
    if (args.limit_topics is not None and args.limit_topics < 1) or args.min_questions < 1:
        return "--limit-topics and --min-questions must be >= 1"
    if args.refresh_k12 and not args.publish_owned:
        return "--refresh-k12 publishes new versions: it needs --publish-owned (and --offline, --audit-reason)"
    if not args.publish_owned:
        return None
    reason = (args.audit_reason or "").strip()
    if not MIN_AUDIT_REASON <= len(reason) <= MAX_AUDIT_REASON:
        return (
            f"--publish-owned needs --audit-reason ({MIN_AUDIT_REASON}-{MAX_AUDIT_REASON} characters): "
            "who decided, why this is H2Edu's own material"
        )
    if args.tenant:
        return "--publish-owned publishes SYSTEM_PUBLIC lessons: run it without --tenant"
    if not args.offline:
        return "--publish-owned needs --offline: only the template lessons, never a model's text, are published"
    return None


# --- a new version of the chapter lessons already published (formulas of the chapter, current counts) -----------------


def _signature(blocks: list[tuple[str, Any]]) -> list[tuple[str, str]]:
    return [(kind, json.dumps(payload, sort_keys=True, ensure_ascii=False)) for kind, payload in blocks]


async def refresh_k12_lessons(args: argparse.Namespace) -> dict[str, Any]:
    """For each published offline lesson of a `k12.*` topic whose freshly built blocks differ from the published ones
    (the chapter's own formulas, the question counts), fork the next version and publish it the same way
    (`publish_owned_lesson`: a review decision carrying the audit reason, B02 validation, the freeze). A lesson that
    is unchanged, or whose sources are no longer all OWNED, VERIFIED and FREE, is left as it is.
    `--dry-run` rolls back."""
    tenant = SYSTEM_PUBLIC_TENANT_ID
    report: dict[str, Any] = {
        "dry_run": args.dry_run,
        "mode": "refresh-k12",
        "started_at": datetime.now(UTC).isoformat(),
    }
    if problem := check_args(args):
        report["error"] = problem
        return report
    refreshed: list[dict[str, Any]] = []
    unchanged: list[str] = []
    blocked: list[dict[str, Any]] = []
    try:
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            author = args.publisher_user_id
            if author is None:
                report["error"] = "--refresh-k12 needs --publisher-user-id"
                return report
            topics = [t for t in await read_topics(session, tenant, min_questions=args.min_questions, limit=None)
                      if t.path.startswith("k12.")]  # fmt: skip
            for topic in topics:
                slug = slug_for(topic.code, topic.path)
                row = (
                    await session.execute(
                        text(
                            "SELECT id, current_version_id FROM content_items WHERE tenant_id = :t AND slug = :s "
                            "AND publication_status = 'PUBLISHED'"
                        ),
                        {"t": tenant, "s": slug},
                    )
                ).first()
                if row is None:
                    blocked.append({"slug": slug, "reason": "NO_PUBLISHED_LESSON"})
                    continue
                samples = await read_samples(session, tenant, topic)
                if problem := sources_problem(samples):
                    blocked.append({"slug": slug, "reason": problem})
                    continue
                book = book_label(topic.path)
                title = (f"Bài học {book}: {topic.name}" if book else f"Bài học: {topic.name}")[:500]
                blocks, issues = repaired(title, tenant, offline_lesson(topic, samples))
                if issues or len(blocks) < 3:
                    blocked.append({"slug": slug, "reason": "VALIDATION", "issues": issues})
                    continue
                current = await get_content_version(session, row.current_version_id)
                published = [(str(b.block_type.value), b.payload_json) for b in blocks_from_json(current.blocks)]
                if _signature(published) == _signature([(b["block_type"], b["payload_json"]) for b in blocks]):
                    unchanged.append(slug)
                    continue
                try:
                    async with session.begin_nested():
                        version = await create_next_version(
                            session, row.id, created_by=author, title=title, blocks=to_drafts(blocks)
                        )
                        await publish_owned_lesson(
                            session, tenant=tenant, item_id=row.id, version_id=version.id, publisher=author,
                            audit_reason=args.audit_reason.strip(),
                        )  # fmt: skip
                    refreshed.append(
                        {"slug": slug, "version_no": version.version_no, "questions": topic.question_count}
                    )
                except Exception as exc:  # noqa: BLE001 - one lesson that cannot be refreshed keeps its version
                    blocked.append({"slug": slug, "reason": _reason(exc)})
            if args.dry_run:
                raise _DryRun
    except _DryRun:
        pass
    report.update(
        refreshed=refreshed, unchanged=unchanged, blocked=blocked, audit_reason=args.audit_reason.strip(),
        finished_at=datetime.now(UTC).isoformat(),
    )  # fmt: skip
    return report


async def generate(args: argparse.Namespace) -> dict[str, Any]:
    if args.refresh_k12:
        return await refresh_k12_lessons(args)
    tenant = await resolve_tenant(args.tenant)
    report: dict[str, Any] = {
        "dry_run": args.dry_run,
        "tenant": args.tenant or "SYSTEM_PUBLIC",
        "started_at": datetime.now(UTC).isoformat(),
    }
    if problem := check_args(args):
        report["error"] = problem
        return report
    if tenant is None:
        report["error"] = f"tenant {args.tenant!r} does not exist"
        return report
    scope = "SYSTEM_PUBLIC" if tenant == SYSTEM_PUBLIC_TENANT_ID else "TENANT_PRIVATE"
    created: list[dict[str, Any]] = []
    existing: list[str] = []
    skipped: list[dict[str, Any]] = []
    published: list[dict[str, Any]] = []
    publish_blocked: list[dict[str, Any]] = []
    modes: Counter[str] = Counter()
    try:
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            author = args.publisher_user_id or await find_author(session, tenant)
            if args.publish_owned and author is None:
                report["error"] = "no publisher: the system tenant has no author, pass --publisher-user-id"
                return report
            topics = await read_topics(session, tenant, min_questions=args.min_questions, limit=args.limit_topics)
            report["topics_found"] = len(topics)
            taken = set(
                (
                    await session.execute(
                        text("SELECT slug FROM content_items WHERE tenant_id = :t AND slug LIKE :p"),
                        {"t": tenant, "p": SLUG_PREFIX + "%"},
                    )
                ).scalars()
            )
            for topic in topics:
                slug = slug_for(topic.code, topic.path)
                if slug in taken:
                    existing.append(slug)
                    continue
                samples = await read_samples(session, tenant, topic)
                blocks = None if args.offline else await llm_lesson(topic, samples)
                mode = "llm"
                if blocks is None:
                    if not args.offline and not args.offline_fallback:
                        skipped.append({"slug": slug, "reason": "NO_LLM_ANSWER (use --offline-fallback)"})
                        continue
                    blocks, mode = offline_lesson(topic, samples), "offline"
                book = book_label(topic.path)  # "Chương 1" exists in every book: the title says which
                title = (f"Bài học {book}: {topic.name}" if book else f"Bài học: {topic.name}")[:500]
                blocks, issues = repaired(title, tenant, blocks)
                if issues or len(blocks) < 3:
                    skipped.append({"slug": slug, "reason": "VALIDATION", "issues": issues, "blocks": len(blocks)})
                    continue
                try:
                    async with session.begin_nested():
                        item, version = await create_content_item(
                            session,
                            tenant_id=tenant,
                            created_by=author,  # type: ignore[arg-type]  # None when the tenant has no author
                            content_type="LESSON",
                            slug=slug,
                            title=title,
                            summary_md=f"Bài học tổng hợp chủ đề {topic.name} từ ngân hàng câu hỏi H2Edu.",
                            blocks=to_drafts(blocks),
                            primary_taxonomy_node_id=topic.id,
                            visibility_scope=scope,
                        )
                except ContentConflictError:
                    existing.append(slug)
                    continue
                taken.add(slug)
                modes[mode] += 1
                created.append(
                    {"slug": slug, "topic": topic.name, "questions": topic.question_count, "mode": mode,
                     "blocks": [b["block_type"] for b in blocks], "content_item_id": str(item.id),
                     "version_id": str(version.id)}
                )  # fmt: skip
                if args.publish_owned:
                    blocked = None if mode == "offline" else "NOT_OFFLINE_LESSON"
                    blocked = blocked or sources_problem(samples)
                    if blocked is None:
                        try:
                            async with session.begin_nested():
                                await publish_owned_lesson(
                                    session, tenant=tenant, item_id=item.id, version_id=version.id,
                                    publisher=author, audit_reason=args.audit_reason.strip(),
                                )  # fmt: skip
                        except Exception as exc:  # noqa: BLE001 - one lesson that cannot publish stays a DRAFT
                            blocked = _reason(exc)
                    if blocked is None:
                        published.append({"slug": slug, "content_item_id": str(item.id), "access_tier": "FREE"})
                    else:
                        publish_blocked.append({"slug": slug, "reason": blocked})
            if args.dry_run:
                raise _DryRun
    except _DryRun:
        pass
    report.update(
        created=created, already_there=existing, skipped=skipped, modes=dict(modes),
        finished_at=datetime.now(UTC).isoformat(),
        note="lessons are DRAFT + PENDING_REVIEW: review them, clear their rights, then publish",
    )  # fmt: skip
    if args.publish_owned:
        report.update(
            published=published, publish_blocked=publish_blocked, audit_reason=args.audit_reason.strip(),
            note="lessons built only from OWNED, VERIFIED, FREE questions were published; the others are DRAFTs",
        )  # fmt: skip
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="One five-block study lesson per taxonomy TOPIC, from the question bank.")
    p.add_argument("--dry-run", action="store_true", help="build and validate, then roll everything back")
    p.add_argument("--limit-topics", type=int, default=None, help="at most this many topics (most questions first)")
    p.add_argument("--min-questions", type=int, default=3, help="a topic needs at least this many published questions")
    p.add_argument("--offline", action="store_true", help="never call an LLM: template lessons only")
    p.add_argument(
        "--offline-fallback", action="store_true", help="use the template when no LLM key is set or the model fails"
    )
    p.add_argument("--tenant", help="tenant slug (default: the system tenant, lessons SYSTEM_PUBLIC)")
    p.add_argument(
        "--publish-owned", action="store_true",
        help="also publish (FREE, SYSTEM_PUBLIC) the --offline lessons whose every source question is OWNED, VERIFIED "
        "and FREE; needs --audit-reason; the others stay DRAFT",
    )  # fmt: skip
    p.add_argument("--audit-reason", help="--publish-owned: who decided and why (recorded as a review decision)")
    p.add_argument(
        "--publisher-user-id", type=uuid.UUID, default=None,
        help="the existing user who publishes and is named in the publication log (default: an author of the tenant)",
    )  # fmt: skip
    p.add_argument(
        "--refresh-k12", action="store_true",
        help="with --publish-owned --offline: a new version of each published k12.* lesson whose blocks changed "
        "(chapter formulas, question counts)",
    )  # fmt: skip
    p.add_argument("--json-out", help="also write the report to this JSON file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if problem := check_args(args):  # nothing has touched the database yet
        print(problem, file=sys.stderr)
        return 2
    report = asyncio.run(generate(args))
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out:
        Path(args.json_out).write_text(payload, encoding="utf-8")
    print(payload)
    return 1 if "error" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
