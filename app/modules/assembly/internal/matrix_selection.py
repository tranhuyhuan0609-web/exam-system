"""Deterministic selection of a paper from a cell matrix (lesson/skill x item type x difficulty). Pure: no I/O.

The matrix sibling of `selection.select_items`, with the same rules:
* only the questions handed in are candidates (the caller filtered the pool: PUBLISHED, VERIFIED, rights-cleared,
  frozen current version, in the learner's scope);
* never two questions of one `duplicate_cluster_id`, never one question twice;
* a stimulus group (pool questions sharing `stimulus_id`) is taken whole or not at all, and only into a cell every
  member of it fits;
* the same seed over the same pool gives the same paper, whatever order the pool arrives in.

Cells are filled scarcest first, so a broad cell never eats the only questions of a narrow one. Every cell is tried
before anything is reported: a shortage names *all* the cells that cannot be filled, not just the first.

RELAXED policy: after every cell had its exact pass, a cell still short borrows, in this order, a question of a
neighbouring difficulty in its own scope, then another skill of its lesson, then any lesson of the scope (same item
type always). Each borrowed question is reported as a substitution with its reason.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

LEVELS = ("NB", "TH", "VD", "VDC")
NEIGHBOUR_LEVELS = {"NB": ("TH",), "TH": ("NB", "VD"), "VD": ("TH", "VDC"), "VDC": ("VD",)}
SECTION_OF_ITEM_TYPE = {
    "SINGLE_CHOICE": "PART_I_MCQ",
    "CLUSTER_TRUE_FALSE": "PART_II_TF4",
    "SHORT_NUMERIC": "PART_III_SHORT",
}
_SECTION_RANK = {"SINGLE_CHOICE": 1, "CLUSTER_TRUE_FALSE": 2, "SHORT_NUMERIC": 3}


@dataclass(frozen=True, slots=True)
class MatrixPoolQuestion:
    question_id: UUID
    question_version_id: UUID
    item_type: str
    difficulty_level: str
    lesson_node_id: UUID | None
    skill_node_id: UUID | None
    content_hash: str
    stimulus_id: UUID | None = None
    duplicate_cluster_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class MatrixCellRequirement:
    """`count` questions of `item_type` at `difficulty_level`; `None` lesson/skill means any in the pool."""

    cell_key: str
    item_type: str
    difficulty_level: str
    count: int
    lesson_node_id: UUID | None = None
    skill_node_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class SelectedMatrixItem:
    question_id: UUID
    question_version_id: UUID
    cell_key: str
    item_type: str
    section_code: str
    difficulty_level: str
    lesson_node_id: UUID | None
    skill_node_id: UUID | None
    stimulus_id: UUID | None
    content_hash: str
    sequence_order: int
    substitution_reason: str | None = None


@dataclass(frozen=True, slots=True)
class CellShortfall:
    cell_key: str
    required: int
    selected: int
    available: int  # exact-match candidates in the pool


@dataclass(frozen=True, slots=True)
class MatrixSelection:
    items: tuple[SelectedMatrixItem, ...]
    shortfalls: tuple[CellShortfall, ...]

    @property
    def substitutions(self) -> tuple[SelectedMatrixItem, ...]:
        return tuple(i for i in self.items if i.substitution_reason is not None)


class MatrixShortageError(ValueError):
    """STRICT: the pool cannot fill every cell exactly; `shortfalls` lists each short cell."""

    def __init__(self, shortfalls: Sequence[CellShortfall]) -> None:
        self.shortfalls = tuple(shortfalls)
        detail = ", ".join(f"{s.cell_key}: {s.selected}/{s.required} (pool {s.available})" for s in self.shortfalls)
        super().__init__(f"the question pool cannot fill {len(self.shortfalls)} cell(s): {detail}")


class MatrixSpecError(ValueError):
    """The cells themselves are invalid (duplicate key, unknown type or level, non-positive count)."""


Predicate = Callable[[MatrixPoolQuestion], bool]


def _exact(cell: MatrixCellRequirement) -> Predicate:
    return _scoped(cell, levels=(cell.difficulty_level,), lesson=True, skill=True)


def _scoped(cell: MatrixCellRequirement, *, levels: Sequence[str], lesson: bool, skill: bool) -> Predicate:
    level_set = frozenset(levels)

    def match(q: MatrixPoolQuestion) -> bool:
        if q.item_type != cell.item_type or q.difficulty_level not in level_set:
            return False
        if lesson and cell.lesson_node_id is not None and q.lesson_node_id != cell.lesson_node_id:
            return False
        return not (skill and cell.skill_node_id is not None and q.skill_node_id != cell.skill_node_id)

    return match


def _relaxed_steps(cell: MatrixCellRequirement) -> list[tuple[str, Predicate]]:
    own = cell.difficulty_level
    near = NEIGHBOUR_LEVELS[own]
    far = tuple(lv for lv in LEVELS if lv != own and lv not in near)
    steps: list[tuple[str, Predicate]] = [
        ("NEIGHBOUR_DIFFICULTY", _scoped(cell, levels=(lv,), lesson=True, skill=True)) for lv in near
    ]
    if cell.skill_node_id is not None:
        steps += [
            ("OTHER_SKILL_SAME_LESSON", _scoped(cell, levels=(lv,), lesson=True, skill=False))
            for lv in (own, *near, *far)
        ]
    if cell.lesson_node_id is not None:
        steps += [
            ("OTHER_LESSON_IN_SCOPE", _scoped(cell, levels=(lv,), lesson=False, skill=False))
            for lv in (own, *near, *far)
        ]
    return steps


def _validate(cells: Sequence[MatrixCellRequirement]) -> None:
    if not cells:
        raise MatrixSpecError("a matrix needs at least one cell")
    seen: set[str] = set()
    for c in cells:
        if c.cell_key in seen:
            raise MatrixSpecError(f"duplicate cell key {c.cell_key}")
        seen.add(c.cell_key)
        if c.item_type not in SECTION_OF_ITEM_TYPE:
            raise MatrixSpecError(f"cell {c.cell_key}: item type {c.item_type} cannot be drawn")
        if c.difficulty_level not in LEVELS:
            raise MatrixSpecError(f"cell {c.cell_key}: unknown difficulty {c.difficulty_level}")
        if c.count <= 0:
            raise MatrixSpecError(f"cell {c.cell_key}: count must be positive")


def select_items_by_matrix(
    pool: Sequence[MatrixPoolQuestion],
    cells: Sequence[MatrixCellRequirement],
    seed: int,
    *,
    relaxed: bool = False,
) -> MatrixSelection:
    """Fill every cell (see the module docstring). STRICT raises `MatrixShortageError` listing every short cell;
    RELAXED returns what it could, with the cells still short in `shortfalls`."""
    _validate(cells)
    rng = random.Random(seed)

    groups: dict[str, list[MatrixPoolQuestion]] = {}
    for q in sorted(pool, key=lambda c: str(c.question_version_id)):
        key = f"stimulus:{q.stimulus_id}" if q.stimulus_id is not None else f"single:{q.question_version_id}"
        groups.setdefault(key, []).append(q)
    blocks = sorted(groups.values(), key=lambda b: str(b[0].question_version_id))  # canonical, input order free

    exact_available = {c.cell_key: sum(1 for q in pool if _exact(c)(q)) for c in cells}
    cell_index = {c.cell_key: n for n, c in enumerate(cells)}
    order = sorted(cells, key=lambda c: (exact_available[c.cell_key], cell_index[c.cell_key]))

    used_questions: set[UUID] = set()
    used_clusters: set[UUID] = set()
    taken: dict[str, int] = {c.cell_key: 0 for c in cells}
    picks: list[tuple[MatrixCellRequirement, MatrixPoolQuestion, str | None, int]] = []

    def plan(candidates: Sequence[list[MatrixPoolQuestion]], room: int) -> list[list[MatrixPoolQuestion]]:
        chosen: list[list[MatrixPoolQuestion]] = []
        seen_q: set[UUID] = set()
        seen_c: set[UUID] = set()
        for block in candidates:
            if room == 0:
                break
            if len(block) > room:
                continue  # a stimulus group is never split
            if any(q.question_id in used_questions or q.question_id in seen_q for q in block):
                continue
            clusters = [q.duplicate_cluster_id for q in block if q.duplicate_cluster_id is not None]
            if len(set(clusters)) != len(clusters) or any(c in used_clusters or c in seen_c for c in clusters):
                continue
            chosen.append(block)
            room -= len(block)
            seen_q.update(q.question_id for q in block)
            seen_c.update(clusters)
        return chosen

    def fill(cell: MatrixCellRequirement, predicate: Predicate, reason: str | None) -> None:
        room = cell.count - taken[cell.cell_key]
        candidates = [b for b in blocks if all(predicate(q) for q in b)]
        rng.shuffle(candidates)
        chosen = plan(candidates, room)
        if sum(len(b) for b in chosen) < room and any(len(b) > 1 for b in candidates):
            # random order left gaps a stimulus group no longer fits: groups first (stable, so still seeded)
            packed = plan(sorted(candidates, key=len, reverse=True), room)
            if sum(len(b) for b in packed) > sum(len(b) for b in chosen):
                chosen = packed
        for block in chosen:
            for q in block:
                used_questions.add(q.question_id)
                if q.duplicate_cluster_id is not None:
                    used_clusters.add(q.duplicate_cluster_id)
                picks.append((cell, q, reason, len(picks)))
                taken[cell.cell_key] += 1

    for cell in order:
        fill(cell, _exact(cell), None)
    if relaxed:
        for cell in order:
            for reason, predicate in _relaxed_steps(cell):
                if taken[cell.cell_key] >= cell.count:
                    break
                fill(cell, predicate, reason)

    shortfalls = tuple(
        CellShortfall(c.cell_key, c.count, taken[c.cell_key], exact_available[c.cell_key])
        for c in cells
        if taken[c.cell_key] < c.count
    )
    if shortfalls and not relaxed:
        raise MatrixShortageError(shortfalls)

    # Paper order: part I, II, III; inside a part the learner's cell order; a stimulus group stays contiguous.
    ordered = sorted(picks, key=lambda p: (_SECTION_RANK[p[0].item_type], cell_index[p[0].cell_key], p[3]))
    items = tuple(
        SelectedMatrixItem(
            question_id=q.question_id,
            question_version_id=q.question_version_id,
            cell_key=cell.cell_key,
            item_type=q.item_type,
            section_code=SECTION_OF_ITEM_TYPE[q.item_type],
            difficulty_level=q.difficulty_level,
            lesson_node_id=q.lesson_node_id,
            skill_node_id=q.skill_node_id,
            stimulus_id=q.stimulus_id,
            content_hash=q.content_hash,
            sequence_order=n,
            substitution_reason=reason,
        )
        for n, (cell, q, reason, _) in enumerate(ordered, start=1)
    )
    return MatrixSelection(items=items, shortfalls=shortfalls)
