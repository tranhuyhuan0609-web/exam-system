"""Which database this pytest session owns, so concurrent sessions never drop each other's schema.

The session fixture of `tests/conftest.py` runs `DROP SCHEMA public CASCADE` on the test database, and a few suites
drop and recreate fixed scratch databases. Two sessions against the same server (Claude + Gemini in parallel, or a
release-readiness run while a developer tests) used to destroy each other's state mid-run.

* An explicit ``TEST_DATABASE_URL`` is honoured as is: the caller already chose an isolated database (CI, worktrees).
* Otherwise the session takes a PostgreSQL advisory lock on ``exam_test``. The first session keeps the usual
  database; a session that finds the lock taken works in a private ``exam_test_p<pid>`` (dropped at the end) and
  suffixes every scratch database with ``_p<pid>`` (``ULP_TEST_DB_SUFFIX``).
* Each private database is itself guarded by a lock, so a later session drops the ones left by a crashed run.

The lock lives on one connection to the ``postgres`` maintenance database, held for the whole session on its own
event loop (the tests themselves call ``asyncio.run`` many times).
"""

from __future__ import annotations

import asyncio
import os

import asyncpg
from sqlalchemy.engine import make_url

DEFAULT_URL = "postgresql+asyncpg://exam:exam@127.0.0.1:5432/exam_test?ssl=disable"
SUFFIX_ENV = "ULP_TEST_DB_SUFFIX"
_LOCK_SQL = "SELECT pg_try_advisory_lock(hashtext('ulp-pytest:' || $1))"


def connect_ssl(url) -> bool | None:
    """``?ssl=disable`` of the URL for a raw asyncpg connection (asyncpg's default tries SSL first)."""
    return False if url.query.get("ssl") == "disable" else None


def scratch_db(base: str) -> str:
    """The name of a scratch database for this session (unchanged unless the session is private)."""
    return base + os.environ.get(SUFFIX_ENV, "")


class SessionDatabase:
    """Claim the test database for this session; ``url`` is what DATABASE_URL must be set to."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._conn: asyncpg.Connection | None = None
        self.private_name: str | None = None
        self.url = os.environ.get("TEST_DATABASE_URL", "")

    def claim(self) -> str:
        if self.url:  # chosen by the caller
            return self.url
        self.url = DEFAULT_URL
        try:
            self._loop = asyncio.new_event_loop()
            self._loop.run_until_complete(self._claim())
        except (OSError, asyncpg.PostgresError):
            self._close_loop()  # no server yet: conftest reports the real connection error
        return self.url

    async def _claim(self) -> None:
        url = make_url(self.url)
        self._conn = await asyncpg.connect(
            user=url.username, password=url.password, host=url.host, port=url.port or 5432, database="postgres",
            ssl=connect_ssl(url),
        )  # fmt: skip
        if await self._conn.fetchval(_LOCK_SQL, url.database):
            return  # the usual database is ours
        name = f"{url.database}_p{os.getpid()}"
        if not await self._conn.fetchval(_LOCK_SQL, name):
            raise RuntimeError(f"test database {name} is locked by another session")
        await self._drop_orphans(url.database)
        self.private_name = name
        self.url = url.set(database=name).render_as_string(hide_password=False)
        os.environ[SUFFIX_ENV] = f"_p{os.getpid()}"

    async def _drop_orphans(self, base: str) -> None:
        """Private databases (and their scratch databases) whose session is gone: their lock is free."""
        assert self._conn is not None
        rows = await self._conn.fetch(
            "SELECT datname FROM pg_database WHERE datname ~ ('^' || $1 || '_p[0-9]+$')", base
        )
        for (name,) in rows:
            if name.endswith(f"_p{os.getpid()}"):
                continue
            if await self._conn.fetchval(_LOCK_SQL, name):
                suffix = name.removeprefix(base)
                stale = await self._conn.fetch(
                    "SELECT datname FROM pg_database WHERE datname = $1 OR datname ~ ($2 || '$')", name, suffix
                )
                for (db,) in stale:
                    await self._conn.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
                await self._conn.fetchval("SELECT pg_advisory_unlock(hashtext('ulp-pytest:' || $1))", name)

    def release(self) -> None:
        if self._loop is None or self._conn is None:
            return
        try:
            if self.private_name:
                self._loop.run_until_complete(
                    self._conn.execute(f'DROP DATABASE IF EXISTS "{self.private_name}" WITH (FORCE)')
                )
            self._loop.run_until_complete(self._conn.close())  # closing the connection frees every lock
        finally:
            self._close_loop()

    def _close_loop(self) -> None:
        if self._loop is not None:
            self._loop.close()
            self._loop = None
