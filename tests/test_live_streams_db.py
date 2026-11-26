"""Realtime SSE: the shared polling stream (`app/platform/sse.py`), the live exam-room monitor
(`GET /api/v1/assessments/{id}/live-proctor/stream`) and the import run progress
(`GET /api/v1/ingestion/runs/{run_id}/stream`): staff and tenant RLS checks before the stream opens, no answer or
response content in a snapshot, events only on change, and an end event when the run is final."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.delivery import router as delivery_router_module
from app.modules.ingestion import router as ingestion_router_module
from app.platform.sse import format_sse, poll_event_stream
from tests.test_assembly_delivery_db import (
    ANSWER_WORDS,
    _headers,
    _published_paper,
    _seed,
    _start,
    _student,
    run,
)
from tests.test_assembly_delivery_db import client as client  # noqa: F401  (fixture)
from tests.test_assembly_delivery_db import world as world  # noqa: F401  (fixture)


def _events(body: str) -> list[tuple[str, dict]]:
    out = []
    for frame in body.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in fields:
            out.append((fields["event"], json.loads(fields["data"])))
    return out


@pytest.fixture
def fast_streams(monkeypatch):
    monkeypatch.setattr(delivery_router_module, "PROCTOR_POLL_SECONDS", 0.01)
    monkeypatch.setattr(delivery_router_module, "PROCTOR_MAX_STREAM_SECONDS", 0.05)
    monkeypatch.setattr(ingestion_router_module, "RUN_STREAM_POLL_SECONDS", 0.01)
    monkeypatch.setattr(ingestion_router_module, "RUN_STREAM_MAX_SECONDS", 0.05)


# --- the shared stream ------------------------------------------------------------------------------------------


def _collect(snapshots, **kwargs) -> list[bytes]:
    queue = list(snapshots)
    clock = {"t": 0.0}

    async def load():
        return queue.pop(0) if len(queue) > 1 else queue[0]

    async def sleep(seconds):
        clock["t"] += seconds

    async def never():
        return False

    async def gather():
        return [
            frame
            async for frame in poll_event_stream(
                load, event="snap", is_disconnected=never, sleep=sleep, clock=lambda: clock["t"], **kwargs
            )
        ]

    return asyncio.run(gather())


def test_stream_sends_only_changes_keepalives_and_ends_cleanly():
    frames = _collect(
        [{"n": 1}, {"n": 1}, {"n": 2}, {"n": 2}, {"n": 2}],
        interval_seconds=1,
        keepalive_seconds=2,
        max_seconds=6,
    )
    body = b"".join(frames).decode()
    assert body.startswith("retry: 3000\n\n")
    assert [e for e, _ in _events(body)] == ["snap", "snap", "reconnect"]
    assert [d for e, d in _events(body) if e == "snap"] == [{"n": 1}, {"n": 2}]
    assert ": keep-alive" in body

    final = b"".join(_collect([{"done": False}, {"done": True}], is_final=lambda s: s["done"])).decode()
    assert [e for e, _ in _events(final)] == ["snap", "snap", "end"]
    gone = b"".join(_collect([None])).decode()
    assert _events(gone) == [("gone", {"reason": "NOT_FOUND"})]


def test_a_frame_is_one_line_of_json_whatever_the_text():
    frame = format_sse("x", {"text": "line1\nline2\n\ndata: forged"}, event_id=3).decode()
    assert frame.count("\n\n") == 1 and frame.startswith("id: 3\nevent: x\ndata: {")


# --- live exam-room monitor --------------------------------------------------------------------------------------


def _admin(world, tenant="a"):
    return _headers(world[tenant], world[f"author_{tenant}"], roles=("TENANT_ADMIN",))


def test_live_proctor_streams_the_sittings_to_staff_only(client, world, fast_streams):  # noqa: F811
    _seed(world)
    paper = _published_paper(client, world)
    assessment_id = paper["assessment"]["id"]
    attempt = _start(client, world, assessment_id).json()["attempt_id"]
    url = f"/api/v1/assessments/{assessment_id}/live-proctor/stream"

    resp = client.get(url, headers=_admin(world))
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"].startswith("no-cache")
    events = _events(resp.text)
    assert events[0][0] == "snapshot" and events[-1][0] == "reconnect"
    snapshot = events[0][1]
    assert snapshot["scope"] == "ALL" and snapshot["counts"]["IN_PROGRESS"] == 1
    row = snapshot["attempts"][0]
    assert row["attempt_id"] == attempt and row["membership_id"] == str(world["member_a1"])
    assert row["question_count"] == 22 and row["overdue"] is False
    # nothing but bookkeeping: no answer, no response content, no question text
    assert set(snapshot) == {"assessment_id", "scope", "counts", "attempts", "truncated"}
    assert set(row) == {
        "attempt_id", "membership_id", "assignment_id", "status", "started_at", "deadline_at", "submitted_at",
        "question_count", "answered_count", "last_saved_at", "overdue",
    }  # fmt: skip
    lowered = resp.text.lower()
    assert not [w for w in (*ANSWER_WORDS, "response_payload", "stem_json") if f'"{w}"' in lowered]

    assert client.get(url).status_code == 401
    assert client.get(url, headers=_student(world)).status_code == 403, "a learner never watches the room"
    teacher_elsewhere = _headers(world["a"], world["author_a"], roles=("TEACHER",))
    assert client.get(url, headers=teacher_elsewhere).status_code == 404, "not their paper, not their class"
    assert client.get(url, headers=_admin(world, "b")).status_code == 404, "another tenant's paper"


# --- import run progress -----------------------------------------------------------------------------------------


async def _job(tenant: uuid.UUID, status: str, stages: list[tuple[str, str]]) -> uuid.UUID:
    async with SessionLocal() as session, session.begin():
        job_id = (
            await session.execute(
                text(
                    "INSERT INTO acquisition_jobs (tenant_id, job_type, job_status, current_stage, idempotency_key) "
                    "VALUES (:t, 'EXAM_IMPORT', :s, :c, :k) RETURNING id"
                ),
                {"t": tenant, "s": status, "c": stages[-1][0] if stages else None, "k": uuid.uuid4().hex},
            )
        ).scalar_one()
        for name, stage_status in stages:
            await session.execute(
                text(
                    "INSERT INTO pipeline_stage_runs (tenant_id, acquisition_job_id, stage_name, status) "
                    "VALUES (:t, :j, :n, :s)"
                ),
                {"t": tenant, "j": job_id, "n": name, "s": stage_status},
            )
    return job_id


def test_ingestion_run_stream_reports_each_step_and_ends_when_final(client, world, fast_streams):  # noqa: F811
    done = run(_job(world["a"], "COMPLETED", [("OCR", "COMPLETED"), ("LAYOUT", "COMPLETED"), ("SPLIT", "SKIPPED")]))
    resp = client.get(f"/api/v1/ingestion/runs/{done}/stream", headers=_admin(world))
    assert resp.status_code == 200, resp.text
    events = _events(resp.text)
    assert [e for e, _ in events] == ["progress", "end"]
    progress = events[0][1]["progress"]
    assert progress == {
        "current_stage": "SPLIT",
        "stages_done": 3,
        "stages_seen": 3,
        "failed_stage": None,
        "is_terminal": True,
    }
    assert events[0][1]["run"]["id"] == str(done)

    running = run(_job(world["a"], "RUNNING", [("OCR", "COMPLETED"), ("LAYOUT", "RUNNING")]))
    live = _events(client.get(f"/api/v1/ingestion/runs/{running}/stream", headers=_admin(world)).text)
    assert [e for e, _ in live] == ["progress", "reconnect"]
    assert live[0][1]["progress"]["stages_done"] == 1 and live[0][1]["progress"]["is_terminal"] is False

    url = f"/api/v1/ingestion/runs/{done}/stream"
    assert client.get(url, headers=_admin(world, "b")).status_code == 404, "another tenant's run"
    assert client.get(url, headers=_student(world)).status_code == 403
    assert client.get(f"/api/v1/ingestion/runs/{uuid.uuid4()}/stream", headers=_admin(world)).status_code == 404
