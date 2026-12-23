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


def _delivery_panel(*, side=1, full=False, start=date(2026, 1, 8), year=26):
    from decimal import Decimal

    from poc.data.futures_panel import ContractBar, Delivery, FuturesPanel, TradingDay
    from poc.data.tdx_futures_daily import TdxFuturesBar

    days = tuple(
        start + timedelta(days=i) for i in range(27) if (start + timedelta(days=i)).weekday() < 5
    )[: 19 if full else 3]
    calendar = tuple(TradingDay(day, days[i - 1] if i else None) for i, day in enumerate(days))
    deliveries = tuple(
        Delivery(
            ContractSpec(f"SYN_A{year:02}{month:02}", 10, 5, 1000, 800, 200, 200, 0),
            days[0],
            date(2000 + year, month, 30 if month == 1 else 26),
        )
        for month in ((1, 2) if full else (1,))
    )
    bars = []
    for i, day in enumerate(days):
        for j, delivery in enumerate(deliveries):
            if day > delivery.expiry:
                continue
            close = (
                (99, 100, 103, 104, 105)[i % 7 % 5]
                if not j
                else (201, 201, 200, 199, 197)[i % 7 % 5]
            )
            settle = close + (1 if i % 7 == 1 else -1 if j and i == 16 else 0)
            direction = side if i % 7 == 0 else -side if i % 7 == 2 else 0
            daily = TdxFuturesBar(
                day,
                Decimal(close - direction),
                Decimal(close + 2),
                Decimal(close - 2),
                Decimal(close),
                5,
                10,
                Decimal(settle),
            )
            bars.append(ContractBar(delivery.spec.contract, daily, True, True))
    return FuturesPanel(
        "FUTURES", "SYNTHETIC", calendar, deliveries, tuple(bars), (days[15],) if full else ()
    )


def _rule36():
    from poc.research.futures_strategy import intraday_rule

    return intraday_rule("SYN_A", threshold_bps=10, holding=3)


@pytest.mark.parametrize(("side", "net"), [(1, 2600), (-1, -3400)])
def test_v33_t36_signed_strategy_settlement(side, net):
    from poc.backtest.futures_experiment import run_futures_window

    result = run_futures_window(_delivery_panel(side=side), _rule36(), initial_cash=100000)
    assert result["market"] == "FUTURES"
    first, middle, last = result["settlements"]
    assert first["position"] is None and first["available"] == 100000
    assert middle["position"] == [A, side]
    assert middle["variation"] == side * 1000
    assert middle["margin"] == 10100 and middle["maintenance"] == 8080
    assert middle["available"] == 100000 + side * 1000 - 200 - 10100
    assert last["margin"] == 0 and last["position"] is None
    assert last["equity"] == last["available"] == 100000 + net
    assert result["metrics"]["fees_cents"] == 400
    assert result["metrics"]["variation_cents"] == side * 3000
    assert result["event_digest"] == result["batch_digest"]


@pytest.mark.parametrize("fault", ["_legs", "_margin"])
def test_v33_t36_batch_independent_of_event_faults(monkeypatch, fault):
    from poc.backtest import lab_futures_backtest as accounting

    expected = run(run_batch_accounting)
    monkeypatch.setattr(accounting, fault, lambda *args: () if fault == "_legs" else 0)
    assert run(run_batch_accounting) == expected
    with pytest.raises(ValueError, match="disagree"):
        compare_accounting(SPECS, TAPE, calendar=DAYS, initial_cash=10000)


def test_v33_t36_no_stock_accounting_for_futures():
    from poc.research.strategy_runtime import ReplayConfig, replay_strategy
    from poc.research.strategy_spec_v2 import EXAMPLE_SPEC

    with pytest.raises(ValueError, match="FUTURES"):
        replay_strategy(
            dict(EXAMPLE_SPEC, market="FUTURES"),
            [
                {"session": i, "close": 100 + i, "high": 101 + i, "volume_lots": 1}
                for i in range(30)
            ],
            ReplayConfig(),
        )


