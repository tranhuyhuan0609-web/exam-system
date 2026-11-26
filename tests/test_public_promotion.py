"""SEO Phase 0: `promote-public` copies a school's clean published material to the system tenant, and the public
question detail shows the answer of a FREE question unless a school has it in an assignment open now.

* lessons: OWNED, or ALLOWED_DERIVATIVE rewritten by the synthesis, PUBLISHED + VERIFIED + FREE, on a system topic;
  a copy is SYSTEM_PUBLIC + PUBLISHED with the same slug, topic and blocks (rows materialised), announced by the
  outbox; a second run changes nothing, a new source version becomes the copy's next version, a source that is no
  longer promotable has its copy ARCHIVED, a system item with the same slug that is not a copy is never touched;
* questions: promoted only when the operator clears them (rights decision), never PDF-/SIM-/CRW-/LEG- codes; the
  copy `SYS-<code>` has the version, options, answer and figures (copied into the system tenant);
* the answer guard reads every tenant's open assignments as the `public_answer_guard` job.
"""

from __future__ import annotations

import asyncio
import io
import json
import random
import uuid

import pytest
from PIL import Image
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.content.public import (
    ContentBlockDraft,
    ContentBlockType,
    create_content_item,
    create_next_version,
)
from app.modules.quality.public import evaluate_and_publish_content, run_content_gate_batch
from app.modules.questions.public import (
    OptionInput,
    create_question,
    publish_question_version,
    store_figure_assets,
)
from app.modules.review.public import approve_question_version
from app.modules.taxonomy.public import create_taxonomy_node
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID, Tenant
from app.platform.tenancy import DbRole, tenant_transaction
from app.public_promotion import run_public_promotion

SYSTEM = SYSTEM_PUBLIC_TENANT_ID
THEORY = (
    "Định nghĩa: với $a>0$, $a\\neq 1$ và $b>0$, lôgarit cơ số $a$ của $b$ là số $x$ thỏa mãn $a^x = b$. "
    "Tính chất: $\\log_a (bc) = \\log_a b + \\log_a c$ và $\\log_a \\frac{b}{c} = \\log_a b - \\log_a c$. "
    "Công thức đổi cơ số $\\log_a b = \\frac{\\log_c b}{\\log_c a}$ với $c>0$, $c\\neq 1$."
)
REASON = "Giai đoạn 0 SEO: tài liệu đã được ban biên tập xác nhận quyền công khai"


def run(coro):
    return asyncio.run(coro)


def _blocks(*, ai: bool, extra: str = "") -> list[ContentBlockDraft]:
    source = {"synthesized_by_ai": True} if ai else {"drive_file_id": "abc", "folder_path": "/MATH_12/CD1"}
    return [
        ContentBlockDraft(0, ContentBlockType.THEORY_SUMMARY, {"heading": "Lý thuyết", "text": THEORY + extra,
                                                               "source": source}),
        ContentBlockDraft(1, ContentBlockType.FORMULA_BOX, {"text": "$$\\log_a a = 1$$", "source": source}),
    ]  # fmt: skip


async def _scalar(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).scalar()


async def _row(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).one()


@pytest.fixture
def world() -> dict:
    async def create():
        tag = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            school = Tenant(slug=f"promo-{tag}", name="Promo")
            session.add(school)
            await session.flush()
            actor = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            topic, _ = await create_taxonomy_node(
                session, tenant_id=SYSTEM, node_type="SUBJECT", code=f"promo_{tag}", name="Toán",
                parent_id=None, code_path=f"k12.promo{tag}", visibility_scope="SYSTEM_PUBLIC",
            )  # fmt: skip
        async with tenant_transaction(school.id, role=DbRole.APP_RW) as session:
            private, _ = await create_taxonomy_node(
                session, tenant_id=school.id, node_type="SUBJECT", code=f"own_{tag}", name="Riêng",
                parent_id=None, code_path=f"k12.own{tag}",
            )  # fmt: skip
        return {"school": school.id, "actor": actor, "topic": topic.id, "private": private.id, "tag": tag}

    return run(create())


# --- lessons --------------------------------------------------------------------------------------------------------


