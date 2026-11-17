"""Public API for app.modules.classes (F01 Class Roster)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from app.modules.classes.internal.roster import (
    ClassMemberState,
    ClassMemberStatus,
    ClassRole,
    ClassroomPolicyError,
    filter_active_assignment_recipients,
    rejoin_class,
    soft_leave_class,
)

if TYPE_CHECKING:
    from app.modules.classes.internal.invites import (
        ClassInvitePreview,
        InviteNotFoundError,
        normalize_invite_code,
        resolve_class_invite,
    )
    from app.modules.classes.internal.service import (
        ClassConflictError,
        ClassMemberView,
        ClassNotFoundError,
        ClassSummaryView,
        ClassValidationError,
        ClassView,
        GroupView,
        add_class_member,
        can_manage_class,
        create_class,
        create_group,
        get_active_class_recipients,
        get_class,
        get_class_member,
        get_class_roster,
        is_class_participant,
        list_classes,
        list_groups,
        remove_class_member,
        to_class_member_state,
    )

_SERVICE_EXPORTS = frozenset(
    {
        "ClassConflictError",
        "ClassMemberView",
        "ClassNotFoundError",
        "ClassSummaryView",
        "ClassValidationError",
        "ClassView",
        "GroupView",
        "add_class_member",
        "can_manage_class",
        "create_class",
        "create_group",
        "get_active_class_recipients",
        "get_class",
        "get_class_member",
        "get_class_roster",
        "is_class_participant",
        "list_classes",
        "list_groups",
        "remove_class_member",
        "to_class_member_state",
    }
)


_INVITE_EXPORTS = frozenset(
    {"ClassInvitePreview", "InviteNotFoundError", "normalize_invite_code", "resolve_class_invite"}
)


def __getattr__(name: str) -> Any:
    """Lazily load DB service exports so pure-core callers avoid importing ORM models."""
    if name in _INVITE_EXPORTS:
        value = getattr(importlib.import_module("app.modules.classes.internal.invites"), name)
        globals()[name] = value
        return value
    if name in _SERVICE_EXPORTS:
        service_mod = importlib.import_module("app.modules.classes.internal.service")
        value = getattr(service_mod, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ClassConflictError",
    "ClassInvitePreview",
    "ClassMemberState",
    "ClassMemberStatus",
    "ClassMemberView",
    "ClassNotFoundError",
    "ClassRole",
    "ClassSummaryView",
    "ClassValidationError",
    "ClassView",
    "ClassroomPolicyError",
    "GroupView",
    "InviteNotFoundError",
    "add_class_member",
    "can_manage_class",
    "create_class",
    "create_group",
    "filter_active_assignment_recipients",
    "get_active_class_recipients",
    "get_class",
    "get_class_member",
    "get_class_roster",
    "is_class_participant",
    "list_classes",
    "list_groups",
    "normalize_invite_code",
    "rejoin_class",
    "remove_class_member",
    "resolve_class_invite",
    "soft_leave_class",
    "to_class_member_state",
]