def test_v33_t36_exchange_clock():
    from datetime import datetime

    from poc.data.futures_panel import trading_day

    days = _delivery_panel(full=True).calendar
    for stamp in (
        "2026-01-30T21:15:00+08:00",
        "2026-01-31T02:00:00+08:00",
        "2026-02-02T15:00:00+08:00",
    ):
        assert trading_day(days, datetime.fromisoformat(stamp)) == date(2026, 2, 2)
    for stamp in ("2026-02-01T21:30:00+08:00", "2026-01-31T04:00:00+08:00", "2026-02-02T15:00:00"):
        with pytest.raises(ValueError):
            trading_day(days, datetime.fromisoformat(stamp))


@pytest.mark.parametrize(
    "bad",
    [
        "STOCK",
        "real",
        "expiry",
        "spec",
        "price",
        "settle",
        "tick",
        "roll",
        "blocked",
        "margin",
        "night",
        "volume",
        "root",
        "clock",
        "strategy",
    ],
)
def test_v33_t36_panel_rejects(bad):
    from decimal import Decimal

    from poc.backtest.futures_experiment import run_futures_window

    p = _delivery_panel(full=True)
    first, second = p.deliveries
    bar = p.bars[0]
    rule = _rule36()
    if bad == "STOCK":
        p = replace(p, market="STOCK")
    elif bad == "real":
        p = replace(p, source="TDX")
    elif bad == "expiry":
        p = replace(p, deliveries=(replace(first, expiry=p.calendar[15].day), second))
    elif bad == "spec":
        p = replace(p, deliveries=(first,))
    elif bad == "price":
        p = replace(p, bars=p.bars[:32] + p.bars[33:])
    elif bad in ("settle", "tick"):
        daily = replace(bar.daily, settlement=None if bad == "settle" else Decimal("99.01"))
        p = replace(p, bars=(replace(bar, daily=daily), *p.bars[1:]))
    elif bad == "roll":
        p = replace(p, rolls=(p.calendar[-1].day,))
    elif bad == "blocked":
        p = replace(
            p,
            bars=tuple(
                replace(q, can_sell=False)
                if q.contract == A and q.daily.trading_day == p.calendar[16].day
                else q
                for q in p.bars
            ),
        )
    elif bad == "night":
        p = replace(
            p, calendar=(*p.calendar[:-1], replace(p.calendar[-1], night=p.calendar[-3].day))
        )
    elif bad == "volume":
        p = replace(
            p,
            bars=tuple(
                replace(q, daily=replace(q.daily, volume=1))
                if q.contract == B and q.daily.trading_day == p.calendar[17].day
                else q
                for q in p.bars
            ),
        )
    elif bad == "root":
        rule = replace(rule, root="SYN_B")
    elif bad == "clock":
        p = replace(p, calendar=p.calendar[1:])
    elif bad == "strategy":
        rule = replace(rule, long=rule.long.replace("FUTURES", "STOCK"))
    with pytest.raises(ValueError):
        run_futures_window(p, rule, initial_cash=9000 if bad == "margin" else 100000)


def _plan36():
    from poc.backtest.futures_experiment import FuturesPlan

    return FuturesPlan(
        train=5,
        validation=5,
        outer=5,
        holding=2,
        embargo=0,
        search_bps=(10, 200),
        trial_limit=2,
        compute_limit=5,
        initial_cash=100000,
    )


def test_v33_t36_t21_preregister_and_market_boundary(tmp_path):
    from poc.backtest.futures_experiment import (
        FuturesTrialLedger,
        evaluate_futures,
        register_futures,
    )
    from poc.research.trial_ledger import TrialLedger, TrialLimit

    db = tmp_path / "trials.db"
    p = _delivery_panel(full=True)
    ledger = FuturesTrialLedger(db)
    pid = register_futures(db, "lab", p, _plan36())
    frozen = ledger.export(pid)
    assert not frozen["attempts"]
    manifest = frozen["manifest"]
    assert manifest["market"] == "FUTURES"
    assert manifest["folds"][0]["outer"] == ["2026-01-28", "2026-02-03"]
    with pytest.raises(ValueError):
        TrialLedger(db).export(pid)
    with pytest.raises(ValueError):
        evaluate_futures(db, pid, _delivery_panel(full=True, side=-1))
    assert ledger.export(pid) == frozen
    report = evaluate_futures(db, pid, p)
    assert report == ledger.export(pid)
    assert report["statistical_trials"] == 2 and report["compute_runs"] == 5
    assert [a["stage"] for a in report["attempts"]] == [
        "FIT",
        "FIT",
        "VALIDATE",
        "VALIDATE",
        "SEAL",
        "OUTER",
    ]
    seal, outer = report["attempts"][-2:]
    assert outer["parent"] == seal["attempt_id"] and outer["version"] == seal["version"]
    assert outer["evidence"]["market"] == "FUTURES"
    rows = outer["evidence"]["settlements"]
    assert [r["position"] for r in rows] == [None, [A, 1], [B, 1], [B, -1], None]
    assert [r["fees"] for r in rows] == [0, 200, 400, 400, 200]
    assert [r["equity"] for r in rows] == [100000, 100800, 101400, 101000, 102800]
    assert [leg["action"] for leg in rows[2]["legs"]] == ["CLOSE", "OPEN"]
    assert [leg["contract"] for leg in rows[2]["legs"]] == [A, B]
    assert outer["evidence"]["signals"][1]["roll_to"] == B
    assert outer["evidence"]["signals"][1]["signal"] == "HOLD"
    with pytest.raises(ValueError):
        evaluate_futures(db, pid, p)
    with pytest.raises(ValueError):
        register_futures(db, "other", p, _plan36())
    with pytest.raises(TrialLimit):
        register_futures(
            db, "later", _delivery_panel(full=True, start=date(2027, 1, 7), year=27), _plan36()
        )
    assert ledger.export(pid) == report