def _lesson(world, slug: str, *, rights="OWNED", ai=True, topic=None, publish=True, tier="FREE") -> uuid.UUID:
    async def create():
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            item, _ = await create_content_item(
                session, tenant_id=world["school"], created_by=world["actor"], content_type="LESSON",
                slug=f"{slug}-{world['tag']}", title=f"Lôgarit {slug}", blocks=_blocks(ai=ai), rights_status=rights,
                primary_taxonomy_node_id=topic or world["topic"],
            )  # fmt: skip
        if publish:
            report = await run_content_gate_batch(world["school"], actor_id=world["actor"], limit=50)
            assert all(o.passed for o in report.outcomes if o.content_item_id == item.id), report.as_dict()
        if tier != "FREE":
            async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
                await session.execute(
                    text("UPDATE content_items SET access_tier = :t WHERE id = :i"), {"t": tier, "i": item.id}
                )
        return item.id

    return run(create())


def _promote(world, *, dry_run=False, clear=(), entities=("content", "questions")):
    return run(
        run_public_promotion(
            world["school"], actor_id=world["actor"], dry_run=dry_run, entities=entities, clear_for_public=clear,
            audit_reason=REASON,
        )  # fmt: skip
    )


def _copy(slug: str):
    return run(_row(
        "SELECT ci.id, ci.publication_status, ci.verification_status, ci.visibility_scope, ci.access_tier, "
        "ci.primary_taxonomy_node_id, ci.current_version_id, "
        "(SELECT count(*) FROM content_versions v WHERE v.content_item_id = ci.id) AS versions "
        "FROM content_items ci WHERE ci.tenant_id = :s AND ci.slug = :slug", s=SYSTEM, slug=slug,
    ))  # fmt: skip


def test_clean_lessons_reach_system_public_and_a_second_run_changes_nothing(world):
    tag = world["tag"]
    owned = _lesson(world, "owned")
    _lesson(world, "rewritten", rights="ALLOWED_DERIVATIVE", ai=True)
    _lesson(world, "verbatim", rights="ALLOWED_DERIVATIVE", ai=False)
    _lesson(world, "private-topic", topic=world["private"])
    _lesson(world, "paid", tier="STUDENT_PRO")
    _lesson(world, "pending", rights="PENDING_REVIEW", publish=False)

    dry = _promote(world, dry_run=True, entities=("content",))
    assert dry.content.actions["CREATE"] == 2 and run(_scalar(
        "SELECT count(*) FROM content_items WHERE tenant_id = :s AND slug LIKE :p", s=SYSTEM, p=f"%-{tag}"
    )) == 0, "a dry run writes nothing"  # fmt: skip

    report = _promote(world, entities=("content",))
    assert report.content.sources == 4, "PENDING_REVIEW and STUDENT_PRO lessons are not sources at all"
    assert report.content.actions["CREATE"] == 2, report.as_dict()
    assert report.content.skipped == {"NOT_CLEARED_FOR_PUBLIC": 1, "PRIVATE_TAXONOMY_NODE": 1}
    for slug in (f"owned-{tag}", f"rewritten-{tag}"):
        _, pub, ver, scope, tier, topic, current, versions = _copy(slug)
        assert (pub, ver, scope, tier, topic, versions) == ("PUBLISHED", "VERIFIED", "SYSTEM_PUBLIC", "FREE",
                                                            world["topic"], 1)  # fmt: skip
        assert run(_scalar("SELECT count(*) FROM content_blocks WHERE content_version_id = :v", v=current)) == 2
    copy_id = _copy(f"owned-{tag}")[0]
    assert run(_scalar(
        "SELECT count(*) FROM outbox_events WHERE tenant_id = :s AND event_type = 'content.published' "
        "AND aggregate_id = :i", s=SYSTEM, i=copy_id,
    )) == 1  # fmt: skip
    blocks = run(_scalar("SELECT blocks_json FROM content_versions WHERE content_item_id = :i", i=copy_id))
    assert blocks[0]["payload_json"]["text"].startswith("Định nghĩa") and blocks[0]["payload_json"]["source"][
        "promoted_from"]["content_item_id"] == str(owned), "same blocks, plus the provenance marker"  # fmt: skip

    again = _promote(world, entities=("content",))
    assert again.content.actions == {"UNCHANGED": 2} and again.promoted_content == 0
    assert _copy(f"owned-{tag}")[7] == 1, "no extra version"

    cleared = _promote(world, entities=("content",), clear=(f"verbatim-{tag}",))
    assert cleared.content.actions["CREATE"] == 1, "a rights decision clears a verbatim ALLOWED_DERIVATIVE lesson"


