"""`python -m app.cli run-nightly-harvest` and `pilot-preflight` against the test database.

The network never opens: the Drive and crawler entry points are replaced by recorders. What these tests hold:
  * a dry run (the default) writes nothing and never calls the Drive / crawler entry points;
  * `--apply` writes only DRAFT-side data (duplicate clusters waiting for a reviewer): no question is published;
  * a step that fails does not stop the next one, and its error carries no credential;
  * the pre-flight exits 0 / 1, lists each concrete warning, and never prints a key.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app import cli
from app.config import get_settings
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_content_db import world  # noqa: F401  (fixture)
from tests.test_dedup_exam_import_db import _insert_candidate
from tests.test_question_bank_api_db import _insert_question

SECRET_KEY = "AIzaSyFAKE-SECRET-KEY-0123456789"
STEM = "Tính đạo hàm của hàm số y = x^2 tại điểm x = 3"


def run(coro):
    return asyncio.run(coro)


async def _slug(tenant: uuid.UUID) -> str:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        return (await session.execute(text("SELECT slug FROM tenants WHERE id = :t"), {"t": tenant})).scalar_one()


async def _member(tenant: uuid.UUID, roles: str, user: uuid.UUID | None = None) -> uuid.UUID:
    async with tenant_transaction(tenant) as session:
        if user is None:
            user = (
                await session.execute(
                    text("INSERT INTO users (email_blind_index) VALUES (:b) RETURNING id"),
                    {"b": uuid.uuid4().hex + uuid.uuid4().hex},
                )
            ).scalar_one()
        await session.execute(
            text("INSERT INTO memberships (tenant_id, user_id, roles) VALUES (:t, :u, :r)"),
            {"t": tenant, "u": user, "r": [roles]},
        )
    return user


async def _crawler_source(tenant: uuid.UUID, name: str) -> uuid.UUID:
    async with tenant_transaction(tenant) as session:
        return (
            await session.execute(
                text(
                    "INSERT INTO sources (tenant_id, source_type, name, base_uri, adapter_key, policy_status, "
                    "rights_status) VALUES (:t, 'WEB_CRAWLER', :n, 'https://example.test', 'vietjack', 'ACTIVE', "
                    "'PENDING_REVIEW') RETURNING id"
                ),
                {"t": tenant, "n": name},
            )
        ).scalar_one()


async def _drive_connection(tenant: uuid.UUID) -> uuid.UUID:
    async with tenant_transaction(tenant) as session:
        source = (
            await session.execute(
                text(
                    "INSERT INTO sources (tenant_id, source_type, name, policy_status, rights_status) "
                    "VALUES (:t, 'MANUAL_UPLOAD', 'drive', 'ACTIVE', 'OWNED') RETURNING id"
                ),
                {"t": tenant},
            )
        ).scalar_one()
        return (
            await session.execute(
                text(
                    "INSERT INTO source_connections (tenant_id, source_id, secret_vault_ref, granted_scopes, status) "
                    "VALUES (:t, :s, 'env:TEST_DRIVE', ARRAY['drive.readonly']::varchar[], "
                    "'CONNECTED') RETURNING id"
                ),
                {"t": tenant, "s": source},
            )
        ).scalar_one()


async def _counts(tenant: uuid.UUID) -> dict[str, int]:
    async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
        out = {}
        for name, sql in {
            "clusters": "SELECT count(*) FROM duplicate_clusters",
            "clustered_candidates": "SELECT count(*) FROM question_candidates WHERE duplicate_cluster_id IS NOT NULL",
            "published": "SELECT count(*) FROM questions WHERE publication_status = 'PUBLISHED'",
        }.items():
            out[name] = (await session.execute(text(sql))).scalar_one()
        return out


class Recorder:
    """Stands in for the Drive / crawler entry points; remembers the calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail_for: set[uuid.UUID] = set()
        self.crawl_error: Exception | None = None

    async def start_site_crawl(self, **kwargs):
        self.calls.append(("start_site_crawl", kwargs))
        if kwargs["source_id"] in self.fail_for:
            raise RuntimeError("seed fetch failed")
        return ("https://example.test/a", "https://example.test/b")

    async def process_crawl_queue_once(self, tenant_id, solver, **kwargs):
        self.calls.append(("process_crawl_queue_once", {"tenant_id": tenant_id, **kwargs}))
        if self.crawl_error is not None:
            raise self.crawl_error
        return SimpleNamespace(listings=1, details=2, queued=3, questions_created=4, failed=0, deferred=0, errors=[])

    async def fetch_and_ingest_folder(self, **kwargs):
        self.calls.append(("fetch_and_ingest_folder", kwargs))
        files = (
            SimpleNamespace(kind="EXAM", duplicate_question_ids=(uuid.uuid4(),), unresolved_questions=1),
            SimpleNamespace(kind="SKIPPED", duplicate_question_ids=(), unresolved_questions=0),
        )
        return SimpleNamespace(listed=2, files=files, created_question_count=7)

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


