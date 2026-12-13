from datetime import UTC, datetime, timedelta
from decimal import Decimal
from dataclasses import replace

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder
from poc.replay.synthetic_ohlcv_plan import FrozenMatchingPlan

NOW = datetime(2026, 1, 2, tzinfo=UTC)
RUN = "a"*32


def setup(tmp_path):
    plan = FrozenMatchingPlan(tmp_path / "plan.sqlite")
    bar = SyntheticBar("SYN_A", NOW, NOW, Decimal("10"), Decimal("11"), Decimal("9"), Decimal("10"), 100)
    item = FrozenOHLCV(1, NOW, NOW, bar, Decimal(".1"))
    entries = ((plan.store.save(item), NOW),)
    order = SyntheticLimitOrder(RUN, 1, "SYN_A", "BUY", 2, Decimal("10"), NOW-timedelta(minutes=1))
    return plan, entries, order


def test_frozen_matching_is_reproducible_after_restart(tmp_path):
    plan, entries, order = setup(tmp_path)
    digest = plan.freeze(RUN, entries, fee_rate=Decimal(".001"))
    fill = plan.match(RUN, 1, order)
    reopened = FrozenMatchingPlan(plan.database)
    assert reopened.freeze(RUN, entries, fee_rate=Decimal(".001")) == digest
    assert reopened.match(RUN, 1, order) == fill
    assert fill.fee == Decimal(".02")


def test_fee_change_rejected(tmp_path):
    plan, entries, order = setup(tmp_path)
    plan.freeze(RUN, entries, fee_rate=Decimal(".001"))
    with pytest.raises(ValueError, match="frozen differently"):
        plan.freeze(RUN, entries, fee_rate=Decimal(".002"))


def test_wrong_run_and_sequence_rejected(tmp_path):
    plan, entries, order = setup(tmp_path)
    plan.freeze(RUN, entries, fee_rate=Decimal(".001"))
    with pytest.raises(ValueError, match="run mismatch"):
        plan.match(RUN, 1, replace(order, run_id="b"*32))
    with pytest.raises(ValueError, match="sequence"):
        plan.match(RUN, 2, order)


def test_duplicate_bar_rejected(tmp_path):
    plan, entries, order = setup(tmp_path)
    with pytest.raises(ValueError, match="duplicate"):
        plan.freeze(RUN, entries+entries, fee_rate=Decimal(".001"))
