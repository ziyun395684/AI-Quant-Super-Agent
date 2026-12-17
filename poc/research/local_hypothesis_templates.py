"""Deterministic local research-hypothesis candidates filled from templates.

Candidates are filled mechanically from declared template parameters and local daily
bar metadata.  No AI/model is called, no hypothesis is validated against returns and
nothing is preregistered here: a candidate must still be confirmed by a human and
registered through the local research-topic ledger before it becomes ``HYP-``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from poc.data.local_daily import SHANGHAI, LocalDailyRejected, read_daily_csv

HYPOTHESIS_FORMAT = "aqs-local-hypothesis-candidate-v1"
TEMPLATES = ("momentum", "reversion", "range_breakout")
TEMPLATE_LABELS = {
    "momentum": "动量延续",
    "reversion": "回撤反弹",
    "range_breakout": "区间突破",
}
_LOOKBACK_LIMITS = (1, 250)
_HORIZON_LIMITS = (1, 250)
_THRESHOLD_LIMITS = (1, 100_000)


class HypothesisTemplateRejected(ValueError):
    """The candidate cannot be filled honestly from the given CSV and parameters."""


@dataclass(frozen=True, slots=True)
class LocalHypothesisCandidate:
    candidate_id: str
    template: str
    template_label: str
    instrument: str
    timeframe: str
    lookback_days: int
    horizon_days: int
    threshold_ticks: int
    statement: str
    source_digest: str
    bar_count: int
    first_day: str
    last_day: str


def _bounded_int(value: object, label: str, bounds: tuple[int, int]) -> int:
    low, high = bounds
    if type(value) is not int or value < low or value > high:
        raise HypothesisTemplateRejected(f"{label} must be an integer in {low}..{high}")
    return value


def _day(bar: object) -> str:
    available = bar.available_at
    return available.astimezone(SHANGHAI).date().isoformat()


def _statement(
    template: str,
    instrument: str,
    timeframe: str,
    lookback_days: int,
    horizon_days: int,
    threshold_ticks: int,
) -> str:
    threshold_yuan = f"{threshold_ticks / 100:.2f}"
    prefix = f"在 {instrument} 日线（{timeframe}）上，"
    suffix = f"则预计随后 {horizon_days} 个交易日"
    if template == "momentum":
        return (
            f"{prefix}若收盘价较 {lookback_days} 个交易日前收盘价上涨不少于 "
            f"{threshold_ticks} tick（{threshold_yuan} 元），{suffix}收益为正。"
        )
    if template == "reversion":
        return (
            f"{prefix}若收盘价较过去 {lookback_days} 个交易日最高收盘价回撤不少于 "
            f"{threshold_ticks} tick（{threshold_yuan} 元），{suffix}出现反弹。"
        )
    return (
        f"{prefix}若收盘价突破过去 {lookback_days} 个交易日最高收盘价且超出不少于 "
        f"{threshold_ticks} tick（{threshold_yuan} 元），{suffix}趋势延续。"
    )


def _candidate_id(
    template: str,
    instrument: str,
    lookback_days: int,
    horizon_days: int,
    threshold_ticks: int,
    statement: str,
) -> str:
    payload = json.dumps(
        [
            HYPOTHESIS_FORMAT,
            template,
            instrument,
            "1d",
            lookback_days,
            horizon_days,
            threshold_ticks,
            statement,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"CAND-{sha256(payload.encode('utf-8')).hexdigest()[:12].upper()}"


def generate_hypothesis_candidate(
    csv_path: Path,
    *,
    template: str = "momentum",
    lookback_days: int = 20,
    horizon_days: int = 5,
    threshold_ticks: int = 50,
) -> LocalHypothesisCandidate:
    """Fill one declared hypothesis template using only local CSV metadata."""
    if not isinstance(csv_path, Path):
        raise HypothesisTemplateRejected("csv_path must be a pathlib.Path")
    if not isinstance(template, str) or template not in TEMPLATES:
        raise HypothesisTemplateRejected("template must be one of: " + ", ".join(TEMPLATES))
    lookback = _bounded_int(lookback_days, "lookback_days", _LOOKBACK_LIMITS)
    horizon = _bounded_int(horizon_days, "horizon_days", _HORIZON_LIMITS)
    threshold = _bounded_int(threshold_ticks, "threshold_ticks", _THRESHOLD_LIMITS)
    try:
        bars = read_daily_csv(csv_path)
    except LocalDailyRejected as exc:
        raise HypothesisTemplateRejected(str(exc)) from exc
    except OSError as exc:
        raise HypothesisTemplateRejected(f"cannot read daily CSV: {exc}") from exc
    instruments = sorted({bar.instrument for bar in bars})
    if len(instruments) != 1:
        raise HypothesisTemplateRejected(
            "daily CSV must contain one instrument, got: " + ", ".join(instruments)
        )
    if len(bars) < lookback + 1:
        raise HypothesisTemplateRejected(
            f"at least {lookback + 1} daily bars are required for lookback_days={lookback}"
        )
    try:
        source_digest = sha256(csv_path.read_bytes()).hexdigest()
    except OSError as exc:
        raise HypothesisTemplateRejected(f"cannot read daily CSV: {exc}") from exc
    ordered = sorted(bars, key=lambda bar: bar.available_at)
    instrument = instruments[0]
    timeframe = "1d"
    statement = _statement(template, instrument, timeframe, lookback, horizon, threshold)
    return LocalHypothesisCandidate(
        candidate_id=_candidate_id(template, instrument, lookback, horizon, threshold, statement),
        template=template,
        template_label=TEMPLATE_LABELS[template],
        instrument=instrument,
        timeframe=timeframe,
        lookback_days=lookback,
        horizon_days=horizon,
        threshold_ticks=threshold,
        statement=statement,
        source_digest=source_digest,
        bar_count=len(bars),
        first_day=_day(ordered[0]),
        last_day=_day(ordered[-1]),
    )


def candidate_evidence(candidate: LocalHypothesisCandidate) -> bytes:
    """Canonical bytes describing one hypothesis candidate."""
    if not isinstance(candidate, LocalHypothesisCandidate):
        raise HypothesisTemplateRejected("candidate must be a LocalHypothesisCandidate")
    payload = {
        "format": HYPOTHESIS_FORMAT,
        "candidate_id": candidate.candidate_id,
        "template": candidate.template,
        "instrument": candidate.instrument,
        "timeframe": candidate.timeframe,
        "lookback_days": candidate.lookback_days,
        "horizon_days": candidate.horizon_days,
        "threshold_ticks": candidate.threshold_ticks,
        "statement": candidate.statement,
        "source_digest": candidate.source_digest,
        "bar_count": candidate.bar_count,
        "first_day": candidate.first_day,
        "last_day": candidate.last_day,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def candidate_digest(candidate: LocalHypothesisCandidate) -> str:
    return sha256(candidate_evidence(candidate)).hexdigest()


def render_hypothesis_markdown(candidate: LocalHypothesisCandidate) -> str:
    if not isinstance(candidate, LocalHypothesisCandidate):
        raise HypothesisTemplateRejected("candidate must be a LocalHypothesisCandidate")
    threshold_yuan = f"{candidate.threshold_ticks / 100:.2f}"
    lines = [
        f"# 本地研究假设候选：{candidate.candidate_id}",
        "",
        (
            "本候选由本地模板确定性填充生成：不调用 AI/模型，不根据历史收益验证或评判假设真伪，"
            "也不构成预注册或人工确认；使用前须由人工确认并通过本地研究课题登记流程登记为 "
            "`HYP-` 研究课题。"
        ),
        "",
        f"- 候选编号：`{candidate.candidate_id}`",
        f"- 模板：`{candidate.template}`（{candidate.template_label}）",
        f"- 标的 / 周期：`{candidate.instrument}` / `{candidate.timeframe}`",
        (
            f"- 生成参数：回看 {candidate.lookback_days} 个交易日、"
            f"预测 {candidate.horizon_days} 个交易日、"
            f"阈值 {candidate.threshold_ticks} tick（{threshold_yuan} 元）"
        ),
        (
            f"- 数据来源摘要：`{candidate.source_digest}`；"
            f"日线数 {candidate.bar_count}；区间 {candidate.first_day} 至 {candidate.last_day}"
        ),
        f"- 候选证据摘要：`{candidate_digest(candidate)}`",
        "",
        "## 假设陈述",
        "",
        f"> {candidate.statement}",
        "",
        "## 使用边界",
        "",
        "- 仅描述待检验假设候选，不含验证结论、概率或收益保证。",
        "- 历史数据只用于确认来源与样本区间，不代表假设已被数据支持。",
        "",
    ]
    return "\n".join(lines)