def test_a_new_source_version_updates_the_copy_and_a_withdrawn_source_archives_it(world):
    tag = world["tag"]
    owned = _lesson(world, "evolving")
    _promote(world, entities=("content",))

    async def new_version():
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            await create_next_version(
                session, owned, created_by=world["actor"], blocks=_blocks(ai=True, extra=" Ví dụ: $\\log_2 8 = 3$.")
            )
            outcome = await evaluate_and_publish_content(
                session, content_item_id=owned, actor_id=world["actor"], allow_published_item=True
            )
            assert outcome.passed, outcome.as_dict()

    run(new_version())
    updated = _promote(world, entities=("content",))
    assert updated.content.actions == {"UPDATE": 1}, updated.as_dict()
    copy_id, pub, *_rest, current, versions = _copy(f"evolving-{tag}")
    assert (pub, versions) == ("PUBLISHED", 2)
    text_v2 = run(_scalar("SELECT blocks_json->0->'payload_json'->>'text' FROM content_versions WHERE id = :v",
                          v=current))  # fmt: skip
    assert text_v2.endswith("$\\log_2 8 = 3$.")

    async def withdraw():
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            await session.execute(text("UPDATE content_items SET publication_status = 'ARCHIVED' WHERE id = :i"),
                                  {"i": owned})  # fmt: skip

    run(withdraw())
    gone = _promote(world, entities=("content",))
    assert gone.content.archived == 1 and _copy(f"evolving-{tag}")[1] == "ARCHIVED"


def test_a_system_lesson_with_the_same_slug_is_never_touched(world):
    tag = world["tag"]
    _lesson(world, "taken")

    async def system_own():
        async with tenant_transaction(SYSTEM, role=DbRole.APP_RW) as session:
            await create_content_item(
                session, tenant_id=SYSTEM, created_by=world["actor"], content_type="LESSON", slug=f"taken-{tag}",
                title="Bài của hệ thống", blocks=_blocks(ai=True), rights_status="OWNED",
            )  # fmt: skip

    run(system_own())
    report = _promote(world, entities=("content",))
    assert report.content.skipped == {"SLUG_TAKEN_UNMANAGED": 1}
    assert _copy(f"taken-{tag}")[1] == "DRAFT", "left as it was"


# --- questions ------------------------------------------------------------------------------------------------------


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), tuple(random.randrange(256) for _ in range(3))).save(buffer, "PNG")
    return buffer.getvalue()


def _question(world, code: str, *, picture: bool = False) -> tuple[uuid.UUID, uuid.UUID]:
    """A school question published the official way (review APPROVE, then publish), as the gatekeeper leaves it."""

    async def create():
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            assets = await store_figure_assets(session, tenant_id=world["school"], pngs=[_png()]) if picture else []
            question, version = await create_question(
                session, tenant_id=world["school"], created_by=world["actor"], stable_code=f"{code}-{world['tag']}",
                item_type="SINGLE_CHOICE", stem_text=f"Giá trị của $\\log_2 8$ là ({code})",
                options=[OptionInput(key=k, text=t) for k, t in zip("ABCD", ("$3$", "$2$", "$4$", "$8$"), strict=True)],
                answer_schema={"correct_option": "A"},
                rationale={"solution_steps": ["Ta có $2^3 = 8$.", "Vậy $\\log_2 8 = 3$."],
                           "provenance": {"folder_path": "/MATH_10/TikTok @x/GHEP"}, "key_votes": ["A", "A"]},
                primary_taxonomy_node_id=world["topic"], rights_status="ALLOWED_DERIVATIVE",
                asset_ids=assets, stem_media=[{"type": "image", "asset_id": str(a), "alt": "Hình 1"} for a in assets],
            )  # fmt: skip
            await approve_question_version(
                session, tenant_id=world["school"], reviewer_id=world["actor"], version_id=version.id,
                reason="gatekeeper approve",
            )  # fmt: skip
            await publish_question_version(session, version.id, approved_by=world["actor"])
            return question.id, version.id

    return run(create())


def _system_question(code: str):
    return run(_row(
        "SELECT q.id, q.publication_status, q.verification_status, q.visibility_scope, q.access_tier, "
        "q.current_version_id, v.change_reason, (SELECT count(*) FROM question_options o "
        "WHERE o.question_version_id = v.id) AS options, (SELECT count(*) FROM question_versions x "
        "WHERE x.question_id = q.id) AS versions FROM questions q JOIN question_versions v "
        "ON v.id = q.current_version_id WHERE q.tenant_id = :s AND q.stable_code = :c", s=SYSTEM, c=code,
    ))  # fmt: skip


