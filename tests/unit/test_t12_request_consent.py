"""Only temporary synthetic accounts, disposable fixture signatures and simulated console I/O."""

import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import Layout, make_plan
from poc.model_gateway.x02_signatures import verify_document
from poc.security import workspace_accounts
from poc.security.workspace_accounts import NOTICE_VERSION, Accounts
from scripts import t12_request_consent as ui

from . import test_t12_custody, test_t12_execution_review

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows-only attended review")
installed = test_t12_execution_review.installed
window = test_t12_execution_review.window


@pytest.fixture
def case(request, tmp_path, monkeypatch, window):
    root = tmp_path / "workspace"
    root.mkdir()
    db = root / "accounts.sqlite3"
    accounts = Accounts(db)
    password = secrets.token_urlsafe(24)
    accounts.create_admin("superadmin", secrets.token_urlsafe(24))
    fresh = accounts.register("alice", password, True, NOTICE_VERSION)
    owner = fresh["user"]["id"]
    accounts.logout(fresh["token"])
    monkeypatch.setattr(test_t12_custody, "OWNER", owner)
    fixture = request.getfixturevalue("installed")
    h, pins, record, _ = fixture
    registry = test_t12_execution_review.build(fixture, window)
    proof = installation_payload(h.root, pins, record, registry, current_origin=lambda: h.origin)
    service = Layout(h.root, h.root, h.root, h.root, False).service(registry)
    target = ProbeTarget.register_flash(
        service,
        revision=1,
        peer=registry["peer"],
        source=registry["source"],
        rates=window.rates,
        basis=USAGE_BASIS,
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: registry, target=lambda _: target))
    raw = _encode(plan)
    confirmation = "YES " + digest(raw)[:12]
    monkeypatch.setattr(ui, "_attached", lambda: True)
    monkeypatch.setattr(ui, "_windows_user", lambda: r"LAB\fixture")
    monkeypatch.setattr(
        ui.ws,
        "account_binding",
        lambda path, uid: h.origin if (path, uid) == (root, owner) else None,
    )
    monkeypatch.setattr(ui.getpass, "getpass", lambda _: password)
    monkeypatch.setattr("builtins.input", lambda _: confirmation)
    calls = []

    def device(payload):
        calls.append(payload)
        return h.sign("requester", "request", _load(payload))

    args = {
        "windows_account": r"LAB\fixture",
        "username": "alice",
        "owner": owner,
        "pins": pins,
        "identity": h.r["keys"].copy(),
        "registry": registry,
        "installation": h.sign("system", "installed", proof),
        "window": window,
        "remaining_fen": lambda: 1,
        "sign_request": device,
    }

    def run(**patch):
        return ui.request_consent(root, plan, **{**args, **patch})

    yield SimpleNamespace(
        run=run,
        calls=calls,
        raw=raw,
        registry=registry,
        window=window,
        password=password,
        owner=owner,
        plan=plan,
        h=h,
        args=args,
        record=record,
        pins=pins,
        confirmation=confirmation,
        device=device,
    )
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM workspace_session").fetchone()[0] == 0
    assert set(root.iterdir()) == {db}
    assert h.reads == 1


def test_review_and_verify_only_this_request(case, capsys):
    result = case.run()
    assert case.calls == [case.raw]
    verified = verify_document(result, case.registry["keys"]["requester"], "request")
    assert _encode(verified) == case.raw
    out, err = capsys.readouterr()
    assert not err
    for field in (
        "alice",
        "A02",
        "deepseek-flash",
        "api.deepseek.com",
        "合成",
        "恢复",
        "不重试",
        digest(case.raw),
        "0.00614400",
        "0.01",
        "2048",
        "256",
        "30",
        case.registry["valid_until"],
        case.window.rates.version,
    ):
        assert field in out
    for field in (
        case.password,
        case.owner,
        case.plan["generation_binding"],
        case.registry["keys"]["requester"],
        "LAB",
        "signature",
        "payload",
    ):
        assert field not in out


def test_independent_inputs_required_before_prompt(case, monkeypatch, capsys):
    monkeypatch.setattr(ui.getpass, "getpass", lambda _: pytest.fail("unexpected login"))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected confirmation"))
    for patch in (
        {"owner": "f" * 32},
        {"username": "superadmin"},
        {"windows_account": r"LAB\other"},
        {"identity": case.pins["keys"]},
        {"identity": {}},
        {"sign_request": None},
        {"remaining_fen": lambda: 0},
        {"installation": bytes.fromhex(case.record["installed"])},
        {"registry": {**case.registry, "peer": "2.2.2.2"}},
        {"window": replace(case.window, deadline=case.window.starts - timedelta(seconds=1))},
        {"pins": {**case.pins, "keys": case.registry["keys"]}},
    ):
        with pytest.raises(CallRejected):
            case.run(**patch)
    monkeypatch.setattr(ui, "_attached", lambda: False)
    with pytest.raises(CallRejected):
        case.run()
    assert not case.calls and not any(capsys.readouterr())


def test_wrong_login_confirmation_and_changes_before_device(case, monkeypatch):
    for wrong in ("YES", "NO", "YES 000000000000"):
        monkeypatch.setattr("builtins.input", lambda _, answer=wrong: answer)
        with pytest.raises(CallRejected):
            case.run()
    monkeypatch.setattr("builtins.input", lambda _: case.confirmation)
    with monkeypatch.context() as change:
        change.setattr(ui.getpass, "getpass", lambda _: secrets.token_urlsafe(24))
        with pytest.raises(CallRejected):
            case.run()
    for target, field, value in (
        (case.plan, "calls", 2),
        (case.h.origin, "revision", 19),
        (case.args["identity"], "system", case.pins["keys"]["system"]),
    ):
        with monkeypatch.context() as change:

            def altered(_, target=target, field=field, value=value):
                change.setitem(target, field, value)
                return case.confirmation

            change.setattr("builtins.input", altered)
            with pytest.raises(CallRejected):
                case.run()
    assert not case.calls


def test_expired_login_and_lost_budget_before_device(case, monkeypatch):
    now = workspace_accounts._now()

    def expire(_):
        monkeypatch.setattr(workspace_accounts, "_now", lambda: now + 86400)
        return case.confirmation

    balance = iter([1, 1, 0])
    with pytest.raises(CallRejected):
        case.run(remaining_fen=lambda: next(balance))
    assert next(balance, None) is None
    monkeypatch.setattr("builtins.input", expire)
    with pytest.raises(CallRejected):
        case.run()
    assert not case.calls


def test_no_wrong_envelopes_or_stale_return(case, capsys):
    for payload in (
        b"{}",
        case.args["installation"],
        case.h.sign("system", "request", case.plan),
        case.h.sign("requester", "stop", case.plan),
        case.h.sign("requester", "request", {**case.plan, "calls": 2}),
    ):
        with pytest.raises(CallRejected):
            case.run(sign_request=lambda _, raw=payload: raw)

    def stale(raw):
        case.h.origin["revision"] += 1
        return case.device(raw)

    def unplugged(_):
        raise RuntimeError("private-device-error")

    with pytest.raises(CallRejected) as exc:
        case.run(sign_request=unplugged)
    assert "private-device-error" not in str(exc.value) + "".join(capsys.readouterr())
    with pytest.raises(CallRejected):
        case.run(sign_request=stale)
    assert case.calls == [case.raw]
