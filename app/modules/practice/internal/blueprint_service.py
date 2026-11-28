"""Student custom practice / exam builder (/luyen-de), DB side: matrix tree, plan, practice paper and timed paper.

Everything runs in the caller's transaction under `ulp_app_rw` and the learner's tenant RLS; no AI call is made.

* `get_matrix_tree`: the book cut to the learner's scope (chosen lessons, or everything up to the cutoff), each
  lesson with its skills ("dạng") and the drawable questions per (item type, difficulty).
* `plan_blueprint`: the one path every source takes (RANDOM_BY_TOPIC compiled to cells, CUSTOM_MATRIX and, once
  resolved, IMAGE_MATRIX_IMPORT as given) into `assembly.public.select_items_by_matrix`.
* `create_practice_from_blueprint`: a TOPIC_DRILL practice session with immediate feedback; the paper (ids, cells,
  shuffled A..D order) is stored in `practice_sessions.item_plan_json`, the answers never leave the server before an
  answer is submitted.
* `create_timed_assessment_from_blueprint`: a LEARNER_PRIVATE paper owned by the learner, published (key written to
  `assessment_answer_keys` by `publish_assessment`); the router then starts the attempt as `ulp_exam_session_rw`.

The pool is the learner's own tenant only (see `assembly.internal.matrix_pool`).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.practice_blueprint import (
    CellShortageContract,
    PracticePaperContract,
    PracticePaperItemMeta,
    StudentPracticeBlueprintRequest,
)
from app.modules.assembly.public import (
    AttemptPermutation,
    CellShortfall,
    MatrixCellRequirement,
    MatrixSelection,
    MatrixShortageError,
    MatrixSpecError,
    PermutationItemInput,
    assemble_from_question_versions,
    create_assessment,
    generate_attempt_permutation,
    load_matrix_pool,
    matrix_availability,
    publish_assessment,
    select_items_by_matrix,
)
from app.modules.curriculum.public import get_published_curriculum_with_nodes
from app.modules.delivery.public import sanitize_exam_paper
from app.modules.practice.internal.blueprint import (
    LEVELS,
    STUDENT_ITEM_TYPES,
    BlueprintError,
    CompiledMatrix,
    CurriculumNodeLite,
    cells_from_spec,
    compile_random_cells,
    derive_seed,
    resolve_scope,
    trim_tree,
)
from app.modules.practice.internal.engine import PracticeMode
from app.modules.practice.internal.models import PracticeSession
from app.modules.practice.internal.service import PracticeNotFoundError, start_practice_session

PLAN_VERSION = 1
TIMED_FRAMEWORK_CODE = "THPTQG_2025"  # gives the scoring scheme; the structure is the learner's own
TIMED_SNAPSHOT_FRAMEWORK_CODE = "STUDENT_BUILDER"
TIMED_EXAM_TYPE_CODE = "STUDENT_BUILDER"
# THPT 2025 weights (Toán: 0.25 / 1.0 / 0.5 for 12 / 4 / 6 questions), scaled so any learner paper totals 10.
_POINT_WEIGHT = {"SINGLE_CHOICE": Decimal(1), "CLUSTER_TRUE_FALSE": Decimal(4), "SHORT_NUMERIC": Decimal(2)}
_MINUTES_PER_ITEM = {"SINGLE_CHOICE": Decimal("1.5"), "CLUSTER_TRUE_FALSE": Decimal(5), "SHORT_NUMERIC": Decimal(5)}
_KIND_LABEL = {"LESSON_DRILL": "Luyện theo bài", "MIDTERM_PREP": "Ôn giữa kỳ", "FINAL_PREP": "Ôn cuối kỳ"}


class BlueprintNotFoundError(LookupError):
    """The curriculum version (or the practice session) does not exist or is not visible to the learner."""


class PracticeQuotaExceededError(RuntimeError):
    """The learner has built as many papers today as their plan allows."""

    def __init__(self, limit: int, used: int) -> None:
        super().__init__(f"đã dùng hết {limit} đề luyện hôm nay ({used}/{limit}); hãy quay lại vào ngày mai")
        self.limit = limit
        self.used = used


# Tier 2 ("kho luyện tập") is reached only through papers the server draws and grades; a daily cap keeps the bank
# from being read out paper by paper. Counted per membership per Vietnam calendar day (UTC+7).
DAILY_PAPER_QUOTA_FREE = 5
DAILY_PAPER_QUOTA_PAID = 50
_VN = timezone(timedelta(hours=7))


@dataclass(frozen=True, slots=True)
class DailyPaperQuota:
    used: int
    limit: int
    resets_at: datetime  # the next Vietnam midnight

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)


async def daily_paper_quota(session: AsyncSession, *, membership_id: uuid.UUID) -> DailyPaperQuota:
    """Learner-built papers today against the plan's daily cap. Both deliveries count: a PRACTICE paper is a
    TOPIC_DRILL session, a TIMED one a LEARNER_PRIVATE assessment."""
    tier = await session.scalar(text("SELECT entitlement_tier FROM memberships WHERE id = :m"), {"m": membership_id})
    limit = DAILY_PAPER_QUOTA_FREE if tier in (None, "FREE") else DAILY_PAPER_QUOTA_PAID
    since = datetime.now(_VN).replace(hour=0, minute=0, second=0, microsecond=0)
    used = int(
        await session.scalar(
            text(
                "SELECT (SELECT count(*) FROM practice_sessions WHERE membership_id = :m AND mode = 'TOPIC_DRILL' "
                "        AND created_at >= :since) "
                "     + (SELECT count(*) FROM assessments WHERE owner_membership_id = :m "
                "        AND visibility_scope = 'LEARNER_PRIVATE' AND created_at >= :since)"
            ),
            {"m": membership_id, "since": since},
        )
        or 0
    )
    return DailyPaperQuota(used=used, limit=limit, resets_at=since + timedelta(days=1))


async def check_daily_paper_quota(session: AsyncSession, *, membership_id: uuid.UUID) -> DailyPaperQuota:
    """The quota, or `PracticeQuotaExceededError` when no paper is left today."""
    quota = await daily_paper_quota(session, membership_id=membership_id)
    if quota.remaining <= 0:
        raise PracticeQuotaExceededError(quota.limit, quota.used)
    return quota


class BlueprintShortageError(ValueError):
    """The pool cannot fill the paper as asked; every short cell is listed."""

    def __init__(self, shortfalls: Sequence[CellShortageContract], message: str) -> None:
        super().__init__(message)
        self.shortfalls = tuple(shortfalls)


# --- the trimmed tree with availability -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CountsView:
    by_type: dict[str, dict[str, int]]

    @property
    def total(self) -> int:
        return sum(sum(levels.values()) for levels in self.by_type.values())


def _empty_counts() -> dict[str, dict[str, int]]:
    return {t: dict.fromkeys(LEVELS, 0) for t in STUDENT_ITEM_TYPES}


@dataclass(frozen=True, slots=True)
class SkillView:
    id: uuid.UUID | None
    code: str | None
    title: str | None
    counts: CountsView


@dataclass(frozen=True, slots=True)
class LessonView:
    id: uuid.UUID
    code: str
    title: str
    order_no: int
    counts: CountsView
    skills: tuple[SkillView, ...]


@dataclass(frozen=True, slots=True)
class ChapterView:
    id: uuid.UUID | None
    code: str
    title: str
    lessons: tuple[LessonView, ...]
    counts: CountsView


@dataclass(frozen=True, slots=True)
class MatrixTreeView:
    curriculum_version_id: uuid.UUID
    code: str
    name: str
    subject_code: str
    grade_band: str
    scope_lesson_ids: tuple[uuid.UUID, ...]
    chapters: tuple[ChapterView, ...]
    counts: CountsView


def _add(target: dict[str, dict[str, int]], item_type: str, level: str, n: int) -> None:
    if item_type in target and level in target[item_type]:
        target[item_type][level] += n


async def _load_book(session: AsyncSession, curriculum_version_id: uuid.UUID) -> tuple[Any, list[CurriculumNodeLite]]:
    found = await get_published_curriculum_with_nodes(session, curriculum_version_id)
    if found is None:
        raise BlueprintNotFoundError("curriculum version not found")
    version, nodes = found
    return version, [
        CurriculumNodeLite(n.id, n.parent_id, n.node_level, n.code, n.title, n.sequence_order) for n in nodes
    ]


async def get_matrix_tree(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    curriculum_version_id: uuid.UUID,
    lesson_ids: Sequence[uuid.UUID] = (),
    cutoff_node_id: uuid.UUID | None = None,
) -> MatrixTreeView:
    """The book within the learner's scope, with what each lesson and skill can supply per item type and level."""
    version, nodes = await _load_book(session, curriculum_version_id)
    scope = resolve_scope(nodes, lesson_ids=lesson_ids, cutoff_node_id=cutoff_node_id)
    counts = await matrix_availability(session, tenant_id=tenant_id, lesson_ids=scope)

    per_lesson: dict[uuid.UUID, dict[str, dict[str, int]]] = {}
    per_skill: dict[uuid.UUID, dict[uuid.UUID | None, tuple[str | None, str | None, dict[str, dict[str, int]]]]] = {}
    for c in counts:
        _add(per_lesson.setdefault(c.lesson_node_id, _empty_counts()), c.item_type, c.difficulty_level, c.available)
        skills = per_skill.setdefault(c.lesson_node_id, {})
        if c.skill_node_id not in skills:
            skills[c.skill_node_id] = (c.skill_code, c.skill_title, _empty_counts())
        _add(skills[c.skill_node_id][2], c.item_type, c.difficulty_level, c.available)

    total = _empty_counts()
    chapters: list[ChapterView] = []
    for ch in trim_tree(nodes, scope):
        chapter_counts = _empty_counts()
        lessons: list[LessonView] = []
        for lesson in ch.lessons:
            lc = per_lesson.get(lesson.id, _empty_counts())
            for t, levels in lc.items():
                for lv, n in levels.items():
                    _add(chapter_counts, t, lv, n)
                    _add(total, t, lv, n)
            skills = sorted(
                per_skill.get(lesson.id, {}).items(), key=lambda kv: (kv[1][0] is None, kv[1][0] or "", str(kv[0]))
            )
            lessons.append(
                LessonView(
                    id=lesson.id,
                    code=lesson.code,
                    title=lesson.title,
                    order_no=lesson.order_no,
                    counts=CountsView(lc),
                    skills=tuple(
                        SkillView(id=sid, code=code, title=title, counts=CountsView(sc))
                        for sid, (code, title, sc) in skills
                    ),
                )
            )
        chapters.append(ChapterView(ch.id, ch.code, ch.title, tuple(lessons), CountsView(chapter_counts)))
    return MatrixTreeView(
        curriculum_version_id=version.id,
        code=version.code,
        name=version.name,
        subject_code=version.subject_code,
        grade_band=version.grade_band,
        scope_lesson_ids=scope,
        chapters=tuple(chapters),
        counts=CountsView(total),
    )


