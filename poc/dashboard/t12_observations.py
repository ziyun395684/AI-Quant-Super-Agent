"""Collect T12 Host.2 facts after STOP and before readiness or any reservation.

Only the independent runner may supply the pinned release records, workspace budget,
Docker inspect result and private output of inspect_authority. Not an HTTP input,
approval, signer or transport. Keep evidence in the protected run archive.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import inspect, select

from poc.budget.ledger import accounts, circuits, ledger, reservations
from poc.model_gateway.call_gate import CallRejected, calls, events
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_authority import Authority, _attest, _binding, worker_lock
from poc.model_gateway.x02_preparation import _validate_request, prepare_readiness
from poc.model_gateway.x02_protocol import INPUT_BYTES, digest
from poc.model_gateway.x02_registration import (
    USER_SCHEMA,
    Layout,
    instant,
    recheck,
    request_for,
    require,
    subject,
)
from poc.security.approval import approval_records
from poc.security.control import audit_chain
from poc.security.sandbox_fixture_staging import read_staged_file

_TARGETS = {
    "account": "/data",
    "ledger": "/var/lib/aqs-t12",
    "registry": "/etc/aqs-t12",
    "inbox": "/run/aqs-t12",
}
_CAUSE = "fail-closed initialization"


def _hash(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value) and int(value, 16))
    return value


def _fresh_ledger(host, conn):
    """Check a consistent snapshot of the pristine host, not a second budget authority."""
    plan = host.plan
    record, revoked = conn.exec_driver_sql("SELECT record, revoked FROM t12_host").one()
    require(record == host.previous and revoked is None and host.record["phase"] == "PENDING")
    pending = host.approvals.get_in_transaction(conn, host.record["id"])
    binding = _binding(plan)
    require(
        conn.execute(select(approval_records.c.approval_id)).scalar_one() == pending.approval_id
        and pending.approval_state == "PENDING"
        and pending.requester == subject(host.registry, "requester")
        and pending.binding_json == binding.canonical_json()
        and pending.binding_hash == binding.digest()
        and pending.execution_state == "NOT_STARTED"
        and pending.decision_actor is pending.decision_evidence is pending.decided_at is None
        and pending.execution_id is pending.execution_evidence is None
    )
    rows = conn.execute(select(accounts)).all()
    require(
        sorted(tuple(row) for row in rows)
        == sorted((*scope, 0, 0, 0, 0) for scope in request_for(plan).scopes)
    )
    for table in (reservations, ledger, circuits, calls, events):
        # CallGate creates its own tables only on the first attempt.
        if table in (calls, events) and not inspect(conn).has_table(table.name):
            continue
        require(conn.execute(select(table).limit(1)).first() is None)
    state = host.control.snapshot()
    require(
        state.status == "STOPPED"
        and state.fencing_token == 0
        and state.actor == "system"
        and state.reason == _CAUSE
        and state.updated_at.replace(tzinfo=UTC) == instant(host.record["stopped_at"])
        and host.control.verify_audit_chain()
        and host.control._stop_completion_time(conn, state) == instant(host.record["stopped_at"])
    )
    return _hash(
        conn.execute(
            select(audit_chain.c.entry_hash).order_by(audit_chain.c.sequence.desc()).limit(1)
        ).scalar_one()
    )


def inspect_authority(*, lab_root: Path | None = None) -> dict:
    """Host side. Run under exclusive lock after submit; never resolve the credential."""
    try:
        layout = Layout.locate(lab_root)
        layout.validate()
        with worker_lock(layout) as owns_lock:
            host = Authority(layout, owns_lock)
            try:
                host.load()
                require(host.plan["schema"] == USER_SCHEMA)
                recheck(layout, host.plan)
                _attest(host.record, "request", host.plan)
                request = read_staged_file(layout.inbox / "request.json", 65536)
                require(request == host.record["request_doc"].encode())
                proof = None
                if not layout.lab:
                    proof = digest(
                        read_staged_file(layout.registry.parent / "account-proof.json", 65536)
                    )
                with host.engine.connect() as conn:
                    conn.exec_driver_sql("BEGIN")
                    tail = _fresh_ledger(host, conn)
                    status = host.status()
                    require(status["phase"] == "PENDING" and owns_lock())
                    return {
                        "pending": {
                            "approval_id": host.record["id"],
                            "stopped_at": host.record["stopped_at"],
                            "plan_digest": digest(_encode(host.plan)),
                            "stop_fence": status["fence"],
                        },
                        "status": status,
                        "cause": _CAUSE,
                        "source": host.registry["source"],
                        "request_sha256": digest(request),
                        "installation_sha256": proof,
                        "binding_sha256": _binding(host.plan).digest(),
                        "chain_sha256": tail,
                        "scopes": dict(request_for(host.plan).scopes),
                        "observed_at": datetime.now(UTC).isoformat(),
                    }
            finally:
                host.engine.dispose()
    except Exception:  # noqa: BLE001 - no paths, statements or supplied material in diagnostics
        raise CallRejected("no fresh stopped authority") from None


def _release(kind, image, path, pin):
    require(isinstance(path, Path) and path.absolute() == path.resolve(strict=True))
    raw = read_staged_file(path, 4096)
    require(digest(raw) == _hash(pin))
    record = _load(raw)
    require(
        set(record) == {"schema", "kind", "image", "checked_at", "result", "evidence_sha256"}
        and record["schema"] == "AQS.T12.Release.1"
        and record["kind"] == kind
        and record["image"] == image
        and record["result"] == "PASS"
        and instant(record["checked_at"]) <= datetime.now(UTC)
    )
    return _hash(record["evidence_sha256"])


def audit_release(
    *,
    image: str,
    volumes: dict,
    independent: Path,
    independent_sha256: str,
    acceptance: Path,
    acceptance_sha256: str,
) -> dict:
    """Pins come from the trusted deployment, never from the two files under review."""
    try:
        require(image.startswith("sha256:") and _hash(image[7:]))
        require(
            set(volumes) == set(_TARGETS)
            and len(set(volumes.values())) == 4
            and all(re.fullmatch(r"aqs-t12-[a-zA-Z0-9_.-]+", name) for name in volumes.values())
        )
        review = _release("independent", image, independent, independent_sha256)
        acceptance_hash = _release("acceptance", image, acceptance, acceptance_sha256)
        require(review != acceptance_hash)
        return {
            "image": image,
            "volumes": dict(volumes),
            "independent": independent,
            "independent_sha256": independent_sha256,
            "acceptance": acceptance,
            "acceptance_sha256": acceptance_sha256,
        }
    except Exception:  # noqa: BLE001 - do not disclose protected file names
        raise CallRejected("release not independently verified") from None


def _runtime(runtime, audit):
    """Verify the exact pre-created, unstarted execute container, without logging inspect."""
    container = _hash(runtime["Id"])
    config, host, state = runtime["Config"], runtime["HostConfig"], runtime["State"]
    require(
        runtime["Image"] == audit["image"]
        and state["Status"] == "created"
        and state["Running"] is False
        and config["User"] == "10001:10001"
        and config["WorkingDir"] == "/opt/aqs"
        and config["Entrypoint"] == ["python", "-I", "-B", "scripts/t12_host.py"]
        and config["Cmd"] == ["execute"]
        and config["OpenStdin"] is True
        and config["Tty"] is False
    )
    env = config["Env"]
    require(
        len({s.split("=", 1)[0] for s in env}) == len(env)
        and "AQS_PROFILE=CONTROLLED_HOST" in env
        and "AQS_T12_RELAY=STDIO_V1" in env
        and all(
            v.split("=", 1)[0]
            in {
                "AQS_PROFILE",
                "AQS_T12_RELAY",
                "PATH",
                "LANG",
                "GPG_KEY",
                "PYTHON_VERSION",
                "PYTHON_SHA256",
                "PYTHONDONTWRITEBYTECODE",
                "PYTHONUNBUFFERED",
                "PIP_DISABLE_PIP_VERSION_CHECK",
            }
            for v in env
        )
    )
    require(
        host["NetworkMode"] == "none"
        and host["LogConfig"]["Type"] == "none"
        and host["RestartPolicy"]["Name"] == "no"
        and host["Privileged"] is False
        and host["ReadonlyRootfs"] is True
        and host["CapDrop"] == ["ALL"]
        and host["SecurityOpt"] in (["no-new-privileges"], ["no-new-privileges:true"])
        and host["Memory"] == host["MemorySwap"] == 256 * 1024**2
        and host["PidsLimit"] == 32
        and host["NanoCpus"] == 500000000
        and not any(
            host.get(k)
            for k in (
                "CapAdd",
                "Binds",
                "Devices",
                "DeviceRequests",
                "VolumesFrom",
                "PortBindings",
                "Tmpfs",
                "PidMode",
                "UTSMode",
            )
        )
        and host.get("IpcMode", "private") in ("private", "none")
    )
    mounts = host["Mounts"]
    actual = runtime["Mounts"]
    require(len(mounts) == len(actual) == len(_TARGETS))
    for role, path in _TARGETS.items():
        name = audit["volumes"][role]
        (m,) = [v for v in mounts if v["Target"] == path]
        (observed,) = [v for v in actual if v["Destination"] == path]
        require(
            m["Type"] == observed["Type"] == "volume"
            and m["Source"] == observed["Name"] == name
            and m["VolumeOptions"] == {"NoCopy": True}
            and m.get("ReadOnly", False) is (role != "ledger")
            and observed["Driver"] == "local"
            and observed["RW"] is (role == "ledger")
        )
    return {
        "container": container,
        "image": runtime["Image"],
        "mounts_sha256": digest(_encode(mounts)),
        "network": host["NetworkMode"],
        "command": config["Cmd"],
        "relay": "STDIO_V1",
    }


def _budget(budget, free_kib, registry):
    require(type(free_kib) is int and free_kib >= 2097152)
    monthly, window = budget["remaining_fen"], budget["window_remaining_fen"]
    require(type(monthly) is type(window) is int and min(monthly, window) >= registry["limit_fen"])
    output = registry.get("verification_tokens", registry["custody"]["max_output_tokens"])
    expected = {
        "remaining_fen": monthly,
        "window_remaining_fen": window,
        "available_fen": min(monthly, window),
        "single_limit_fen": registry["limit_fen"],
        "max_micro_fen": FlashRates(**registry["rates"]).micro_fen(0, INPUT_BYTES, output),
        "timeout_seconds": registry["timeout_seconds"],
        "output_limit": output,
    }
    require(_encode(expected) == _encode(budget))
    return {**expected, "free_kib": free_kib}


def _checked_facts(
    plan,
    pending,
    request_hash,
    installation_hash,
    chain,
    observed,
    runtime_fact,
    budget,
    free_kib,
    independent,
    acceptance,
):
    registry = plan["registry"]
    now = datetime.now(UTC)
    _validate_request(plan, registry, now)
    require(
        registry["source"] == "CONTROLLED_HOST"
        and set(registry["keys"]) == {"system", "requester"}
        and set(pending) == {"approval_id", "stop_fence", "stopped_at", "plan_digest"}
        and re.fullmatch("[0-9a-f]{32}", pending["approval_id"])
        and type(pending["stop_fence"]) is int
        and pending["stop_fence"] == 0
        and pending["plan_digest"] == digest(_encode(plan))
        and instant(registry["valid_from"])
        <= instant(pending["stopped_at"])
        <= instant(observed)
        <= now
        and _hash(independent) != _hash(acceptance)
    )
    status = {
        "run": plan["run"],
        "phase": "PENDING",
        "control": "STOPPED",
        "fence": 0,
        "approval_id": pending["approval_id"],
    }
    require(
        set(runtime_fact) == {"container", "image", "mounts_sha256", "network", "command", "relay"}
        and _hash(runtime_fact["container"])
        and _hash(runtime_fact["mounts_sha256"])
        and runtime_fact["image"].startswith("sha256:")
        and _hash(runtime_fact["image"][7:])
        and runtime_fact["network"] == "none"
        and runtime_fact["command"] == ["execute"]
        and runtime_fact["relay"] == "STDIO_V1"
    )
    authoritative = {
        "pending": pending,
        "status": status,
        "cause": _CAUSE,
        "source": registry["source"],
        "request_sha256": _hash(request_hash),
        "installation_sha256": _hash(installation_hash),
        "binding_sha256": _binding(plan).digest(),
        "chain_sha256": _hash(chain),
        "observed_at": observed,
        "scopes": dict(request_for(plan).scopes),
    }
    facts = {
        "root_cause": {"reason": _CAUSE, "chain_sha256": chain},
        "control_health": {"snapshot": status, "ledger_sha256": digest(_encode(authoritative))},
        "data_integrity": {
            "installation_sha256": installation_hash,
            "origin": registry["custody"]["origin"],
            "generation": plan["generation_binding"],
        },
        "budget_resources": {
            **_budget(budget, free_kib, registry),
            "scopes_sha256": digest(_encode(authoritative["scopes"])),
        },
        "checkpoint_code": {
            "image": runtime_fact["image"],
            "binding_sha256": authoritative["binding_sha256"],
        },
        "sim_account": {
            "data": plan["data"],
            "role": plan["request"]["role"],
            "purpose": plan["request"]["purpose"],
            "message": plan["request"]["message_digest"],
        },
        "authz_sandbox": {**runtime_fact, "request_sha256": request_hash},
        "independent_audit": {"independent": independent, "acceptance": acceptance},
    }
    return authoritative, facts


def _package(facts, pending, host_time, now, expiry):
    require(instant(host_time) <= instant(now) <= datetime.now(UTC) < instant(expiry))
    result = {}
    for name, value in facts.items():
        evidence = _encode(
            {
                "check": name,
                "pending": pending,
                "host_observed_at": host_time,
                "observed_at": now,
                "valid_until": expiry,
                "facts": value,
            }
        )
        result[name] = {
            "check": name,
            "approval_id": pending["approval_id"],
            "plan_digest": pending["plan_digest"],
            "observed_at": now,
            "evidence": evidence,
            "passed": True,
        }
    return result


def collect_observations(
    plan,
    pending,
    request,
    *,
    trusted_registry,
    installation,
    current_origin,
    authority,
    budget,
    free_kib,
    runtime,
    audit,
) -> dict:
    """Workspace side. Validate independent host evidence before an account reservation."""
    try:
        audit = audit_release(**audit)
        observed = authority["observed_at"]
        expected, facts = _checked_facts(
            plan,
            pending,
            digest(request),
            digest(installation),
            authority["chain_sha256"],
            observed,
            _runtime(runtime, audit),
            budget,
            free_kib,
            audit["independent_sha256"],
            audit["acceptance_sha256"],
        )
        require(_encode(expected) == _encode(authority))
        result = _package(
            facts, pending, observed, datetime.now(UTC).isoformat(), trusted_registry["valid_until"]
        )
        # No hold, signature or new authority is created by this verification.
        prepare_readiness(
            plan,
            pending,
            request,
            result,
            trusted_registry=trusted_registry,
            current_origin=current_origin,
            installation=installation,
        )
        return result
    except Exception:  # noqa: BLE001 - no account or infrastructure details on failure
        raise CallRejected("independent host observations unavailable") from None


def validate_observations(observations, plan, pending, *, request=None, installation=None) -> None:
    """Reconstruct all evidence records before signing. Only accept the protected collector's
    output. This consistency check cannot replace collection, release pinning or grant verification.
    """
    try:
        require(type(observations) is dict and len(observations) == 8)
        for item in observations.values():
            require(
                type(item) is dict
                and type(item["evidence"]) is bytes
                and 0 < len(item["evidence"]) <= 16384
            )
        records = {k: _load(v["evidence"]) for k, v in observations.items()}
        root = records["root_cause"]
        runtime = dict(records["authz_sandbox"]["facts"])
        user_hash = runtime.pop("request_sha256")
        proof_hash = records["data_integrity"]["facts"]["installation_sha256"]
        if request is not None:
            require(digest(request) == user_hash)
        if installation is not None:
            require(digest(installation) == proof_hash)
        budget = dict(records["budget_resources"]["facts"])
        free_kib = budget.pop("free_kib")
        budget.pop("scopes_sha256")
        audit = records["independent_audit"]["facts"]
        observed = root["host_observed_at"]
        _, facts = _checked_facts(
            plan,
            pending,
            user_hash,
            proof_hash,
            root["facts"]["chain_sha256"],
            observed,
            runtime,
            budget,
            free_kib,
            audit["independent"],
            audit["acceptance"],
        )
        expected = _package(
            facts, pending, observed, root["observed_at"], plan["registry"]["valid_until"]
        )
        require(set(observations) == set(expected))
        for name, entry in observations.items():
            require(entry["passed"] is True and entry == expected[name])
    except Exception:  # noqa: BLE001 - suppress untrusted serialized data
        raise CallRejected("observation evidence does not match the submitted grant") from None
