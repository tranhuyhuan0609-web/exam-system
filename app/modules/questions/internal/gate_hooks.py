"""C01 hooks for the flow-3 gatekeeper, so the gate never reads the bank's tables itself (one owner per table).

* `load_gate_snapshot`: a draft version with everything the 12 rules need (the answer included: run as ulp_app_rw);
* `apply_classification`: write the SHORT_NUMERIC / ESSAY decision into the draft (never into a frozen version);
* `load_published_fingerprints`: the duplicate fingerprints of the tenant's PUBLISHED questions;
* `probe_assets`: size of the stored images of a version (None: bytes missing or not an image);
* `mark_verified`: VERIFIED + ALLOWED_DERIVATIVE, the two axes the publish gate needs.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterable, Mapping, Sequence

from PIL import Image
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.ai_solver import TaxonomyHint
from app.modules.assets.public import AssetNotFoundError, fetch_asset_bytes, locate_asset
from app.modules.dedup.public import compute_question_hashes
from app.modules.questions.internal.gate_rules import (
    AssetProbe,
    Classification,
    Fingerprint,
    GateSnapshot,
    fingerprint_of_json,
)
from app.modules.questions.internal.models import (
    Question,
    QuestionAsset,
    QuestionOption,
    QuestionVersion,
    QuestionVersionAnswer,
)


async def load_gate_snapshot(session: AsyncSession, version_id: uuid.UUID) -> GateSnapshot | None:
    row = (
        await session.execute(
            select(QuestionVersion, Question, QuestionVersionAnswer)
            .join(Question, Question.id == QuestionVersion.question_id)
            .join(QuestionVersionAnswer, QuestionVersionAnswer.question_version_id == QuestionVersion.id)
            .where(QuestionVersion.id == version_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        return None
    version, question, answer = row
    node_type = None
    code_path = None
    if question.primary_taxonomy_node_id is not None:
        tax_row = (
            await session.execute(
                text("SELECT node_type, code_path::text AS code_path FROM taxonomy_nodes WHERE id = :id"),
                {"id": question.primary_taxonomy_node_id},
            )
        ).one_or_none()
        if tax_row is not None:
            node_type, code_path = tax_row.node_type, tax_row.code_path
    option_keys = (
        await session.scalars(
            text("SELECT option_key FROM question_options WHERE question_version_id = :v ORDER BY sequence_order"),
            {"v": version.id},
        )
    ).all()
    asset_ids = (
        await session.scalars(
            text("SELECT asset_id FROM question_assets WHERE question_version_id = :v"), {"v": version.id}
        )
    ).all()
    return GateSnapshot(
        tenant_id=question.tenant_id,
        question_id=question.id,
        version_id=version.id,
        stable_code=question.stable_code,
        item_type=question.item_type,
        exam_framework_tags=tuple(question.exam_framework_tags or ()),
        taxonomy_node_id=question.primary_taxonomy_node_id,
        taxonomy_node_type=node_type,
        taxonomy_code_path=code_path,
        stem_json=dict(version.stem_json or {}),
        options_json=tuple(dict(o) for o in (version.options_json or ())),
        option_row_keys=tuple(option_keys),
        answer_schema=dict(answer.answer_schema or {}),
        rationale=dict(answer.rationale_json or {}),
        asset_ids=frozenset(asset_ids),
        is_immutable=bool(version.is_immutable),
        publication_status=question.publication_status,
        rights_status=question.rights_status,
    )


async def apply_classification(session: AsyncSession, snapshot: GateSnapshot, new: Classification) -> bool:
    """Store a changed item type / answer / tags in the DRAFT; False (nothing written) when the version is frozen."""
    if snapshot.is_immutable or not new.changed:
        return False
    await session.execute(
        update(Question)
        .where(Question.id == snapshot.question_id)
        .values(item_type=new.item_type, exam_framework_tags=list(new.tags))
    )
    await session.execute(
        update(QuestionVersionAnswer)
        .where(QuestionVersionAnswer.question_version_id == snapshot.version_id)
        .values(answer_schema=new.answer_schema)
    )
    return True


async def mark_verified(session: AsyncSession, question_id: uuid.UUID, *, clear_rights: bool = True) -> None:
    """VERIFIED; with `clear_rights` also ALLOWED_DERIVATIVE (the gate's grant for a publishable question). Without
    it the rights stay as they are (a held question: PENDING_REVIEW until a person decides)."""
    values: dict[str, str] = {"verification_status": "VERIFIED"}
    if clear_rights:
        values["rights_status"] = "ALLOWED_DERIVATIVE"
    await session.execute(update(Question).where(Question.id == question_id).values(**values))


async def load_published_fingerprints(
    session: AsyncSession, tenant_id: uuid.UUID, *, exclude_question_id: uuid.UUID | None = None
) -> set[Fingerprint]:
    rows = (
        await session.execute(
            text(
                "SELECT v.stem_json, v.options_json FROM questions q "
                "JOIN question_versions v ON v.id = q.current_version_id "
                "WHERE q.tenant_id = :t AND q.publication_status = 'PUBLISHED' "
                "AND (CAST(:x AS uuid) IS NULL OR q.id <> CAST(:x AS uuid))"
            ),
            {"t": tenant_id, "x": exclude_question_id},
        )
    ).all()
    return {fingerprint_of_json(r.stem_json or {}, r.options_json or ()) for r in rows}


async def probe_assets(session: AsyncSession, asset_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, AssetProbe | None]:
    """Decode every image to learn its real size; any failure is None (the gate then rejects it)."""
    probes: dict[uuid.UUID, AssetProbe | None] = {}
    for asset_id in asset_ids:
        try:
            location = await locate_asset(session, asset_id=asset_id)
            data = await fetch_asset_bytes(location)
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                role = await session.scalar(text("SELECT asset_role FROM assets WHERE id = :id"), {"id": asset_id})
                probes[asset_id] = AssetProbe(width=image.width, height=image.height, asset_role=role)
        except (AssetNotFoundError, OSError, ValueError):
            probes[asset_id] = None
    return probes


async def load_skill_taxonomy_hints(
    session: AsyncSession,
    *,
    parent_node_id: uuid.UUID | None = None,
) -> list[TaxonomyHint]:
    """Active SKILL taxonomy nodes visible to the tenant, locked under `parent_node_id` when hierarchical."""
    if parent_node_id is not None:
        parent_path = await session.scalar(
            text("SELECT code_path::text FROM taxonomy_nodes WHERE id = :id"),
            {"id": parent_node_id},
        )
        if parent_path and parent_path.startswith("k12."):
            rows = (
                await session.execute(
                    text(
                        "SELECT n.id, n.code, COALESCE(v.name, n.code) AS name "
                        "FROM taxonomy_nodes n "
                        "LEFT JOIN taxonomy_node_versions v "
                        "ON v.taxonomy_node_id = n.id AND v.version_no = n.current_version_no "
                        "WHERE n.is_active = TRUE AND n.node_type = 'SKILL' "
                        "AND n.code_path <@ CAST(:pp AS ltree) "
                        "ORDER BY (n.tenant_id = current_app_tenant_id()) DESC, n.code"
                    ),
                    {"pp": parent_path},
                )
            ).all()
            return [TaxonomyHint(id=r.id, code=r.code, name=r.name) for r in rows]

    rows = (
        await session.execute(
            text(
                "SELECT n.id, n.code, COALESCE(v.name, n.code) AS name "
                "FROM taxonomy_nodes n "
                "LEFT JOIN taxonomy_node_versions v "
                "ON v.taxonomy_node_id = n.id AND v.version_no = n.current_version_no "
                "WHERE n.is_active = TRUE AND n.node_type = 'SKILL' "
                "ORDER BY (n.tenant_id = current_app_tenant_id()) DESC, n.code"
            )
        )
    ).all()
    return [TaxonomyHint(id=r.id, code=r.code, name=r.name) for r in rows]


async def load_golden_exemplars(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    taxonomy_node_id: uuid.UUID | None = None,
    item_type: str | None = None,
    limit: int = 3,
) -> list[dict[str, object]]:
    """Fetch up to `limit` verified PUBLISHED questions from the Golden Corpus matching topic and item_type."""
    rows = (
        await session.execute(
            text(
                "SELECT q.stable_code, q.item_type, q.primary_taxonomy_node_id, q.exam_framework_tags, "
                "v.stem_json, v.options_json, a.answer_schema "
                "FROM questions q "
                "JOIN question_versions v ON v.id = q.current_version_id "
                "JOIN question_version_answers a ON a.question_version_id = v.id "
                "WHERE q.tenant_id = :t AND q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED' "
                "ORDER BY (q.primary_taxonomy_node_id = CAST(:tax AS uuid)) DESC NULLS LAST, "
                "(q.item_type = :it) DESC NULLS LAST, q.stable_code "
                "LIMIT :lim"
            ),
            {"t": tenant_id, "tax": taxonomy_node_id, "it": item_type or "", "lim": limit},
        )
    ).mappings().all()
    return [dict(r) for r in rows]


async def apply_draft_repairs(
    session: AsyncSession,
    snapshot: GateSnapshot,
    *,
    item_type: str,
    taxonomy_node_id: uuid.UUID | None,
    exam_framework_tags: Sequence[str],
    stem_json: Mapping[str, object],
    options_json: Sequence[Mapping[str, str]],
    answer_schema: Mapping[str, object],
) -> None:
    """Persist Flow 2's normalized stem, options, media, answer, item_type, taxonomy and tags into a mutable DRAFT."""
    if snapshot.is_immutable:
        return
    await session.execute(
        update(Question)
        .where(Question.id == snapshot.question_id)
        .values(
            item_type=item_type,
            primary_taxonomy_node_id=taxonomy_node_id,
            exam_framework_tags=list(dict.fromkeys(exam_framework_tags)),
        )
    )
    stem_text = str(stem_json.get("text", ""))
    option_texts = [str(o.get("text", "")) for o in options_json]
    hashes = compute_question_hashes(stem_text, option_texts)
    await session.execute(
        update(QuestionVersion)
        .where(QuestionVersion.id == snapshot.version_id)
        .values(
            stem_json=dict(stem_json),
            options_json=[{"key": str(o["key"]), "text": str(o["text"])} for o in options_json],
            content_hash=hashes.content_hash,
            structural_hash=hashes.structural_hash,
            change_reason="flow2-auto-repair",
        )
    )
    await session.execute(delete(QuestionOption).where(QuestionOption.question_version_id == snapshot.version_id))
    for order, opt in enumerate(options_json, start=1):
        await session.execute(
            insert(QuestionOption).values(
                tenant_id=snapshot.tenant_id,
                question_version_id=snapshot.version_id,
                option_key=str(opt["key"]),
                content_json={"text": str(opt["text"])},
                sequence_order=order,
            )
        )
    media_entries = [m for m in (stem_json.get("media") or ()) if isinstance(m, Mapping)]
    media_asset_ids: list[uuid.UUID] = []
    for m in media_entries:
        try:
            media_asset_ids.append(uuid.UUID(str(m.get("asset_id"))))
        except ValueError:
            continue
    await session.execute(delete(QuestionAsset).where(QuestionAsset.question_version_id == snapshot.version_id))
    for aid in dict.fromkeys(media_asset_ids):
        await session.execute(
            insert(QuestionAsset).values(
                tenant_id=snapshot.tenant_id,
                question_version_id=snapshot.version_id,
                asset_id=aid,
            )
        )
    await session.execute(
        update(QuestionVersionAnswer)
        .where(QuestionVersionAnswer.question_version_id == snapshot.version_id)
        .values(answer_schema=dict(answer_schema))
    )