@pytest.fixture
def rec(monkeypatch) -> Recorder:
    recorder = Recorder()
    monkeypatch.setattr(cli, "start_site_crawl", recorder.start_site_crawl)
    monkeypatch.setattr(cli, "process_crawl_queue_once", recorder.process_crawl_queue_once)
    monkeypatch.setattr(cli, "fetch_and_ingest_folder", recorder.fetch_and_ingest_folder)
    monkeypatch.setattr(cli, "_solver", lambda: object())
    return recorder


@pytest.fixture
def pilot(world):  # noqa: F811
    """A school with its admin, one active crawler source and two candidates with the same stem."""
    tenant = world["a"]
    admin = run(_member(tenant, "TENANT_ADMIN", world["user_a"]))
    source = run(_crawler_source(tenant, "vietjack"))
    candidates = [_insert_candidate(tenant_id=tenant, stem_md=STEM, options_md=["1", "6", "9", "12"]) for _ in range(2)]
    return {"tenant": tenant, "slug": run(_slug(tenant)), "admin": admin, "source": source, "candidates": candidates}


def _harvest(pilot, **kwargs):
    return run(cli.run_nightly_harvest(tenant_slug=pilot["slug"], **kwargs))


# --- run-nightly-harvest -------------------------------------------------------------------------------------------


def test_dry_run_is_the_default_and_writes_nothing(pilot, rec):
    before = run(_counts(pilot["tenant"]))
    report = _harvest(pilot)
    assert report["mode"] == "dry-run"
    assert report["steps"]["crawl"]["status"] == "DRY_RUN"
    assert [s["source_id"] for s in report["steps"]["crawl"]["sources"]] == [str(pilot["source"])]
    assert report["steps"]["dedup"] == {"status": "DRY_RUN", "unclustered_candidates": 2, "would_scan": 2}
    assert report["steps"]["drive"]["status"] == "SKIPPED"
    assert rec.calls == [], "a dry run never reaches the Drive or the crawler"
    assert run(_counts(pilot["tenant"])) == before
    assert report["ok"] is True


def test_apply_opens_duplicate_clusters_and_publishes_nothing(pilot, rec):
    before = run(_counts(pilot["tenant"]))
    report = _harvest(pilot, apply=True)
    assert report["mode"] == "apply"
    dedup = report["steps"]["dedup"]
    assert (dedup["status"], dedup["scanned"], dedup["matched"], dedup["distinct_clusters"]) == ("OK", 2, 2, 1)
    after = run(_counts(pilot["tenant"]))
    assert after["clusters"] == before["clusters"] + 1
    assert after["clustered_candidates"] == 2
    assert after["published"] == before["published"] == 0, "the harvest never publishes"

    async def status():
        async with tenant_transaction(pilot["tenant"], role=DbRole.APP_RW) as session:
            return (await session.execute(text("SELECT status FROM duplicate_clusters"))).scalars().all()

    assert run(status()) == ["PENDING_REVIEW"], "a person decides the cluster"
    # the crawler ran under the school's admin, with the limit given
    assert rec.names() == ["start_site_crawl", "process_crawl_queue_once"]
    assert rec.calls[0][1]["requested_by"] == pilot["admin"]
    assert rec.calls[1][1]["limit"] == cli.DEFAULT_LIMIT
    assert report["steps"]["crawl"]["questions_created"] == 4


