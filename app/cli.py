"""Management commands (run as the database owner, the role the migrations use).

    python -m app.cli create-admin --tenant my-school --email admin@example.com --name "Admin"
    python -m app.cli create-admin --tenant my-school --tenant-name "My School" --email admin@example.com

`create-admin` makes a TENANT_ADMIN of a school: the account goes through the F04 privacy module
(`privacy.public.enroll_member`: e-mail only as a blind index and inside the crypto-shredded PII, bcrypt hash), so it
signs in with `POST /api/v1/auth/login` like any other member. The school must exist, or `--tenant-name` creates it.
An e-mail that already has an account gets the membership and keeps its password.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import UTC, datetime

from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.modules.privacy.public import (
    MembershipConflictError,
    TenantConflictError,
    blind_index_pepper,
    create_tenant,
    enroll_member,
    key_service,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.passwords import hash_password, normalize_email, password_problem
from app.platform.tenancy import tenant_transaction


class _NeedsPassword(Exception):
    """Rolls the enrolment back: a new account without a password."""


ADMIN_ROLES = ("TENANT_ADMIN",)
ADMIN_TIER = "SCHOOL_ENTERPRISE"


async def create_admin(
    *, tenant_slug: str, email: str, name: str, password: str | None, tenant_name: str | None = None
) -> int:
    """Enrol `email` as TENANT_ADMIN of the school `tenant_slug`; returns a process exit code."""
    clean_email = normalize_email(email)
    if "@" not in clean_email:
        print(f"Error: {email!r} is not an e-mail address.", file=sys.stderr)
        return 1
    if password is not None and (problem := password_problem(password)):
        print(f"Error: {problem}", file=sys.stderr)
        return 1
    slug = tenant_slug.strip().lower()

    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        tenant_id = (await session.execute(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug})).scalar()
        if tenant_id is None:
            if not tenant_name:
                print(f"Error: no school {slug!r}; pass --tenant-name to create it.", file=sys.stderr)
                return 1
            try:
                tenant_id = (await create_tenant(session, slug=slug, name=tenant_name)).id
            except TenantConflictError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            print(f"School {slug!r} created.")

    settings = get_settings()
    try:
        async with tenant_transaction(tenant_id) as session:
            result = await enroll_member(
                session,
                tenant_id=tenant_id,
                email=clean_email,
                pepper=blind_index_pepper(settings.secret_key, settings.blind_index_pepper),
                keys=key_service(),
                today=datetime.now(UTC).date(),
                display_name=name,
                pseudonym_handle=name,
                roles=ADMIN_ROLES,
                entitlement_tier=ADMIN_TIER,
                password_hash=hash_password(password) if password is not None else None,
            )
            if result.user_created and password is None:  # nobody could sign in to it: undo the whole enrolment
                raise _NeedsPassword
    except _NeedsPassword:
        print("Error: a new account needs a password (--password, or run it in a terminal).", file=sys.stderr)
        return 1
    except MembershipConflictError:
        print(f"Error: {clean_email} is already a member of {slug!r}.", file=sys.stderr)
        return 1
    if result.user_created:
        print(f"Admin {clean_email} created in {slug!r} (TENANT_ADMIN).")
    else:
        print(f"{clean_email} already had an account: made TENANT_ADMIN of {slug!r}, password unchanged.")
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to a legacy code page that cannot print Vietnamese.
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p_admin = sub.add_parser("create-admin", help="Create a TENANT_ADMIN account in a school")
    p_admin.add_argument("--tenant", required=True, help="slug of the school")
    p_admin.add_argument("--tenant-name", help="create the school with this name when it does not exist")
    p_admin.add_argument("--email", required=True)
    p_admin.add_argument("--name", default="Admin")
    p_admin.add_argument("--password", help="prompted if omitted (an existing account keeps its own)")

    args = parser.parse_args(argv)
    password = args.password
    if password is None and sys.stdin.isatty():
        password = getpass.getpass("Password (empty: keep the account's own): ") or None

    async def run() -> int:
        try:
            return await create_admin(
                tenant_slug=args.tenant, email=args.email, name=args.name, password=password,
                tenant_name=args.tenant_name,
            )  # fmt: skip
        finally:
            await engine.dispose()

    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
