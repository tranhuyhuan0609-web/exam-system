"""Unit and DB integration tests for hybrid AI SKILL study-guide synthesis."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.infrastructure.ai_solver import _parse_json_object
from app.modules.authoring.public import validate_content_version, validate_katex_syntax
from app.modules.content.public import (
    ContentBlockDraft,
    ContentBlockType,
    ContentType,
    ContentVersionState,
    DriveRewriteTarget,
    SkillStudyTarget,
    SynthesisQuestionHint,
    build_drive_rewrite_prompt,
    build_skill_authoring_prompt,
    create_content_item,
    get_content_item,
    get_content_version,
    skill_study_slug,
    synthesis_json_to_blocks,
)
from app.modules.taxonomy.public import create_taxonomy_node
from app.platform.models import Tenant
from app.platform.tenancy import DbRole, tenant_transaction
from scripts.synthesize_skill_guides import synthesize


def test_parse_json_object_handles_mixed_escaped_and_raw_latex() -> None:
    raw = (
        '{\n  "title": "Dạng 1",\n'
        '  "theory_md": "Ta có $y\' = u\'(x) \\cdot f\'(u(x))$ '
        'và $k \\\\overrightarrow{AB} + \\uparrow + \\frac{1}{2} + \\\\sqrt{3}."\n}'
    )
    parsed = _parse_json_object(raw)
    assert parsed is not None
    assert parsed["title"] == "Dạng 1"
    assert "\\cdot" in parsed["theory_md"]
    assert "\\overrightarrow{AB}" in parsed["theory_md"]


def test_skill_study_slug_is_deterministic_and_url_safe() -> None:
    slug = skill_study_slug("k12.math.toan_11.c2.b4.d1", "toan-11.c2.b4.d1")
    assert slug == "ai-skill-toan-11-c2-b4-d1"
    assert skill_study_slug("k12.physics.vat_li_12.c1.b1.d2", "d2") == "ai-skill-vat-li-12-c1-b1-d2"


def test_prompts_anchor_samples_without_answer_leak_and_preserve_drive_context() -> None:
    skill = SkillStudyTarget(
        taxonomy_node_id=uuid.uuid4(),
        code="toan-11.c2.b5.d1",
        code_path="k12.math.toan_11.c2.b5.d1",
        skill_name="Dạng 1: Xác định số hạng tổng quát của cấp số cộng",
        lesson_name="Bài 5: Cấp số cộng",
        chapter_name="Chương 2: Dãy số. Cấp số cộng và cấp số nhân",
        grade_label="Toán 11",
        subject_label="Toán",
        curriculum_node_id=None,
        sample_questions=(
            SynthesisQuestionHint(
                item_type="SINGLE_CHOICE",
                difficulty_level="TH",
                stem_latex="Cho cấp số cộng $(u_n)$ với $u_1 = 3$ và $d = -2$. Tìm $u_5$.",
                options_latex=("$-5$", "$5$", "$11$", "$-7$"),
            ),
        ),
    )
    prompt = build_skill_authoring_prompt(skill)
    assert "Dạng 1: Xác định số hạng tổng quát của cấp số cộng" in prompt
    assert "TUYỆT ĐỐI KHÔNG chép nguyên văn" in prompt
    assert "u_1 = 3" in prompt

    rewrite = DriveRewriteTarget(
        item_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        version_status="DRAFT",
        is_immutable=False,
        slug="gdrive-test",
        title="Dạng 2: Góc giữa hai đường thẳng",
        taxonomy_code_path="k12.math.toan_10.c7.b19.d2",
        skill_name=None,
        source_text="Phương pháp: Tính cos góc giữa hai đường thẳng dùng vectơ pháp tuyến.",
        source_meta={"drive_file_id": "abc123"},
    )
    rprompt = build_drive_rewrite_prompt(rewrite)
    assert "GIỮ ĐẦY ĐỦ giá trị thực chiến" in rprompt
    assert "Phương pháp: Tính cos góc" in rprompt


def test_synthesis_json_to_blocks_filters_bad_katex_and_builds_five_block_types() -> None:
    payload = {
        "title": "Dạng 1: Cấp số cộng cơ bản",
        "summary_md": "Cách tìm số hạng tổng quát $u_n = u_1 + (n-1)d$.",
        "theory_md": "Dãy $(u_n)$ là cấp số cộng khi $u_{n+1} = u_n + d$ với công sai $d$ không đổi.",
        "formulas": [
            "$u_n = u_1 + (n-1)d$",
            r"\frac{broken{brace",  # broken brace: dropped automatically
            r"S_n = \frac{n(u_1 + u_n)}{2}",
        ],
        "method_steps": [
            "Bước 1: Xác định số hạng đầu $u_1$ và công sai $d$.",
            "2. Thay vào công thức $u_n = u_1 + (n - 1)d$.",
        ],
        "tips": ["Chú ý dấu của công sai $d$ khi dãy giảm."],
        "examples": [
            {
                "heading": "Ví dụ minh họa 1 (Thông hiểu)",
                "problem_md": "Cho cấp số cộng $(u_n)$ có $u_1 = 2$, $d = 4$. Tính $u_6$.",
                "solution_md": "Áp dụng công thức: $u_6 = 2 + 5 \\cdot 4 = 22$.",
            }
        ],
    }
    built = synthesis_json_to_blocks(
        payload,
        fallback_title="Fallback",
        source_meta={"drive_file_id": "file-1"},
        katex_validator=validate_katex_syntax,
    )
    assert built is not None
    title, summary_md, drafts = built
    assert title == "Dạng 1: Cấp số cộng cơ bản"
    assert [b.block_type.value for b in drafts] == [
        "THEORY_SUMMARY",
        "FORMULA_BOX",
        "METHOD_STEPS",
        "TIP_WARNING",
        "WORKED_EXAMPLE",
    ]
    assert "broken" not in str(drafts[1].payload_json["text"])
    assert drafts[2].payload_json["steps"] == [
        "Xác định số hạng đầu $u_1$ và công sai $d$.",
        "Thay vào công thức $u_n = u_1 + (n - 1)d$.",
    ]
    assert drafts[4].payload_json["solution_md"] == "Áp dụng công thức: $u_6 = 2 + 5 \\cdot 4 = 22$."
    assert drafts[0].payload_json["source"]["synthesized_by_ai"] is True

    state = ContentVersionState(
        content_item_id=str(uuid.uuid4()),
        tenant_id=str(uuid.uuid4()),
        content_type=ContentType.LESSON,
        version_no=1,
        title=title,
        summary_md=summary_md,
        blocks=drafts,
    )
    report = validate_content_version(state, asset_catalog={})
    assert report.valid and not report.issues


class _FakeSolver:
    has_provider = True

    async def ask_json(self, prompt: str) -> tuple[dict[str, Any], str]:
        return (
            {
                "title": "Dạng 1: Định luật Ohm cho toàn mạch",
                "summary_md": "Tính cường độ dòng điện qua mạch kín $I = \\frac{\\mathcal{E}}{R_N + r}$.",
                "theory_md": (
                    "Cường độ dòng điện trong mạch kín tỉ lệ thuận với suất điện động "
                    "và tỉ lệ nghịch với tổng điện trở toàn phần."
                ),
                "formulas": [r"I = \frac{\mathcal{E}}{R_N + r}", r"U = \mathcal{E} - I \cdot r"],
                "method_steps": [
                    "Tính điện trở tương đương mạch ngoài $R_N$.",
                    "Áp dụng công thức $I = \\frac{\\mathcal{E}}{R_N + r}$.",
                ],
                "tips": ["Không quên cộng điện trở trong $r$ của nguồn điện."],
                "examples": [
                    {
                        "heading": "Ví dụ minh họa 1",
                        "problem_md": (
                            "Nguồn có $\\mathcal{E} = 12\\text{ V}$, $r = 1\\,\\Omega$ "
                            "mắc với $R = 5\\,\\Omega$. Tính $I$."
                        ),
                        "solution_md": "Ta có $I = \\frac{12}{5 + 1} = 2\\text{ A}$.",
                    }
                ],
            },
            "fake:gemini",
        )


@pytest.fixture
def world() -> dict[str, Any]:
    async def create() -> dict[str, Any]:
        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            t = Tenant(slug=f"syn-{suffix}", name="Synthesis Test")
            session.add(t)
            await session.flush()
            author = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
        return {"tenant": t.id, "author": author, "suffix": suffix}

    return asyncio.run(create())


def test_synthesize_fill_empty_and_rewrite_drive_end_to_end(world: dict[str, Any]) -> None:
    tenant = world["tenant"]
    author = world["author"]
    grade_code = f"syn_{world['suffix']}"

    async def scenario() -> None:
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            subj, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant,
                node_type="SUBJECT",
                code=f"{grade_code}-s",
                name="Vật lí 11",
                code_path=f"k12.physics.{grade_code}",
            )
            chap, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant,
                node_type="DOMAIN",
                code=f"{grade_code}.c9",
                name="Chương 9",
                parent_id=subj.id,
                code_path=f"k12.physics.{grade_code}.c9",
            )
            les, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant,
                node_type="TOPIC",
                code=f"{grade_code}.c9.b9",
                name="Bài 9",
                parent_id=chap.id,
                code_path=f"k12.physics.{grade_code}.c9.b9",
            )
            empty_skill, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant,
                node_type="SKILL",
                code=f"{grade_code}.c9.b9.d1",
                name="Dạng 1: Định luật Ohm toàn mạch",
                parent_id=les.id,
                code_path=f"k12.physics.{grade_code}.c9.b9.d1",
            )
            drive_skill, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant,
                node_type="SKILL",
                code=f"{grade_code}.c9.b9.d2",
                name="Dạng 2: Ghép nguồn điện",
                parent_id=les.id,
                code_path=f"k12.physics.{grade_code}.c9.b9.d2",
            )
            drive_item, _ = await create_content_item(
                session,
                tenant_id=tenant,
                created_by=author,
                content_type="LESSON",
                slug=f"gdrive-ohm-pending-{world['suffix']}",
                title="Dạng 2: Ghép nguồn điện",
                blocks=(
                    ContentBlockDraft(
                        block_order=0,
                        block_type=ContentBlockType.THEORY_SUMMARY,
                        payload_json={
                            "heading": "Lý thuyết",
                            "text": (
                                "Ghép nối tiếp bộ nguồn cho suất điện động tổng bằng tổng các suất điện động "
                                "thành phần và điện trở trong bằng tổng các điện trở trong."
                            )
                            * 3,
                            "source": {"drive_file_id": "drv-xyz"},
                        },
                    ),
                ),
                primary_taxonomy_node_id=drive_skill.id,
                rights_status="PENDING_REVIEW",
            )

        dry = await synthesize(tenant, operator_user_id=author, mode="all", grade=grade_code, apply=False)
        assert dry.fill_candidates == 1
        assert dry.rewrite_candidates == 1

        res = await synthesize(
            tenant, operator_user_id=author, mode="all", grade=grade_code, apply=True, solver=_FakeSolver()
        )
        assert res.fill_created == 1
        assert res.rewrite_updated == 1
        assert res.fill_failed == []
        assert res.rewrite_failed == []

        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            created_id = await session.scalar(
                text("SELECT id FROM content_items WHERE tenant_id = :t AND primary_taxonomy_node_id = :s"),
                {"t": tenant, "s": empty_skill.id},
            )
            assert created_id is not None
            created_item = await get_content_item(session, created_id)
            assert created_item is not None
            assert created_item.rights_status == "OWNED"
            created_ver = await session.scalar(
                text("SELECT id FROM content_versions WHERE content_item_id = :i ORDER BY version_no DESC LIMIT 1"),
                {"i": created_id},
            )
            ver_rec = await get_content_version(session, created_ver)
            assert ver_rec is not None and len(ver_rec.blocks) == 5

            drv_item = await get_content_item(session, drive_item.id)
            assert drv_item is not None
            assert drv_item.rights_status == "ALLOWED_DERIVATIVE"
            drv_ver_id = await session.scalar(
                text("SELECT id FROM content_versions WHERE content_item_id = :i ORDER BY version_no DESC LIMIT 1"),
                {"i": drive_item.id},
            )
            drv_ver = await get_content_version(session, drv_ver_id)
            assert drv_ver is not None and len(drv_ver.blocks) == 5

        again = await synthesize(
            tenant, operator_user_id=author, mode="all", grade=grade_code, apply=True, solver=_FakeSolver()
        )
        assert again.fill_candidates == 0
        assert again.rewrite_candidates == 0

    asyncio.run(scenario())
