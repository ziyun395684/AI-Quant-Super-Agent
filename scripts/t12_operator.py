"""One local execution for the existing T12 A02 owner. No HTTP control surface.

The Windows operator owns the desktop login. Separate disposable workers read
installation metadata, protect the independent identity and run the host.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard import t12_observations as checks
from poc.dashboard.t12_readiness import issue_readiness
from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_execution_review import ReviewWindow, candidate, review_frozen
from poc.model_gateway.x02_preparation import receive_delivery
from poc.model_gateway.x02_protocol import INPUT_BYTES, VERIFICATION_TOKENS, digest
from poc.model_gateway.x02_provider import DIAGNOSTICS
from poc.model_gateway.x02_registration import instant, request_for, require
from poc.model_gateway.x02_relay import MODE
from poc.model_gateway.x02_signatures import verify_document
from scripts import t12_attended_workspace as attended
from scripts import t12_enroll as ui
from scripts import t12_handshake as handshake
from scripts import t12_issuer as issuer
from scripts import t12_relay as relay
from scripts import t12_request_consent as consent
from scripts import t12_workspace_precheck as ws
from scripts.t12_review import budget

# Local image identities are pinned during reviewed deployment. No lookup by tag.
HOST = "sha256:2bb8af77f6aab4de1a873d76126196c59987ebc11a38197fe46e9f310f5828df"
ISSUER = "sha256:c202abb9ed47a714698bab71b31ec214441b8aede41e1864dcc74a9b177b44bc"
PATHS = {
    "history": "/history",
    "account": "/data",
    "authority": "/authority",
    "registry": "/etc/aqs-t12",
    "inbox": "/run/aqs-t12",
    "ledger": "/var/lib/aqs-t12",
}
ROLES = {
    "new": {"authority": True, "registry": True, "inbox": True, "ledger": True},
    "observe": {"history": False, "account": False},
    "proof": {"authority": False, "history": False, "registry": True},
    "publish": {"registry": False, "inbox": True},
    "ready": {"authority": False, "registry": False, "inbox": True},
    "usage": {"authority": False, "registry": False, "inbox": False},
}
HOST_VOLUMES = {"registry": False, "account": False, "inbox": False, "ledger": True}
BASE = Path(__file__).resolve().parent
CHECKS = {
    "inspect": "from poc.dashboard.t12_observations import inspect_authority as f",
    "receipt": "from poc.model_gateway.x02_preparation import delivery_payload as f",
}
DATE = timezone(timedelta(hours=8))
STAGE = "precheck"


def tariff(now):
    """Published CNY tariff verified on Dec 25. Freeze only the current band."""
    local = now.astimezone(DATE)
    require(
        now.utcoffset() == timedelta(0)
        and (2026, 12, 25) <= (local.year, local.month, local.day) <= (2026, 12, 27)
    )
    t = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = next(
        t + timedelta(hours=h)
        for h in ((9, 12, 14, 18, 24) if local.weekday() == 4 else (24,))
        if h > local.hour
    )
    peak = end.hour in (12, 18)
    rate = (
        FlashRates("deepseek-flash-peak-20261225", 4, 200, 800)
        if peak
        else FlashRates("deepseek-flash-offpeak-20261225", 2, 100, 400)
    )
    return ReviewWindow(now, now + timedelta(minutes=30), end.astimezone(UTC), 1, rate)


_FUNCTIONAL = "t12-host2-verification-"
_ORIGINAL = "t12-host2-execution-261225"


def _active_folder(parent):
    """Never reuse a consumed deployment or silently skip a partial registration."""
    parts = sorted(parent.glob(_FUNCTIONAL + "*"))
    for number, path in enumerate(parts, 1):
        require(
            path.name == f"{_FUNCTIONAL}{number:06d}" and path.is_dir() and not path.is_symlink()
        )
    return parts[-1] if parts else parent / _ORIGINAL


def _next_folder(previous):
    if previous.exists():
        ws._root(previous)
        require((previous / "result.dpapi").is_file())
        result = ui.read_user(previous / "result.dpapi")
        require(
            result["state"] in ("UNKNOWN", "SETTLED")
            and result["control"] == "STOPPED"
            and result["usage"] == "RECORDED"
            and result["retry"] is False
        )
        require(result["outcome"] != "VALID_ROLE")
    number = 1 if previous.name == _ORIGINAL else int(previous.name.removeprefix(_FUNCTIONAL)) + 1
    require(number <= 999999)
    return previous.parent / f"{_FUNCTIONAL}{number:06d}"


def _window(folder, start):
    window = tariff(start)
    if not folder.name.startswith(_FUNCTIONAL):
        return window
    require(re.fullmatch(_FUNCTIONAL + r"[0-9]{6}", folder.name))
    # Planning bound only. The signed amount is always the smaller exact
    # quote for this plan, limited independently by the account balance.
    ceiling = window.rates.amount(0, INPUT_BYTES, VERIFICATION_TOKENS)
    return ReviewWindow(
        window.starts, window.deadline, window.tariff_end, ceiling, window.rates, functional=True
    )


def _args(command, profile, root=False):
    return [
        command,
        "-i",
        *(["--rm"] if command == "run" else []),
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user",
        "0:10001" if root else "10001:10001",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=256m",
        "--memory-swap=256m",
        "--cpus=0.5",
        "--pids-limit=32",
        "-e",
        "AQS_PROFILE=" + profile,
    ]


def _mounts(volumes, roles):
    args = []
    for k, w in roles.items():
        name = volumes[k]
        require(re.fullmatch(r"aqs-t12-[a-zA-Z0-9_.-]+", name))
        args.extend(
            [
                "--mount",
                f"type=volume,src={name},dst={PATHS[k]},volume-nocopy" + ("" if w else ",readonly"),
            ]
        )
    return args


def worker_args(action, volumes):
    require(action in ROLES)
    args = _args("run", "T12_AUTHORITY", action != "observe")
    if action == "new":
        args.append("--cap-add=CHOWN")
    return [*args, *_mounts(volumes, ROLES[action]), ISSUER, action]


def host_args(action, volumes):
    require(
        action in {"init", "submit", "approve", "execute", "stop", "status", "recover", *CHECKS}
    )
    args = _args("create" if action == "execute" else "run", relay.LIVE)
    args.extend(_mounts(volumes, HOST_VOLUMES))
    if action == "execute":
        args.extend(["-e", "AQS_T12_RELAY=" + MODE])
    if action in CHECKS:
        return [
            *args,
            "--entrypoint",
            "python",
            HOST,
            "-E",
            "-s",
            "-B",
            "-c",
            CHECKS[action] + "; import json; print(json.dumps(f()))",
        ]
    return [*args, HOST, action]


def _call(args, *items):
    ui.memory()
    raw = b"".join(_encode(item) + b"\n" for item in items)
    require(len(raw) <= 65536)
    done = subprocess.run(
        [*ui.DOCKER, *args], input=raw, capture_output=True, timeout=35, check=False
    )
    require(done.returncode == 0 and 0 < len(done.stdout) <= 65536 and not done.stderr)
    return _load(done.stdout)


def _engine(*images):
    require(
        sys.platform == "win32"
        and sys.flags.isolated
        and not sys.flags.optimize
        and not any(
            k in os.environ
            for k in (
                "DOCKER_HOST",
                "DOCKER_CONTEXT",
                "AQS_V33_LAB_HOST",
                "AQS_T12_LAB_VERIFY",
                "SSLKEYLOGFILE",
            )
        )
    )
    ui.memory()
    require(
        ui.docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
        == handshake.CONTEXT
    )
    ids = ui.docker("ps", "--filter", "name=aqs-", "--format", "{{.ID}}").split()
    if ids:
        stats = ui.docker("stats", "--no-stream", "--format", "{{.MemPerc}}", *ids).split()
        require(len(stats) == len(ids) and all(float(v.rstrip("%")) < 75 for v in stats))
    for image in images:
        require(re.fullmatch("sha256:[0-9a-f]{64}", image))
        require(
            ui.docker(
                "image",
                "inspect",
                image,
                "--format",
                '{{.Id}} {{.Os}} {{.Architecture}} {{json (index .Config "Volumes")}}',
            )
            == image + " linux amd64 null"
        )


def _relay(proc_args):
    return subprocess.Popen(
        [*ui.DOCKER, *proc_args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def probe():
    require(os.getenv("AQS_PROFILE") == relay.PROBE and "LAB_OFFLINE" not in os.environ)
    _engine(HOST)
    peer = handshake.resolve()[0]
    args = [
        *_args("run", relay.PROBE),
        "-e",
        "AQS_T12_RELAY=" + MODE,
        "--entrypoint",
        "python",
        HOST,
        "-E",
        "-s",
        "-B",
        "-m",
        "poc.model_gateway.x02_relay",
    ]
    status = relay.probe(_relay(args), peer, 25)
    require(status["state"] == "TLS_ONLY" and status["http_requests"] == 0)
    return status


def _volume(name, role, instance, create):
    require(re.fullmatch("[a-f0-9]{32}", instance))
    labels = {"org.aqs.t12.execution": instance, "org.aqs.t12.purpose": role}
    if create:
        require(not ui.docker("volume", "ls", "--filter", "name=" + name, "--format", "{{.Name}}"))
        args = [a for k, v in labels.items() for a in ("--label", k + "=" + v)]
        require(ui.docker("volume", "create", "--driver", "local", *args, name) == name)
    item = json.loads(ui.docker("volume", "inspect", name))[0]
    require(
        item["Name"] == name
        and item["Labels"] == labels
        and item["Scope"] == "local"
        and item["Driver"] == "local"
        and not item.get("Options")
    )


def fresh(instance, source, create=False):
    vols = {"history": source["registry"], "account": source["account"]}
    for role in ROLES["new"]:
        name = f"aqs-t12-once-{role}-{instance}"
        _volume(name, role, instance, create)
        vols[role] = name
    return vols


def _user_sign(key, kind, data):
    require(kind in ("request", "stop"))
    sig = key.sign(b"AQS.T12.v1\0" + kind.encode("ascii") + b"\0" + data)
    return _encode({"payload": _load(data), "signature": sig.hex()})


def _read_home():
    return ws._root(Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev")


def _owner(root):
    with ws._reader(root / "accounts.sqlite3", {"workspace_account", "workspace_activation"}) as db:
        owner = ws._owner(db)
    previous = root.parent / "t12-local-enrollment"
    ws._root(previous)
    pins = ui.read_user(previous / "owner.dpapi")["registration"]
    require(pins["account_id"] == owner)
    e.validate(pins, historical=True)
    return owner, pins, ui.read_user(previous / "receipt.dpapi")["proof"]


def _verify_binding(root, owner, pins):
    require(pins["custody"]["origin"] == c.origin_digest(ws.account_binding(root, owner)))


def _memory():
    status = (ctypes.c_ulonglong * 8)()
    status[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(status) and status[2] >= 2**31)
    return status[2] // 1024


def _host(action, vols):
    return _call(host_args(action, vols))


def _worker(action, vols, *items):
    return _call(worker_args(action, vols), *items)


def _description(host_id):
    require(re.fullmatch("[a-f0-9]{64}", host_id))
    return json.loads(ui.docker("container", "inspect", host_id))[0]


def _status(msg):
    print(json.dumps(msg, sort_keys=True), flush=True)


# Reviewed public receipts for this machine, not authorities for a particular run.
RELEASE = BASE.parent / "artifacts" / "v33" / "T12" / "workspace-261225-2120"
PINS = {
    "independent": "3dd6c2d715bdc470e9dac333ec5a3d9c9d0cbcceacb98f479fa4ee22afa8bdb8",
    "acceptance": "6ef499669fed2f2348396a1287d8b96ee4c37c7964f6790dd6bcc07ae9af4438",
}


def _audit(vols):
    return checks.audit_release(
        image=HOST,
        volumes={k: vols[k] for k in HOST_VOLUMES},
        independent=RELEASE / "evidence" / "independent.json",
        independent_sha256=PINS["independent"],
        acceptance=RELEASE / "main" / "acceptance.json",
        acceptance_sha256=PINS["acceptance"],
    )


def _verify_functional_release(owner, *, source=None):
    """Check both pinned images without any credentials, mounts or network."""
    if source is None:
        source = ui.volumes(owner)
    _audit({k: source["account"] if k == "account" else "aqs-t12-once-" + k for k in HOST_VOLUMES})
    for image in (HOST, ISSUER):
        paths = [
            "poc/model_gateway/x02_" + module + ".py"
            for module in (
                "protocol",
                "provider",
                "registration",
                "host",
                "channel",
                "preparation",
                "custody",
            )
        ]
        paths.append("poc/model_gateway/flash_billing.py")
        if image == ISSUER:
            paths += ["scripts/t12_issuer.py", "poc/dashboard/t12_observations.py"]
        expected = [
            digest((BASE.parent / path).read_bytes().replace(b"\\r\\n", b"\\n")) for path in paths
        ]
        script = (
            "import hashlib,json,pathlib,sys;"
            "print(json.dumps([hashlib.sha256(pathlib.Path(p).read_bytes()"
            ".replace(b'\\\\r\\\\n',b'\\\\n')).hexdigest() for p in json.loads(sys.stdin.readline())]))"
        )
        args = [
            *_args("run", "LAB_OFFLINE"),
            "--entrypoint",
            "python",
            image,
            "-I",
            "-B",
            "-c",
            script,
        ]
        require(_call(args, paths) == expected)


def _anchor(receipt, user):
    return {
        "history": receipt,
        "requester": user,
        "release": digest(_encode([HOST, PINS["independent"], PINS["acceptance"]])),
    }


def _provision(root, owner, receipt, folder):
    require(not folder.exists() and ui.run("verify") == "BOUND_AND_VERIFIED")
    return _register(owner, receipt, folder, ui.volumes(owner))


def _register(owner, receipt, folder, source, *, requester=None):
    _audit({k: source["account"] if k == "account" else "aqs-t12-once-" + k for k in HOST_VOLUMES})
    instance = secrets.token_hex(16)
    folder.mkdir()
    ws._root(folder)
    vols = fresh(instance, source, True)
    _audit(vols)
    user = requester if requester is not None else Ed25519PrivateKey.generate()
    anchor = _anchor(receipt, e.pub(user))
    system = _worker("new", vols, anchor)
    require(re.fullmatch("[a-f0-9]{64}", system) and system != anchor["requester"])
    # This private key only exists in CurrentUser DPAPI and is not opened by prechecks.
    ui.private_write(folder / "requester.dpapi", {"private": user.private_bytes_raw().hex()})
    ui.private_write(
        folder / "deployment.dpapi",
        {
            "instance": instance,
            "anchor": anchor,
            "system": system,
            "device": consent._windows_user(),
            "host": HOST,
            "issuer": ISSUER,
            "owner": owner,
        },
    )
    return {"identity": "REGISTERED", "authorized": False, "calls_sent": 0}


def _deployment(folder, owner, receipt, *, resume=False, source=None):
    ws._root(folder)
    reg = ui.read_user(folder / "deployment.dpapi")
    require(
        reg["owner"] == owner
        and reg["device"] == consent._windows_user()
        and reg["host"] == HOST
        and reg["issuer"] == ISSUER
    )
    require(reg["anchor"] == _anchor(receipt, reg["anchor"]["requester"]))
    if resume:
        # A sibling 'execute' container can still own mounts. The stop path never
        # waits for a worker lock, requires fresh pricing, or reads an API key.
        source = {"account": "aqs-t12-account-" + owner, "registry": "aqs-t12-registry-" + owner}
    elif source is None:
        source = ui.volumes(owner)
    vols = fresh(reg["instance"], source)
    return reg, vols


def _load_plan(root, owner, pins, receipt, reg, vols, window, peer):
    def origin():
        return ws.account_binding(root, owner)

    funds = budget(root, owner, origin(), window)
    keys = {"requester": reg["anchor"]["requester"], "system": reg["system"]}
    registry = candidate(
        pins,
        window,
        owner=owner,
        identity=keys,
        peer=peer,
        current_origin=origin,
        remaining_fen=funds["available_fen"],
    )
    facts = _worker("observe", vols, [registry, origin(), receipt])
    require(facts["calls"] == 0)
    observed = _worker("proof", vols, reg["anchor"], [registry, facts])
    proof = bytes.fromhex(observed)
    require(verify_document(proof, keys["system"], "installed") == facts)
    draft = _host("init", vols)
    review_frozen(
        draft,
        registry=registry,
        installation=proof,
        window=window,
        current_origin=origin,
        remaining_fen=funds["available_fen"],
    )
    return draft, proof, registry


def _confirm(root, owner, pins, reg, folder, draft, proof, r, window):
    def authorize(data):
        require(_encode(draft) == data)
        key = Ed25519PrivateKey.from_private_bytes(
            bytes.fromhex(ui.read_user(folder / "requester.dpapi")["private"])
        )
        require(e.pub(key) == reg["anchor"]["requester"] == r["keys"]["requester"])
        return _user_sign(key, "request", data)

    return consent.request_consent(
        root,
        draft,
        windows_account=reg["device"],
        owner=owner,
        username=consent.Accounts(root / "accounts.sqlite3").get_user(owner)["username"],
        pins=pins,
        identity={"requester": reg["anchor"]["requester"], "system": reg["system"]},
        registry=r,
        installation=proof,
        window=window,
        remaining_fen=lambda: budget(root, owner, ws.account_binding(root, owner), window)[
            "available_fen"
        ],
        sign_request=authorize,
    )


def _limit(root, owner, draft):
    # The same reservation and installed revision must still be in force at handoff.
    from poc.dashboard.model_access import Access
    from poc.dashboard.t12_readiness import _check_hold
    from poc.dashboard.workspace_library import Library

    r = draft["registry"]
    c.verify_origin(r, lambda: ws.account_binding(root, owner))
    _check_hold(Access(root, Library(root / "library.sqlite3")), draft, owner)
    attended.workspace_consent(root, owner, draft)
    require(datetime.now(UTC) + timedelta(seconds=r["timeout_seconds"]) < instant(r["valid_until"]))


def _prepare(root, owner, folder, reg, vols, draft, proof, r, window, request):
    global STAGE
    STAGE = "submit"
    require(_worker("publish", vols, ["request", request.hex()]) == digest(request))
    pending = _host("submit", vols)
    ui.private_write(folder / "submitted.dpapi", {"plan": draft, "pending": pending})
    STAGE = "observations"
    authority = _host("inspect", vols)
    ui.memory()
    args = host_args("execute", vols)
    container = ui.docker(args[0], "--name", "aqs-t12-once-" + reg["instance"], *args[1:])
    info = _description(container)
    audit = _audit(vols)
    require(info["Id"] == container)

    def current():
        return ws.account_binding(root, owner)

    funds = budget(root, owner, current(), window)
    observations = checks.collect_observations(
        draft,
        pending,
        request,
        trusted_registry=r,
        installation=proof,
        current_origin=current,
        authority=authority,
        budget=funds,
        free_kib=_memory(),
        runtime=info,
        audit=audit,
    )
    checks.validate_observations(observations, draft, pending, request=request, installation=proof)
    data = issuer.bundle(observations)
    ui.private_write(folder / "observations.dpapi", {"container": container, "checks": data})
    STAGE = "readiness"

    def sign(payload):
        require(_audit(vols) == audit)
        return bytes.fromhex(
            _worker("ready", vols, reg["anchor"], [pending, current(), data, payload])
        )

    issue_readiness(
        root,
        draft,
        pending,
        request,
        observations,
        owner=owner,
        trusted_registry=r,
        installation=proof,
        window=window,
        remaining_fen=funds["available_fen"],
        sign_readiness=sign,
    )
    _limit(root, owner, draft)
    STAGE = "approve"
    armed = _host("approve", vols)
    require(
        armed
        == {
            "phase": "READY",
            "control": "RUNNING",
            "fence": 1,
            "approval_id": pending["approval_id"],
            "run": draft["run"],
        }
    )
    return container, checks._runtime(info, audit)


def _withdraw(folder, vols, draft):
    user = Ed25519PrivateKey.from_private_bytes(
        bytes.fromhex(ui.read_user(folder / "requester.dpapi")["private"])
    )
    require(e.pub(user) == draft["registry"]["keys"]["requester"])
    stop = _user_sign(user, "stop", _encode({"run": draft["run"]}))
    require(_worker("publish", vols, ["stop", stop.hex()]) == digest(stop))
    status = _host("stop", vols)
    require(status["phase"] == "REVOKED" and status["run"] == draft["run"])
    return {"control": status["control"], "retry": False}


def _diagnostic(result):
    if "diagnostic" not in result:
        return {}
    step = result["diagnostic"]
    require(type(step) is str and step in DIAGNOSTICS)
    return {"diagnostic": step}


def _unknown_result(reserved=1):
    require(type(reserved) is int and 0 < reserved <= 2**31 - 1)
    # UNKNOWN is an unresolved exposure. It never proves acceptance or a zero bill.
    return {
        "state": "UNKNOWN",
        "outcome": "UNKNOWN",
        "control": "STOPPED",
        "usage": "RECORDED",
        "reserved_fen": reserved,
        "actual_minor": None,
        "estimated_micro_fen": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_hit_tokens": None,
        "cache_miss_tokens": None,
        "retry": False,
    }


def _verify_submission(root, folder, reg, draft, result, state):
    """Require the original approval, account, stop fence and exact hold."""
    submitted = ui.read_user(folder / "submitted.dpapi")
    pending = submitted["pending"]
    r = draft["registry"]
    require(
        _encode(draft) == _encode(submitted["plan"])
        and digest(_encode(draft)) == pending["plan_digest"]
        and pending["approval_id"] == state["approval_id"]
        and state["phase"] == "CLAIMED"
        and state["fence"] == 2
        and r["account_id"] == reg["owner"]
        and r["keys"] == {"requester": reg["anchor"]["requester"], "system": reg["system"]}
        and r["source"] == relay.LIVE
        and type(r["limit_fen"]) is int
        and r["limit_fen"]
        == (
            FlashRates(**r["rates"]).amount(0, INPUT_BYTES, r["verification_tokens"])
            if "verification_tokens" in r
            else 1
        )
        and result["source"] == relay.LIVE
        and result["actual_minor"] is None
        and result["metering"] == "PROVIDER_USAGE"
        and result["intent"] == request_for(draft).intent_key
    )
    month = dict(draft["request"]["scopes"])["global_monthly"]
    with ws._reader(root / "library.sqlite3", {"personal_model_holds"}) as db:
        require(
            db.execute(
                "SELECT fen FROM personal_model_holds WHERE run=? AND owner=? AND month=?",
                (draft["run"], reg["owner"], month),
            ).fetchall()
            == [(r["limit_fen"],)]
        )


def _record_unknown(root, folder, reg, vols, draft, result, state):
    """Project the stopped host's independently verified unknown event, never dispatch."""
    _verify_submission(root, folder, reg, draft, result, state)
    require(
        result
        == {
            "state": "UNKNOWN",
            "outcome": "UNKNOWN",
            "source": relay.LIVE,
            "actual_minor": None,
            "metering": "PROVIDER_USAGE",
            "intent": request_for(draft).intent_key,
            **_diagnostic(result),
        }
    )
    r = draft["registry"]
    delivery = _host("receipt", vols)
    event = delivery["usage"]
    require(
        event["event_id"] == draft["run"]
        and event["owner"] == reg["owner"]
        and event["source"] == relay.LIVE
        and _encode(event["rates"]) == _encode(r["rates"])
        and all(event[k] is None for k in ("input_tokens", "output_tokens", "hit", "miss"))
    )
    signed = bytes.fromhex(_worker("usage", vols, reg["anchor"], delivery))
    require(verify_document(signed, reg["system"], "usage") == delivery)
    # A prior interruption after the database commit can leave only the marker missing.
    # receive_delivery verifies the same signed event and rejects conflicting records.
    require(type(receive_delivery(root, signed, trusted_plan=draft)) is bool)
    output = {**_unknown_result(r["limit_fen"]), **_diagnostic(result)}
    ui.private_write(folder / "result.dpapi", output)
    return output


