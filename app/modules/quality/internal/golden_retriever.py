"""Golden Few-Shot Exemplar Retriever for Flow 2 (C02)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.ai_solver import TaxonomyHint, keyword_topic
from app.modules.questions.public import GoldenExemplarRecord, query_golden_exemplars
from app.modules.taxonomy.public import TaxonomyHintRecord


def to_ai_taxonomy_hints(records: Sequence[TaxonomyHintRecord]) -> tuple[TaxonomyHint, ...]:
    """Convert B04 taxonomy hint records to AI solver `TaxonomyHint` tuples."""
    return tuple(
        TaxonomyHint(
            id=r.id,
            code=r.code,
            name=r.name,
            aliases=r.aliases,
            code_path=r.code_path,
        )
        for r in records
    )


def select_skill_candidates(
    stem_text: str,
    records: Sequence[TaxonomyHintRecord],
    *,
    current_node_id: uuid.UUID | None = None,
    limit: int = 25,
) -> tuple[TaxonomyHintRecord, ...]:
    """Select `SKILL`-level nodes (scoped cleanly around the current branch or keyword matches)."""
    by_id = {r.id: r for r in records}
    skills = [r for r in records if r.node_type == "SKILL"]
    if not skills:
        skills = list(records)

    chosen: list[TaxonomyHintRecord] = []
    seen: set[uuid.UUID] = set()

    if current_node_id is not None and current_node_id in by_id:
        cur = by_id[current_node_id]
        prefix = ".".join(cur.code_path.split(".")[:3]) if cur.code_path else ""
        branch_matches = [
            r
            for r in skills
            if (cur.code_path and r.code_path.startswith(cur.code_path + "."))
            or (prefix and r.code_path.startswith(prefix))
        ]
        for r in branch_matches:
            if r.id not in seen:
                chosen.append(r)
                seen.add(r.id)

    ai_hints = to_ai_taxonomy_hints(skills)
    kw_match = keyword_topic(stem_text, ai_hints)
    if kw_match is not None and kw_match.id in by_id:
        prefix = ".".join(kw_match.code_path.split(".")[:3]) if kw_match.code_path else ""
        for r in skills:
            if prefix and r.code_path.startswith(prefix) and r.id not in seen:
                chosen.append(r)
                seen.add(r.id)

    if len(chosen) < limit:
        for r in skills:
            if r.id not in seen:
                chosen.append(r)
                seen.add(r.id)
            if len(chosen) >= limit:
                break
    return tuple(chosen[:limit])


@dataclass(frozen=True, slots=True)
class GoldenFewShotBundle:
    """Retrieved VERIFIED/PUBLISHED exemplars plus formatted prompt guidance."""

    exemplars: tuple[GoldenExemplarRecord, ...]
    matched_taxonomy_id: uuid.UUID | None
    taxonomy_lookup: dict[uuid.UUID, TaxonomyHintRecord]

    def format_for_prompt(self) -> str:
        """Render the 3-5 exemplars concisely for Gemini's system/task prompt."""
        if not self.exemplars:
            return "(Chưa có câu mẫu chuẩn cùng dạng trong ngân hàng — tuân thủ quy tắc chuẩn chung.)"

        blocks: list[str] = []
        for idx, ex in enumerate(self.exemplars, start=1):
            node = self.taxonomy_lookup.get(ex.primary_taxonomy_node_id) if ex.primary_taxonomy_node_id else None
            skill_label = f"{node.code} — {node.name}" if node else "(chưa gắn SKILL)"
            stem_txt = str(ex.stem_json.get("text", "")).strip()
            if len(stem_txt) > 360:
                stem_txt = stem_txt[:357] + "..."
            entry: dict[str, object] = {
                "item_type": ex.item_type,
                "exam_framework_tags": list(ex.exam_framework_tags),
                "skill": skill_label,
                "stem_text": stem_txt,
            }
            if ex.options_json:
                entry["options"] = ex.options_json[:4]
            if isinstance(ex.stem_json.get("drag_drop"), dict):
                entry["drag_drop"] = ex.stem_json["drag_drop"]
                if isinstance(ex.answer_schema.get("drag_drop_answers"), dict):
                    entry["drag_drop_answers"] = ex.answer_schema["drag_drop_answers"]
            blocks.append(f"Mẫu chuẩn {idx}:\n{json.dumps(entry, ensure_ascii=False)}")
        return "\n".join(blocks)


class GoldenExemplarRetriever:
    """Queries 3-5 VERIFIED + PUBLISHED questions to anchor LaTeX, SKILL, option, and DRAG_DROP formatting."""

    async def retrieve(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        stem_text: str,
        item_type: str,
        primary_taxonomy_node_id: uuid.UUID | None,
        taxonomy_records: Sequence[TaxonomyHintRecord],
        exclude_question_id: uuid.UUID | None = None,
        limit: int = 4,
    ) -> GoldenFewShotBundle:
        safe_limit = max(3, min(limit, 5))
        by_id = {r.id: r for r in taxonomy_records}
        target_ids: list[uuid.UUID] = []
        matched_id: uuid.UUID | None = primary_taxonomy_node_id

        if primary_taxonomy_node_id is not None:
            target_ids.append(primary_taxonomy_node_id)
            cur = by_id.get(primary_taxonomy_node_id)
            if cur is not None and cur.code_path:
                # Include sibling/descendant SKILL nodes under the same lesson/topic branch
                for rec in taxonomy_records:
                    if rec.id != cur.id and (
                        rec.code_path.startswith(cur.code_path + ".")
                        or cur.code_path.startswith(rec.code_path + ".")
                    ):
                        target_ids.append(rec.id)
        else:
            guess = keyword_topic(stem_text, to_ai_taxonomy_hints(taxonomy_records))
            if guess is not None:
                matched_id = guess.id
                target_ids.append(guess.id)

        exemplars = await query_golden_exemplars(
            session,
            tenant_id=tenant_id,
            item_type=item_type,
            taxonomy_node_ids=target_ids,
            exclude_question_id=exclude_question_id,
            limit=safe_limit,
        )
        return GoldenFewShotBundle(
            exemplars=tuple(exemplars),
            matched_taxonomy_id=matched_id,
            taxonomy_lookup=by_id,
        )
