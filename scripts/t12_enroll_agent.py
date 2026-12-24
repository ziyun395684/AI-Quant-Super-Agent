"""One-purpose offline workers. Separate control, recipient and read-only observer."""

from __future__ import annotations

import os
import re
import socket
import stat
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_registration import Layout, require
from poc.model_gateway.x02_signatures import verify_document

AUTH = Path("/authority")
REG = Path("/etc/aqs-t12")
DATA = Path("/data")
SECRET = AUTH / "identity"
PROOF = REG / "enrollment.json"


def binding(owner, origin):
    require(re.fullmatch("[a-f0-9]{32}", owner) and re.fullmatch("[a-f0-9]{64}", origin))
    return c.digest(_encode(["AQS.T12.LocalBinding.1", owner, origin]))


def check_plan(r, key, anchor):
    e.validate(r)
    require(r["keys"]["system"] == e.pub(key))
    require(binding(r["account_id"], r["custody"]["origin"]) == anchor)


def publish(path, raw):
    with path.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def get():
    raw = sys.stdin.buffer.readline(65537)
    require(0 < len(raw) <= 65536 and raw.endswith(b"\n"))
    return _load(raw)


def send(data):
    sys.stdout.buffer.write(_encode(data) + b"\n")
    sys.stdout.buffer.flush()


def mount(path, writable, owner, mode):
    info = path.stat()
    require(path.is_mount() and not path.is_symlink())
    require(bool(os.statvfs(path).f_flag & os.ST_RDONLY) != writable)
    require(info.st_uid == owner and stat.S_IMODE(info.st_mode) == mode)


def authority(action):
    require(os.geteuid() == 0 and not DATA.is_mount())
    require(AUTH.is_mount() and not AUTH.is_symlink() and AUTH.stat().st_uid == 0)
    if action == "init":
        require(not any(AUTH.iterdir()) and not REG.is_mount())
        AUTH.chmod(0o700)
        mount(AUTH, True, 0, 0o700)
        anchor = get()
        require(re.fullmatch("[0-9a-f]{64}", anchor))
        key = Ed25519PrivateKey.generate()
        publish(SECRET, _encode([anchor, key.private_bytes_raw().hex()]))
        send(e.pub(key))
        return
    mount(AUTH, action == "sign", 0, 0o700)
    require(SECRET.lstat().st_nlink == 1 and SECRET.is_file() and not SECRET.is_symlink())
    require(stat.S_IMODE(SECRET.stat().st_mode) == 0o600 and SECRET.stat().st_uid == 0)
    anchor, raw = _load(SECRET.read_bytes())
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(raw))
    if action == "public":
        require(get() == anchor)
        send(e.pub(key))
        return
    mount(REG, True, 0, 0o750)
    require(REG.stat().st_gid == os.getegid() == 10001 and not any(REG.iterdir()))
    require({f.name for f in AUTH.iterdir()} == {SECRET.name})
    r, user_hex = get()
    check_plan(r, key, anchor)
    body = e.validate(r)
    user = bytes.fromhex(user_hex)
    require(_encode(verify_document(user, r["keys"]["requester"], "supply")) == _encode(body))
    # Reserve only after owner signature. Never silently clear a failed or ambiguous install.
    publish(AUTH / "reserved", _encode(body))
    gate = e.sign(key, "supply_gate", body)
    send(gate.hex())
    packet = bytes.fromhex(get())
    manifest = e.sign(key, "sealed", c.installation_manifest(r, packet))
    send(manifest.hex())
    received, observed = get()
    require(_encode(received) == _encode(observed))
    require(set(received) == set(body) | {"generation", "master_generation"})
    require(
        all(
            re.fullmatch("[a-f0-9]{64}", received[k]) and int(received[k], 16)
            for k in ("generation", "master_generation")
        )
    )
    require(_encode({k: received[k] for k in body}) == _encode(e.validate(r)))
    installed = e.sign(key, "installed", received)
    record = e.bundle(r, (user, gate), manifest, installed)
    publish(PROOF, _encode(record))
    PROOF.chmod(0o640)
    send(c.digest(_encode(record)))


def account(action):
    require(os.geteuid() == 10001 and not AUTH.is_mount())
    mount(DATA, action == "receive", 10001, 0o700)
    if action == "receive":
        require(not REG.is_mount() and not any(DATA.iterdir()))
        key = X25519PrivateKey.generate()
        send(e.pub(key))
        r, grants, manifest, pkt = get()
        e.validate(r)
        body = c.install(
            DATA,
            r,
            bytes.fromhex(pkt),
            recipient=key,
            grants=tuple(bytes.fromhex(item) for item in grants),
            manifest=bytes.fromhex(manifest),
        )
        send(body)
        return
    if action == "empty":
        mount(REG, False, 0, 0o750)
        require(not any(DATA.iterdir()) and not any(REG.iterdir()))
        send("EMPTY")
        return
    r = get()
    if action == "observe":
        e.validate(r)
        require(not REG.is_mount())
        Layout(REG / "registry.json", DATA, REG, REG, False)._check_account_mount(r["account_id"])
        send(c._installed(DATA, r))
        return
    mount(REG, False, 0, 0o750)
    require({p.name for p in REG.iterdir()} == {PROOF.name})
    info = PROOF.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    require(stat.S_IMODE(info.st_mode) == 0o640 and info.st_size <= 65536)
    record = _load(PROOF.read_bytes())
    e.verify(DATA, r, record)
    Layout(REG / "registry.json", DATA, REG, REG, False)._check_account_mount(r["account_id"])
    send(c.digest(_encode(record)))


def main():
    os.umask(0o077)
    require(
        len(sys.argv) == 2 and os.name == "posix" and os.getenv("AQS_PROFILE") == "T12_INSTALL_ONLY"
    )
    require(not os.getenv("LAB_OFFLINE") and not os.getenv("AQS_V33_LAB_HOST"))
    require(
        [n for _, n in socket.if_nameindex()] == ["lo"] and os.statvfs("/").f_flag & os.ST_RDONLY
    )
    require(not Path("/var/run/docker.sock").exists())
    action = sys.argv[1]
    if action in ("init", "sign", "public"):
        authority(action)
    else:
        require(action in ("receive", "empty", "observe", "verify"))
        account(action)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - do not return data via errors
        sys.exit(2)