def _archive(root, folder, reg, vols, draft, result, *, recover_settled=False):
    global STAGE
    STAGE = "reconcile"
    state = _host("status", vols)
    require(state["control"] == "STOPPED" and state["run"] == draft["run"])
    if recover_settled:
        require(result["state"] == "SETTLED")
    if recover_settled or (
        result["state"] == "SETTLED" and "verification_tokens" in draft["registry"]
    ):
        _verify_submission(root, folder, reg, draft, result, state)
    if result["state"] == "UNKNOWN":
        return _record_unknown(root, folder, reg, vols, draft, result, state)
    require(result["state"] == "SETTLED" and state["phase"] == "CLAIMED")
    delivery = _host("receipt", vols)
    event = delivery["usage"]
    rates = FlashRates(**draft["registry"]["rates"])
    require(
        result["price_version"] == rates.version
        and type(result["budget_minor"]) is int
        and 0 < result["budget_minor"] <= draft["registry"].get("limit_fen", 1)
        and result["budget_minor"]
        == rates.amount(event["hit"], event["miss"], event["output_tokens"])
    )
    require(all(event[field] == result[field] for field in ("input_tokens", "output_tokens")))
    require(
        event["hit"] == result["cache_hit_tokens"] and event["miss"] == result["cache_miss_tokens"]
    )
    require(
        result["estimated_micro_fen"]
        == rates.micro_fen(event["hit"], event["miss"], event["output_tokens"])
    )
    if recover_settled:
        # Read the final counters before asking for the recorded proof. A missing,
        # in-flight or UNKNOWN receipt must never enter the recovery command.
        require(
            event["event_id"] == draft["run"]
            and event["owner"] == reg["owner"]
            and event["source"] == relay.LIVE
            and _encode(event["rates"]) == _encode(draft["registry"]["rates"])
            and result["outcome"] in ("VALID_ROLE", "INVALID_ROLE")
            and _encode(_host("recover", vols)) == _encode(result)
        )
    signed = bytes.fromhex(_worker("usage", vols, reg["anchor"], delivery))
    require(verify_document(signed, reg["system"], "usage") == delivery)
    # False means the exact signed event was committed before a marker failure.
    # Conflicting events are rejected inside record_usage.
    inserted = receive_delivery(root, signed, trusted_plan=draft)
    require(inserted is True or (recover_settled and inserted is False))
    output = {
        k: result[k]
        for k in (
            "outcome",
            "state",
            "price_version",
            "input_tokens",
            "output_tokens",
            "cache_hit_tokens",
            "cache_miss_tokens",
            "estimated_micro_fen",
            "budget_minor",
            "actual_minor",
            "response_digest",
        )
    }
    output.update(
        service_id_sha256=digest(result["service_id"].encode()),
        control=state["control"],
        usage="RECORDED",
        retry=False,
    )
    ui.private_write(folder / "result.dpapi", output)
    return output


