"""Single-attempt stock LAB backtest on immutable daily snapshots."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise

from poc.backtest.lab_stock_evaluation import (
    EVALUATION_VERSION,
    build_fold_plan,
    hypothesis_outcome,
    rolling_folds,
    summarize_stock_evaluation,
)
from poc.backtest.local_daily_close import close_ticks
from poc.backtest.local_daily_constraints import classify_day
from poc.backtest.synthetic_close_accounting import (
    CloseObservation,
    CloseStep,
    EquityPoint,
    FixedThreshold,
    account_close_observations,
)
from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.data.synthetic_pit import PointKey
from poc.research.lab_strategy import LabStrategyInput, compile_strategy, encode, target_units

ENGINE = "lab-stock-next-close-v1"


def _label_span(draft: dict, policy: dict) -> int:
    """Registered label horizon in sessions; never derived from actual holding.

    The registered label horizon must fit within the purge. It is not a position
    holding cap: actual execution holding intervals are measured separately.
    """
    horizon = draft.get("horizon", 1)
    if type(horizon) is not int or horizon < 1:
        raise ValueError("invalid registered horizon")
    lookback = draft.get("lookback")
    if (
        not isinstance(lookback, list)
        or len(lookback) != 2
        or any(type(v) is not int or v < 1 for v in lookback)
    ):
        raise ValueError("invalid registered signal lookback")
    # A label span longer than the frozen purge cannot be evaluated safely.
    if horizon > policy["rolling_training"].get("purge_sessions", 1):
        raise ValueError(
            "label span exceeds registered purge; longer dependency needs larger purge"
        )
    return horizon


def build_registered_fold_plan(draft: dict, policy: dict) -> dict:
    """Use one frozen dependency contract for execution, archive and independent review."""
    max_holding = policy["rolling_training"]["max_holding_sessions"]
    declared = draft.get("max_holding_sessions", max_holding)
    if type(declared) is not int or declared != max_holding:
        raise ValueError("registered holding span differs from frozen policy")
    return build_fold_plan(
        n_train=len(draft["train"]), policy=policy, label_span=_label_span(draft, policy)
    )


EXECUTION_PROFILE = "SYNTHETIC_UNADJUSTED_NEXT_CLOSE_ONE_UNIT"


def execution_assessment(params: dict) -> dict:
    if params.get("execution_profile", EXECUTION_PROFILE) != EXECUTION_PROFILE:
        raise ValueError("unknown LAB execution profile")
    return {
        "evidence_class": "EXPLORATORY",
        "market_executability": "NOT_EVALUATED",
        "limitations": [
            "CORPORATE_ACTION_ADJUSTMENTS_NOT_VERIFIED",
            "HISTORICAL_RULES_AND_LOT_SIZES_NOT_VERIFIED",
            "NEXT_CLOSE_FILL_AND_COSTS_ARE_FIXTURE_ASSUMPTIONS",
        ],
    }


def validate_min_volume_lots(value: int) -> None:
    if type(value) is not int or not 1 <= value <= 1_000_000:
        raise ValueError("LAB minimum execution volume must be 1–1,000,000 lots")


def evaluate_window(
    code: str,
    snapshots: tuple[FrozenOHLCV, ...],
    *,
    symbol: str,
    config: FixedThreshold,
    min_volume_lots: int = 1,
    feature: str = "CLOSE_DELTA",
    sell_surcharge: int = 0,
) -> dict:
    validate_min_volume_lots(min_volume_lots)
    if not 3 <= len(snapshots) <= 60:
        raise ValueError("LAB needs three or more sessions for a next-close fill")
    bars = tuple(snapshot.bar for snapshot in snapshots)
    if any(
        snapshot.tick_size != Decimal("0.01")
        or snapshot.bar.instrument != f"SYN_{symbol}"
        or snapshot.bar.event_time != snapshot.bar.available_at
        or snapshot.ingested_at != snapshot.bar.available_at
        for snapshot in snapshots
    ):
        raise ValueError("LAB requires an authorized same-close synthetic observation")
    if any(a.event_time >= b.event_time for a, b in pairwise(bars)):
        raise ValueError("LAB requires strictly increasing sessions")
    closes = tuple(close_ticks(bar.close) for bar in bars)
    flags = tuple(
        classify_day(symbol, closes[i - 1] if i else None, closes[i], bar.volume_lots)
        for i, bar in enumerate(bars)
    )
    observations = [
        CloseObservation(
            PointKey(f"SYNTH-{symbol}", bar.event_time),
            CloseStep(bar.available_at, snapshot.snapshot_id),
            snapshot.dataset_version,
            price,
        )
        for bar, snapshot, price in zip(bars, snapshots, closes, strict=True)
    ]
    contexts = {current.event_time: (previous, current) for previous, current in pairwise(bars)}
    targets: list[int] = []

    def decide(point: EquityPoint, drawdown: Fraction) -> int:
        pair = contexts.get(point.key.event_time)
        target = (
            0
            if pair is None
            else target_units(
                code,
                pair,
                decision_time=point.step.decision_time,
                units=point.units,
                drawdown_pct=-(-100 * drawdown.numerator // drawdown.denominator),
                feature=feature,
            )
        )
        targets.append(target)
        return target

    eligible = tuple(bar.volume_lots >= min_volume_lots for bar in bars)
    result = account_close_observations(
        observations,
        config,
        eligibility=tuple(
            (liquid and flag.buyable, liquid and flag.sellable)
            for liquid, flag in zip(eligible, flags, strict=True)
        ),
        decide=decide,
        sell_surcharge=sell_surcharge,
    )
    rows = []
    pending = 0
    for point, target, flag, bar in zip(result.points, targets, flags, bars, strict=True):
        rows.append(
            {
                "time": point.key.event_time.isoformat(),
                "ref": point.step.snapshot_id,
                "price": point.close_ticks,
                "units": point.units,
                "fill_units": point.trade_units,
                "order_units": pending,
                "next_target": target,
                "tradability": flag.value,
                **({"volume_lots": bar.volume_lots} if min_volume_lots > 1 else {}),
                "fee": point.fee,
                "cash": point.cash,
                "equity": point.equity,
            }
        )
        pending = target - point.units
    return {
        "sessions": len(rows),
        "initial_cash": config.initial_cash,
        "rows": rows,
        "fees": result.total_fees,
        "net_return": str(result.total_return),
        "max_drawdown": str(result.max_drawdown),
    }


def evaluate_backtest(
    code: str,
    params: dict,
    strategy: dict,
    *,
    store: FrozenOHLCVStore,
    train_sessions: tuple[datetime, ...],
    oos_sessions: tuple[datetime, ...],
    record_run: Callable[[str, list[str], Callable[[], dict]], dict] | None = None,
) -> bytes:
    draft = params["draft"]
    assessment = execution_assessment(params)
    train_cutoff, oos_cutoff = (
        datetime.fromisoformat(params[key]) for key in ("train_cutoff", "oos_cutoff")
    )
    if (
        params["engine"] != ENGINE
        or params["max_oos_evaluations"] != 1
        or not train_sessions[-1] <= train_cutoff < oos_sessions[0]
        or oos_cutoff != oos_sessions[-1]
        or set(draft["train"]) & set(params["oos"])
    ):
        raise ValueError("LAB window or engine differs from frozen protocol")
    config = FixedThreshold(
        draft["strategy_config"]["initial_cash"],
        draft["strategy_config"]["threshold_ticks"],
        draft["cost"]["fee_ticks_per_unit_change"],
    )

    def window(
        refs: list[str],
        sessions: tuple[datetime, ...],
        cutoff: datetime,
        *,
        candidate_code: str = code,
        candidate_config: FixedThreshold = config,
        fee_multiplier: int = 1,
    ) -> dict:
        snapshots = tuple(store.get(ref, decision_time=cutoff) for ref in refs)
        if tuple(item.bar.event_time for item in snapshots) != sessions:
            raise ValueError("LAB frozen window does not match authorized sessions")
        return evaluate_window(
            candidate_code,
            snapshots,
            symbol=draft["symbol"],
            config=replace(
                candidate_config, fee_per_change=candidate_config.fee_per_change * fee_multiplier
            ),
            min_volume_lots=draft.get("min_volume_lots", 1),
            feature=strategy.get("spec", {}).get("feature", "CLOSE_DELTA"),
            sell_surcharge=draft["cost"].get("sell_surcharge_ticks_per_unit", 0) * fee_multiplier,
        )

    training = window(draft["train"], train_sessions, train_cutoff)
    policy = draft.get("evaluation_policy")
    diagnostics = []
    rolling = []

    def trial(kind: str, start: int, end: int, offset: int = 0, multiplier: int = 1) -> dict:
        refs = draft["train"][start:end]
        sessions = train_sessions[start:end]

        def compute() -> dict:
            attempt = {
                "kind": kind,
                "parent_code_digest": strategy["code_digest"],
                "status": "FAILED",
            }
            try:
                candidate = code
                digest = strategy["code_digest"]
                candidate_config = replace(config, threshold_ticks=config.threshold_ticks + offset)
                if offset:
                    altered = {
                        **draft,
                        "strategy_config": {
                            **draft["strategy_config"],
                            "threshold_ticks": candidate_config.threshold_ticks,
                        },
                    }
                    variant = compile_strategy(
                        LabStrategyInput(
                            strategy["protocol_id"], strategy["parameters_ref"], "", altered
                        ),
                        strategy["spec"],
                    )
                    candidate, digest = variant.code, variant.code_digest
                attempt["window"] = window(
                    refs,
                    sessions,
                    train_cutoff,
                    candidate_code=candidate,
                    candidate_config=candidate_config,
                    fee_multiplier=multiplier,
                )
                attempt["code_digest"] = digest
                attempt["status"] = "COMPLETED"
            except (KeyError, TypeError, ValueError):
                attempt["reason"] = "TRAINING_DIAGNOSTIC_REJECTED"
            return attempt

        return record_run(kind, refs, compute) if record_run is not None else compute()

    fold_plan = None
    if policy is not None:
        diagnostics = [
            trial("DOUBLE_FEES", 0, len(train_sessions), multiplier=2),
            trial("THRESHOLD_PLUS_ONE", 0, len(train_sessions), offset=1),
        ]
        if policy.get("version") == EVALUATION_VERSION:
            # V2: one registered FoldPlan controls the fit/purge/score boundaries.
            fold_plan = build_registered_fold_plan(draft, policy)
            for fold in fold_plan["folds"]:
                index = fold["index"]
                fit_lo, fit_hi = fold["fit_span"]
                score_lo, score_hi = fold["score_span"]
                fits = [
                    trial(f"WF{index}_FIT{offset}", fit_lo, fit_hi, offset) for offset in (0, 1)
                ]
                eligible = [
                    (Fraction(item["window"]["net_return"]), -offset)
                    for offset, item in enumerate(fits)
                    if item["status"] == "COMPLETED"
                ]
                selected = -max(eligible)[1] if len(eligible) == 2 else None
                checked = (
                    trial(f"WF{index}_VALIDATE{selected}", score_lo, score_hi, selected)
                    if selected is not None
                    else None
                )
                rolling.append({"fit": fits, "selected_offset": selected, "validation": checked})
        elif "rolling_training" in policy:
            for index, (start, validation, end) in enumerate(
                rolling_folds(len(train_sessions), policy["rolling_training"])
            ):
                fits = [
                    trial(f"WF{index}_FIT{offset}", start, start + 4, offset) for offset in (0, 1)
                ]
                eligible = [
                    (Fraction(item["window"]["net_return"]), -offset)
                    for offset, item in enumerate(fits)
                    if item["status"] == "COMPLETED"
                ]
                selected = -max(eligible)[1] if len(eligible) == 2 else None
                checked = (
                    trial(f"WF{index}_VALIDATE{selected}", validation, end, selected)
                    if selected is not None
                    else None
                )
                rolling.append({"fit": fits, "selected_offset": selected, "validation": checked})
    oos = window(params["oos"], oos_sessions, oos_cutoff)
    evaluation = (
        summarize_stock_evaluation(
            training,
            oos,
            diagnostics,
            policy,
            rolling=rolling if "rolling_training" in policy else None,
            **({"fold_plan": fold_plan} if fold_plan is not None else {}),
        )
        if policy is not None
        else None
    )
    return encode(
        {
            "engine": ENGINE,
            "scope": "LAB_OFFLINE",
            "admission": "INELIGIBLE",
            "market_assumptions": EXECUTION_PROFILE,
            **({"execution_assessment": assessment} if "execution_profile" in params else {}),
            "g6": "NOT_RUN",
            "protocol_id": strategy["protocol_id"],
            "parameters_ref": strategy["parameters_ref"],
            "code_digest": strategy["code_digest"],
            "strategy_id": strategy["strategy_id"],
            "version": strategy["version"],
            "symbol": draft["symbol"],
            "training": training,
            "oos": oos,
            **(
                {
                    "diagnostics": diagnostics,
                    "stock_evaluation": evaluation,
                    **({"fold_plan": fold_plan} if fold_plan is not None else {}),
                    **({"rolling_training": rolling} if "rolling_training" in policy else {}),
                }
                if policy is not None
                else {}
            ),
            "hypothesis_outcome": hypothesis_outcome(oos, evaluation),
        }
    )

def evaluate_sealed_candidate_oos(
    *,
    register,
    registry,
    candidate_id,
    hypothesis,
    scope,
    artifact,
    parameters,
    costs_ref,
    costs,
    train_data,
    benchmark_ref,
    engine_ref,
    bars,
    replay_config,
    attempt_id,
    started_at,
    finished_at,
) -> bytes:
    """Run one sealed candidate's outer OOS attempt through the T15 runtime."""
    from poc.research.strategy_runtime import evaluate_candidate_oos

    result = evaluate_candidate_oos(
        register=register,
        registry=registry,
        candidate_id=candidate_id,
        hypothesis=hypothesis,
        scope=scope,
        artifact=artifact,
        parameters=parameters,
        costs_ref=costs_ref,
        costs=costs,
        train_data=train_data,
        benchmark_ref=benchmark_ref,
        engine_ref=engine_ref,
        bars=bars,
        replay_config=replay_config,
        attempt_id=attempt_id,
        started_at=started_at,
        finished_at=finished_at,
    )
    candidate = register.load_candidate(candidate_id)
    return encode(
        {
            "engine": ENGINE,
            "scope": "LAB_OFFLINE",
            "admission": "INELIGIBLE",
            "runtime_engine_ref": engine_ref,
            "protocol_id": candidate.protocol_id,
            "candidate_id": candidate_id,
            "attempt_id": attempt_id,
            "evidence_digest": result["evidence_digest"],
            "ledger_digest": result["ledger_digest"],
            "summary": result["summary"],
        }
    )
