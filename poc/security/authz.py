"""Server-side authentication and default-deny authorization primitives.

This module deliberately does not implement credential storage or HTTP parsing.
A trusted host injects an authenticator backed by its protected identity source;
request-supplied actor/role claims are never accepted here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Role(StrEnum):
    HUMAN_ADMIN = "human_admin"
    COMMANDER = "commander"
    SPECIALIST = "specialist"
    # No ambient rights. Only the isolated T12 host accepts a scoped readiness proof.
    T12_SYSTEM = "t12_system"


class Action(StrEnum):
    VIEW_AUTHORIZED_PROGRESS = "view_authorized_progress"
    CREATE_RESEARCH_PROJECT = "create_research_project"
    REQUEST_RESEARCH_PROJECT = "request_research_project"
    ASSIGN_RESEARCH_TASK = "assign_research_task"
    ADJUST_TASK_PRIORITY = "adjust_task_priority"
    REQUEST_TASK_PRIORITY = "request_task_priority"
    ALLOCATE_EXISTING_BUDGET = "allocate_existing_budget"
    REQUEST_BUDGET_ALLOCATION = "request_budget_allocation"
    REQUEST_PAID_PURCHASE = "request_paid_purchase"
    INCREASE_GLOBAL_BUDGET = "increase_global_budget"
    CHANGE_GLOBAL_MODE = "change_global_mode"
    REQUEST_APPROVAL = "request_approval"
    APPROVE_AUTHORIZATION = "approve_authorization"
    PROPOSE_CORE_CHANGE = "propose_core_change"
    PAUSE_ABNORMAL_TASK = "pause_abnormal_task"
    EMERGENCY_STOP = "emergency_stop"
    RECOVER_GLOBAL_RUN = "recover_global_run"
    READ_RAW_BLIND_DATA = "read_raw_blind_data"
    EXECUTE_REAL_ORDER = "execute_real_order"
    DELETE_RAW_AUDIT_EVIDENCE = "delete_raw_audit_evidence"
    OVERRIDE_AUDIT_VETO = "override_audit_veto"


@dataclass(frozen=True, slots=True)
class Principal:
    """Identity minted by the trusted credential authenticator."""

    subject_id: str
    role: Role
    credential_id: str


class CredentialAuthenticator(Protocol):
    def __call__(self, credential: str) -> Principal | None:
        """Return a server-mapped active principal, or None to deny."""


class AuthenticationDenied(PermissionError):
    """Credential is missing, unknown, revoked, or invalid."""


class AuthorizationDenied(PermissionError):
    """Authenticated principal is not allowed to perform the requested action."""


# Explicit permissions taken from docs/modules/safety.md section 9.1.
# Anything absent stays denied; prohibited actions are never added to a role.
_ALLOWED: dict[Role, frozenset[Action]] = {
    Role.HUMAN_ADMIN: frozenset(
        {
            Action.VIEW_AUTHORIZED_PROGRESS,
            Action.REQUEST_APPROVAL,
            Action.CREATE_RESEARCH_PROJECT,
            Action.ASSIGN_RESEARCH_TASK,
            Action.ADJUST_TASK_PRIORITY,
            Action.ALLOCATE_EXISTING_BUDGET,
            Action.REQUEST_PAID_PURCHASE,
            Action.INCREASE_GLOBAL_BUDGET,
            Action.CHANGE_GLOBAL_MODE,
            Action.APPROVE_AUTHORIZATION,
            Action.PROPOSE_CORE_CHANGE,
            Action.PAUSE_ABNORMAL_TASK,
            Action.EMERGENCY_STOP,
            Action.RECOVER_GLOBAL_RUN,
        }
    ),
    Role.COMMANDER: frozenset(
        {
            Action.VIEW_AUTHORIZED_PROGRESS,
            Action.REQUEST_APPROVAL,
            Action.CREATE_RESEARCH_PROJECT,
            Action.ASSIGN_RESEARCH_TASK,
            Action.ADJUST_TASK_PRIORITY,
            Action.ALLOCATE_EXISTING_BUDGET,
            Action.REQUEST_PAID_PURCHASE,
            Action.PROPOSE_CORE_CHANGE,
            Action.PAUSE_ABNORMAL_TASK,
            Action.EMERGENCY_STOP,
        }
    ),
    Role.SPECIALIST: frozenset(
        {
            Action.VIEW_AUTHORIZED_PROGRESS,
            Action.REQUEST_APPROVAL,
            Action.REQUEST_RESEARCH_PROJECT,
            Action.REQUEST_TASK_PRIORITY,
            Action.REQUEST_BUDGET_ALLOCATION,
            Action.REQUEST_PAID_PURCHASE,
            Action.PROPOSE_CORE_CHANGE,
        }
    ),
}


class ServerAuthorizer:
    """Authenticate opaque credentials then evaluate an explicit role policy."""

    def __init__(self, authenticate_credential: CredentialAuthenticator) -> None:
        self._authenticate_credential = authenticate_credential

    def authenticate(self, credential: str | None) -> Principal:
        if not credential:
            raise AuthenticationDenied("authentication required")
        principal = self._authenticate_credential(credential)
        if principal is None:
            raise AuthenticationDenied("authentication required")
        if not principal.subject_id or not principal.credential_id:
            raise AuthenticationDenied("authentication required")
        return principal

    @staticmethod
    def _authorize_authenticated(principal: Principal, action: Action) -> None:
        if action not in _ALLOWED.get(principal.role, frozenset()):
            raise AuthorizationDenied("operation not authorized")

    def require(self, credential: str | None, action: Action) -> Principal:
        """Authenticate then authorize; caller claims are intentionally unsupported."""
        principal = self.authenticate(credential)
        self._authorize_authenticated(principal, action)
        return principal