def test_questions_need_a_rights_decision_and_are_copied_whole(world, client):
    tag = world["tag"]
    _question(world, "GDRIVE")
    _question(world, "PDF")
    source_pic, _ = _question(world, "SEED", picture=True)

    uncleared = _promote(world, entities=("questions",))
    assert uncleared.questions.skipped == {"NOT_CLEARED_FOR_PUBLIC": 2, "FORBIDDEN_ORIGIN": 1}
    assert uncleared.questions.not_cleared_by_prefix == {"GDRIVE-": 1, "SEED-": 1}
    assert run(_scalar("SELECT count(*) FROM questions WHERE tenant_id = :s AND stable_code LIKE :p", s=SYSTEM,
                       p=f"SYS-%-{tag}")) == 0  # fmt: skip

    report = _promote(world, entities=("questions",), clear=("GDRIVE-", "SEED-", "PDF-"))
    assert report.questions.actions == {"CREATE": 2}, report.as_dict()
    assert report.questions.skipped == {"FORBIDDEN_ORIGIN": 1}, "PDF- is refused whatever is cleared"
    qid, pub, ver, scope, tier, current, reason, options, versions = _system_question(f"SYS-GDRIVE-{tag}")
    assert (pub, ver, scope, tier, options, versions) == ("PUBLISHED", "VERIFIED", "SYSTEM_PUBLIC", "FREE", 4, 1)
    assert reason.startswith(f"PROMOTED_FROM {world['school']} ")
    answer = run(_scalar("SELECT answer_schema FROM question_version_answers WHERE question_version_id = :v",
                         v=current))  # fmt: skip
    assert answer == {"correct_option": "A"}

    # the figure: copied into the system tenant, the stem points at the copy, a visitor can load it
    pic_id, *_ = _system_question(f"SYS-SEED-{tag}")
    detail = client.get(f"/api/v1/questions/published/{pic_id}").json()
    (media,) = detail["shown_version"]["stem"]["media"]
    copied = uuid.UUID(media["asset_id"])
    assert run(_scalar("SELECT tenant_id FROM assets WHERE id = :a", a=copied)) == SYSTEM
    image = client.get(f"/api/v1/questions/published/{pic_id}/assets/{copied}")
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert source_pic

    again = _promote(world, entities=("questions",), clear=("GDRIVE-", "SEED-"))
    assert again.questions.actions == {"UNCHANGED": 2} and again.promoted_questions == 0
    assert _system_question(f"SYS-GDRIVE-{tag}")[8] == 1, "no extra version"


# --- the public answer and its guard --------------------------------------------------------------------------------


async def _open_assignment(world, question_version_id: uuid.UUID, *, due_in_hours: int | None = None) -> uuid.UUID:
    """A school paper holding `question_version_id`, assigned to a class from now on (optionally until a due time)."""
    school = world["school"]
    ids = {k: uuid.uuid4() for k in ("member", "klass", "assessment", "scheme", "version", "assignment")}
    async with tenant_transaction(school, role=DbRole.APP_RW) as session:
        await session.execute(
            text("INSERT INTO memberships (id, tenant_id, user_id, status, roles, entitlement_tier) "
                 "VALUES (:m, :t, :u, 'ACTIVE', ARRAY['TEACHER'], 'FREE')"),
            {"m": ids["member"], "t": school, "u": world["actor"]},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO classes (id, tenant_id, teacher_membership_id, name, academic_year) "
                 "VALUES (:c, :t, :m, '12A1', '2026')"),
            {"c": ids["klass"], "t": school, "m": ids["member"]},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO assessments (id, tenant_id, title, subject_code, grade_band, exam_type_code) "
                 "VALUES (:a, :t, 'Kiểm tra', 'MATH', 'THPT', 'THPT_2025')"),
            {"a": ids["assessment"], "t": school},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO scoring_scheme_versions (id, code, rules_json) VALUES (:s, :c, '{}'::jsonb)"),
            {"s": ids["scheme"], "c": f"SCHEME-{ids['scheme'].hex[:8]}"},
        )
        await session.execute(
            text("INSERT INTO assessment_versions (id, tenant_id, assessment_id, version_no, scoring_scheme_id, "
                 "duration_seconds, structure_snapshot_json) VALUES (:v, :t, :a, 1, :s, 3600, '{}'::jsonb)"),
            {"v": ids["version"], "t": school, "a": ids["assessment"], "s": ids["scheme"]},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO assessment_items (tenant_id, assessment_version_id, question_version_id, section_code, "
                 "sequence_order, points) VALUES (:t, :v, :q, 'PART_I_MCQ', 1, 0.25)"),
            {"t": school, "v": ids["version"], "q": question_version_id},
        )  # fmt: skip
        await session.execute(
            text("INSERT INTO assessment_assignments (id, tenant_id, assessment_version_id, class_id, assigned_by, "
                 "due_at) VALUES (:i, :t, :v, :c, :u, CASE WHEN CAST(:h AS int) IS NULL THEN NULL "
                 "ELSE NOW() + make_interval(hours => CAST(:h AS int)) END)"),
            {"i": ids["assignment"], "t": school, "v": ids["version"], "c": ids["klass"], "u": world["actor"],
             "h": due_in_hours},
        )  # fmt: skip
    return ids["assignment"]


