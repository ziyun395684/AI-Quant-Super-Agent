"""Local station roles, owner reauthentication, denied and replayed enrollment."""

import copy
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from scripts import t12_enroll as ui
from scripts import t12_enroll_agent as agent


def test_service_pins_identity_and_refuses_unrelated_request():
    key = Ed25519PrivateKey.generate()
    owner = "a" * 32
    r = e.plan(
        owner, "b" * 64, "https://api.deepseek.com", 30.0, 256, "c" * 64, e.pub(key), "d" * 64
    )
    anchor = agent.binding(owner, r["custody"]["origin"])
    agent.check_plan(r, key, anchor)
    for k, v in [
        ("account_id", "b" * 32),
        ("custody", dict(r["custody"], origin="f" * 64)),
        ("keys", dict(r["keys"], system="e" * 64)),
        ("source", "TEST_TRANSPORT"),
    ]:
        with pytest.raises(CallRejected):
            agent.check_plan({**copy.deepcopy(r), k: v}, key, anchor)


def test_no_overwrite(tmp_path):
    f = tmp_path / "identity"
    agent.publish(f, b"one")
    with pytest.raises(FileExistsError):
        agent.publish(f, b"two")
    assert f.read_bytes() == b"one"


def test_only_appropriate_volumes():
    vols = {"account": "cfg", "registry": "reg", "authority": "sign"}
    opts = ui.options

    def mounts(action):
        result = opts(action, vols)
        assert "--network=none" in result and "--log-driver=none" in result
        assert "--read-only" in result and "--cap-drop=ALL" in result
        return [v for v in result if v.startswith("type=volume")]

    assert len(mounts("init")) == 1 and "src=sign," in mounts("init")[0]
    assert len(mounts("receive")) == 1 and "src=cfg," in mounts("receive")[0]
    assert all("src=cfg," not in x for x in mounts("sign"))
    assert all(x.endswith(",readonly") for x in mounts("verify"))
    assert all("src=sign," not in x for x in mounts("verify"))
    assert all(x.endswith(",readonly") for x in mounts("observe"))
    with pytest.raises(CallRejected):
        opts("execute", vols)


def test_unattended_not_allowed(monkeypatch):
    monkeypatch.setattr(ui.sys, "stdin", None)
    with pytest.raises(CallRejected):
        ui.consent(Path("unused"), "a" * 32, "a" * 64)


def test_unaccepted_prompt_cannot_access_password(monkeypatch):
    monkeypatch.setattr(ui, "attached", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(ui.getpass, "getpass", lambda _: pytest.fail("no reauthentication"))
    with pytest.raises(CallRejected):
        ui.consent(Path("unused"), "a" * 32, "a" * 64)
