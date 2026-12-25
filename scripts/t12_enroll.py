"""Attended Windows enrollment for the existing local A02 owner. No HTTP or host grant."""

from __future__ import annotations

import ctypes
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_registration import require
from poc.model_gateway.x02_signatures import verify_document
from poc.security.model_secret_store import LocalModelSecretStore, _dpapi_call
from poc.security.workspace_accounts import Accounts
from poc.security.workspace_vault import WorkspaceVault
from scripts import t12_workspace_precheck as ws
from scripts.t12_enroll_agent import binding, publish

IMAGE = "sha256:5eefc5005b201d248599e76ebc24d3d72867e0307701deb8e077c6b2389c9882"
HOST = "sha256:ed9a926fb82a97401eb82b2044911957139c32eec73a53c5e9ffd6c8fcc67e06"
INSTANCE = "c472715dded5982c4d2620857f8f3e9abbcecb360e52b0b9675e936b4028e551"
PROJECT = "aqs-t12-standby-host-1"
DOCKER = ["docker", "--context", "desktop-linux"]
MOUNTS = {"account": "/data", "registry": "/etc/aqs-t12", "authority": "/authority"}
ROLES = {
    "init": {"authority": True},
    "public": {"authority": False},
    "empty": {"registry": False, "account": False},
    "sign": {"authority": True, "registry": True},
    "receive": {"account": True},
    "observe": {"account": False},
    "verify": {"account": False, "registry": False},
}
STAGE = "environment"


def memory():
    info = (ctypes.c_ulonglong * 8)()
    info[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(info) and info[2] >= 2**31)


def docker(*args):
    p = subprocess.run(
        [*DOCKER, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False
    )
    require(p.returncode == 0)
    return p.stdout.decode().strip()


def engine():
    require(sys.platform == "win32" and sys.flags.isolated and not sys.flags.optimize)
    require(os.getenv("LAB_OFFLINE") == "1" and os.getenv("AQS_PROFILE") == "LAB_OFFLINE")
    require(
        not any(
            os.getenv(k)
            for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "AQS_V33_LAB_HOST", "AQS_T12_LAB_VERIFY")
        )
    )
    memory()
    require(
        docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
        == "npipe:////./pipe/dockerDesktopLinuxEngine"
    )
    require(docker("image", "inspect", IMAGE, "--format", "{{.Id}}") == IMAGE)
    active = docker("ps", "--filter", "name=aqs-", "--format", "{{.ID}}").split()
    if active:
        stats = docker("stats", "--no-stream", "--format", "{{.MemPerc}}", *active).split()
        require(len(stats) == len(active) and all(float(s.rstrip("%")) < 75 for s in stats))