def test_a_free_public_question_shows_its_answer_until_a_school_assigns_it(world, client):
    tag = world["tag"]
    _, source_version = _question(world, "GDRIVE")
    _promote(world, entities=("questions",), clear=("GDRIVE-",))
    qid, *_ = _system_question(f"SYS-GDRIVE-{tag}")

    shown = client.get(f"/api/v1/questions/published/{qid}")
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert body["correct_answer"] == {"correct_option": "A"}
    assert body["solution_summary"] == "Ta có $2^3 = 8$.\nVậy $\\log_2 8 = 3$."
    assert shown.headers["cache-control"] == "public, max-age=60", "an answer page is cached briefly"
    for word in ("provenance", "TikTok", "key_votes", "rationale", "folder_path"):
        assert word not in shown.text, word

    # the school puts its own (source) question in an assignment that is open now: the answer disappears
    assignment = run(_open_assignment(world, source_version))
    hidden = client.get(f"/api/v1/questions/published/{qid}").json()
    assert hidden["correct_answer"] is None and hidden["solution_summary"] is None
    assert hidden["shown_version"]["stem"]["text"].startswith("Giá trị"), "the page itself is still served"

    # once the assignment is over (due time passed) the answer is public again
    async def close():
        async with tenant_transaction(world["school"], role=DbRole.APP_RW) as session:
            await session.execute(
                text("UPDATE assessment_assignments SET due_at = NOW() - INTERVAL '1 minute' WHERE id = :i"),
                {"i": assignment},
            )

    run(close())
    assert client.get(f"/api/v1/questions/published/{qid}").json()["correct_answer"] == {"correct_option": "A"}


def test_a_school_paper_using_the_public_copy_itself_also_hides_the_answer(world, client):
    tag = world["tag"]
    _question(world, "GDRIVE")
    _promote(world, entities=("questions",), clear=("GDRIVE-",))
    qid, *_rest = _system_question(f"SYS-GDRIVE-{tag}")
    system_version = _system_question(f"SYS-GDRIVE-{tag}")[5]
    run(_open_assignment(world, system_version, due_in_hours=2))
    assert client.get(f"/api/v1/questions/published/{qid}").json()["correct_answer"] is None


def test_the_public_list_filters_by_topic_and_shows_the_start_of_the_stem(world, client):
    tag = world["tag"]
    _question(world, "GDRIVE")
    _promote(world, entities=("questions",), clear=("GDRIVE-",))
    page = client.get("/api/v1/questions/published", params={"taxonomy_node_id": str(world["topic"])})
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    assert [i["stable_code"] for i in items] == [f"SYS-GDRIVE-{tag}"]
    assert items[0]["stem_excerpt"] == "Giá trị của $\\log_2 8$ là (GDRIVE)"
    assert items[0]["primary_taxonomy_node_id"] == str(world["topic"])
    other = client.get("/api/v1/questions/published", params={"taxonomy_node_id": str(uuid.uuid4())})
    assert other.json()["items"] == []
    assert json.dumps(items).count("correct_option") == 0, "a list never shows an answer"


