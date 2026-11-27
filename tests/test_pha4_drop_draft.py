"""Pha 4 DROP migration DRAFT (`docs/architecture/pha4/pha4_drop_v1_legacy_tables.py`, not in the Alembic chain), run
on an isolated database built by `alembic upgrade head`:

* it refuses while a V1 table still holds rows and no pg_dump proof is given, and names the table;
* it drops exactly the 23 V1 tables and nothing else;
* its downgrade recreates the 23 tables (same columns as `app/legacy_schema.py`) with the grants `ulp_app_rw` had;
* the draft stays out of the chain: `alembic heads` is unchanged by it.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app import legacy_schema  # noqa: F401  (the 23 tables in Base.metadata)
from app.db import Base
from app.platform.rls import LEGACY_TABLES

ROOT = Path(__file__).resolve().parent.parent
DRAFT = ROOT / "docs" / "architecture" / "pha4" / "pha4_drop_v1_legacy_tables.py"
from tests._test_db import scratch_db  # noqa: E402

SCRATCH_DB = scratch_db("ulp_pha4_draft")  # suffixed in a private session (tests/_test_db.py)


def _load_draft() -> Any:
    spec = importlib.util.spec_from_file_location("pha4_draft", DRAFT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _url(database: str) -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql+asyncpg://exam:exam@127.0.0.1:5432/exam_test?ssl=disable")
    return make_url(raw).set(database=database).render_as_string(hide_password=False)


async def _admin(sql: str) -> None:
    engine = create_async_engine(_url("postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """This suite works in its own scratch database, not exam_test."""
    return


@pytest.fixture(scope="module")
def scratch() -> Any:
    asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
    asyncio.run(_admin(f'CREATE DATABASE "{SCRATCH_DB}"'))
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env={**os.environ, "DATABASE_URL": _url(SCRATCH_DB)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr[-3000:]
        yield _url(SCRATCH_DB)
    finally:
        asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))


def _apply(url: str, step: str, *, env: dict[str, str] | None = None) -> None:
    """Run the draft's upgrade() / downgrade() through Alembic's Operations, in one transaction."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    draft = _load_draft()

    def run(sync_conn: Any) -> None:
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(draft, step)()

    async def go() -> None:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(run)
        finally:
            await engine.dispose()

    saved = {k: os.environ.get(k) for k in (env or {})}
    os.environ.update(env or {})
    try:
        asyncio.run(go())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


async def _query(url: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            rows = result.all() if result.returns_rows else []
    finally:
        await engine.dispose()
    return rows


def _tables(url: str) -> set[str]:
    return {r[0] for r in asyncio.run(_query(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))}


def test_the_draft_is_not_in_the_alembic_chain_and_lists_the_23_tables():
    draft = _load_draft()
    assert set(draft.LEGACY_TABLES_IN_ORDER) == LEGACY_TABLES and len(draft.LEGACY_TABLES_IN_ORDER) == 23
    versions = (ROOT / "alembic" / "versions").glob("*.py")
    assert not any(f'revision = "{draft.revision}"' in p.read_text(encoding="utf-8") for p in versions)
    drops = [line for line in DRAFT.read_text(encoding="utf-8").splitlines() if 'op.execute("DROP TABLE' in line]
    assert len(drops) == 1 and "RESTRICT" in drops[0] and "CASCADE" not in drops[0]


def test_the_draft_refuses_rows_drops_exactly_the_23_tables_and_downgrades(scratch):
    url = scratch
    before = _tables(url)
    assert LEGACY_TABLES <= before

    asyncio.run(_query(url, "INSERT INTO ai_usage (day, provider) VALUES (current_date, 'gemini')"))
    with pytest.raises(RuntimeError, match="ai_usage=1"):
        _apply(url, "upgrade")
    with pytest.raises(RuntimeError, match="refused"):
        _apply(url, "upgrade", env={"ULP_PHA4_PG_DUMP_SHA256": "not-a-sha"})
    assert _tables(url) == before, "a refused run changes nothing"

    _apply(url, "upgrade", env={"ULP_PHA4_PG_DUMP_SHA256": "a" * 64})  # with a backup proof the rows may go
    after = _tables(url)
    assert before - after == LEGACY_TABLES, "exactly the 23 V1 tables are gone"
    assert after == before - LEGACY_TABLES, "no V11.3 table was touched"
    _apply(url, "upgrade")  # idempotent once gone

    _apply(url, "downgrade")
    assert _tables(url) == before
    for name in sorted(LEGACY_TABLES):
        live = {
            r[0]
            for r in asyncio.run(
                _query(url, "SELECT column_name FROM information_schema.columns WHERE table_name = :t", t=name)
            )
        }
        assert live == {c.name for c in Base.metadata.tables[name].columns}, name
    grants = asyncio.run(
        _query(
            url,
            "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
            "FROM information_schema.role_table_grants WHERE grantee = 'ulp_app_rw' AND table_name = ANY(:t) "
            "GROUP BY 1",
            t=sorted(LEGACY_TABLES),
        )
    )
    assert {g[0] for g in grants} == LEGACY_TABLES
    assert {g[1] for g in grants} == {"DELETE,INSERT,SELECT,UPDATE"}
    assert asyncio.run(_query(url, "SELECT count(*) FROM ai_usage"))[0][0] == 0, "recreated empty"
    with pytest.raises(RuntimeError, match="already exist"):
        _apply(url, "downgrade")