def _resume_unsigned(folder, vols, now):
    """A login cancellation does not replace, renew or consume a user grant."""
    require(
        {p.name for p in folder.iterdir()} == {"deployment.dpapi", "requester.dpapi", "draft.dpapi"}
    )
    saved = ui.read_user(folder / "draft.dpapi")
    draft = saved["plan"]
    r = draft["registry"]
    window = _window(folder, instant(saved["starts"]))
    require(
        window.starts <= now
        and now + timedelta(seconds=120)
        < instant(r["valid_until"])
        <= min(window.deadline, window.tariff_end)
    )
    require(
        _host("status", vols)
        == {
            "run": draft["run"],
            "phase": "DRAFT",
            "control": "STOPPING",
            "approval_id": None,
            "fence": 0,
        }
    )
    return draft, bytes.fromhex(saved["installation"]), r, window


def _execute(root, owner, pins, receipt, folder, reg, vols):
    global STAGE
    require(
        consent._attached()
        and os.getenv("AQS_PROFILE") == relay.LIVE
        and "LAB_OFFLINE" not in os.environ
    )
    entries = {p.name for p in folder.iterdir()}
    require(entries - {"draft.dpapi"} == {"deployment.dpapi", "requester.dpapi"})
    _audit(vols)
    print(
        "仅限当前账号的一次 A02 合成验证。确认前显示 Token 和费用上限，未确认不发送，失败不重试。"
    )
    print("请保持窗口打开。授权后可用 T12-Stop.cmd 紧急停止。")
    STAGE = "start"
    require(input("按回车准备本次计划，输入其他内容退出  ") == "")
    STAGE = "plan"
    _engine(HOST, ISSUER)
    if "draft.dpapi" in entries:
        draft, proof, r, window = _resume_unsigned(folder, vols, datetime.now(UTC))
    else:
        peer = handshake.resolve()[0]
        window = _window(folder, datetime.now(UTC))
        now = datetime.now(UTC)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        require(min(window.deadline, window.tariff_end, midnight) > now + timedelta(seconds=120))
        draft, proof, r = _load_plan(root, owner, pins, receipt, reg, vols, window, peer)
        ui.private_write(
            folder / "draft.dpapi",
            {"plan": draft, "installation": proof.hex(), "starts": window.starts.isoformat()},
        )
    return _attend(root, owner, pins, folder, reg, vols, draft, proof, r, window)


