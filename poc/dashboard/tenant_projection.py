"""Verified LAB results in the original console schemas. Never execute a saved strategy."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from fractions import Fraction

from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.dashboard import overview_service as legacy
from poc.data.synthetic_ohlcv import FrozenOHLCV
from scripts.mission_worker_host import _database


def _text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)


def _snapshots(path):
    snapshots = []
    if not path.exists():
        return snapshots
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for key, raw in db.execute("SELECT id,manifest FROM synthetic_ohlcv ORDER BY id"):
            bar = FrozenOHLCV.decode(raw)
            if key != bar.snapshot_id:
                raise ValueError("OHLCV 证据不一致")
            snapshots.append(
                {
                    "snapshotId": key,
                    "datasetVersion": bar.dataset_version,
                    "asOf": bar.as_of.isoformat(),
                    "pointCount": 1,
                }
            )
    return snapshots


def _metrics(protocol, attempt, digest, days, ret, drawdown, fees, version):
    return {
        "protocolId": protocol,
        "attemptId": attempt,
        "evidenceDigest": digest,
        "start": days[0],
        "end": days[-1],
        "pointCount": len(days),
        "datasetVersion": version,
        "totalReturn": float(Fraction(ret)),
        "maxDrawdown": float(Fraction(drawdown)),
        "totalFees": fees,
    }


def stock_views(root, report, history):
    """Capture T26 immutable summaries in the worker before it releases its scratch files."""
    db = root / "tasks.db"
    snapshots = _snapshots(root / "bars.db")
    versions = {item["snapshotId"]: item["datasetVersion"] for item in snapshots}
    result = {
        "protocols": legacy._research(db)["protocols"],
        "snapshots": snapshots,
        "reviews": [],
        "accounts": [],
        "assets": [],
        "evaluations": [],
        "memories": legacy._memory(db)["memories"],
    }
    result["reference"] = {"id": report["mission_id"], "rounds": []}
    for row, entry in zip(report["rounds"], history["archives"], strict=True):
        c = row["candidate"]
        idx = row["round_no"]
        if row["audit"]:
            review = SyntheticReviewLedger(_database(root / "stock-audit.db", required=True)).get(
                row["audit"]["review_id"]
            )
            if review.evidence_digest != row["audit"]["report_digest"]:
                raise ValueError("审计证据不匹配")
            record = json.loads(review.manifest())
            result["reviews"].append(
                {
                    "reviewId": review.review_id,
                    "candidateId": review.candidate_id,
                    "reviewerId": review.reviewer_id,
                    "decision": record["decision"],
                    "hardFailures": record["hard_failures"],
                    "reasonCode": record["reason_code"],
                    "createdAt": record["created_at"],
                }
            )
        (version,) = {versions[k] for k in c["oos"]}
        result["reference"]["rounds"].append(
            {
                "round": idx,
                "method": row["method"],
                "decision": row["decision"]["action"],
                "graph": row["graph_digest"],
                "reason": row["reason"],
            }
        )
        result["assets"].append(
            {
                "assetId": c["strategy_id"],
                "state": row["admission"],
                "candidateDigest": c["strategy_digest"],
                "codeDigest": c["code_digest"],
                "updatedAt": c["oos_cutoff"],
                "reviewId": row["audit"]["review_id"] if row["audit"] else None,
            }
        )
        if row["replay"]:
            accounts = legacy._replay(root / f"stock-replay-{idx}.db")["accounts"]
            if [account["accountId"] for account in accounts] != [row["replay"]["account_id"]]:
                raise ValueError("回放账户不匹配")
            result["accounts"].extend(accounts)
        metrics = c["metrics"]
        if all(metrics[k]["status"] == "EVALUATED" for k in ("net_return", "max_drawdown")):
            result["evaluations"].append(
                _metrics(
                    c["protocol_id"],
                    c["attempt_id"],
                    c["backtest_digest"],
                    row["window"]["oos"],
                    metrics["net_return"]["value"],
                    metrics["max_drawdown"]["value"],
                    entry["archive"]["evaluation"]["oos"]["fees"],
                    version,
                )
            )
    return result


def _drawdown(trial):
    peak = trial["replay_config"]["initial_cash"]
    drawdown = Fraction(0)
    for point in trial["rows"]:
        peak = max(peak, point["equity"])
        drawdown = max(drawdown, Fraction(peak - point["equity"], peak))
    return drawdown


def mission_result(missions, mid):
    """Scope by host-assigned run. Link a version only to a settled, matching archive."""
    status = missions.detail(mid)
    archive = missions.archive(mid)
    if (
        archive["model_source"] != "MOCK"
        or archive["data_kind"] != "SYNTHETIC"
        or archive["usage"]["cost_minor"] != 0
        or status["id"] != mid
    ):
        raise ValueError("仅允许本机合成研究")
    root = missions.root / mid
    db = _database(root / "tasks.db", required=True)
    snapshots = _snapshots(_database(root / "alpha" / "bars.db"))
    versions = {item["snapshotId"]: item["datasetVersion"] for item in snapshots}
    views = {
        "protocols": legacy._research(db)["protocols"],
        "snapshots": snapshots,
        "evaluations": [],
        "assets": [],
        "memories": legacy._memory(db)["memories"],
    }
    drafts = []
    for receipt, entry in zip(
        status["evidence"], archive["archives"][: status["rounds"]], strict=True
    ):
        row = entry["archive"]
        if (
            entry["digest"] != receipt["digest"]
            or not row["worker_bound"]
            or row["round_no"] != receipt["round"]
        ):
            raise ValueError("任务归档不匹配")
        trial, strategy = row.get("evaluation"), row.get("strategy")
        if not trial or not strategy:
            continue
        summary = trial["summary"]
        (version,) = {versions[k] for k in trial["oos_refs"]}
        metric = _metrics(
            receipt["protocol"],
            trial["attempt_id"],
            trial["evidence_digest"],
            trial["oos_dates"],
            summary["net_return"],
            _drawdown(trial),
            summary["fees"],
            version,
        )
        views["evaluations"].append(metric)
        views["assets"].append(
            {
                "assetId": strategy["strategy_id"],
                "state": row["audit"]["research_grade"],
                "candidateDigest": strategy["artifact_digest"],
                "codeDigest": strategy["spec_digest"],
                "reviewId": None,
                "updatedAt": strategy["created_at"],
            }
        )
        drafts.append(
            {
                "title": f"自主研究 · {mid} · 第 {receipt['round']} 轮",
                "code": strategy["spec_json"],
                "factors": _text(row["hypothesis"]),
                "parameters": _text(row["parameters"]),
                "backtest": _text(summary),
                "research": _text(
                    {
                        "任务": mid,
                        "证据": receipt,
                        "审核": row["audit"],
                        "决策": row["decision"],
                        "节点": [
                            [node["owner"], node["work_type"], node["state"]]
                            for node in row["nodes"]
                        ],
                    }
                ),
                "memory": _text(
                    {"失败原因": row["failure_codes"], "前轮": row["previous_archive_digest"]}
                ),
                "returnPct": metric["totalReturn"] * 100,
                "drawdownPct": metric["maxDrawdown"] * 100,
                "sharpe": None,
            }
        )
    usage = archive["usage"]
    tokens = (
        usage["input_tokens"] + usage["output_tokens"]
        if None not in (usage["input_tokens"], usage["output_tokens"])
        else None
    )
    return {
        "views": views,
        "versions": drafts,
        "requests": usage["model_calls"],
        "tokens": tokens,
        "costMinor": 0,
    }
