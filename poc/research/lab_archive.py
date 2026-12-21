"""Deterministic, bounded LAB feedback from the native M06 attempt ledger."""

import json
from fractions import Fraction
from hashlib import sha256

from poc.backtest.lab_stock_backtest import (
    ENGINE,
    EXECUTION_PROFILE,
    execution_assessment,
    validate_min_volume_lots,
)
from poc.backtest.lab_stock_evaluation import (
    EVALUATION_VERSION,
    build_fold_plan,
    rolling_folds,
    summarize_stock_evaluation,
    verify_fold_plan,
)
from poc.backtest.synthetic_close_accounting import validate_sell_surcharge
from poc.research.lab_strategy import encode
from poc.research.provisional_evaluation_defaults import StrategyEvaluationThresholds
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister


def _metrics(
    window: dict,
    refs: list[str],
    fee_per_unit: int,
    initial_cash: int,
    min_volume_lots: int,
    sell_surcharge: int = 0,
) -> dict:
    validate_min_volume_lots(min_volume_lots)
    validate_sell_surcharge(sell_surcharge)
    initial, rows = window["initial_cash"], window["rows"]
    if (
        type(initial) is not int
        or initial <= 0
        or initial != initial_cash
        or len(rows) != window["sessions"]
        or not 3 <= len(rows) <= 24
        or [row["ref"] for row in rows] != refs
    ):
        raise ValueError("invalid R1 window")
    cash = peak = initial
    units = target = fees = fills = completed = 0
    drawdown = Fraction(0)
    for row in rows:
        price, fill, fee = (row[key] for key in ("price", "fill_units", "fee"))
        if any(type(value) is not int for value in (price, fill, fee)) or price <= 0:
            raise ValueError("invalid ledger amount")
        order = target - units
        target = row["next_target"]
        if (
            type(row["order_units"]) is not int
            or row["order_units"] != order
            or type(target) is not int
            or target not in (0, 1)
            or fill not in (0, order)
            or fee != fee_per_unit * abs(fill) + sell_surcharge * max(-fill, 0)
        ):
            raise ValueError("invalid ledger fill")
        if min_volume_lots > 1:
            volume = row["volume_lots"]
            if type(volume) is not int or volume < 0 or (fill and volume < min_volume_lots):
                raise ValueError("ledger fill violates minimum volume")
        units += fill
        cash -= fill * price + fee
        equity = cash + units * price
        if (
            units not in (0, 1)
            or cash < 0
            or (units, cash, equity) != (row["units"], row["cash"], row["equity"])
        ):
            raise ValueError("ledger does not reconcile")
        peak = max(peak, equity)
        drawdown = max(drawdown, Fraction(peak - equity, peak))
        fees += fee
        fills += fill != 0
        completed += fill < 0  # Long/flat; only a closing fill completes a round trip.
    net = Fraction(equity - initial, initial)
    if (fees, str(net), str(drawdown)) != (
        window["fees"],
        window["net_return"],
        window["max_drawdown"],
    ):
        raise ValueError("ledger metrics do not reconcile")
    return {
        "net_return": str(net),
        "max_drawdown": str(drawdown),
        "fees": fees,
        "fills": fills,
        "completed_trades": completed,
        "final_equity": equity,
    }


