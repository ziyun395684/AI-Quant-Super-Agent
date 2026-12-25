"""Isolated T12 observation checks. All identities, release records and mounts are fixtures."""

from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_authority import _binding
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import Layout
from poc.security.recovery import RecoveryCheck

from . import test_t12_readiness as readiness
from . import test_x02_user_policy as policy

host_lab = policy.host_lab
flash = policy.flash
user_station = policy.user_station
site = readiness.site
prepared = readiness.prepared
IMAGE = "sha256:" + "6" * 64
MOUNTS = {
    "account": "/data",
    "ledger": "/var/lib/aqs-t12",
    "registry": "/etc/aqs-t12",
    "inbox": "/run/aqs-t12",
}
VOLUMES = {k: "aqs-t12-fixture-" + k for k in MOUNTS}


def test_v33_t12_initial_latched_host_only(user_station):
    from poc.dashboard.t12_observations import inspect_authority
    from poc.model_gateway.x02_authority import worker_lock

    h = user_station
    h.submit()
    with worker_lock(Layout.locate(h.root)), pytest.raises(CallRejected):
        inspect_authority(lab_root=h.root)
    snapshot = inspect_authority(lab_root=h.root)
    assert snapshot["status"] == h.do("status")
    assert snapshot["pending"] == h.pending
    assert snapshot["request_sha256"] == digest((h.inbox / "request.json").read_bytes())
    assert snapshot["installation_sha256"] is None
    assert h.plan["registry"]["keys"]["system"] not in str(snapshot)
    h.stage("requester", "stop", {"run": h.plan["run"]})
    h.do("stop")
    with pytest.raises(CallRejected):
        inspect_authority(lab_root=h.root)
    assert not h.flash.requests


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE aqs_budget_accounts SET limit_cents=1",
        "UPDATE aqs_budget_accounts SET reserved_cents=1",
        "DELETE FROM aqs_budget_accounts",
        "UPDATE bound_approval_records SET binding_hash='bad'",
        "UPDATE bound_approval_records SET execution_state='RUNNING'",
        "UPDATE safety_control_audit_chain SET entry_hash='altered'",
        "DELETE FROM safety_service_stop_ack",
        "UPDATE t12_host SET revoked='STOP'",
    ],
)
def test_v33_t12_rejects_damaged_or_advanced_authority(user_station, statement):
    from poc.dashboard.t12_observations import inspect_authority

    user_station.submit()
    with closing(user_station.database()) as conn:
        conn.execute(statement)
        conn.commit()
    with pytest.raises(CallRejected):
        inspect_authority(lab_root=user_station.root)
    assert not user_station.flash.requests


def _runtime():
    return {
        "Id": "a" * 64,
        "Image": IMAGE,
        "State": {"Status": "created", "Running": False},
        "Config": {
            "User": "10001:10001",
            "Entrypoint": ["python", "-I", "-B", "scripts/t12_host.py"],
            "Cmd": ["execute"],
            "OpenStdin": True,
            "Tty": False,
            "WorkingDir": "/opt/aqs",
            "Env": [
                "AQS_T12_RELAY=STDIO_V1",
                "AQS_PROFILE=CONTROLLED_HOST",
                "PYTHONDONTWRITEBYTECODE=1",
            ],
        },
        "HostConfig": {
            "NetworkMode": "none",
            "CapDrop": ["ALL"],
            "CapAdd": None,
            "ReadonlyRootfs": True,
            "Privileged": False,
            "SecurityOpt": ["no-new-privileges"],
            "LogConfig": {"Type": "none"},
            "RestartPolicy": {"Name": "no"},
            "Memory": 256 * 1024**2,
            "MemorySwap": 256 * 1024**2,
            "NanoCpus": 500000000,
            "PidsLimit": 32,
            "Mounts": [
                {
                    "Type": "volume",
                    "Source": VOLUMES[k],
                    "Target": v,
                    "VolumeOptions": {"NoCopy": True},
                    "ReadOnly": k != "ledger",
                }
                for k, v in MOUNTS.items()
            ],
        },
        "Mounts": [
            {
                "Type": "volume",
                "Driver": "local",
                "Name": VOLUMES[k],
                "Destination": v,
                "RW": k == "ledger",
            }
            for k, v in MOUNTS.items()
        ],
    }


