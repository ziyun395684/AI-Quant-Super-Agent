import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from poc.backtest.lab_futures_backtest import (
    ContractSpec,
    Quote,
    Session,
    compare_accounting,
    run_batch_accounting,
    run_event_accounting,
)

A = "SYN_A2601"
B = "SYN_A2602"
SPECS = (ContractSpec(A, 10, 2, 1000, 800, 3, 4, 1), ContractSpec(B, 5, 2, 1000, 800, 7, 8, 1))
DAYS = tuple(date(2026, 1, 5) + timedelta(days=i) for i in range(4))
ENGINES = (run_event_accounting, run_batch_accounting)


def quote(cid, day, close, settlement):
    return Quote(cid, day, close, settlement, 10, True, True)


TAPE = (
    Session(DAYS[0], (quote(A, DAYS[0], 980, 980),), (A, 1)),
    Session(DAYS[1], (quote(A, DAYS[1], 1000, 1010), quote(B, DAYS[1], 1900, 1900)), (B, -1)),
    Session(DAYS[2], (quote(A, DAYS[2], 1030, 1040), quote(B, DAYS[2], 2000, 1980)), None),
    Session(DAYS[3], (quote(B, DAYS[3], 1990, 2000),), None),
)


def run(engine, tape=TAPE, cash=10000, specs=SPECS):
    return engine(specs, tape, calendar=DAYS, initial_cash=cash)


def test_two_contract_long_short_daily_settlement_and_roll():
    events, batch = (run(engine) for engine in ENGINES)
    assert events == batch == run(run_event_accounting)
    evidence = compare_accounting(SPECS, TAPE, calendar=DAYS, initial_cash=10000)
    assert evidence == compare_accounting(SPECS, TAPE, calendar=DAYS, initial_cash=10000)
    result = json.loads(evidence)
    assert result["market_executability"] == "NOT_EVALUATED"
    assert result["settlements"][-1]["equity"] == 10268
    # No fill on signal day; entry 1000 -> settlement 1010, x10, costs 3 + 20.
    # Roll: old 1010 -> 1030, x10; new short 2000 -> 1980, x5.
    # No fictitious cash flow of the price gap between old and new.
    assert [(r.variation, r.fees, r.slippage, r.equity, r.margin, r.position) for r in events] == [
        (0, 0, 0, 10000, 0, None),
        (100, 3, 20, 10077, 1010, (A, 1)),
        (300, 11, 30, 10336, 990, (B, -1)),
        (-50, 8, 10, 10268, 0, None),
    ]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "wrong_day",
        "off_tick",
        "unknown",
        "volume",
        "blocked",
        "calendar",
        "unfunded",
        "maintenance",
    ],
)
def test_fail_closed(engine, kind):
    tape = list(TAPE)
    cash = 10000
    specs = SPECS
    first, second = tape[2].quotes
    if kind == "missing":
        tape[2] = replace(tape[2], quotes=(second,))
    elif kind == "wrong_day":
        tape[2] = replace(tape[2], quotes=(replace(first, day=DAYS[1]), second))
    elif kind == "off_tick":
        tape[2] = replace(tape[2], quotes=(replace(first, close=1031), second))
    elif kind == "unknown":
        specs = SPECS[:1]
    elif kind == "volume":
        tape[2] = replace(tape[2], quotes=(first, replace(second, volume=0)))
    elif kind == "blocked":
        tape[2] = replace(tape[2], quotes=(first, replace(second, can_sell=False)))
    elif kind == "calendar":
        tape.pop(2)
    elif kind == "unfunded":
        cash = 1000
    else:
        tape[2] = replace(tape[2], quotes=(replace(first, close=2, settlement=2), second))
    expected = {"maintenance": "maintenance margin", "unfunded": "initial margin"}.get(kind)
    with pytest.raises(ValueError, match=expected):
        run(engine, tuple(tape), cash, specs)


def test_dual_path_mismatch_cannot_publish_evidence(monkeypatch):
    monkeypatch.setattr(
        "poc.backtest.lab_futures_backtest.run_batch_accounting", lambda *args, **kwargs: ()
    )
    with pytest.raises(ValueError, match="engines disagree"):
        compare_accounting(SPECS, TAPE, calendar=DAYS, initial_cash=10000)


@pytest.mark.parametrize(
    "fields",
    [
        {"contract": "AL9"},
        {"multiplier": 0},
        {"tick_cents": 0},
        {"maintenance_margin_bps": 1001},
        {"open_fee_cents": -1},
    ],
)
def test_specification_rejects_missing_or_continuous_parameters(fields):
    with pytest.raises(ValueError):
        replace(SPECS[0], **fields)
