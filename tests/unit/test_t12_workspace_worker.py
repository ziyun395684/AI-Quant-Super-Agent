"""Desktop boundary tests use synthetic credentials and never create a network endpoint."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from poc.dashboard import workspace_verification as tasks
from poc.dashboard.workspace_console import create_workspace
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from scripts import t12_attended_workspace as attended
from scripts import t12_operator as op
from scripts import t12_workspace_verify as bridge

from . import test_t12_workspace_verification as web
from . import test_workspace_access as access
from . import test_workspace_console as api

site = api.site
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows desktop")


@pytest.mark.parametrize("which", ["ok", "expired", "paused", "foreign", "over", "replayed"])
def test_local_worker_binding(site, which, monkeypatch):
    _, _, account, other, root = site
    owner = account["user"]["id"]
    seen = []

    def verifier(folder, ticket):
        job = tasks.claim(folder, ticket)
        r = {
            "account_id": owner,
            "model": "deepseek-flash",
            "verification_tokens": 8192,
            "keys": {"requester": "user-device"},
            "custody": {"origin": job["origin"]},
            "limit_fen": 4,
        }
        if which == "paused":
            access.save(client, account, state, limit=0)
        if which == "expired":
            monkeypatch.setattr(
                tasks, "time", SimpleNamespace(time=lambda: job["issued"] + tasks.TTL + 1)
            )
        if which == "foreign":
            r["account_id"] = other["user"]["id"]
        if which == "over":
            r["limit_fen"] = 8
        if which == "replayed":
            with pytest.raises(CallRejected):
                tasks.claim(folder, ticket)
        with monkeypatch.context() as m:
            m.setenv("AQS_PROFILE", "CONTROLLED_HOST")
            m.delenv("LAB_OFFLINE")
            m.setattr(attended, "_operator", lambda value: value == root)
            m.setattr(attended._current, "job", job, raising=False)
            with attended.registered(root, owner, "user-device"):
                if which in ("ok", "replayed"):
                    assert attended.workspace_consent(root, owner, {"registry": r})
                else:
                    with pytest.raises(CallRejected):
                        attended.workspace_consent(root, owner, {"registry": r})
        seen.append(which)
        return "UNKNOWN"

    with TestClient(
        create_workspace(root, installer=lambda *_: True, verifier=verifier),
        base_url=api.URL,
        client=("127.0.0.1", 12345),
        headers={"Origin": api.URL},
    ) as client:
        access.save(client, account, access.status(client, account), access.KEY, 100)
        state = access.status(client, account)
        assert (
            api.action(client, "POST", web.URL, account["token"], web.intent(state)).status_code
            == 202
        )
        assert seen == [which]


@pytest.mark.parametrize(
    "result,valid",
    [("UNKNOWN", True), ("VALID_ROLE", True), ("INVALID_ROLE", True), ("STOPPING", False)],
)
def test_workspace_packet_only_contains_one_time_reference(result, valid, tmp_path, monkeypatch):
    root = tmp_path / "AQS" / "workspaces-dev"
    root.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    ticket = "a" * 32

    def relay(args, **kw):
        assert args == [
            sys.executable,
            "-I",
            "-B",
            str(bridge.Path(op.__file__).resolve()),
            "workspace",
        ]
        assert "LAB_OFFLINE" not in kw["env"] and kw["env"]["AQS_PROFILE"] == op.relay.LIVE
        assert _load(bridge._dpapi_call(kw["input"], protect=False)) == {
            "action": bridge.ACTION,
            "ticket": ticket,
        }
        return SimpleNamespace(
            returncode=0 if result == "VALID_ROLE" else 3,
            stdout=_encode(
                {
                    "usage": "RECORDED",
                    "control": "STOPPED",
                    "retry": False,
                    "outcome": result,
                    "state": "UNKNOWN" if result == "UNKNOWN" else "SETTLED",
                }
            ),
        )

    monkeypatch.setattr(bridge.subprocess, "run", relay)
    if valid:
        assert bridge.launch(root, ticket) == result
    else:
        with pytest.raises(CallRejected):
            bridge.launch(root, ticket)
