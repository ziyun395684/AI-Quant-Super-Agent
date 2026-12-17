"""Deterministic automatic analysis of local research results.

Reads only frozen protocols and digest-verified result evidence from the local
M06 register. Applies the provisional TBD-006 gates from the effective
evaluation config and derives attribution metrics arithmetically from the
recorded equity points. No model calls, no estimation, no formal evaluation.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.research.local_daily_experiment import RESULT_FORMAT
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    IS_FINAL,
    PROVISIONAL,
    EvaluationConfig,
    config_digest,
    evaluate_strategy_metrics,
)
from poc.research.synthetic_experiment_register import (
    AttemptRecord,
    OutcomeKind,
    SyntheticExperimentRegister,
)

ANALYSIS_VERSION = "aqs-local-result-analysis-v1"
BOUNDARY = (
    "本分析仅基于本地实验登记库中已冻结协议与摘要校验后的结果证据，按可配置的 TBD-006 占位门槛"
    "做确定性判定与算术归因；不调用模型、不补充未记录数据，不构成正式评价口径、验收结论或研究级资格。"
)


class ResearchAnalysisRejected(ValueError):
    """The register holds evidence this analyzer cannot describe faithfully."""


class AnalysisVerdict(StrEnum):
    PASS_PROVISIONAL = "PASS_PROVISIONAL"
    FAIL_PROVISIONAL = "FAIL_PROVISIONAL"
    NOT_COMPLETED = "NOT_COMPLETED"


@dataclass(frozen=True, slots=True)
class AttemptAnalysis:
    protocol_id: str
    attempt_id: str
    outcome_kind: OutcomeKind | None
    outcome_detail: str | None
    verdict: AnalysisVerdict
    evidence_digest: str | None = None
    dataset_version: int | None = None
    initial_cash: int | None = None
    threshold_ticks: int | None = None
    fee_per_change: int | None = None
    total_return: Fraction | None = None
    max_drawdown: Fraction | None = None
    total_fees: int | None = None
    fee_drag: Fraction | None = None
    pre_fee_equity_change: Fraction | None = None
    end_equity: int | None = None
    equity_change: int | None = None
    point_count: int | None = None
    holding_points: int | None = None
    holding_ratio: Fraction | None = None
    buy_events: int | None = None
    completed_trades: int | None = None
    failed_gates: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProtocolAnalysis:
    protocol_id: str
    frozen_at: datetime
    hypothesis_ref: str
    evaluation_ref: str
    strategy_ref: str
    parameters_ref: str
    attempts: tuple[AttemptAnalysis, ...]
    completed_count: int
    failed_count: int
    cancelled_count: int
    unfinished_count: int
    best_attempt_id: str | None
    next_action: str


@dataclass(frozen=True, slots=True)
class ResearchResultAnalysis:
    config: EvaluationConfig
    protocols: tuple[ProtocolAnalysis, ...]


@dataclass(frozen=True, slots=True)
class _Evidence:
    dataset_version: int
    initial_cash: int
    threshold_ticks: int
    fee_per_change: int
    point_count: int
    holding_points: int
    buy_events: int
    completed_trades: int
    total_fees: int
    end_equity: int
    total_return: Fraction
    max_drawdown: Fraction


def _fraction(value: object, label: str) -> Fraction:
    if (
        type(value) is not list
        or len(value) != 2
        or any(type(part) is not int for part in value)
        or value[1] <= 0
    ):
        raise ResearchAnalysisRejected(f"{label} is malformed")
    return Fraction(value[0], value[1])


def _parse_result_evidence(payload: bytes) -> _Evidence:
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResearchAnalysisRejected("experiment evidence is not JSON") from exc
    if not isinstance(document, list) or len(document) != 7 or document[0] != RESULT_FORMAT:
        raise ResearchAnalysisRejected("unsupported experiment evidence format")
    _, dataset_version, config, points, total_fees, total_return_raw, drawdown_raw = document
    if (
        type(dataset_version) is not int
        or type(config) is not list
        or len(config) != 3
        or any(type(value) is not int for value in config)
        or type(points) is not list
        or not points
        or type(total_fees) is not int
        or total_fees < 0
    ):
        raise ResearchAnalysisRejected("experiment evidence fields are malformed")
    initial_cash, threshold_ticks, fee_per_change = config
    if initial_cash <= 0 or threshold_ticks <= 0 or fee_per_change < 0:
        raise ResearchAnalysisRejected("experiment config is invalid")
    total_return = _fraction(total_return_raw, "total return")
    max_drawdown = _fraction(drawdown_raw, "max drawdown")
    if max_drawdown < 0:
        raise ResearchAnalysisRejected("max drawdown is malformed")

    running_units = 0
    fee_sum = 0
    buy_events = 0
    completed_trades = 0
    holding_points = 0
    peak = initial_cash
    drawdown = Fraction(0)
    previous_equity = initial_cash
    for index, point in enumerate(points):
        if type(point) is not list or len(point) != 8:
            raise ResearchAnalysisRejected("experiment equity point is malformed")
        symbol, event_time, close_ticks, units, trade_units, fee, cash, equity = point
        if type(symbol) is not str or not symbol or type(event_time) is not str or not event_time:
            raise ResearchAnalysisRejected("experiment equity point labels are malformed")
        values = (close_ticks, units, trade_units, fee, cash, equity)
        if any(type(value) is not int for value in values):
            raise ResearchAnalysisRejected(f"experiment equity point {index} is not integral")
        if close_ticks <= 0 or units < 0 or fee < 0:
            raise ResearchAnalysisRejected(f"experiment equity point {index} is invalid")
        if equity != cash + units * close_ticks:
            raise ResearchAnalysisRejected(f"experiment equity point {index} is inconsistent")
        running_units += trade_units
        fee_sum += fee
        if trade_units > 0:
            buy_events += 1
        elif trade_units < 0:
            completed_trades += 1
        if units > 0:
            holding_points += 1
        peak = max(peak, equity)
        drawdown = max(drawdown, Fraction(peak - equity, peak))
        previous_equity = equity
    if running_units != points[-1][3]:
        raise ResearchAnalysisRejected("recorded trades do not sum to the final position")
    if fee_sum != total_fees:
        raise ResearchAnalysisRejected("recorded fees do not sum to total fees")
    if total_return != Fraction(previous_equity - initial_cash, initial_cash):
        raise ResearchAnalysisRejected("total return is inconsistent with recorded equity")
    if max_drawdown != drawdown:
        raise ResearchAnalysisRejected("max drawdown is inconsistent with recorded equity")
    return _Evidence(
        dataset_version=dataset_version,
        initial_cash=initial_cash,
        threshold_ticks=threshold_ticks,
        fee_per_change=fee_per_change,
        point_count=len(points),
        holding_points=holding_points,
        buy_events=buy_events,
        completed_trades=completed_trades,
        total_fees=total_fees,
        end_equity=previous_equity,
        total_return=total_return,
        max_drawdown=max_drawdown,
    )


def _percent_of_config(value: Fraction) -> Decimal:
    return Decimal(value.numerator) * Decimal(100) / Decimal(value.denominator)


def _analyze_attempt(
    register: SyntheticExperimentRegister,
    record: AttemptRecord,
    config: EvaluationConfig,
) -> AttemptAnalysis:
    outcome = record.outcome
    if outcome is None or outcome.kind is not OutcomeKind.COMPLETED:
        return AttemptAnalysis(
            protocol_id=record.protocol.protocol_id,
            attempt_id=record.attempt_id,
            outcome_kind=outcome.kind if outcome is not None else None,
            outcome_detail=outcome.detail if outcome is not None else None,
            verdict=AnalysisVerdict.NOT_COMPLETED,
        )
    evidence = _parse_result_evidence(register.evidence(outcome.detail))
    ok, failures = evaluate_strategy_metrics(
        total_return_pct=_percent_of_config(evidence.total_return),
        max_drawdown_pct=_percent_of_config(evidence.max_drawdown),
        completed_trades=evidence.completed_trades,
        thresholds=config.strategy,
    )
    fee_drag = Fraction(evidence.total_fees, evidence.initial_cash)
    equity_change = evidence.end_equity - evidence.initial_cash
    return AttemptAnalysis(
        protocol_id=record.protocol.protocol_id,
        attempt_id=record.attempt_id,
        outcome_kind=outcome.kind,
        outcome_detail=outcome.detail,
        verdict=(AnalysisVerdict.PASS_PROVISIONAL if ok else AnalysisVerdict.FAIL_PROVISIONAL),
        evidence_digest=outcome.detail,
        dataset_version=evidence.dataset_version,
        initial_cash=evidence.initial_cash,
        threshold_ticks=evidence.threshold_ticks,
        fee_per_change=evidence.fee_per_change,
        total_return=evidence.total_return,
        max_drawdown=evidence.max_drawdown,
        total_fees=evidence.total_fees,
        fee_drag=fee_drag,
        pre_fee_equity_change=evidence.total_return + fee_drag,
        end_equity=evidence.end_equity,
        equity_change=equity_change,
        point_count=evidence.point_count,
        holding_points=evidence.holding_points,
        holding_ratio=Fraction(evidence.holding_points, evidence.point_count),
        buy_events=evidence.buy_events,
        completed_trades=evidence.completed_trades,
        failed_gates=failures,
    )


def _next_action(attempts: tuple[AttemptAnalysis, ...], best: AttemptAnalysis | None) -> str:
    if not attempts:
        return "尚无实验尝试；先冻结协议并登记至少一次实验。"
    if best is None:
        return "尚无已完成尝试；先处理失败、取消或在途尝试，再进行分析。"
    if best.verdict is AnalysisVerdict.PASS_PROVISIONAL:
        action = (
            f"存在满足 TBD-006 占位门槛的完成尝试（`{best.attempt_id}`）；"
            "仍需样本外、稳健性与独立复核证据，不构成研究级资格或正式评价结论。"
        )
    else:
        failed_prefixes = {
            failure.split(" ", 1)[0]
            for attempt in attempts
            if attempt.total_return is not None
            for failure in attempt.failed_gates
        }
        pieces: list[str] = []
        if "total_return_pct" in failed_prefixes:
            pieces.append(
                "总收益率未达占位门槛：复核信号阈值与参数，并结合稳健性、walk-forward、"
                "参数搜索与重采样证据"
            )
        if "max_drawdown_pct" in failed_prefixes:
            pieces.append("最大回撤超过占位门槛：检查回撤控制与仓位/止损设置")
        if "completed_trades" in failed_prefixes:
            pieces.append("完成交易笔数不足：延长样本或检查信号频率，当前样本不足以支持结论")
        action = "所有完成尝试均未通过占位门槛：" + "；".join(
            pieces or ["复核占位门槛配置与结果证据"]
        )
    in_progress = sum(1 for attempt in attempts if attempt.verdict is AnalysisVerdict.NOT_COMPLETED)
    if in_progress:
        action += (
            f" 另有 {in_progress} 个失败/取消/未结束尝试，不补写指标，详见失败归档或复盘报告。"
        )
    return action


def analyze_local_results(
    register_path: Path,
    protocol_ids: Sequence[str] | None = None,
    *,
    config: EvaluationConfig = DEFAULT_CONFIG,
) -> ResearchResultAnalysis:
    """Analyze frozen protocols in the local register with provisional gates."""
    if not isinstance(config, EvaluationConfig):
        raise ResearchAnalysisRejected("a typed evaluation config is required")
    try:
        register = SyntheticExperimentRegister(register_path)
    except (OSError, ValueError) as exc:
        raise ResearchAnalysisRejected(f"experiment register is unavailable: {exc}") from exc
    if protocol_ids is None:
        ids = list(register.protocol_ids())
    else:
        ids = [protocol_id for protocol_id in protocol_ids]
        if not ids or any(
            not isinstance(protocol_id, str) or not protocol_id for protocol_id in ids
        ):
            raise ResearchAnalysisRejected("at least one protocol id is required")
        if len(set(ids)) != len(ids):
            raise ResearchAnalysisRejected("protocol ids must be unique")

    protocols: list[ProtocolAnalysis] = []
    for protocol_id in ids:
        protocol = register.protocol(protocol_id)
        records = register.attempts(protocol_id)
        attempts = tuple(_analyze_attempt(register, record, config) for record in records)
        completed = [attempt for attempt in attempts if attempt.total_return is not None]
        scored = sorted(
            completed,
            key=lambda attempt: (
                (-attempt.total_return, attempt.attempt_id)
                if attempt.total_return is not None
                else (Fraction(0), attempt.attempt_id)
            ),
        )
        best = scored[0] if scored else None
        protocols.append(
            ProtocolAnalysis(
                protocol_id=protocol.protocol_id,
                frozen_at=protocol.frozen_at,
                hypothesis_ref=protocol.hypothesis_ref,
                evaluation_ref=protocol.evaluation_ref,
                strategy_ref=protocol.strategy_ref,
                parameters_ref=protocol.parameters_ref,
                attempts=attempts,
                completed_count=sum(
                    1 for a in attempts if a.verdict is not AnalysisVerdict.NOT_COMPLETED
                ),
                failed_count=sum(1 for a in attempts if a.outcome_kind is OutcomeKind.FAILED),
                cancelled_count=sum(1 for a in attempts if a.outcome_kind is OutcomeKind.CANCELLED),
                unfinished_count=sum(1 for a in attempts if a.outcome_kind is None),
                best_attempt_id=best.attempt_id if best is not None else None,
                next_action=_next_action(attempts, best),
            )
        )
    return ResearchResultAnalysis(config=config, protocols=tuple(protocols))


def _fraction_manifest(value: Fraction | None) -> list[int] | None:
    return [value.numerator, value.denominator] if value is not None else None


def result_analysis_digest(analysis: ResearchResultAnalysis) -> str:
    """Stable SHA-256 over the config gates and all analysis facts."""
    thresholds = analysis.config.strategy
    manifest = {
        "version": ANALYSIS_VERSION,
        "provisional": PROVISIONAL,
        "is_final": IS_FINAL,
        "config_digest": config_digest(analysis.config),
        "thresholds": {
            "min_total_return_pct": str(thresholds.min_total_return_pct),
            "max_drawdown_pct": str(thresholds.max_drawdown_pct),
            "min_completed_trades": thresholds.min_completed_trades,
        },
        "protocols": [
            {
                "protocol_id": protocol.protocol_id,
                "frozen_at": protocol.frozen_at.astimezone(UTC).isoformat(),
                "refs": [
                    protocol.hypothesis_ref,
                    protocol.evaluation_ref,
                    protocol.strategy_ref,
                    protocol.parameters_ref,
                ],
                "counts": [
                    protocol.completed_count,
                    protocol.failed_count,
                    protocol.cancelled_count,
                    protocol.unfinished_count,
                ],
                "best_attempt_id": protocol.best_attempt_id,
                "next_action": protocol.next_action,
                "attempts": [
                    {
                        "attempt_id": attempt.attempt_id,
                        "outcome_kind": attempt.outcome_kind.value
                        if attempt.outcome_kind is not None
                        else None,
                        "outcome_detail": attempt.outcome_detail,
                        "verdict": attempt.verdict.value,
                        "evidence_digest": attempt.evidence_digest,
                        "failed_gates": list(attempt.failed_gates),
                        "metrics": None
                        if attempt.total_return is None
                        else {
                            "dataset_version": attempt.dataset_version,
                            "initial_cash": attempt.initial_cash,
                            "threshold_ticks": attempt.threshold_ticks,
                            "fee_per_change": attempt.fee_per_change,
                            "total_return": _fraction_manifest(attempt.total_return),
                            "max_drawdown": _fraction_manifest(attempt.max_drawdown),
                            "total_fees": attempt.total_fees,
                            "fee_drag": _fraction_manifest(attempt.fee_drag),
                            "pre_fee_equity_change": _fraction_manifest(
                                attempt.pre_fee_equity_change
                            ),
                            "end_equity": attempt.end_equity,
                            "equity_change": attempt.equity_change,
                            "point_count": attempt.point_count,
                            "holding_points": attempt.holding_points,
                            "holding_ratio": _fraction_manifest(attempt.holding_ratio),
                            "buy_events": attempt.buy_events,
                            "completed_trades": attempt.completed_trades,
                        },
                    }
                    for attempt in protocol.attempts
                ],
            }
            for protocol in analysis.protocols
        ],
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.4%} ({value.numerator}/{value.denominator})"


def _gate_label(failure: str) -> str:
    code = failure.split(" ", 1)[0]
    label = {
        "total_return_pct": "总收益率未达占位门槛",
        "max_drawdown_pct": "最大回撤超过占位门槛",
        "completed_trades": "完成交易笔数不足",
    }.get(code, "未通过门槛")
    return f"{label}（{failure}）"


def _render_attempt(attempt: AttemptAnalysis) -> list[str]:
    lines = [f"### 尝试 `{attempt.attempt_id}`", ""]
    if attempt.verdict is AnalysisVerdict.NOT_COMPLETED:
        if attempt.outcome_kind is None:
            lines.append("- 结果：未结束")
        else:
            lines.append(f"- 结果：{attempt.outcome_kind.value}（{attempt.outcome_detail}）")
        lines.append("- 自动判定（占位门槛）：未完成（NOT_COMPLETED），无可分析指标")
        return lines
    assert attempt.total_return is not None
    assert attempt.max_drawdown is not None
    assert attempt.total_fees is not None
    assert attempt.fee_drag is not None
    assert attempt.pre_fee_equity_change is not None
    assert attempt.equity_change is not None
    assert attempt.initial_cash is not None
    assert attempt.end_equity is not None
    assert attempt.buy_events is not None
    assert attempt.completed_trades is not None
    assert attempt.point_count is not None
    assert attempt.holding_points is not None
    assert attempt.holding_ratio is not None
    verdict = "通过" if attempt.verdict is AnalysisVerdict.PASS_PROVISIONAL else "未通过"
    lines.extend(
        [
            "- 结果：COMPLETED",
            f"- 结果证据摘要：`{attempt.evidence_digest}`",
            f"- 自动判定（占位门槛）：{verdict}（{attempt.verdict.value}）",
        ]
    )
    if attempt.failed_gates:
        lines.append(
            "- 未通过门槛：" + "；".join(_gate_label(failure) for failure in attempt.failed_gates)
        )
    lines.extend(
        [
            (
                f"- 数据版本：{attempt.dataset_version}；初始资金 / 阈值（tick）/ 手续费："
                f"{attempt.initial_cash} / {attempt.threshold_ticks} / {attempt.fee_per_change}"
            ),
            f"- 总收益率：{_percent(attempt.total_return)}",
            f"- 最大回撤：{_percent(attempt.max_drawdown)}",
            f"- 累计手续费：{attempt.total_fees}（费用拖累 {_percent(attempt.fee_drag)}）",
            f"- 费用前账面权益变动：{_percent(attempt.pre_fee_equity_change)}",
            (
                f"- 期末权益：{attempt.end_equity}（初始 {attempt.initial_cash}，"
                f"权益变动 {attempt.equity_change}）"
            ),
            (
                f"- 交易事件：买入 {attempt.buy_events} 次 / 卖出平仓（完成交易）"
                f"{attempt.completed_trades} 次；收盘价节点 {attempt.point_count}，持仓节点 "
                f"{attempt.holding_points}（{_percent(attempt.holding_ratio)}）"
            ),
            (
                f"- 归因摘要：权益变动 {attempt.equity_change}（{_percent(attempt.total_return)}）；"
                f"累计手续费拖累 {_percent(attempt.fee_drag)}，费用前账面权益变动 "
                f"{_percent(attempt.pre_fee_equity_change)}；最大回撤 "
                f"{_percent(attempt.max_drawdown)}；完成交易 {attempt.completed_trades} 笔。"
            ),
        ]
    )
    return lines


def render_local_result_analysis_markdown(analysis: ResearchResultAnalysis) -> str:
    """Render the deterministic analysis report, stating the provisional boundary."""
    thresholds = analysis.config.strategy
    lines = [
        "# 本地研究结果自动分析",
        "",
        BOUNDARY,
        "",
        f"- 评价配置来源：`{analysis.config.source}`；配置摘要：`{config_digest(analysis.config)}`",
        f"- 占位性质：PROVISIONAL={PROVISIONAL} / IS_FINAL={IS_FINAL}",
        (
            f"- TBD-006 占位门槛：总收益率 ≥ {thresholds.min_total_return_pct}% / "
            f"最大回撤 ≤ {thresholds.max_drawdown_pct}% / 完成交易 ≥ "
            f"{thresholds.min_completed_trades} 笔"
        ),
        f"- 分析证据摘要：`{result_analysis_digest(analysis)}`",
        "",
    ]
    if not analysis.protocols:
        lines.append("尚无已冻结协议。")
        return "\n".join(lines) + "\n"
    for protocol in analysis.protocols:
        lines.extend(
            [
                f"## 协议 `{protocol.protocol_id}`",
                "",
                f"- 冻结时间：{protocol.frozen_at.astimezone(UTC).isoformat()}",
                f"- 假设引用：`{protocol.hypothesis_ref}`",
                f"- 评价口径引用：`{protocol.evaluation_ref}`",
                f"- 策略引用：`{protocol.strategy_ref}`",
                f"- 参数引用：`{protocol.parameters_ref}`",
                (
                    f"- 尝试统计：共 {len(protocol.attempts)}（完成 {protocol.completed_count} / "
                    f"失败 {protocol.failed_count} / 取消 {protocol.cancelled_count} / "
                    f"未结束 {protocol.unfinished_count}）"
                ),
            ]
        )
        best = next(
            (
                attempt
                for attempt in protocol.attempts
                if attempt.attempt_id == protocol.best_attempt_id
            ),
            None,
        )
        if best is not None and best.total_return is not None:
            lines.append(
                f"- 最佳完成尝试：`{best.attempt_id}`（总收益率 {_percent(best.total_return)}）"
            )
        else:
            lines.append("- 最佳完成尝试：无")
        lines.extend([f"- 下一步建议：{protocol.next_action}", ""])
        if not protocol.attempts:
            lines.extend(["尚无实验尝试。", ""])
            continue
        for attempt in protocol.attempts:
            lines.extend(_render_attempt(attempt))
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