def _attend(root, owner, pins, folder, reg, vols, draft, proof, r, window):
    global STAGE
    STAGE = "owner"
    request = _confirm(root, owner, pins, reg, folder, draft, proof, r, window)
    with attended.signed(root, owner, draft, request, reg["anchor"]["requester"]):
        _engine(HOST, ISSUER)
        require(datetime.now(UTC) + timedelta(seconds=90) < instant(r["valid_until"]))
        ui.private_write(folder / "consent.dpapi", {"sha256": digest(request)})
        return _dispatch(root, owner, folder, reg, vols, draft, proof, r, window, request)


def _dispatch(root, owner, folder, reg, vols, draft, proof, r, window, request):
    global STAGE
    try:
        container, expected = _prepare(
            root, owner, folder, reg, vols, draft, proof, r, window, request
        )
        STAGE = "final-check"
        require(checks._runtime(_description(container), _audit(vols)) == expected)
        _limit(root, owner, draft)
        _engine(HOST, ISSUER)
        STAGE = "dispatch"
        # Only a verified, pre-created worker can be started. The relay never
        # reopens the socket or switches peers after a transport failure.
        limits = {}
        if "verification_tokens" in r:
            require(r["verification_tokens"] == draft["request"]["max_output_tokens"])
            limits["output_limit"] = r["verification_tokens"]
        result = relay.relay(
            _relay(["start", "-a", "-i", container]),
            r["peer"],
            r["timeout_seconds"],
            **limits,
        )
        ui.private_write(folder / "response.dpapi", result)
        return _archive(root, folder, reg, vols, draft, result)
    except BaseException:
        if (folder / "submitted.dpapi").exists() and STAGE != "reconcile":
            try:
                _withdraw(folder, vols, draft)
            except Exception:  # noqa: BLE001 - an uncertain outcome is never retried
                STAGE = "check-ledger"
        raise


