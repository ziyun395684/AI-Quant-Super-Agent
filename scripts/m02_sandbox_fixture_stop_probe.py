"""Docker/authority joint proof for the fixed synthetic fixture (local only).

Run from the project root with no arguments. No protected operator surface or
untrusted execution entry point; persistent writes use a new test SQLite file.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic, sleep

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Engine

from poc.security.control import OperationBlocked, SafetyControl
from poc.security.sandbox_artifacts import VerifiedBatch
from scripts.m02_fixture_docker_state import (
    require_fixture_sigkill_exit,
    require_running_fixture,
)
from scripts.m02_sandbox_fixture_probe import (
    _OUTPUT,
    PreflightBlocked,
    _create_fixture,
    _docker,
    _inspect,
    _resource_gate,
)

_SERVICE = "fixed-docker-fixture"


def _publish(engine: Engine, gate: SafetyControl, batch: VerifiedBatch) -> None:
    (artifact,) = batch.artifacts
    with engine.begin() as conn:
        gate.assert_allowed(conn, batch.scope.fence)
        conn.execute(
            text("INSERT INTO publication VALUES (:run, :digest, :data)"),
            {"run": batch.scope.run_id, "digest": artifact.sha256_hex, "data": artifact.data},
        )


def _expect_denied(engine: Engine, gate: SafetyControl, batch: VerifiedBatch) -> None:
    try:
        _publish(engine, gate, batch)
    except OperationBlocked:
        with engine.begin() as conn:
            if conn.execute(text("SELECT COUNT(*) FROM publication")).scalar_one() != 0:
                raise RuntimeError("negative path had a durable export") from None
    else:
        raise RuntimeError("stopped fixture exported a result")


def _await_fixture(container: str) -> None:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        require_running_fixture(container, _inspect(container))
        logs = _docker("logs", container, timeout=3, include_stderr=True)
        if "fixture output written" in logs.splitlines():
            print(logs, flush=True)
            return
        sleep(0.15)
    raise RuntimeError("hold fixture did not acknowledge synthetic output completion")


def _run() -> None:
    _resource_gate()
    base = Path(__file__).resolve().parents[1] / "artifacts" / "m02-sandbox-fixture"
    base.mkdir(parents=True, exist_ok=True)
    database = Path(mkdtemp(prefix="stop-authority-", dir=base)) / "control.sqlite3"
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(database)))

    @event.listens_for(engine, "begin")
    def begin_immediate(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    gate = SafetyControl(engine, services=(_SERVICE,), local_fixture=True)
    container = None
    started = False
    try:
        gate.initialize()
        state = gate.snapshot()
        gate.acknowledge_stopped(service_id=_SERVICE, fencing_token=state.fencing_token)
        running = gate.recover(
            actor="fixture-operator", reason="new isolated synthetic case", human_confirmed=True
        )
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE publication (id TEXT PRIMARY KEY, digest TEXT, data BLOB)")
            )
        container, staging, sentinel = _create_fixture(fence=running.fencing_token, hold=True)
        _resource_gate()
        started = True
        _docker("start", container, timeout=8)
        _await_fixture(container)
        stopped_at = monotonic()
        stopping = gate.stop(actor="fixture-operator", reason="independent host shutdown")
        require_running_fixture(container, _inspect(container))
        if (
            stopping.status != "STOPPING"
            or stopping.fencing_token <= running.fencing_token
            or gate.pending_stop_services() != (_SERVICE,)
        ):
            raise RuntimeError("STOP must advance the fence and wait for the running container")
        print(
            f"STOPPING: fence={stopping.fencing_token}, running container unacknowledged",
            flush=True,
        )
        if _docker("kill", "--signal=KILL", container, timeout=5) != container:
            raise RuntimeError("Docker did not identify the fixed fixture in the kill reply")
        if _docker("wait", container, timeout=5) != "137":
            raise RuntimeError("Docker wait did not report the expected fixture exit")
        require_fixture_sigkill_exit(container, _inspect(container))
        started = False
        print(f"Verified exit=137 after {(monotonic() - stopped_at) * 1000:.0f} ms", flush=True)
        batch = staging.collect_after_writer_exit()
        if len(batch.artifacts) != 1 or batch.artifacts[0].data != _OUTPUT:
            raise RuntimeError("negative control was not a valid staged output")
        with sentinel.open("rb") as stream:
            if stream.read(64) != b"unmounted synthetic sibling\n":
                raise RuntimeError("unexpected mutation of the neighboring task")
        _expect_denied(engine, gate, batch)
        confirmed = gate.acknowledge_stopped(
            service_id=_SERVICE, fencing_token=stopping.fencing_token
        )
        if confirmed.status != "STOPPED" or not gate.verify_audit_chain():
            raise RuntimeError("STOP acknowledgement not durably recorded")
        _expect_denied(engine, gate, batch)
        resumed = gate.recover(
            actor="fixture-operator", reason="exercise stale fixture", human_confirmed=True
        )
        if resumed.fencing_token <= confirmed.fencing_token:
            raise RuntimeError("fixture recovery did not advance its fence")
        _expect_denied(engine, gate, batch)
        print("PASS: forced container stop, verified acknowledgement, and zero stale publications")
    finally:
        try:
            if started and container is not None:
                info = _inspect(container)
                if info.get("Id") != container:
                    raise RuntimeError("cleanup inspection was for a different container")
                if info["State"]["Running"] is True:
                    _docker("kill", "--signal=KILL", container, timeout=5)
        except (KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"Fixture cleanup could not be verified: {exc}", file=sys.stderr, flush=True)
        finally:
            engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("this fixture accepts no arguments")
    try:
        _run()
    except PreflightBlocked as exc:
        print(f"BLOCKED: {exc}", flush=True)
        raise SystemExit(2) from None