# --- planning: every source to one selection --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BlueprintPlan:
    request: StudentPracticeBlueprintRequest
    subject_code: str
    grade_band: str
    version_name: str
    scope: tuple[uuid.UUID, ...]
    lesson_titles: Mapping[uuid.UUID, str]
    cells: tuple[MatrixCellRequirement, ...]
    selection: MatrixSelection
    seed: int
    title: str
    warnings: tuple[str, ...] = field(default=())

    @property
    def shortfalls(self) -> tuple[CellShortageContract, ...]:
        by_key = {c.cell_key: c for c in self.cells}
        return tuple(_shortage(by_key[s.cell_key], s) for s in self.selection.shortfalls)


def _shortage(cell: MatrixCellRequirement, s: CellShortfall) -> CellShortageContract:
    return CellShortageContract(
        cell_key=s.cell_key,
        lesson_node_id=cell.lesson_node_id,
        skill_node_id=cell.skill_node_id,
        item_type=cell.item_type,
        difficulty_level=cell.difficulty_level,
        required=s.required,
        selected=s.selected,
        available=s.available,
    )


def _default_title(request: StudentPracticeBlueprintRequest, version_name: str, last_lesson: str | None) -> str:
    base = f"{_KIND_LABEL[request.exam_kind]} — {version_name}"
    if request.exam_kind != "LESSON_DRILL" and request.cutoff_lesson_id is not None and last_lesson:
        base += f" (đến {last_lesson})"
    return base[:200]