def _readonly(root, owner, pins, receipt, folder, reg, vols):
    require(ui.run("verify") == "BOUND_AND_VERIFIED")
    _audit(vols)
    require({p.name for p in folder.iterdir()} == {"deployment.dpapi", "requester.dpapi"})
    now = datetime.now(UTC)
    window = _window(folder, now)
    meta = ws.account_binding(root, owner)
    funds = budget(root, owner, meta, window)
    # No plan, outbound channel or signature here. Check registered identities
    # separately from preparing an attended run after resolving the live peer.
    require(
        reg["system"] not in pins["keys"].values() and reg["system"] != reg["anchor"]["requester"]
    )
    require(
        all(
            not ui.docker("ps", "-a", "--filter", "volume=" + vols[k], "--format", "{{.ID}}")
            for k in ROLES["new"]
        )
    )
    return {
        "state": "AWAITING_OWNER",
        "installation": "VERIFIED",
        "monthly_remaining_fen": funds["remaining_fen"],
        "limit_fen": funds["single_limit_fen"],
        "output_limit": funds["output_limit"],
        "authorized": False,
        "calls_sent": 0,
        "reserved_fen": 0,
    }


_RECONCILE = {"reconcile-unknown": "UNKNOWN", "reconcile-settled": "SETTLED"}


