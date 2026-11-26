"""Public API for app.modules.assignments (F02 Assignment Schedule Gate)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from app.modules.assignments.internal.schedule import (
    AssignmentSchedule,
    RevealPolicy,
    assert_can_start_assignment,
    can_reveal_assignment_answers,
)

if TYPE_CHECKING:
    from app.modules.assignments.internal.answer_guard import any_open_assignment
    from app.modules.assignments.internal.service import (
        AssignmentNotFoundError,
        AssignmentSummaryView,
        AssignmentValidationError,
        AssignmentView,
        RevealStatusResult,
        StartCheckResult,
        can_manage_assignment_target,
        can_view_assignment,
        check_can_start_assignment,
        create_assignment,
        get_assignment,
        get_assignment_reveal_status,
        list_assignments,
        update_assignment,
    )

_SERVICE_EXPORTS = frozenset(
    {
        "AssignmentNotFoundError",
        "AssignmentSummaryView",
        "AssignmentValidationError",
        "AssignmentView",
        "RevealStatusResult",
        "StartCheckResult",
        "can_manage_assignment_target",
        "can_view_assignment",
        "check_can_start_assignment",
        "create_assignment",
        "get_assignment",
        "get_assignment_reveal_status",
        "list_assignments",
        "update_assignment",
    }
)


# name -> internal module holding it (both touch the ORM models, so both load on first use only: PEP 562)
_LAZY_MODULES = {"any_open_assignment": "app.modules.assignments.internal.answer_guard"}


def __getattr__(name: str) -> Any:
    """Lazily load DB service exports so pure-core callers avoid importing ORM models."""
    if name in _LAZY_MODULES:
        value = getattr(importlib.import_module(_LAZY_MODULES[name]), name)
        globals()[name] = value
        return value
    if name in _SERVICE_EXPORTS:
        service_mod = importlib.import_module("app.modules.assignments.internal.service")
        value = getattr(service_mod, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AssignmentNotFoundError",
    "AssignmentSchedule",
    "AssignmentSummaryView",
    "AssignmentValidationError",
    "AssignmentView",
    "RevealPolicy",
    "RevealStatusResult",
    "StartCheckResult",
    "any_open_assignment",
    "assert_can_start_assignment",
    "can_manage_assignment_target",
    "can_reveal_assignment_answers",
    "can_view_assignment",
    "check_can_start_assignment",
    "create_assignment",
    "get_assignment",
    "get_assignment_reveal_status",
    "list_assignments",
    "update_assignment",
]
