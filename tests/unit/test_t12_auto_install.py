"""Test only temporary local files, no Docker engine or external calls."""

import copy
import time
from uuid import uuid4

import pytest

from poc.dashboard.model_access import Access
from poc.dashboard.workspace_library import Library
from poc.model_gateway.call_gate import CallRejected
from scripts import t12_workspace_install as worker

from . import test_workspace_access as a

site = a.site


def test_install_ticket_scope_and_cancellation(site):
    c, _, owner, other, root = site
    state = a.status(c, owner)
    service = Access(root, Library(root / "library.sqlite3"))
    _, job = service.save(
        owner["user"],
        {"key": a.KEY, "monthFen": 200, "version": state["version"], "revision": state["revision"]},
    )
    with pytest.raises(CallRejected):
        worker.current(root, job)
    checked = []

    def run(root, job):
        assert worker.current(root, job)["model"] == "deepseek-flash"
        for k, v in [
            ("job", uuid4().hex),
            ("origin", "a" * 64),
            ("binding", "../x"),
            ("version", 900),
            ("owner", other["user"]["id"]),
            ("issued", int(time.time()) - 900),
            ("monthFen", 0),
        ]:
            with pytest.raises(CallRejected):
                worker.current(root, {**copy.deepcopy(job), k: v})
        a.save(c, owner, a.status(c, owner), limit=0)
        with pytest.raises(CallRejected):
            worker.current(root, job)
        checked.append(True)
        return True

    service.run = run
    service.work(job)
    assert checked == [True] and a.status(c, owner)["state"] == "PAUSED"


def test_installer_is_not_an_interactive_tool(monkeypatch):
    with pytest.raises(CallRejected):
        worker.unpack(b"{}")
    with pytest.raises(CallRejected):
        worker.unpack(b"")
    with pytest.raises(CallRejected):
        worker.unpack(b"A" * 65537)
    monkeypatch.setattr(worker.ui, "docker", lambda *_: pytest.fail("no Docker from malformed job"))
    with pytest.raises(CallRejected):
        worker.managed("../wrong", True)
