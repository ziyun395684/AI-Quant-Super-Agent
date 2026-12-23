"""Read-only eight-dimensional evaluation over the registered T21 paired accounts."""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from poc.backtest.outer_study import execute_study, reconcile_study
from poc.backtest.stock_metric_dictionary import account_metrics
from poc.research.feedback_semantics import normalize_feedback
from poc.research.hypothesis_contract import assess_stock_risk
from poc.research.provisional_evaluation_defaults import DEFAULT_CONFIG
from poc.research.trial_ledger import TrialLimit

# A controlled daily simulation supplies neither a validated null nor independent samples.
_INFERENCE = {
    "effective_sample_size": ("observations", "DEPENDENCE_UNKNOWN"),
    "confidence_interval": ("return", "NO_VALID_RESAMPLING_LAW"),
    "dsr": ("probability", "NO_INDEPENDENT_TRIAL_DISTRIBUTION"),
    "pbo": ("probability", "NO_COMBINATORIAL_SPLIT_PANEL"),
    "dependent_bootstrap": ("return", "BLOCK_LENGTH_NOT_VALIDATED"),
    "multiplicity": ("probability", "NO_CALIBRATED_FAMILY_P_VALUES"),
}


def _metric(name, value, n, reason=None, *, unit="return", direction="lower"):
    return {
        "definition": name,
        "version": "LAB_STOCK_8D_V1",
        "value": value,
        "status": "EVALUATED" if value is not None else "NOT_EVALUATED",
        "observations": n,
        "denominator": "sealed fold" if value is not None else None,
        "unit": unit,
        "frequency": "fold",
        "direction": direction,
        "reason": reason,
    }


def _dimensions(metrics, stress, policy):
    names = {
        "return": "net_return gross_return net_profit trade_expectancy annualized_return fees",
        "risk_adjusted": "sharpe calmar sortino omega",
        "risk": "max_drawdown average_drawdown drawdown_duration recovery_time volatility var_95 cvar_95 max_daily_loss",
        "trading": "completed_trades open_units win_rate payoff_ratio profit_factor max_consecutive_losses turnover holding_time capital_utilization",
        "robustness": " ".join(stress),
        "oos": "net_return sharpe calmar return_decay",
        "feasibility": "fill_rate capacity slippage liquidity",
        "statistical": " ".join(_INFERENCE),
    }
    dims = {}
    for key, items in names.items():
        keys = items.split()
        missing = [k for k in keys if metrics[k]["value"] is None]
        dims[key] = {
            "metrics": keys,
            "weight_pct": policy["weights"][key],
            "missing": missing,
            "status": "NOT_EVALUATED" if missing else "EVALUATED",
            "score": None,
        }
    # Use only existing provisional centiscore scales. Do not redistribute missing weights.
    for dimension, key, scale in (
        ("return", "net_return", DEFAULT_CONFIG.return_normalization),
        ("risk", "max_drawdown", DEFAULT_CONFIG.drawdown_normalization),
    ):
        if not dims[dimension]["missing"]:
            dims[dimension]["score"] = float(
                scale.normalize(Decimal(str(metrics[key]["value"])) * 100)
            )
    return dims


def _fold(fold, policy, *, limit):
    return {
        "fold": fold["fold"],
        "outer_id": fold["outer_id"],
        "version": fold["version"],
        **fold_evidence(fold, policy, limit=limit),
    }


