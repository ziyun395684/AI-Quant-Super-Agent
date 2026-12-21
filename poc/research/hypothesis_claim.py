"""Versioned hypothesis claim derived from a draft (claim as data, not prose).

The LAB claim is the research content behind a draft: what direction it asserts, on
which prior information, with which holding, benchmark and falsifier. Its normalized
form is exactly what :func:`poc.research.research_identity.hypothesis_key` hashes, so
renaming prose, swapping IDs or reordering JSON never yields a new research key.
"""

from __future__ import annotations

from poc.research.lab_spec import LAB_SPEC
from poc.research.research_identity import IdentityRejected

_METHODS = tuple(LAB_SPEC["methods"])

LOGIC_BY_METHOD = {
    "MOMENTUM": "trend continuation: close change versus prior reference persists",
    "REVERSION": "mean reversion: close change versus prior reference reverts",
}
DIRECTION_BY_METHOD = {"MOMENTUM": "LONG", "REVERSION": "LONG_OR_FLAT"}
SIGNAL_BY_METHOD = {
    "MOMENTUM": "follow current close versus permitted prior reference",
    "REVERSION": "fade current close versus permitted prior reference",
}


def claim_from_draft(draft: dict) -> dict:
    """Canonical claim of a frozen draft; keeps the queued opportunity key when present."""
    if not isinstance(draft, dict):
        raise IdentityRejected("draft must be a mapping")
    method = draft.get("method")
    if method not in _METHODS:
        raise IdentityRejected("draft method is not a permitted method")
    falsified = draft.get("falsified_if")
    if not isinstance(falsified, str) or not falsified.strip():
        raise IdentityRejected("draft has no falsifier")
    stored = draft.get("claim")
    opportunity = (
        stored.get("opportunity")
        if isinstance(stored, dict) and stored.get("opportunity")
        else draft.get("opportunity")
    )
    return {
        "opportunity": opportunity,
        "direction": DIRECTION_BY_METHOD[method],
        "logic": LOGIC_BY_METHOD[method],
        "holding": draft.get("max_holding_sessions", draft.get("horizon")),
        "baseline": draft.get("baseline"),
        "falsifier": falsified,
        "method": method,
    }
