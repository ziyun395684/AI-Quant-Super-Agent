"""Local acceptance harness: independent synthetic controller and fixed worker.

These are private test pipes, not authenticated application endpoints. The
worker receives neither pipe, authority database nor output directory. Only the
controller can create a synthetic publication record, in its guard transaction.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from multiprocessing.connection import Connection, wait
from pathlib import Path
from threading import Barrier
from time import sleep
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

from poc.security.control import SafetyControl, SafetyControlError
from poc.security.sandbox_artifacts import (
    ArtifactRejected,
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)
from poc.security.sandbox_fixture_staging import FixtureStaging

_SERVICE = "fixed-probe-worker"
_INPUT = b"fixed synthetic source\n"
_OUTPUT = b"fixed synthetic publication\n"
_TIMEOUT = 8


def _worker(ready: Connection) -> None:
    with ready:
        ready.send_bytes(b"ready")
    # Does not poll STOP, acknowledge, or handle a cooperative stop signal.
    sleep(30)


def _terminate(worker: mp.Process) -> int:
    if worker.is_alive():
        worker.kill()
    worker.join(3)
    status = worker.exitcode
    if status is None or worker.is_alive():
        raise RuntimeError("termination was not confirmed; cannot acknowledge STOP")
    return status


def _send(pipe: Connection, value: dict) -> None:
    pipe.send_bytes(json.dumps(value, separators=(",", ":")).encode("ascii"))


def _receive(pipe: Connection) -> dict:
    return json.loads(pipe.recv_bytes(1024))


def _authority(path: Path, operator: Connection, exporter: Connection) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)),
        connect_args={"timeout": 0.25},
    )

    @event.listens_for(engine, "begin")
    def begin_immediate(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    gate = SafetyControl(engine, services=(_SERVICE,), local_fixture=True)
    worker = None
    fixture = None
    try:
        gate.initialize()
        with engine.begin() as tx:
            tx.execute(
                text("""
                CREATE TABLE IF NOT EXISTS synthetic_publications (
                    run_id TEXT NOT NULL,
                    fence INTEGER NOT NULL,
                    payload BLOB NOT NULL,
                    digest TEXT NOT NULL,
                    PRIMARY KEY (run_id, fence)
                )
            """)
            )
            tx.execute(
                text("""
                CREATE TABLE fixture_order (
                    seq INTEGER PRIMARY KEY,
                    action TEXT NOT NULL
                )
            """)
            )
            tx.execute(
                text("""
                CREATE TRIGGER trace_fixture_stop AFTER INSERT ON safety_control_audit
                WHEN NEW.operation = 'STOP_REQUEST'
                BEGIN INSERT INTO fixture_order(action) VALUES ('STOP'); END
            """)
            )
            tx.execute(
                text("""
                CREATE TRIGGER trace_fixture_publish AFTER INSERT ON synthetic_publications
                BEGIN INSERT INTO fixture_order(action) VALUES ('PUBLISH'); END
            """)
            )
        initial = gate.snapshot()
        gate.acknowledge_stopped(service_id=_SERVICE, fencing_token=initial.fencing_token)
        _send(operator, {"status": "ready"})
        while True:
            for pipe in wait([operator, exporter]):
                try:
                    request = _receive(pipe)
                except EOFError:
                    return
                verb = request.get("verb")
                try:
                    if pipe is exporter:
                        if verb != "publish":
                            _send(pipe, {"status": "denied"})
                            continue
                        fence = request.get("fence")
                        # No precheck/cache and no external file side effect.
                        with engine.begin() as tx:
                            gate.assert_allowed(tx, fence)
                            if fixture is None or fixture.manifest.scope.fence != fence:
                                raise ArtifactRejected("no queued fixture for the current fence")
                            batch = fixture.collect_after_writer_exit()
                            artifact = batch.artifacts[0]
                            tx.execute(
                                text("""
                                INSERT INTO synthetic_publications (run_id, fence, payload, digest)
                                VALUES (:run_id, :fence, :payload, :digest)
                            """),
                                {
                                    "run_id": batch.scope.run_id,
                                    "fence": fence,
                                    "payload": artifact.data,
                                    "digest": artifact.sha256_hex,
                                },
                            )
                        _send(pipe, {"status": "committed"})
                    elif verb == "recover" and worker is None:
                        # Only bootstraps this private synthetic test database.
                        current = gate.recover(
                            actor="fixture-operator",
                            reason="private synthetic recovery",
                            human_confirmed=True,
                        )
                        manifest = SandboxArtifactManifest(
                            SandboxRunScope("fixture", uuid4().hex, current.fencing_token),
                            (InputSlot("input_sample", len(_INPUT), sha256(_INPUT).hexdigest()),),
                            (OutputSlot("output_result", len(_OUTPUT)),),
                        )
                        fixture = FixtureStaging.prepare(
                            path.parent, manifest, {"input_sample": _INPUT}
                        )
                        # Trusted case driver creates a completed synthetic
                        # output. The worker exercised by STOP owns no files.
                        with (fixture.outputs / "output_result").open("xb") as stream:
                            stream.write(_OUTPUT)
                        _send(pipe, {"status": current.status, "fence": current.fencing_token})
                    elif verb == "work" and worker is None and gate.snapshot().status == "RUNNING":
                        ctx = mp.get_context("spawn")
                        reader, child = ctx.Pipe(duplex=False)
                        worker = ctx.Process(target=_worker, args=(child,))
                        with reader, child:
                            worker.start()
                            child.close()
                            if not reader.poll(3) or reader.recv_bytes(8) != b"ready":
                                raise RuntimeError("fixed worker did not start")
                        _send(pipe, {"status": "working", "pid": worker.pid})
                    elif verb == "stop":
                        stopping = gate.stop(actor="fixture-operator", reason="external stop")
                        pid, exit_code = None, None
                        if worker is not None:
                            pid, exit_code = worker.pid, _terminate(worker)
                            worker.close()
                            worker = None
                        stopped = gate.acknowledge_stopped(
                            service_id=_SERVICE,
                            fencing_token=stopping.fencing_token,
                        )
                        _send(
                            pipe,
                            {
                                "status": stopped.status,
                                "fence": stopped.fencing_token,
                                "joined_pid": pid,
                                "worker_exit": exit_code,
                            },
                        )
                    elif verb == "quit":
                        _send(pipe, {"status": "exiting"})
                        return
                    else:
                        _send(pipe, {"status": "denied"})
                except (ArtifactRejected, SafetyControlError, SQLAlchemyError):
                    # Only positive commit acknowledgement is success. Do not
                    # return error strings or database data from this boundary.
                    _send(pipe, {"status": "denied"})
    finally:
        if worker is not None:
            _terminate(worker)
            worker.close()
        engine.dispose()
        operator.close()
        exporter.close()


def _request(pipe: Connection, verb: str, **data: int) -> dict:
    try:
        _send(pipe, {"verb": verb, **data})
        if pipe.poll(_TIMEOUT):
            return _receive(pipe)
    except (EOFError, OSError):
        pass
    # No cached RUN, direct DB write, or blind retry on an ambiguous result.
    pipe.close()
    return {"status": "unavailable"}


@pytest.fixture
def authority(tmp_path: Path) -> Iterator[tuple[mp.Process, Connection, Connection, Path]]:
    db = tmp_path / "control.sqlite3"
    ctx = mp.get_context("spawn")
    operator, server_operator = ctx.Pipe()
    exporter, server_exporter = ctx.Pipe()
    process = ctx.Process(target=_authority, args=(db, server_operator, server_exporter))
    with operator, server_operator, exporter, server_exporter:
        process.start()
        server_operator.close()
        server_exporter.close()
        try:
            assert operator.poll(_TIMEOUT) and _receive(operator) == {"status": "ready"}
            yield process, operator, exporter, db
        finally:
            if process.is_alive() and not operator.closed:
                _request(operator, "quit")
            process.join(2)
            _terminate(process)
            process.close()


def _fence(operator: Connection) -> int:
    recovered = _request(operator, "recover")
    assert recovered["status"] == "RUNNING"
    return recovered["fence"]


def _publications(db: Path) -> list[tuple[int, bytes, str]]:
    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=2)
    try:
        return conn.execute("SELECT fence, payload, digest FROM synthetic_publications").fetchall()
    finally:
        conn.close()


def _ordered_effects(db: Path) -> list[str]:
    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=2)
    try:
        return [row[0] for row in conn.execute("SELECT action FROM fixture_order ORDER BY seq")]
    finally:
        conn.close()


def test_independent_stop_joins_fixed_worker_before_ack_and_denies_stale_export(authority):
    controller, operator, exporter, db = authority
    first = _fence(operator)
    working = _request(operator, "work")
    assert working["status"] == "working" and working["pid"] != controller.pid
    assert _request(exporter, "stop") == {"status": "denied"}
    stopped = _request(operator, "stop")
    assert stopped["status"] == "STOPPED"
    assert stopped["joined_pid"] == working["pid"] and stopped["worker_exit"] not in (None, 0)
    assert _request(exporter, "publish", fence=first) == {"status": "denied"}
    assert _request(exporter, "publish", fence=stopped["fence"]) == {"status": "denied"}
    assert _publications(db) == []
    new = _fence(operator)
    assert new > stopped["fence"] > first
    assert _request(exporter, "publish", fence=first) == {"status": "denied"}
    assert _request(exporter, "publish", fence=new) == {"status": "committed"}
    assert _request(exporter, "publish", fence=new) == {"status": "denied"}
    assert _publications(db) == [(new, _OUTPUT, sha256(_OUTPUT).hexdigest())]


def test_controller_process_loss_prevents_publish_without_resetting_run(authority):
    controller, operator, exporter, db = authority
    fence = _fence(operator)
    # Kill only this probe's service, not the shared DB or Docker services.
    assert _terminate(controller) != 0
    assert _request(exporter, "publish", fence=fence) == {"status": "unavailable"}
    assert _publications(db) == []
    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=2)
    try:
        assert conn.execute("SELECT status FROM safety_control_state").fetchone() == ("RUNNING",)
    finally:
        conn.close()


def test_unavailable_transaction_keeps_publication_empty(authority):
    _, operator, exporter, db = authority
    fence = _fence(operator)
    conn = sqlite3.connect(db, timeout=2)
    try:
        conn.execute("BEGIN IMMEDIATE")
        assert _request(exporter, "publish", fence=fence) == {"status": "denied"}
        assert _publications(db) == []
    finally:
        conn.close()
    assert _request(exporter, "publish", fence=fence) == {"status": "committed"}


def test_concurrent_stop_and_publish_only_commit_if_publish_linearized_first(authority):
    _, operator, exporter, db = authority
    fence = _fence(operator)
    barrier = Barrier(2)

    def stop():
        barrier.wait(3)
        return _request(operator, "stop")

    def publish():
        barrier.wait(3)
        return _request(exporter, "publish", fence=fence)

    with ThreadPoolExecutor(max_workers=2) as pool:
        stopping = pool.submit(stop)
        publishing = pool.submit(publish)
        stopped = stopping.result(timeout=12)
        published = publishing.result(timeout=12)
    assert stopped["status"] == "STOPPED"
    assert published["status"] in ("committed", "denied")
    # SQLite and the controller independently serialize the two commands. The
    # accepted operation can only have preceded STOP's committed fence advance.
    expected = (
        [(fence, _OUTPUT, sha256(_OUTPUT).hexdigest())]
        if published["status"] == "committed"
        else []
    )
    assert _publications(db) == expected
    assert _request(exporter, "publish", fence=fence) == {"status": "denied"}
    assert _publications(db) == expected
    assert _ordered_effects(db) == (["PUBLISH", "STOP"] if expected else ["STOP"])


def test_invalid_staged_artifact_creates_no_publication_even_while_running(authority):
    _, operator, exporter, db = authority
    fence = _fence(operator)
    (result,) = db.parent.glob("fixture-*/outputs/output_result")
    result.write_bytes(_OUTPUT + b"unexpected excess")
    assert _request(exporter, "publish", fence=fence) == {"status": "denied"}
    assert _publications(db) == []