def _run(action):
    global STAGE
    STAGE = "precheck"
    if action == "tls":
        return probe()
    if action == "workspace":
        from scripts.t12_workspace_verify import execute

        return execute(sys.modules[__name__])
    checks_only = ("install", "prepare-functional", "precheck", *_RECONCILE)
    require(action in (*checks_only, "run", "stop", "result"))
    if action in checks_only:
        require(os.getenv("AQS_PROFILE") == "LAB_OFFLINE" and os.getenv("LAB_OFFLINE") == "1")
    if action == "run":
        STAGE = "terminal"
        require(
            consent._attached()
            and os.getenv("AQS_PROFILE") == relay.LIVE
            and "LAB_OFFLINE" not in os.environ
        )
    STAGE = "workspace"
    root = _read_home()
    folder = _active_folder(root.parent)
    if action == "result":
        ws._root(folder)
        # Never print private paths, owner IDs or account material.
        if (folder / "result.dpapi").is_file():
            data = ui.read_user(folder / "result.dpapi")
            if data.get("state") == "UNKNOWN":
                reserved = data["reserved_fen"] if folder.name.startswith(_FUNCTIONAL) else 1
                expected = {**_unknown_result(reserved), **_diagnostic(data)}
                require(_encode(data) == _encode(expected))
                return data
            return {
                k: data[k]
                for k in (
                    "outcome",
                    "state",
                    "usage",
                    "input_tokens",
                    "output_tokens",
                    "cache_hit_tokens",
                    "cache_miss_tokens",
                    "budget_minor",
                    "estimated_micro_fen",
                    "actual_minor",
                    "control",
                    "service_id_sha256",
                    "response_digest",
                    "price_version",
                )
            }
        return {"state": "NO_VERIFIED_RESULT", "retry": False}
    if action == "stop":
        ws._root(folder)
        saved = ui.read_user(folder / "deployment.dpapi")
        reg, vols = _deployment(folder, saved["owner"], saved["anchor"]["history"], resume=True)
        draft = ui.read_user(folder / "submitted.dpapi")["plan"]
        return _withdraw(folder, vols, draft)
    STAGE = "engine"
    _engine(HOST, ISSUER)
    STAGE = "account"
    owner, pins, receipt = _owner(root)
    if action in checks_only:
        _verify_binding(root, owner, pins)
    if action == "prepare-functional":
        STAGE = "functional-review"
        folder = _next_folder(folder)
        funds = budget(
            root, owner, ws.account_binding(root, owner), _window(folder, datetime.now(UTC))
        )
        _verify_functional_release(owner)
        require(_next_folder(_active_folder(root.parent)) == folder)
        registered = _provision(root, owner, receipt, folder)
        return {
            **registered,
            "limit_fen": funds["single_limit_fen"],
            "output_limit": funds["output_limit"],
        }
    if action == "install":
        require(folder.name == _ORIGINAL)
        STAGE = "register"
        return _provision(root, owner, receipt, folder)
    STAGE = "installed"
    if action in _RECONCILE:
        # Local accounting only. This route cannot initialize, approve or start a run.
        ws._root(folder)
        require(
            {p.name for p in folder.iterdir()}
            == {
                k + ".dpapi"
                for k in (
                    "deployment",
                    "requester",
                    "draft",
                    "consent",
                    "submitted",
                    "observations",
                    "response",
                )
            }
        )
        reg, vols = _deployment(folder, owner, receipt, resume=True)
        _audit(vols)
        result = ui.read_user(folder / "response.dpapi")
        require(result["state"] == _RECONCILE[action])
        draft = ui.read_user(folder / "submitted.dpapi")["plan"]
        return _archive(
            root, folder, reg, vols, draft, result, recover_settled=action == "reconcile-settled"
        )
    reg, vols = _deployment(folder, owner, receipt)
    if action == "precheck":
        return _readonly(root, owner, pins, receipt, folder, reg, vols)
    STAGE = "account-binding"
    with attended.registered(root, owner, reg["anchor"]["requester"]):
        _verify_binding(root, owner, pins)
        STAGE = "release"
        return _execute(root, owner, pins, receipt, folder, reg, vols)