def fold_evidence(fold, policy, *, limit):
    """Derive descriptive evidence solely from sealed account and diagnostic rows."""
    score = fold["score"]
    metrics = account_metrics(
        score, periods_per_year=policy["periods_per_year"], annual_rf_bps=policy["annual_rf_bps"]
    )
    train = next(x["result"] for x in fold["fits"] if x["version"] == fold["version"])
    ref = Fraction(train["net_return"])
    net = Fraction(score["net_return"])
    metrics["return_decay"] = _metric(
        "training net return minus outer net return", float(ref - net), 2
    )
    for key, (unit, reason) in _INFERENCE.items():
        metrics[key] = _metric(
            key, None, score["sample"]["daily_intervals"], reason, unit=unit, direction="context"
        )
    stress = {}
    for case, diag in fold["diagnostics"].items():
        result = diag["result"]
        stress[case] = {"attempt_id": diag["attempt_id"], **result}
        available = result["status"] == "EVALUATED" and result["triggered"]
        delta = float(ref - Fraction(result["net_return"])) if available else None
        metrics[case + "_impact"] = _metric(
            "training net minus " + case + " net",
            delta,
            2,
            None if available else result["reason"] or "NOT_TRIGGERED",
        )
    dims = _dimensions(metrics, [name + "_impact" for name in stress], policy)
    review = assess_stock_risk(
        net_return=net,
        max_drawdown=Fraction(score["max_drawdown"]),
        completed_trades=score["completed_trades"],
    )
    codes = list(review.reason_codes)
    if codes:
        codes.append("VETO")
    if Fraction(score["gross_return"]) > 0 and net <= 0:
        codes.append("COST_SENSITIVE")
    if limit:
        codes.append("STOP")
    feedback = normalize_feedback(
        {"oos": score},
        codes,
        "VALID",
        context={"source_digest": fold["version"], "evidence_refs": [fold["outer_id"]]},
    )
    return {
        "metrics": metrics,
        "stress": stress,
        "dimensions": dims,
        "feedback": feedback,
        "risk": {"status": review.status.value, "reason_codes": list(review.reason_codes)},
        "composite": None,
        "composite_reason": "MISSING_FEASIBILITY_AND_INFERENCE",
        "training_net": str(ref),
        "sample": score["sample"],
    }


def _report(book):
    policy = book["manifest"].get("assessment")
    if not policy:
        raise ValueError("stock assessment was not preregistered")
    limit = (
        book["family_statistical_trials"] >= book["manifest"]["trial_limit"]
        or book["family_compute_runs"] >= book["manifest"]["compute_limit"]
    )
    folds = [_fold(f, policy, limit=limit) for f in book["folds"]]
    reasons = list(dict.fromkeys(x for f in folds for x in f["risk"]["reason_codes"]))
    insufficient = any(
        f["metrics"]["completed_trades"]["value"] < policy["thresholds"]["min_completed_trades"]
        for f in folds
    )
    if reasons:
        status, reason = "HARD_LINE_FAILED", "A07_VETO"
    elif limit:
        status, reason = "STOP_LIMIT", "FAMILY_LIMIT"
    elif insufficient:
        status, reason = "NOT_EVALUATED", "INSUFFICIENT_ROUND_TRIPS"
    else:
        status, reason = "EXPLORATORY_PASS", None
    primary = next((f for f in folds if f["risk"]["reason_codes"]), None)
    if primary is None:
        primary = next(
            (f for f in folds if not f["metrics"]["completed_trades"]["value"]), folds[-1]
        )
    return {
        **{
            k: book[k]
            for k in (
                "protocol_id",
                "family_id",
                "mission",
                "compute_runs",
                "statistical_trials",
                "family_compute_runs",
                "family_statistical_trials",
            )
        },
        "status": status,
        "stop": reason is not None,
        "stop_reason": reason,
        "limit_reached": limit,
        "policy": policy,
        "folds": folds,
        "feedback": primary["feedback"],
        "risk": {"status": "REJECT" if reasons else "PASS", "reason_codes": reasons},
        "research_qualified": False,
        "market_executability": "NOT_EVALUATED",
        "promotion_allowed": False,
        "independent_windows": None,
        "window_count": len(folds),
        "statistical_significance": "NOT_EVALUATED",
    }


def read_stock_assessment(protocol_id, *, ledger_path, execution_path):
    return _report(
        reconcile_study(protocol_id, ledger_path=ledger_path, execution_path=execution_path)
    )


def run_assessment(study, *, ledger_path, execution_path, score, guard=None):
    previous = None
    try:
        book = execute_study(
            replace(study, assessment=True),
            ledger_path=ledger_path,
            execution_path=execution_path,
            score=score,
            guard=guard,
        )
    except TrialLimit as exc:
        previous = exc.previous
        reason, status, codes = "FAMILY_LIMIT", "STOP_LIMIT", ["STOP", "ATTEMPT_LIMIT_EXCEEDED"]
    else:
        if book["status"] == "EVALUATED":
            return _report(book)
        reason, status, codes = book["reason"], "NOT_EVALUATED", ["NO_NEW_EVIDENCE"]
    refs = [previous] if previous else []
    return {
        "status": status,
        "stop": True,
        "stop_reason": reason,
        "protocol_id": None,
        "feedback": normalize_feedback(None, codes, "MISSING", context={"evidence_refs": refs}),
        "risk": {"status": "NOT_EVALUATED", "reason_codes": [reason]},
        "research_qualified": False,
        "promotion_allowed": False,
        "folds": [],
        "statistical_trials": 0,
        "compute_runs": 0,
    }
