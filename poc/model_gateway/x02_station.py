"""Independent one-shot service. No HTTP control surface, signing keys or retry loop."""

from __future__ import annotations

import os
import time
from contextlib import nullcontext
from pathlib import Path

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_authority import Authority, worker_lock
from poc.model_gateway.x02_channel import open_channel
from poc.model_gateway.x02_host import ConfiguredProbe
from poc.model_gateway.x02_meter import SignedMeter
from poc.model_gateway.x02_registration import (
    Layout,
    make_plan,
    recheck,
    request_for,
    require,
    snapshot,
)

COMMANDS = ("init", "submit", "approve", "execute", "status", "stop", "recover", "audit")


def _run(host: Authority, command: str) -> dict:
    host.verify()
    saved = host.record
    target = snapshot(host.plan)
    req = request_for(host.plan, saved["id"])
    require(saved["phase"] == ("READY" if command == "execute" else "CLAIMED"))
    started = time.monotonic()

    def remaining():
        seconds = target.timeout - (time.monotonic() - started)
        require(seconds > 0)
        return seconds

    with host.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        host.check_approval(conn, req)
    meter = (
        None
        if command == "recover"
        else SignedMeter(
            host.layout.inbox / "meter",
            host.registry["keys"]["meter"],
            target.flash_rates,
            timeout=target.timeout,
        )
    )

    def read_meter(request):
        require(meter is not None)
        return meter(request, remaining=remaining())

    def connect(seconds):
        require(command == "execute")
        return open_channel(target, min(seconds, remaining()))

    probe = ConfiguredProbe(
        host.layout.service(),
        target,
        host.control,
        host.approvals,
        host.budget,
        policy=host.policy,
        channel=connect,
        meter=read_meter,
        stop=host.stop_on_unknown,
    )
    if command == "audit":
        # Never return a late statement as if it were a proven provider response.
        facts = meter.audit(req)
        recorded = probe.gate.recorded_result(req)
        require(recorded is not None)
        matched = False
        if recorded.state == "SETTLED":
            with host.engine.connect() as conn:
                proof = probe.gate.proof(conn, probe.gate._existing(conn, req))
                require(all(proof[field] == value for field, value in facts.items()))
                matched = True
        return {
            "state": recorded.state,
            "matched": matched,
            "statement_minor": facts["actual_minor"],
        }
    if command == "execute":
        recheck(host.layout, host.plan)
        require(host.control.snapshot().status == "RUNNING")
        host.transition("CLAIMED")
    host.busy = True
    try:
        outcome = probe.run(req, recover=command == "recover")
        return {
            k: outcome[k]
            for k in (
                "state",
                "source",
                "outcome",
                "actual_minor",
                "service_id",
                "input_tokens",
                "output_tokens",
                "cache_hit_tokens",
                "cache_miss_tokens",
                "price_version",
                "response_digest",
                "intent",
            )
            if k in outcome
        }
    finally:
        host.busy = False
        host.close_permit()


def _execute(command, lab_root):
    require(command in COMMANDS)
    layout = Layout.locate(lab_root)
    layout.validate()
    with nullcontext() if command in ("stop", "status") else worker_lock(layout) as owns_lock:
        if command == "init":
            plan = make_plan(layout)
            db = layout.state / "authority.sqlite3"
            os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        host = Authority(layout, owns_lock)
        try:
            if command == "init":
                return host.initialize(plan)
            host.load()
            if command in ("stop", "status", "submit", "approve"):
                return getattr(host, command)()
            if command == "recover" and host.record["phase"] == "ARMING":
                # A crash before READY never granted a dispatch permit.
                host.close_permit()
                return {"state": "INCOMPLETE_APPROVAL", "retry": False}
            return _run(host, command)
        finally:
            host.engine.dispose()


def execute(command: str, *, lab_root: Path | None = None) -> dict:
    """Reject malformed or inaccessible local state without disclosing protected details."""
    try:
        return _execute(command, lab_root)
    except Exception:  # noqa: BLE001 - external service boundary, suppress protected input
        raise CallRejected(
            "T12 host declined the operation; check status before recovery"
        ) from None
