"""Workspace authorizations keep the same independent plan and device checks."""

import pytest

from poc.model_gateway.call_gate import CallRejected
from scripts import t12_attended_workspace as attended
from scripts import t12_request_consent as consent

from . import test_t12_request_consent as previous

case, installed, window = previous.case, previous.installed, previous.window
pytestmark = previous.pytestmark


def test_no_reprompt_only_for_current_owner(case, monkeypatch):
    monkeypatch.setattr(consent.getpass, "getpass", lambda *_: pytest.fail("prompt"))
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("challenge"))
    monkeypatch.setattr(consent, "_attached", lambda: False)
    with pytest.raises(CallRejected):
        case.run()
    checks = []

    def check(root, owner, plan):
        assert owner == case.owner and consent._encode(plan) == case.raw
        checks.append(owner)
        return True

    monkeypatch.setattr(attended, "workspace_consent", check)
    assert case.run() and len(checks) >= 2 and case.calls == [case.raw]
    with pytest.raises(CallRejected):
        case.run(remaining_fen=lambda: 0)
    with pytest.raises(CallRejected):
        case.run(windows_account="wrong")
    assert case.calls == [case.raw]


def test_no_arbitrary_delegation(case):
    assert not attended.workspace_consent(None, case.owner, case.plan)