def test_limit_and_steps_select_the_work(pilot, rec):
    report = _harvest(pilot, apply=True, steps=["dedup"], limit=1)
    assert list(report["steps"]) == ["dedup"]
    assert report["steps"]["dedup"]["scanned"] == 1
    assert rec.calls == []


def test_a_failing_step_does_not_stop_the_next_and_leaks_no_secret(pilot, rec):
    rec.crawl_error = RuntimeError(f"GET https://x.test/files?key={SECRET_KEY}&alt=media failed")
    report = _harvest(pilot, apply=True)
    crawl = report["steps"]["crawl"]
    assert crawl["status"] == "ERROR"
    assert SECRET_KEY not in json.dumps(report)
    assert "key=***" in crawl["error"]
    assert report["steps"]["dedup"]["status"] == "OK", "the dedup step still ran"
    assert report["ok"] is False


def test_one_failing_source_does_not_stop_the_other(pilot, rec):
    second = run(_crawler_source(pilot["tenant"], "loigiaihay"))
    rec.fail_for = {second}
    report = _harvest(pilot, apply=True, steps=["crawl"])
    crawl = report["steps"]["crawl"]
    assert crawl["status"] == "PARTIAL"
    by_source = {s["source_id"]: s for s in crawl["sources"]}
    assert by_source[str(pilot["source"])]["seeds_queued"] == 2
    assert "error" in by_source[str(second)]
    assert rec.names().count("start_site_crawl") == 2 and rec.names()[-1] == "process_crawl_queue_once"
    assert report["ok"] is False


def test_drive_step_needs_a_folder_and_a_connection(pilot, rec):
    assert _harvest(pilot, apply=True, steps=["drive"], drive_folder=None)["steps"]["drive"]["reason"].startswith(
        "DRIVE_FOLDER_NOT_CONFIGURED"
    )
    no_connection = _harvest(pilot, apply=True, steps=["drive"], drive_folder="folder123")
    assert no_connection["steps"]["drive"] == {"status": "SKIPPED", "reason": "NO_CONNECTED_DRIVE_CONNECTION"}
    assert rec.calls == []


def test_drive_step_dry_run_then_apply(pilot, rec):
    connection = run(_drive_connection(pilot["tenant"]))
    dry = _harvest(pilot, steps=["drive"], drive_folder="folder123")
    assert dry["steps"]["drive"]["status"] == "DRY_RUN" and rec.calls == []
    applied = _harvest(pilot, apply=True, steps=["drive"], drive_folder="folder123", limit=5)
    drive = applied["steps"]["drive"]
    assert (drive["status"], drive["created_questions"], drive["exam_files"], drive["skipped_files"]) == ("OK", 7, 1, 1)
    assert (drive["duplicate_questions"], drive["unresolved_questions"]) == (1, 1)
    call = rec.calls[0][1]
    assert call["connection_id"] == connection and call["created_by"] == pilot["admin"] and call["max_files"] == 5


def test_unknown_tenant_is_reported(rec):
    report = run(cli.run_nightly_harvest(tenant_slug="no-such-school-" + uuid.uuid4().hex[:6]))
    assert report["ok"] is False and report["error"].startswith("NO_SUCH_TENANT")


def test_command_line_exit_codes_and_json_out(pilot, rec, tmp_path, capsys):
    out = tmp_path / "harvest.json"
    code = cli.main(["run-nightly-harvest", "--tenant", pilot["slug"], "--json-out", str(out)])
    printed = json.loads(capsys.readouterr().out)
    assert code == 0 and printed["mode"] == "dry-run"
    assert json.loads(out.read_text(encoding="utf-8")) == printed

    rec.crawl_error = RuntimeError("boom")
    assert cli.main(["run-nightly-harvest", "--tenant", pilot["slug"], "--apply", "--steps", "crawl"]) == 1
    capsys.readouterr()


