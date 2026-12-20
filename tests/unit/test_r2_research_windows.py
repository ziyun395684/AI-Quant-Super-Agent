from datetime import UTC, datetime, timedelta

import pytest

from poc.data.research_windows import validate_research_windows


def test_gap_uses_authorized_trading_sessions_not_calendar_days():
    friday = datetime(2026, 1, 9, 7, tzinfo=UTC)
    calendar = tuple(friday + timedelta(days=n) for n in (0, 3, 4, 5))
    train = calendar[:1]
    with pytest.raises(ValueError, match="overlaps OOS"):
        validate_research_windows(calendar, train, calendar[1:], label_horizon=1, embargo=0)
    with pytest.raises(ValueError, match="overlaps OOS"):
        validate_research_windows(calendar, train, calendar[2:], label_horizon=1, embargo=1)
    validate_research_windows(calendar, train, calendar[3:], label_horizon=1, embargo=1)
    with pytest.raises(ValueError, match="unauthorized session"):
        validate_research_windows(
            calendar, train, (friday + timedelta(days=6),), label_horizon=1, embargo=0
        )


@pytest.mark.parametrize("horizon,embargo", [(True, 0), (0, 0), (1, -1)])
def test_rejects_invalid_policy(horizon, embargo):
    with pytest.raises(ValueError, match="invalid label horizon or embargo"):
        validate_research_windows((), (), (), label_horizon=horizon, embargo=embargo)


def test_rejects_naive_or_duplicate_sessions():
    day = datetime(2026, 1, 9, 7, tzinfo=UTC)
    for calendar in ((day, day), (day.replace(tzinfo=None),)):
        with pytest.raises(ValueError, match="strictly increasing"):
            validate_research_windows(calendar, (day,), (day,), label_horizon=1, embargo=0)
