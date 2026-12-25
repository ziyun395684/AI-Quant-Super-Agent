"""Local A02 execution from an authenticated, single-use workspace operation."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard.workspace_verification import ensure_current
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_registration import require
from poc.security.model_secret_store import _dpapi_call
from scripts import t12_enroll as ui
from scripts import t12_workspace_install as install
from scripts import t12_workspace_precheck as ws

ACTION = "AQS.T12.WorkspaceA02.1"


def check_root(root):
    require(
        os.name == "nt"
        and ws._root(root) == Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev"
    )


def launch(root, ticket):
    """Only a desktop server started with the explicit A02 capability can enqueue.
    Neither an API key nor a workspace session is passed to the operator.
    """
    check_root(root)
    require(re.fullmatch("[0-9a-f]{32}", ticket))
    packet = _dpapi_call(_encode({"action": ACTION, "ticket": ticket}), protect=True)
    env = {**os.environ, "AQS_PROFILE": "CONTROLLED_HOST"}
    env.pop("LAB_OFFLINE", None)
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).with_name("t12_operator.py").resolve()),
            "workspace",
        ],
        input=packet,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    require(proc.returncode in (0, 3) and 0 < len(proc.stdout) <= 4096)
    result = _load(proc.stdout)
    require(
        result["control"] == "STOPPED"
        and result["usage"] == "RECORDED"
        and result["retry"] is False
    )
    require(
        (result["state"], result["outcome"], proc.returncode)
        in (("SETTLED", "VALID_ROLE", 0), ("SETTLED", "INVALID_ROLE", 3), ("UNKNOWN", "UNKNOWN", 3))
    )
    return result["outcome"]


def _source(op, root, job):
    owner = job["owner"]
    require(all(re.fullmatch("[0-9a-f]{32}", job[k]) for k in ("owner", "binding")))
    directory = root / "owners" / owner / ("installation-" + job["binding"])
    if directory.exists():
        ws._root(directory)
        pins = ui.read_user(directory / "owner.dpapi")["registration"]
        receipt = ui.read_user(directory / "receipt.dpapi")["proof"]
        source = install.managed(job["binding"], False)
        parent = directory
    else:
        original, pins, receipt = op._owner(root)
        require(owner == original)
        source = ui.volumes(owner)
        parent = root.parent
    op.e.validate(pins, historical=True)
    require(pins["account_id"] == owner and pins["custody"]["origin"] == job["origin"])
    op._verify_binding(root, owner, pins)
    require(ui.once("public", source, ui.binding(owner, job["origin"])) == pins["keys"]["system"])
    require(ui.once("verify", source, pins) == receipt)
    return pins, receipt, source, parent


def execute(op):
    require(os.getenv("AQS_PROFILE") == op.relay.LIVE and "LAB_OFFLINE" not in os.environ)
    require(sys.flags.isolated and not sys.flags.optimize and not sys.stdin.isatty())
    root = op._read_home()
    check_root(root)
    packet = sys.stdin.buffer.read(65537)
    require(0 < len(packet) <= 65536)
    message = _load(_dpapi_call(packet, protect=False))
    require(set(message) == {"action", "ticket"} and message["action"] == ACTION)
    with op.attended.delegated(root, message["ticket"]) as job:
        key = Ed25519PrivateKey.generate()
        with op.attended.registered(root, job["owner"], op.e.pub(key)):
            return _verify(op, root, job, key)


def _verify(op, root, job, key):
    owner = job["owner"]
    ensure_current(root, job)
    op._engine(op.HOST, op.ISSUER, ui.IMAGE)
    pins, receipt, source, parent = _source(op, root, job)
    previous = op._active_folder(parent)
    folder = op._next_folder(previous)
    op._verify_functional_release(owner, source=source)
    current = lambda: ws.account_binding(root, owner)
    quote = op.budget(root, owner, current(), op._window(folder, datetime.now(UTC)))
    require(0 < quote["single_limit_fen"] <= job["limitFen"])
    ensure_current(root, job)
    require(op._active_folder(parent) == previous)
    op._register(owner, receipt, folder, source, requester=key)
    reg, vols = op._deployment(folder, owner, receipt, source=source)
    peer = op.handshake.resolve()[0]
    now = datetime.now(UTC)
    window = op._window(folder, now)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    require(min(window.deadline, window.tariff_end, midnight) > now + timedelta(seconds=120))
    draft, proof, registry = op._load_plan(root, owner, pins, receipt, reg, vols, window, peer)
    require(registry["limit_fen"] <= job["limitFen"])
    ui.private_write(
        folder / "draft.dpapi",
        {"plan": draft, "installation": proof.hex(), "starts": window.starts.isoformat()},
    )
    return op._attend(root, owner, pins, folder, reg, vols, draft, proof, registry, window)