@pytest.fixture
def release(tmp_path):
    args = {"image": IMAGE, "volumes": VOLUMES}
    for kind in ("independent", "acceptance"):
        raw = _encode(
            {
                "schema": "AQS.T12.Release.1",
                "kind": kind,
                "image": IMAGE,
                "checked_at": datetime.now(UTC).isoformat(),
                "result": "PASS",
                "evidence_sha256": digest(kind.encode()),
            }
        )
        path = tmp_path / (kind + ".json")
        path.write_bytes(raw)
        args[kind] = path
        args[kind + "_sha256"] = digest(raw)
    return args


@pytest.mark.parametrize("change", ["altered", "image", "alias", "shared", "future", "fail"])
def test_v33_t12_release_requires_both_original_documents(release, change):
    from poc.dashboard.t12_observations import audit_release

    p = release["acceptance"]
    data = _load(p.read_bytes())
    if change == "altered":
        p.write_bytes(p.read_bytes() + b"\n")
    elif change == "image":
        release["image"] = "sha256:" + "5" * 64
    elif change == "alias":
        release["acceptance"] = release["independent"]
        release["acceptance_sha256"] = release["independent_sha256"]
    else:
        if change == "future":
            data["checked_at"] = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        elif change == "shared":
            data["evidence_sha256"] = digest(b"independent")
        elif change == "fail":
            data["result"] = "FAIL"
        p.write_bytes(_encode(data))
        release["acceptance_sha256"] = digest(p.read_bytes())
    with pytest.raises(CallRejected):
        audit_release(**release)


@pytest.fixture
def facts(prepared, release):
    from poc.dashboard.t12_observations import audit_release
    from scripts.t12_review import budget
    from scripts.t12_workspace_precheck import account_binding

    _, args, _ = prepared
    root, owner = args["root"], args["owner"]
    plan, pending = args["plan"], args["pending"]
    r = plan["registry"]
    return {
        **{
            name: args[name]
            for name in ("plan", "pending", "request", "trusted_registry", "installation")
        },
        "current_origin": lambda: account_binding(root, owner),
        "authority": {
            "pending": dict(pending),
            "status": {
                "run": plan["run"],
                "phase": "PENDING",
                "control": "STOPPED",
                "fence": 0,
                "approval_id": pending["approval_id"],
            },
            "request_sha256": digest(args["request"]),
            "installation_sha256": digest(args["installation"]),
            "binding_sha256": _binding(plan).digest(),
            "chain_sha256": digest(b"fixture-control-chain"),
            "observed_at": datetime.now(UTC).isoformat(),
            "scopes": dict(plan["request"]["scopes"]),
            "cause": "fail-closed initialization",
            "source": r["source"],
        },
        "budget": budget(root, owner, account_binding(root, owner), args["window"]),
        "free_kib": 2097152,
        "runtime": _runtime(),
        "audit": audit_release(**release),
    }


def test_v33_t12_checked_observations_bind_host_and_user(prepared, facts):
    from poc.dashboard.t12_observations import collect_observations
    from poc.dashboard.t12_readiness import issue_readiness

    h, args, access = prepared
    proofs = collect_observations(**facts)
    assert set(proofs) == {k.value for k in RecoveryCheck}
    assert len({v["evidence"] for v in proofs.values()}) == 8
    for name, v in proofs.items():
        material = _load(v["evidence"])
        assert material["check"] == name
        assert material["pending"] == args["pending"]
        assert material["valid_until"] == args["trusted_registry"]["valid_until"]
        assert args["owner"].encode() not in v["evidence"]
        assert h.r["keys"]["system"].encode() not in v["evidence"]
    signed = issue_readiness(
        **{**args, "observations": proofs},
        sign_readiness=lambda payload: h.sign("system", "readiness", payload),
    )
    assert _load(signed)["payload"]["checks"]["control_health"]["artifact_sha256"] == digest(
        proofs["control_health"]["evidence"]
    )
    assert access.view({"id": args["owner"], "username": "superadmin"})["heldFen"] == 1


