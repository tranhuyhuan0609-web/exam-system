"""Independent solves for the question types one solve gets wrong: true/false statements and computed numbers."""

from __future__ import annotations

import asyncio
import itertools
import json

import httpx

from app.infrastructure.ai_solver import AiSolver, SolveRequest
from tests.ai_fakes import ai_settings

TF_OPTIONS = tuple(zip("abcd", ("p", "q", "r", "s"), strict=True))


def _solver(replies: list[dict]) -> tuple[AiSolver, list[str]]:
    """Answers the n-th call with the n-th reply (the last one repeats); records every prompt."""
    cycle = itertools.chain(replies, itertools.repeat(replies[-1]))
    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        prompts.append(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        reply = next(cycle)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]})

    return AiSolver(ai_settings(), transport=httpx.MockTransport(handler)), prompts


def _tf(answer: dict) -> dict:
    return {"answer": answer, "solution_steps": "x"}


ALL_TRUE = {"a": True, "b": True, "c": True, "d": True}
ONE_FALSE = {"a": True, "b": True, "c": True, "d": False}


def _solve(solver: AiSolver, item_type: str = "CLUSTER_TRUE_FALSE", **kw):
    options = TF_OPTIONS if item_type == "CLUSTER_TRUE_FALSE" else ()
    return asyncio.run(solver.solve(SolveRequest(stem_text="Cho hàm số.", item_type=item_type, options=options, **kw)))


def test_true_false_solves_that_agree_are_a_consensus() -> None:
    solver, prompts = _solver([_tf(ALL_TRUE)])
    result = _solve(solver)
    assert len(prompts) == 3 and result.key_confidence == "AI_CONSENSUS"
    assert result.answer_schema == {"statements": ALL_TRUE} and result.key_votes == ("ĐĐĐĐ",) * 3


def test_solves_that_split_pick_the_majority_and_ask_a_teacher_to_confirm() -> None:
    solver, _ = _solver([_tf(ALL_TRUE), _tf(ONE_FALSE), _tf(ONE_FALSE)])
    result = _solve(solver)
    assert result.answer_schema == {"statements": ONE_FALSE}
    assert result.key_confidence == "AI_MAJORITY" and result.needs_review
    assert any(w.startswith("AI_SOLVES_DISAGREE") for w in result.warnings)


def test_three_different_answers_are_a_split_that_needs_review() -> None:
    solver, _ = _solver([_tf(ALL_TRUE), _tf(ONE_FALSE), _tf({"a": False, "b": True, "c": True, "d": True})])
    result = _solve(solver)
    assert result.key_confidence == "AI_SPLIT" and result.needs_review and result.answer_schema is not None


def test_true_false_and_numeric_keys_always_go_to_a_teacher_even_when_the_solves_agree() -> None:
    solver, _ = _solver([_tf(ALL_TRUE)])
    assert _solve(solver).needs_review  # consensus was wrong on 4 of 9 wrong keys of a real paper
    solver, _ = _solver([{"answer": "0.97"}])
    assert _solve(solver, "SHORT_NUMERIC").needs_review


def test_a_computed_number_is_rounded_to_fit_the_four_answer_boxes() -> None:
    from app.infrastructure.ai_solver import fit_to_answer_boxes

    assert [fit_to_answer_boxes(x) for x in ("421.97", "0.97", "317.1428571", "4.9999", "12345", "1/3")] == [
        "422", "0.97", "317", "5", None, "1/3",
    ]  # fmt: skip


def test_a_multiple_choice_key_needs_no_review_when_the_solves_agree_and_a_printed_key_is_solved_once() -> None:
    solver, prompts = _solver([{"answer": "B", "solution_steps": "x"}])
    options = tuple(zip("ABCD", ("1", "2", "3", "4"), strict=True))
    single = asyncio.run(solver.solve(SolveRequest(stem_text="Chọn.", item_type="SINGLE_CHOICE", options=options)))
    assert len(prompts) == 3 and single.key_confidence == "AI_CONSENSUS" and not single.needs_review
    solver, prompts = _solver([_tf(ALL_TRUE)])
    printed = _solve(solver, existing_answer="ĐĐĐĐ")
    assert len(prompts) == 1 and printed.key_confidence == "FILE" and printed.answer_source == "EXISTING"


def test_numbers_are_compared_as_numbers_not_as_text() -> None:
    solver, _ = _solver([{"answer": "0.97"}, {"answer": "0,970"}, {"answer": "1.34"}])
    result = _solve(solver, "SHORT_NUMERIC")
    assert result.answer_schema == {"value": "0.97"} and result.key_confidence == "AI_MAJORITY"
