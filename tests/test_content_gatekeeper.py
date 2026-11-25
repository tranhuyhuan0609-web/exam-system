"""Content Gatekeeper: DRAFT lessons with cleared rights are checked (rights, topic, length, core block, B02/KaTeX,
OLE math, raw leftovers) and published automatically when every check passes; the rest stay DRAFT with reasons."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.content.public import ContentBlockDraft, ContentBlockType, create_content_item
from app.modules.quality.public import evaluate_and_publish_content, evaluate_content_draft, run_content_gate_batch
from app.modules.taxonomy.public import create_taxonomy_node
from app.platform.models import Tenant
from app.platform.tenancy import DbRole, tenant_transaction

THEORY_TEXT = (
    "Định nghĩa: với $a>0$, $a\\neq 1$ và $b>0$, lôgarit cơ số $a$ của $b$ là số $x$ thỏa mãn $a^x = b$. "
    "Tính chất: $\\log_a (bc) = \\log_a b + \\log_a c$ và $\\log_a \\frac{b}{c} = \\log_a b - \\log_a c$. "
    "Công thức đổi cơ số $\\log_a b = \\frac{\\log_c b}{\\log_c a}$ với $c>0$, $c\\neq 1$."
)


def run(coro):
    return asyncio.run(coro)


def _blocks(*items: tuple[str, dict]) -> list[ContentBlockDraft]:
    return [ContentBlockDraft(i, ContentBlockType(t), p) for i, (t, p) in enumerate(items)]


GOOD = _blocks(
    ("THEORY_SUMMARY", {"heading": "Tóm tắt lý thuyết", "text": THEORY_TEXT}),
    ("FORMULA_BOX", {"heading": "Công thức", "text": "$$\\log_a a = 1, \\; \\log_a 1 = 0$$"}),
)


@pytest.fixture
def world() -> dict:
    async def create():
        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            tenant = Tenant(slug=f"gate-{suffix}", name="Gate")
            session.add(tenant)
            await session.flush()
            actor = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
        async with tenant_transaction(tenant.id, role=DbRole.APP_RW) as session:
            node, _ = await create_taxonomy_node(
                session, tenant_id=tenant.id, node_type="SUBJECT", code=f"gate_{suffix}", name="Toán",
                parent_id=None, code_path=f"k12.gate{suffix}",
            )  # fmt: skip
        return {"tenant": tenant.id, "actor": actor, "node": node.id, "suffix": suffix}

    return run(create())


def _make(world, slug, *, blocks=GOOD, rights="OWNED", node=True, title="Lôgarit"):
    async def create():
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            item, _ = await create_content_item(
                session, tenant_id=world["tenant"], created_by=world["actor"], content_type="LESSON",
                slug=f"{slug}-{world['suffix']}", title=title, blocks=blocks, rights_status=rights,
                primary_taxonomy_node_id=world["node"] if node else None,
            )  # fmt: skip
            return item.id

    return run(create())


async def _row(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).one()


def _state(item_id):
    return run(_row(
        "SELECT publication_status, verification_status, visibility_scope, access_tier, current_version_id, "
        "(SELECT count(*) FROM content_versions WHERE content_item_id = :i) AS versions FROM content_items "
        "WHERE id = :i", i=item_id,
    ))  # fmt: skip


def _evaluate(world, item_id, *, dry_run=False):
    async def go():
        async with tenant_transaction(world["tenant"], role=DbRole.APP_RW) as session:
            return await evaluate_and_publish_content(
                session, content_item_id=item_id, actor_id=world["actor"], dry_run=dry_run
            )

    return run(go())


def test_cleared_lessons_are_published_verified_and_tenant_private_with_an_outbox_event(world):
    owned = _make(world, "owned")
    derived = _make(world, "derived", rights="ALLOWED_DERIVATIVE")

    report = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"], limit=50))
    by_id = {o.content_item_id: o for o in report.outcomes}
    assert {by_id[owned].verdict, by_id[derived].verdict} == {"PUBLISHED"}, [o.as_dict() for o in report.outcomes]
    assert report.published == 2 and report.blocked == 0 and report.errors == 0

    for item_id in (owned, derived):
        pub, ver, scope, tier, current, versions = _state(item_id)
        # a school's lesson stays TENANT_PRIVATE: only the system tenant's material is SYSTEM_PUBLIC under RLS
        assert (pub, ver, scope, tier, versions) == ("PUBLISHED", "VERIFIED", "TENANT_PRIVATE", "FREE", 1)
        assert current == by_id[item_id].version_id
        frozen = run(_row("SELECT status, is_immutable FROM content_versions WHERE id = :v", v=current))
        assert tuple(frozen) == ("PUBLISHED", True)
        events = run(_row(
            "SELECT count(*) FROM outbox_events WHERE event_type = 'content.published' AND aggregate_id = :i",
            i=item_id,
        ))  # fmt: skip
        assert events[0] == 1, "content.published is in the outbox, same transaction"
        approvals = run(_row(
            "SELECT count(*) FROM review_decisions d JOIN review_tasks t ON t.id = d.review_task_id "
            "WHERE t.entity_type = 'CONTENT_VERSION' AND t.entity_id = :v AND d.decision = 'APPROVE' "
            "AND t.queue_name = 'CONTENT_GATE'", v=current,
        ))  # fmt: skip
        assert approvals[0] == 1, "the automatic approval is in the A09 review log"


def test_pending_rights_are_blocked_and_never_picked_by_the_batch(world):
    pending = _make(world, "pending", rights="PENDING_REVIEW")
    outcome = _evaluate(world, pending)
    assert outcome.verdict == "BLOCKED" and "RIGHTS_NOT_CLEARED" in outcome.reason_codes
    report = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"]))
    assert pending not in {o.content_item_id for o in report.outcomes}, "only OWNED / ALLOWED_DERIVATIVE are queued"
    assert _state(pending)[:2] == ("DRAFT", "UNCHECKED")


def test_broken_short_or_shattered_lessons_stay_draft_with_their_reasons(world):
    katex = _make(world, "katex", blocks=_blocks(
        ("THEORY_SUMMARY", {"text": THEORY_TEXT + " Ví dụ $\\frac{1}{2 chưa đóng."}),
    ))  # fmt: skip
    short = _make(world, "short", blocks=_blocks(("THEORY_SUMMARY", {"text": "Định luật $F = ma$."})))
    ole = _make(world, "ole", blocks=_blocks(
        ("THEORY_SUMMARY", {"text": THEORY_TEXT + "\nGiá trị (cid:3)(cid:17) của biểu thức."}),
    ))  # fmt: skip
    no_topic = _make(world, "no-topic", node=False)
    raw = _make(world, "raw", blocks=_blocks(
        ("THEORY_SUMMARY", {"text": THEORY_TEXT + "\nTrang 1/12 — TikTok @thayabc [[FIG_3]]"}),
    ))  # fmt: skip
    no_core = _make(world, "no-core", blocks=_blocks(("TIP_WARNING", {"text": THEORY_TEXT})))
    bare = _make(world, "bare-latex", blocks=_blocks(
        ("METHOD_STEPS", {"text": THEORY_TEXT + "\n1. Vì d song song \\Delta nên \\vec{u}_d = \\vec{u}."}),
    ))  # fmt: skip

    report = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"]))
    codes = {o.content_item_id: set(o.reason_codes) for o in report.outcomes}
    assert codes[katex] == {"BROKEN_KATEX", "RAW_LATEX_OUTSIDE_MATH"}, "an unclosed $ leaves \\frac outside math"
    assert codes[short] == {"TOO_SHORT"}
    assert codes[ole] == {"BROKEN_OLE_MATH"}
    assert codes[no_topic] == {"MISSING_TAXONOMY"}
    assert codes[raw] == {"RAW_ARTIFACTS"}
    assert codes[no_core] == {"MISSING_CORE_BLOCK"}
    assert codes[bare] == {"RAW_LATEX_OUTSIDE_MATH"}
    detail = next(o.details for o in report.outcomes if o.content_item_id == bare)
    assert detail == ("RAW_LATEX_OUTSIDE_MATH: \\Delta, \\vec",)
    assert report.published == 0 and report.blocked == 7 and report.errors == 0
    for item_id in codes:
        assert _state(item_id)[:2] == ("DRAFT", "UNCHECKED")


def test_a_second_run_is_idempotent_and_dry_run_writes_nothing(world):
    good = _make(world, "good")
    bad = _make(world, "bad", blocks=_blocks(("THEORY_SUMMARY", {"text": "Ngắn."})))

    dry = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"], dry_run=True))
    assert {o.content_item_id: o.verdict for o in dry.outcomes} == {good: "WOULD_PUBLISH", bad: "BLOCKED"}
    assert _state(good)[:2] == ("DRAFT", "UNCHECKED"), "dry run writes nothing"

    first = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"]))
    second = run(run_content_gate_batch(world["tenant"], actor_id=world["actor"]))
    assert first.published == 1 and second.published == 0
    assert [(o.content_item_id, o.reason_codes) for o in second.outcomes] == [(bad, ("TOO_SHORT",))]
    assert _state(good)[5] == 1 and _state(bad)[5] == 1, "no extra versions"
    again = _evaluate(world, good)
    assert again.verdict == "BLOCKED" and set(again.reason_codes) == {"NOT_DRAFT", "NO_DRAFT_VERSION"}
    publications = run(_row("SELECT count(*) FROM publications WHERE entity_id = :i", i=good))
    assert publications[0] == 1


def test_the_pure_verdict_reads_every_reader_facing_field():
    blocks = _blocks(("WORKED_EXAMPLE", {"heading": "Ví dụ", "steps": [THEORY_TEXT], "source": {"x": "y" * 500}}))
    reasons, _, chars = evaluate_content_draft(
        rights_status="OWNED", publication_status="DRAFT", has_topic=True, title="Bài", summary_md=None,
        blocks=blocks, validation=None,
    )  # fmt: skip
    assert reasons == [] and chars >= 180
    reasons, _, _ = evaluate_content_draft(
        rights_status="LICENSED", publication_status="DRAFT", has_topic=True, title="$x", summary_md=None,
        blocks=_blocks(("THEORY_SUMMARY", {"source": {"text": THEORY_TEXT}})), validation=None,
    )  # fmt: skip
    assert reasons == ["RIGHTS_NOT_CLEARED", "TOO_SHORT", "BROKEN_KATEX"], "provenance text never counts"


def test_raw_latex_and_literal_newlines_but_not_set_difference():
    from app.modules.quality.internal.content_gate import raw_artifact_codes, raw_latex_outside_math

    assert raw_latex_outside_math("d song song \\Delta, \\vec{u} = \\frac{1}{2}, a \\neq b") == [
        "\\Delta", "\\vec", "\\frac", "\\neq",
    ]  # fmt: skip
    assert raw_latex_outside_math("Hiệu A\\B và S \\T; trong công thức $A \\setminus B$ thì ổn") == []
    assert raw_latex_outside_math("Thay số vào:\\nBước 2: \\nTa có") == []
    assert raw_artifact_codes("Thay số vào:\\nBước 2") == ["LITERAL_NEWLINE_ESCAPE"]
    assert raw_artifact_codes("$a \\neq b$ và $\\nabla f$") == []


def test_visibility_follows_the_tenant():
    from app.modules.quality.internal.content_gate import default_visibility_scope
    from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

    assert default_visibility_scope(SYSTEM_PUBLIC_TENANT_ID) == "SYSTEM_PUBLIC"
    assert default_visibility_scope(uuid.uuid4()) == "TENANT_PRIVATE"