def summarize_attempts(
    register: SyntheticExperimentRegister,
    protocol_id: str,
    *,
    result_digest: str | None,
    strategy: dict | None,
) -> tuple[list[dict], int, dict | None]:
    """Preserve native IDs; excess attempts remain queryable in M06, never graded."""
    records = register.attempts(protocol_id)
    count = len(records)
    attempts = []
    for record in records[:1]:
        outcome = record.outcome
        attempts.append(
            {
                "attempt_id": record.attempt_id,
                "status": outcome.kind.value if outcome else "UNFINISHED",
                "failure_code": outcome.detail
                if outcome and outcome.kind != OutcomeKind.COMPLETED
                else None,
                "evidence_digest": outcome.detail
                if outcome and outcome.kind == OutcomeKind.COMPLETED
                else None,
            }
        )
    if (
        result_digest is None
        or count != 1
        or attempts[0]["evidence_digest"] != result_digest
        or strategy is None
    ):
        return attempts, count, None
    try:
        ledger = json.loads(register.evidence(result_digest))
        if (
            ledger["engine"] != ENGINE
            or ledger["scope"] != "LAB_OFFLINE"
            or any(
                ledger[key] != strategy[key]
                for key in (
                    "protocol_id",
                    "parameters_ref",
                    "code_digest",
                    "strategy_id",
                    "version",
                )
            )
        ):
            raise ValueError("ledger scope or version mismatch")
        params = json.loads(register.evidence(records[0].protocol.parameters_ref))
        assessment = execution_assessment(params)
        if (
            ledger["market_assumptions"] != EXECUTION_PROFILE
            or ledger["admission"] != "INELIGIBLE"
            or ledger["g6"] != "NOT_RUN"
            or ("execution_assessment" in ledger or "execution_profile" in params)
            and ledger.get("execution_assessment") != assessment
        ):
            raise ValueError("LAB execution assessment mismatch")
        draft = params["draft"]
        fee = draft["cost"]["fee_ticks_per_unit_change"]
        initial = draft["strategy_config"]["initial_cash"]
        min_volume = draft.get("min_volume_lots", 1)
        surcharge = draft["cost"].get("sell_surcharge_ticks_per_unit", 0)
        training = _metrics(ledger["training"], draft["train"], fee, initial, min_volume, surcharge)
        oos = _metrics(ledger["oos"], params["oos"], fee, initial, min_volume, surcharge)
        policy = draft.get("evaluation_policy")
        enhanced = None
        if policy is not None:

            def verify_run(item, kind, refs):
                if item["kind"] != kind or item["parent_code_digest"] != strategy["code_digest"]:
                    raise ValueError("rolling trial identity mismatch")
                manifest = encode(
                    {
                        "parent": protocol_id,
                        "kind": kind,
                        "refs": refs,
                        "strategy_digest": sha256(encode(strategy)).hexdigest(),
                    }
                )
                key = sha256(manifest).hexdigest()
                child_id, attempt_id = (
                    "SYNTH-WF-" + key[:40].upper(),
                    "SYNTH-WF-RUN-" + key[:40].upper(),
                )
                child = register.protocol(child_id)
                (record,) = register.attempts(child_id)
                if (
                    item["protocol_id"] != child_id
                    or item["attempt_id"] != attempt_id
                    or record.attempt_id != attempt_id
                    or child.parameters_ref != key
                    or register.evidence(key) != manifest
                    or record.outcome is None
                    or record.outcome.kind.value != item["status"]
                ):
                    raise ValueError("missing or invalid durable diagnostic")
                if item["status"] == "COMPLETED":
                    clean = {
                        k: v for k, v in item.items() if k not in ("protocol_id", "attempt_id")
                    }
                    if register.evidence(record.outcome.detail) != encode(clean):
                        raise ValueError("diagnostic evidence mismatch")
                    mult = 2 if kind == "DOUBLE_FEES" else 1
                    _metrics(
                        item["window"], refs, fee * mult, initial, min_volume, surcharge * mult
                    )

            if policy.get("version") == EVALUATION_VERSION:
                # V2: every archive/audit recomputation uses the same frozen FoldPlan as the
                # backtest; the ledger must carry the identical plan digest.
                if not isinstance(ledger.get("fold_plan"), dict):
                    raise ValueError("fold plan missing")
                stored_plan = verify_fold_plan(ledger["fold_plan"])
                rebuilt = build_fold_plan(
                    n_train=len(draft["train"]),
                    policy=policy,
                    label_span=stored_plan["label_span"],
                    **(
                        {"max_holding": draft["horizon"]}
                        if type(draft.get("horizon")) is int
                        else {}
                    ),
                )
                if rebuilt["plan_digest"] != stored_plan["plan_digest"]:
                    raise ValueError("fold plan digest mismatch")
                fold_plan = stored_plan
                if len(ledger.get("rolling_training", [])) != fold_plan["fold_count"]:
                    raise ValueError("rolling fold count mismatch")
                for item, kind in zip(
                    ledger["diagnostics"], policy["training_diagnostics"], strict=True
                ):
                    verify_run(item, kind, draft["train"])
                for fold, obs in zip(fold_plan["folds"], ledger["rolling_training"], strict=True):
                    index = fold["index"]
                    fit_lo, fit_hi = fold["fit_span"]
                    score_lo, score_hi = fold["score_span"]
                    for offset, item in enumerate(obs["fit"]):
                        verify_run(item, f"WF{index}_FIT{offset}", draft["train"][fit_lo:fit_hi])
                    if len(obs["fit"]) != 2:
                        raise ValueError("rolling candidate count mismatch")
                    eligible = [
                        (Fraction(item["window"]["net_return"]), -offset)
                        for offset, item in enumerate(obs["fit"])
                        if item["status"] == "COMPLETED"
                    ]
                    selected = -max(eligible)[1] if len(eligible) == 2 else None
                    if obs["selected_offset"] != selected:
                        raise ValueError("rolling training selection mismatch")
                    if selected is not None:
                        verify_run(
                            obs["validation"],
                            f"WF{index}_VALIDATE{selected}",
                            draft["train"][score_lo:score_hi],
                        )
                    elif obs["validation"] is not None:
                        raise ValueError("invalid failed fold")
            elif "rolling_training" in policy:
                folds = rolling_folds(len(draft["train"]), policy["rolling_training"])
                if len(ledger["rolling_training"]) != len(folds):
                    raise ValueError("rolling fold count mismatch")
                for item, kind in zip(
                    ledger["diagnostics"], policy["training_diagnostics"], strict=True
                ):
                    verify_run(item, kind, draft["train"])
                for index, ((start, validation, end), fold) in enumerate(
                    zip(folds, ledger["rolling_training"], strict=True)
                ):
                    for offset, item in enumerate(fold["fit"]):
                        verify_run(
                            item, f"WF{index}_FIT{offset}", draft["train"][start : start + 4]
                        )
                    if len(fold["fit"]) != 2:
                        raise ValueError("rolling candidate count mismatch")
                    eligible = [
                        (Fraction(item["window"]["net_return"]), -offset)
                        for offset, item in enumerate(fold["fit"])
                        if item["status"] == "COMPLETED"
                    ]
                    selected = -max(eligible)[1] if len(eligible) == 2 else None
                    if fold["selected_offset"] != selected:
                        raise ValueError("rolling training selection mismatch")
                    if selected is not None:
                        verify_run(
                            fold["validation"],
                            f"WF{index}_VALIDATE{selected}",
                            draft["train"][validation:end],
                        )
                    elif fold["validation"] is not None:
                        raise ValueError("invalid failed fold")
            for item in ledger["diagnostics"]:
                if item["parent_code_digest"] != strategy["code_digest"] or item["status"] not in (
                    "FAILED",
                    "COMPLETED",
                ):
                    raise ValueError("diagnostic scope mismatch")
                if item["status"] == "COMPLETED":
                    multiplier = 2 if item["kind"] == "DOUBLE_FEES" else 1
                    _metrics(
                        item["window"],
                        draft["train"],
                        fee * multiplier,
                        initial,
                        min_volume,
                        surcharge * multiplier,
                    )
            enhanced = summarize_stock_evaluation(
                ledger["training"],
                ledger["oos"],
                ledger["diagnostics"],
                policy,
                rolling=ledger["rolling_training"] if "rolling_training" in policy else None,
                **({"fold_plan": ledger["fold_plan"]} if "fold_plan" in ledger else {}),
            )
            if ledger["stock_evaluation"] != enhanced:
                raise ValueError("stock evaluation mismatch")

    except (KeyError, TypeError, ValueError):
        return attempts, count, None
    limits = StrategyEvaluationThresholds()
    net, drawdown = Fraction(oos["net_return"]), Fraction(oos["max_drawdown"])
    failures = [
        code
        for code, breached in (
            ("CASH_BASELINE_NOT_EXCEEDED", net <= 0),
            ("RETURN_BELOW_PLACEHOLDER", net * 100 < limits.min_total_return_pct),
            ("DRAWDOWN_ABOVE_PLACEHOLDER", drawdown * 100 > limits.max_drawdown_pct),
            ("TOO_FEW_COMPLETED_TRADES", oos["completed_trades"] < limits.min_completed_trades),
        )
        if breached
    ]
    return (
        attempts,
        count,
        {
            "training": training,
            "oos": {
                **oos,
                "terminal_status": (
                    attempts[0]["status"]
                    if attempts and len(attempts) == 1 and count == 1
                    else None
                ),
                "evidence_refs": [result_digest],
            },
            "hypothesis_outcome": "SUPPORTED_ON_FIXTURE" if net > 0 else "FALSIFIED_ON_FIXTURE",
            "thresholds": "TBD-006_PLACEHOLDER",
            "execution_assessment": assessment,
            **({"stock_evaluation": enhanced} if enhanced is not None else {}),
            **(
                {
                    "rolling_training": [
                        {
                            "selected_offset": fold["selected_offset"],
                            "attempt_ids": [
                                item["attempt_id"]
                                for item in fold["fit"]
                                + ([fold["validation"]] if fold["validation"] is not None else [])
                            ],
                            "validation_return": fold["validation"]
                            .get("window", {})
                            .get("net_return")
                            if fold["validation"]
                            else None,
                            **(
                                {"fold_record": ledger["stock_evaluation"]["rolling_folds"][index]}
                                if "rolling_folds" in ledger.get("stock_evaluation", {})
                                and index < len(ledger["stock_evaluation"]["rolling_folds"])
                                else {}
                            ),
                        }
                        for index, fold in enumerate(ledger["rolling_training"])
                    ]
                }
                if policy is not None and "rolling_training" in policy
                else {}
            ),
            "failure_codes": enhanced["failure_codes"] if enhanced is not None else failures,
        },
    )
