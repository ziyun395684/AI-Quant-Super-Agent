"""Independent one-shot service. No HTTP control surface, signing keys or retry loop."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_authority import Authority, worker_lock
from poc.model_gateway.x02_channel import open_channel
from poc.model_gateway.x02_host import USAGE_BASIS, ConfiguredProbe, read_final_usage
from poc.model_gateway.x02_meter import SignedMeter
from poc.model_gateway.x02_provider import DIAGNOSTICS
from poc.model_gateway.x02_registration import (
    USER_SCHEMA,
    Layout,
    instant,
    make_plan,
    recheck,
    request_for,
    require,
    snapshot,
)

COMMANDS = ("init", "submit", "approve", "execute", "status", "stop", "recover", "audit")


def account_usage(*, lab_root: Path | None = None) -> UsageEvent:
    """Trusted projection for a host-side worker. No model/secret/dispatch operations."""
    try:
        layout = Layout.locate(lab_root)
        layout.validate()
        with worker_lock(layout) as owns_lock:
            host = Authority(layout, owns_lock)
            try:
                host.load()
                require(host.plan["schema"] == USER_SCHEMA and host.record["phase"] == "CLAIMED")
                require(host.control.snapshot().status == "STOPPED")
                host.verify()
                req = request_for(host.plan, host.record["id"])
                target = snapshot(host.plan)
                with host.engine.connect() as conn:
                    conn.exec_driver_sql("BEGIN")
                    host.check_approval(conn, req)
                    timestamp, counts = read_final_usage(conn, req, target)
                return UsageEvent(
                    host.plan["run"],
                    host.registry["account_id"],
                    instant(timestamp).date().isoformat(),
                    target.source,
                    req.model,
                    req.role,
                    req.stage,
                    target.flash_rates,
                    *counts,
                )
            finally:
                host.engine.dispose()
    except Exception:  # noqa: BLE001 - the worker must never disclose raw host exceptions
        raise CallRejected("no verified account usage available") from None


def _run(host: Authority, command: str, *, diagnose=False) -> dict:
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
    account = host.plan["schema"] == USER_SCHEMA
    estimate_only = target.basis == USAGE_BASIS
    require(command != "audit" or not estimate_only)
    meter = (
        None
        if command == "recover" or estimate_only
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
        host.layout.service(host.registry),
        target,
        host.control,
        host.approvals,
        host.budget,
        policy=host.policy,
        channel=connect,
        meter=None if estimate_only else read_meter,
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
        if account:
            outcome["metering"] = host.plan["user_authorization"]["metering"]
        projection = {
            k: outcome[k]
            for k in (
                "state",
                "source",
                "outcome",
                "actual_minor",
                "metering",
                "estimated_micro_fen",
                "budget_minor",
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
        if (
            diagnose
            and account
            and estimate_only
            and command == "execute"
            and outcome["state"] == "UNKNOWN"
            and probe.diagnostic in DIAGNOSTICS
        ):
            projection["diagnostic"] = probe.diagnostic
        return projection
    finally:
        host.busy = False
        host.close_permit()


def _revoke(host, layout):
    # Revocation always commits first, independently of the dispatch lock.
    revoked = host.stop()
    if (
        host.plan["schema"] != USER_SCHEMA
        or host.record["phase"] not in ("PENDING", "READY")
        or revoked["control"] != "STOPPING"
    ):
        return revoked
    try:
        # Only a fresh, idle worker may acknowledge the exact fence it just observed.
        with worker_lock(layout) as owns_lock:
            idle = Authority(layout, owns_lock)
            try:
                idle.load()
                require(idle.previous == host.previous and idle.status() == revoked)
                idle.app.confirm_single_service_stopped(
                    idle._token("request"), fencing_token=revoked["fence"]
                )
                return idle.status()
            finally:
                idle.engine.dispose()
    except Exception:  # noqa: BLE001 - busy, changed or unverifiable is never confirmed
        return revoked


def _execute(command, lab_root, *, diagnose=False):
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
            if command == "stop":
                return _revoke(host, layout)
            if command in ("status", "submit", "approve"):
                return getattr(host, command)()
            if command == "recover" and host.record["phase"] == "ARMING":
                # A crash before READY never granted a dispatch permit.
                host.close_permit()
                return {"state": "INCOMPLETE_APPROVAL", "retry": False}
            return _run(host, command, diagnose=diagnose)
        finally:
            host.engine.dispose()


def execute(
    command: str,
    *,
    lab_root: Path | None = None,
    usage_sink: Callable[[UsageEvent], object] | None = None,
    diagnose: bool = False,
) -> dict:
    """Reject malformed or inaccessible local state without disclosing protected details."""
    try:
        result = _execute(command, lab_root, diagnose=diagnose)
    except Exception:  # noqa: BLE001 - external service boundary, suppress protected input
        raise CallRejected(
            "T12 host declined the operation; check status before recovery"
        ) from None
    # The host releases its permit and worker lock before invoking the local projection.
    # A failed write must never change a settled outcome or trigger another dispatch.
    if (
        command in {"execute", "recover"}
        and "metering" in result
        and result["state"] in {"SETTLED", "UNKNOWN"}
        and usage_sink is not None
    ):
        try:
            usage_sink(account_usage(lab_root=lab_root))
        except Exception:  # noqa: BLE001 - keep storage errors separate from dispatch outcomes
            result["usage_sync"] = "PENDING"
        else:
            result["usage_sync"] = "RECORDED"
    return result