async def plan_blueprint(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    request: StudentPracticeBlueprintRequest,
) -> BlueprintPlan:
    """Resolve the scope, turn the request into cells and draw the paper (nothing is stored)."""
    version, nodes = await _load_book(session, request.curriculum_version_id)
    scope = resolve_scope(
        nodes,
        lesson_ids=request.lesson_node_ids if request.exam_kind == "LESSON_DRILL" else (),
        cutoff_node_id=request.cutoff_lesson_id,
    )
    titles = {n.id: n.title for n in nodes}
    seed = request.seed if request.seed is not None else derive_seed(membership_id, secrets.token_hex(8))
    relaxed = request.effective_fill_policy == "RELAXED"
    warnings: list[str] = []

    if request.random is not None:
        random_scope = scope
        if request.random.lesson_node_ids:
            outside = [str(i) for i in request.random.lesson_node_ids if i not in set(scope)]
            if outside:
                raise BlueprintError("OUT_OF_SCOPE", f"lessons outside the chosen scope: {', '.join(outside)}")
            wanted = set(request.random.lesson_node_ids)
            random_scope = tuple(i for i in scope if i in wanted)
        counts = await matrix_availability(session, tenant_id=tenant_id, lesson_ids=random_scope)
        compiled: CompiledMatrix = compile_random_cells(
            counts_by_type=request.random.counts_by_type(),
            mix=request.random.difficulty_mix,
            availability={(c.lesson_node_id, c.skill_node_id, c.item_type, c.difficulty_level): c.available
                          for c in counts},
            scope=random_scope,
            skill_ids=request.random.skill_node_ids,
            seed=seed,
        )  # fmt: skip
        cells = compiled.cells
        for item_type, src, dst, n in compiled.level_moves:
            warnings.append(f"{item_type}: {n} câu mức {src} được thay bằng mức {dst} (không đủ câu {src})")
        missing = sum(n for _, _, n in compiled.unallocated)
        if missing:
            if not relaxed:
                raise BlueprintShortageError(
                    (), f"the question bank lacks {missing} question(s) of the requested types in this scope"
                )
            warnings.append(f"Ngân hàng thiếu {missing} câu so với số câu yêu cầu trong phạm vi đã chọn")
        if not cells:
            raise BlueprintShortageError((), "the question bank has no question of the requested types in this scope")
    else:
        assert request.matrix is not None
        cells = cells_from_spec(request.matrix.cells, scope)

    pool = await load_matrix_pool(session, tenant_id=tenant_id, lesson_ids=scope)
    by_key = {c.cell_key: c for c in cells}
    try:
        selection = select_items_by_matrix(pool, cells, seed, relaxed=relaxed)
    except MatrixShortageError as exc:
        shortfalls = tuple(_shortage(by_key[s.cell_key], s) for s in exc.shortfalls)
        raise BlueprintShortageError(shortfalls, str(exc)) from exc
    except MatrixSpecError as exc:
        raise BlueprintError("INVALID_MATRIX", str(exc)) from exc
    if not selection.items:
        shortfalls = tuple(_shortage(by_key[s.cell_key], s) for s in selection.shortfalls)
        raise BlueprintShortageError(shortfalls, "no question could be drawn for this matrix")
    if selection.shortfalls:
        warnings.append(
            f"Thiếu {sum(s.required - s.selected for s in selection.shortfalls)} câu ở "
            f"{len(selection.shortfalls)} ô ma trận: đề được tạo với số câu hiện có"
        )
    if selection.substitutions:
        warnings.append(f"{len(selection.substitutions)} câu được lấy từ ô lân cận (mức độ/dạng/bài khác)")

    last = titles.get(scope[-1]) if scope else None
    return BlueprintPlan(
        request=request,
        subject_code=version.subject_code,
        grade_band=version.grade_band,
        version_name=version.name,
        scope=scope,
        lesson_titles=titles,
        cells=cells,
        selection=selection,
        seed=seed,
        title=request.title or _default_title(request, version.name, last),
        warnings=tuple(warnings),
    )


