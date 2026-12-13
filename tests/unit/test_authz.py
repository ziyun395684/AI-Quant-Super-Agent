from __future__ import annotations

import pytest

from poc.security.authz import (
    Action,
    AuthenticationDenied,
    AuthorizationDenied,
    Principal,
    Role,
    ServerAuthorizer,
)


@pytest.fixture
def principals() -> dict[str, Principal]:
    return {
        "human-token": Principal("human-1", Role.HUMAN_ADMIN, "cred-1"),
        "commander-token": Principal("commander-1", Role.COMMANDER, "cred-2"),
        "specialist-token": Principal("agent-1", Role.SPECIALIST, "cred-3"),
    }


def make_authorizer(principals: dict[str, Principal]) -> ServerAuthorizer:
    return ServerAuthorizer(lambda token: principals.get(token))


def test_invalid_credential_cannot_self_assert_admin(principals: dict[str, Principal]) -> None:
    authz = make_authorizer(principals)
    with pytest.raises(AuthenticationDenied):
        authz.require("forged-token", Action.INCREASE_GLOBAL_BUDGET)
    with pytest.raises(TypeError):
        authz.require("forged-token", Action.INCREASE_GLOBAL_BUDGET, role=Role.HUMAN_ADMIN)  # type: ignore[call-arg]


def test_role_matrix_denies_commander_global_privileges(principals: dict[str, Principal]) -> None:
    authz = make_authorizer(principals)
    assert authz.require("commander-token", Action.EMERGENCY_STOP).subject_id == "commander-1"
    for action in (
        Action.INCREASE_GLOBAL_BUDGET,
        Action.CHANGE_GLOBAL_MODE,
        Action.APPROVE_AUTHORIZATION,
        Action.RECOVER_GLOBAL_RUN,
    ):
        with pytest.raises(AuthorizationDenied):
            authz.require("commander-token", action)


def test_specialist_cannot_recover_or_trigger_global_stop(principals: dict[str, Principal]) -> None:
    authz = make_authorizer(principals)
    for action in (Action.EMERGENCY_STOP, Action.RECOVER_GLOBAL_RUN):
        with pytest.raises(AuthorizationDenied):
            authz.require("specialist-token", action)
    assert (
        authz.require("specialist-token", Action.REQUEST_RESEARCH_PROJECT).role is Role.SPECIALIST
    )
    with pytest.raises(AuthorizationDenied):
        authz.require("specialist-token", Action.PAUSE_ABNORMAL_TASK)


def test_prohibited_operations_are_denied_to_every_role(principals: dict[str, Principal]) -> None:
    authz = make_authorizer(principals)
    for token in principals:
        for action in (
            Action.READ_RAW_BLIND_DATA,
            Action.EXECUTE_REAL_ORDER,
            Action.DELETE_RAW_AUDIT_EVIDENCE,
            Action.OVERRIDE_AUDIT_VETO,
        ):
            with pytest.raises(AuthorizationDenied):
                authz.require(token, action)


def test_missing_and_revoked_credentials_fail_closed(principals: dict[str, Principal]) -> None:
    authz = make_authorizer(principals)
    for credential in (None, "", "revoked-token"):
        with pytest.raises(AuthenticationDenied):
            authz.require(credential, Action.VIEW_AUTHORIZED_PROGRESS)
