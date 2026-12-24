"""Workspace projection of a private, non-blind T26 mission. No user-supplied code."""

from __future__ import annotations

import json
import math
import os
from hashlib import sha256
from pathlib import Path

from poc.dashboard.tenant_projection import stock_views
from poc.replay.stock_plan import load_plan
from scripts.mission_worker_host import _workspace
from scripts.stock_e2e_fixture import prepare_stock_case


def _text(fields: dict) -> str:
    return json.dumps(fields, ensure_ascii=False, allow_nan=False, indent=2)


def _metric(measurement: dict, scale: int = 1) -> float | None:
    if measurement["status"] != "EVALUATED":
        return None
    value = measurement["value"]
    if type(value) not in (int, float) or not math.isfinite(value * scale):
        raise ValueError("INVALID_STOCK_METRIC")
    return value * scale


def _version(scope, root: Path, row: dict, entry: dict) -> dict:
    archive = entry["archive"]
    candidate = row["candidate"]
    # load_plan verifies the recorded version, compiler inputs and outcome on a scratch copy.
    plan = load_plan(Path(scope.journal.engine.url.database), scope.store, root, archive["task_id"])
    rules = plan.rules
    if (
        row["archive_digest"] != entry["digest"]
        or candidate["archive_digest"] != entry["digest"]
        or archive["round_no"] != row["round_no"]
        or any(
            candidate[name] != plan.header[name]
            for name in (
                "protocol_id",
                "parameters_ref",
                "version",
                "strategy_digest",
                "code_digest",
                "backtest_digest",
                "attempt_id",
                "task_id",
            )
        )
        or sha256(rules.code.encode()).hexdigest() != candidate["code_digest"]
    ):
        raise ValueError("INCONSISTENT_STOCK_VERSION")

    # Read the JSON declaration from the verified LAB compiler output. Never evaluate it.
    first = rules.code.splitlines()[0]
    if not first.startswith("PARAMETERS = "):
        raise ValueError("MISSING_STOCK_PARAMETERS")
    parameters = json.loads(first.removeprefix("PARAMETERS = "))
    metrics = candidate["metrics"]
    evaluation = archive["evaluation"]
    return {
        "title": "合成股票研究 · 交易成本与策略调整",
        "code": rules.code,
        "factors": _text(
            {
                "合成标的": rules.symbol,
                "方法": row["method"],
                "特征": rules.feature,
                "含义": archive["feature_meaning"],
            }
        ),
        "parameters": _text(parameters),
        "backtest": _text(
            {
                "范围": "合成日线，样本外描述性结果，不代表真实收益或研究资格",
                "训练期": evaluation["training"],
                "样本外": evaluation["oos"],
                "执行假设": candidate["evaluation_policy"]["execution"],
                "交易成本": candidate["cost"],
                "样本外净收益率": metrics["net_return"],
                "最大回撤": metrics["max_drawdown"],
                "年化夏普": metrics["sharpe"],
                "风险检查": candidate["risk"],
                "复算": row["replay"],
                "限制": evaluation["execution_assessment"],
            }
        ),
        "research": _text(
            {
                "轮次": row["round_no"],
                "状态": row["status"],
                "原因": row["reason"],
                "决策": row["decision"],
                "假设检验": evaluation["hypothesis_outcome"],
                "时间窗口": row["window"],
                "模拟调用": [
                    {
                        k: call[k]
                        for k in ("role", "model", "status", "input_tokens", "output_tokens")
                    }
                    for call in row["calls"]
                ],
                "任务节点": {
                    node: [details["owner"], details["state"]]
                    for node, details in row["nodes"].items()
                },
                "审查": row["audit"],
                "盲测": row["g6"],
                "准入": row["admission"],
                "协议": candidate["protocol_id"],
                "代码摘要": candidate["code_digest"],
                "归档摘要": entry["digest"],
            }
        ),
        "memory": _text(
            {
                "记忆状态": archive["memory_status"],
                "使用范围": "仅本次任务的归档快照，不进入共享记忆",
                "经验": archive["experience"],
                "失败记录": archive["failure_codes"],
                "前轮归档": archive["previous_archive_digest"],
            }
        ),
        "returnPct": _metric(metrics["net_return"], 100),
        "drawdownPct": _metric(metrics["max_drawdown"], 100),
        "sharpe": _metric(metrics["sharpe"]),
    }


def run_synthetic(root: Path) -> dict:
    """Run in an empty server-created scratch directory. Return oldest version first."""
    if os.getenv("LAB_OFFLINE") != "1" or os.getenv("AQS_PROFILE") != "LAB_OFFLINE":
        raise ValueError("LAB_OFFLINE_REQUIRED")
    root = _workspace(root)
    if not root.is_dir():
        raise ValueError("MISSING_PRIVATE_DIRECTORY")
    service, spec, scope = prepare_stock_case(root, "fees")
    try:
        report = service.run_stock(spec)
        if report != service.stock_report(spec.mission_id):
            raise ValueError("STOCK_READBACK_MISMATCH")
        history = service.archive(spec.mission_id)
        usage = report["usage"]
        if (
            report["scope"] != "LAB_OFFLINE"
            or history["model_source"] != "MOCK"
            or history["data_kind"] != "SYNTHETIC"
            or len(report["rounds"]) != spec.limits.rounds
            or usage != history["usage"]
            or usage["cost_minor"] != 0
        ):
            raise ValueError("INCOMPLETE_SYNTHETIC_RESEARCH")
        incoming, outgoing = usage["input_tokens"], usage["output_tokens"]
        return {
            "views": stock_views(root, report, history),
            "versions": [
                _version(scope, root, row, entry)
                for row, entry in zip(report["rounds"], history["archives"], strict=True)
            ],
            "requests": usage["model_calls"],
            "tokens": incoming + outgoing if None not in (incoming, outgoing) else None,
            "costMinor": usage["cost_minor"],
        }
    finally:
        scope.journal.engine.dispose()