def test_v33_t36_stock_replay_rejects_labelled_futures_input():
    from poc.research.strategy_runtime import ReplayConfig, replay_strategy
    from poc.research.strategy_spec_v2 import EXAMPLE_SPEC

    with pytest.raises(ValueError, match="MARKET"):
        replay_strategy(
            EXAMPLE_SPEC, [{"market": "FUTURES", "session": 0, "close": 100}], ReplayConfig()
        )


def test_v33_t36_no_forged_reservation(tmp_path):
    from poc.backtest.futures_experiment import FuturesTrialLedger, register_futures

    db = tmp_path / "future.db"
    ledger = FuturesTrialLedger(db)
    pid = register_futures(db, "trial", _delivery_panel(full=True), _plan36())
    manifest = ledger.export(pid)["manifest"]
    other = FuturesTrialLedger(tmp_path / "other.db")
    with pytest.raises(ValueError):
        other.freeze(mission="other", manifest=manifest | {"family_id": "f" * 64})
    with pytest.raises(ValueError):
        other.freeze(
            mission="other",
            manifest=manifest | {"family_id": "f" * 64},
            panel=_delivery_panel(full=True),
        )
    assert not other.protocol_ids()


def test_v33_t36_attempt_market(tmp_path):
    from poc.backtest.futures_experiment import FuturesTrialLedger, register_futures

    db = tmp_path / "future.db"
    ledger = FuturesTrialLedger(db)
    pid = register_futures(db, "trial", _delivery_panel(full=True), _plan36())
    manifest = ledger.export(pid)["manifest"]
    version = manifest["candidates"]["10"]["version"]
    with pytest.raises(ValueError):
        ledger.begin(pid, stage="FIT", version="f" * 64)
    attempt = ledger.begin(pid, stage="FIT", version=version)
    with pytest.raises(ValueError):
        ledger.finish(attempt, evidence={"market": "STOCK", "net_cents": 0})
    assert ledger.export(pid)["attempts"][0]["state"] == "STARTED"


def test_v33_t36_failed_outer_reserved_even_after_restart(tmp_path):
    from poc.backtest.futures_experiment import (
        FuturesTrialLedger,
        evaluate_futures,
        register_futures,
    )

    db = tmp_path / "failed.db"
    panel = _delivery_panel(full=True)
    # Enough for contract A, not B. A price gain cannot finance the roll.
    pid = register_futures(db, "trial", panel, replace(_plan36(), initial_cash=15000))
    with pytest.raises(ValueError, match="initial margin"):
        evaluate_futures(db, pid, panel)
    result = FuturesTrialLedger(db).export(pid)
    last = result["attempts"][-1]
    assert last["stage"] == "OUTER" and last["state"] == "FAILED"
    assert result["statistical_trials"] == 2 and result["compute_runs"] == 5
    with pytest.raises(ValueError):
        evaluate_futures(db, pid, panel)
    assert FuturesTrialLedger(db).export(pid) == result


