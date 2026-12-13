"""Fixed STOP probe regression with simulated Docker and real local SQLite."""

import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from poc.security import control
from poc.security.sandbox_artifacts import (
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)
from scripts import m02_sandbox_fixture_stop_probe as probe

_CONTAINER = "1" * 64


@pytest.mark.parametrize(
    "failure", ("timeout", "wrong-reply", "unexpected-wait", "oom", "wrong-inspect", None)
)
def test_probe_only_acknowledges_after_matching_healthy_exit(monkeypatch, tmp_path, failure):
    sentinel = tmp_path / "sentinel"
    sentinel.write_bytes(b"unmounted synthetic sibling\n")
    killed = False
    calls = []

    def collect(manifest):
        calls.append("collect")
        assert killed
        return manifest.verify_outputs(manifest.scope, {"output_result": probe._OUTPUT})

    def create_fixture(*, fence, hold):
        assert hold is True
        manifest = SandboxArtifactManifest(
            SandboxRunScope("fixed-fixture", "2" * 32, fence),
            (),
            (OutputSlot("output_result", len(probe._OUTPUT)),),
        )
        return (
            _CONTAINER,
            SimpleNamespace(collect_after_writer_exit=lambda: collect(manifest)),
            sentinel,
        )

    def inspect(container):
        assert container == _CONTAINER
        return {
            "Id": "3" * 64 if killed and failure == "wrong-inspect" else container,
            "State": {
                "Status": "exited" if killed else "running",
                "Running": not killed,
                "Paused": False,
                "Restarting": False,
                "OOMKilled": killed and failure == "oom",
                "Dead": False,
                "Error": "",
                "ExitCode": 137 if killed else 0,
                "Pid": 0 if killed else 42,
            },
        }

    def docker(command, *args, **kwargs):
        nonlocal killed
        if command == "start":
            assert args == (_CONTAINER,)
            return _CONTAINER
        if command == "logs":
            assert args == (_CONTAINER,)
            return "fixture output written"
        if command == "wait":
            assert args == (_CONTAINER,) and killed
            return "0" if failure == "unexpected-wait" else "137"
        assert command == "kill" and args == ("--signal=KILL", _CONTAINER)
        killed = True
        if failure == "timeout":
            raise subprocess.TimeoutExpired("docker kill", kwargs["timeout"])
        return "3" * 64 if failure == "wrong-reply" else _CONTAINER

    monkeypatch.setattr(probe, "_resource_gate", lambda: None)
    monkeypatch.setattr(probe, "mkdtemp", lambda **_: str(tmp_path))
    monkeypatch.setattr(probe, "_create_fixture", create_fixture)
    monkeypatch.setattr(probe, "_inspect", inspect)
    monkeypatch.setattr(probe, "_docker", docker)
    if failure:
        error = subprocess.TimeoutExpired if failure == "timeout" else RuntimeError
        with pytest.raises(error):
            probe._run()
        assert calls == []
    else:
        probe._run()
        assert calls == ["collect"]

    with sqlite3.connect(tmp_path / "control.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM publication").fetchone() == (0,)
        status, fence = db.execute(
            f"SELECT status, fencing_token FROM {control.control_state.name}"
        ).fetchone()
        receipts = db.execute(
            f"SELECT status FROM {control.service_stop_ack.name} WHERE fencing_token = ?",
            (fence if failure else fence - 1,),
        ).fetchall()
    assert status == ("STOPPING" if failure else "RUNNING")
    assert receipts == [("PENDING" if failure else "STOPPED",)]
