"""Versioned research identity keys shared by LAB missions, roles and strategy code.

Four keys are kept apart on purpose:

* opportunity key - market, pool, symbol and observed session window;
* hypothesis key  - the actual research claim (direction, logic, holding, benchmark,
  falsifier) plus the opportunity key; renamed prose, model IDs and JSON key order do
  not change it, and a method label is not part of it (two permitted methods on the same
  claim stay distinct through the separate ``method`` column);
* strategy digest - canonical executable strategy summary after compilation;
* experiment key  - strategy digest plus the frozen protocol and evidence digest.

All functions are pure and deterministic. Unknown keys are rejected rather than ignored.
"""

from __future__ import annotations

import json
from hashlib import sha256

IDENTITY_VERSION = "RESEARCH_IDENTITY_V1"
LEGACY_INDEX_SCHEMA = "LEGACY_LAB_INDEX_V1"

_OPPORTUNITY_FIELDS = frozenset(
    {
        "schema",
        "market",
        "pool_ref",
        "candidates",
        "as_of",
        "period",
        "feature_refs",
        "regime",
        "quality_flags",
    }
)
_HYPOTHESIS_REQUIRED = ("opportunity", "direction", "logic", "baseline", "falsifier")
_HYPOTHESIS_OPTIONAL = frozenset(
    {"schema", "method", "holding", "parameter_space", "negative_control"}
)
_KEY_FIELDS = frozenset({"opportunity", "hypothesis_key", "strategy_digest", "experiment_key"})


class IdentityRejected(ValueError):
    """A research identity input is malformed or missing a required claim."""


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _digest(domain: str, body: dict) -> str:
    return sha256(
        _canonical({"domain": domain, "version": IDENTITY_VERSION, "body": body})
    ).hexdigest()


def _non_empty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IdentityRejected(f"{label} must be non-empty text")
    return value


def opportunity_key(record: dict) -> str:
    """Bind market, pool version, candidates, period and observed session window."""
    if not isinstance(record, dict):
        raise IdentityRejected("opportunity record must be a mapping")
    record = dict(record)
    if "schema" not in record:
        record["schema"] = IDENTITY_VERSION
    if set(record) != _OPPORTUNITY_FIELDS:
        raise IdentityRejected("opportunity record must carry exactly the declared fields")
    if record["schema"] != IDENTITY_VERSION:
        raise IdentityRejected("opportunity schema mismatch")
    candidates = record["candidates"]
    if (
        not isinstance(candidates, (list, tuple))
        or not candidates
        or any(not isinstance(item, str) or not item for item in candidates)
    ):
        raise IdentityRejected("candidates must be a non-empty list of identifiers")
    flags = record["quality_flags"]
    if not isinstance(flags, (list, tuple)) or any(not isinstance(flag, str) for flag in flags):
        raise IdentityRejected("quality_flags must be a list of strings")
    features = record["feature_refs"]
    if not isinstance(features, (list, tuple)) or any(not isinstance(f, str) for f in features):
        raise IdentityRejected("feature_refs must be a list of strings")
    body = {
        "market": _non_empty(record["market"], "market"),
        "pool_ref": _non_empty(record["pool_ref"], "pool_ref"),
        "candidates": sorted(candidates),
        "as_of": _non_empty(record["as_of"], "as_of"),
        "period": _non_empty(record["period"], "period"),
        "feature_refs": sorted(features),
        "regime": _non_empty(record["regime"], "regime"),
        "quality_flags": sorted(flags),
    }
    return _digest("OPPORTUNITY", body)