@pytest.mark.parametrize(
    "argv",
    [
        ["--steps", "drive,publish"],
        ["--steps", ""],
        ["--limit", "0"],
        ["--apply", "--dry-run"],
        ["--tenant", "no-such-school-zzz"],
    ],
)
def test_bad_arguments_exit_2_and_write_nothing(argv, rec, capsys):
    assert cli.main(["run-nightly-harvest", *argv]) == 2
    assert rec.calls == []
    capsys.readouterr()


# --- pilot-preflight -----------------------------------------------------------------------------------------------


def _settings(monkeypatch, **fields):
    patched = get_settings().model_copy(update=fields)
    monkeypatch.setattr(cli, "get_settings", lambda: patched)


def _redis(monkeypatch, reason: str | None):
    async def check():
        return reason

    monkeypatch.setattr(cli, "_check_redis", check)


def test_preflight_ok(world, monkeypatch, capsys):  # noqa: F811
    tenant = world["a"]
    for _ in range(2):
        run(_member(tenant, "TEACHER"))
    run(_insert_question(tenant, f"PF-{uuid.uuid4().hex[:8]}", scope="TENANT_PRIVATE", publish=True))
    run(
        _insert_question(SYSTEM_PUBLIC_TENANT_ID, f"SYS-PF-{uuid.uuid4().hex[:8]}", scope="SYSTEM_PUBLIC", publish=True)
    )
    _settings(
        monkeypatch,
        gemini_api_key="",
        gemini_api_keys=f"{SECRET_KEY},{SECRET_KEY}-2",
        groq_api_key="gsk_SECRET",
        groq_api_keys="",
        openrouter_api_key="",
    )
    _redis(monkeypatch, None)
    slug = run(_slug(tenant))
    code = cli.main(["pilot-preflight", "--tenant", slug, "--min-teachers", "2"])
    shown = capsys.readouterr().out
    report = json.loads(shown)
    assert code == 0 and report["ok"] is True and report["warnings"] == []
    checks = report["checks"]
    assert checks["postgres"] == checks["redis"] == "ok"
    assert checks["ai_keys"] == {"gemini": 2, "groq": 1, "openrouter": 0}
    assert checks["pilot_teachers"] == 2 and checks["pilot_published_questions"] == 1
    assert checks["pilot_published_by_subject"] == {"no topic": 1}
    assert checks["system_public_questions"] >= 1
    assert SECRET_KEY not in shown and "gsk_SECRET" not in shown


def test_preflight_lists_every_problem_and_never_prints_a_key(world, monkeypatch, capsys, tmp_path):  # noqa: F811
    _settings(
        monkeypatch, gemini_api_key="", gemini_api_keys="", groq_api_key="", groq_api_keys="", openrouter_api_key=""
    )
    _redis(monkeypatch, "ConnectionError")
    out = tmp_path / "preflight.json"
    slug = run(_slug(world["b"]))  # a school with no teacher and no question
    code = cli.main(["pilot-preflight", "--tenant", slug, "--json-out", str(out)])
    shown = capsys.readouterr().out
    report = json.loads(shown)
    assert code == 1 and report["ok"] is False
    warnings = " | ".join(report["warnings"])
    for expected in ("no Gemini key", "fallback", "Redis is unreachable", "0 account(s)", "0 PUBLISHED"):
        assert expected in warnings, expected
    assert json.loads(out.read_text(encoding="utf-8")) == report
    assert get_settings().redis_url not in shown


def test_preflight_unknown_tenant_and_keys_in_settings_stay_out_of_output(monkeypatch, capsys):
    _settings(monkeypatch, gemini_api_keys=SECRET_KEY, openrouter_api_key="sk-or-SECRET")
    _redis(monkeypatch, None)
    code = cli.main(["pilot-preflight", "--tenant", "no-such-school-" + uuid.uuid4().hex[:6]])
    shown = capsys.readouterr().out
    assert code == 1 and "does not exist" in shown
    assert SECRET_KEY not in shown and "sk-or-SECRET" not in shown


def test_create_admin_command_still_parses(monkeypatch):
    seen = {}

    async def fake(**kwargs):
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(cli, "create_admin", fake)
    assert cli.main(["create-admin", "--tenant", "s", "--email", "a@b.vn", "--password", "x"]) == 0
    assert seen["tenant_slug"] == "s" and seen["email"] == "a@b.vn"
