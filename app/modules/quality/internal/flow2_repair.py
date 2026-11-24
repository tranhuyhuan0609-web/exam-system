"""Luồng 2 (Flow 2): AI Audit, Multimodal Repair & Golden Few-Shot Worker.

Consumes `DRAFT` questions from Kafka topic `h2edu.questions.ingested.v1` (or runs directly on pending
DB drafts), repairs LaTeX & media with Gemini + Golden Few-Shot + Pillow, repairs `SKILL` taxonomy &
item types (`DRAG_DROP`, `CLUSTER_TRUE_FALSE`, etc.) or `ARCHIVE`s unrepairable drafts, stores the result
in Postgres + transactional Outbox, and publishes to Kafka topic `h2edu.questions.repaired.v1`.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.config import get_settings
from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import TOPIC_INGESTED, TOPIC_REPAIRED
from app.infrastructure.ai_solver import AiProviderError, AiSolver
from app.infrastructure.kafka_bus import (
    KafkaJsonConsumer,
    KafkaJsonProducer,
    KafkaMessageRecord,
    ensure_topics,
)
from app.modules.outbox.public import enqueue
from app.modules.quality.internal.draft_normalizer import (
    build_drag_drop_payload,
    detect_damage_reason,
    extract_cluster_tf_statements,
    infer_drag_drop_from_text,
    normalize_latex_and_subitems,
    repair_stem_and_options,
)
from app.modules.quality.internal.golden_retriever import (
    GoldenExemplarRetriever,
    GoldenFewShotBundle,
    select_skill_candidates,
)
from app.modules.quality.internal.vision_media_gate import (
    VisionMediaGate,
    load_media_inputs,
    persist_cropped_assets,
)
from app.modules.questions.public import (
    DraftRepairContext,
    apply_repaired_draft,
    archive_damaged_draft,
    fetch_draft_repair_context,
    list_audit_candidates,
)
from app.modules.taxonomy.public import TaxonomyHintRecord, list_taxonomy_hints
from app.platform.tenancy import DbRole, active_tenant_ids, tenant_transaction

log = logging.getLogger(__name__)

QUESTION_REPAIRED_EVENT = "question.repaired"
VALID_ITEM_TYPES = frozenset({"SINGLE_CHOICE", "MULTIPLE_SELECT", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"})
_DEFAULT_TF_KEYS = ("a", "b", "c", "d")


@dataclass(frozen=True, slots=True)
class RepairOutcome:
    """Summary of one question processed by Luồng 2."""

    question_id: uuid.UUID
    version_id: uuid.UUID
    tenant_id: uuid.UUID
    status: str  # "REPAIRED" | "ARCHIVED" | "SKIPPED"
    item_type: str
    primary_taxonomy_node_id: uuid.UUID | None
    repaired_fields: tuple[str, ...]
    archive_reason: str | None = None
    emitted_event: dict[str, Any] | None = None


def parse_ingested_kafka_payload(payload: Mapping[str, Any]) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None] | None:
    """Extract `(tenant_id, question_id, version_id)` from flat or EventEnvelopeContract Kafka payloads."""
    inner = payload.get("payload") if isinstance(payload.get("payload"), Mapping) else {}
    raw_tenant = payload.get("tenant_id") or inner.get("tenant_id")
    raw_question = payload.get("question_id") or inner.get("question_id") or payload.get("aggregate_id")
    raw_version = payload.get("version_id") or inner.get("version_id")
    try:
        tenant_id = uuid.UUID(str(raw_tenant))
        question_id = uuid.UUID(str(raw_question))
        version_id = uuid.UUID(str(raw_version)) if raw_version else None
    except (TypeError, ValueError):
        return None
    return tenant_id, question_id, version_id


def _build_flow2_prompt(
    *,
    ctx: DraftRepairContext,
    stem_text: str,
    options: Sequence[tuple[str, str]],
    media_count: int,
    bundle: GoldenFewShotBundle,
    skill_candidates: Sequence[TaxonomyHintRecord],
) -> str:
    skill_lines = [
        {"id": str(s.id), "code": s.code, "code_path": s.code_path, "name": s.name}
        for s in skill_candidates
    ]
    current_payload = {
        "item_type": ctx.item_type,
        "exam_framework_tags": list(ctx.exam_framework_tags),
        "stem_text": stem_text,
        "options": [{"key": k, "text": v} for k, v in options],
        "answer_schema": ctx.answer_schema,
        "media_count": media_count,
    }
    return (
        "Bạn là Senior AI Audit & Repair Engine (Luồng 2) chuẩn hóa câu hỏi `DRAFT` theo bộ Golden Corpus.\n\n"
        "=== 1. GOLDEN FEW-SHOT EXEMPLARS (MẪU CHUẨN ĐỐI CHIẾU) ===\n"
        f"{bundle.format_for_prompt()}\n\n"
        "=== 2. DANH SÁCH DẠNG BÀI CẤP `SKILL` HỢP LỆ ===\n"
        f"{json.dumps(skill_lines, ensure_ascii=False)}\n\n"
        "=== 3. CÂU HỎI `DRAFT` CẦN SỬA ===\n"
        f"{json.dumps(current_payload, ensure_ascii=False)}\n\n"
        "NHIỆM VỤ BẮT BUỘC:\n"
        "1. Chuẩn hóa LaTeX & văn bản: đặt công thức trong `$...$`, sửa lỗi font/escaped JSON, bỏ tiền tố "
        "`Câu 1:`/`(SBT...)` và bỏ `Lời giải:`/`Trả lời:` bị dính vào đề.\n"
        "2. Phát hiện câu hỏng không thể dùng: nếu yêu cầu tự vẽ đồ thị/bảng biến thiên trên giấy (`plot_graph`), "
        "chỉ là lời giải chép nhầm (`solution_as_stem`), hoặc đề dẫn chiếu hình vẽ nhưng `media_count == 0` "
        "(`missing_or_corrupt_diagram`), đặt `archive_reason`.\n"
        "3. Chọn `skill_taxonomy_id` đúng nhất từ danh sách `SKILL` ở trên (hoặc giữ nguyên nếu đã đúng).\n"
        "4. Kiểm tra `item_type`:\n"
        "   - Nếu là câu 4 ý a) b) c) d) hỏi Đúng/Sai bị lạc sang `SINGLE_CHOICE` hoặc `ESSAY` -> chuyển sang "
        "`CLUSTER_TRUE_FALSE`, trả về `options` key `a..d` và `cluster_tf_statements`: `{\"a\": true/false, ...}` "
        "(nếu xác định được).\n"
        "   - Nếu là bài Điền khuyết (`......`, `{{blank}}`) hoặc Nối cột A-B (`Cột A - Cột B`, `Hãy nối...`) -> "
        'set `is_drag_drop: true`, `item_type: "ESSAY"`, `drag_drop: {"kind": "FILL_BLANK"|"MATCHING", '
        '"bank": [...], "slots": [{"key": ..., "prompt": ...}], "answers": {key: token}}`.\n'
        "     LƯU Ý DRAG_DROP: với FILL_BLANK, mỗi `slot.prompt` chỉ được chứa ĐÚNG MỘT `{{blank}}` (nếu một câu "
        "có nhiều chỗ trống phải tách thành `a1`, `a2`, ...); nếu `len(slots) <= 2` phải thêm phương án nhiễu "
        "để `len(bank) >= 4`.\n\n"
        "Trả về DUY NHẤT 1 JSON object:\n"
        "{\n"
        '  "archive_reason": null | "plot_graph" | "solution_as_stem" | "missing_or_corrupt_diagram",\n'
        '  "stem_text": "...",\n'
        '  "options": [{"key": "A", "text": "..."}],\n'
        '  "item_type": "SINGLE_CHOICE" | "CLUSTER_TRUE_FALSE" | "SHORT_NUMERIC" | "ESSAY",\n'
        '  "skill_taxonomy_id": "<uuid>" | null,\n'
        '  "difficulty_level": "NB" | "TH" | "VD" | "VDC" | null,\n'
        '  "is_drag_drop": false,\n'
        '  "drag_drop": null | {"kind": "FILL_BLANK"|"MATCHING", "bank": [...], "slots": [...], "answers": {...}},\n'
        '  "cluster_tf_statements": null | {"a": true, "b": false, "c": true, "d": false}\n'
        "}"
    )


def _resolve_skill_id(
    ai_value: Any,
    skill_candidates: Sequence[TaxonomyHintRecord],
    all_records: Sequence[TaxonomyHintRecord],
    fallback_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if not isinstance(ai_value, str) or not ai_value.strip():
        return fallback_id
    raw = ai_value.strip()
    by_id = {str(r.id): r for r in all_records}
    by_code = {r.code.lower(): r for r in all_records}
    if raw in by_id:
        return by_id[raw].id
    if raw.lower() in by_code:
        return by_code[raw.lower()].id
    for cand in skill_candidates:
        if raw.lower() == cand.name.lower():
            return cand.id
    return fallback_id


def _build_repaired_envelope(
    *,
    tenant_id: uuid.UUID,
    question_id: uuid.UUID,
    version_id: uuid.UUID,
    item_type: str,
    publication_status: str,
    primary_taxonomy_node_id: uuid.UUID | None,
    exam_framework_tags: Sequence[str],
    repaired_fields: Sequence[str],
    archive_reason: str | None = None,
    correlation_id: str | None = None,
) -> EventEnvelopeContract:
    return EventEnvelopeContract(
        event_type=QUESTION_REPAIRED_EVENT,
        schema_version=1,
        tenant_id=tenant_id,
        aggregate_type="QUESTION",
        aggregate_id=question_id,
        correlation_id=correlation_id or f"flow2-{question_id.hex[:12]}",
        payload={
            "tenant_id": str(tenant_id),
            "question_id": str(question_id),
            "version_id": str(version_id),
            "item_type": item_type,
            "publication_status": publication_status,
            "primary_taxonomy_node_id": str(primary_taxonomy_node_id) if primary_taxonomy_node_id else None,
            "exam_framework_tags": list(exam_framework_tags),
            "repaired_fields": list(repaired_fields),
            "archive_reason": archive_reason,
        },
    )


async def repair_draft_question(
    *,
    tenant_id: uuid.UUID,
    question_id: uuid.UUID,
    version_id: uuid.UUID | None = None,
    solver: AiSolver | None = None,
    producer: KafkaJsonProducer | None = None,
    retriever: GoldenExemplarRetriever | None = None,
    correlation_id: str | None = None,
) -> RepairOutcome:
    """Execute the 3-phase Luồng 2 repair pipeline for a single DRAFT question."""
    active_solver = solver if solver is not None else AiSolver()
    active_retriever = retriever if retriever is not None else GoldenExemplarRetriever()

    # --- Phase 1: Short DB read transaction -------------------------------------------------------
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        ctx = await fetch_draft_repair_context(session, question_id=question_id, version_id=version_id)
        if ctx is None or ctx.is_immutable or ctx.publication_status != "DRAFT":
            resolved_vid = ctx.version_id if ctx else (version_id or question_id)
            return RepairOutcome(
                question_id=question_id,
                version_id=resolved_vid,
                tenant_id=tenant_id,
                status="SKIPPED",
                item_type=ctx.item_type if ctx else "SINGLE_CHOICE",
                primary_taxonomy_node_id=ctx.primary_taxonomy_node_id if ctx else None,
                repaired_fields=(),
            )
        taxonomy_records = await list_taxonomy_hints(session, limit=1000)
        stem_txt_raw = str(ctx.stem_json.get("text", ""))
        opts_raw = tuple((str(o.get("key", "")), str(o.get("text", ""))) for o in ctx.options_json)
        bundle = await active_retriever.retrieve(
            session,
            tenant_id=tenant_id,
            stem_text=stem_txt_raw,
            item_type=ctx.item_type,
            primary_taxonomy_node_id=ctx.primary_taxonomy_node_id,
            taxonomy_records=taxonomy_records,
            exclude_question_id=question_id,
            limit=4,
        )
        raw_media = ctx.stem_json.get("media") if isinstance(ctx.stem_json.get("media"), list) else []
        loaded_assets = await load_media_inputs(session, raw_media)

    # --- Phase 2: Vision + Normalizer + Golden Few-Shot AI Repair (ZERO DB transaction) ----------
    repaired_fields: list[str] = []
    vision_gate = VisionMediaGate(active_solver)
    vision_out = await vision_gate.analyze_media(
        stem_text=stem_txt_raw,
        options=opts_raw,
        loaded_assets=loaded_assets,
    )
    if vision_out.decisions:
        repaired_fields.append("media")

    clean_stem, clean_opts, was_solution_only = repair_stem_and_options(vision_out.stem_text, vision_out.options)
    if clean_stem != stem_txt_raw:
        repaired_fields.append("stem_text")
    if clean_opts != opts_raw:
        repaired_fields.append("options")

    target_item_type = ctx.item_type
    target_tags = list(ctx.exam_framework_tags)
    target_skill_id = ctx.primary_taxonomy_node_id or bundle.matched_taxonomy_id
    target_difficulty = ctx.difficulty_level
    target_answer_schema = dict(ctx.answer_schema)
    target_drag_drop: dict[str, Any] | None = (
        dict(ctx.stem_json["drag_drop"]) if isinstance(ctx.stem_json.get("drag_drop"), dict) else None
    )
    ai_archive_reason: str | None = None

    skill_candidates = select_skill_candidates(
        clean_stem,
        taxonomy_records,
        current_node_id=ctx.primary_taxonomy_node_id,
    )

    if active_solver.has_provider and not was_solution_only:
        prompt = _build_flow2_prompt(
            ctx=ctx,
            stem_text=clean_stem,
            options=clean_opts,
            media_count=len(vision_out.kept_media),
            bundle=bundle,
            skill_candidates=skill_candidates,
        )
        try:
            ai_json, _prov = await active_solver.ask_json(prompt)
        except AiProviderError as exc:
            log.warning("Flow 2 AI audit skipped for %s: %s", question_id, exc)
            ai_json = {}

        if isinstance(ai_json, Mapping):
            raw_archive = ai_json.get("archive_reason")
            if isinstance(raw_archive, str) and raw_archive.strip() in (
                "plot_graph",
                "solution_as_stem",
                "missing_or_corrupt_diagram",
            ):
                ai_archive_reason = raw_archive.strip()

            ai_stem = ai_json.get("stem_text")
            if isinstance(ai_stem, str) and ai_stem.strip():
                normalized_ai_stem = normalize_latex_and_subitems(ai_stem)
                if normalized_ai_stem and normalized_ai_stem != clean_stem:
                    clean_stem = normalized_ai_stem
                    if "stem_text" not in repaired_fields:
                        repaired_fields.append("stem_text")

            ai_opts = ai_json.get("options")
            if isinstance(ai_opts, Sequence) and not isinstance(ai_opts, (str, bytes)):
                parsed_opts = []
                for entry in ai_opts:
                    if isinstance(entry, Mapping) and entry.get("key") is not None:
                        parsed_opts.append(
                            (str(entry["key"]).strip(), normalize_latex_and_subitems(str(entry.get("text", ""))))
                        )
                if parsed_opts and tuple(parsed_opts) != clean_opts:
                    clean_opts = tuple(parsed_opts)
                    if "options" not in repaired_fields:
                        repaired_fields.append("options")

            chosen_skill = _resolve_skill_id(
                ai_json.get("skill_taxonomy_id"),
                skill_candidates,
                taxonomy_records,
                target_skill_id,
            )
            if chosen_skill is not None and chosen_skill != target_skill_id:
                target_skill_id = chosen_skill
                repaired_fields.append("primary_taxonomy_node_id")

            raw_diff = ai_json.get("difficulty_level")
            if isinstance(raw_diff, str) and raw_diff.strip().upper() in ("NB", "TH", "VD", "VDC"):
                if raw_diff.strip().upper() != target_difficulty:
                    target_difficulty = raw_diff.strip().upper()
                    repaired_fields.append("difficulty_level")

            raw_type = str(ai_json.get("item_type") or "").strip().upper()
            if raw_type in VALID_ITEM_TYPES and raw_type != target_item_type:
                target_item_type = raw_type
                repaired_fields.append("item_type")

            if ai_json.get("is_drag_drop") and isinstance(ai_json.get("drag_drop"), Mapping):
                dd_spec = ai_json["drag_drop"]
                dd_bank = dd_spec.get("bank")
                dd_built = build_drag_drop_payload(
                    kind=str(dd_spec.get("kind") or "FILL_BLANK"),
                    stem_text=clean_stem,
                    slots=dd_spec.get("slots") if isinstance(dd_spec.get("slots"), Sequence) else (),
                    answers=dd_spec.get("answers") if isinstance(dd_spec.get("answers"), Mapping) else {},
                    bank=[str(x) for x in dd_bank] if isinstance(dd_bank, Sequence) else (),
                    existing_tags=target_tags,
                    max_points=float(target_answer_schema.get("max_points", 1.0) or 1.0),
                )
                target_item_type = "ESSAY"
                target_tags = list(dd_built.exam_framework_tags)
                target_drag_drop = dd_built.drag_drop
                target_answer_schema = dd_built.answer_schema
                clean_opts = ()
                repaired_fields.extend(["drag_drop", "item_type", "exam_framework_tags"])
            elif target_item_type == "CLUSTER_TRUE_FALSE" and isinstance(ai_json.get("cluster_tf_statements"), Mapping):
                tf_map = {
                    k: bool(v)
                    for k, v in ai_json["cluster_tf_statements"].items()
                    if str(k).lower() in _DEFAULT_TF_KEYS and isinstance(v, bool)
                }
                if set(tf_map.keys()) == set(_DEFAULT_TF_KEYS):
                    target_answer_schema = {"statements": tf_map}
                    repaired_fields.append("answer_schema")

    # Deterministic type repair fallback when AI didn't convert inline True/False or DRAG_DROP.
    if target_drag_drop is None:
        dd_inferred = infer_drag_drop_from_text(
            stem_text=clean_stem,
            existing_tags=target_tags,
            answer_schema=target_answer_schema,
        )
        if dd_inferred is not None:
            clean_stem = dd_inferred.stem_text
            target_item_type = "ESSAY"
            target_tags = list(dd_inferred.exam_framework_tags)
            target_drag_drop = dd_inferred.drag_drop
            target_answer_schema = dd_inferred.answer_schema
            clean_opts = ()
            for f in ("drag_drop", "item_type", "exam_framework_tags"):
                if f not in repaired_fields:
                    repaired_fields.append(f)

    if target_drag_drop is None and target_item_type in ("SINGLE_CHOICE", "ESSAY"):
        extracted_tf = extract_cluster_tf_statements(clean_stem)
        if extracted_tf is not None:
            lead, tf_opts = extracted_tf
            clean_stem = lead
            clean_opts = tf_opts
            target_item_type = "CLUSTER_TRUE_FALSE"
            if "statements" not in target_answer_schema:
                target_answer_schema = {"statements": {k: False for k, _ in tf_opts}}
            for f in ("item_type", "options", "stem_text"):
                if f not in repaired_fields:
                    repaired_fields.append(f)

    # Check SKILL node lock via keyword matching if primary_taxonomy_node_id is still missing or non-SKILL.
    by_id = {r.id: r for r in taxonomy_records}
    if target_skill_id is None or (target_skill_id in by_id and by_id[target_skill_id].node_type != "SKILL"):
        if skill_candidates:
            # Prefer a descendant SKILL under target_skill_id if one exists.
            cur_path = by_id[target_skill_id].code_path if target_skill_id in by_id else ""
            desc = next(
                (s for s in skill_candidates if cur_path and s.code_path.startswith(cur_path + ".")),
                None,
            )
            if desc is not None:
                target_skill_id = desc.id
                if "primary_taxonomy_node_id" not in repaired_fields:
                    repaired_fields.append("primary_taxonomy_node_id")

    # Damage check -> ARCHIVE decision
    archive_reason = ai_archive_reason or detect_damage_reason(
        stem_text=clean_stem,
        item_type=target_item_type,
        options=clean_opts,
        was_solution_only=was_solution_only,
        valid_media_count=len(vision_out.kept_media),
        had_defective_image=vision_out.had_defective_image,
    )

    corr_id = correlation_id or f"flow2-{question_id.hex[:12]}"
    repaired_fields_unique = tuple(dict.fromkeys(repaired_fields))

    # --- Phase 3: Short DB write transaction + Outbox enqueue -------------------------------------
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        if archive_reason is not None:
            await archive_damaged_draft(
                session,
                question_id=question_id,
                version_id=ctx.version_id,
                reason=archive_reason,
                rationale_patch={
                    "flow2_decisions": [
                        {
                            "asset_id": str(d.asset_id),
                            "label": d.label,
                            "kept": d.kept,
                            "cropped": d.cropped,
                            "reason": d.reason,
                        }
                        for d in vision_out.decisions
                    ]
                },
            )
            envelope = _build_repaired_envelope(
                tenant_id=tenant_id,
                question_id=question_id,
                version_id=ctx.version_id,
                item_type=ctx.item_type,
                publication_status="ARCHIVED",
                primary_taxonomy_node_id=target_skill_id,
                exam_framework_tags=target_tags,
                repaired_fields=("publication_status",),
                archive_reason=archive_reason,
                correlation_id=corr_id,
            )
            await enqueue(session, envelope)
            status_out = "ARCHIVED"
        else:
            persisted_media = await persist_cropped_assets(
                session,
                tenant_id=tenant_id,
                kept_media=vision_out.kept_media,
                pending_crops=vision_out.pending_crops,
                correlation_id=corr_id,
            )
            new_stem_json: dict[str, Any] = {"text": clean_stem}
            if persisted_media:
                new_stem_json["media"] = persisted_media
            if target_drag_drop is not None:
                # Never leave "answers" inside stem_json["drag_drop"] (anti-cheat separation).
                new_stem_json["drag_drop"] = {
                    k: v for k, v in target_drag_drop.items() if k != "answers"
                }

            kept_asset_ids = [
                uuid.UUID(str(m["asset_id"]))
                for m in persisted_media
                if isinstance(m.get("asset_id"), (str, uuid.UUID))
            ]
            merged_rationale = {
                **dict(ctx.rationale_json or {}),
                "flow2_repaired_fields": list(repaired_fields_unique),
                "flow2_exemplar_count": len(bundle.exemplars),
            }
            await apply_repaired_draft(
                session,
                question_id=question_id,
                version_id=ctx.version_id,
                item_type=target_item_type,
                primary_taxonomy_node_id=target_skill_id,
                exam_framework_tags=target_tags,
                difficulty_level=target_difficulty,
                stem_json=new_stem_json,
                options=clean_opts,
                answer_schema=target_answer_schema,
                rationale_json=merged_rationale,
                asset_ids=kept_asset_ids,
                change_reason=f"flow2_repair:{','.join(repaired_fields_unique) or 'normalized'}",
            )
            envelope = _build_repaired_envelope(
                tenant_id=tenant_id,
                question_id=question_id,
                version_id=ctx.version_id,
                item_type=target_item_type,
                publication_status="DRAFT",
                primary_taxonomy_node_id=target_skill_id,
                exam_framework_tags=target_tags,
                repaired_fields=repaired_fields_unique,
                archive_reason=None,
                correlation_id=corr_id,
            )
            await enqueue(session, envelope)
            status_out = "REPAIRED"

    # --- Phase 4: Publish to Kafka OUTSIDE DB transaction ----------------------------------------
    kafka_payload = envelope.model_dump(mode="json")
    if producer is not None:
        await producer.publish(TOPIC_REPAIRED, kafka_payload, key=str(question_id))

    return RepairOutcome(
        question_id=question_id,
        version_id=ctx.version_id,
        tenant_id=tenant_id,
        status=status_out,
        item_type=target_item_type if status_out != "ARCHIVED" else ctx.item_type,
        primary_taxonomy_node_id=target_skill_id,
        repaired_fields=repaired_fields_unique,
        archive_reason=archive_reason,
        emitted_event=kafka_payload,
    )


async def process_ingested_message(
    record: KafkaMessageRecord,
    *,
    solver: AiSolver | None = None,
    producer: KafkaJsonProducer | None = None,
) -> RepairOutcome | None:
    """Handle one Kafka message from `h2edu.questions.ingested.v1`."""
    parsed = parse_ingested_kafka_payload(record.payload)
    if parsed is None:
        log.warning("Invalid Flow 2 ingested payload on %s@%s: %s", record.topic, record.offset, record.payload)
        return None
    tenant_id, question_id, version_id = parsed
    return await repair_draft_question(
        tenant_id=tenant_id,
        question_id=question_id,
        version_id=version_id,
        solver=solver,
        producer=producer,
        correlation_id=f"kafka-{record.partition}-{record.offset}",
    )


async def run_flow2_batch_from_db(
    *,
    tenant_id: uuid.UUID | None = None,
    limit: int = 20,
    solver: AiSolver | None = None,
    producer: KafkaJsonProducer | None = None,
) -> list[RepairOutcome]:
    """Process pending DRAFT questions directly from DB (for backfill or `--once` mode)."""
    tenants = [tenant_id] if tenant_id is not None else await active_tenant_ids()
    outcomes: list[RepairOutcome] = []
    for tid in tenants:
        async with tenant_transaction(tid, role=DbRole.APP_RW) as session:
            candidates = await list_audit_candidates(session, limit=limit)
        for cand in candidates:
            outcome = await repair_draft_question(
                tenant_id=tid,
                question_id=cand.question_id,
                version_id=cand.version_id,
                solver=solver,
                producer=producer,
            )
            outcomes.append(outcome)
    return outcomes


async def run_flow2_kafka_once(
    *,
    solver: AiSolver | None = None,
    consumer: KafkaJsonConsumer | None = None,
    producer: KafkaJsonProducer | None = None,
    max_records: int = 20,
    timeout_ms: int = 1000,
) -> list[RepairOutcome]:
    """Poll one batch from `h2edu.questions.ingested.v1`, repair, and emit to `h2edu.questions.repaired.v1`."""
    settings = get_settings()
    active_solver = solver if solver is not None else AiSolver()
    outcomes: list[RepairOutcome] = []

    async def _handle(prod: KafkaJsonProducer | None, msg: KafkaMessageRecord) -> None:
        res = await process_ingested_message(msg, solver=active_solver, producer=prod)
        if res is not None:
            outcomes.append(res)

    if consumer is not None and producer is not None:
        await consumer.poll_and_handle(
            lambda m: _handle(producer, m),
            timeout_ms=timeout_ms,
            max_records=max_records,
        )
        return outcomes

    await ensure_topics(
        settings.kafka_bootstrap_servers,
        (TOPIC_INGESTED, TOPIC_REPAIRED),
    )

    async with KafkaJsonProducer(settings.kafka_bootstrap_servers) as own_prod:
        active_prod = producer or own_prod
        if consumer is not None:
            await consumer.poll_and_handle(
                lambda m: _handle(active_prod, m),
                timeout_ms=timeout_ms,
                max_records=max_records,
            )
        else:
            async with KafkaJsonConsumer(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topic=TOPIC_INGESTED,
                group_id="h2edu-flow2-repairer",
            ) as own_cons:
                await own_cons.poll_and_handle(
                    lambda m: _handle(active_prod, m),
                    timeout_ms=timeout_ms,
                    max_records=max_records,
                )
    return outcomes
