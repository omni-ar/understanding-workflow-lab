"""Every expected refusal has its own type, a stable code and an audit outcome."""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar


class EngflowError(Exception):
    code: ClassVar[str] = "error"
    outcome: ClassVar[str] = "refused"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        # The audit trail may record something more specific than the caller is told.
        self.audit_reason = self.code
        self.audit_outcome = self.outcome


class InvalidInputError(EngflowError):
    code = "invalid_input"


class AuthenticationError(EngflowError):
    code = "unauthenticated"
    outcome = "denied"


class AccessDeniedError(EngflowError):
    code = "access_denied"
    outcome = "denied"


class SelfApprovalError(AccessDeniedError):
    code = "self_approval_denied"


class NotFoundError(EngflowError):
    """Also raised for records the actor may not see, so existence is not disclosed."""

    code = "not_found"


class AmbiguousReferenceError(EngflowError):
    code = "ambiguous_reference"

    def __init__(self, message: str, candidates: Sequence[str]) -> None:
        super().__init__(message)
        self.candidates = tuple(candidates)


class InvalidTransitionError(EngflowError):
    code = "invalid_transition"


class DecisionConflictError(EngflowError):
    code = "decision_conflict"


class ApprovalRequiredError(EngflowError):
    code = "approval_required"


class StaleVersionError(EngflowError):
    code = "stale_version"


class StalePlanError(StaleVersionError):
    code = "stale_plan"


class NotReadyError(EngflowError):
    code = "not_ready"

    def __init__(self, message: str, failures: Sequence[str]) -> None:
        super().__init__(message)
        self.failures = tuple(failures)


class IdempotencyConflictError(EngflowError):
    code = "idempotency_conflict"


class DuplicateRequestError(EngflowError):
    code = "duplicate_request"


class BomCycleError(EngflowError):
    code = "bom_cycle"


class BomReferenceError(EngflowError):
    code = "bom_reference"


class LimitExceededError(EngflowError):
    code = "limit_exceeded"


class StoreError(EngflowError):
    code = "store_error"
    outcome = "failed"


def not_found(kind: str, identifier: str, *, hidden: bool = False) -> NotFoundError:
    """Build one identical message for 'missing' and 'exists but hidden from you'."""
    error = NotFoundError(f"{kind} {identifier!r} not found")
    if hidden:
        error.audit_reason = "hidden_from_actor"
        error.audit_outcome = "denied"
    return error
