"""Windows synthetic operator and real local workspace checks, with no network or real login."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime

import pytest

from poc.dashboard import workspace_console as console
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.usage import UsageEvent
from scripts import t12_operator as op

from . import test_t12_readiness as ready

site = ready.site
prepared = ready.prepared
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows-only workspace")


@pytest.fixture
def attended(prepared, monkeypatch):
    host, args, access = prepared
    root, owner = args["root"], args["owner"]
    folder = root.parent / "t12-host2-execution-261225"
    folder.mkdir()
    for name in ("deployment", "requester"):
        (folder / (name + ".dpapi")).touch()
    public = {
        "anchor": {"requester": host.r["keys"]["requester"]},
        "system": host.r["keys"]["system"],
        "device": r"TEST\only",
    }
    monkeypatch.setattr(op, "_read_home", lambda: root)
    monkeypatch.setattr(op, "_owner", lambda root: (owner, host.r, {}))
    monkeypatch.setattr(op, "_deployment", lambda *a: (public, {}))
    monkeypatch.setattr(op, "_engine", lambda *a: None)
    monkeypatch.setattr(op, "_audit", lambda *a: None)
    monkeypatch.setattr(op.attended, "_operator", lambda path: path == root)
    monkeypatch.setattr(op.consent, "_attached", lambda: True)
    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.delenv("LAB_OFFLINE")
    monkeypatch.setattr(op, "_relay", lambda *_: pytest.fail("no dispatch"))
    monkeypatch.setattr(op, "_worker", lambda *_: pytest.fail("no worker"))
    return host, args, access


def test_profile_allows_only_attended_owner_before_login(attended, monkeypatch):
    _, args, _ = attended
    root, owner = args["root"], args["owner"]
    assert op.ws.account_binding(root, owner) is None

    def first_prompt(prompt):
        assert "回车" in prompt
        assert op.ws.account_binding(root, owner)["model"] == "deepseek-flash"
        assert not op.attended.can_inspect(root, "a" * 32)
        assert not op.attended.can_inspect(root.parent, owner)
        assert op.ws.workspace_binding(root) is None
        assert op.ws.workspace_precheck(root)["configuration"] == "BLOCKED"
        with pytest.raises(ValueError):
            console._root(root)
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(op.ws.account_binding, root, owner).result() is None
        with pytest.raises(CallRejected):
            ready.issue_readiness(**args, sign_readiness=lambda _: pytest.fail("unsigned"))
        monkeypatch.setattr(op.consent, "_attached", lambda: False)
        assert op.ws.account_binding(root, owner) is None
        return "cancel"

    seen = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: seen.append(prompt) or first_prompt(prompt)
    )
    with pytest.raises(CallRejected):
        op._run("run")
    assert len(seen) == 1
    assert op.ws.account_binding(root, owner) is None


def test_controlled_entry_reaches_hidden_password_and_cancels_without_consent(
    attended, monkeypatch, capsys
):
    host, args, access = attended
    root, owner, plan = args["root"], args["owner"], args["plan"]
    r, custody = host.r, host.r["custody"]
    pins = op.e.plan(
        owner,
        custody["origin"],
        r["base_url"],
        r["timeout_seconds"],
        custody["max_output_tokens"],
        "1" * 64,
        "2" * 64,
        custody["recipient"],
    )
    monkeypatch.setattr(op, "_owner", lambda root: (owner, pins, {}))
    monkeypatch.setattr(op.consent, "_windows_user", lambda: r"TEST\only")
    monkeypatch.setattr(op.handshake, "resolve", lambda: (r["peer"], 443))
    monkeypatch.setattr(op, "tariff", lambda now: args["window"])
    monkeypatch.setattr(op, "_load_plan", lambda *_: (plan, args["installation"], r))
    writes = []
    monkeypatch.setattr(op.ui, "private_write", lambda path, data: writes.append(path.name))
    monkeypatch.setattr("builtins.input", lambda prompt: "" if "回车" in prompt else pytest.fail())
    prompts = []

    def cancel(prompt):
        prompts.append(prompt)
        raise KeyboardInterrupt

    monkeypatch.setattr(op.consent.getpass, "getpass", cancel)
    with pytest.raises(CallRejected):
        op._run("run")
    assert len(prompts) == 1 and "superadmin" in prompts[0] and "不回显" in prompts[0]
    assert writes == ["draft.dpapi"] and op.ws.account_binding(root, owner) is None
    assert owner not in capsys.readouterr().out
    assert access.view({"id": owner, "username": "superadmin"})["heldFen"] == 0


def test_only_signed_run_can_reserve_and_record(attended, monkeypatch):
    host, args, access = attended
    root, owner, plan = args["root"], args["owner"], args["plan"]
    monkeypatch.setattr(op, "_confirm", lambda *a: args["request"])
    monkeypatch.setattr(op.ui, "private_write", lambda path, data: path.touch(exist_ok=False))

    def execute(root, owner, pins, receipt, folder, reg, vols):
        return op._attend(
            root, owner, pins, folder, reg, vols, plan, args["installation"], host.r, args["window"]
        )

    def prepare(*a):
        user = {"id": owner, "username": "superadmin"}
        ready.issue_readiness(**args, sign_readiness=lambda p: host.sign("system", "readiness", p))
        op._limit(root, owner, plan)
        assert access.view(user)["heldFen"] == 1
        event = UsageEvent(
            plan["run"],
            owner,
            datetime.now(UTC).date().isoformat(),
            host.r["source"],
            host.r["model"],
            "A02",
            plan["request"]["stage"],
            args["window"].rates,
            120,
            5,
            12,
            108,
        )
        attempt = {"root": root, "owner": owner, "run": plan["run"], "source": host.r["source"]}
        for field in ({"run": "bad"}, {"owner": "bad"}, {"source": "TEST_TRANSPORT"}):
            with pytest.raises(CallRejected):
                console._account_run_root(**{**attempt, **field})
        message = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}
        receipt = host.sign("system", "usage", message)
        assert op.receive_delivery(root, receipt, trusted_plan=plan)
        assert not op.receive_delivery(root, receipt, trusted_plan=plan)
        assert access.view(user)["heldFen"] == 0 and access.view(user)["usedFen"] == 1
        raise InterruptedError("stop before host approval")

    monkeypatch.setattr(op, "_execute", execute)
    monkeypatch.setattr(op, "_prepare", prepare)
    with pytest.raises(InterruptedError, match="stop before host approval"):
        op._run("run")
    assert op.ws.account_binding(root, owner) is None
    with pytest.raises(CallRejected):
        ready.issue_readiness(**args, sign_readiness=lambda _: pytest.fail("outside scope"))


@pytest.mark.parametrize(
    "fault", ["terminal", "profile", "offline", "operator", "registration", "origin"]
)
def test_no_prompt_for_unverified_start(attended, monkeypatch, fault):
    host, args, _ = attended
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("not an approved terminal"))
    if fault == "terminal":
        monkeypatch.setattr(op.consent, "_attached", lambda: False)
    if fault == "profile":
        monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    if fault == "offline":
        monkeypatch.setenv("LAB_OFFLINE", "1")
    if fault == "operator":
        monkeypatch.setattr(op.attended, "_operator", lambda path: False)
    if fault == "registration":
        monkeypatch.setattr(op, "_deployment", lambda *args: op.require(False))
    if fault == "origin":
        host.r["custody"]["origin"] = "1" * 64
    with pytest.raises(CallRejected):
        op._run("run")
    assert not op.attended.can_inspect(args["root"], args["owner"])


def test_modified_or_other_request_cannot_open_account_scope(attended, monkeypatch):
    host, args, _ = attended
    root, owner, plan = args["root"], args["owner"], args["plan"]
    key = host.r["keys"]["requester"]

    def unsigned(*unused):
        with (
            pytest.raises(CallRejected),
            op.attended.signed(root, owner, {**plan, "run": "f" * 32}, args["request"], key),
        ):
            pytest.fail("modified plan")
        with (
            pytest.raises(CallRejected),
            op.attended.signed(root, owner, plan, args["request"], host.r["keys"]["system"]),
        ):
            pytest.fail("wrong signer")
        with pytest.raises(CallRejected):
            console._account_run_root(root, owner, plan["run"], host.r["source"])

    monkeypatch.setattr(op, "_execute", unsigned)
    op._run("run")
    assert op.ws.account_binding(root, owner) is None
