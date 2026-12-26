"""Allow metadata inspection only in this isolated local operator after device binding."""

import os
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from poc.research.t18_protocol import require

_account = ContextVar("t18_registered", default=None)


def isolated(root):
    args = sys.argv[1:]
    return (
        os.name == "nt"
        and sys.flags.isolated
        and not sys.flags.optimize
        and Path(sys.argv[0]).resolve()
        in {
            Path(__file__).with_name(k)
            for k in ("t18_stock.py", "t28_research.py", "t35_stock.py", "t40_futures.py")
        }
        and (
            args in (["check"], ["plan"])
            or (len(args) == 2 and args[0] == "run" and re.fullmatch("[0-9a-f]{64}", args[1]))
        )
        and root == Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev"
        and os.getenv("AQS_PROFILE") == "CONTROLLED_HOST"
        and not any(
            k in os.environ
            for k in (
                "AQS_T12_RELAY",
                "AQS_T12_LAB_VERIFY",
                "LAB_OFFLINE",
                "AQS_V33_LAB_HOST",
                "SSLKEYLOGFILE",
                "SSL_CERT_FILE",
                "SSL_CERT_DIR",
                "PYTHONINSPECT",
            )
        )
    )


def can_inspect(root, owner):
    return owner is not None and _account.get() == (root, owner) and isolated(root)


@contextmanager
def registered(root):
    from scripts import t12_operator as op

    require(isolated(root) and _account.get() is None, "operator")
    owner, pins, proof = op._owner(root)
    folder = op._active_folder(root.parent)
    op.ws._root(folder)
    registration = op.ui.read_user(folder / "deployment.dpapi")
    anchor = registration["anchor"]
    require(
        registration["owner"] == owner
        and registration["device"] == op.consent._windows_user()
        and registration["host"] == op.HOST
        and registration["issuer"] == op.ISSUER
        and anchor == op._anchor(proof, anchor["requester"]),
        "installation",
    )
    token = _account.set((root, owner))
    try:
        op._verify_binding(root, owner, pins)
        yield owner
    finally:
        _account.reset(token)
