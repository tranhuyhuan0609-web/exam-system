"""`v1_reconcile_report --phase post`: keep `--tenant-id`, but name the tenant that holds the `LEG-*` rows."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.ops import v1_reconcile_report as rec

REQUESTED = "00000000-0000-0000-0000-000000000000"
OTHER = "01a1df80-8c05-71b6-9f25-623e0d1a0148"
THIRD = "01a1fce8-a7da-7dee-9bd9-413ad5665aad"


def test_no_hint_when_the_requested_tenant_has_legacy_rows():
    assert rec.build_tenant_hint(REQUESTED, 5, [(OTHER, 20)]) is None


def test_no_hint_when_no_other_tenant_has_legacy_rows():
    assert rec.build_tenant_hint(REQUESTED, 0, []) is None
    assert rec.build_tenant_hint(REQUESTED, 0, [(OTHER, 0)]) is None
    assert rec.build_tenant_hint(REQUESTED, 0, [(REQUESTED, 9)]) is None  # never suggests the tenant already passed


def test_hint_names_every_tenant_and_suggests_the_largest():
    hint = rec.build_tenant_hint(REQUESTED, 0, [(THIRD, 3), (OTHER, 20)])
    assert hint is not None
    assert hint["code"] == "LEGACY_ROWS_IN_OTHER_TENANT"
    assert hint["requested_tenant_id"] == REQUESTED
    assert hint["suggested_args"] == f"--tenant-id {OTHER}"
    assert [t["tenant_id"] for t in hint["legacy_tenants"]] == [THIRD, OTHER]
    assert "NOT switched" in hint["message"] and "23" in hint["message"]


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows

    def scalar_one(self) -> Any:
        return self._rows[0][0]


class _FakeConn:
    """Answers the three queries `detect_tenant_hint` issues; records the parameters it was given."""

    def __init__(self, *, columns: set[str], in_tenant: int, others: list[tuple[str, int]]) -> None:
        self.columns, self.in_tenant, self.others = columns, in_tenant, others
        self.params: list[dict[str, Any]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.params.append(dict(params or {}))
        if "information_schema.columns" in sql:
            return _Result([(c,) for c in self.columns])
        if "GROUP BY tenant_id" in sql:
            return _Result(list(self.others))
        return _Result([(self.in_tenant,)])


def _detect(conn: _FakeConn, existing: set[str] | None = None) -> dict[str, Any] | None:
    return asyncio.run(rec.detect_tenant_hint(conn, REQUESTED, existing or {"questions"}))  # type: ignore[arg-type]


def test_detect_reads_the_requested_tenant_and_the_others():
    conn = _FakeConn(columns={"tenant_id", "stable_code"}, in_tenant=0, others=[(OTHER, 20)])
    hint = _detect(conn)
    assert hint is not None and hint["suggested_args"] == f"--tenant-id {OTHER}"
    assert all(p.get("tid", REQUESTED) == REQUESTED for p in conn.params)  # the tenant passed is the one queried
    assert {p.get("prefix") for p in conn.params if "prefix" in p} == {"LEG-%"}


def test_detect_stops_when_the_requested_tenant_has_rows():
    conn = _FakeConn(columns={"tenant_id", "stable_code"}, in_tenant=4, others=[(OTHER, 20)])
    assert _detect(conn) is None
    assert len(conn.params) == 2  # columns + the tenant count, no cross-tenant scan


@pytest.mark.parametrize(("existing", "columns"), [(set(), {"stable_code"}), ({"questions"}, {"tenant_id"})])
def test_detect_is_silent_without_the_questions_table_or_stable_code(existing, columns):
    conn = _FakeConn(columns=columns, in_tenant=0, others=[(OTHER, 20)])
    assert asyncio.run(rec.detect_tenant_hint(conn, REQUESTED, existing)) is None  # type: ignore[arg-type]


def _post_report(hint: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "phase": "post",
        "tenant_id": REQUESTED,
        "question_readiness": {"published_with_taxonomy": 0, "published_without_taxonomy": 0},
        "sampled_integrity": {"zero_answer_leak_passed": True, "answer_key_integrity_passed": True},
        "row_reconciliation": {},
        "tenant_hint": hint,
        "passed": False,
    }


def test_console_prints_the_explicit_rerun_command(capsys):
    rec._print_console_report(_post_report(rec.build_tenant_hint(REQUESTED, 0, [(OTHER, 20)])))
    out = capsys.readouterr().out
    assert f"Tenant                   : {REQUESTED}" in out
    assert "LEGACY_ROWS_IN_OTHER_TENANT" in out
    assert f"python -m app.ops.v1_reconcile_report --phase post --tenant-id {OTHER}" in out


def test_console_prints_no_hint_when_there_is_none(capsys):
    rec._print_console_report(_post_report(None))
    assert "HINT" not in capsys.readouterr().out


def test_the_cli_keeps_the_tenant_it_was_given(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_run_report(**kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return _post_report(rec.build_tenant_hint(kwargs["tenant_id"], 0, [(OTHER, 20)]))

    monkeypatch.setattr(rec, "run_report", fake_run_report)
    assert rec.main(["--phase", "post", "--tenant-id", REQUESTED, "--database-url", "postgresql://x/y"]) == 1
    assert seen["tenant_id"] == REQUESTED
