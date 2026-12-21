"""Shared, dependency-free LAB V1 strategy specification."""

LAB_SPEC: dict[str, object] = {
    "version": "LAB_SPEC_V1",
    "methods": ("MOMENTUM", "REVERSION"),
    "features": ("CLOSE_DELTA", "OPEN_DELTA"),
    "windows": (2, 2),
    "max_training_sessions": 3,
    "default_feature": "CLOSE_DELTA",
}
FEATURE_SEMANTICS = {
    "CLOSE_DELTA": "current close vs previous close",
    "OPEN_DELTA": "current close vs previous open",
}


def strategy_spec_v1() -> dict[str, object]:
    """Return a copy of the single LAB V1 strategy-spec definition."""
    return {**LAB_SPEC}


def validation_bounds(spec: dict[str, object] | None = None) -> dict[str, object]:
    """Derive accepted role values; later frozen protocol versions may override."""
    chosen = LAB_SPEC if spec is None else spec
    low, high = chosen["windows"]
    return {
        "methods": tuple(chosen["methods"]),
        "features": tuple(chosen["features"]),
        "window_min": int(low),
        "window_max": int(high),
        "default_feature": chosen["default_feature"],
    }
