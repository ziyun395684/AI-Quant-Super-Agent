"""Local access for the one foreground Windows operator, never a workspace server."""

import os
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_registration import require
from poc.model_gateway.x02_signatures import verify_document

_current = threading.local()


def _operator(root):
    return (
        sys.flags.isolated
        and not sys.flags.optimize
        and sys.argv[1:] == (["workspace"] if hasattr(_current, "job") else ["run"])
        and Path(sys.argv[0]).resolve(strict=True) == Path(__file__).with_name("t12_operator.py")
        and root == Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev"
    )


@contextmanager
def registered(root, owner, requester):
    """Entered only after checking the installation, Windows user and workspace owner."""
    require(not hasattr(_current, "account"))
    _current.account = root, owner, requester
    try:
        require(can_inspect(root, owner))
        yield
    finally:
        del _current.account


def can_inspect(root, owner):
    account = getattr(_current, "account", None)
    if account is None:
        return False
    from scripts import t12_request_consent

    return (
        owner is not None
        and (root, owner) == account[:2]
        and os.name == "nt"
        and _operator(root)
        and os.getenv("AQS_PROFILE") == "CONTROLLED_HOST"
        and not any(
            k in os.environ
            for k in (
                "LAB_OFFLINE",
                "AQS_V33_LAB_HOST",
                "AQS_T12_LAB_VERIFY",
                "DOCKER_HOST",
                "DOCKER_CONTEXT",
                "SSLKEYLOGFILE",
            )
        )
        and (hasattr(_current, "job") or t12_request_consent._attached())
    )


@contextmanager
def delegated(root, ticket):
    """Consume the server-side owner intent exactly once in the isolated worker."""
    from poc.dashboard.workspace_verification import claim

    require(not hasattr(_current, "job") and sys.argv[1:] == ["workspace"])
    require(sys.flags.isolated and not sys.flags.optimize and not sys.stdin.isatty())
    job = claim(root, ticket)
    _current.job = job
    try:
        yield job
    finally:
        del _current.job


def workspace_consent(root, owner, plan):
    job = getattr(_current, "job", None)
    if job is None:
        return False
    from poc.dashboard.workspace_verification import ensure_current

    r = plan["registry"]
    require(can_inspect(root, owner) and owner == job["owner"] == r["account_id"])
    require(r["custody"]["origin"] == job["origin"] and "verification_tokens" in r)
    require(0 < r["limit_fen"] <= job["limitFen"] and r["model"] == "deepseek-flash")
    require(r["keys"]["requester"] == _current.account[2])
    ensure_current(root, job)
    return True


@contextmanager
def signed(root, owner, draft, request, requester):
    """Only the verified requester signature can advance the operator to this scope."""
    require(not hasattr(_current, "signed"))
    require(_encode(verify_document(request, requester, "request")) == _encode(draft))
    _current.signed = root, owner, draft["run"], requester
    try:
        yield
    finally:
        del _current.signed


def require_signed(root, owner, run, source):
    require(
        source == "CONTROLLED_HOST"
        and can_inspect(root, owner)
        and getattr(_current, "signed", None) == (root, owner, run, _current.account[2])
    )