def test_the_public_reads_carry_the_topic_nodes_and_filter_by_kind_and_level(world, client):
    tag = world["tag"]
    _question(world, "GDRIVE")
    _lesson(world, "nodes")
    _promote(world, clear=("GDRIVE-",))
    qid, *_ = _system_question(f"SYS-GDRIVE-{tag}")

    detail = client.get(f"/api/v1/questions/published/{qid}").json()["question"]
    assert detail["primary_taxonomy_node_id"] == str(world["topic"]) and detail["curriculum_node_id"] is None

    def codes(**params):
        page = client.get("/api/v1/questions/published", params={"taxonomy_node_id": str(world["topic"]), **params})
        assert page.status_code == 200, page.text
        return [i["stable_code"] for i in page.json()["items"]]

    assert codes(item_type="SINGLE_CHOICE", difficulty_level="TH") == [f"SYS-GDRIVE-{tag}"]
    assert codes(item_type="ESSAY") == [] and codes(difficulty_level="VDC") == []
    assert client.get("/api/v1/questions/published", params={"difficulty_level": "HARD"}).status_code == 422

    lessons = client.get("/api/v1/content/published", params={"limit": 500}).json()["items"]
    mine = next(i for i in lessons if i["slug"] == f"nodes-{tag}")
    assert mine["primary_taxonomy_node_id"] == str(world["topic"]) and mine["curriculum_node_id"] is None


def test_a_lesson_practice_list_carries_stem_options_and_key_in_one_request_behind_the_guard(world, client):
    tag = world["tag"]
    _, source_version = _question(world, "GDRIVE")
    _question(world, "SEED")
    _promote(world, entities=("questions",), clear=("GDRIVE-", "SEED-"))
    topic = str(world["topic"])

    # the practice option needs one topic or lesson and at most 20 questions
    assert client.get("/api/v1/questions/published", params={"include_practice": "true"}).status_code == 422
    too_many = {"include_practice": "true", "taxonomy_node_id": topic, "limit": 21}
    assert client.get("/api/v1/questions/published", params=too_many).status_code == 422

    page = client.get("/api/v1/questions/published", params={"taxonomy_node_id": topic, "include_practice": "true"})
    assert page.status_code == 200, page.text
    assert page.headers["cache-control"] == "public, max-age=60", "a list that shows keys is cached briefly"
    items = {i["stable_code"]: i for i in page.json()["items"]}
    shown = items[f"SYS-GDRIVE-{tag}"]["practice"]
    assert shown["stem"]["text"] == "Giá trị của $\\log_2 8$ là (GDRIVE)"
    assert [o["key"] for o in shown["options"]] == ["A", "B", "C", "D"]
    assert shown["correct_answer"] == {"correct_option": "A"}
    assert shown["solution_summary"] == "Ta có $2^3 = 8$.\nVậy $\\log_2 8 = 3$."
    for word in ("provenance", "TikTok", "key_votes", "rationale", "is_correct"):
        assert word not in page.text, word

    # an assignment open now hides that question's key (and only that one's); the stem and options stay
    run(_open_assignment(world, source_version))
    locked = client.get("/api/v1/questions/published", params={"taxonomy_node_id": topic, "include_practice": "true"})
    after = {i["stable_code"]: i["practice"] for i in locked.json()["items"]}
    assert after[f"SYS-GDRIVE-{tag}"]["correct_answer"] is None
    assert after[f"SYS-GDRIVE-{tag}"]["solution_summary"] is None
    assert len(after[f"SYS-GDRIVE-{tag}"]["options"]) == 4
    assert after[f"SYS-SEED-{tag}"]["correct_answer"] == {"correct_option": "A"}

    # without the option the list is unchanged: no practice, no answer
    plain = client.get("/api/v1/questions/published", params={"taxonomy_node_id": topic})
    assert all("practice" not in i for i in plain.json()["items"])
    assert "correct_option" not in plain.text


def test_the_practice_guard_fails_closed(world, client, monkeypatch):
    from app.modules.questions import router as questions_router

    _question(world, "GDRIVE")
    _promote(world, entities=("questions",), clear=("GDRIVE-",))

    async def broken(*_args, **_kwargs):
        raise RuntimeError("guard down")

    monkeypatch.setattr(questions_router, "assessment_versions_using", broken)
    page = client.get(
        "/api/v1/questions/published", params={"taxonomy_node_id": str(world["topic"]), "include_practice": "true"}
    )
    assert page.status_code == 200
    (item,) = page.json()["items"]
    assert item["practice"]["correct_answer"] is None and item["practice"]["options"], "keys hidden, page served"
