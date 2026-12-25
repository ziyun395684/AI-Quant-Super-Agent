"""Signed, synthetic UNKNOWN reconciliation. No network, live credentials or host execution."""

import os
from dataclasses import asdict
from datetime import UTC, datetime

import pytest

from poc.dashboard.model_access import _review_remaining
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_registration import request_for
from scripts import t12_operator as op

from . import test_t12_readiness as ready

site = ready.site
prepared = ready.prepared
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows local accounting")


@pytest.fixture
def stopped(prepared, tmp_path, monkeypatch):
    h, args, access = prepared
    root, owner, draft = args["root"], args["owner"], args["plan"]
    ready.issue_readiness(**args, sign_readiness=lambda p: h.sign("system", "readiness", p))
    folder = tmp_path / "t12-host2-execution-261225"
    folder.mkdir()
    reg = {
        "owner": owner,
        "anchor": {"requester": h.r["keys"]["requester"]},
        "system": h.r["keys"]["system"],
    }
    outcome = {
        "state": "UNKNOWN",
        "outcome": "UNKNOWN",
        "source": "CONTROLLED_HOST",
        "metering": "PROVIDER_USAGE",
        "actual_minor": None,
        "intent": request_for(draft).intent_key,
    }
    control = {
        "phase": "CLAIMED",
        "control": "STOPPED",
        "run": draft["run"],
        "approval_id": args["pending"]["approval_id"],
        "fence": 2,
    }
    event = UsageEvent(
        draft["run"],
        owner,
        datetime.now(UTC).date().isoformat(),
        h.r["source"],
        h.r["model"],
        "A02",
        draft["request"]["stage"],
        args["window"].rates,
        None,
        None,
        None,
        None,
    )
    usage = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}
    saved = {"response": outcome, "submitted": {"plan": draft, "pending": args["pending"]}}
    for name in (
        "deployment",
        "requester",
        "draft",
        "consent",
        "submitted",
        "observations",
        "response",
    ):
        (folder / (name + ".dpapi")).touch()
    calls = []

    def host(action, vols):
        calls.append(action)
        return {"status": control, "receipt": usage}[action]

    def sign(action, vols, anchor, payload):
        assert action == "usage"
        calls.append(action)
        return h.sign("system", action, payload).hex()

    def save(path, data):
        assert path.name == "result.dpapi"
        path.touch(exist_ok=False)
        saved["result"] = data

    monkeypatch.setattr(op, "_host", host)
    monkeypatch.setattr(op, "_worker", sign)
    monkeypatch.setattr(op, "_read_home", lambda: root)
    monkeypatch.setattr(op, "_owner", lambda _: (owner, h.r, {}))
    monkeypatch.setattr(op, "_deployment", lambda *a, **kw: (reg, {}))
    monkeypatch.setattr(op, "_audit", lambda vols: None)
    monkeypatch.setattr(op, "_engine", lambda *_: None)
    monkeypatch.setattr(op, "_execute", lambda *_: pytest.fail("never execute"))
    monkeypatch.setattr(op, "_relay", lambda *_: pytest.fail("never dispatch"))
    monkeypatch.setattr(op.ui, "read_user", lambda path: saved[path.stem])
    monkeypatch.setattr(op.ui, "private_write", save)
    monkeypatch.setattr(op, "STAGE", "precheck")
    return args, access, folder, reg, control, usage["usage"], saved, calls


def test_verified_unknown_preserves_hold_and_does_not_retry(stopped):
    args, access, folder, reg, _, _, saved, calls = stopped
    user = {"id": args["owner"], "username": "superadmin"}
    assert access.view(user)["heldFen"] == 1
    output = op._archive(args["root"], folder, reg, {}, args["plan"], saved["response"])
    assert output["control"] == "STOPPED" and output["state"] == output["outcome"] == "UNKNOWN"
    assert output["retry"] is False and output["usage"] == "RECORDED"
    assert all(
        output[k] is None
        for k in ("actual_minor", "input_tokens", "output_tokens", "estimated_micro_fen")
    )
    assert output["reserved_fen"] == 1
    status = access.view(user)
    assert status["remainingFen"] is status["usedFen"] is None and status["heldFen"] == 1
    with access.library.transaction() as db, pytest.raises(CallRejected):
        _review_remaining(db, args["owner"], args["window"])
    assert calls == ["status", "receipt", "usage"]
    assert op._run("result") == output
    assert not set(output) & {"run", "owner", "intent", "approval_id", "account_id"}


def test_existing_unknown_can_only_record_original_receipt(stopped):
    calls = stopped[-1]
    result = op._run("reconcile-unknown")
    assert result == op._run("result")
    assert result["outcome"] == "UNKNOWN" and result["retry"] is False
    assert calls == ["status", "receipt", "usage"]
    with pytest.raises(CallRejected):
        op._run("reconcile-unknown")
    assert calls == ["status", "receipt", "usage"]


def test_interrupted_account_projection_is_idempotent(stopped, monkeypatch):
    _, access, *_, calls = stopped
    with monkeypatch.context() as context:

        def fail(*unused):
            raise OSError("unavailable marker")

        context.setattr(op.ui, "private_write", fail)
        with pytest.raises(OSError):
            op._run("reconcile-unknown")
    assert op._run("reconcile-unknown")["state"] == "UNKNOWN"
    with access.library.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0] == 1
    assert calls == ["status", "receipt", "usage"] * 2


@pytest.mark.parametrize(
    "fault",
    [
        "owner",
        "approval",
        "run",
        "control",
        "fence",
        "price",
        "tokens",
        "intent",
        "phase",
        "actual",
        "incomplete",
        "live",
        "signature",
        "hold",
        "source",
        "already_settled",
    ],
)
def test_unknown_requires_same_signed_stopped_attempt(stopped, monkeypatch, fault):
    _, access, folder, _, control, usage, saved, _ = stopped
    if fault == "owner":
        usage["owner"] = "0" * 32
    elif fault == "approval":
        control["approval_id"] = "0" * 32
    elif fault == "run":
        control["run"] = "0" * 32
    elif fault == "control":
        control["control"] = "RUNNING"
    elif fault == "fence":
        control["fence"] = 0
    elif fault == "price":
        usage["rates"]["miss"] += 1
    elif fault == "tokens":
        usage["input_tokens"] = 10
    elif fault == "intent":
        saved["response"]["intent"] = "0" * 64
    elif fault == "phase":
        control["phase"] = "READY"
    elif fault == "actual":
        saved["response"]["actual_minor"] = 0
    elif fault == "incomplete":
        (folder / "observations.dpapi").unlink()
    elif fault == "live":
        monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    elif fault == "signature":
        monkeypatch.setattr(op, "_worker", lambda *_: "00")
    elif fault == "hold":
        with access.library.transaction() as db:
            db.execute("UPDATE personal_model_holds SET fen=fen+1")
    elif fault == "source":
        saved["response"]["source"] = "TEST_TRANSPORT"
    else:
        saved["response"]["state"] = "SETTLED"
    with pytest.raises(CallRejected):
        op._run("reconcile-unknown")
    assert "result" not in saved
    with access.library.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0] == 0