_EXPLANATIONS = {
    "AUTHORIZATION": "发送前的授权或配置复核未通过",
    "CHANNEL": "受限连接或 TLS 校验未完成",
    "CREDENTIAL": "受控宿主未能取用已登记凭据",
    "SEND": "请求准备或写入未完成",
    "RECEIVE": "未收到完整的 HTTP 响应头",
    "HTTP_AUTH": "接口拒绝认证或访问权限（401 或 403）",
    "HTTP_BUDGET": "接口返回 402，请核对服务商账户状态",
    "HTTP_LIMIT": "接口限制请求频率（429）",
    "HTTP_REQUEST": "接口拒绝请求参数（400 或 422）",
    "HTTP_REDIRECT": "接口要求跳转，已拒绝跟随",
    "HTTP_SERVICE": "服务端返回 5xx 错误",
    "HTTP_OTHER": "接口返回非预期 HTTP 状态",
    "HTTP_BODY": "响应头或正文不符合传输要求",
    "RESPONSE_JSON": "回复格式或服务标识校验未通过",
    "MODEL": "返回的模型与授权计划不匹配",
    "USAGE": "用量数据缺失或与计划不符",
    "COMPLETION": "回复结构或结束标记校验未通过",
    "RECEIPT": "本机回执核验未完成",
}


