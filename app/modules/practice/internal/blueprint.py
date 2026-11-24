"""Student custom practice / exam builder, pure core: scope, cutoff, tree trimming and matrix compilation.

* Lesson order is the order of the book: chapters by (`sequence_order`, natural code), each chapter's lessons the
  same way. `sequence_order` restarts at 1 under every chapter, so it is never compared across chapters.
* Scope: LESSON_DRILL takes the chosen lessons; MIDTERM_PREP / FINAL_PREP take every lesson up to and including the
  cutoff (a lesson, or a chapter meaning its last lesson), or the whole version without one.
* `compile_random_cells` turns "N questions per item type + a difficulty mix" into explicit cells spread evenly over
  the (lesson, skill) units that have questions; `cells_from_spec` checks a hand-made / image matrix against the
  scope. Both feed the one matrix selector (`assembly.public.select_items_by_matrix`).
"""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.contracts.practice_blueprint import DifficultyMix, MatrixCellSpec
from app.modules.assembly.public import MatrixCellRequirement

LEVELS = ("NB", "TH", "VD", "VDC")
STUDENT_ITEM_TYPES = ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC")
_NEAREST_LEVELS = {
    "NB": ("TH", "VD", "VDC"),
    "TH": ("NB", "VD", "VDC"),
    "VD": ("TH", "VDC", "NB"),
    "VDC": ("VD", "TH", "NB"),
}

# GDPT 2018 / THPT 2025+ structures a learner can pick in one click: (part I, part II, part III, minutes).
GDPT2018_PRESETS: dict[str, tuple[int, int, int, int]] = {
    "THPT_2025_MATH": (12, 4, 6, 90),
    "THPT_2025_PHYSICS": (18, 4, 6, 50),
    "MINI_15": (8, 2, 2, 15),
}

# (lesson_node_id, skill_node_id | None, item_type, difficulty_level) -> drawable questions
AvailabilityKey = tuple[UUID, UUID | None, str, str]


