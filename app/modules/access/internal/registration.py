"""F05 self-registration: a learner creates their own account in one school and gets the JWT of that membership.

The school comes from an invite code (`classes.public.resolve_class_invite`), or from a tenant slug when that school
opened registration (`tenants.settings_json.open_registration = true`). Nothing else may choose a tenant: without
one of the two there is no account.

The account itself belongs to F04: `privacy.public.enroll_member` creates the user (e-mail only as a blind index and
inside the crypto-shredded PII), stores the bcrypt hash, gives it the LEARNER membership, and refuses an e-mail that
already has an account (`AccountExistsError`), so nobody can attach a password or a school to someone else's e-mail.
A learner under 16 is created PENDING_PARENTAL_CONSENT with no PII stored and gets no token until a consent is
recorded. Joining the class of the invite is the next call, `POST /api/v1/classes/join-by-code`, with that token.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.modules.classes.public import resolve_class_invite
from app.modules.privacy.public import blind_index_pepper, enroll_member, key_service
from app.platform.passwords import hash_password, normalize_email, password_problem
from app.platform.tenancy import DbRole, set_role, tenant_transaction

LEARNER_ROLES = ("LEARNER",)
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


class RegistrationError(ValueError):
    """The registration cannot go ahead; `code` says why (INVALID_EMAIL, WEAK_PASSWORD, TENANT_REQUIRED, ...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RegisteredLearner:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_slug: str
    membership_id: uuid.UUID
    roles: tuple[str, ...]
    entitlement_tier: str
    account_status: str  # ACTIVE, or PENDING_PARENTAL_CONSENT for a learner under 16
    invite_class_id: uuid.UUID | None


async def _open_tenant(slug: str) -> tuple[uuid.UUID, str] | None:
    """The ACTIVE tenant of the slug when it lets anyone register (`tenants` is the registry: no RLS)."""
    async with SessionLocal() as session, session.begin():
        await set_role(session, DbRole.APP_RW)
        row = (
            await session.execute(
                text(
                    "SELECT id, slug FROM tenants WHERE slug = :s AND status = 'ACTIVE' "
                    "AND COALESCE((settings_json->>'open_registration')::boolean, false)"
                ),
                {"s": slug.strip().lower()},
            )
        ).one_or_none()
    return None if row is None else (row.id, row.slug)


async def register_learner(
    *,
    email: str,
    password: str,
    display_name: str | None,
    birth_year: int | None,
    invite_code: str | None,
    tenant_slug: str | None,
) -> RegisteredLearner:
    clean_email = normalize_email(email)
    if not _EMAIL.fullmatch(clean_email):
        raise RegistrationError("INVALID_EMAIL", "the e-mail address is not valid")
    if problem := password_problem(password):
        raise RegistrationError("WEAK_PASSWORD", problem)
    current_year = datetime.now(UTC).year
    if birth_year is not None and not current_year - 100 <= birth_year <= current_year - 5:
        raise RegistrationError("INVALID_BIRTH_YEAR", "birth_year is out of range")

    invite_class_id: uuid.UUID | None = None
    if invite_code:
        preview = await resolve_class_invite(invite_code)
        if preview is None:
            raise RegistrationError("INVITE_NOT_FOUND", "this invite link is not valid or the class is closed")
        tenant_id, slug, invite_class_id = preview.tenant_id, preview.tenant_slug, preview.class_id
    elif tenant_slug:
        found = await _open_tenant(tenant_slug)
        if found is None:
            raise RegistrationError("REGISTRATION_CLOSED", "this school does not accept self-registration")
        tenant_id, slug = found
    else:
        raise RegistrationError("TENANT_REQUIRED", "an invite code (or an open school) is required to register")

    password_hash = await asyncio.to_thread(hash_password, password)  # bcrypt is slow: off the event loop
    settings = get_settings()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        result = await enroll_member(
            session,
            tenant_id=tenant_id,
            email=clean_email,
            pepper=blind_index_pepper(settings.secret_key, settings.blind_index_pepper),
            keys=key_service(),
            today=datetime.now(UTC).date(),
            birth_year=birth_year,
            display_name=(display_name or "").strip() or None,
            roles=LEARNER_ROLES,
            password_hash=password_hash,
            require_new_user=True,
        )
    membership = result.membership
    return RegisteredLearner(
        user_id=membership.user_id,
        tenant_id=tenant_id,
        tenant_slug=slug,
        membership_id=membership.id,
        roles=tuple(membership.roles),
        entitlement_tier=membership.entitlement_tier,
        account_status=result.user_status,
        invite_class_id=invite_class_id,
    )