def local():
    engine()
    root = ws._root(Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev")
    meta = ws.workspace_binding(root)
    require(meta is not None)
    with ws._reader(root / "accounts.sqlite3", {"workspace_account", "workspace_activation"}) as db:
        owner = ws._owner(db)
    require(c.digest(owner.encode()) == meta["owner_digest"])
    return root, owner, meta


def _check_archived(*, owner, deployment, observation, result, container):
    """Accept only this owner's stopped, already accounted, immutable reader."""
    instance = deployment["instance"]
    require(re.fullmatch("[0-9a-f]{32}", instance) and deployment["owner"] == owner)
    state = container["State"]
    config = container["HostConfig"]
    require(
        container["Id"] == observation["container"]
        and re.fullmatch("[0-9a-f]{64}", container["Id"])
        and container["Image"] == deployment["host"]
        and re.fullmatch("sha256:[0-9a-f]{64}", container["Image"])
        and container["Name"] == "/aqs-t12-once-" + instance
        and container["Config"]["Cmd"] == ["execute"]
        and container["Config"]["User"] == "10001:10001"
        and state["Status"] == "exited"
        and state["Running"] is False
        and config["NetworkMode"] == "none"
        and config["ReadonlyRootfs"] is True
        and config["RestartPolicy"]["Name"] == "no"
        and result["control"] == "STOPPED"
        and result["usage"] == "RECORDED"
        and result["retry"] is False
        and (state["ExitCode"], result["state"], result["outcome"])
        in ((3, "UNKNOWN", "UNKNOWN"), (0, "SETTLED", "VALID_ROLE"), (0, "SETTLED", "INVALID_ROLE"))
    )
    mounts = container["Mounts"]
    require(
        len(mounts) == 4 and all(m["Type"] == "volume" and type(m["RW"]) is bool for m in mounts)
    )
    require(
        {m["Destination"]: (m["Name"], m["RW"]) for m in mounts}
        == {
            "/data": ("aqs-t12-account-" + owner, False),
            "/etc/aqs-t12": ("aqs-t12-once-registry-" + instance, False),
            "/run/aqs-t12": ("aqs-t12-once-inbox-" + instance, False),
            "/var/lib/aqs-t12": ("aqs-t12-once-ledger-" + instance, True),
        }
    )


def _archive_by_name(owner, name):
    # Docker retains references to volumes after exit. Match those references
    # to the original protected observation and terminal marker, never a label.
    parent = ws._root(Path(os.environ["LOCALAPPDATA"]) / "AQS")
    folders = [parent / "t12-host2-execution-261225", *parent.glob("t12-host2-verification-*")]
    for folder in folders:
        if not folder.exists():
            continue
        ws._root(folder)
        if not (folder / "result.dpapi").is_file():
            continue
        deployment = read_user(folder / "deployment.dpapi")
        if name != "aqs-t12-once-" + deployment["instance"]:
            continue
        _check_archived(
            owner=owner,
            deployment=deployment,
            observation=read_user(folder / "observations.dpapi"),
            result=read_user(folder / "result.dpapi"),
            container=json.loads(docker("container", "inspect", name))[0],
        )
        return
    require(False)


def _check_attachments(kind, attached, owner, *, exclusive):
    if kind != "account" or exclusive:
        require(attached == ([] if kind == "authority" else [PROJECT]))
        return
    require(PROJECT in attached and len(set(attached)) == len(attached))
    for name in attached:
        if name != PROJECT:
            require(re.fullmatch("aqs-t12-once-[0-9a-f]{32}", name))
            _archive_by_name(owner, name)


def volumes(owner, *, create=False, exclusive=False):
    require(re.fullmatch("[a-f0-9]{32}", owner))
    names = {k: f"aqs-t12-{k}-{owner}" for k in MOUNTS}
    host = json.loads(docker("container", "inspect", PROJECT))[0]
    require(
        host["Id"] == INSTANCE and host["Image"] == HOST and host["State"]["Status"] == "exited"
    )
    require(host["HostConfig"]["NetworkMode"] == "none" and host["Config"]["Cmd"] == ["status"])
    require(
        len(host["Mounts"]) == 4
        and all(not m["RW"] and m["Type"] == "volume" for m in host["Mounts"])
    )
    require(
        {m["Destination"]: m["Name"] for m in host["Mounts"]}
        == {
            "/data": names["account"],
            "/etc/aqs-t12": names["registry"],
            "/var/lib/aqs-t12": "aqs-t12-ledger-" + owner,
            "/run/aqs-t12": "aqs-t12-inbox-" + owner,
        }
    )
    for kind, name in names.items():
        if create and kind == "authority":
            require(not docker("volume", "ls", "--filter", "name=" + name, "--format", "{{.Name}}"))
            require(
                docker(
                    "volume",
                    "create",
                    "--driver",
                    "local",
                    "--label",
                    "org.aqs.t12.deployment=t12-261224-2248",
                    "--label",
                    "org.aqs.t12.purpose=authority",
                    name,
                )
                == name
            )
        v = json.loads(docker("volume", "inspect", name))[0]
        require(
            v["Name"] == name
            and v["Driver"] == "local"
            and v["Scope"] == "local"
            and not v.get("Options")
        )
        expected = "t12-261224-2248" if kind == "authority" else "t12-261224-2224"
        require(
            v["Labels"]["org.aqs.t12.deployment"] == expected
            and v["Labels"]["org.aqs.t12.purpose"] == kind
        )
        attached = docker(
            "ps", "-a", "--filter", "volume=" + name, "--format", "{{.Names}}"
        ).split()
        _check_attachments(kind, attached, owner, exclusive=create or exclusive)
    return names


def options(action, vols):
    require(action in ROLES)
    uid = "0:10001" if "authority" in ROLES[action] else "10001:10001"
    args = [
        "run",
        "-i",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        uid,
        "--memory=128m",
        "--memory-swap=128m",
        "--cpus=0.5",
        "--pids-limit=16",
        "-e",
        "AQS_PROFILE=T12_INSTALL_ONLY",
        "--name",
        "aqs-t12-install-" + action,
    ]
    for k, writable in ROLES[action].items():
        mount = f"type=volume,src={vols[k]},dst={MOUNTS[k]},volume-nocopy"
        args.extend(["--mount", mount if writable else mount + ",readonly"])
    return [*args, IMAGE, action]


@contextmanager
def channel(action, vols):
    global STAGE
    STAGE = action
    memory()
    with subprocess.Popen(
        [*DOCKER, *options(action, vols)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        timer = threading.Timer(90, proc.kill)
        timer.start()

        def exchange(*items):
            for item in items:
                proc.stdin.write(_encode(item) + b"\n")
                proc.stdin.flush()
            data = proc.stdout.readline(65537)
            require(0 < len(data) <= 65536 and data.endswith(b"\n"))
            return _load(data)

        try:
            yield exchange
            proc.stdin.close()
            require(proc.wait(12) == 0)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.stdin.close()
                proc.wait(12)


def once(action, vols, *args):
    with channel(action, vols) as exchange:
        return exchange(*args)


def attached():
    return (
        all(x is not None and x.isatty() for x in (sys.stdin, sys.stdout, sys.stderr))
        and sys.stdin is sys.__stdin__
    )


def consent(root, owner, system):
    global STAGE
    STAGE = "consent"
    require(attached())
    print("AQS 本机身份登记  |  superadmin  |  DeepSeek Flash · A02")
    print("本次仅把现有 A02 凭据加密安装到本人专属的断网 Docker 卷。")
    print("不授权模型请求、网络传输或费用。不会展示或要求输入 API Key。")
    print("系统公钥指纹", hashlib.sha256(bytes.fromhex(system)).hexdigest()[:24])
    require(input("同意绑定并安装请输入 YES，其他输入取消  ").strip() == "YES")
    STAGE = "authentication"
    accounts = Accounts(root / "accounts.sqlite3")
    result = accounts.login(
        "superadmin", getpass.getpass("请在此窗口验证 8788 工作台的管理员密码（不回显）  ")
    )
    try:
        require(
            result["user"]
            == accounts.resolve(result["token"])
            == {"id": owner, "username": "superadmin", "admin": True}
        )
    finally:
        accounts.logout(result["token"])
    return Ed25519PrivateKey.generate()


def read_user(path):
    ws._check(path)
    return _load(_dpapi_call(path.read_bytes(), protect=False))


def private_write(path, payload):
    publish(path, _dpapi_call(_encode(payload), protect=True))


def transfer(root, owner, meta, vols, system, identity, user, *, current=None):
    global STAGE
    origin = c.origin_digest(meta)
    require(once("empty", vols) == "EMPTY")
    require(once("public", vols, binding(owner, origin)) == system)
    if current is None:

        def current():
            return ws.workspace_binding(root)

    require(current() == meta)
    with channel("sign", vols) as signer:
        with channel("receive", vols) as receiver:
            r = e.plan(
                owner,
                origin,
                meta["base_url"],
                meta["timeout_seconds"],
                meta["max_output_tokens"],
                e.pub(user),
                system,
                receiver(),
            )
            c.verify_origin(r, current)
            require(not identity.exists())
            signer_file = identity.with_name("requester.dpapi")
            private_write(signer_file, {"private": user.private_bytes_raw().hex()})
            check = read_user(signer_file)
            require(
                e.pub(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(check["private"])))
                == e.pub(user)
            )
            private_write(identity, {"registration": r})
            STAGE = "dual-consent"
            supply = e.sign(user, "supply", c.intent(r))
            gate = bytes.fromhex(signer([r, supply.hex()]))
            vault = WorkspaceVault(
                root / "owners" / owner / ".secrets",
                owner,
                LocalModelSecretStore(root / ".secrets"),
            )
            STAGE = "seal"
            pkt = c.seal(
                r,
                grants=(supply, gate),
                current=current,
                provide=lambda: vault.get("role-model-A02"),
            )
            manifest = bytes.fromhex(signer(pkt.hex()))
            require(verify_document(manifest, system, "sealed") == c.installation_manifest(r, pkt))
            c.verify_origin(r, current)
            STAGE = "installation"
            received = receiver([r, [supply.hex(), gate.hex()], manifest.hex(), pkt.hex()])
        observed = once("observe", vols, r)
        require(_encode(received) == _encode(observed))
        c.verify_origin(r, current)
        STAGE = "attestation"
        digest = signer([received, observed])
    require(once("verify", vols, r) == digest)
    c.verify_origin(r, current)
    return digest


def run(action):
    require(action in ("init", "precheck", "bind", "verify"))
    root, owner, meta = local()
    directory = root.parent / "t12-local-enrollment"
    pin = directory / "system.dpapi"
    identity = directory / "owner.dpapi"
    anchor = binding(owner, c.origin_digest(meta))
    if action == "init":
        require(not directory.exists())
        vols = volumes(owner, create=True)
        require(once("empty", vols) == "EMPTY")
        directory.mkdir()
        ws._root(directory)
        system = once("init", vols, anchor)
        require(re.fullmatch("[0-9a-f]{64}", system))
        private_write(pin, {"system": system, "anchor": anchor})
    ws._root(directory)
    vols = volumes(owner, exclusive=action != "verify")
    system = once("public", vols, anchor)
    require(read_user(pin) == {"system": system, "anchor": anchor})
    if action in ("init", "precheck", "bind"):
        require({f.name for f in directory.iterdir()} == {pin.name})
        require(once("empty", vols) == "EMPTY")
        if action != "bind":
            return "SYSTEM_PINNED"
        user = consent(root, owner, system)
        require(local() == (root, owner, meta) and volumes(owner, exclusive=True) == vols)
        digest = transfer(root, owner, meta, vols, system, identity, user)
        private_write(directory / "receipt.dpapi", {"proof": digest})
    record = read_user(identity)
    r = record["registration"]
    require(
        r["keys"]["system"] == system
        and r["account_id"] == owner
        and r["custody"]["origin"] == c.origin_digest(meta)
    )
    ws._check(directory / "requester.dpapi")
    require(read_user(directory / "receipt.dpapi") == {"proof": once("verify", vols, r)})
    require(ws.workspace_binding(root) == meta)
    return "BOUND_AND_VERIFIED"


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2)
        print(
            json.dumps(
                {"result": run(sys.argv[1]), "calls": 0, "fee_limit_minor": 0, "authorized": False}
            )
        )
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - never print account, path or secret material
        print("ENROLLMENT_BLOCKED", STAGE)
        sys.exit(2)
