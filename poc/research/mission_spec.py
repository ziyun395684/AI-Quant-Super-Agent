"""Pure MissionSpec.v33 validation. Classification and flags never grant permission.

Only the service resolves registered references and authorizes actual execution.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path


class MissionSpecError(ValueError):
    """Invalid Mission configuration; messages omit untrusted input values."""


_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def _enum(value: object, choices: tuple[str, ...], name: str) -> None:
    if not isinstance(value, str) or value not in choices:
        raise MissionSpecError(f"invalid {name}")


@dataclass(frozen=True)
class MissionLimits:
    rounds: int
    candidate_count: int
    strategy_trials_per_round: int
    max_compute_runs: int
    model_calls_per_round: int
    tokens_per_round: int
    repair_per_artifact: int
    concurrency: int
    wall_seconds: int
    cost_minor: int

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            minimum = 0 if field.name == "cost_minor" else 1
            if type(value) is not int or value < minimum:
                raise MissionSpecError(f"invalid limits.{field.name}")


@dataclass(frozen=True)
class MissionSpec:
    schema: str
    mission_id: str
    mode: str
    market: str
    periods: tuple[str, ...]
    model_source: str
    data_kind: str
    pool_ref: str
    calendar_ref: str
    clock_policy_ref: str
    execution_ref: str
    evaluation_ref: str
    memory_mode: str
    limits: MissionLimits
    allow_real_transport: bool
    allow_blind: bool
    allow_live_orders: bool

    def __post_init__(self) -> None:
        _enum(self.schema, ("MissionSpec.v33",), "schema")
        _enum(self.mode, ("AUTONOMOUS", "GUIDED", "APPROVAL"), "mode")
        _enum(self.market, ("STOCK", "FUTURES"), "market")
        _enum(
            self.model_source,
            ("NONE", "MOCK", "TEST_TRANSPORT", "LOCAL_REAL", "EXTERNAL_AUTHORIZED"),
            "model_source",
        )
        _enum(self.data_kind, ("SYNTHETIC", "LOCAL_HISTORY", "RESTRICTED_BLIND"), "data_kind")
        _enum(self.memory_mode, ("VALIDATED_PLUS_OWN_PREVIOUS",), "memory_mode")
        if type(self.periods) is not tuple or self.periods != ("1d",):
            raise MissionSpecError("invalid periods: only daily research is currently specified")
        for name in (
            "mission_id",
            "pool_ref",
            "calendar_ref",
            "clock_policy_ref",
            "execution_ref",
            "evaluation_ref",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or _REF.fullmatch(value) is None:
                raise MissionSpecError(f"invalid opaque {name}")
        if type(self.limits) is not MissionLimits:
            raise MissionSpecError("invalid limits")
        for name in ("allow_real_transport", "allow_blind", "allow_live_orders"):
            if type(getattr(self, name)) is not bool:
                raise MissionSpecError(f"invalid {name}")
        if self.allow_live_orders:
            raise MissionSpecError("live orders are forbidden")
        if self.allow_real_transport and self.model_source not in (
            "LOCAL_REAL",
            "EXTERNAL_AUTHORIZED",
        ):
            raise MissionSpecError("non-real model source cannot request real transport")

    def to_dict(self) -> dict:
        """Return a detached JSON-compatible representation."""
        body = asdict(self)
        body["periods"] = list(self.periods)
        return body

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise MissionSpecError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise MissionSpecError("non-finite JSON number")


def parse_mission_spec(raw: str | bytes) -> MissionSpec:
    """Strict JSON input, rejecting duplicates before constructing immutable objects."""
    try:
        body = json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
    except MissionSpecError:
        raise
    except (ValueError, TypeError, RecursionError):
        raise MissionSpecError("invalid Mission JSON") from None
    if not isinstance(body, dict) or set(body) != {field.name for field in fields(MissionSpec)}:
        raise MissionSpecError("Mission must contain exactly the declared fields")
    limits = body["limits"]
    if not isinstance(limits, dict) or set(limits) != {
        field.name for field in fields(MissionLimits)
    }:
        raise MissionSpecError("limits must contain exactly the declared fields")
    if not isinstance(body["periods"], list):
        raise MissionSpecError("periods must be an array")
    body["periods"] = tuple(body["periods"])
    body["limits"] = MissionLimits(**limits)
    return MissionSpec(**body)


def load_mission_spec(path: str | Path) -> MissionSpec:
    """Read the explicitly supplied local configuration file, never any refs in it."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise MissionSpecError("Mission configuration cannot be read") from None
    return parse_mission_spec(raw)
