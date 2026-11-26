"""GATE-08: `eval-sympy` replays stored solver expressions through the isolated sandbox and reports the rate."""

from __future__ import annotations

import asyncio
import sys
import uuid
from decimal import Decimal

import pytest

from app import cli
from app.modules.quality import public as quality

T1 = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
T2 = uuid.UUID("00000000-0000-0000-0000-0000000000a2")


def _item(
    expr: str, target: str | None, tenant: uuid.UUID = T1, origin: str = quality.MATCHED_AT_INGEST
) -> quality.StoredExpression:
    return quality.StoredExpression(tenant, uuid.uuid4(), "SHORT_NUMERIC", expr, target, origin)


def _fake_verifier(results: dict[str, quality.AnswerCheck]):
    def verify(expr: str, target: str) -> quality.AnswerCheck:
        return results[expr]

    return verify


def _run(items, verifier, **kwargs) -> quality.SympyEvalReport:
    return asyncio.run(quality.evaluate_stored_expressions(items, verifier=verifier, **kwargs))


# --- numeric target (same rule as the publish gate) ---------------------------------------------------------------


def test_short_numeric_target_is_the_stored_value():
    assert quality.numeric_target("SHORT_NUMERIC", {"value": "2,5"}, []) == "2,5"
    assert quality.numeric_target("SHORT_NUMERIC", {"value": 3}, []) == "3"
    assert quality.numeric_target("SHORT_NUMERIC", {"value": "  "}, []) is None
    assert quality.numeric_target("SHORT_NUMERIC", None, []) is None


def test_single_choice_target_is_the_number_on_the_correct_option():
    options = [{"key": "A", "text": "12"}, {"key": "B", "text": "3/4"}, {"key": "C", "text": "hình vuông"}]
    assert quality.numeric_target("SINGLE_CHOICE", {"correct_option": "B"}, options) == "3/4"
    assert quality.numeric_target("SINGLE_CHOICE", {"correct_option": "C"}, options) is None  # not a number
    assert quality.numeric_target("SINGLE_CHOICE", {"correct_option": "Z"}, options) is None
    assert quality.numeric_target("SINGLE_CHOICE", {"correct_option": "A"}, "not a list") is None


def test_other_item_types_have_no_target():
    assert quality.numeric_target("ESSAY", {"value": "1"}, []) is None


# --- the report -----------------------------------------------------------------------------------------------------


def test_rate_counts_matches_over_checked_rows_and_skips_rows_without_target():
    items = [_item("a1", "1"), _item("a2", "2"), _item("bad", "3", T2), _item("free", None, T2)]
    report = _run(
        items,
        _fake_verifier(
            {
                "a1": quality.AnswerCheck(matches=True, computed="1"),
                "a2": quality.AnswerCheck(matches=True, computed="2"),
                "bad": quality.AnswerCheck(matches=False, computed="4"),
            }
        ),
    )
    assert (report.total, report.checked, report.matched, report.mismatched, report.no_target) == (4, 3, 2, 1, 1)
    assert report.rate == Decimal("0.6667")
    assert not report.meets()
    assert report.meets(Decimal("0.6"))
    assert report.by_tenant[str(T1)] == {"total": 2, "checked": 2, "matched": 2}
    assert report.by_tenant[str(T2)] == {"total": 2, "checked": 1, "matched": 0}
    data = report.as_dict(with_outcomes=True)
    assert data["rate"] == "0.6667" and data["meets_gate_08"] is False
    assert sorted(o["status"] for o in data["outcomes"]) == ["MATCH", "MATCH", "MISMATCH", "NO_TARGET"]