def hypothesis_key(claim: dict) -> str:
    """Bind the research claim; ignore titles, model IDs, prose and key order.

    ``method`` is deliberately excluded: on one opportunity the same claim can be tested
    with either permitted method, and the two experiments remain distinct through the
    ``method`` column and the strategy/experiment keys. Unknown fields are rejected.
    """
    if not isinstance(claim, dict):
        raise IdentityRejected("hypothesis must be a mapping")
    missing = [
        name
        for name in _HYPOTHESIS_REQUIRED
        if not isinstance(claim.get(name), str) or not claim[name].strip()
    ]
    if missing:
        raise IdentityRejected("hypothesis is missing required fields: " + ", ".join(missing))
    extra = set(claim) - frozenset(_HYPOTHESIS_REQUIRED) - _HYPOTHESIS_OPTIONAL
    if extra:
        raise IdentityRejected("unknown hypothesis fields: " + ", ".join(sorted(extra)))
    schema = claim.get("schema", IDENTITY_VERSION)
    if schema not in ("HYPOTHESIS_V1", IDENTITY_VERSION):
        raise IdentityRejected("hypothesis schema mismatch")
    holding = claim.get("holding")
    if holding is not None and (type(holding) is not int or holding < 1):
        raise IdentityRejected("hypothesis holding must be a positive integer")
    body = {
        "opportunity": claim["opportunity"],
        "direction": claim["direction"],
        "logic": claim["logic"],
        "baseline": claim["baseline"],
        "falsifier": claim["falsifier"],
    }
    if holding is not None:
        body["holding"] = holding
    parameter_space = claim.get("parameter_space")
    if parameter_space is not None:
        if not isinstance(parameter_space, dict):
            raise IdentityRejected("parameter_space must be a mapping")
        body["parameter_space"] = parameter_space
    control = claim.get("negative_control")
    if control is not None:
        body["negative_control"] = _non_empty(control, "negative_control")
    return _digest("HYPOTHESIS", body)


def strategy_digest(spec_digest: str, compiler: str) -> str:
    """Bind the canonical expression and compiler; IDs and versions are not identity."""
    return _digest(
        "STRATEGY",
        {
            "spec_digest": _non_empty(spec_digest, "spec_digest"),
            "compiler": _non_empty(compiler, "compiler"),
        },
    )


def experiment_key(strategy: str, protocol: dict) -> str:
    """Bind strategy digest and frozen protocol/data/cost/execution references."""
    if not isinstance(protocol, dict):
        raise IdentityRejected("protocol must be a mapping")
    fields = ("data_ref", "cost_ref", "execution_ref")
    if any(not isinstance(protocol.get(name), str) or not protocol[name] for name in fields):
        raise IdentityRejected("protocol must carry data_ref, cost_ref and execution_ref")
    if isinstance(strategy, dict):
        strategy = strategy_digest(strategy.get("spec_digest"), strategy.get("compiler"))
    return _digest(
        "EXPERIMENT",
        {
            "strategy_digest": _non_empty(strategy, "strategy_digest"),
            "data_ref": protocol["data_ref"],
            "cost_ref": protocol["cost_ref"],
            "execution_ref": protocol["execution_ref"],
        },
    )


def canonical_keys(keys: object) -> dict[str, str | None]:
    """Validate a stored four-key mapping (strategy/experiment may still be null)."""
    if not isinstance(keys, dict) or set(keys) != _KEY_FIELDS:
        raise IdentityRejected("research keys must carry exactly the four declared fields")
    for name in ("opportunity", "hypothesis_key"):
        if not isinstance(keys[name], str) or len(keys[name]) != 64:
            raise IdentityRejected(f"{name} must be a SHA-256 hex digest")
    for name in ("strategy_digest", "experiment_key"):
        if keys[name] is not None and (not isinstance(keys[name], str) or len(keys[name]) != 64):
            raise IdentityRejected(f"{name} must be null or a SHA-256 hex digest")
    return dict(keys)


def legacy_research_identity(row: dict) -> dict:
    """Read-only mapping of a legacy aqs_lab_selection row to the four keys.

    The legacy ``fingerprint`` was written before A02 decided the method and is never
    re-signed into a new identity: it is kept as evidence of the old row only.
    """
    if not isinstance(row, dict):
        raise IdentityRejected("legacy row must be a mapping")
    opportunity = {
        "schema": IDENTITY_VERSION,
        "market": "STOCK",
        "pool_ref": "LEGACY_LAB_POOL_V1",
        "candidates": [_non_empty(row.get("symbol"), "legacy symbol")],
        "as_of": _non_empty(row.get("as_of"), "legacy as_of"),
        "period": _non_empty(row.get("period", "1d"), "legacy period"),
        "feature_refs": [],
        "regime": row.get("reason", "LEGACY"),
        "quality_flags": ["LEGACY_ROW"],
    }
    opp = opportunity_key(opportunity)
    mapped = False
    claim = row.get("claim")
    if isinstance(claim, dict):
        hypothesis = hypothesis_key({**claim, "opportunity": opp})
        mapped = True
    else:
        hypothesis = None
    return {
        "schema": LEGACY_INDEX_SCHEMA,
        "read_only": True,
        "mapped": mapped,
        "re_signed": False,
        "legacy_fingerprint": row.get("fingerprint"),
        "keys": {
            "opportunity": opp,
            "hypothesis_key": hypothesis,
            "strategy_digest": None,
            "experiment_key": None,
        },
    }
