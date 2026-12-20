"""Validate ordered historical research windows against a trusted session calendar."""

from datetime import datetime
from itertools import pairwise


def validate_research_windows(
    calendar: tuple[datetime, ...],
    train: tuple[datetime, ...],
    oos: tuple[datetime, ...],
    *,
    label_horizon: int,
    embargo: int,
) -> None:
    """Reject any split needing more purging; never silently change frozen inputs.

    A label from the last training session matures ``label_horizon`` sessions
    later. At least ``embargo`` unused sessions must follow that maturity before
    the first OOS observation. The calendar is host-supplied, not inferred from
    rows that might be missing or suspended. This API does not accept blind data.
    """
    if (
        type(label_horizon) is not int
        or label_horizon < 1
        or type(embargo) is not int
        or embargo < 0
    ):
        raise ValueError("invalid label horizon or embargo")
    for window in (calendar, train, oos):
        if (
            not window
            or any(not isinstance(day, datetime) or day.utcoffset() is None for day in window)
            or any(left >= right for left, right in pairwise(window))
        ):
            raise ValueError("sessions must be timezone-aware and strictly increasing")
    positions = {day: index for index, day in enumerate(calendar)}
    if any(day not in positions for window in (train, oos) for day in window):
        raise ValueError("research window contains an unauthorized session")
    if positions[oos[0]] - positions[train[-1]] <= label_horizon + embargo:
        raise ValueError("label horizon or embargo overlaps OOS")
