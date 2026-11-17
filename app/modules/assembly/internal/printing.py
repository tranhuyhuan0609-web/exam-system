"""C04 print: a published paper as a clean A4 PDF for the class, optionally with its marking scheme.

Who may print (Zero Answer Leak):
* an administrator of the tenant (ADMIN / TENANT_ADMIN / ...): any published paper of the tenant;
* a teacher: a paper they published (`publications.published_by`) or assigned (`assessment_assignments.assigned_by`);
* nobody else, and never a learner: the router refuses every other role before this module runs.

What is printed comes from the frozen version only: `assessment_items` in `sequence_order`, the question versions
those items name (stem, options, figures). The answers come from the paper's current grading key
(`assessment_answer_keys`, the one C07 grades with), and the worked solutions from `question_version_answers`; both
are read only when `include_solutions` is asked for, so the clean paper cannot carry an answer by mistake.

The data is read in one short transaction, which only locates the figures; `attach_figures` reads their bytes from
storage (embedded as data URIs) and Chromium prints afterwards, both with no transaction open.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.pdf_typesetter import SECTION_ORDER, PrintedPart, PrintedQuestion, part_title
from app.modules.assembly.internal.service import AssessmentNotFoundError
from app.modules.assets.public import AssetLocation, AssetNotFoundError, fetch_asset_bytes, locate_asset

MAX_FIGURES_PER_QUESTION = 4


@dataclass(frozen=True, slots=True)
class PrintablePaper:
    assessment_id: uuid.UUID
    assessment_version_id: uuid.UUID
    title: str
    subject_code: str
    school_name: str
    duration_minutes: int
    parts: tuple[PrintedPart, ...]
    include_solutions: bool
    # (part index, question index) -> where its figures are stored; fetched by `attach_figures`, outside the transaction
    figure_locations: Mapping[tuple[int, int], tuple[AssetLocation, ...]] = field(default_factory=dict)


async def may_print(session: AsyncSession, *, assessment_id: uuid.UUID, user_id: uuid.UUID, tenant_wide: bool) -> bool:
    if tenant_wide:
        return True
    found = await session.scalar(
        text(
            "SELECT 1 FROM publications WHERE entity_type = 'ASSESSMENT' AND entity_id = :a AND published_by = :u "
            "UNION ALL "
            "SELECT 1 FROM assessment_assignments s JOIN assessment_versions v ON v.id = s.assessment_version_id "
            "WHERE v.assessment_id = :a AND s.assigned_by = :u LIMIT 1"
        ),
        {"a": assessment_id, "u": user_id},
    )
    return found is not None


def _answer_text(item_type: str, schema: Mapping[str, Any] | None) -> tuple[str, tuple[bool, ...]]:
    """What the key table shows ("B", "Đ S Đ S", "2,5"), and the truths of a true / false cluster."""
    if not schema:
        return "", ()
    if item_type == "SINGLE_CHOICE":
        return str(schema.get("correct_option") or ""), ()
    if item_type == "MULTIPLE_SELECT":
        return ", ".join(str(o) for o in schema.get("correct_options") or ()), ()
    if item_type == "CLUSTER_TRUE_FALSE":
        statements = schema.get("statements") or {}
        truths = tuple(bool(statements.get(k)) for k in "abcd" if k in statements)
        return " ".join("Đ" if t else "S" for t in truths), truths
    if item_type == "SHORT_NUMERIC":
        return str(schema.get("value") or "").replace(".", ","), ()
    return "", ()  # ESSAY: the rubric is printed as the solution, there is no key cell


def _solution_text(item_type: str, schema: Mapping[str, Any] | None, rationale: Mapping[str, Any] | None) -> str:
    steps = str((rationale or {}).get("solution_steps") or "").strip()
    if item_type == "ESSAY" and schema:
        rubric = str(schema.get("rubric") or "").strip()
        return "\n\n".join(p for p in (rubric, steps) if p)
    return steps


async def _figure_locations(session: AsyncSession, stem: Mapping[str, Any]) -> tuple[AssetLocation, ...]:
    out: list[AssetLocation] = []
    for media in (stem.get("media") or ())[:MAX_FIGURES_PER_QUESTION]:
        try:
            location = await locate_asset(session, asset_id=uuid.UUID(str(media.get("asset_id"))))
        except (AssetNotFoundError, ValueError, TypeError, AttributeError):
            continue  # a figure that cannot be found is left out, the question is still printed
        if location.mime_type.startswith("image/"):
            out.append(location)
    return tuple(out)


async def attach_figures(paper: PrintablePaper) -> PrintablePaper:
    """The paper with its figures as data URIs, read from storage (call it with no transaction open)."""
    parts = []
    for p_index, part in enumerate(paper.parts):
        questions = []
        for q_index, question in enumerate(part.questions):
            figures = []
            for location in paper.figure_locations.get((p_index, q_index), ()):
                try:
                    data = await fetch_asset_bytes(location)
                except AssetNotFoundError:
                    continue
                figures.append(f"data:{location.mime_type};base64,{base64.b64encode(data).decode('ascii')}")
            questions.append(replace(question, figures=tuple(figures)))
        parts.append(replace(part, questions=tuple(questions)))
    return replace(paper, parts=tuple(parts), figure_locations={})


async def load_printable_paper(
    session: AsyncSession,
    *,
    assessment_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_wide: bool,
    include_solutions: bool,
) -> PrintablePaper:
    """The current published version of the tenant's paper, ready to print. `AssessmentNotFoundError` (404) for a paper
    that is not the tenant's, not published, or not one the caller may print (the same answer: nothing is revealed)."""
    paper = (
        await session.execute(
            text(
                "SELECT a.id, a.tenant_id, a.title, a.subject_code, a.current_version_id, v.duration_seconds, "
                "       t.name AS school_name "
                "FROM assessments a JOIN assessment_versions v ON v.id = a.current_version_id "
                "JOIN tenants t ON t.id = a.tenant_id "
                "WHERE a.id = :a AND a.publication_status = 'PUBLISHED' AND v.is_immutable"
            ),
            {"a": assessment_id},
        )
    ).one_or_none()
    if paper is None or paper.tenant_id != tenant_id:
        raise AssessmentNotFoundError(f"assessment {assessment_id} not found")
    if not await may_print(session, assessment_id=assessment_id, user_id=user_id, tenant_wide=tenant_wide):
        raise AssessmentNotFoundError(f"assessment {assessment_id} not found")

    items = (
        await session.execute(
            text(
                "SELECT i.question_version_id, i.section_code, i.sequence_order, q.item_type, v.stem_json "
                "FROM assessment_items i JOIN question_versions v ON v.id = i.question_version_id "
                "JOIN questions q ON q.id = v.question_id "
                "WHERE i.assessment_version_id = :v ORDER BY i.sequence_order"
            ),
            {"v": paper.current_version_id},
        )
    ).all()
    ids = [i.question_version_id for i in items]
    options: dict[uuid.UUID, list[str]] = {}
    for row in (
        await session.execute(
            text(
                "SELECT question_version_id, content_json FROM question_options "
                "WHERE question_version_id = ANY(:ids) ORDER BY question_version_id, sequence_order"
            ),
            {"ids": ids},
        )
    ).all():
        options.setdefault(row.question_version_id, []).append(str((row.content_json or {}).get("text", "")))

    keys: dict[str, Any] = {}
    rationales: dict[uuid.UUID, Mapping[str, Any]] = {}
    answers: dict[uuid.UUID, Mapping[str, Any]] = {}
    if include_solutions:
        payload = await session.scalar(
            text(
                "SELECT answer_key_payload_json FROM assessment_answer_keys "
                "WHERE assessment_version_id = :v AND is_current"
            ),
            {"v": paper.current_version_id},
        )
        keys = dict((payload or {}).get("items") or {})
        for row in (
            await session.execute(
                text(
                    "SELECT question_version_id, answer_schema, rationale_json FROM question_version_answers "
                    "WHERE question_version_id = ANY(:ids)"
                ),
                {"ids": ids},
            )
        ).all():
            answers[row.question_version_id] = row.answer_schema
            rationales[row.question_version_id] = row.rationale_json

    groups: dict[str, list[PrintedQuestion]] = {}
    located: dict[str, list[tuple[AssetLocation, ...]]] = {}
    for item in items:
        schema = None
        if include_solutions:
            schema = (keys.get(str(item.question_version_id)) or {}).get("answer_schema") or answers.get(
                item.question_version_id
            )
        answer, truths = _answer_text(item.item_type, schema)
        group = groups.setdefault(item.item_type, [])
        located.setdefault(item.item_type, []).append(await _figure_locations(session, item.stem_json or {}))
        group.append(
            PrintedQuestion(
                number=len(group) + 1,
                kind=item.item_type,
                content=str((item.stem_json or {}).get("text", "")),
                choices=tuple(options.get(item.question_version_id, ())),
                answer=answer if include_solutions else "",
                truths=truths if include_solutions else (),
                explanation=(
                    _solution_text(item.item_type, schema, rationales.get(item.question_version_id))
                    if include_solutions
                    else ""
                ),
            )
        )
    kinds = sorted(groups, key=lambda k: SECTION_ORDER.get(k, 99))
    parts = tuple(
        PrintedPart(title=part_title(kind, n, len(kinds)), questions=tuple(groups[kind]))
        for n, kind in enumerate(kinds)
    )
    return PrintablePaper(
        assessment_id=paper.id,
        assessment_version_id=paper.current_version_id,
        title=paper.title,
        subject_code=paper.subject_code,
        school_name=paper.school_name,
        duration_minutes=max(1, int(paper.duration_seconds) // 60),
        parts=parts,
        include_solutions=include_solutions,
        figure_locations={
            (p, q): found for p, kind in enumerate(kinds) for q, found in enumerate(located.get(kind, ())) if found
        },
    )
