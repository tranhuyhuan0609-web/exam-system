"""F01 invite links: the class an invite code names, and a learner joining it with their own token.

A learner opens `/lop-hoc/tham-gia/<invite_code>` before signing in, so the code is resolved with no tenant context,
through the SECURITY DEFINER function `f01_resolve_class_invite` (Chapter 4 section 2e). It answers only what a
confirmation page shows: the class name, its academic year and the school; never the roster or the teacher.

Joining runs in the learner's own tenant transaction (the JWT's tenant and membership, never the body's): a code of
another school is refused, and an INACTIVE member rejoins (`add_class_member`).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.modules.classes.internal.roster import ClassRole
from app.modules.classes.internal.service import ClassMemberView, add_class_member, get_class_member
from app.platform.tenancy import DbRole, set_role

# what create_class accepts (30 characters, no blank); anything else cannot name a class and is not looked up
_INVITE_CODE = re.compile(r"^[^\s/\\]{1,30}$")


class InviteNotFoundError(LookupError):
    """No ACTIVE class of an ACTIVE school has this invite code."""


class InviteOtherTenantError(PermissionError):
    """The code names a class of another school than the token's."""

    def __init__(self, tenant_slug: str) -> None:
        super().__init__("this invite link belongs to another school: sign in to that school first")
        self.tenant_slug = tenant_slug


@dataclass(frozen=True, slots=True)
class ClassInvitePreview:
    class_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    class_name: str
    academic_year: str | None


@dataclass(frozen=True, slots=True)
class ClassJoinResult:
    preview: ClassInvitePreview
    member: ClassMemberView
    already_member: bool


def normalize_invite_code(raw: str) -> str | None:
    code = raw.strip()
    return code if _INVITE_CODE.fullmatch(code) else None


async def resolve_class_invite(invite_code: str) -> ClassInvitePreview | None:
    """The class the code names, or None. Runs as `ulp_app_rw` with no tenant bound (the definer reads `classes`)."""
    code = normalize_invite_code(invite_code)
    if code is None:
        return None
    async with SessionLocal() as session, session.begin():
        await set_role(session, DbRole.APP_RW)
        row = (
            await session.execute(
                text(
                    "SELECT r_class_id, r_tenant_id, r_tenant_slug, r_tenant_name, r_class_name, r_academic_year "
                    "FROM f01_resolve_class_invite(CAST(:c AS varchar))"
                ),
                {"c": code},
            )
        ).one_or_none()
    if row is None:
        return None
    return ClassInvitePreview(
        class_id=row.r_class_id,
        tenant_id=row.r_tenant_id,
        tenant_slug=row.r_tenant_slug,
        tenant_name=row.r_tenant_name,
        class_name=row.r_class_name,
        academic_year=row.r_academic_year,
    )


async def join_class_by_invite(
    session: AsyncSession, *, tenant_id: uuid.UUID, membership_id: uuid.UUID, preview: ClassInvitePreview
) -> ClassJoinResult:
    """Put the caller's membership in the class as a STUDENT (in the caller's tenant transaction)."""
    if preview.tenant_id != tenant_id:
        raise InviteOtherTenantError(preview.tenant_slug)
    before = await get_class_member(
        session, tenant_id=tenant_id, class_id=preview.class_id, membership_id=membership_id
    )
    already = before is not None and before.status == "ACTIVE"
    member = await add_class_member(
        session,
        tenant_id=tenant_id,
        class_id=preview.class_id,
        membership_id=membership_id,
        role_in_class=ClassRole.STUDENT if before is None else before.role_in_class,
    )
    return ClassJoinResult(preview=preview, member=member, already_member=already)