# --- practice paper ---------------------------------------------------------------------------------------------------


def _option_orders(plan: BlueprintPlan) -> Mapping[str, tuple[str, ...]]:
    permutation = generate_attempt_permutation(
        [
            PermutationItemInput(
                question_version_id=i.question_version_id,
                section_code=i.section_code,
                stimulus_id=i.stimulus_id,
                item_type=i.item_type,
                position=i.sequence_order,
            )
            for i in plan.selection.items
        ],
        plan.seed,
    )
    return permutation.option_permutations


def _item_plan(plan: BlueprintPlan) -> dict[str, Any]:
    orders = _option_orders(plan)
    request = plan.request
    return {
        "plan_version": PLAN_VERSION,
        "exam_kind": request.exam_kind,
        "source": request.source,
        "curriculum_version_id": str(request.curriculum_version_id),
        "cutoff_lesson_id": str(request.cutoff_lesson_id) if request.cutoff_lesson_id else None,
        "scope_lesson_ids": [str(i) for i in plan.scope],
        "fill_policy": request.effective_fill_policy,
        "seed": plan.seed,
        "title": plan.title,
        "warnings": list(plan.warnings),
        "shortfalls": [s.model_dump(mode="json") for s in plan.shortfalls],
        "items": [
            {
                "question_version_id": str(i.question_version_id),
                "item_type": i.item_type,
                "section_code": i.section_code,
                "cell_key": i.cell_key,
                "difficulty_level": i.difficulty_level,
                "lesson_node_id": str(i.lesson_node_id) if i.lesson_node_id else None,
                "skill_node_id": str(i.skill_node_id) if i.skill_node_id else None,
                "stimulus_id": str(i.stimulus_id) if i.stimulus_id else None,
                "substitution_reason": i.substitution_reason,
                "option_order": list(orders[str(i.question_version_id)])
                if str(i.question_version_id) in orders
                else None,
            }
            for i in plan.selection.items
        ],
    }


