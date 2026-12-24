"""Linux-only Ed25519 verification for the isolated T12 rehearsal image."""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager

from poc.model_gateway._x02_loopback import offline

# RFC 8410 SubjectPublicKeyInfo for Ed25519, followed by the raw 32-byte public key.
_SPKI = bytes.fromhex("302a300506032b6570032100")


def enabled() -> bool:
    return sys.platform == "linux" and os.getenv("AQS_T12_LAB_VERIFY") == "openssl" and offline()


@contextmanager
def _fd(data: bytes):
    # Ed25519 one-shot verification needs a seekable message of known length.
    fd = os.memfd_create("aqs-t12")
    try:
        if os.write(fd, data) != len(data):
            raise OSError
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


def verify(key: bytes, signature: bytes, message: bytes) -> None:
    if not enabled() or len(key) != 32 or len(signature) != 64:
        raise ValueError
    try:
        with _fd(_SPKI + key) as pub, _fd(signature) as sig, _fd(message) as msg:
            subprocess.run(
                [
                    "/usr/bin/openssl",
                    "pkeyutl",
                    "-verify",
                    "-pubin",
                    "-keyform",
                    "DER",
                    "-inkey",
                    f"/proc/self/fd/{pub}",
                    "-sigfile",
                    f"/proc/self/fd/{sig}",
                    "-rawin",
                    "-in",
                    f"/proc/self/fd/{msg}",
                ],
                env={"OPENSSL_CONF": "/dev/null"},
                pass_fds=(pub, sig, msg),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=3,
            )
    except (OSError, subprocess.SubprocessError, AttributeError):
        raise ValueError from None
