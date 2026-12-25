"""Workspace side of an independent Host.2 readiness issuer, with no HTTP or key access."""

from collections.abc import Callable
from pathlib import Path
from sqlite3 import Error as DatabaseError

from poc.dashboard.model_access import Access, _balance
from poc.dashboard.workspace_console import _account_run_root, _safe
from poc.dashboard.workspace_library import Library
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_execution_review import ReviewWindow, review_frozen
from poc.model_gateway.x02_registration import require
from poc.model_gateway.x02_signatures import verify_document
from scripts.t12_workspace_precheck import account_binding


def _check_hold(access, plan, owner):
    """Reject a concurrent pause, configuration edit, unknown spend or early receipt."""
    registry = plan["registry"]
    month = dict(plan["request"]["scopes"])["global_monthly"]
    with access.library.transaction() as db:
        hold = db.execute(
            """SELECT a.monthFen FROM personal_model_holds h
            JOIN personal_model_access a ON a.owner=h.owner AND a.version=h.version
            WHERE h.run=? AND h.owner=? AND h.fen=? AND h.month=?
            AND a.origin=? AND a.state='INSTALLED' AND a.binding IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM model_usage u WHERE u.eventId=h.run)""",
            (
                plan["run"],
                owner,
                registry["limit_fen"],
                month,
                registry["custody"]["origin"],
            ),
        ).fetchone()
        require(hold and hold["monthFen"] > 0)
        balance = _balance(
            db,
            owner,
            hold["monthFen"],
            month,
            functional="verification_tokens" in registry,
            active_run=plan["run"],
        )
        require(
            balance["usedFen"] is not None
            and balance["usedFen"] + balance["heldFen"] <= hold["monthFen"]
        )


def issue_readiness(
    root: Path,
    plan: dict,
    pending: dict,
    request: bytes,
    observations: dict,
    *,
    owner: str,
    trusted_registry: dict,
    installation: bytes,
    window: ReviewWindow,
    remaining_fen: int,
    sign_readiness: Callable[[dict], bytes],
) -> bytes:
    """Only for a protected runner with pinned inputs and independently obtained checks.

    The sole external operation signs readiness digests, never raw observations.
    A failure after reservation leaves the hold untouched. Only receive_delivery
    against the approved plan reconciles it. This entry cannot approve or dispatch.
    """
    try:
        require(callable(sign_readiness) and owner == trusted_registry["account_id"])
        root = _account_run_root(root, owner, plan["run"], trusted_registry["source"])
        _safe(root, True)
        for name in ("accounts.sqlite3", "library.sqlite3"):
            _safe(root / name, False)
        frozen = _encode((plan, pending))
        system = trusted_registry["keys"]["system"]

        def review():
            require(_encode((plan, pending)) == frozen)
            review_frozen(
                plan,
                registry=trusted_registry,
                installation=installation,
                window=window,
                current_origin=lambda: account_binding(root, owner),
                remaining_fen=remaining_fen,
            )

        review()
        access = Access(root, Library(root / "library.sqlite3"))
        payload = access.prepare_readiness(
            plan,
            pending,
            request,
            observations,
            trusted_registry=trusted_registry,
            installation=installation,
            window=window,
        )
        expected = _encode(payload)
        _check_hold(access, plan, owner)
        require(_encode((plan, pending)) == frozen)
        # No database lock is held across this boundary. Never retry the signer.
        try:
            signed = sign_readiness(payload)
        except Exception:  # noqa: BLE001 - external signer errors may contain protected data
            raise CallRejected("independent signer unavailable") from None
        require(_encode(verify_document(signed, system, "readiness")) == expected)
        review()
        _check_hold(access, plan, owner)
        return signed
    except (
        CallRejected,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        OverflowError,
        RecursionError,
        DatabaseError,
    ):
        raise CallRejected("independent readiness unavailable") from None
