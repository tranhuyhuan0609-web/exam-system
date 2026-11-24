"""Unit and DB integration tests for Luồng 2 (AI Audit, Multimodal Repair & Golden Few-Shot Worker)."""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import Mapping
from typing import Any

from PIL import Image, ImageDraw
from sqlalchemy import select, text

from app.infrastructure.ai_solver import AiSolver
from app.infrastructure.kafka_bus import KafkaMessageRecord
from app.modules.assets.public import AssetVisibility, register_bronze_asset_from_bytes
from app.modules.outbox.internal.models import OutboxEvent
from app.modules.quality.internal.vision_media_gate import LoadedMediaAsset
from app.modules.quality.public import (
    VisionMediaGate,
    build_drag_drop_payload,
    crop_image_box_1000,
    detect_damage_reason,
    normalize_latex_and_subitems,
    parse_ingested_kafka_payload,
    process_ingested_message,
    repair_draft_question,
    repair_stem_and_options,
)
from app.modules.questions.internal.models import Question, QuestionVersion, QuestionVersionAnswer
from app.modules.questions.public import OptionInput, create_question
from app.modules.taxonomy.public import create_taxonomy_node
from app.platform.models import Tenant
from app.platform.tenancy import DbRole, tenant_transaction


def _make_png(width: int = 200, height: int = 160, *, color: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    pad_x = min(20, max(2, width // 6))
    pad_y = min(40, max(2, height // 5))
    draw.rectangle([pad_x, pad_y, width - pad_x, height - min(20, max(2, height // 6))], outline=(0, 0, 0), width=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeSolver(AiSolver):
    """Deterministic async mock of `AiSolver.ask_json` covering Vision + Text audit calls."""

    def __init__(
        self,
        *,
        vision_replies: list[dict[str, Any]] | None = None,
        text_reply: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self._vision_replies = list(vision_replies or [])
        self._text_reply = dict(text_reply or {})
        self.prompts_seen: list[str] = []

    @property
    def has_provider(self) -> bool:
        return True

    async def ask_json(self, prompt: str, images: Any = ()) -> tuple[dict[str, Any], str]:
        self.prompts_seen.append(prompt)
        if images:
            if self._vision_replies:
                return self._vision_replies.pop(0), "gemini:mock-vision"
            return {"label": "VALID_DIAGRAM", "crop_box_1000": None, "reason": "ok"}, "gemini:mock-vision"
        return dict(self._text_reply), "gemini:mock-text"


class _FakeProducer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], str | None]] = []

    async def publish(self, topic: str, payload: Mapping[str, Any], *, key: str | None = None) -> None:
        self.sent.append((topic, dict(payload), key))


# --- 1. Pure DraftNormalizer Tests ----------------------------------------------------------------


def test_normalize_latex_preserves_nu_neq_nabla_notin_while_fixing_subitems_and_control_chars() -> None:
    raw = (
        "Bài 12: (SBT - CTST) Tính \x0crac{1}{2}, biết $\\nu = 3$, $x \\neq 0$, "
        "$\\nabla f = 0$, $x \\notin \\mathbb{R}$, $A \\ni x$ và giải hệ "
        "\\begin{cases}\nx + y = 1\nx - y = 3\n\\end{cases}:"
        "$\\na$. Mệnh đề A đúng.$\\nb$. Mệnh đề B sai.$\\ni$) Ý i đúng."
        "\na. Dòng a\nb) Dòng b\nLời giải: Ta thấy ngay x = 2."
    )
    clean_stem, _opts, is_sol_only = repair_stem_and_options(raw, ())
    assert is_sol_only is False
    assert not clean_stem.startswith("Bài 12")
    assert "(SBT - CTST)" not in clean_stem
    assert "Lời giải:" not in clean_stem
    assert r"\frac{1}{2}" in clean_stem
    assert r"\nu" in clean_stem
    assert r"\neq" in clean_stem
    assert r"\nabla" in clean_stem
    assert r"\notin" in clean_stem
    assert r"A \ni x" in clean_stem
    assert r"x + y = 1 \\" in clean_stem
    assert "\na." in clean_stem
    assert "\nb." in clean_stem
    assert "\ni)" in clean_stem
    assert "\nb)" in clean_stem


def test_normalize_tab_and_backspace_latex_escapes() -> None:
    sample = "Biểu thức \x08egin{aligned} a \times b &= 1 \n \theta &= 0 \\end{aligned} với \x08eta."
    fixed = normalize_latex_and_subitems(sample)
    assert r"\begin{aligned}" in fixed
    assert r"\times" in fixed
    assert r"\beta" in fixed


def test_detect_damage_reasons() -> None:
    assert (
        detect_damage_reason(
            stem_text="Lời giải: Áp dụng định lý Pythagoras ta có a^2 + b^2 = c^2.",
            item_type="SINGLE_CHOICE",
            options=(),
            was_solution_only=True,
            valid_media_count=0,
            had_defective_image=False,
        )
        == "solution_as_stem"
    )
    assert (
        detect_damage_reason(
            stem_text="Hãy vẽ đồ thị hàm số $y = x^2 - 2x + 1$.",
            item_type="SINGLE_CHOICE",
            options=(),
            was_solution_only=False,
            valid_media_count=0,
            had_defective_image=False,
        )
        == "plot_graph"
    )
    assert (
        detect_damage_reason(
            stem_text="Cho đồ thị hình bên, tìm giá trị cực đại.",
            item_type="SINGLE_CHOICE",
            options=(("A", "1"), ("B", "2")),
            was_solution_only=False,
            valid_media_count=0,
            had_defective_image=True,
        )
        == "missing_or_corrupt_diagram"
    )


def test_drag_drop_splits_multiblank_into_a1_a2_and_pads_distractors() -> None:
    res = build_drag_drop_payload(
        kind="FILL_BLANK",
        stem_text="Điền từ thích hợp:",
        slots=[{"key": "a", "prompt": "Hàm số đạt cực đại tại {{blank}} và giá trị cực đại là {{blank}}."}],
        answers={"a": ["x = 1", "y = 5"]},
        bank=["x = 1", "y = 5"],
        existing_tags=["SGK_KNTT"],
    )
    assert "DRAG_DROP" in res.exam_framework_tags
    assert "answers" not in res.drag_drop
    slots = res.drag_drop["slots"]
    assert [s["key"] for s in slots] == ["a1", "a2"]
    assert slots[0]["prompt"].count("{{blank}}") == 1
    assert "......" in slots[0]["prompt"]
    assert slots[1]["prompt"].count("{{blank}}") == 1
    assert "......" in slots[1]["prompt"]
    assert len(res.drag_drop["bank"]) >= 4
    assert res.answer_schema["drag_drop_answers"] == {"a1": "x = 1", "a2": "y = 5"}


# --- 2. VisionMediaGate & Pillow Crop Tests -------------------------------------------------------


def test_pillow_crop_box_1000_trims_header_bleed() -> None:
    png = _make_png(400, 300)
    cropped = crop_image_box_1000(png, [50, 200, 950, 950])
    assert cropped is not None
    with Image.open(io.BytesIO(cropped)) as out_img:
        assert out_img.size == (360, 225)


def test_vision_media_gate_handles_all_four_labels() -> None:
    img_valid = _make_png(300, 300)
    img_eq = _make_png(120, 40)
    img_dup = _make_png(300, 120)
    img_bad = _make_png(40, 40)

    a1, a2, a3, a4 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    loaded = [
        LoadedMediaAsset(0, a1, "Hình 1", "image/png", img_valid, {"asset_id": str(a1), "alt": "Hình 9"}),
        LoadedMediaAsset(1, a2, "Hình 2", "image/png", img_eq, {"asset_id": str(a2), "alt": "Hình 10"}),
        LoadedMediaAsset(2, a3, "Hình 3", "image/png", img_dup, {"asset_id": str(a3), "alt": "Hình 11"}),
        LoadedMediaAsset(3, a4, "Hình 4", "image/png", img_bad, {"asset_id": str(a4), "alt": "Hình 12"}),
    ]
    solver = _FakeSolver(
        vision_replies=[
            {"label": "VALID_DIAGRAM", "crop_box_1000": [100, 200, 900, 900], "reason": "trim header"},
            {"label": "EQUATION_ONLY", "equation_latex": "$x^2 + 2x - 3 = 0$", "reason": "formula"},
            {
                "label": "TEXT_DUPLICATE",
                "transcribed_options": {"A": "$x = 1$", "B": "$x = -3$", "C": "$x = 0$", "D": "$x = 2$"},
                "reason": "options in screenshot",
            },
            {"label": "DEFECTIVE_IMAGE", "reason": "blurred crop"},
        ]
    )
    out = asyncio.run(
        VisionMediaGate(solver).analyze_media(
            stem_text="Giải phương trình:",
            options=(
                ("A", "(Xem hình minh họa đính kèm)"),
                ("B", "(Xem hình minh họa đính kèm)"),
                ("C", "0"),
                ("D", "2"),
            ),
            loaded_assets=loaded,
        )
    )
    assert len(out.kept_media) == 1
    assert out.kept_media[0]["alt"] == "Hình 1"
    assert len(out.pending_crops) == 1
    assert out.pending_crops[0].media_pos == 0
    assert "$x^2 + 2x - 3 = 0$" in out.stem_text
    assert dict(out.options)["A"] == "$x = 1$"
    assert dict(out.options)["B"] == "$x = -3$"
    assert out.had_defective_image is True


# --- 3. End-to-End DB + Golden Corpus + Outbox + Kafka Pipeline Tests -----------------------------


def test_flow2_end_to_end_repairs_draft_archives_broken_and_emits_outbox_and_kafka() -> None:
    async def scenario() -> None:
        from app.db import SessionLocal

        suffix = uuid.uuid4().hex[:8]
        async with SessionLocal() as session, session.begin():
            tenant = Tenant(slug=f"flow2-{suffix}", name=f"Flow2 {suffix}")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id
            user_id = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()

        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            topic_node, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant_id,
                code=f"math-{suffix}",
                code_path=f"k12.math_{suffix}",
                node_type="TOPIC",
                name="Chương 1: Hàm số",
            )
            skill_node, _ = await create_taxonomy_node(
                session,
                tenant_id=tenant_id,
                parent_id=topic_node.id,
                code=f"skill-extrema-{suffix}",
                code_path=f"k12.math_{suffix}.d1",
                node_type="SKILL",
                name="Dạng 1: Tìm cực trị hàm số dựa vào bảng biến thiên",
            )

            # Seed 3 VERIFIED + PUBLISHED Golden Exemplars in the same tenant
            for idx in range(1, 4):
                gq, gv = await create_question(
                    session,
                    tenant_id=tenant_id,
                    created_by=user_id,
                    stable_code=f"GOLD-{suffix}-{idx}",
                    item_type="SINGLE_CHOICE",
                    stem_text=f"Mẫu chuẩn {idx}: Cho hàm số $y = x^3 - 3x$. Tìm giá trị cực tiểu.",
                    options=(
                        OptionInput("A", "$y = -2$"),
                        OptionInput("B", "$y = 2$"),
                        OptionInput("C", "$y = 0$"),
                        OptionInput("D", "$y = 1$"),
                    ),
                    answer_schema={"correct_option": "A"},
                    primary_taxonomy_node_id=skill_node.id,
                )
                await session.execute(
                    text(
                        "UPDATE questions SET verification_status='VERIFIED', rights_status='OWNED', "
                        "publication_status='PUBLISHED', current_version_id=:vid WHERE id=:qid"
                    ),
                    {"qid": gq.id, "vid": gv.id},
                )

            # Register a PNG image with header bleed for Draft 1
            asset_view, _ = await register_bronze_asset_from_bytes(
                session,
                tenant_id=tenant_id,
                raw_bytes=_make_png(300, 240),
                filename="bleed.png",
                mime_type="image/png",
                visibility=AssetVisibility.TENANT_PRIVATE,
                correlation_id="test-flow2",
            )
            # Draft 1: Broken LaTeX, wrong TOPIC node, header_bleed diagram
            d1_q, _ = await create_question(
                session,
                tenant_id=tenant_id,
                created_by=user_id,
                stable_code=f"DRAFT-1-{suffix}",
                item_type="SINGLE_CHOICE",
                stem_text=(
                    "Câu 1: (SBT - CTST) Cho đồ thị bên, giải "
                    "\x08egin{cases}\nx = 1\ny = 2\n\\end{cases} với $x \\neq 0$."
                ),
                options=(
                    OptionInput("A", "1"),
                    OptionInput("B", "2"),
                    OptionInput("C", "3"),
                    OptionInput("D", "4"),
                ),
                answer_schema={"correct_option": "A"},
                primary_taxonomy_node_id=topic_node.id,
                asset_ids=(asset_view.id,),
                stem_media=({"asset_id": str(asset_view.id), "alt": "Hình 99", "mime_type": "image/png"},),
            )

            # Draft 2: Fill-in-the-blank ESSAY that should become DRAG_DROP
            d2_q, _ = await create_question(
                session,
                tenant_id=tenant_id,
                created_by=user_id,
                stable_code=f"DRAFT-2-{suffix}",
                item_type="ESSAY",
                stem_text="Điền vào chỗ trống:\na) Hàm số đạt cực đại tại {{blank}} và đạt cực tiểu tại {{blank}}.",
                answer_schema={"rubric": "Điền đúng hai điểm cực trị", "max_points": 1.0},
                primary_taxonomy_node_id=topic_node.id,
            )

            # Draft 3: DEFECTIVE_IMAGE where stem requires a diagram -> ARCHIVE
            bad_asset, _ = await register_bronze_asset_from_bytes(
                session,
                tenant_id=tenant_id,
                raw_bytes=_make_png(50, 50),
                filename="bad.png",
                mime_type="image/png",
                visibility=AssetVisibility.TENANT_PRIVATE,
                correlation_id="test-flow2",
            )
            d3_q, _ = await create_question(
                session,
                tenant_id=tenant_id,
                created_by=user_id,
                stable_code=f"DRAFT-3-{suffix}",
                item_type="SINGLE_CHOICE",
                stem_text="Dựa vào hình bên dưới, cho biết giá trị lớn nhất của hàm số.",
                options=(OptionInput("A", "1"), OptionInput("B", "2"), OptionInput("C", "3"), OptionInput("D", "4")),
                answer_schema={"correct_option": "B"},
                asset_ids=(bad_asset.id,),
                stem_media=({"asset_id": str(bad_asset.id), "alt": "Hình 1", "mime_type": "image/png"},),
            )

        # --- Process Draft 1 via Kafka message record + mock Vision/Text AI -----------------------
        producer = _FakeProducer()
        solver1 = _FakeSolver(
            vision_replies=[{"label": "VALID_DIAGRAM", "crop_box_1000": [50, 150, 950, 950], "reason": "bleed"}],
            text_reply={
                "archive_reason": None,
                "stem_text": r"Cho đồ thị bên, giải $\begin{cases} x = 1 \\ y = 2 \end{cases}$ với $x \neq 0$.",
                "options": [
                    {"key": "A", "text": "1"},
                    {"key": "B", "text": "2"},
                    {"key": "C", "text": "3"},
                    {"key": "D", "text": "4"},
                ],
                "item_type": "SINGLE_CHOICE",
                "skill_taxonomy_id": str(skill_node.id),
                "difficulty_level": "TH",
                "is_drag_drop": False,
            },
        )
        msg1 = KafkaMessageRecord(
            topic="h2edu.questions.ingested.v1",
            partition=0,
            offset=1,
            key=str(d1_q.id),
            payload={"tenant_id": str(tenant_id), "question_id": str(d1_q.id)},
        )
        out1 = await process_ingested_message(msg1, solver=solver1, producer=producer)  # type: ignore[arg-type]
        assert out1 is not None and out1.status == "REPAIRED"
        assert out1.primary_taxonomy_node_id == skill_node.id
        # Golden Exemplars must appear in the text audit prompt!
        assert any("Mẫu chuẩn 1" in p for p in solver1.prompts_seen)
        assert any("Dạng 1: Tìm cực trị" in p for p in solver1.prompts_seen)
        assert len(producer.sent) == 1
        assert producer.sent[0][0] == "h2edu.questions.repaired.v1"

        # Verify Draft 1 persisted cropped asset_id, alt="Hình 1", SKILL id, clean LaTeX, Outbox event
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            q1_db = await session.scalar(select(Question).where(Question.id == d1_q.id))
            v1_db = await session.scalar(select(QuestionVersion).where(QuestionVersion.question_id == d1_q.id))
            outbox_rows = (
                await session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_id == d1_q.id,
                        OutboxEvent.event_type == "question.repaired",
                    )
                )
            ).all()
            assert q1_db is not None and q1_db.primary_taxonomy_node_id == skill_node.id
            assert v1_db is not None
            media = v1_db.stem_json.get("media") or []
            assert len(media) == 1
            assert media[0]["alt"] == "Hình 1"
            assert media[0]["asset_id"] != str(asset_view.id)  # replaced by newly cropped PNG asset
            assert len(outbox_rows) == 1

        # --- Process Draft 2: multi-blank DRAG_DROP conversion -----------------------------------
        solver2 = _FakeSolver(
            text_reply={
                "archive_reason": None,
                "stem_text": "Điền vào chỗ trống:",
                "options": [],
                "item_type": "ESSAY",
                "skill_taxonomy_id": str(skill_node.id),
                "is_drag_drop": True,
                "drag_drop": {
                    "kind": "FILL_BLANK",
                    "slots": [{"key": "a", "prompt": "Hàm số đạt cực đại tại {{blank}} và cực tiểu tại {{blank}}."}],
                    "answers": {"a": ["$x = -1$", "$x = 1$"]},
                    "bank": ["$x = -1$", "$x = 1$"],
                },
            }
        )
        out2 = await repair_draft_question(
            tenant_id=tenant_id,
            question_id=d2_q.id,
            solver=solver2,
            producer=producer,  # type: ignore[arg-type]
        )
        assert out2.status == "REPAIRED"
        assert out2.item_type == "ESSAY"
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            q2_db = await session.scalar(select(Question).where(Question.id == d2_q.id))
            v2_db = await session.scalar(select(QuestionVersion).where(QuestionVersion.question_id == d2_q.id))
            a2_db = await session.scalar(
                select(QuestionVersionAnswer).where(QuestionVersionAnswer.question_version_id == v2_db.id)
            )
            assert q2_db is not None and "DRAG_DROP" in q2_db.exam_framework_tags
            dd = v2_db.stem_json["drag_drop"]
            assert "answers" not in dd
            assert [s["key"] for s in dd["slots"]] == ["a1", "a2"]
            assert len(dd["bank"]) >= 4
            assert a2_db is not None and a2_db.answer_schema["drag_drop_answers"] == {
                "a1": "$x = -1$",
                "a2": "$x = 1$",
            }

        # --- Process Draft 3: DEFECTIVE_IMAGE -> ARCHIVE -----------------------------------------
        solver3 = _FakeSolver(
            vision_replies=[{"label": "DEFECTIVE_IMAGE", "reason": "corrupt crop"}],
            text_reply={},
        )
        out3 = await repair_draft_question(
            tenant_id=tenant_id,
            question_id=d3_q.id,
            solver=solver3,
            producer=producer,  # type: ignore[arg-type]
        )
        assert out3.status == "ARCHIVED"
        assert out3.archive_reason == "missing_or_corrupt_diagram"
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            q3_db = await session.scalar(select(Question).where(Question.id == d3_q.id))
            v3_db = await session.scalar(select(QuestionVersion).where(QuestionVersion.question_id == d3_q.id))
            a3_db = await session.scalar(
                select(QuestionVersionAnswer).where(QuestionVersionAnswer.question_version_id == v3_db.id)
            )
            assert q3_db is not None and q3_db.publication_status == "ARCHIVED"
            assert a3_db is not None and a3_db.rationale_json["archive_reason"] == "missing_or_corrupt_diagram"

    asyncio.run(scenario())


def test_parse_ingested_kafka_payload_supports_flat_and_envelope_shapes() -> None:
    tid, qid, vid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    flat = parse_ingested_kafka_payload({"tenant_id": str(tid), "question_id": str(qid), "version_id": str(vid)})
    assert flat == (tid, qid, vid)

    envelope = parse_ingested_kafka_payload(
        {
            "event_type": "question.ingested",
            "tenant_id": str(tid),
            "aggregate_id": str(qid),
            "payload": {"question_id": str(qid)},
        }
    )
    assert envelope == (tid, qid, None)
    assert parse_ingested_kafka_payload({"bad": "payload"}) is None


def test_flow2_repairs_physics_scientific_notation_units_sbt_prefix_and_vectors() -> None:
    from app.modules.quality.public import clean_stem_text

    raw_sbt = "(SBT- KNTT) Chọn câu đúng về sóng cơ."
    cleaned_sbt, _o, _sol = repair_stem_and_options(raw_sbt, ())
    assert cleaned_sbt == "Chọn câu đúng về sóng cơ."
    assert clean_stem_text(raw_sbt) == "Chọn câu đúng về sóng cơ."

    raw_phys = (
        "Mật độ 8,50×1028 m-3, điện tích 1,60×10-19 C, khối lượng riêng 9,00×103 kg/m3, "
        "NA=6,02×1023 mol-1, có 7,5×1018 electron và gia tốc 9,8 m/s2. Kết thu được được bảng:"
    )
    fixed = clean_stem_text(raw_phys)
    assert r"8{,}50\times 10^{28}\text{ m}^{-3}" in fixed
    assert r"1{,}60\times 10^{-19}" in fixed
    assert r"9{,}00\times 10^{3}\text{ kg/m}^{3}" in fixed
    assert r"6{,}02\times 10^{23}\text{ mol}^{-1}" in fixed
    assert r"7{,}5\times 10^{18}" in fixed
    assert r"m/s}^{2}" in fixed
    assert "được được" not in fixed

    vec_fixed, _o2, _sol2 = repair_stem_and_options(r"Chứng minh $\vec{OG} = \frac{1}{4}\vec{OA}$ và $\vec{a}$.", ())
    assert r"\overrightarrow{OG}" in vec_fixed
    assert r"\overrightarrow{OA}" in vec_fixed
    assert r"\vec{a}" in vec_fixed

    from app.modules.quality.public import clean_option_text

    broken_opt = r"$$\frac{a_1}{a_2} = \frac{b_1}{b_2} \$\neq $\frac{c_1}{c_2}$$"
    assert clean_option_text(broken_opt) == r"$\frac{a_1}{a_2} = \frac{b_1}{b_2} \neq \frac{c_1}{c_2}$"
    broken_stem = (
        "Cho hai đường thẳng $d_1 : a_1 x + b_1 y + c_1 = 0$ và $d_2 : a_2 x + b_2 y + c_2 = 0$, "
        "với $$a_2$ . $b_2$ . $c_2 \\$\\neq 0. Hai đường thẳng d_1$ và $d_2$ trùng nhau khi$"
    )
    repaired_stem = clean_stem_text(broken_stem)
    assert "$$" not in repaired_stem
    assert r"\$" not in repaired_stem
    assert not repaired_stem.endswith("$")
    assert "$d_1$" in repaired_stem and "$d_2$" in repaired_stem