class BlueprintError(ValueError):
    """An invalid scope or matrix; `code` is UNKNOWN_LESSON, UNKNOWN_CUTOFF, OUT_OF_SCOPE, DUPLICATE_CELL,
    EMPTY_SCOPE or UNRESOLVED_CELL."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class CurriculumNodeLite:
    id: UUID
    parent_id: UUID | None
    node_level: str
    code: str
    title: str
    sequence_order: int


@dataclass(frozen=True, slots=True)
class TrimmedLesson:
    id: UUID
    code: str
    title: str
    order_no: int  # 1-based position of the lesson in the whole book


@dataclass(frozen=True, slots=True)
class TrimmedChapter:
    id: UUID | None  # None groups lessons that hang directly at the root
    code: str
    title: str
    lessons: tuple[TrimmedLesson, ...]


@dataclass(frozen=True, slots=True)
class CompiledMatrix:
    cells: tuple[MatrixCellRequirement, ...]
    # (item_type, level) -> questions the mix asked for that the pool in scope cannot provide at all
    unallocated: tuple[tuple[str, str, int], ...]
    # (item_type, from_level, to_level, n): quota moved to a nearer level because its own was empty
    level_moves: tuple[tuple[str, str, str, int], ...]


def _natural_key(code: str) -> tuple[object, ...]:
    return tuple(int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", code))


def _sort_key(node: CurriculumNodeLite) -> tuple[object, ...]:
    return (node.sequence_order, _natural_key(node.code), str(node.id))


def ordered_chapters(nodes: Sequence[CurriculumNodeLite]) -> tuple[TrimmedChapter, ...]:
    """The book as chapters of lessons, in reading order; lessons numbered 1..N across the whole book."""
    by_id = {n.id: n for n in nodes}
    children: dict[UUID | None, list[CurriculumNodeLite]] = {}
    for n in nodes:
        parent = n.parent_id if n.parent_id in by_id else None
        children.setdefault(parent, []).append(n)

    def lessons_under(node_id: UUID) -> list[CurriculumNodeLite]:
        out: list[CurriculumNodeLite] = []
        for child in sorted(children.get(node_id, []), key=_sort_key):
            if child.node_level == "LESSON":
                out.append(child)
            else:
                out.extend(lessons_under(child.id))  # a SECTION level between chapter and lesson, if any
        return out

    chapters: list[tuple[CurriculumNodeLite | None, list[CurriculumNodeLite]]] = []
    for root in sorted(children.get(None, []), key=_sort_key):
        if root.node_level == "LESSON":
            chapters.append((None, [root]))
        else:
            chapters.append((root, lessons_under(root.id)))

    number = 0
    result: list[TrimmedChapter] = []
    for chapter, lessons in chapters:
        numbered = []
        for lesson in lessons:
            number += 1
            numbered.append(TrimmedLesson(lesson.id, lesson.code, lesson.title, number))
        if chapter is None and result and result[-1].id is None:
            result[-1] = TrimmedChapter(None, "", "", result[-1].lessons + tuple(numbered))
        elif chapter is None:
            result.append(TrimmedChapter(None, "", "", tuple(numbered)))
        else:
            result.append(TrimmedChapter(chapter.id, chapter.code, chapter.title, tuple(numbered)))
    return tuple(result)


def resolve_scope(
    nodes: Sequence[CurriculumNodeLite],
    *,
    lesson_ids: Sequence[UUID] = (),
    cutoff_node_id: UUID | None = None,
) -> tuple[UUID, ...]:
    """The lessons in scope, in book order: the chosen ones, or all up to the cutoff (inclusive), or all."""
    chapters = ordered_chapters(nodes)
    all_lessons = [lesson for ch in chapters for lesson in ch.lessons]
    if not all_lessons:
        raise BlueprintError("EMPTY_SCOPE", "this curriculum version has no lessons")
    if lesson_ids and cutoff_node_id is not None:
        raise BlueprintError("UNKNOWN_CUTOFF", "pick lessons or a cutoff, not both")
    if lesson_ids:
        known = {lesson.id for lesson in all_lessons}
        unknown = [str(i) for i in lesson_ids if i not in known]
        if unknown:
            raise BlueprintError("UNKNOWN_LESSON", f"not a lesson of this curriculum version: {', '.join(unknown)}")
        wanted = set(lesson_ids)
        return tuple(lesson.id for lesson in all_lessons if lesson.id in wanted)
    if cutoff_node_id is None:
        return tuple(lesson.id for lesson in all_lessons)
    for ch in chapters:
        if ch.id == cutoff_node_id:
            if not ch.lessons:
                raise BlueprintError("UNKNOWN_CUTOFF", "the cutoff chapter has no lessons")
            last = ch.lessons[-1].order_no
            return tuple(lesson.id for lesson in all_lessons if lesson.order_no <= last)
    for lesson in all_lessons:
        if lesson.id == cutoff_node_id:
            return tuple(x.id for x in all_lessons if x.order_no <= lesson.order_no)
    raise BlueprintError("UNKNOWN_CUTOFF", f"cutoff {cutoff_node_id} is not a chapter or lesson of this version")


def trim_tree(nodes: Sequence[CurriculumNodeLite], scope: Sequence[UUID]) -> tuple[TrimmedChapter, ...]:
    """The book cut down to the lessons in `scope`; chapters left without a lesson disappear."""
    wanted = set(scope)
    out = []
    for ch in ordered_chapters(nodes):
        kept = tuple(lesson for lesson in ch.lessons if lesson.id in wanted)
        if kept:
            out.append(TrimmedChapter(ch.id, ch.code, ch.title, kept))
    return tuple(out)


def split_by_mix(total: int, mix: DifficultyMix) -> dict[str, int]:
    """`total` over the four levels by weight, largest remainder first (ties in NB..VDC order); sums to `total`."""
    weights = {"NB": mix.NB, "TH": mix.TH, "VD": mix.VD, "VDC": mix.VDC}
    weight_sum = sum(weights.values())
    exact = {lv: total * weights[lv] / weight_sum for lv in LEVELS}
    out = {lv: int(exact[lv]) for lv in LEVELS}
    rest = total - sum(out.values())
    for lv in sorted(LEVELS, key=lambda lv: (-(exact[lv] - out[lv]), LEVELS.index(lv)))[:rest]:
        out[lv] += 1
    return out


def cell_key(lesson_id: UUID, skill_id: UUID | None, item_type: str, level: str) -> str:
    return f"{lesson_id}|{skill_id or '*'}|{item_type}|{level}"


def compile_random_cells(
    *,
    counts_by_type: Mapping[str, int],
    mix: DifficultyMix,
    availability: Mapping[AvailabilityKey, int],
    scope: Sequence[UUID],
    skill_ids: Sequence[UUID] = (),
    seed: int,
) -> CompiledMatrix:
    """Explicit cells for a RANDOM_BY_TOPIC paper.

    Per item type the count is split over the levels by the mix; a level with nothing in scope hands its quota to the
    nearest level that has questions. Each (type, level) quota is then dealt one question at a time, round robin, over
    the (lesson, skill) units holding such questions (shuffled by the seed, capped at what they hold), so every
    lesson and skill of the scope is covered as evenly as the pool allows.
    """
    rng = random.Random(seed)
    in_scope = set(scope)
    skills = set(skill_ids)
    avail = {
        k: n
        for k, n in availability.items()
        if n > 0 and k[0] in in_scope and (not skills or k[1] in skills) and k[2] in STUDENT_ITEM_TYPES
    }
    lesson_rank = {lesson_id: n for n, lesson_id in enumerate(scope)}

    cells: list[MatrixCellRequirement] = []
    unallocated: list[tuple[str, str, int]] = []
    moves: list[tuple[str, str, str, int]] = []
    for item_type in STUDENT_ITEM_TYPES:
        total = counts_by_type.get(item_type, 0)
        if total <= 0:
            continue
        held = {lv: sum(n for k, n in avail.items() if k[2] == item_type and k[3] == lv) for lv in LEVELS}
        quota = split_by_mix(total, mix)
        # move quota off levels that cannot hold it, nearest level first
        for lv in LEVELS:
            excess = quota[lv] - held[lv]
            if excess <= 0:
                continue
            quota[lv] -= excess
            for target in _NEAREST_LEVELS[lv]:
                room = held[target] - quota[target]
                if room <= 0:
                    continue
                moved = min(room, excess)
                quota[target] += moved
                moves.append((item_type, lv, target, moved))
                excess -= moved
                if excess == 0:
                    break
            if excess:
                unallocated.append((item_type, lv, excess))

        for lv in LEVELS:
            want = quota[lv]
            if want <= 0:
                continue
            units = sorted(
                ((k[0], k[1]) for k in avail if k[2] == item_type and k[3] == lv),
                key=lambda u: (lesson_rank[u[0]], str(u[1])),
            )
            rng.shuffle(units)
            given = {u: 0 for u in units}
            while want > 0:
                progressed = False
                for unit in units:
                    if want == 0:
                        break
                    if given[unit] < avail[(unit[0], unit[1], item_type, lv)]:
                        given[unit] += 1
                        want -= 1
                        progressed = True
                if not progressed:
                    break
            for (lesson_id, skill_id), n in sorted(
                given.items(), key=lambda kv: (lesson_rank[kv[0][0]], str(kv[0][1]))
            ):
                if n:
                    cells.append(
                        MatrixCellRequirement(
                            cell_key=cell_key(lesson_id, skill_id, item_type, lv),
                            item_type=item_type,
                            difficulty_level=lv,
                            count=n,
                            lesson_node_id=lesson_id,
                            skill_node_id=skill_id,
                        )
                    )
    return CompiledMatrix(tuple(cells), tuple(unallocated), tuple(moves))


def cells_from_spec(cells: Sequence[MatrixCellSpec], scope: Sequence[UUID]) -> tuple[MatrixCellRequirement, ...]:
    """A learner's (or an image's, once resolved) cells as selector requirements, every lesson inside the scope."""
    in_scope = set(scope)
    out: list[MatrixCellRequirement] = []
    seen: set[str] = set()
    for n, c in enumerate(cells, start=1):
        if c.lesson_node_id is None:
            raise BlueprintError("UNRESOLVED_CELL", f"cell {n} has no lesson yet: {c.lesson_match!r}")
        if c.lesson_node_id not in in_scope:
            raise BlueprintError("OUT_OF_SCOPE", f"cell {n}: lesson {c.lesson_node_id} is outside the chosen scope")
        key = cell_key(c.lesson_node_id, c.skill_node_id, c.item_type, c.difficulty_level)
        if key in seen:
            raise BlueprintError("DUPLICATE_CELL", f"cell {n} repeats an earlier (lesson, skill, type, level)")
        seen.add(key)
        out.append(
            MatrixCellRequirement(
                cell_key=key,
                item_type=c.item_type,
                difficulty_level=c.difficulty_level,
                count=c.count,
                lesson_node_id=c.lesson_node_id,
                skill_node_id=c.skill_node_id,
            )
        )
    return tuple(out)


def derive_seed(membership_id: UUID, nonce: str) -> int:
    """A fresh but reproducible seed when the learner gives none (stored with the session to replay it)."""
    return uuid.uuid5(membership_id, nonce).int % (2**31 - 1)
