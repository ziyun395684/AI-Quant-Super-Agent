"""Independent LAB next-close account built from frozen prices and declarative rules.

The coordinator authenticates the protocol, strategy version, fold plan, registered
attempts and any event report. This verifier never evaluates strategy code or uses
the batch engine's signals, trading flags, fills or expense arithmetic as input.
"""

import json
from datetime import datetime, time
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from poc.data.local_daily import SHANGHAI


class StockMismatch(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class _TrialFailure(ValueError):
    """A trial can be independently shown to be infeasible under its frozen rules."""


def _encoded(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _prices(store, refs, symbol, cutoff):
    """All bars delivered at their own close, even if the batch manifest was sealed later."""
    quotes = []
    previous = None
    version = None
    for ref in refs:
        item = store.get(ref, decision_time=cutoff)
        bar = item.bar
        stamp = bar.event_time
        if (
            item.snapshot_id != ref
            or item.tick_size != Decimal("0.01")
            or bar.instrument != "SYN_" + symbol
            or stamp != bar.available_at
            or item.ingested_at != stamp
            or stamp.astimezone(SHANGHAI).time() != time(15)
            or not stamp <= item.as_of <= cutoff
            or previous is not None
            and stamp <= previous
            or version is not None
            and version != item.dataset_version
        ):
            raise StockMismatch("STOCK_OBSERVATION_MISMATCH")
        previous, version = stamp, item.dataset_version
        opening, closing = Fraction(bar.open) * 100, Fraction(bar.close) * 100
        if opening.denominator != 1 or closing.denominator != 1:
            raise StockMismatch("STOCK_TICK_MISMATCH")
        quotes.append((stamp, ref, int(opening), int(closing), bar.volume_lots))
    return quotes


def _limits(symbol, previous):
    # Round both bands independently, half up on positive integer ticks.
    band = 10
    if symbol.startswith(("300", "301", "688", "689")):
        band = 20
    elif symbol.startswith(("4", "8", "920")):
        band = 30
    return (previous * (100 - band) + 50) // 100, (previous * (100 + band) + 50) // 100


def _flag(symbol, previous, close, volume):
    if volume == 0:
        return "SUSPENDED"
    if previous is not None:
        lower, upper = _limits(symbol, previous)
        if close >= upper:
            return "LIMIT_UP"
        if close <= lower:
            return "LIMIT_DOWN"
    return "NORMAL"


def _account(quotes, draft, feature, offset=0, multiplier=1):
    config, cost = draft["strategy_config"], draft["cost"]
    unit_fee = multiplier * cost["fee_ticks_per_unit_change"]
    surcharge = multiplier * cost.get("sell_surcharge_ticks_per_unit", 0)
    threshold = config["threshold_ticks"] + offset
    volume_floor = draft.get("min_volume_lots", 1)
    if len(quotes) < 3:
        raise _TrialFailure("SHORT_WINDOW")
    if surcharge > 1000:
        raise _TrialFailure("SELL_SURCHARGE_LIMIT")
    if threshold > 10000:
        raise _TrialFailure("THRESHOLD_LIMIT")

    initial = cash = peak = config["initial_cash"]
    direction = 1 if draft["method"] == "MOMENTUM" else -1
    worst = Fraction(0)
    prior_close = reference = None
    fees = held = pending = 0
    rows = []
    for stamp, ref, opening, close, volume in quotes:
        status = _flag(draft["symbol"], prior_close, close, volume)
        # A single close per Shanghai date guarantees T+1. The pending intent
        # precedes this close; the new signal cannot affect today's fill.
        fill = fee = 0
        if volume >= volume_floor:
            if pending == 1 and status != "LIMIT_UP":
                fill, fee = 1, unit_fee
                cash -= close + fee
            elif pending == -1 and status != "LIMIT_DOWN":
                fill, fee = -1, unit_fee + surcharge
                cash += close - fee
        if cash < 0:
            raise _TrialFailure("INSUFFICIENT_CASH")
        held += fill
        fees += fee
        equity = cash + held * close
        peak = max(peak, equity)
        loss = Fraction(peak - equity, peak)
        worst = max(worst, loss)
        target = held
        if 100 * loss > config["max_drawdown_pct"]:
            target = 0
        elif reference is not None:
            move = direction * (close - reference)
            if abs(move) >= threshold:
                target = int(move > 0)
        rows.append(
            {
                "time": stamp.isoformat(),
                "ref": ref,
                "price": close,
                "units": held,
                "fill_units": fill,
                "order_units": pending,
                "next_target": target,
                "tradability": status,
                "fee": fee,
                "cash": cash,
                "equity": equity,
                **({"volume_lots": volume} if volume_floor > 1 else {}),
            }
        )
        prior_close = close
        reference = opening if feature == "OPEN_DELTA" else close
        pending = target - held
    return {
        "sessions": len(quotes),
        "initial_cash": initial,
        "rows": rows,
        "fees": fees,
        "net_return": str(Fraction(equity - initial, initial)),
        "max_drawdown": str(worst),
    }


def _compare(expected, actual, source):
    # Compare typed canonical data, including every close and every money field.
    # Python equality would accept boolean or floating point substitutions.
    canonical = _encoded(expected)
    if canonical != _encoded(actual):
        raise StockMismatch(f"STOCK_{source}_ACCOUNT_MISMATCH")
    return {
        "digest": sha256(canonical).hexdigest(),
        "fees": expected["fees"],
        "sessions": expected["sessions"],
    }


def _diagnostics(ledger, draft, feature, training, report):
    def check(item, kind, quotes, offset=0, multiplier=1):
        if item["kind"] != kind or item["parent_code_digest"] != ledger["code_digest"]:
            raise StockMismatch("STOCK_TRIAL_IDENTITY_MISMATCH")
        try:
            expected = _account(quotes, draft, feature, offset, multiplier)
        except _TrialFailure as exc:
            if (
                item["status"] != "FAILED"
                or item.get("reason") != "TRAINING_DIAGNOSTIC_REJECTED"
                or "window" in item
            ):
                raise StockMismatch("STOCK_TRIAL_FAILURE_MISMATCH") from exc
            report["failed_trials"][kind] = str(exc)
            return None
        if item["status"] != "COMPLETED" or "reason" in item:
            raise StockMismatch("STOCK_TRIAL_STATUS_MISMATCH")
        report["windows"][kind] = _compare(expected, item["window"], "TRIAL")
        return Fraction(expected["net_return"])

    policy = draft.get("evaluation_policy")
    if policy is None:
        if "diagnostics" in ledger or "rolling_training" in ledger:
            raise StockMismatch("STOCK_UNREGISTERED_TRIAL")
        return
    doubled, raised = ledger["diagnostics"]
    check(doubled, "DOUBLE_FEES", training, multiplier=2)
    check(raised, "THRESHOLD_PLUS_ONE", training, offset=1)
    if "rolling_training" not in policy:
        if "rolling_training" in ledger:
            raise StockMismatch("STOCK_UNREGISTERED_TRIAL")
        return
    if policy["version"] == "LAB_STOCK_EVAL_V2":
        spans = [(f["fit_span"], f["score_span"]) for f in ledger["fold_plan"]["folds"]]
    elif policy["version"] == "LAB_STOCK_EVAL_V1":
        spans = [((i, i + 4), (i + 5, i + 8)) for i in range(0, len(training) - 7, 3)]
    else:
        raise StockMismatch("STOCK_FOLD_VERSION_MISMATCH")
    for index, (fold, (fit, score)) in enumerate(
        zip(ledger["rolling_training"], spans, strict=True)
    ):
        fitted = training[slice(*fit)]
        first, second = fold["fit"]
        a = check(first, f"WF{index}_FIT0", fitted)
        b = check(second, f"WF{index}_FIT1", fitted, offset=1)
        selected = None if a is None or b is None else int(b > a)
        if _encoded(selected) != _encoded(fold["selected_offset"]):
            raise StockMismatch("STOCK_FIT_SELECTION_MISMATCH")
        if selected is not None:
            check(
                fold["validation"],
                f"WF{index}_VALIDATE{selected}",
                training[slice(*score)],
                selected,
            )
        elif fold["validation"] is not None:
            raise StockMismatch("STOCK_UNREGISTERED_TRIAL")


def _expected_events(quotes, draft, window, order_run):
    """Derive next-close orders and FIFO lots from the independent cash book."""
    pending = None
    lots = []
    peak = window["initial_cash"]
    maximum = Fraction()
    for i, (quote, row) in enumerate(zip(quotes, window["rows"], strict=True), 1):
        stamp, ref, _, price, volume = quote
        peak = max(peak, row["equity"])
        maximum = max(maximum, Fraction(peak - row["equity"], peak))
        reason = fill_id = None
        if pending:
            if row["fill_units"]:
                fill_id = sha256(_encoded([pending, ref, price, row["fee"]])).hexdigest()
                if pending["side"] == "BUY":
                    lots = [
                        {
                            "day": stamp.astimezone(SHANGHAI).date().isoformat(),
                            "price": price,
                            "units": 1,
                            "fill_id": fill_id,
                        }
                    ]
                else:
                    lots = []
            elif not volume:
                reason = "SUSPENDED"
            elif volume < draft.get("min_volume_lots", 1):
                reason = "MIN_VOLUME"
            else:
                reason = row["tradability"]
        pending = None
        change = row["next_target"] - row["units"]
        if i < len(quotes) and change:
            low, high = _limits(draft["symbol"], price)
            pending = {
                "run_id": order_run,
                "ordinal": i,
                "instrument": "SYN_" + draft["symbol"],
                "side": "BUY" if change > 0 else "SELL",
                "quantity_lots": abs(change),
                "limit_ticks": high if change > 0 else max(1, low),
            }
        yield {
            "sequence": i,
            "row": row,
            "peak": peak,
            "maximum": str(maximum),
            "lots": lots,
            "pending": pending,
            "rejection": reason,
            "fill_id": fill_id,
        }


def _verify_event_result(event, identity, quotes, draft, window):
    plan = sha256(_encoded(identity)).hexdigest()
    key = plan[:36].upper()
    trace = list(_expected_events(quotes, draft, window, plan[:32]))
    expected = {
        **identity,
        "run_id": "SYNTH-STOCK-" + key,
        "account_id": "SYNTH-ACCOUNT-" + key,
        "status": "RECONCILED",
        "g7a": "NOT_RUN",
        "admission": "INELIGIBLE",
        "comparison": {
            "status": "EXACT",
            "tolerance_ticks": 0,
            "reason": "SAME_NEXT_CLOSE_INTEGER_TICKS",
        },
        "window": window,
        "events": trace,
    }
    if _encoded(event) != _encoded(expected):
        raise StockMismatch("STOCK_EVENT_DETAIL_MISMATCH")
    return sha256(_encoded(trace)).hexdigest()


def reconcile_stock_windows(
    *, params, strategy, store, ledger, event_window=None, replay=None, identity=None
) -> dict:
    """Rebuild each frozen window; a missing event comparison is never a match."""
    try:
        draft, spec = params["draft"], strategy["spec"]
        feature = spec.get("feature", "CLOSE_DELTA")
        if (
            params["engine"] != "lab-stock-next-close-v1"
            or params["engine"] != ledger["engine"]
            or any(
                _encoded(ledger[k]) != _encoded(strategy[k])
                for k in ("protocol_id", "parameters_ref", "strategy_id", "version", "code_digest")
            )
            or feature not in ("OPEN_DELTA", "CLOSE_DELTA")
            or spec["operator"] != draft["method"]
            or draft["method"] not in ("MOMENTUM", "REVERSION")
            or type(spec["window"]) is not int
            or spec["window"] != 2
            or event_window is ledger["oos"]
        ):
            raise StockMismatch("STOCK_RECONCILIATION_BINDING")
        config, costs = draft["strategy_config"], draft["cost"]
        bounds = (
            (config["initial_cash"], 1, 10**12),
            (config["threshold_ticks"], 1, 10_000),
            (config["max_drawdown_pct"], 1, 100),
            (costs["fee_ticks_per_unit_change"], 0, 10**6),
            (costs.get("sell_surcharge_ticks_per_unit", 0), 0, 1000),
            (draft.get("min_volume_lots", 1), 1, 10**6),
            (len(draft["train"]), 3, 60),
            (len(params["oos"]), 3, 24),
        )
        if any(type(v) is not int or not lo <= v <= hi for v, lo, hi in bounds):
            raise StockMismatch("STOCK_INVALID_CONTRACT")
        cutoff = datetime.fromisoformat(params["train_cutoff"])
        end = datetime.fromisoformat(params["oos_cutoff"])
        training = _prices(store, draft["train"], draft["symbol"], cutoff)
        oos = _prices(store, params["oos"], draft["symbol"], end)
        if oos[0][0] <= cutoff or oos[-1][0] != end:
            raise StockMismatch("STOCK_WINDOW_OVERLAP")
        actual = _account(oos, draft, feature)
        report = {
            "independent_accounting": "MATCH",
            "event_comparison": "NOT_RUN",
            "windows": {
                "training": _compare(
                    _account(training, draft, feature), ledger["training"], "TRAIN"
                ),
                "oos": _compare(actual, ledger["oos"], "OOS"),
            },
            "failed_trials": {},
        }
        if replay is not None or identity is not None:
            if event_window is None or identity is None:
                raise StockMismatch("STOCK_EVENT_DETAIL_MISSING")
            report["trace_digest"] = _verify_event_result(replay, identity, oos, draft, actual)
        if event_window is not None:
            _compare(actual, event_window, "EVENT")
            report["event_comparison"] = "MATCH"
        _diagnostics(ledger, draft, feature, training, report)
        return report
    except StockMismatch:
        raise
    except (TypeError, ValueError, LookupError, AttributeError, ArithmeticError) as exc:
        raise StockMismatch("STOCK_RECONCILIATION_INCOMPLETE") from exc
