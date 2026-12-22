"""Provisional, configurable local defaults for four pending decisions.

Covers TBD-006 (strategy evaluation thresholds), TBD-007 (eight-dimension
weights), TBD-009 (data-quality score thresholds) and TBD-016 (composite score
normalization). Every value is a PLACEHOLDER for local synthetic research:
explicit, deterministic, overridable by caller or JSON config, and explicitly
NOT a final decision, formal engine calibration or acceptance criterion.

TBD-007/009 reuse the data layer constants as the single source of truth for
the shipped defaults; the runtime may override them through EvaluationConfig.
TBD-006/016 are new, self-contained and independently testable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any

from poc.data.synthetic_quality import (
    ADMISSION_CANDIDATE_THRESHOLD,
    EXPLORATORY_THRESHOLD,
    WEIGHTS,
)

PROVISIONAL = True
IS_FINAL = False
DEFAULTS_VERSION = 1
_CENT = Decimal("0.01")
_DIMENSIONS = (
    "completeness",
    "accuracy",
    "consistency",
    "time_accuracy",
    "timeliness",
    "uniqueness",
    "traceability",
    "rule_compliance",
)


class EvaluationConfigError(ValueError):
    """The supplied config file cannot be loaded or validated."""


@dataclass(frozen=True, slots=True)
class StrategyEvaluationThresholds:
    """TBD-006 placeholder gates; a strategy passes only if all gates hold."""

    min_total_return_pct: Decimal = Decimal(0)
    max_drawdown_pct: Decimal = Decimal(20)
    min_completed_trades: int = 1

    def __post_init__(self) -> None:
        for field in ("min_total_return_pct", "max_drawdown_pct"):
            value = getattr(self, field)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{field} must be a finite Decimal")
        if self.max_drawdown_pct < Decimal(0):
            raise ValueError("max_drawdown_pct must be nonnegative")
        if type(self.min_completed_trades) is not int or self.min_completed_trades < 0:
            raise ValueError("min_completed_trades must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class CompositeNormalization:
    """TBD-016 placeholder: linear min-max clamp onto a 0-100 centiscore."""

    worst: Decimal
    best: Decimal

    def __post_init__(self) -> None:
        for field in ("worst", "best"):
            value = getattr(self, field)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{field} must be a finite Decimal")
        if self.worst == self.best:
            raise ValueError("worst and best must differ")

    def normalize(self, value: Decimal) -> Decimal:
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError("value must be a finite Decimal")
        ratio = (value - self.worst) / (self.best - self.worst)
        ratio = max(Decimal(0), min(Decimal(1), ratio))
        return (ratio * Decimal(100)).quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class DataQualityThresholds:
    """TBD-009 configurable data-quality disposition thresholds."""

    admission_candidate: Decimal = ADMISSION_CANDIDATE_THRESHOLD
    exploratory: Decimal = EXPLORATORY_THRESHOLD

    def __post_init__(self) -> None:
        for field in ("admission_candidate", "exploratory"):
            value = getattr(self, field)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{field} must be a finite Decimal")
            if value < Decimal(0) or value > Decimal(100):
                raise ValueError(f"{field} must be within 0..100")
        if self.admission_candidate <= self.exploratory:
            raise ValueError("admission_candidate must exceed exploratory")


@dataclass(frozen=True, slots=True)
class EvaluationConfig:
    """All four provisional decisions in one overridable, digestible config."""

    strategy: StrategyEvaluationThresholds
    weights: dict[str, Decimal]
    data_quality: DataQualityThresholds
    return_normalization: CompositeNormalization
    drawdown_normalization: CompositeNormalization
    source: str = "builtin-defaults"

    def __post_init__(self) -> None:
        if not isinstance(self.strategy, StrategyEvaluationThresholds):
            raise TypeError("typed strategy thresholds required")
        if not isinstance(self.data_quality, DataQualityThresholds):
            raise TypeError("typed data-quality thresholds required")
        if not isinstance(self.return_normalization, CompositeNormalization) or not isinstance(
            self.drawdown_normalization, CompositeNormalization
        ):
            raise TypeError("typed normalization required")
        validate_weights(self.weights)
        if not isinstance(self.source, str) or not self.source:
            raise ValueError("source required")


def validate_weights(weights: Any) -> dict[str, Decimal]:
    """Return a validated weight mapping; sums to 100 and covers all dimensions."""
    if not isinstance(weights, dict) or set(weights) != set(_DIMENSIONS):
        raise ValueError("weights must cover exactly the eight dimensions")
    for name, value in weights.items():
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f"{name} weight must be a finite Decimal")
        if value < Decimal(0):
            raise ValueError(f"{name} weight must be nonnegative")
    if sum(weights.values(), Decimal(0)) != Decimal(100):
        raise ValueError("weights must sum to 100")
    return dict(weights)


DEFAULT_STRATEGY_THRESHOLDS = StrategyEvaluationThresholds()
DEFAULT_RETURN_NORMALIZATION = CompositeNormalization(worst=Decimal(0), best=Decimal(20))
DEFAULT_DRAWDOWN_NORMALIZATION = CompositeNormalization(worst=Decimal(20), best=Decimal(0))
DEFAULT_DATA_QUALITY = DataQualityThresholds()
DEFAULT_CONFIG = EvaluationConfig(
    strategy=DEFAULT_STRATEGY_THRESHOLDS,
    weights=dict(WEIGHTS),
    data_quality=DEFAULT_DATA_QUALITY,
    return_normalization=DEFAULT_RETURN_NORMALIZATION,
    drawdown_normalization=DEFAULT_DRAWDOWN_NORMALIZATION,
)


def evaluate_strategy_metrics(
    *,
    total_return_pct: Decimal,
    max_drawdown_pct: Decimal,
    completed_trades: int,
    thresholds: StrategyEvaluationThresholds = DEFAULT_STRATEGY_THRESHOLDS,
) -> tuple[bool, tuple[str, ...]]:
    """Apply the provisional TBD-006 gates; return pass flag and all failures."""
    for field, value in (
        ("total_return_pct", total_return_pct),
        ("max_drawdown_pct", max_drawdown_pct),
    ):
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f"{field} must be a finite Decimal")
    if type(completed_trades) is not int or completed_trades < 0:
        raise ValueError("completed_trades must be a nonnegative integer")
    if not isinstance(thresholds, StrategyEvaluationThresholds):
        raise TypeError("typed thresholds required")

    failures: list[str] = []
    if total_return_pct < thresholds.min_total_return_pct:
        failures.append(
            f"total_return_pct {total_return_pct} below {thresholds.min_total_return_pct}"
        )
    if max_drawdown_pct > thresholds.max_drawdown_pct:
        failures.append(f"max_drawdown_pct {max_drawdown_pct} above {thresholds.max_drawdown_pct}")
    if completed_trades < thresholds.min_completed_trades:
        failures.append(
            f"completed_trades {completed_trades} below {thresholds.min_completed_trades}"
        )
    return (not failures), tuple(failures)


def weighted_composite(
    scores: dict[str, Decimal], weights: dict[str, Decimal] = WEIGHTS
) -> Decimal:
    """TBD-016 composite: weighted sum of centiscores over the eight dimensions."""
    validate_weights(weights)
    if set(scores) != set(weights):
        raise ValueError("scores and weights must cover the same dimensions")
    for name, score in scores.items():
        if not isinstance(score, Decimal) or not score.is_finite():
            raise ValueError(f"{name} score must be a finite Decimal")
        if score < Decimal(0) or score > Decimal(100):
            raise ValueError(f"{name} score must be within 0..100")
    total = sum((weights[name] * score for name, score in scores.items()), Decimal(0))
    return (total / Decimal(100)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise EvaluationConfigError(f"{field} must be a decimal string or integer")
    try:
        parsed = Decimal(value)
    except Exception as exc:
        raise EvaluationConfigError(f"{field} is not a valid decimal") from exc
    if not parsed.is_finite():
        raise EvaluationConfigError(f"{field} must be finite")
    return parsed


def load_evaluation_config(path: Path) -> EvaluationConfig:
    """Load config from JSON: missing sections use defaults, unknown keys rejected."""
    if not isinstance(path, Path) or not path.is_file():
        raise EvaluationConfigError("config file not found")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationConfigError("config file is not valid UTF-8 JSON") from exc
    if not isinstance(document, dict):
        raise EvaluationConfigError("config root must be an object")
    allowed = {
        "strategy",
        "weights",
        "data_quality",
        "return_normalization",
        "drawdown_normalization",
    }
    unknown = set(document) - allowed
    if unknown:
        raise EvaluationConfigError(f"unknown config sections: {sorted(unknown)}")

    base = DEFAULT_CONFIG
    cfg = base

    strategy_doc = document.get("strategy")
    if strategy_doc is not None:
        if not isinstance(strategy_doc, dict):
            raise EvaluationConfigError("strategy must be an object")
        s_unknown = set(strategy_doc) - {
            "min_total_return_pct",
            "max_drawdown_pct",
            "min_completed_trades",
        }
        if s_unknown:
            raise EvaluationConfigError(f"unknown strategy keys: {sorted(s_unknown)}")
        fields = {
            "min_total_return_pct": _decimal(
                strategy_doc["min_total_return_pct"], "strategy.min_total_return_pct"
            )
            if "min_total_return_pct" in strategy_doc
            else base.strategy.min_total_return_pct,
            "max_drawdown_pct": _decimal(
                strategy_doc["max_drawdown_pct"], "strategy.max_drawdown_pct"
            )
            if "max_drawdown_pct" in strategy_doc
            else base.strategy.max_drawdown_pct,
            "min_completed_trades": strategy_doc.get(
                "min_completed_trades", base.strategy.min_completed_trades
            ),
        }
        try:
            cfg = replace(cfg, strategy=StrategyEvaluationThresholds(**fields))
        except ValueError as exc:
            raise EvaluationConfigError(f"invalid strategy: {exc}") from exc

    weights_doc = document.get("weights")
    if weights_doc is not None:
        if not isinstance(weights_doc, dict):
            raise EvaluationConfigError("weights must be an object")
        w_unknown = set(weights_doc) - set(_DIMENSIONS)
        if w_unknown:
            raise EvaluationConfigError(f"unknown weight dimensions: {sorted(w_unknown)}")
        merged = dict(base.weights)
        for name, value in weights_doc.items():
            merged[name] = _decimal(value, f"weights.{name}")
        try:
            cfg = replace(cfg, weights=validate_weights(merged))
        except ValueError as exc:
            raise EvaluationConfigError(f"invalid weights: {exc}") from exc

    dq_doc = document.get("data_quality")
    if dq_doc is not None:
        if not isinstance(dq_doc, dict):
            raise EvaluationConfigError("data_quality must be an object")
        d_unknown = set(dq_doc) - {"admission_candidate", "exploratory"}
        if d_unknown:
            raise EvaluationConfigError(f"unknown data_quality keys: {sorted(d_unknown)}")
        dq_fields = {
            "admission_candidate": _decimal(
                dq_doc["admission_candidate"], "data_quality.admission_candidate"
            )
            if "admission_candidate" in dq_doc
            else base.data_quality.admission_candidate,
            "exploratory": _decimal(dq_doc["exploratory"], "data_quality.exploratory")
            if "exploratory" in dq_doc
            else base.data_quality.exploratory,
        }
        try:
            cfg = replace(cfg, data_quality=DataQualityThresholds(**dq_fields))
        except ValueError as exc:
            raise EvaluationConfigError(f"invalid data_quality: {exc}") from exc

    for key, attr, base_value in (
        ("return_normalization", "return_normalization", base.return_normalization),
        ("drawdown_normalization", "drawdown_normalization", base.drawdown_normalization),
    ):
        norm_doc = document.get(key)
        if norm_doc is None:
            continue
        if not isinstance(norm_doc, dict) or set(norm_doc) - {"worst", "best"}:
            raise EvaluationConfigError(f"{key} must be an object with worst/best only")
        n_fields = {
            "worst": _decimal(norm_doc["worst"], f"{key}.worst")
            if "worst" in norm_doc
            else base_value.worst,
            "best": _decimal(norm_doc["best"], f"{key}.best")
            if "best" in norm_doc
            else base_value.best,
        }
        try:
            cfg = replace(cfg, **{attr: CompositeNormalization(**n_fields)})
        except ValueError as exc:
            raise EvaluationConfigError(f"invalid {key}: {exc}") from exc

    return replace(cfg, source=str(path.resolve()))


def config_manifest(config: EvaluationConfig = DEFAULT_CONFIG) -> dict[str, object]:
    """Deterministic manifest of an evaluation config and its origin."""
    return {
        "version": DEFAULTS_VERSION,
        "provisional": PROVISIONAL,
        "is_final": IS_FINAL,
        "source": config.source,
        "TBD-006": {
            "min_total_return_pct": str(config.strategy.min_total_return_pct),
            "max_drawdown_pct": str(config.strategy.max_drawdown_pct),
            "min_completed_trades": config.strategy.min_completed_trades,
        },
        "TBD-007": {
            "weights": {name: str(value) for name, value in sorted(config.weights.items())},
            "sum": str(sum(config.weights.values(), Decimal(0))),
        },
        "TBD-009": {
            "admission_candidate": str(config.data_quality.admission_candidate),
            "exploratory": str(config.data_quality.exploratory),
        },
        "TBD-016": {
            "method": "linear-min-max-clamp-centiscore",
            "return": [
                str(config.return_normalization.worst),
                str(config.return_normalization.best),
            ],
            "drawdown": [
                str(config.drawdown_normalization.worst),
                str(config.drawdown_normalization.best),
            ],
        },
    }


def config_digest(config: EvaluationConfig = DEFAULT_CONFIG) -> str:
    """Stable SHA-256 over a config value (source excluded so content-only digest)."""
    value = config_manifest(config)
    value = dict(value)
    value.pop("source", None)
    return sha256(repr(value).encode("utf-8")).hexdigest()


def provisional_defaults_manifest() -> dict[str, object]:
    """Backward-compatible alias: manifest of the shipped defaults."""
    return config_manifest(DEFAULT_CONFIG)


def provisional_defaults_digest() -> str:
    """Backward-compatible alias: digest of the shipped defaults."""
    return config_digest(DEFAULT_CONFIG)


def render_provisional_defaults_markdown(config: EvaluationConfig = DEFAULT_CONFIG) -> str:
    """Decision-proposal report section; states explicitly that nothing is final."""
    s = config.strategy
    dq = config.data_quality
    rn = config.return_normalization
    dn = config.drawdown_normalization
    return "\n".join(
        [
            "## 待决策项评价配置（非最终，可配置）",
            "",
            "- 性质：本地合成研究用的占位默认值，可覆盖；不是正式评价口径、不是验收结论。",
            f"- 配置来源：`{config.source}`。",
            (
                "- TBD-006 策略评价阈值：总收益率 ≥ "
                f"{s.min_total_return_pct}% / 最大回撤 ≤ "
                f"{s.max_drawdown_pct}% / 完成交易 ≥ "
                f"{s.min_completed_trades} 笔。"
            ),
            (
                "- TBD-007 八维权重："
                + "、".join(f"{n} {config.weights[n]}" for n in _DIMENSIONS)
                + f"，合计 {sum(config.weights.values(), Decimal(0))}。"
            ),
            (
                f"- TBD-009 数据质量阈值：准入候选 ≥ {dq.admission_candidate}，"
                f"探索下限 ≥ {dq.exploratory}（低于下限隔离）。"
            ),
            (
                "- TBD-016 归一化：线性 min-max 映射到 0–100，越界截断，ROUND_HALF_UP 两位小数；"
                f"收益 worst={rn.worst}/best={rn.best}，回撤 worst={dn.worst}/best={dn.best}，"
                "综合分按八维权重加权。"
            ),
            f"- 生效配置摘要：`{config_digest(config)}`（版本 {DEFAULTS_VERSION}）。",
        ]
    )


def stock_assessment_policy(
    stress_version: str, cases: tuple[str, ...], metric_version: str
) -> dict:
    """PRD §10 stock strategy ranking. Separate from data-quality weighting."""
    return {
        "version": "LAB_STOCK_8D_V1",
        "market": "STOCK",
        "frequency": "1d",
        "status": "PROVISIONAL",
        "ranking_only": True,
        "periods_per_year": 252,
        "annual_rf_bps": 0,
        "compound": "SYNTHETIC_CLOSE",
        "metric_version": metric_version,
        "serial_correlation": "DESCRIPTIVE_UNADJUSTED",
        "stress_cases": list(cases),
        "stress_version": stress_version,
        "stress_sample": "TRAIN",
        "thresholds": config_manifest()["TBD-006"],
        "normalization": config_manifest()["TBD-016"],
        "require_positive_oos": True,
        "weights": {
            "return": 10,
            "risk_adjusted": 20,
            "risk": 15,
            "trading": 5,
            "robustness": 15,
            "oos": 15,
            "feasibility": 10,
            "statistical": 10,
        },
        "stop": "ANY_HARD_FAILURE_OR_INCOMPLETE_OR_FAMILY_LIMIT",
        "inference": "NO_VALIDATED_NULL_OR_INDEPENDENCE",
        "research_qualified": False,
    }
