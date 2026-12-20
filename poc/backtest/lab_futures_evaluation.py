"""Bounded, host-only synthetic futures research; no market adapter or admission path."""

import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

from poc.backtest import lab_futures_backtest, lab_stock_evaluation
from poc.backtest.lab_futures_backtest import ContractSpec, Quote, Session, compare_accounting
from poc.data.research_windows import validate_research_windows
from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.provisional_evaluation_defaults import config_digest, load_evaluation_config
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

VERSION = "LAB_FUTURES_EVAL_V1"
THRESHOLDS = (1, 2)
BOOTSTRAP = {"seed": 7, "samples": 99, "block_length": 2, "method": "CIRCULAR_BLOCK_DESCRIPTIVE"}


def _encode(value):
    return json.dumps(
        value, default=date.isoformat, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _digest(value):
    return sha256(value).hexdigest()


def _instant(day):
    # Synthetic session publication at settlement; not a real exchange clock.
    return datetime.combine(day, time(8), UTC)


def _tape(quotes, spec, threshold):
    """Current/prior settlement only; known window end mandates flat at final close."""
    tape = []
    for i, quote in enumerate(quotes):
        target = None
        if 0 < i < len(quotes) - 2:
            change = quote.settlement - quotes[i - 1].settlement
            if abs(change) >= threshold * spec.tick_cents:
                target = (spec.contract, 1 if change > 0 else -1)
        tape.append(Session(quote.day, (quote,), target))
    return tuple(tape)


def _metrics(ledger):
    rows = ledger["settlements"]
    equities = [r["equity"] for r in rows]
    if any(e <= 0 for e in equities):
        raise ValueError("nonpositive equity; risk stop")
    net = Fraction(equities[-1] - equities[0], equities[0])
    peak, drawdown = equities[0], Fraction(0)
    for equity in equities:
        peak = max(peak, equity)
        drawdown = max(drawdown, Fraction(peak - equity, peak))
    returns = tuple(Fraction(b - a, a) for a, b in pairwise(equities))
    # One-unit positions: reversal or exit closes exactly one contract.
    closed = sum(
        a["position"] is not None and a["position"] != b["position"] for a, b in pairwise(rows)
    )
    return {
        "net_return": str(net),
        "max_drawdown": str(drawdown),
        "completed_trades": closed,
        "fees_cents": sum(r["fees"] for r in rows),
        "slippage_cents": sum(r["slippage"] for r in rows),
        "variation_cents": sum(r["variation"] for r in rows),
        "max_margin_cents": max(r["margin"] for r in rows),
        "max_margin_utilization": str(max(Fraction(r["margin"], r["equity"]) for r in rows)),
    }, returns


def evaluate_futures_fixture(
    database: Path,
    protocol_id: str,
    spec: ContractSpec,
    quotes: tuple[Quote, ...],
    *,
    calendar: tuple[date, ...],
    train: tuple[date, ...],
    oos: tuple[date, ...],
    initial_cash: int,
    evaluation_config: Path,
) -> dict:
    """Freeze a single-contract family and execute it once; every run enters M06 first.

    ponytail: independent synthetic windows start flat; rolling diagnostics are train-only.
    Real multi-contract strategy selection, external authorization and service fencing are not exposed.
    An interrupted family is retained and not automatically re-executed.
    """
    if (
        not isinstance(protocol_id, str)
        or not protocol_id.startswith("SYNTH-FUTURES-")
        or type(spec) is not ContractSpec
        or type(quotes) is not tuple
        or type(calendar) is not tuple
        or not 9 <= len(train) <= 24
        or not 6 <= len(oos) <= 24
        or len(calendar) > 64
        or type(initial_cash) is not int
        or initial_cash <= 0
        or any(type(d) is not date for d in (*calendar, *train, *oos))
        or any(type(q) is not Quote for q in quotes)
        or tuple(q.day for q in quotes) != calendar
        or any(
            q.contract != spec.contract
            or type(q.close) is not int
            or type(q.settlement) is not int
            or not 0 < q.close <= 10**9
            or not 0 < q.settlement <= 10**9
            or q.close % spec.tick_cents
            or q.settlement % spec.tick_cents
            or type(q.volume) is not int
            or q.volume < 0
            or type(q.can_buy) is not bool
            or type(q.can_sell) is not bool
            for q in quotes
        )
    ):
        raise ValueError("invalid bounded synthetic futures fixture")
    validate_research_windows(
        tuple(map(_instant, calendar)),
        tuple(map(_instant, train)),
        tuple(map(_instant, oos)),
        label_horizon=1,
        embargo=0,
    )
    for window in (train, oos):
        start = calendar.index(window[0])
        if tuple(window) != calendar[start : start + len(window)]:
            raise ValueError("research window must contain contiguous declared sessions")
    config = load_evaluation_config(evaluation_config)
    limits = config.strategy
    folds = tuple((start, start + 5, start + 9) for start in range(0, len(train) - 8, 4))
    cost_spec = replace(
        spec,
        open_fee_cents=spec.open_fee_cents * 2,
        close_fee_cents=spec.close_fee_cents * 2,
        slippage_ticks=spec.slippage_ticks * 2,
    )
    margin_spec = replace(spec, initial_margin_bps=10000, maintenance_margin_bps=10000)
    plan = ["TRAIN-1", "TRAIN-2"]
    for i in range(len(folds)):
        plan.extend((f"WF-{i}-1", f"WF-{i}-2", f"WF-{i}-VALID"))
    plan.extend(("COST-STRESS", "MARGIN-STRESS", "OOS"))
    # Explicit immutable fixture inputs, policy, code and bounded run plan before computation.
    policy = {
        "version": VERSION,
        "config_digest": config_digest(config),
        "threshold_ticks": THRESHOLDS,
        "thresholds": {
            "min_total_return_pct": str(limits.min_total_return_pct),
            "max_drawdown_pct": str(limits.max_drawdown_pct),
            "min_completed_trades": limits.min_completed_trades,
        },
        "rolling": folds,
        "bootstrap": dict(BOOTSTRAP),
        "plan": plan,
        "max_runs": len(plan),
        "selection": "TRAIN_NET_RETURN_THEN_LOWER_THRESHOLD",
        "window_reset": "FLAT",
        "cost_multiplier": 2,
        "margin_stress_bps": 10000,
    }
    code = _digest(
        b"\0".join(
            Path(module).read_bytes()
            for module in (__file__, lab_futures_backtest.__file__, lab_stock_evaluation.__file__)
        )
    )
    manifest = _encode(
        {
            "spec": asdict(spec),
            "quotes": [asdict(q) for q in quotes],
            "calendar": calendar,
            "train": train,
            "oos": oos,
            "initial_cash": initial_cash,
            "policy": policy,
            "code": code,
        }
    )
    register = SyntheticExperimentRegister(database)
    if protocol_id in register.protocol_ids():
        raise ValueError("futures family already frozen; no OOS rerun")
    frozen_at = datetime.now(UTC)
    if _instant(calendar[-1]) > frozen_at:
        raise ValueError("future synthetic session")
    snapshots = SyntheticSnapshotStore(database)
    refs = {}
    for q in quotes:
        instant = _instant(q.day)
        rows = tuple(
            CloseRevision(PointKey(symbol, instant), instant, instant, price)
            for symbol, price in (("SYNTH-FC", q.close), ("SYNTH-FS", q.settlement))
        )
        version = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
        refs[q.day] = snapshots.save(version.freeze((r.key for r in rows), as_of=instant))
    protocol = FrozenProtocol(
        protocol_id,
        frozen_at,
        _digest(b"synthetic settlement momentum"),
        _digest(_encode(policy)),
        code,
        _digest(manifest),
        tuple(refs.values()),
    )
    register.freeze(protocol, parameters=manifest)
    book = {q.day: q for q in quotes}
    attempts = {}

    def execute(label, window, threshold, active_spec=spec):
        if label not in plan or label in attempts:
            raise ValueError("unregistered or repeated futures trial")
        aid = "SYNTH-FE-" + _digest(_encode([protocol_id, label]))[:32].upper()
        if not register.claim_start(aid, protocol_id, started_at=datetime.now(UTC)):
            raise ValueError("futures trial already claimed")
        record = {
            "attempt_id": aid,
            "threshold_ticks": threshold,
            "window": [d.isoformat() for d in window],
        }
        try:
            observed = []
            for day in window:
                # Verify per-day immutable inputs at their own cutoff, not family freeze time.
                points = snapshots.get(refs[day]).read(decision_time=_instant(day))
                q = book[day]
                if {p.row.key.symbol: p.close_ticks for p in points} != {
                    "SYNTH-FC": q.close,
                    "SYNTH-FS": q.settlement,
                }:
                    raise ValueError("futures snapshot mismatch")
                observed.append(q)
            evidence = compare_accounting(
                (active_spec,),
                _tape(observed, active_spec, threshold),
                calendar=tuple(window),
                initial_cash=initial_cash,
            )
            ledger = json.loads(evidence)
            metrics, returns = _metrics(ledger)
            payload = _encode(
                {
                    "protocol_id": protocol_id,
                    "parameters_ref": protocol.parameters_ref,
                    "label": label,
                    "threshold_ticks": threshold,
                    "snapshot_ids": [refs[d] for d in window],
                    "ledger": ledger,
                    "metrics": metrics,
                }
            )
        except (ValueError, LookupError) as exc:
            reason = (
                StopReason.RECONCILIATION_MISMATCH
                if str(exc) == "futures accounting engines disagree"
                else StopReason.FIXTURE_ERROR
            )
            register.finish(aid, AttemptOutcome(datetime.now(UTC), OutcomeKind.FAILED, reason))
            record.update(status="FAILED", reason=str(exc))
            attempts[label] = record
            return None
        digest = _digest(payload)
        register.finish(
            aid, AttemptOutcome(datetime.now(UTC), OutcomeKind.COMPLETED, digest), evidence=payload
        )
        record.update(status="COMPLETED", evidence_digest=digest, metrics=metrics)
        attempts[label] = record
        return metrics, returns

    def select(prefix, window):
        candidates = []
        for threshold in THRESHOLDS:
            result = execute(f"{prefix}-{threshold}", window, threshold)
            if result is not None:
                candidates.append((Fraction(result[0]["net_return"]), -threshold))
        return -max(candidates)[1] if candidates else None

    selected = select("TRAIN", train)
    rolling = []
    for i, (start, valid, end) in enumerate(folds):
        threshold = select(f"WF-{i}", train[start : start + 4])
        if threshold is not None:
            execute(f"WF-{i}-VALID", train[valid:end], threshold)
        rolling.append(
            {
                "fit": [d.isoformat() for d in train[start : start + 4]],
                "validation": [d.isoformat() for d in train[valid:end]],
                "selected_threshold": threshold,
            }
        )
    result = None
    if selected is not None:
        execute("COST-STRESS", train, selected, cost_spec)
        execute("MARGIN-STRESS", train, selected, margin_spec)
        result = execute("OOS", oos, selected)
    failures = (
        ["TRIAL_FAILED_OR_NOT_RUN"]
        if any(attempts.get(label, {}).get("status") != "COMPLETED" for label in plan)
        else []
    )
    dimensions = {
        name: {"status": "NOT_EVALUATED"}
        for name in (
            "return",
            "risk_adjusted_return",
            "risk_control",
            "trade_quality",
            "robustness",
            "oos",
            "market_feasibility",
            "statistical_credibility",
        )
    }
    if result is not None:
        metrics, returns = result
        net, dd = Fraction(metrics["net_return"]), Fraction(metrics["max_drawdown"])
        if net <= 0 or net * 100 < limits.min_total_return_pct:
            failures.append("RETURN_HARD_LINE")
        if dd * 100 > limits.max_drawdown_pct:
            failures.append("DRAWDOWN_HARD_LINE")
        if metrics["completed_trades"] < limits.min_completed_trades:
            failures.append("TRADE_COUNT_HARD_LINE")
        volatility = stdev(returns) if len(returns) >= 8 else 0
        downside = sqrt(sum(float(min(r, 0)) ** 2 for r in returns) / len(returns))
        dimensions.update(
            {
                "return": {"net_return": str(net)},
                "risk_adjusted_return": {
                    "sharpe_per_period_zero_rf": float(mean(returns)) / volatility
                    if volatility
                    else None,
                    "sortino_per_period_zero_rf": float(mean(returns)) / downside
                    if downside and len(returns) >= 8
                    else None,
                    "calmar": None,
                    "reason": "NO_ANNUALIZATION_OR_INSUFFICIENT_VARIANCE",
                },
                "risk_control": {
                    "max_drawdown": str(dd),
                    "max_margin_utilization": metrics["max_margin_utilization"],
                },
                "trade_quality": metrics,
                "robustness": {
                    "rolling": rolling,
                    "bootstrap": lab_stock_evaluation.descriptive_block_bootstrap(
                        returns, policy["bootstrap"]
                    ),
                    "stress_attempts": ["COST-STRESS", "MARGIN-STRESS"],
                },
                "oos": {
                    "net_return": str(net),
                    "periods": len(returns),
                    "selected_threshold": selected,
                },
            }
        )
    dimensions["market_feasibility"]["reason"] = "SYNTHETIC_CONTRACT_RULES_ONLY"
    dimensions["statistical_credibility"].update(
        dsr=None,
        pbo=None,
        reason="SINGLE_OOS_FAMILY_UNKNOWN_EFFECTIVE_SAMPLE_SIZE",
        n_effective=None,
        actual_attempts=len(attempts),
        oos_trials=int("OOS" in attempts),
    )
    return {
        "format": VERSION,
        "scope": "LAB_OFFLINE",
        "source": "SYNTHETIC",
        "threshold_status": "PROVISIONAL",
        "protocol_id": protocol_id,
        "parameters_ref": protocol.parameters_ref,
        "code_digest": code,
        "policy": policy,
        "selected_threshold": selected,
        "attempts": {label: attempts.get(label, {"status": "NOT_RUN"}) for label in plan},
        "dimensions": dimensions,
        "failure_codes": failures,
        "status": "FAIL" if failures else "NOT_EVALUATED",
        "admission": "INELIGIBLE",
    }