async def create_practice_from_blueprint(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    request: StudentPracticeBlueprintRequest,
) -> PracticePaperContract:
    """Draw the paper and open a TOPIC_DRILL practice session on it (immediate feedback, hints, error notes)."""
    plan = await plan_blueprint(session, tenant_id=tenant_id, membership_id=membership_id, request=request)
    created = await start_practice_session(
        session,
        tenant_id=tenant_id,
        membership_id=membership_id,
        mode=PracticeMode.TOPIC_DRILL,
        question_version_ids=[i.question_version_id for i in plan.selection.items],
        immediate_feedback=True,
        item_plan=_item_plan(plan),
    )
    return await get_practice_paper(session, tenant_id=tenant_id, membership_id=membership_id, session_id=created.id)


async def get_practice_paper(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    session_id: uuid.UUID,
) -> PracticePaperContract:
    """The learner's own practice paper, answer-free, in its stored order and option order."""
    row = await session.scalar(
        select(PracticeSession).where(
            PracticeSession.tenant_id == tenant_id,
            PracticeSession.id == session_id,
            PracticeSession.membership_id == membership_id,
        )
    )
    plan = row.item_plan_json if row is not None and isinstance(row.item_plan_json, dict) else None
    if row is None or plan is None:
        raise PracticeNotFoundError(f"practice paper {session_id} not found")
    items = [i for i in plan.get("items") or () if isinstance(i, dict)]
    ids = [uuid.UUID(i["question_version_id"]) for i in items]

    questions = (
        await session.execute(
            text(
                "SELECT v.id AS question_version_id, q.item_type, v.stimulus_id, v.stem_json, "
                "       v.numeric_parse_policy_json "
                "FROM question_versions v JOIN questions q ON q.id = v.question_id "
                "WHERE v.id = ANY(:ids)"
            ),
            {"ids": ids},
        )
    ).all()
    options = (
        await session.execute(
            text(
                "SELECT question_version_id, option_key, content_json, sequence_order "
                "FROM question_options WHERE question_version_id = ANY(:ids)"
            ),
            {"ids": ids},
        )
    ).all()
    options_by_question: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for o in options:
        options_by_question.setdefault(o.question_version_id, []).append(
            {"option_key": o.option_key, "content_json": o.content_json, "sequence_order": o.sequence_order}
        )
    stimulus_ids = sorted({q.stimulus_id for q in questions if q.stimulus_id is not None}, key=str)
    stimuli: dict[uuid.UUID, Any] = {}
    if stimulus_ids:
        stimuli = {
            r.id: r.body_json
            for r in (
                await session.execute(
                    text("SELECT id, body_json FROM question_stimuli WHERE id = ANY(:ids)"), {"ids": stimulus_ids}
                )
            ).all()
        }
    section_of = {i["question_version_id"]: i["section_code"] for i in items}
    raw = [
        {
            "question_version_id": q.question_version_id,
            "item_type": q.item_type,
            "section_code": section_of[str(q.question_version_id)],
            "stimulus_id": q.stimulus_id,
            "stem_json": q.stem_json,
            "numeric_parse_policy_json": q.numeric_parse_policy_json,
            "options": options_by_question.get(q.question_version_id, []),
        }
        for q in questions
    ]
    if len(raw) != len(ids):
        raise PracticeNotFoundError("a question of this practice paper is no longer available")
    permutation = AttemptPermutation(
        ordered_question_ids=tuple(ids),
        option_permutations={
            i["question_version_id"]: tuple(i["option_order"]) for i in items if i.get("option_order")
        },
    )
    # The exam allowlist sanitizer: stem, stimulus, relabelled options, numeric input policy; nothing else.
    sanitized = sanitize_exam_paper(
        attempt_id=row.id,
        assessment_version_id=row.id,
        deadline_at=datetime.now(UTC) + timedelta(days=1),
        raw_questions=raw,
        permutation=permutation,
        stimuli_by_id=stimuli,
    )
    return PracticePaperContract(
        practice_session_id=row.id,
        status=row.status,
        immediate_feedback=bool(row.immediate_feedback),
        exam_kind=plan["exam_kind"],
        source=plan["source"],
        title=str(plan.get("title") or "Đề luyện tập"),
        seed=int(plan.get("seed") or 0),
        questions=sanitized.questions,
        items=tuple(
            PracticePaperItemMeta(
                question_version_id=uuid.UUID(i["question_version_id"]),
                cell_key=str(i.get("cell_key") or ""),
                difficulty_level=str(i.get("difficulty_level") or ""),
                lesson_node_id=uuid.UUID(i["lesson_node_id"]) if i.get("lesson_node_id") else None,
                skill_node_id=uuid.UUID(i["skill_node_id"]) if i.get("skill_node_id") else None,
                substitution_reason=i.get("substitution_reason"),
            )
            for i in items
        ),
        shortfalls=tuple(CellShortageContract.model_validate(s) for s in plan.get("shortfalls") or ()),
        warnings=tuple(str(w) for w in plan.get("warnings") or ()),
    )


