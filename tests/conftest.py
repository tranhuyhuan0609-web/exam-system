import asyncio
import os
import tempfile
from pathlib import Path

# Must be set before any app module is imported (settings and engine are created at import time).
os.environ["APP_ENV"] = "test"
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="exam-test-data-")
os.environ["GEMINI_API_KEY"] = ""  # tests never call the real AI
# ... whichever provider the developer's .env configures (a test that needs a model injects a fake transport)
for _key in ("GEMINI_API_KEYS", "GROQ_API_KEY", "GROQ_API_KEYS", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
    os.environ[_key] = ""
os.environ["STORAGE_BACKEND"] = "local"  # never touch a real S3 bucket from tests
ROOT = Path(__file__).resolve().parent.parent

from tests._test_db import SessionDatabase, connect_ssl  # noqa: E402

# This session's own database: exam_test, or a private exam_test_p<pid> while another session holds exam_test.
SESSION_DB = SessionDatabase()
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"] = SESSION_DB.claim()

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from alembic.config import Config as AlembicConfig  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import ScalarResult, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from alembic import command  # noqa: E402
from app import model_registry  # noqa: E402, F401
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


async def _ensure_database() -> None:
    url = make_url(os.environ["DATABASE_URL"])
    conn = await asyncpg.connect(
        user=url.username, password=url.password, host=url.host, port=url.port or 5432, database="postgres",
        ssl=connect_ssl(url),
    )  # fmt: skip
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", url.database):
            await conn.execute(f'CREATE DATABASE "{url.database}"')
    finally:
        await conn.close()


async def _drop_schema() -> None:
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))


def _migrate() -> None:
    """Build the schema the way production does: functions, roles, RLS and triggers live only in migrations."""
    command.upgrade(AlembicConfig(str(ROOT / "alembic.ini")), "head")


# Tables whose rows are seeded by migrations and must survive between tests.
SEEDED_TABLES = {
    "tenants",
    "fts_dictionary_versions",
    "permissions",
    "ai_providers",
    "parser_definitions",
    "assessment_frameworks",  # the THPTQG 2025+ standards (TASK-19)
    "framework_versions",
    "scoring_scheme_versions",
}


async def _truncate_all() -> None:
    """Empty every model table that exists: models of a later wave may be imported before their migration."""
    async with engine.begin() as conn:
        existing = set(
            (await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))).scalars()
        )
        tables = ", ".join(
            f'"{t.name}"' for t in Base.metadata.sorted_tables if t.name in existing and t.name not in SEEDED_TABLES
        )
        if tables:
            await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await conn.execute(text("DELETE FROM tenants WHERE id <> system_public_tenant_id()"))
        await conn.execute(text("UPDATE ai_providers SET circuit_state = 'CLOSED'"))  # seeded; state is per test


@pytest.fixture(scope="session", autouse=True)
def _database():
    asyncio.run(_ensure_database())
    asyncio.run(_drop_schema())
    _migrate()
    yield
    asyncio.run(engine.dispose())
    SESSION_DB.release()  # drops a private database; frees the lock on exam_test


@pytest.fixture(autouse=True)
def _no_clamd_in_tests(monkeypatch):
    """No clamd in the test run: the upload route scans with the dev-only DisabledScanner (each skip is logged).

    Patched on the route, not through CLAMAV_MODE, so Settings built for production in a test keep the default
    fail-closed "clamd". tests/test_virus_scan.py overrides it with a real-protocol fake clamd."""
    from app.modules.assets import router as assets_router
    from app.platform.virus_scan import DisabledScanner

    monkeypatch.setattr(assets_router, "get_virus_scanner", DisabledScanner)


@pytest.fixture(autouse=True)
def _clean_tables():
    asyncio.run(_truncate_all())


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    """Run an async callback with a fresh session from sync tests: db(lambda s: ...)."""

    def _run(fn):
        async def _wrapper():
            async with SessionLocal() as session:
                result = await fn(session)
                if isinstance(result, ScalarResult):
                    result = list(result.all())
                await session.commit()
                return result

        return asyncio.run(_wrapper())

    return _run