def _report(data):
    """Human-readable projection of the local receipt, never a second dispatch."""
    if data["state"] == "NO_VERIFIED_RESULT":
        return "暂无已核验的结果。请保留窗口状态，勿重复发起。"
    if data["state"] == "UNKNOWN":
        reason = _EXPLANATIONS.get(data.get("diagnostic"), "本次未记录具体失败步骤")
        return f"A02 已停止。{reason}。\n用量和实际费用未知，保留原预留。请勿重发或重新配置。"
    require(
        data["state"] == "SETTLED"
        and data["control"] == "STOPPED"
        and data["usage"] == "RECORDED"
        and data["outcome"] in ("VALID_ROLE", "INVALID_ROLE")
    )
    label = "角色回复有效" if data["outcome"] == "VALID_ROLE" else "角色回复未通过校验"
    incoming, outgoing = data["input_tokens"], data["output_tokens"]
    require(all(type(n) is int and n >= 0 for n in (incoming, outgoing)))
    return f"A02 已停止，{label}。输入 {incoming} Token，输出 {outgoing} Token。用量已记入原账号。"


def main():
    try:
        require(
            len(sys.argv) == 2 and os.name == "nt" and sys.flags.isolated and not sys.flags.optimize
        )
        action = sys.argv[1]
        output = _run("result" if action == "report" else action)
        if action == "report":
            print(_report(output))
        else:
            _status(output)
        if action in ("run", "workspace", "result", "report", *_RECONCILE):
            return (
                0
                if output.get("outcome") == "VALID_ROLE" and output.get("usage") == "RECORDED"
                else 3
            )
        return 0
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - operator failures never disclose account data
        _status({"state": "BLOCKED", "step": STAGE, "retry": False})
        return 2


if __name__ == "__main__":
    sys.exit(main())