# --- timed paper ------------------------------------------------------------------------------------------------------


def paper_points(item_types: Sequence[str]) -> list[Decimal]:
    """THPT 2025 relative weights scaled to 10 points, to the cent; the rounding remainder goes to the last items."""
    weights = [_POINT_WEIGHT[t] for t in item_types]
    total_weight = sum(weights, Decimal(0))
    points = [(Decimal(10) * w / total_weight).quantize(Decimal("0.01"), rounding=ROUND_DOWN) for w in weights]
    remainder = int(((Decimal(10) - sum(points, Decimal(0))) * 100).to_integral_value())
    for i in range(remainder):
        points[len(points) - 1 - (i % len(points))] += Decimal("0.01")
    return points


def default_duration_minutes(item_types: Sequence[str]) -> int:
    minutes = sum((_MINUTES_PER_ITEM[t] for t in item_types), Decimal(0))
    return max(10, min(240, int(minutes.to_integral_value(rounding="ROUND_CEILING"))))


@dataclass(frozen=True, slots=True)
class TimedPaperResult:
    assessment_id: uuid.UUID
    assessment_version_id: uuid.UUID
    title: str
    duration_seconds: int
    plan: BlueprintPlan


async def create_timed_assessment_from_blueprint(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    user_id: uuid.UUID,
    request: StudentPracticeBlueprintRequest,
    correlation_id: str | None = None,
) -> TimedPaperResult:
    """Draw the paper and publish it as the learner's own LEARNER_PRIVATE assessment (the transaction must be bound to
    the learner's membership: the owner policy checks `current_app_membership_id()`)."""
    plan = await plan_blueprint(session, tenant_id=tenant_id, membership_id=membership_id, request=request)
    items = plan.selection.items
    types = [i.item_type for i in items]
    minutes = request.duration_minutes or default_duration_minutes(types)
    paper = await create_assessment(
        session, tenant_id=tenant_id, title=plan.title, subject_code=plan.subject_code, grade_band=plan.grade_band,
        exam_type_code=TIMED_EXAM_TYPE_CODE, visibility_scope="LEARNER_PRIVATE", owner_membership_id=membership_id,
        # every question passed the pool's rights filter; the paper is a selection of them for its owner only
        rights_status="ALLOWED_DERIVATIVE", access_tier="FREE",
    )  # fmt: skip
    await assemble_from_question_versions(
        session, paper.id, items=list(zip((i.question_version_id for i in items), paper_points(types), strict=True)),
        framework_code=TIMED_FRAMEWORK_CODE, random_seed=plan.seed, duration_seconds=minutes * 60,
        snapshot_framework_code=TIMED_SNAPSHOT_FRAMEWORK_CODE,
    )  # fmt: skip
    published = await publish_assessment(session, paper.id, published_by=user_id, correlation_id=correlation_id)
    return TimedPaperResult(
        assessment_id=paper.id,
        assessment_version_id=published.version.id,
        title=plan.title,
        duration_seconds=minutes * 60,
        plan=plan,
    )
