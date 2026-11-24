"""Fewer AI calls for the same keys: the printed-key fast path, adaptive voting, and no needless question picture."""

from __future__ import annotations

import asyncio
import itertools
import json
import uuid
from types import SimpleNamespace

import httpx

from app.infrastructure.ai_solver import AiSolver, SolveRequest, TaxonomyHint, text_is_clean
from app.modules.questions.internal.machine_ingest import RawQuestion, solve_images
from tests.ai_fakes import ai_settings

TF_OPTIONS = tuple(zip("abcd", ("p đúng", "q đúng", "r đúng", "s đúng"), strict=True))
SC_OPTIONS = tuple(zip("ABCD", ("Đồng biến", "Nghịch biến", "Hằng", "Không xác định"), strict=True))
SOLUTION = "Theo định nghĩa, hàm số đồng biến trên khoảng đã cho nên chọn A."


def _hint(name: str, code: str) -> TaxonomyHint:
    return TaxonomyHint(id=uuid.uuid4(), code=code, name=name)


def _solver(replies: list[dict], *, checker=None) -> tuple[AiSolver, list[dict]]:
    cycle = itertools.chain(replies, itertools.repeat(replies[-1]))
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(next(cycle))}]}}]})

    return AiSolver(ai_settings(), transport=httpx.MockTransport(handler), numeric_checker=checker), bodies


def _run(solver: AiSolver, **kw):
    return asyncio.run(solver.solve(SolveRequest(**kw)))


def test_a_printed_key_and_solution_on_clean_text_need_no_call_when_the_file_settles_topic_and_level() -> None:
    solver, calls = _solver([{"answer": "B"}])
    only = _hint("Tính đơn điệu của hàm số", "c1.b1.d1")
    result = _run(
        solver, stem_text="Hàm số đã cho có tính chất nào?", item_type="SINGLE_CHOICE", options=SC_OPTIONS,
        existing_answer="A", source_solution=SOLUTION, taxonomy_nodes=(only,), difficulty_hint="NB",
    )  # fmt: skip
    assert calls == []
    assert result.answer_schema == {"correct_option": "A"} and result.answer_source == "EXISTING"
    assert result.taxonomy_node_id == only.id and result.topic_source == "SCOPE" and result.difficulty_level == "NB"
    assert result.solution_steps == SOLUTION
    # no AI vote is made up: the gate never sees the printed key as corroborated by an independent solve
    assert result.key_votes == () and result.key_confidence == "FILE" and not result.needs_review


def test_several_topics_take_one_light_text_only_call_for_the_topic_and_the_level() -> None:
    a, b = _hint("Cực trị", "c1.b2.d1"), _hint("Đơn điệu", "c1.b1.d1")
    solver, calls = _solver([{"taxonomy_node_id": str(a.id), "difficulty_level": "TH", "answer": "D"}])
    result = _run(
        solver, stem_text="Mỗi khẳng định sau đúng hay sai?", item_type="CLUSTER_TRUE_FALSE", options=TF_OPTIONS,
        existing_answer="ĐSĐS", source_solution="a) Đúng vì p. b) Sai vì q. c) Đúng. d) Sai.",
        taxonomy_nodes=(a, b), images=(b"figure",),
    )  # fmt: skip
    assert len(calls) == 1 and len(calls[0]["contents"][0]["parts"]) == 1  # no picture sent
    assert "KHÔNG giải lại" in calls[0]["contents"][0]["parts"][0]["text"]
    assert result.taxonomy_node_id == a.id and result.difficulty_level == "TH" and result.key_votes == ()
    assert result.answer_schema == {"statements": {"a": True, "b": False, "c": True, "d": False}}