@pytest.mark.parametrize(
    "failure",
    [
        "release",
        "stale",
        "future",
        "request",
        "approval",
        "phase",
        "stop",
        "budget",
        "window",
        "cost",
        "memory",
        "key",
        "network",
        "runtime",
        "account",
        "device",
        "cmd",
        "privileged",
        "env",
        "log",
        "swap",
        "mount",
        "digest",
        "cancel",
        "source",
        "record",
    ],
)
def test_v33_t12_untrusted_or_changed_inputs_remain_unfunded(facts, prepared, release, failure):
    from poc.dashboard.t12_observations import collect_observations

    authority = facts["authority"]
    runtime = facts["runtime"]
    host = runtime["HostConfig"]
    if failure == "release":
        release["acceptance"].write_bytes(b"withdrawn")
    elif failure in ("stale", "future"):
        authority["observed_at"] = (
            datetime.now(UTC) + timedelta(hours=-1 if failure == "stale" else 1)
        ).isoformat()
    elif failure == "request":
        facts["request"] = facts["installation"]
    elif failure == "approval":
        authority["pending"]["approval_id"] = "1" * 32
    elif failure == "phase":
        authority["status"]["phase"] = "ARMING"
    elif failure == "stop":
        authority["status"]["fence"] = False
    elif failure == "budget":
        facts["budget"]["remaining_fen"] = 0
    elif failure == "window":
        facts["budget"]["window_remaining_fen"] = 0
    elif failure == "cost":
        facts["budget"]["max_micro_fen"] -= 1
    elif failure == "memory":
        facts["free_kib"] -= 1
    elif failure == "key":
        facts["current_origin"] = lambda: None
    elif failure == "network":
        host["NetworkMode"] = "bridge"
    elif failure == "runtime":
        runtime["State"]["Status"] = "running"
    elif failure == "account":
        runtime["Mounts"][0]["Name"] = "other"
    elif failure == "device":
        host["Devices"] = [{}]
    elif failure == "cmd":
        runtime["Config"]["Cmd"] = ["status"]
    elif failure == "privileged":
        host["Privileged"] = True
    elif failure == "env":
        runtime["Config"]["Env"].append("LAB_OFFLINE=1")
    elif failure == "log":
        host["LogConfig"]["Type"] = "json-file"
    elif failure == "swap":
        host["MemorySwap"] = -1
    elif failure == "mount":
        runtime["Mounts"][0]["RW"] = True
    elif failure == "digest":
        authority["installation_sha256"] = "a" * 64
    elif failure == "cancel":
        runtime["State"]["Running"] = True
    elif failure == "source":
        authority["source"] = "TEST_TRANSPORT"
    elif failure == "record":
        facts["authority"] = {"passed": True}
    with pytest.raises(CallRejected):
        collect_observations(**facts)
    _, args, access = prepared
    assert access.view({"id": args["owner"], "username": "superadmin"})["heldFen"] == 0


@pytest.mark.parametrize(
    "failure",
    [
        "unstructured",
        "request",
        "installation",
        "hash",
        "time",
        "fence",
        "role",
        "fields",
        "image",
        "runtime",
        "origin",
        "float",
        "approval",
        "approval_view",
    ],
)
def test_v33_t12_signer_rechecks_canonical_provenance(facts, failure):
    from poc.dashboard.t12_observations import collect_observations, validate_observations

    observations = collect_observations(**facts)
    plan, pending = facts["plan"], facts["pending"]
    opts = {"request": facts["request"], "installation": facts["installation"]}
    validate_observations(observations, plan, pending, **opts)
    validate_observations(observations, plan, pending)
    name = {
        "role": "sim_account",
        "image": "checkpoint_code",
        "runtime": "authz_sandbox",
        "hash": "control_health",
        "origin": "data_integrity",
        "float": "budget_resources",
    }.get(failure, "root_cause")
    item = observations[name]
    raw = _load(item["evidence"])
    if failure == "request":
        opts["request"] += b"\n"
    elif failure == "installation":
        opts["installation"] += b"\n"
    elif failure == "hash":
        raw["facts"]["ledger_sha256"] = "0" * 64
    elif failure == "time":
        raw["host_observed_at"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    elif failure == "fence":
        raw["pending"]["stop_fence"] = 1
    elif failure == "role":
        raw["facts"]["role"] = "A00"
    elif failure == "fields":
        raw["metadata"] = "other"
    elif failure == "image":
        raw["facts"]["image"] = "sha256:" + "2" * 64
    elif failure == "runtime":
        raw["facts"]["relay"] = "OTHER"
    elif failure == "origin":
        raw["facts"]["origin"] = "7" * 64
    elif failure == "float":
        raw["facts"]["available_fen"] = float(raw["facts"]["available_fen"])
    elif failure == "approval":
        item["approval_id"] = "9" * 32
    elif failure == "approval_view":
        pending = dict(pending, plan_digest="9" * 64)
    item["evidence"] = _encode(raw) if failure != "unstructured" else b"fixture"
    with pytest.raises(CallRejected):
        validate_observations(observations, plan, pending, **opts)