def test_v33_t36_night_provenance_and_costs():
    from datetime import datetime

    from poc.backtest.futures_experiment import run_futures_window

    panel = _delivery_panel(full=True)
    delivery, second = panel.deliveries
    first = replace(
        delivery,
        spec=replace(delivery.spec, slippage_ticks=2, open_fee_cents=11, close_fee_cents=12),
    )
    second = replace(
        second, spec=replace(second.spec, slippage_ticks=1, open_fee_cents=21, close_fee_cents=22)
    )
    bars = list(panel.bars)
    # The Monday quote may include Friday's night. A Sunday print is not part of it.
    assert bars[-2].daily.trading_day == date(2026, 2, 2)
    bars[-2] = replace(bars[-2], night_at=datetime.fromisoformat("2026-01-30T21:01+08:00"))
    panel = replace(panel, deliveries=(first, second), bars=tuple(bars))
    result = run_futures_window(panel, _rule36(), initial_cash=100000)
    roll, reversal, exit_row = result["settlements"][-3:]
    assert [(leg["delta"], leg["fee"], leg["slippage"]) for leg in roll["legs"]] == [
        (-1, 12, 100),
        (1, 21, 50),
    ]
    assert [(leg["delta"], leg["fee"], leg["slippage"]) for leg in reversal["legs"]] == [
        (-1, 22, 50),
        (-1, 21, 50),
    ]
    assert exit_row["fees"] == 22 and exit_row["slippage"] == 50
    bars[-2] = replace(bars[-2], night_at=datetime.fromisoformat("2026-02-01T21:01+08:00"))
    with pytest.raises(ValueError):
        run_futures_window(replace(panel, bars=tuple(bars)), _rule36(), initial_cash=100000)


@pytest.mark.parametrize(
    "bad", ["duplicate", "wrong_month", "continuous", "missing_cost", "missing_leg", "wrong_side"]
)
def test_v33_t36_contract_identity(bad):
    from poc.backtest.futures_experiment import run_futures_window

    panel = _delivery_panel(full=True)
    first, second = panel.deliveries
    if bad == "duplicate":
        panel = replace(panel, bars=panel.bars + (panel.bars[0],))
    elif bad == "wrong_month":
        panel = replace(panel, deliveries=(replace(first, expiry=date(2026, 2, 1)), second))
    elif bad == "continuous":
        panel = replace(panel, bars=(replace(panel.bars[0], contract="AL9"), *panel.bars[1:]))
    elif bad == "missing_cost":
        panel = replace(panel, deliveries=(replace(first, spec=None), second))
    elif bad == "missing_leg":
        panel = replace(panel, bars=panel.bars[:33] + panel.bars[34:])
    else:
        panel = replace(
            panel,
            bars=tuple(
                replace(q, can_buy=False)
                if q.contract == B and q.daily.trading_day == panel.calendar[16].day
                else q
                for q in panel.bars
            ),
        )
    with pytest.raises(ValueError):
        run_futures_window(panel, _rule36(), initial_cash=100000)


def test_v33_t36_fit_uses_only_own_window(tmp_path):
    from decimal import Decimal

    from poc.backtest.futures_experiment import evaluate_futures, register_futures

    p = _delivery_panel(full=True)
    changed = replace(p.bars[-1], daily=replace(p.bars[-1].daily, close=Decimal(198)))
    reports = []
    for n, panel in enumerate((p, replace(p, bars=(*p.bars[:-1], changed)))):
        db = tmp_path / f"{n}.db"
        pid = register_futures(db, "trial", panel, _plan36())
        reports.append(evaluate_futures(db, pid, panel))
    original, altered = reports
    assert original["protocol_id"] != altered["protocol_id"]
    for a, b in zip(original["attempts"][:4], altered["attempts"][:4], strict=True):
        assert a["evidence"]["event_digest"] == b["evidence"]["event_digest"]
    left, right = (r["attempts"][-1]["evidence"] for r in reports)
    assert left["strategy_digest"] == right["strategy_digest"]
    assert left["net_cents"] - right["net_cents"] == 1000


@pytest.fixture
def registered36(tmp_path):
    from poc.backtest.futures_experiment import evaluate_futures, register_futures

    # 10 and 20 have identical scores. 300 and 500 never trade. Search order
    # deliberately disagrees with the frozen secondary ranking.
    plan = replace(_plan36(), search_bps=(500, 20, 300, 10), trial_limit=4, compute_limit=7)
    panel = _delivery_panel(full=True)
    path = tmp_path / "source.db"
    pid = register_futures(path, "lab", panel, plan)
    report = evaluate_futures(path, pid, panel)
    return panel, plan, report


