"""Validate ordered historical research windows against a trusted session calendar."""

from datetime import datetime, time
from itertools import pairwise

from poc.data.local_daily import SHANGHAI

STOCK_SESSION_BASIS = "STOCK/1d/UTC+08:00/15:00"


def stock_close(value: datetime) -> datetime:
    """Bind every host session and exclusion to the same A-share close."""
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError("stock session must be timezone-aware")
    close = value.astimezone(SHANGHAI)
    if close.time() != time(15):
        raise ValueError("expected a stock close at 15:00 UTC+08:00")
    return close


def outer_windows(
    days: tuple[datetime, ...],
    *,
    train: int,
    validation: int,
    outer: int,
    holding: int,
    embargo: int,
    comparison: tuple[datetime, ...] = (),
    g6: tuple[datetime, ...] = (),
) -> tuple[dict[str, tuple[datetime, ...]], ...]:
    """Partition a trusted synthetic stock calendar without recycling an exposed day.

    The host supplies complete development sessions. Optional comparison and G6
    bounds are exclusion metadata only, ordered after development. Neither their
    observations nor their timestamps enter the returned plan. Count gaps in
    trading sessions, including between the last score and the next refit.
    """
    prior = None
    for block in (days, comparison, g6):
        if type(block) is not tuple:
            raise ValueError("frozen sessions must be a tuple")
        for day in block:
            if type(day) is not datetime or day.utcoffset() is None:
                raise ValueError("daily close must be timezone-aware")
            stock_close(day)
            if prior is not None and (
                day.tzinfo != prior.tzinfo
                or day.time() != prior.time()
                or day.date() <= prior.date()
                or day <= prior
            ):
                raise ValueError("daily sessions are misaligned or overlap reserved windows")
            prior = day

    return partition_sessions(
        days, train=train, validation=validation, outer=outer, holding=holding, embargo=embargo
    )


def partition_sessions(
    days: tuple, *, train: int, validation: int, outer: int, holding: int, embargo: int
) -> tuple[dict[str, tuple], ...]:
    """Split only after the market adapter has verified the full trading calendar."""
    if (
        any(type(value) is not int for value in (train, validation, outer, holding, embargo))
        or holding < 1
        or embargo < 0
        or min(train, validation, outer) < 2 + 1 + holding
    ):
        raise ValueError("invalid split or insufficient room for next-close holding")
    gap = holding + embargo
    span = train + validation + outer + 2 * gap
    result = []
    for start in range(0, len(days) - span + 1, span + gap):
        valid_start = start + train + gap
        score_start = valid_start + validation + gap
        result.append(
            {
                "train": days[start : start + train],
                "validation": days[valid_start : valid_start + validation],
                "outer": days[score_start : score_start + outer],
            }
        )
    return tuple(result)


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


def validate_scan_sessions(
    calendar: tuple[datetime, ...],
    sessions: tuple[datetime, ...],
    *,
    as_of: datetime,
    max_sessions: int = 24,
) -> None:
    """Keep a stock-scan window bounded and inside the frozen visible calendar.

    Blind/OOS sessions are separate permissions; a caller that only has a scan
    grant cannot pass them because they are outside its visible calendar/cutoff.
    """
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("scan cutoff must be timezone-aware")
    if type(max_sessions) is not int or not 3 <= max_sessions <= 24:
        raise ValueError("invalid LAB session limit")
    if type(calendar) is not tuple or not calendar:
        raise ValueError("frozen calendar must be a nonempty tuple")
    if type(sessions) is not tuple or not 3 <= len(sessions) <= max_sessions:
        raise ValueError("scan requires 3..max_sessions ordered sessions")
    for window in (calendar, sessions):
        if any(not isinstance(day, datetime) or day.utcoffset() is None for day in window):
            raise ValueError("sessions must be timezone-aware")
        if any(left >= right for left, right in pairwise(window)):
            raise ValueError("sessions must be strictly increasing")
    positions = {day: index for index, day in enumerate(calendar)}
    if any(day not in positions for day in sessions):
        raise ValueError("scan window contains an unauthorized session")
    if sessions[-1] > as_of:
        raise ValueError("scan window is newer than the decision cutoff")