def test_attempted_expressions_count_and_each_origin_has_its_own_rate():
    items = [
        _item("m1", "1"),
        _item("m2", "2"),
        _item("a1", "3", origin=quality.ATTEMPTED),
        _item("a2", "4", origin=quality.ATTEMPTED),
    ]
    report = _run(
        items,
        _fake_verifier(
            {
                "m1": quality.AnswerCheck(matches=True),
                "m2": quality.AnswerCheck(matches=True),
                "a1": quality.AnswerCheck(matches=True),  # the sandbox can read it now
                "a2": quality.AnswerCheck(matches=False, computed="5"),
            }
        ),
    )
    assert report.rate == Decimal("0.75") and not report.only_matched_at_ingest
    data = report.as_dict(with_outcomes=True)
    assert data["by_origin"][quality.MATCHED_AT_INGEST] == {"total": 2, "checked": 2, "matched": 2, "rate": "1.0000"}
    assert data["by_origin"][quality.ATTEMPTED] == {"total": 2, "checked": 2, "matched": 1, "rate": "0.5000"}
    assert "warning" not in data
    assert {o["origin"] for o in data["outcomes"]} == {quality.MATCHED_AT_INGEST, quality.ATTEMPTED}


def test_a_rate_over_ingest_matches_only_is_flagged_as_biased():
    report = _run([_item("m", "1")], _fake_verifier({"m": quality.AnswerCheck(matches=True)}))
    assert report.rate == Decimal(1) and report.only_matched_at_ingest
    assert "reproducibility" in report.as_dict()["warning"]


def test_an_unavailable_sandbox_never_raises_the_rate():
    items = [_item("x", "1"), _item("y", "2")]
    unavailable = quality.AnswerCheck(matches=False, error=quality.SANDBOX_WORKER_UNAVAILABLE)
    report = _run(items, _fake_verifier({"x": unavailable, "y": unavailable}))
    assert report.checked == 2 and report.matched == 0
    assert report.rate == Decimal(0)
    assert report.sandbox_unavailable
    assert report.errors == {"SANDBOX_WORKER_UNAVAILABLE": 2}


def test_nothing_to_check_does_not_pass_the_gate():
    report = _run([], _fake_verifier({}))
    assert report.rate is None and not report.meets()
    assert report.as_dict()["rate"] is None


def test_concurrency_is_bounded():
    import threading

    running = 0
    peak = 0
    lock = threading.Lock()

    def verify(expr: str, target: str) -> quality.AnswerCheck:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        import time

        time.sleep(0.02)
        with lock:
            running -= 1
        return quality.AnswerCheck(matches=True)

    report = _run([_item(str(i), "1") for i in range(12)], verify, concurrency=3)
    assert report.matched == 12
    assert peak <= 3


# --- the CLI --------------------------------------------------------------------------------------------------------


def test_cli_registers_eval_sympy_with_a_95_percent_default():
    import argparse

    parser = argparse.ArgumentParser()
    cli._add_ops_parsers(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["eval-sympy"])
    assert args.min_rate == Decimal("0.95") and args.tenant is None and args.limit == 5000


@pytest.mark.parametrize(
    "argv", [["eval-sympy", "--limit", "0"], ["eval-sympy", "--min-rate", "1.5"], ["eval-sympy", "--concurrency", "0"]]
)
def test_cli_rejects_bad_arguments_before_touching_the_database(argv, monkeypatch):
    import argparse

    parser = argparse.ArgumentParser()
    cli._add_ops_parsers(parser.add_subparsers(dest="command"))
    args = parser.parse_args(argv)

    async def boom(*a, **k):
        raise AssertionError("database touched")

    monkeypatch.setattr(cli, "active_tenant_ids", boom)
    assert asyncio.run(cli._run_eval_sympy(args)) == 2


# --- the real sandbox (Linux rlimits or Windows Job Object) ----------------------------------------------------------


@pytest.mark.skipif(sys.platform not in ("linux", "win32"), reason="needs rlimits (Linux) or a Job Object (Windows)")
def test_real_sandbox_replay():
    items = [
        _item("Rational(5, 2)", "2,5"),
        _item("sqrt(2)*sqrt(2)", "2"),
        _item("2^10", "1000"),  # wrong key: mismatch, not an error
        _item("__import__('os')", "1"),  # rejected by the whitelist: an error, never a match
    ]
    report = _run(items, quality.verify_numeric_answer, concurrency=2)
    assert (report.checked, report.matched, report.mismatched) == (4, 2, 1)
    assert report.errors == {quality.FORBIDDEN_SYNTAX_TOKEN: 1}
    assert not report.sandbox_unavailable