def _reserve36(ledger, pid, row):
    return ledger.begin(
        pid,
        fold=row["fold"],
        stage=row["stage"],
        version=row["version"],
        parent=row["parent"],
        window=tuple(row["window"]) if row["window"] else None,
    )


def _mirror36(path, fixture, stop):
    from poc.backtest.futures_experiment import FuturesTrialLedger, register_futures

    panel, plan, report = fixture
    pid = register_futures(path, "lab", panel, plan)
    assert pid == report["protocol_id"]
    ledger = FuturesTrialLedger(path)
    for row in report["attempts"][:stop]:
        key = _reserve36(ledger, pid, row)
        assert key == row["attempt_id"]
        ledger.finish(key, evidence=row["evidence"], state=row["state"])
    return ledger, pid, report["attempts"]


def test_v33_t36_receipt_content_and_restart(tmp_path, registered36):
    from copy import deepcopy

    from poc.backtest.futures_experiment import FuturesTrialLedger

    db = tmp_path / "mirror.db"
    ledger, pid, rows = _mirror36(db, registered36, 0)
    for i, row in enumerate(rows):
        key = _reserve36(ledger, pid, row)
        before = ledger.export(pid)
        good = row["evidence"]
        corrupt = [{k: v for k, v in good.items() if k != drop} for drop in good]
        corrupt.append(good | {"version": rows[1 if i == 0 else 0]["version"]})
        if row["stage"] != "SEAL":
            other = next(r for r in rows[:4] if r["version"] != row["version"])["evidence"]
            corrupt.extend(
                [
                    good
                    | {"strategy": other["strategy"], "strategy_digest": other["strategy_digest"]},
                    good | {"threshold_bps": False},
                    good | {"data_digest": "1" * 64},
                    good | {"net_cents": good["net_cents"] + 1},
                    good | {"initial_cash": good["initial_cash"] + 1},
                ]
            )
            for field in ("signals", "sessions", "settlements"):
                bad = deepcopy(good)
                bad[field][2]["day"] = bad[field][0]["day"]
                corrupt.append(bad)
            bad = deepcopy(good)
            bad["sessions"][1]["quotes"][0]["close"] += 10
            corrupt.append(bad)
        if row["stage"] == "OUTER":
            corrupt.append(rows[4]["evidence"])
            corrupt.append(
                good | {k: rows[4]["evidence"][k] for k in ("signals", "sessions", "settlements")}
            )
        if i == 0:
            corrupt.append(rows[1]["evidence"])
        for bad in corrupt:
            with pytest.raises(ValueError):
                ledger.finish(key, evidence=bad)
        ledger = FuturesTrialLedger(db)
        assert ledger.export(pid) == before
        ledger.finish(key, evidence=good)
        ledger.finish(key, evidence=good)
    assert ledger.export(pid) == registered36[2]


def test_v33_t36_complete_search_ranking_and_ties(tmp_path, registered36):
    from poc.backtest.futures_experiment import FuturesTrialLedger

    db = tmp_path / "rank.db"
    ledger, pid, rows = _mirror36(db, registered36, 0)
    assert [r["evidence"]["threshold_bps"] for r in rows[4:6]] == [10, 20]
    assert rows[-1]["evidence"]["threshold_bps"] == 10

    def reject(stage, parent):
        before = ledger.export(pid)
        with pytest.raises(ValueError):
            ledger.begin(
                pid, fold=0, stage=stage, version=parent["version"], parent=parent["attempt_id"]
            )
        assert FuturesTrialLedger(db).export(pid) == before

    for i, row in enumerate(rows):
        if i == 1:
            reject("VALIDATE", rows[0])
        if i == 4:
            reject("VALIDATE", rows[2])
        if i == 5:
            reject("SEAL", rows[4])
        if i == 6:
            reject("SEAL", rows[5])
        key = _reserve36(ledger, pid, row)
        if i == 3:
            reject("VALIDATE", rows[1])
        if i == 5:
            reject("SEAL", rows[4])
        ledger.finish(key, evidence=row["evidence"])
    assert FuturesTrialLedger(db).export(pid) == registered36[2]


