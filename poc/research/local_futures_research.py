"""Register and run one local futures close fixture over TDX daily bars.

This is the futures analogue of ``local_daily_experiment``: parsed Tongdaxin
main-continuous bars become point-in-time close snapshots, one M06 protocol and
attempt are frozen in the local register, and the existing fixed-threshold close
fixture runs over them. Main-continuous bars are spliced without rollover
adjustment, and contract multiplier, tick size, margin and night-session rules
are not modelled; the result is a local research fixture outcome only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.synthetic_close_accounting import (
    CloseStep,
    FixedThreshold,
    FixtureResult,
    accounts_at_next_close,
)
from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.data.tdx_futures_daily import TdxFuturesSeries
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

FUTURES_EVIDENCE_FORMAT = "aqs-local-futures-close-experiment-v1"
FUTURES_PARAMS_FORMAT = "aqs-local-futures-close-params-v1"
_POINT_SYMBOL = re.compile(r"SYNTH-[A-Z0-9]{1,16}")


class LocalFuturesResearchRejected(ValueError):
    """The futures series or window cannot be frozen and registered without guessing."""


@dataclass(frozen=True, slots=True)
class FuturesExperimentResult:
    outcome: AttemptOutcome
    evidence_digest: str | None
    config: FixedThreshold
    contract: str
    exchange: str
    symbol: str
    bar_count: int
    first_day: date
    last_day: date
    total_return: Fraction | None
    max_drawdown: Fraction | None
    total_fees: int | None


def _ref(label: str, payload: bytes) -> str:
    return sha256(label.encode("ascii") + b"\0" + payload).hexdigest()


def _close_ticks(price: Decimal) -> int:
    scaled = price * 100
    if scaled != scaled.to_integral_value():
        raise LocalFuturesResearchRejected("futures close is not on a one-cent tick")
    return int(scaled)


def _moment(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 15, 0, tzinfo=SHANGHAI)


def _aware(value: object, name: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise LocalFuturesResearchRejected(f"timezone-aware {name} required")
    return value


def _parameters(
    series: TdxFuturesSeries,
    config: FixedThreshold,
    start: datetime | None,
    end: datetime | None,
) -> bytes:
    return json.dumps(
        [
            FUTURES_PARAMS_FORMAT,
            series.contract,
            series.sha256,
            config.initial_cash,
            config.threshold_ticks,
            config.fee_per_change,
            start.isoformat() if start is not None else None,
            end.isoformat() if end is not None else None,
        ],
        separators=(",", ":"),
    ).encode("ascii")


def futures_result_evidence(result: FixtureResult, *, contract: str, source_sha256: str) -> bytes:
    """Canonical ASCII evidence payload for one futures fixture result."""
    return json.dumps(
        [
            FUTURES_EVIDENCE_FORMAT,
            contract,
            source_sha256,
            result.dataset_version,
            [
                result.config.initial_cash,
                result.config.threshold_ticks,
                result.config.fee_per_change,
            ],
            [
                [
                    point.key.symbol,
                    point.key.event_time.isoformat(timespec="microseconds"),
                    point.close_ticks,
                    point.units,
                    point.trade_units,
                    point.fee,
                    point.cash,
                    point.equity,
                ]
                for point in result.points
            ],
            result.total_fees,
            [result.total_return.numerator, result.total_return.denominator],
            [result.max_drawdown.numerator, result.max_drawdown.denominator],
        ],
        separators=(",", ":"),
    ).encode("ascii")


def run_registered_futures_experiment(
    series: TdxFuturesSeries,
    *,
    register_path: Path,
    protocol_id: str,
    attempt_id: str,
    config: FixedThreshold,
    start: datetime | None = None,
    end: datetime | None = None,
) -> FuturesExperimentResult:
    """Freeze, register, run and record one futures attempt in the local ledger."""
    if not isinstance(series, TdxFuturesSeries):
        raise LocalFuturesResearchRejected("typed TDX futures series required")
    if not isinstance(config, FixedThreshold):
        raise LocalFuturesResearchRejected("typed FixedThreshold config required")
    path = Path(register_path)
    started_window = _aware(start, "start")
    ended_window = _aware(end, "end")
    selected = tuple(
        (bar, _moment(bar.trading_day))
        for bar in series.bars
        if (started_window is None or _moment(bar.trading_day) >= started_window)
        and (ended_window is None or _moment(bar.trading_day) <= ended_window)
    )
    if len(selected) < 2:
        raise LocalFuturesResearchRejected("at least two trading days are required")
    symbol = f"SYNTH-{series.market_code}{series.symbol}"
    if _POINT_SYMBOL.fullmatch(symbol) is None:
        raise LocalFuturesResearchRejected("contract symbol is not a valid fixture point symbol")
    rows: list[CloseRevision] = []
    schedule: list[tuple[PointKey, datetime]] = []
    for bar, moment in selected:
        key = PointKey(symbol, moment)
        rows.append(
            CloseRevision(
                key,
                moment,
                moment,
                _close_ticks(bar.close),
            )
        )
        schedule.append((key, moment))
    version = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(tuple(rows)),))
    registered_at = selected[-1][1]
    store = SyntheticSnapshotStore(path)
    steps = [
        CloseStep(moment, store.save(version.freeze((key,), as_of=moment)))
        for key, moment in schedule
    ]
    parameters = _parameters(series, config, started_window, ended_window)
    protocol = FrozenProtocol(
        protocol_id,
        registered_at,
        _ref("futures-research-hypothesis", series.contract.encode("ascii")),
        _ref("fixed-close-fixture", b"accounts-at-next-close"),
        _ref("fixed-threshold-strategy", parameters),
        sha256(parameters).hexdigest(),
        tuple(step.snapshot_id for step in steps),
    )
    register = SyntheticExperimentRegister(path)
    register.freeze(protocol, parameters=parameters)
    register.claim_start(attempt_id, protocol_id, started_at=registered_at)
    first_day, last_day = selected[0][0].trading_day, selected[-1][0].trading_day

    try:
        result = accounts_at_next_close(store, steps, config)
    except ValueError:
        outcome = AttemptOutcome(registered_at, OutcomeKind.FAILED, StopReason.INVALID_INPUT)
        register.finish(attempt_id, outcome)
        return FuturesExperimentResult(
            outcome=outcome,
            evidence_digest=None,
            config=config,
            contract=series.contract,
            exchange=series.exchange,
            symbol=series.symbol,
            bar_count=len(selected),
            first_day=first_day,
            last_day=last_day,
            total_return=None,
            max_drawdown=None,
            total_fees=None,
        )

    evidence = futures_result_evidence(
        result, contract=series.contract, source_sha256=series.sha256
    )
    digest = sha256(evidence).hexdigest()
    outcome = AttemptOutcome(registered_at, OutcomeKind.COMPLETED, digest)
    register.finish(attempt_id, outcome, evidence=evidence)
    return FuturesExperimentResult(
        outcome=outcome,
        evidence_digest=digest,
        config=config,
        contract=series.contract,
        exchange=series.exchange,
        symbol=series.symbol,
        bar_count=len(selected),
        first_day=first_day,
        last_day=last_day,
        total_return=result.total_return,
        max_drawdown=result.max_drawdown,
        total_fees=result.total_fees,
    )
