"""Pure core of the student exam builder: book order, cutoff scope, random compilation and the matrix selector."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.contracts.practice_blueprint import (
    DifficultyMix,
    ExamMatrixSpec,
    MatrixCellSpec,
    RandomByTopicOptions,
    StudentPracticeBlueprintRequest,
)
from app.modules.assembly.public import (
    MatrixCellRequirement,
    MatrixPoolQuestion,
    MatrixShortageError,
    MatrixSpecError,
    select_items_by_matrix,
)
from app.modules.practice.internal.blueprint import (
    BlueprintError,
    CurriculumNodeLite,
    cell_key,
    cells_from_spec,
    compile_random_cells,
    ordered_chapters,
    resolve_scope,
    split_by_mix,
    trim_tree,
)


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, name)


# Chương 1 (Bài 1, 2), Chương 2 (Bài 3, 4), Chương 10 (Bài 5): sequence_order restarts per chapter, and the codes
# sort wrongly as plain strings ("c10" < "c2"), as in the seeded KNTT books.
def _book() -> list[CurriculumNodeLite]:
    def node(code: str, level: str, parent: str | None, seq: int) -> CurriculumNodeLite:
        return CurriculumNodeLite(_id(code), _id(parent) if parent else None, level, code, code.upper(), seq)

    return [
        node("c10", "CHAPTER", None, 3),
        node("c10.b5", "LESSON", "c10", 1),
        node("c2.b4", "LESSON", "c2", 2),
        node("c1", "CHAPTER", None, 1),
        node("c2", "CHAPTER", None, 2),
        node("c1.b2", "LESSON", "c1", 2),
        node("c2.b3", "LESSON", "c2", 1),
        node("c1.b1", "LESSON", "c1", 1),
    ]


L1, L2, L3, L4, L5 = (_id(c) for c in ("c1.b1", "c1.b2", "c2.b3", "c2.b4", "c10.b5"))


def test_book_order_follows_chapters_then_lessons_not_raw_sequence_order():
    chapters = ordered_chapters(_book())
    assert [c.code for c in chapters] == ["c1", "c2", "c10"]
    assert [(lesson.code, lesson.order_no) for c in chapters for lesson in c.lessons] == [
        ("c1.b1", 1), ("c1.b2", 2), ("c2.b3", 3), ("c2.b4", 4), ("c10.b5", 5),
    ]  # fmt: skip


def test_cutoff_at_a_lesson_keeps_everything_up_to_it():
    assert resolve_scope(_book(), cutoff_node_id=L3) == (L1, L2, L3)


def test_cutoff_at_a_chapter_means_its_last_lesson():
    assert resolve_scope(_book(), cutoff_node_id=_id("c2")) == (L1, L2, L3, L4)


def test_no_cutoff_is_the_whole_book_and_chosen_lessons_come_back_in_book_order():
    assert resolve_scope(_book()) == (L1, L2, L3, L4, L5)
    assert resolve_scope(_book(), lesson_ids=[L4, L1]) == (L1, L4)


def test_unknown_lesson_or_cutoff_is_refused():
    with pytest.raises(BlueprintError) as exc:
        resolve_scope(_book(), lesson_ids=[_id("nope")])
    assert exc.value.code == "UNKNOWN_LESSON"
    with pytest.raises(BlueprintError) as exc:
        resolve_scope(_book(), cutoff_node_id=_id("nope"))
    assert exc.value.code == "UNKNOWN_CUTOFF"


def test_trim_tree_drops_lessons_and_chapters_past_the_cutoff():
    trimmed = trim_tree(_book(), resolve_scope(_book(), cutoff_node_id=L3))
    assert [(c.code, [lesson.code for lesson in c.lessons]) for c in trimmed] == [
        ("c1", ["c1.b1", "c1.b2"]),
        ("c2", ["c2.b3"]),
    ]


def test_split_by_mix_is_exact_and_balanced_by_default():
    assert split_by_mix(12, DifficultyMix()) == {"NB": 3, "TH": 3, "VD": 3, "VDC": 3}
    assert split_by_mix(6, DifficultyMix()) == {"NB": 2, "TH": 2, "VD": 1, "VDC": 1}
    assert split_by_mix(10, DifficultyMix(NB=4, TH=3, VD=2, VDC=1)) == {"NB": 4, "TH": 3, "VD": 2, "VDC": 1}
    assert sum(split_by_mix(7, DifficultyMix(NB=1, TH=1, VD=1, VDC=0)).values()) == 7


def test_random_compilation_spreads_over_skills_and_moves_empty_levels():
    s1, s2 = _id("skill-1"), _id("skill-2")
    availability = {
        (L1, s1, "SINGLE_CHOICE", "NB"): 5,
        (L1, s2, "SINGLE_CHOICE", "NB"): 5,
        (L2, s1, "SINGLE_CHOICE", "TH"): 5,
        (L3, s1, "SINGLE_CHOICE", "TH"): 5,
        (L5, s1, "SINGLE_CHOICE", "NB"): 50,  # outside the scope below: never used
    }
    compiled = compile_random_cells(
        counts_by_type={"SINGLE_CHOICE": 8},
        mix=DifficultyMix(NB=1, TH=1, VD=0, VDC=0),
        availability=availability,
        scope=(L1, L2, L3),
        seed=7,
    )
    by_key = {c.cell_key: c.count for c in compiled.cells}
    assert sum(by_key.values()) == 8
    assert by_key[cell_key(L1, s1, "SINGLE_CHOICE", "NB")] == 2
    assert by_key[cell_key(L1, s2, "SINGLE_CHOICE", "NB")] == 2
    assert by_key[cell_key(L2, s1, "SINGLE_CHOICE", "TH")] == 2
    assert by_key[cell_key(L3, s1, "SINGLE_CHOICE", "TH")] == 2
    assert all(c.lesson_node_id != L5 for c in compiled.cells)
    assert compiled.unallocated == ()

    # no VD at all in scope: its quota goes to TH (its nearest level), then what nothing can hold is reported
    starved = compile_random_cells(
        counts_by_type={"SINGLE_CHOICE": 30},
        mix=DifficultyMix(NB=0, TH=0, VD=1, VDC=0),
        availability=availability,
        scope=(L1, L2, L3),
        seed=7,
    )
    assert ("SINGLE_CHOICE", "VD", "TH", 10) in starved.level_moves
    assert sum(c.count for c in starved.cells) == 20
    assert starved.unallocated == (("SINGLE_CHOICE", "VD", 10),)


def test_cells_from_spec_rejects_lessons_outside_the_cutoff_and_duplicates():
    scope = (L1, L2)
    ok = cells_from_spec([MatrixCellSpec(lesson_node_id=L1, item_type="SINGLE_CHOICE", difficulty_level="NB", count=3)],
                         scope)  # fmt: skip
    assert ok[0].count == 3 and ok[0].lesson_node_id == L1
    with pytest.raises(BlueprintError) as exc:
        cells_from_spec([MatrixCellSpec(lesson_node_id=L4, item_type="SHORT_NUMERIC", difficulty_level="VD", count=2)],
                        scope)  # fmt: skip
    assert exc.value.code == "OUT_OF_SCOPE"
    dup = MatrixCellSpec(lesson_node_id=L1, item_type="SINGLE_CHOICE", difficulty_level="NB", count=1)
    with pytest.raises(BlueprintError) as exc:
        cells_from_spec([dup, dup], scope)
    assert exc.value.code == "DUPLICATE_CELL"


# --- the matrix selector -------------------------------------------------------------------------------------------


def _q(
    name: str,
    lesson: uuid.UUID,
    item_type: str = "SINGLE_CHOICE",
    level: str = "NB",
    *,
    skill: uuid.UUID | None = None,
    stimulus: str | None = None,
    cluster: str | None = None,
) -> MatrixPoolQuestion:
    return MatrixPoolQuestion(
        question_id=_id(f"q:{name}"),
        question_version_id=_id(f"v:{name}"),
        item_type=item_type,
        difficulty_level=level,
        lesson_node_id=lesson,
        skill_node_id=skill,
        content_hash=name,
        stimulus_id=_id(f"s:{stimulus}") if stimulus else None,
        duplicate_cluster_id=_id(f"c:{cluster}") if cluster else None,
    )


def _cell(key: str, lesson: uuid.UUID, item_type: str, level: str, count: int) -> MatrixCellRequirement:
    return MatrixCellRequirement(key, item_type, level, count, lesson_node_id=lesson)


def test_matrix_fills_each_exact_cell_and_orders_by_part():
    pool = [
        *(_q(f"a{i}", L1, "SINGLE_CHOICE", "NB") for i in range(5)),
        *(_q(f"b{i}", L2, "CLUSTER_TRUE_FALSE", "TH") for i in range(3)),
        *(_q(f"c{i}", L4, "SHORT_NUMERIC", "VD") for i in range(3)),
    ]
    cells = [
        _cell("sn", L4, "SHORT_NUMERIC", "VD", 2),
        _cell("mc", L1, "SINGLE_CHOICE", "NB", 3),
        _cell("tf", L2, "CLUSTER_TRUE_FALSE", "TH", 2),
    ]
    result = select_items_by_matrix(pool, cells, seed=11)
    assert [i.section_code for i in result.items] == ["PART_I_MCQ"] * 3 + ["PART_II_TF4"] * 2 + ["PART_III_SHORT"] * 2
    assert [i.sequence_order for i in result.items] == list(range(1, 8))
    assert {i.cell_key: i.lesson_node_id for i in result.items} == {"mc": L1, "tf": L2, "sn": L4}
    assert result.shortfalls == () and result.substitutions == ()


def test_same_seed_same_paper_whatever_the_pool_order():
    pool = [_q(f"a{i}", L1) for i in range(20)]
    cells = [_cell("mc", L1, "SINGLE_CHOICE", "NB", 5)]
    first = select_items_by_matrix(pool, cells, seed=3)
    assert select_items_by_matrix(list(reversed(pool)), cells, seed=3) == first
    assert select_items_by_matrix(pool, cells, seed=4) != first


def test_never_two_questions_of_one_duplicate_cluster():
    pool = [_q("a", L1, cluster="x"), _q("b", L1, cluster="x"), _q("c", L1, cluster="x"), _q("d", L1)]
    with pytest.raises(MatrixShortageError) as exc:
        select_items_by_matrix(pool, [_cell("mc", L1, "SINGLE_CHOICE", "NB", 3)], seed=1)
    assert exc.value.shortfalls[0].selected == 2  # one of the cluster + "d"
    ok = select_items_by_matrix(pool, [_cell("mc", L1, "SINGLE_CHOICE", "NB", 2)], seed=1)
    clusters = [
        q.duplicate_cluster_id for q in pool if q.question_version_id in {i.question_version_id for i in ok.items}
    ]
    assert len([c for c in clusters if c is not None]) <= 1


def test_a_stimulus_group_is_taken_whole_and_kept_contiguous_or_not_at_all():
    pool = [
        _q("g1", L1, stimulus="S"),
        _q("g2", L1, stimulus="S"),
        _q("g3", L1, stimulus="S"),
        _q("x", L1),
        _q("y", L1),
    ]
    picked = select_items_by_matrix(pool, [_cell("mc", L1, "SINGLE_CHOICE", "NB", 4)], seed=2)
    stim = [i for i in picked.items if i.stimulus_id is not None]
    assert len(stim) in (0, 3)
    if stim:
        orders = sorted(i.sequence_order for i in stim)
        assert orders == list(range(orders[0], orders[0] + 3))
    # 2 places cannot hold a group of 3: only the singles are taken
    two = select_items_by_matrix(pool, [_cell("mc", L1, "SINGLE_CHOICE", "NB", 2)], seed=2)
    assert all(i.stimulus_id is None for i in two.items)


def test_a_stimulus_group_spanning_two_difficulties_never_splits_into_one_cell():
    pool = [_q("g1", L1, level="NB", stimulus="S"), _q("g2", L1, level="TH", stimulus="S")]
    with pytest.raises(MatrixShortageError):
        select_items_by_matrix(pool, [_cell("nb", L1, "SINGLE_CHOICE", "NB", 1)], seed=1)


def test_strict_reports_every_short_cell_at_once():
    pool = [_q("a", L1), _q("b", L2, "SHORT_NUMERIC", "VD")]
    cells = [
        _cell("one", L1, "SINGLE_CHOICE", "NB", 2),
        _cell("two", L2, "SHORT_NUMERIC", "VD", 3),
        _cell("three", L3, "CLUSTER_TRUE_FALSE", "TH", 1),
    ]
    with pytest.raises(MatrixShortageError) as exc:
        select_items_by_matrix(pool, cells, seed=1)
    assert {(s.cell_key, s.required, s.selected, s.available) for s in exc.value.shortfalls} == {
        ("one", 2, 1, 1),
        ("two", 3, 1, 1),
        ("three", 1, 0, 0),
    }


def test_scarce_cells_are_served_first_so_a_broad_cell_does_not_starve_them():
    s1 = _id("skill-1")
    pool = [_q("only", L1, skill=s1), *(_q(f"o{i}", L1) for i in range(3))]
    broad = MatrixCellRequirement("broad", "SINGLE_CHOICE", "NB", 3, lesson_node_id=L1)
    narrow = MatrixCellRequirement("narrow", "SINGLE_CHOICE", "NB", 1, lesson_node_id=L1, skill_node_id=s1)
    result = select_items_by_matrix(pool, [broad, narrow], seed=5)
    assert {i.cell_key for i in result.items if i.content_hash == "only"} == {"narrow"}
    assert len({i.question_version_id for i in result.items}) == 4


def test_relaxed_borrows_neighbour_difficulty_then_other_lessons_and_says_why():
    pool = [_q("nb", L1, level="NB"), _q("th", L1, level="TH"), _q("far", L3, level="VDC")]
    cells = [_cell("want-nb", L1, "SINGLE_CHOICE", "NB", 3)]
    with pytest.raises(MatrixShortageError):
        select_items_by_matrix(pool, cells, seed=1)
    relaxed = select_items_by_matrix(pool, cells, seed=1, relaxed=True)
    reasons = {i.content_hash: i.substitution_reason for i in relaxed.items}
    assert reasons == {"nb": None, "th": "NEIGHBOUR_DIFFICULTY", "far": "OTHER_LESSON_IN_SCOPE"}
    assert relaxed.shortfalls == ()
    # never another item type, even relaxed: what is still missing is reported
    short = select_items_by_matrix(pool, [_cell("sn", L1, "SHORT_NUMERIC", "NB", 1)], seed=1, relaxed=True)
    assert short.items == () and short.shortfalls[0].selected == 0


def test_exact_matches_of_other_cells_are_not_stolen_by_substitution():
    pool = [_q("nb", L1, level="NB"), _q("th", L1, level="TH")]
    cells = [_cell("nb", L1, "SINGLE_CHOICE", "NB", 2), _cell("th", L1, "SINGLE_CHOICE", "TH", 1)]
    result = select_items_by_matrix(pool, cells, seed=1, relaxed=True)
    assert {i.content_hash: i.cell_key for i in result.items} == {"nb": "nb", "th": "th"}
    assert [(s.cell_key, s.selected) for s in result.shortfalls] == [("nb", 1)]


def test_invalid_cells_are_refused():
    with pytest.raises(MatrixSpecError):
        select_items_by_matrix([], [], seed=1)
    with pytest.raises(MatrixSpecError):
        select_items_by_matrix([], [_cell("e", L1, "ESSAY", "NB", 1)], seed=1)
    with pytest.raises(MatrixSpecError):
        select_items_by_matrix([], [_cell("a", L1, "SINGLE_CHOICE", "NB", 1)] * 2, seed=1)


# --- contracts -----------------------------------------------------------------------------------------------------


def _version() -> uuid.UUID:
    return _id("version")


def test_request_contract_matches_source_and_kind():
    random_opts = RandomByTopicOptions(single_choice_count=12, true_false_count=4, short_numeric_count=6)
    req = StudentPracticeBlueprintRequest(
        exam_kind="MIDTERM_PREP", source="RANDOM_BY_TOPIC", curriculum_version_id=_version(),
        cutoff_lesson_id=L4, random=random_opts,
    )  # fmt: skip
    assert req.effective_fill_policy == "RELAXED" and random_opts.total_questions == 22

    with pytest.raises(ValidationError):  # LESSON_DRILL needs lessons
        StudentPracticeBlueprintRequest(exam_kind="LESSON_DRILL", source="RANDOM_BY_TOPIC",
                                        curriculum_version_id=_version(), random=random_opts)  # fmt: skip
    with pytest.raises(ValidationError):  # CUSTOM_MATRIX needs a matrix
        StudentPracticeBlueprintRequest(exam_kind="FINAL_PREP", source="CUSTOM_MATRIX",
                                        curriculum_version_id=_version(), random=random_opts)  # fmt: skip
    with pytest.raises(ValidationError):  # ESSAY is not a learner item type
        MatrixCellSpec(lesson_node_id=L1, item_type="ESSAY", difficulty_level="NB", count=1)  # type: ignore[arg-type]

    unresolved = ExamMatrixSpec(
        source="IMAGE_MATRIX_IMPORT", curriculum_version_id=_version(),
        cells=(MatrixCellSpec(lesson_match="Bài 4 Chương 2", item_type="SHORT_NUMERIC", difficulty_level="VD",
                              count=2),),
    )  # fmt: skip
    assert not unresolved.is_resolved
    with pytest.raises(ValidationError):  # an image matrix must be resolved to lesson ids before generating
        StudentPracticeBlueprintRequest(exam_kind="FINAL_PREP", source="IMAGE_MATRIX_IMPORT",
                                        curriculum_version_id=_version(), matrix=unresolved)  # fmt: skip
    custom = ExamMatrixSpec(
        source="CUSTOM_MATRIX", curriculum_version_id=_version(),
        cells=(MatrixCellSpec(lesson_node_id=L1, item_type="SINGLE_CHOICE", difficulty_level="NB", count=3),),
    )  # fmt: skip
    req2 = StudentPracticeBlueprintRequest(exam_kind="FINAL_PREP", source="CUSTOM_MATRIX",
                                           curriculum_version_id=_version(), matrix=custom)  # fmt: skip
    assert req2.effective_fill_policy == "STRICT"
    with pytest.raises(ValidationError):  # a paper is bounded
        ExamMatrixSpec(
            source="CUSTOM_MATRIX", curriculum_version_id=_version(),
            cells=tuple(MatrixCellSpec(lesson_node_id=_id(f"l{i}"), item_type="SINGLE_CHOICE", difficulty_level="NB",
                                       count=50) for i in range(3)),
        )  # fmt: skip


# --- a worked solution follows the shuffled labels -----------------------------------------------------------------


def test_a_solution_names_the_options_as_the_learner_saw_them():
    from app.modules.practice.internal.service import relabel_choice_letters

    shown_as = {"item_type": "SINGLE_CHOICE", "option_order": ["C", "A", "D", "B"]}  # A<-C, B<-A, C<-D, D<-B
    assert relabel_choice_letters(shown_as, "Ta có x = 2. Chọn A.") == "Ta có x = 2. Chọn B."
    assert relabel_choice_letters(shown_as, "Đáp án: C") == "Đáp án: A"
    listed = relabel_choice_letters(shown_as, "A. sai\nB. đúng\nVậy đáp án đúng là B")
    assert listed == "B. sai\nD. đúng\nVậy đáp án đúng là D"
    assert relabel_choice_letters(shown_as, "chọn (D)") == "chọn (C)"
    # geometry names, words and other item types are left alone
    plain = "Điểm A và B thuộc d; ABCD là hình vuông"
    assert relabel_choice_letters(shown_as, plain) == plain
    assert relabel_choice_letters({"item_type": "SHORT_NUMERIC"}, "Chọn A") == "Chọn A"
    assert relabel_choice_letters(None, "Chọn A") == "Chọn A"
    assert relabel_choice_letters({"item_type": "SINGLE_CHOICE", "option_order": ["A", "B"]}, "Chọn B") == "Chọn B"


def test_an_explanation_repairs_latex_a_json_escape_broke():
    from app.modules.practice.internal.service import _explanation_of

    # an older Drive ingest stored "\text" as "\" + TAB + "ext" and "\frac" as FORM FEED + "rac"
    backslash, tab, form_feed = chr(92), chr(9), chr(12)
    broken = {"solution_steps": [f"$2 {backslash}{tab}ext{{ là số}}$", f"${form_feed}rac{{1}}{{2}}$"]}
    fixed = _explanation_of(broken)
    assert tab not in fixed and form_feed not in fixed
    assert f"$2 {backslash}text{{ là số}}$" in fixed  # one backslash: \text, not \\text (a LaTeX line break)
    assert f"${backslash}frac{{1}}{{2}}$" in fixed
