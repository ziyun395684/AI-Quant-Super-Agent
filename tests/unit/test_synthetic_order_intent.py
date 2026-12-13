"""Validation tests with no dependency on the separate control implementation."""

from dataclasses import replace

import pytest

from poc.replay.simulated_order_journal import SyntheticOrderIntent


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("run_id", "fake"),
        ("ordinal", 0),
        ("ordinal", True),
        ("instrument", "600519"),
        ("instrument", "SYN_A\n"),
        ("side", "HOLD"),
        ("quantity_lots", -1),
        ("quantity_lots", 2**31),
        ("limit_ticks", 10.5),
    ),
)
def test_malformed_or_non_synthetic_intents_are_rejected(field, value):
    intent = SyntheticOrderIntent("a" * 32, 1, "SYN_ALPHA", "BUY", 1, 11)
    with pytest.raises(ValueError, match="invalid synthetic order intent"):
        replace(intent, **{field: value})
