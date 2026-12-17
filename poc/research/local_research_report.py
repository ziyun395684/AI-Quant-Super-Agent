"""Render a deterministic research review report from the local experiment register.

Every number in the report comes from a frozen protocol record or a digest-verified
evidence payload; nothing is estimated or filled in when the record is missing.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.research.local_daily_experiment import RESULT_FORMAT
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)


class ResearchReportRejected(ValueError):
    """The register does not hold evidence this renderer can describe faithfully."""


def _fraction(value: object) -> Fraction:
    if (
        type(value) is not list
        or len(value) != 2
        or any(type(part) is not int for part in value)
        or value[1] == 0
    ):
        raise ResearchReportRejected("return fraction is malformed")
    return Fraction(value[0], value[1])


def _percent_fraction(fraction: Fraction) -> str:
    return f"{float(fraction):.2%} ({fraction.numerator}/{fraction.denominator})"


def _percent(value: object) -> str:
    return _percent_fraction(_fraction(value))


def _parse_evidence(evidence: bytes) -> tuple[int, list, list, int, Fraction, Fraction]:
    try:
        document = json.loads(evidence)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResearchReportRejected("experiment evidence is not JSON") from exc
    if not isinstance(document, list) or len(document) != 7 or document[0] != RESULT_FORMAT:
        raise ResearchReportRejected("unsupported experiment evidence format")
    _, dataset_version, config, points, total_fees, total_return, max_drawdown = document
    if (
        type(config) is not list
        or len(config) != 3
        or type(points) is not list
        or not points
        or any(type(point) is not list or len(point) != 8 for point in points)
        or type(dataset_version) is not int
        or type(total_fees) is not int
    ):
        raise ResearchReportRejected("experiment evidence fields are malformed")
    return (
        dataset_version,
        config,
        points,
        total_fees,
        _fraction(total_return),
        _fraction(max_drawdown),
    )


def _metric_lines(evidence: bytes) -> list[str]:
    dataset_version, config, points, total_fees, total_return, max_drawdown = _parse_evidence(
        evidence
    )
    lines = [
        f"- 数据版本：{dataset_version}",
        f"- 初始资金 / 阈值（tick）/ 手续费：{config[0]} / {config[1]} / {config[2]}",
        f"- 收盘价节点：{len(points)}；期间：{points[0][1]} 至 {points[-1][1]}",
        f"- 累计手续费：{total_fees}",
        f"- 总收益率：{_percent_fraction(total_return)}",
        f"- 最大回撤：{_percent_fraction(max_drawdown)}",
        f"- 期末：现金 {points[-1][6]}，持仓 {points[-1][3]} 股，权益 {points[-1][7]}",
        "",
        "### 交易事件",
        "",
    ]
    trades = [point for point in points if point[4] != 0]
    if not trades:
        lines.append("无交易事件。")
        return lines
    lines.extend(
        ["| 时间 | 标的 | 成交股数 | 收盘价(tick) | 费用 |", "| --- | --- | ---: | ---: | ---: |"]
    )
    lines.extend(
        f"| {point[1]} | {point[0]} | {point[4]} | {point[2]} | {point[5]} |" for point in trades
    )
    return lines


def render_local_research_report(register_path: Path, protocol_id: str) -> str:
    register = SyntheticExperimentRegister(register_path)
    protocol = register.protocol(protocol_id)
    attempts = register.attempts(protocol_id)
    lines = [
        f"# 本地研究复盘报告：{protocol.protocol_id}",
        "",
        "本报告只汇总本地实验登记库中已冻结协议与已验证证据，不补充任何未记录数据。",
        "",
        "## 冻结协议",
        "",
        f"- 登记时间：{protocol.frozen_at.isoformat()}",
        f"- 假设引用：`{protocol.hypothesis_ref}`",
        f"- 评价口径引用：`{protocol.evaluation_ref}`",
        f"- 策略引用：`{protocol.strategy_ref}`",
        f"- 参数引用：`{protocol.parameters_ref}`",
        f"- 输入快照数：{len(protocol.snapshot_ids)}",
        "",
        "## 尝试记录",
        "",
    ]
    if not attempts:
        lines.append("尚无实验尝试。")
    for record in attempts:
        lines.extend(
            [
                "",
                f"### 尝试 `{record.attempt_id}`",
                "",
                f"- 开始时间：{record.started_at.isoformat()}",
            ]
        )
        outcome = record.outcome
        if outcome is None:
            lines.append("- 结果：未结束")
            continue
        if outcome.kind is OutcomeKind.COMPLETED:
            lines.append(f"- 结果：{outcome.kind}")
            lines.append(f"- 结果证据摘要：`{outcome.detail}`")
            lines.append("")
            lines.extend(_metric_lines(register.evidence(outcome.detail)))
            continue
        lines.append(f"- 结果：{outcome.kind}（{outcome.detail}）")
        try:
            diagnostic = register.failure_diagnostic(record.attempt_id)
        except KeyError:
            diagnostic = None
        if diagnostic is not None:
            lines.append(f"- 失败诊断摘要：`{sha256(diagnostic).hexdigest()}`")
    return "\n".join(lines) + "\n"


def render_local_research_comparison(register_path: Path, protocol_ids: Sequence[str]) -> str:
    ids = [protocol_id for protocol_id in protocol_ids]
    if not ids or any(not isinstance(protocol_id, str) or not protocol_id for protocol_id in ids):
        raise ResearchReportRejected("at least one protocol id is required")
    if len(set(ids)) != len(ids):
        raise ResearchReportRejected("protocol ids must be unique")
    register = SyntheticExperimentRegister(register_path)
    rows: list[tuple[Fraction, str, str, int, int, Fraction, int, int, str]] = []
    unfinished: list[str] = []
    for protocol_id in ids:
        register.protocol(protocol_id)
        attempts = register.attempts(protocol_id)
        completed = False
        for record in attempts:
            outcome = record.outcome
            if outcome is None:
                unfinished.append(f"- `{protocol_id}` / `{record.attempt_id}`：未结束")
                continue
            if outcome.kind is not OutcomeKind.COMPLETED:
                unfinished.append(
                    f"- `{protocol_id}` / `{record.attempt_id}`：{outcome.kind}（{outcome.detail}）"
                )
                continue
            completed = True
            evidence = register.evidence(outcome.detail)
            dataset_version, _, points, total_fees, total_return, max_drawdown = _parse_evidence(
                evidence
            )
            rows.append(
                (
                    total_return,
                    protocol_id,
                    record.attempt_id,
                    dataset_version,
                    len(points),
                    max_drawdown,
                    total_fees,
                    points[-1][7],
                    outcome.detail,
                )
            )
        if not completed and not attempts:
            unfinished.append(f"- `{protocol_id}`：尚无实验尝试")
    lines = [
        "# 本地研究实验横向对比",
        "",
        "本对比只汇总本地实验登记库中已冻结协议与已登记完成尝试，按总收益率降序排列，不补充任何未记录数据。",
        "",
    ]
    if rows:
        lines.extend(
            [
                "| 协议 | 尝试 | 数据版本 | 收盘价节点 | 总收益率 | 最大回撤 | 累计手续费 | 期末权益 | 结果证据摘要 |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for row in sorted(rows, key=lambda item: (-item[0], item[1], item[2])):
            (
                total_return,
                protocol_id,
                attempt_id,
                dataset_version,
                point_count,
                max_drawdown,
                total_fees,
                equity,
                detail,
            ) = row
            lines.append(
                f"| {protocol_id} | {attempt_id} | {dataset_version} | {point_count} | "
                f"{_percent_fraction(total_return)} | {_percent_fraction(max_drawdown)} | "
                f"{total_fees} | {equity} | `{detail}` |"
            )
    else:
        lines.append("所选协议没有已完成尝试。")
    if unfinished:
        lines.extend(["", "## 未完成尝试", ""])
        lines.extend(unfinished)
    return "\n".join(lines) + "\n"


def render_local_failure_archive_report(
    register_path: Path, protocol_ids: Sequence[str] | None = None
) -> str:
    """Archive failed and cancelled local attempts together with registered diagnostics."""
    register = SyntheticExperimentRegister(register_path)
    if protocol_ids is None:
        ids = list(register.protocol_ids())
    else:
        ids = [protocol_id for protocol_id in protocol_ids]
        if not ids or any(
            not isinstance(protocol_id, str) or not protocol_id for protocol_id in ids
        ):
            raise ResearchReportRejected("at least one protocol id is required")
        if len(set(ids)) != len(ids):
            raise ResearchReportRejected("protocol ids must be unique")
    lines = [
        "# 本地失败研究归档",
        "",
        (
            "本归档只汇总本地实验登记库中已冻结协议与已结束为失败或取消的尝试及其登记诊断，"
            "不补充任何未记录数据。"
        ),
        "",
    ]
    if not ids:
        lines.append("尚无已冻结协议。")
        return "\n".join(lines) + "\n"
    for protocol_id in ids:
        protocol = register.protocol(protocol_id)
        attempts = register.attempts(protocol_id)
        failures = [
            record
            for record in attempts
            if record.outcome is not None
            and record.outcome.kind in (OutcomeKind.FAILED, OutcomeKind.CANCELLED)
        ]
        lines.extend(
            [
                f"## 协议 `{protocol.protocol_id}`",
                "",
                f"- 冻结时间：{protocol.frozen_at.isoformat()}",
                f"- 假设引用：`{protocol.hypothesis_ref}`",
                f"- 评价口径引用：`{protocol.evaluation_ref}`",
                f"- 策略引用：`{protocol.strategy_ref}`",
                f"- 参数引用：`{protocol.parameters_ref}`",
                f"- 尝试数：{len(attempts)}（失败或取消 {len(failures)}）",
                "",
            ]
        )
        if not failures:
            lines.append("无失败或取消尝试。")
        for record in failures:
            outcome = record.outcome
            assert outcome is not None
            lines.extend(
                [
                    "",
                    f"### 失败或取消尝试 `{record.attempt_id}`",
                    "",
                    f"- 结果：{outcome.kind}（{outcome.detail}）",
                    f"- 开始时间：{record.started_at.isoformat()}",
                    f"- 结束时间：{outcome.finished_at.isoformat()}",
                ]
            )
            try:
                diagnostic = register.failure_diagnostic(record.attempt_id)
            except KeyError:
                diagnostic = None
            if diagnostic is None:
                lines.append("- 失败诊断：无登记诊断")
            else:
                lines.append(f"- 失败诊断摘要：`{sha256(diagnostic).hexdigest()}`")
                try:
                    text = diagnostic.decode("utf-8")
                except UnicodeDecodeError:
                    lines.append(f"- 失败诊断内容：非 UTF-8 二进制（{len(diagnostic)} 字节）")
                else:
                    lines.extend(["- 失败诊断内容：", "", "```text", text, "```"])
            lines.append("")
    return "\n".join(lines) + "\n"