def test_the_fast_path_is_refused_for_broken_text_computations_and_mathtype_files() -> None:
    def calls_for(**kw) -> int:
        solver, calls = _solver([{"answer": "A", "solution_steps": "x"}])
        base = {
            "stem_text": "Hàm số đã cho có tính chất nào?", "item_type": "SINGLE_CHOICE", "options": SC_OPTIONS,
            "existing_answer": "A", "source_solution": SOLUTION, "difficulty_hint": "NB",
        }  # fmt: skip
        _run(solver, **{**base, **kw})
        return len(calls)

    assert calls_for() == 0
    assert calls_for(stem_text="Giá trị của x2 + 1 = 5 là") == 1  # a formula outside $...$: the solve still runs
    assert calls_for(stem_text="Hàm số  có tính chất nào?") == 1  # Symbol-font debris
    assert calls_for(needs_independent_solve=True) == 1  # the gate wants an AI vote for a computed key
    assert calls_for(ole_equations=True) == 1
    assert calls_for(source_solution="Chọn A.") == 1  # too short to be a worked solution
    assert calls_for(item_type="SHORT_NUMERIC", options=(), existing_answer="5") == 1


def test_a_number_its_own_expression_reproduces_in_the_sandbox_is_solved_once() -> None:
    match = lambda expr, value: SimpleNamespace(matches=True, error=None)  # noqa: E731
    solver, calls = _solver([{"answer": "12", "numeric_expression": "3*4"}], checker=match)
    result = _run(solver, stem_text="Tính 3 nhân 4.", item_type="SHORT_NUMERIC")
    assert len(calls) == 1 and result.numeric_check == "MATCH" and result.answer_schema == {"value": "12"}
    assert result.needs_review  # a computed AI key still goes to a teacher, as before
    assert result.numeric_expression == "3*4"  # kept for the gate to check again, without another call

    mismatch = lambda expr, value: SimpleNamespace(matches=False, error="MISMATCH")  # noqa: E731
    solver, calls = _solver([{"answer": "12", "numeric_expression": "3*5"}], checker=mismatch)
    result = _run(solver, stem_text="Tính 3 nhân 4.", item_type="SHORT_NUMERIC")
    assert len(calls) == 3  # no vote survives the sandbox: every solve is made
    assert result.numeric_expression is None  # an expression the sandbox refuted is never kept

    solver, calls = _solver([{"answer": "12"}])  # no expression, no sandbox: a second solve must agree
    result = _run(solver, stem_text="Tính 3 nhân 4.", item_type="SHORT_NUMERIC")
    assert len(calls) == 2 and result.key_confidence == "AI_CONSENSUS"


def test_two_multiple_choice_solves_that_disagree_call_a_third_to_decide() -> None:
    solver, calls = _solver([{"answer": "A"}, {"answer": "B"}, {"answer": "B"}])
    result = _run(solver, stem_text="Chọn.", item_type="SINGLE_CHOICE", options=SC_OPTIONS)
    assert len(calls) == 3 and result.answer_schema == {"correct_option": "B"}
    assert result.key_confidence == "AI_MAJORITY"


def test_clean_text_is_text_without_debris_and_with_every_formula_delimited() -> None:
    assert text_is_clean("Cho hàm số $y = x^2 + 1$. Tìm khoảng đồng biến.")
    assert not text_is_clean("Cho hàm số y = x2 + 1.")
    assert not text_is_clean("Cho $y = x^2")
    assert not text_is_clean("Xét [[FIG_1]] bên dưới.")


def test_the_question_picture_goes_with_the_solve_only_when_its_text_needs_it() -> None:
    clean = RawQuestion(
        item_type="SINGLE_CHOICE", stem_text="Cho hàm số $y=x^2$. Chọn khẳng định đúng.", image_png=b"page",
        figure_pngs=(b"fig",),
    )  # fmt: skip
    options = SC_OPTIONS
    assert solve_images(clean, options) == [b"fig"]
    broken = RawQuestion(item_type="SINGLE_CHOICE", stem_text="Cho hàm số y = x2. Chọn.", image_png=b"page")
    assert solve_images(broken, options) == [b"page"]
    missing_figure = RawQuestion(
        item_type="SINGLE_CHOICE", stem_text="Cho đồ thị hàm số như hình vẽ. Chọn khẳng định đúng.", image_png=b"page"
    )
    assert solve_images(missing_figure, options) == [b"page"]
    mathtype = RawQuestion(item_type="ESSAY", stem_text="Giải phương trình.", image_png=b"page", ole_equations=True)
    assert solve_images(mathtype, ()) == [b"page"]