@pytest.mark.parametrize("stage", ["FIT", "VALIDATE", "SEAL", "OUTER"])
def test_v33_t36_failed_receipt_is_bound(tmp_path, registered36, monkeypatch, stage):
    from poc.backtest import futures_experiment as host

    panel, plan, report = registered36
    index = next(i for i, row in enumerate(report["attempts"]) if row["stage"] == stage)
    db = tmp_path / "failure.db"
    ledger, pid, rows = _mirror36(db, registered36, index)
    row = rows[index]
    key = _reserve36(ledger, pid, row)
    before = ledger.export(pid)
    wrong = {
        "market": "FUTURES",
        "version": rows[1]["version"],
        "error": "ValueError",
        "reason": "failed",
    }
    with pytest.raises(ValueError):
        ledger.finish(key, state="FAILED", evidence=wrong)
    with pytest.raises(ValueError):
        ledger.finish(key, state="FAILED", evidence=row["evidence"])
    assert host.FuturesTrialLedger(db).export(pid) == before
    if stage == "SEAL":
        ledger.finish(key, evidence=row["evidence"])
        return
    source = tmp_path / "fault.db"
    assert host.register_futures(source, "lab", panel, plan) == pid
    execute = host._run
    calls = 0

    def inject(*args):
        nonlocal calls
        calls += 1
        if calls == sum(r["stage"] != "SEAL" for r in rows[: index + 1]):
            raise ValueError("synthetic execution failure")
        return execute(*args)

    monkeypatch.setattr(host, "_run", inject)
    with pytest.raises(ValueError, match="synthetic execution failure"):
        host.evaluate_futures(source, pid, panel)
    result = host.FuturesTrialLedger(source).export(pid)
    failed = result["attempts"][-1]
    assert failed["state"] == "FAILED" and failed["attempt_id"] == key
    for field in failed["evidence"]:
        incomplete = {k: v for k, v in failed["evidence"].items() if k != field}
        with pytest.raises(ValueError):
            ledger.finish(key, state="FAILED", evidence=incomplete)
    ledger.finish(key, state="FAILED", evidence=failed["evidence"])
    ledger.finish(key, state="FAILED", evidence=failed["evidence"])
    assert host.FuturesTrialLedger(db).export(pid) == result
    if stage != "OUTER":
        with pytest.raises(ValueError):
            _reserve36(ledger, pid, rows[index + 1])
    assert ledger.export(pid) == result


def test_v33_t36_different_data_and_protocol(tmp_path, registered36):
    from poc.backtest.futures_experiment import evaluate_futures, register_futures

    _, plan, report = registered36
    db = tmp_path / "cross.db"
    ledger, pid, rows = _mirror36(db, registered36, 0)
    key = _reserve36(ledger, pid, rows[0])
    before = ledger.export(pid)
    for mission, side in (("lab", -1), ("other", 1)):
        source = tmp_path / (mission + ".db")
        panel = _delivery_panel(full=True, side=side)
        other = register_futures(source, mission, panel, plan)
        assert other != report["protocol_id"]
        receipt = evaluate_futures(source, other, panel)["attempts"][0]["evidence"]
        with pytest.raises(ValueError):
            ledger.finish(key, evidence=receipt)
        assert ledger.export(pid) == before
    ledger.finish(key, evidence=rows[0]["evidence"])


def test_v33_t36_concurrent_validation_preserves_budget(tmp_path, registered36):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from poc.backtest.futures_experiment import FuturesTrialLedger

    path = tmp_path / "race.db"
    ledger, pid, rows = _mirror36(path, registered36, 4)
    gate = Barrier(3)

    def register(row):
        other = FuturesTrialLedger(path)
        gate.wait(timeout=10)
        try:
            return other.begin(
                pid, stage="VALIDATE", version=row["version"], parent=row["attempt_id"]
            )
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        result = list(pool.map(register, [rows[3], rows[3], rows[2]]))
    assert result[2] is None
    assert sorted(v for v in result if v) == [rows[4]["attempt_id"]]
    saved = ledger.export(pid)
    assert saved["compute_runs"] == 5 and saved["statistical_trials"] == 4
    ledger.finish(rows[4]["attempt_id"], evidence=rows[4]["evidence"])
    for row in rows[5:]:
        ledger.finish(_reserve36(ledger, pid, row), evidence=row["evidence"])
    assert FuturesTrialLedger(path).export(pid) == registered36[2]
