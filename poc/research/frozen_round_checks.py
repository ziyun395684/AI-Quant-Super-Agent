"""Offline consistency checks for frozen autonomous Mission evidence.

A self-contained archive can demonstrate internal consistency, not authorship.
Externally retained digests must be checked by the caller at the trust boundary.
"""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.model_gateway.lab_roles import _identifier
from poc.model_gateway.offline import Usage
from poc.model_gateway.research_roles_v2 import (
    MAX_RESPONSE,
    ResearchRoleV2Rejected,
    RoleRequestV2,
    _parse,
    messages_for,
    mock_usage_valid,
    reservation_refusal,
    role_reservation,
    token_exposure,
)
from poc.model_gateway.role_router import messages_digest
from poc.research import opportunity_search, opportunity_usage, strategy_spec_v2
from poc.research.hypothesis_contract import nominated_opportunities
from poc.research.mission_spec import MissionLimits
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_requests import MAX_WORKER_ROUNDS, failure_result

WORKER_WAITS = frozenset({"A00_NO_OP", "A00_WAIT_NEW_DATA", "NO_OPPORTUNITY"})


def waiting_for_window(archive):
    return (
        archive.get("worker_bound") is True
        and archive["terminal_status"] == "NO_OP"
        and archive["reason"] in WORKER_WAITS
    )


def preceding_strategy(archive):
    return archive.get("carried_strategy") if waiting_for_window(archive) else archive["strategy"]


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def _require(condition, label):
    if not condition:
        raise ValueError(f"frozen {label} mismatch")


def _dates(values):
    _require(isinstance(values, list) and 3 <= len(values) <= 24, "window length")
    result = []
    for value in values:
        moment = datetime.fromisoformat(value)
        _require(
            moment.tzinfo is not None and moment.astimezone(UTC).isoformat() == value, "session"
        )
        result.append(moment)
    _require(all(a < b for a, b in pairwise(result)), "session order")
    return result


def check_window(archive, parent):
    window = archive["window"]
    train = _dates(window["train"])
    oos = _dates(window["oos"])
    _require(window["cutoff"] == window["train"][-1] and train[-1] < oos[0], "train/OOS split")
    if parent is not None:
        _require(archive["round_no"] == parent["round_no"] + 1, "parent round")
        _require(archive.get("worker_bound") == parent.get("worker_bound"), "dispatch owner")
        _require(archive["previous_archive_digest"] == _digest(parent), "parent digest")
        for key in (
            "mission_id",
            "pool_ref",
            "execution_ref",
            "evaluation_scope_ref",
            "model_source",
            "limits",
        ):
            _require(parent[key] == archive[key], f"parent {key}")
        _require(_dates(parent["window"]["oos"])[-1] < train[0], "consumed parent window")


def snapshot_bar(frozen: FrozenOHLCV, index: int, day: datetime):
    """Project a verified snapshot with exactly the same price scale on both paths."""
    bar = frozen.bar
    _require(bar.event_time == day, "snapshot session")
    return {
        "session": index,
        "session_date": day.astimezone(UTC).isoformat(),
        **{
            field: int(getattr(bar, field) / frozen.tick_size)
            for field in ("open", "high", "low", "close")
        },
        "volume_lots": bar.volume_lots,
    }


def _project(manifests, symbol, refs, dates):
    _require(isinstance(manifests, list) and len(manifests) == len(refs), "manifest count")
    bars = []
    for i, (manifest, ref, day) in enumerate(zip(manifests, refs, dates, strict=True)):
        frozen = FrozenOHLCV.decode(manifest.encode("utf-8"))
        _require(frozen.snapshot_id == ref and frozen.as_of == dates[-1], "snapshot identity")
        _require(frozen.bar.instrument == f"SYN_{symbol}", "snapshot symbol")
        bars.append(snapshot_bar(frozen, i, day))
    return bars


def check_snapshots(archive, *, historical):
    protocol = archive["protocol"]
    train = archive["train_data"]
    evaluation = archive["evaluation"]
    window = archive["window"]
    refs = train["snapshot_refs"]
    oos_refs = evaluation["oos_refs"] if evaluation else []
    _require(train["sessions"] == window["train"], "training dates")
    _require(protocol["snapshot_ids"] == sorted(refs), "protocol snapshots")
    _require(protocol["frozen_at"] == window["cutoff"], "protocol cutoff")
    if evaluation:
        _require(evaluation["oos_dates"] == window["oos"], "OOS dates")
    _require(
        len(refs) == len(window["train"])
        and (not evaluation or len(oos_refs) == len(window["oos"])),
        "snapshot lengths",
    )
    all_refs = refs + oos_refs
    _require(
        len(set(all_refs)) == len(all_refs)
        and all(re.fullmatch("[0-9a-f]{64}", ref) for ref in all_refs),
        "snapshot references",
    )
    symbol = train["symbol"]
    _require(re.fullmatch("[0-9]{6}", symbol), "selected symbol")
    selected = archive["decision"]["selected_ref"]
    if selected.startswith("TOPIC-"):
        _require(selected == f"TOPIC-{symbol}", "selected topic")
    calls = {call["role"]: call for call in archive["role_calls"]}
    for role in ("A02", "A04"):
        _require(calls[role]["context"].get("symbol", symbol) == symbol, f"{role} symbol")
    _require(archive["pool_ref"] == calls["A01"]["context"]["pool_ref"], "pool")
    opportunity = archive["opportunity"]
    if "candidates" in calls["A01"]["context"]:
        topic = f"TOPIC-{symbol}"
        a00 = calls["A00"]["context"]
        (offer,) = [item for item in a00["opportunities"] if item["topic_ref"] == topic]
        a02 = calls["A02"]["context"]
        _require(
            offer["symbol"] == symbol
            and offer["opportunity_id"] == archive["selected_opportunity_id"]
            and offer["opportunity_id"] in calls["A02"]["refs"]
            and offer["evidence_ref"] in refs
            and offer["evidence_ref"] in a02["evidence_refs"]
            and offer["fact"] == a02["observed_fact"],
            "selected nomination",
        )
        if archive["decision"]["action"] in ("REVISE", "CHANGE_METHOD"):
            _require(a00["parent_topic"] == topic, "revised topic")
    if "opportunities" in opportunity:
        topic = f"TOPIC-{symbol}"
        candidates = calls["A01"]["context"]["candidates"]
        (item,) = [c for c in candidates if c["topic_ref"] == topic]
        _require(item["symbol"] == symbol and set(item["snapshot_refs"]) <= set(refs), "nominee")
        (nomination,) = [c for c in opportunity["opportunities"] if c["topic_ref"] == topic]
        _require(nomination["evidence_ref"] in refs, "nomination evidence")
    else:
        _require(set(opportunity["candidate_refs"]) <= set(refs), "opportunity snapshots")
    if historical and "snapshot_manifests" not in archive:
        return None
    manifests = archive["snapshot_manifests"]
    if evaluation:
        bars = _project(manifests["oos"], symbol, oos_refs, _dates(window["oos"]))
        _require(_digest(bars) == _digest(evaluation["bars"]), "snapshot prices")
    else:
        _require(manifests["oos"] == [], "unconsumed OOS")
    bars = _project(manifests["train"], symbol, refs, _dates(window["train"]))
    if not historical:
        (quote,) = [c for c in calls["A01"]["context"]["candidates"] if c["symbol"] == symbol]
        _require(
            quote["snapshot_refs"] == refs[-3:]
            and archive["pool_digests"][quote["topic_ref"]]
            == sha256(":".join(refs).encode()).hexdigest()
            and quote["close_change"] == str(Fraction(bars[-1]["close"], bars[0]["close"]) - 1)
            and bars[0]["volume_lots"] > 0
            and quote["volume_change"]
            == str(Fraction(bars[-1]["volume_lots"], bars[0]["volume_lots"]) - 1),
            "selected training evidence",
        )
    return bars


def _strategy_compared(node):
    return node["state"] == "SUCCEEDED" or "failed_write" in node


def needs_revision_probe(archive):
    """Successful revisions compare an existing version, even if OOS never started."""
    nodes = {n["key"]: n for n in archive["nodes"]}
    if not _strategy_compared(nodes["strategy"]):
        return False
    calls = {c["role"]: c for c in archive["role_calls"]}
    return (
        archive["decision"]["action"] in ("REVISE", "CHANGE_METHOD")
        and calls["A04"]["context"].get("parent_version") is not None
    )


def _check_stage_evidence(archive, nodes, calls):
    """Require explicit nulls outside the executed prefix of a current archive."""

    def fields(reached, *names):
        for name in names:
            _require((archive[name] is not None) == reached, f"{name} stage")

    done = {key for key, node in nodes.items() if node["state"] == "SUCCEEDED"}
    selected = "decision" in done and not nodes["decision"]["terminal_reason"]
    evaluated = "backtest" in done
    probe = needs_revision_probe(archive)
    fields("opportunity" in done, "opportunity")
    fields("decision" in done, "decision")
    fields(selected, "selected_opportunity_id")
    fields("hypothesis" in done, "hypothesis", "hypothesis_key")
    fields("split" in done, "protocol", "search_scope")
    fields(probe, "revision_probe")
    fields(evaluated or probe, "train_data", "snapshot_manifests")
    fields(
        evaluated,
        "strategy",
        "candidate_id",
        "candidate",
        "parameters",
        "parameters_digest",
        "costs",
        "evaluation",
        "feedback",
    )
    fields("risk" in done, "risk")
    fields("archive" in done, "disposition")
    if evaluated or probe:
        _require(set(archive["snapshot_manifests"]) == {"train", "oos"}, "snapshot partitions")
        _require(set(archive["train_data"]) == {"symbol", "sessions", "snapshot_refs"}, "training")
    if archive["reason"] == "INEFFECTIVE_REVISION":
        _require(probe, "ineffective revision")
    if not selected:
        fields(False, "parent_artifact_digest")
        return

    decision = archive["decision"]
    context = calls["A00"]["context"]
    revising = decision["action"] in ("REVISE", "CHANGE_METHOD")
    topic = context["parent_topic"] if revising else decision["selected_ref"]
    (offer,) = [item for item in context["opportunities"] if item["topic_ref"] == topic]
    _require(archive["selected_opportunity_id"] == offer["opportunity_id"], "selected nomination")
    if "A02" in calls:
        request = calls["A02"]
        _require(
            request["context"]["symbol"] == offer["symbol"]
            and request["context"]["observed_fact"] == offer["fact"]
            and offer["evidence_ref"] in request["context"]["evidence_refs"]
            and offer["opportunity_id"] in request["refs"],
            "A02 nomination",
        )
    if "split" in done:
        refs = archive["protocol"]["snapshot_ids"]
        choices = calls["A01"]["context"]["candidates"]
        (chosen,) = [c for c in choices if c["topic_ref"] == topic]
        _require(
            len(set(refs)) == len(refs) == len(archive["window"]["train"])
            and refs == sorted(refs)
            and all(re.fullmatch("[0-9a-f]{64}", ref) for ref in refs)
            and set(chosen["snapshot_refs"]) <= set(refs)
            and offer["evidence_ref"] in refs,
            "protocol training snapshots",
        )

    # A rejected first proposal has no version to compare. A completed parent
    # does, including on a fresh topic where no revision probe is needed.
    followup = archive["round_no"] > 1
    reason = context["parent_reason"] if followup else None
    resumed = archive.get("worker_bound") is True and reason in WORKER_WAITS
    if followup:
        _require(resumed or reason in ("", "BACKTEST_LOSS", "STRATEGY_REJECTED"), "parent decision")
        _require((bool(reason) and not resumed) == revising, "revision action")
        _require(
            (context.get("parent_feedback") or {}).get("reason")
            == ("BACKTEST_LOSS" if reason == "BACKTEST_LOSS" else None),
            "parent feedback reason",
        )
    else:
        _require(not revising and context["parent_topic"] is None, "first proposal")
    prior = followup and reason != "STRATEGY_REJECTED"
    if resumed:
        prior = calls.get("A04", {}).get("context", {}).get("parent_version") is not None
    fields(prior and ("strategy" in done or probe), "parent_artifact_digest")
    if "A04" in calls:
        request = calls["A04"]
        proposal = request["context"]
        version = proposal["parent_version"]
        _require(
            request["refs"] == [archive["hypothesis_key"]]
            and proposal["hypothesis"] == archive["hypothesis"]
            and proposal["symbol"] == offer["symbol"]
            and (
                type(version) is int and 1 <= version < archive["round_no"]
                if prior
                else version is None
            ),
            "A04 proposal",
        )
        if prior and revising:
            _require(
                proposal["parent_spec"]
                and proposal["parent_hypothesis"] == calls["A02"]["context"]["parent_hypothesis"],
                "revision parent",
            )
        else:
            _require(
                "parent_spec" not in proposal and "parent_hypothesis" not in proposal,
                "unexecuted revision",
            )


def _check_limits(archive):
    limits = MissionLimits(**archive["limits"])
    worker = archive.get("worker_bound") is True
    if worker:
        _require(
            archive["model_source"] == "MOCK"
            and archive["scope"] == "LAB_OFFLINE"
            and limits.cost_minor == 0,
            "worker scope",
        )
    required_runs = limits.rounds + (2 if needs_revision_probe(archive) else 0)
    if worker and "exploration" not in archive:
        spent = archive["prior_probe_runs"]
        _require(
            type(spent) is int
            and spent % 2 == 0
            and 0 <= spent <= 2 * max(0, archive["round_no"] - 2),
            "prior probe allowance",
        )
        required_runs += spent
    _require(
        archive["round_no"] <= limits.rounds <= (MAX_WORKER_ROUNDS if worker else 2)
        and limits.concurrency == 1
        and limits.wall_seconds >= 60 * limits.rounds
        and limits.max_compute_runs >= required_runs,
        "resource limits",
    )
    tokens = cost = count = 0
    for call in archive["role_calls"]:
        if call["status"] == "SETTLED":
            count += 1
            for field in ("input_tokens", "output_tokens"):
                value = call[field]
                _require(type(value) is int and value >= 0, "token usage")
                tokens += value
        value = call["cost_minor"]
        _require(type(value) is int and value >= 0, "role cost")
        cost += value
    _require(
        count <= limits.model_calls_per_round
        and tokens <= limits.tokens_per_round
        and cost <= limits.cost_minor,
        "role budget",
    )


def _check_write_failure(archive, node):
    detail = node["failed_write"]
    stage = {
        "hypothesis": "HYPOTHESIS",
        "split": "PROTOCOL",
        "strategy": "STRATEGY_PARAMS",
        "backtest": "RESULT",
    }[node["key"]]
    code = detail["code"]
    if (
        node["key"] == "strategy"
        and archive.get("schema") in (opportunity_search.PREVIOUS_SCHEMA, opportunity_search.SCHEMA)
        and code in ("TRAINING_PREPARE_ERROR", "TRAINING_STORAGE_ERROR")
    ):
        stage = "TRAINING_PREPARE" if code == "TRAINING_PREPARE_ERROR" else "TRAINING_RECEIPT"
    expected = {"stage": stage, "code": code}
    if stage == "TRAINING_RECEIPT":
        record = archive["exploration"]["training_receipt"]
        _require(record["state"] == "WRITE_FAILED", "uncommitted training receipt")
        expected["receipt_digest"] = record["digest"]
    if stage == "TRAINING_PREPARE":
        _require(archive["exploration"]["comparison"] is None, "comparison before training")
    if stage == "RESULT":
        tag = sha256(archive["mission_id"].encode()).hexdigest()[:10].upper()
        expected["attempt_id"] = f"SYNTH-V33-{tag}-{archive['round_no']}"
        for name in ("ledger_digest", "evidence_digest"):
            _require(re.fullmatch("[0-9a-f]{64}", detail[name]), "unpublished result")
            expected[name] = detail[name]
    if node["owner"] in ("A02", "A04"):
        (call,) = [c for c in archive["role_calls"] if c["role"] == node["owner"]]
        _require(call["status"] == "SETTLED", "proposal before failed write")
    summary = f"UNKNOWN_FAULT:{code}"
    _require(
        archive.get("schema") in ("AutonomousRoundArchive.v4", *opportunity_search.SCHEMAS)
        and archive["reason"] == "UNKNOWN_FAULT"
        and archive["failure_codes"] == [code]
        and (
            stage in ("TRAINING_PREPARE", "TRAINING_RECEIPT")
            or code
            in {
                "DUPLICATE_STAGE",
                "EXECUTION_CONFLICT",
                "LINEAGE_STORAGE_ERROR",
                "LINEAGE_LINK_MISMATCH",
                "UNKNOWN_EXECUTION",
                "STAGE_ORDER_INVALID",
                "TAMPERED",
                "INVALID_PAYLOAD",
                "INVALID_DIGEST",
                "DIGEST_MISMATCH",
                "INVALID_CONTRACT",
            }
        )
        and detail == expected
        and node["summary"] == summary
        and node["result_digest"] == failure_result(f"{summary}:{_digest(detail)}").digest,
        "lineage write failure",
    )


def _check_failed_task(archive, node):
    reason = node["terminal_reason"]
    output = None
    if reason == "DATA_UNAVAILABLE":
        _require(
            node["key"] in ("pool", "backtest")
            and node["summary"] == reason
            and node["result_digest"] == failure_result(f"{reason}:{reason}").digest,
            "missing data failure",
        )
        if node["key"] == "pool":
            window = archive["window"]
            output = {
                "ref": f"WINDOW-R{archive['round_no']}",
                "status": "REJECT",
                "quality_flags": [],
                "reason_codes": [reason],
                "window": {
                    "as_of": window["cutoff"],
                    "train_end": window["cutoff"],
                    "oos_end": window["oos"][-1],
                },
            }
    _require(
        node.get("role_output") == output
        and node.get("context") is None
        and node.get("refs") in (None, []),
        "failed task evidence",
    )


def lineage_stop_summary(hypothesis_key, binding):
    """No chain exists on deduplication. Bind its decision to the A02 journal receipt."""
    return f"{binding['change_reason']}:{_digest([hypothesis_key, binding])}"


def _check_terminal(archive):
    nodes = archive["nodes"]
    status = archive["terminal_status"]
    reason = archive["reason"]
    codes = archive["failure_codes"]
    active = [n for n in nodes if n["state"] != "CANCELLED"]
    _require(active and active == nodes[: len(active)], "node order")
    _require(
        all(n["state"] == "SUCCEEDED" and not n["terminal_reason"] for n in active[:-1])
        and all(n["terminal_reason"] == "UPSTREAM_NOT_EXECUTED" for n in nodes[len(active) :]),
        "node transitions",
    )
    last = active[-1]
    for node in nodes:
        if "failed_write" in node:
            _require(node is last and node["state"] == "FAILED", "failed write stage")
            _check_write_failure(archive, node)
    _require(
        (archive["evaluation"] is not None) == (nodes[6]["state"] == "SUCCEEDED"), "backtest state"
    )
    if status == "BACKTESTED":
        _require(
            last["key"] == "archive"
            and last["state"] == "SUCCEEDED"
            and not last["terminal_reason"]
            and archive["task_id"] == last["task_id"],
            "completed round",
        )
        return
    _require(reason and last["terminal_reason"] == reason and codes, "terminal reason")
    expected_task = last["task_id"] if status == "FAILED" else None
    _require(archive["task_id"] == expected_task, "terminal task")
    if last["state"] == "FAILED":
        _require(
            status == "FAILED"
            and reason
            in {
                "DATA_UNAVAILABLE",
                "BUDGET_EXHAUSTED",
                "STRATEGY_RUNTIME_ERROR",
                "STRATEGY_REJECTED",
                "ROLE_REJECTED",
                "UNKNOWN_FAULT",
            },
            "failed node",
        )
        _check_failed_task(archive, last)
        if "failed_write" in last:
            return
        if reason == "UNKNOWN_FAULT":
            _require(
                codes[0] not in ("TRAINING_PREPARE_ERROR", "TRAINING_STORAGE_ERROR"),
                "missing training failure evidence",
            )
            _require(
                last["summary"].startswith("UNKNOWN_FAULT:")
                and last["result_digest"] == failure_result(last["summary"]).digest,
                "unknown fault digest",
            )
        if reason in ("STRATEGY_REJECTED", "STRATEGY_RUNTIME_ERROR", "ROLE_REJECTED"):
            if reason == "ROLE_REJECTED":
                _require(
                    last["owner"] in ("A01", "A00", "A02", "A04", "A09"), "rejected role owner"
                )
            else:
                _require(last["owner"] in ("A04", "A05"), "strategy failure owner")
            # The host and model nodes use the same deterministic task result.
            _require(
                isinstance(codes, list)
                and len(codes) == 1
                and re.fullmatch("[A-Z][A-Z0-9_]*", codes[0])
                and last["summary"] == f"{reason}:{codes[0]}"
                and last["result_digest"] == failure_result(last["summary"]).digest,
                "failure code or digest",
            )
        else:
            _require(codes == [reason], "failure code")
            if reason == "BUDGET_EXHAUSTED":
                _require(
                    last["owner"] in ("A01", "A00", "A02", "A04", "A09")
                    and last["summary"].startswith(reason + ":")
                    and last["result_digest"] == failure_result(reason).digest,
                    "budget failure",
                )
        return
    _require(last["state"] == "SUCCEEDED", "terminal state")
    key = last["key"]
    if key in ("decision", "pool", "hypothesis", "strategy"):
        summary = (
            lineage_stop_summary(archive["hypothesis_key"], archive["lineage_binding"])
            if key == "hypothesis"
            else reason
        )
        if key == "strategy" and archive.get("schema") in opportunity_search.SCHEMAS:
            summary = opportunity_search.strategy_summary(
                reason, archive["exploration"]["comparison"]
            )
        _require(
            last["refs"] == [] and last["context"] is None and last["summary"] == summary,
            "stopped task evidence",
        )
        if key == "pool":
            empty = (
                opportunity_search.pool_digest(archive["pool_ref"], None, archive["exploration"])
                if archive.get("schema") in opportunity_search.SCHEMAS
                else failure_result(f"{reason}:{reason}").digest
            )
            _require(last["result_digest"] == empty, "empty pool")
    if key == "decision":
        action = archive["decision"]["action"]
        expected = {
            "NO_OP": "NO_OP",
            "WAIT_NEW_DATA": "NO_OP",
            "PAUSE": "CANCELLED",
            "STOP": "CANCELLED",
        }
        _require(
            status == expected[action] and reason == f"A00_{action}" and codes == [action],
            "decision stop",
        )
    elif key == "hypothesis":
        _require(
            archive.get("schema") in ("AutonomousRoundArchive.v4", *opportunity_search.SCHEMAS)
            and status == "NO_OP"
            and reason in ("NO_NEW_EVIDENCE", "LEGACY_EVIDENCE_UNKNOWN")
            and codes == [reason]
            and archive["hypothesis"]
            and archive["hypothesis_key"]
            and archive["lineage_binding"]
            and archive["lineage"] == [],
            "hypothesis stop",
        )
    elif key == "risk":
        risk = archive["risk"]
        _require(
            status == "FAILED"
            and reason == "RISK_REJECTED"
            and risk["status"] != "PASS"
            and codes == (risk["reason_codes"] or [reason]),
            "risk rejection",
        )
    else:
        expected = {
            "pool": ("NO_OP", "NO_OPPORTUNITY"),
            "strategy": ("NO_OP", "INEFFECTIVE_REVISION"),
            "archive": ("FAILED", "A09_REJECTED"),
        }
        if (
            archive.get("schema") in opportunity_search.SCHEMAS
            and reason in opportunity_search.STOP
        ):
            expected["strategy"] = ("NO_OP", reason)
        _require(expected.get(key) == (status, reason) and codes == [reason], "terminal node")


def _check_windows(archive):
    declared = archive["window"]
    window = {
        "as_of": declared["cutoff"],
        "train_end": declared["cutoff"],
        "oos_end": declared["oos"][-1],
    }
    for node in (archive["nodes"][0], archive["nodes"][4]):
        if node["state"] != "SUCCEEDED":
            continue
        ref = (
            f"WINDOW-R{archive['round_no']}"
            if node["key"] == "pool"
            else archive["protocol"]["protocol_id"]
        )
        empty = node["terminal_reason"] == "NO_OPPORTUNITY"
        expected = {
            "window": window,
            "ref": ref,
            "status": "REJECT" if empty else "AVAILABLE",
            "quality_flags": [],
            "reason_codes": ["NO_OPPORTUNITY"] if empty else [],
        }
        _require(node["role_output"] == expected, "A03 window")
        if not empty:
            _require(node["context"] == {"window": window} and node["refs"] == [ref], "A03 request")


def _check_offers(archive):
    calls = {c["role"]: c for c in archive["role_calls"]}
    discovery = calls.get("A01", {})
    context = discovery.get("context", {})
    if "candidates" not in context:
        return
    candidates = context["candidates"]
    _require(
        0 < len(candidates) <= min(3, archive["limits"]["candidate_count"])
        and context["decision_time"] == archive["window"]["cutoff"]
        and context["pool_ref"] == archive["pool_ref"],
        "discovery scope",
    )
    if "A00" not in calls:
        return
    nominations = nominated_opportunities(
        discovery["decision"],
        candidates=candidates,
        allowed_refs=tuple(discovery["refs"]),
        pool_ref=archive["pool_ref"],
        decision_time=context["decision_time"],
    )
    decision = calls["A00"]["context"]
    _require(decision["decision_time"] == context["decision_time"], "decision cutoff")
    for item, offer in zip(candidates, decision["opportunities"], strict=True):
        nominee = nominations[item["topic_ref"]]
        _require(
            all(
                item[k] == offer[k]
                for k in ("topic_ref", "symbol", "close_change", "volume_change")
            )
            and item["topic_ref"] == "TOPIC-" + item["symbol"]
            and nominee.opportunity_id == offer["opportunity_id"]
            and list(nominee.feature_refs) == offer["features"]
            and nominee.observed_facts[0].evidence_refs[0] == offer["evidence_ref"]
            and nominee.observed_facts[0].text == offer["fact"],
            "A01/A00 evidence",
        )
    for role in ("A02", "A04"):
        if role in calls:
            downstream = calls[role]["context"]
            _require(
                downstream["parent_reason"] == decision.get("parent_reason")
                and downstream["action"] == archive["decision"]["action"]
                and downstream["change_from_parent"] == archive["decision"]["change_from_parent"],
                "decision diagnosis",
            )


def _check_failed_call(archive, node, calls):
    role = node["owner"]
    reason = node["terminal_reason"]
    call = calls.get(role)
    # Training arms and the OOS attempt share the mission's compute ceiling.
    if role == "A04" and archive.get("schema") in opportunity_search.SCHEMAS:
        required = opportunity_search.required_compute(archive, calls)
    elif (
        role == "A04"
        and archive["decision"]["action"] in ("REVISE", "CHANGE_METHOD")
        and calls["A00"]["context"]["parent_reason"] == "BACKTEST_LOSS"
    ):
        required = archive["round_no"] + 2
        if archive.get("worker_bound") is True:
            required = archive["limits"]["rounds"] + archive["prior_probe_runs"] + 2
    else:
        required = 0
    if required > archive["limits"]["max_compute_runs"]:
        _require(
            reason == "BUDGET_EXHAUSTED"
            and call is None
            and node["summary"] == "BUDGET_EXHAUSTED:insufficient training probe allowance",
            "probe allowance",
        )
        return
    if reason == "UNKNOWN_FAULT" and call is None:
        return
    _require(call is not None, "missing failed role")
    if role == "A02" and archive["failure_codes"] == ["HYPOTHESIS_NOT_ALLOWED"]:
        _require(call["status"] == "SETTLED", "missing host-rejected proposal")
    if call["status"] == "SETTLED":
        _require(reason != "BUDGET_EXHAUSTED", "settled over budget")
        _require(role != "A04" or reason != "ROLE_REJECTED", "settled A04 rejection")


def rejected_call_reason(call):
    """Only a verifiable defect in an A04 proposal is a strategy rejection."""
    code = call["error_code"]
    if code == "BUDGET_EXHAUSTED":
        return code
    raw = call["raw"]
    if call["role"] != "A04" or not isinstance(raw, str) or len(raw) > MAX_RESPONSE:
        return "ROLE_REJECTED"
    try:
        body = json.loads(raw)
        if (
            not isinstance(body, dict)
            or body.get("schema") != strategy_spec_v2.SCHEMA
            or "error" in body
            or "errors" in body
            or not any(isinstance(body.get(k), list) and body[k] for k in ("entry", "exit"))
        ):
            return "ROLE_REJECTED"
        spec = strategy_spec_v2.validate_strategy_spec(body)
        strategy_spec_v2.compile_strategy_spec(spec)
    except strategy_spec_v2.InvalidStrategySpec as exc:
        return "STRATEGY_REJECTED" if exc.code == code else "ROLE_REJECTED"
    except (ValueError, TypeError, RecursionError):
        return "ROLE_REJECTED"
    if code == "FIELD_MISMATCH" and any(
        call["context"].get(key) != spec[key] for key in ("market", "period", "execution_ref")
    ):
        return "STRATEGY_REJECTED"
    return "ROLE_REJECTED"


def legacy_a04_failure(archive):
    """Old exploration archives sometimes called an A04 outage a strategy diagnosis."""
    if (
        archive.get("schema")
        not in (opportunity_search.LEGACY_SCHEMA, opportunity_search.PREVIOUS_SCHEMA)
        or archive["reason"] != "STRATEGY_REJECTED"
    ):
        return False
    call = archive["role_calls"][-1]
    return (
        call["role"] == "A04"
        and call["status"] == "REJECTED"
        and rejected_call_reason(call) == "ROLE_REJECTED"
    )


def can_repair_strategy(archive):
    """Apply the same parent eligibility rule to live dispatch and offline replay."""
    if (
        archive["terminal_status"] != "FAILED"
        or archive["reason"] != "STRATEGY_REJECTED"
        or (archive.get("exploration") or {}).get("capability_request")
    ):
        return False
    call = archive["role_calls"][-1]
    if call["role"] != "A04":
        return False
    if call["status"] == "SETTLED":
        # Host rejection after acceptance is recompiled in replay_frozen_round.
        return call["decision"] is not None
    return (
        call["status"] == "REJECTED"
        and archive["failure_codes"] == [call["error_code"]]
        and rejected_call_reason(call) == "STRATEGY_REJECTED"
    )


def _check_rejected_call(archive, node, call, request, input_cap, refusal):
    """Replay the rejection at its actual boundary without invoking a model."""
    code = call["error_code"]
    budget = code == "BUDGET_EXHAUSTED"
    _require(
        node["state"] == "FAILED"
        and (archive["reason"] == rejected_call_reason(call) or legacy_a04_failure(archive))
        and archive["failure_codes"] == [code]
        and call["cost_minor"] == 0
        and all(
            call[k] is None
            for k in (
                "decision",
                "model",
                "call_ref",
                "prompt_digest",
                "response_digest",
                "input_tokens",
                "output_tokens",
            )
        ),
        "rejected role receipt",
    )
    raw = call["raw"]
    mock = call["model_source"] == "MOCK"
    if "raw_hex" in call:
        _require(not mock and isinstance(raw, str) and not budget, "wire response")
        body = bytes.fromhex(call["raw_hex"])
        _require(
            body.hex() == call["raw_hex"]
            and body.decode("utf-8", errors="replace") == raw
            and raw.encode("utf-8") != body,
            "wire response encoding",
        )
    if "rejected_usage" in call:
        _require(mock and code == "FIXTURE_ERROR" and isinstance(raw, str), "fixture refusal")
        usage = call["rejected_usage"]
        _require(
            0 < len(raw.encode("utf8", errors="surrogatepass")) <= MAX_RESPONSE
            and isinstance(usage, dict)
            and (
                not usage
                or (
                    set(usage)
                    == {"input_tokens", "output_tokens", "cached_input_tokens", "other_units"}
                    and not mock_usage_valid(Usage(**usage), input_cap)
                )
            ),
            "invalid fixture usage",
        )
        return
    if budget:
        _require(raw is None, "budget response")
        if refusal:
            _require(node["summary"] == f"BUDGET_EXHAUSTED:{refusal}", "reservation failure")
        else:
            # The controlled adapter can also be stopped by its independent
            # transport quota. Local call and token limits are reproducible.
            detail = node["summary"].partition(":")[2]
            _require(
                not mock
                and detail not in ("model call limit exhausted", "token budget exhausted")
                and any(word in detail.lower() for word in ("budget", "cap exceeded", "quota")),
                "unsubstantiated budget failure",
            )
        return
    if raw is None:
        allowed = {"INVALID_REQUEST", "DUPLICATE_CALL", "UNKNOWN_CALL"}
        allowed.update(
            {"FIXTURE_ERROR"} if mock else {"CALL_REJECTED", "CALL_UNSETTLED", "INVALID_PERMIT"}
        )
        if not mock and archive.get("schema") == opportunity_search.SCHEMA:
            allowed.add("TOKEN_BOUND_EXCEEDED")
        _require(code in allowed, "missing rejected response")
        return
    _require(isinstance(raw, str), "rejected response type")
    if "raw_hex" not in call:
        body = raw.encode("utf-8", errors="surrogatepass")
    _require(mock or len(body) <= MAX_RESPONSE, "transport response bounds")
    if mock and (not body or len(body) > MAX_RESPONSE):
        _require(code == "FIXTURE_ERROR", "fixture response bounds")
        return
    try:
        _parse(request, body)
    except ResearchRoleV2Rejected as exc:
        _require(exc.code == code, "response rejection code")
    else:
        raise ValueError("frozen rejected response was valid")


def _check_settled_call(archive, node, call, request, messages, input_cap):
    _require(
        call["error_code"] is None
        and "rejected_usage" not in call
        and "raw_hex" not in call
        and call["cost_minor"] == 0
        and call["prompt_digest"] == messages_digest(messages),
        "settlement",
    )
    if node["state"] == "FAILED" and archive["reason"] in (
        "STRATEGY_REJECTED",
        "STRATEGY_RUNTIME_ERROR",
    ):
        _require(
            (
                archive.get("schema") in opportunity_search.SCHEMAS
                and call["role"] == "A04"
                and archive["reason"] == "STRATEGY_REJECTED"
            )
            or (
                archive["decision"]["action"] in ("REVISE", "CHANGE_METHOD")
                and call["context"].get("parent_version") is not None
            ),
            "post-settlement strategy failure",
        )
    digest = call["response_digest"]
    raw = call["raw"]
    _require(type(raw) is str and sha256(raw.encode()).hexdigest() == digest, "response digest")
    outcome = _parse(request, raw.encode())
    _require(_digest(outcome) == _digest(call["decision"]), "role decision")
    if call["model_source"] == "MOCK":
        _require(
            call["model"] == "aqs-mock-v2"
            and mock_usage_valid(Usage(call["input_tokens"], call["output_tokens"]), input_cap)
            and call["call_ref"] == f"v2-mock:{request.mission_id}:{call['call_id']}:{digest}",
            "mock receipt",
        )
    else:
        _require(
            _identifier(call["model"])
            and re.fullmatch(r"v2-role:[0-9a-f]{64}:[0-9a-f]{64}", call["call_ref"])
            and call["call_ref"].endswith(":" + digest),
            "transport receipt",
        )
    if node["state"] == "SUCCEEDED":
        _require(
            call["decision"] == node["role_output"]
            and node["result_digest"] == _digest(call["decision"]),
            "node decision",
        )
    if node["state"] == "SUCCEEDED" and not node["terminal_reason"]:
        _require(node["context"] is not None, "missing node request")
    if node.get("context") is not None:
        _require(
            node["context"] == call["context"] and node["refs"] == call["refs"],
            "node request",
        )
    return outcome


def check_envelope(archive, node_specs, *, historical):
    _require(
        archive["scope"] == "LAB_OFFLINE" and archive["pipeline"] == "AUTONOMOUS_V2",
        "mission scope",
    )
    _require(archive["model_source"] in ("MOCK", "TEST_TRANSPORT"), "model source")
    _require(
        archive["admitted_count"] == 0
        and archive["gates"] == {"G6": "NOT_RUN", "G7": "NOT_RUN"}
        and archive["audit"]
        == {
            "independent_audit": "NOT_RUN",
            "blind_test": "NOT_RUN",
            "replay": "NOT_RUN",
            "research_grade": "INELIGIBLE",
        },
        "gates",
    )
    mission = archive["mission_id"]
    tag = sha256(mission.encode()).hexdigest()[:10]
    number = archive["round_no"]
    nodes = archive["nodes"]
    _require(len(nodes) == len(node_specs), "node count")
    for i, (node, (key, owner, work)) in enumerate(zip(nodes, node_specs, strict=True), 1):
        _require(
            node["key"] == key
            and node["owner"] == owner.value
            and node["seq"] == i
            and node["work_type"] == work.value
            and node["task_id"] == f"v33-{tag}-r{number}-{i}-{key}",
            "task identity",
        )
    if not historical:
        pool = nodes[0]
        digests = archive["pool_digests"]
        if pool["state"] == "SUCCEEDED" and not pool["terminal_reason"]:
            _require(
                digests
                and pool["result_digest"]
                == opportunity_search.pool_digest(
                    archive["pool_ref"], digests, archive.get("exploration")
                ),
                "pool digest",
            )
            if archive["role_calls"]:
                choices = archive["role_calls"][0]["context"]["candidates"]
                _require(set(digests) == {c["topic_ref"] for c in choices}, "pool topics")
        else:
            _require(digests is None, "unavailable pool")
    calls = archive["role_calls"]
    _require(isinstance(calls, list) and all(isinstance(c, Mapping) for c in calls), "role calls")
    _check_limits(archive)
    _check_terminal(archive)
    _check_windows(archive)
    _check_offers(archive)
    roles = [n["owner"] for n in nodes if n["owner"] in ("A01", "A00", "A02", "A04", "A09")]
    _require([call["role"] for call in calls] == roles[: len(calls)], "role order")
    by_role = {c["role"]: c for c in calls}
    for n in nodes:
        if n["state"] == "CANCELLED":
            result = failure_result(f"UPSTREAM_NOT_EXECUTED:{archive['reason']}")
            _require(
                n["summary"] == result.summary
                and n["result_digest"] == result.digest
                and all(field not in n for field in ("role_output", "refs", "context")),
                "cancelled node",
            )
        elif n["state"] == "FAILED" and n["owner"] in roles and not historical:
            _check_failed_call(archive, n, by_role)
        elif n["owner"] in roles and n["state"] == "SUCCEEDED":
            _require(
                any(c["task_id"] == n["task_id"] and c["status"] == "SETTLED" for c in calls),
                "missing settled role",
            )
    validated = {}
    reserved = 0
    limits = MissionLimits(**archive["limits"])
    for index, call in enumerate(calls):
        (node,) = [n for n in nodes if n["task_id"] == call["task_id"]]
        role = call["role"]
        _require(
            call["model_source"] == archive["model_source"]
            and call["round_no"] == number
            and node["state"] != "CANCELLED"
            and role == node["owner"]
            and call["call_id"] == f"v2-r{number}-{node['seq']}-{role}",
            "role binding",
        )
        request = RoleRequestV2(
            mission,
            number,
            node["task_id"],
            call["call_id"],
            AgentId(role),
            tuple(call["refs"]),
            call["context"],
        )
        _require(request.digest == call["request_digest"], "role request")
        messages = messages_for(request)
        cap, units = role_reservation(messages)
        if archive.get("schema") == opportunity_search.SCHEMA:
            cap, units = opportunity_usage.request_terms(call, cap)
            refusal = reservation_refusal(limits, index, reserved + units)
            reserved += token_exposure(call["usage"], units)
        else:
            reserved += units
            refusal = reservation_refusal(limits, index, reserved)
        if not historical and refusal:
            _require(
                call["status"] == "REJECTED" and call["error_code"] == "BUDGET_EXHAUSTED",
                "over-budget request",
            )
        if call["status"] == "REJECTED":
            _check_rejected_call(archive, node, call, request, cap, refusal)
        else:
            _require(call["status"] == "SETTLED" and role not in validated, "role status")
            validated[role] = _check_settled_call(archive, node, call, request, messages, cap)
    return validated


def check_parent(archive, parent):
    number = archive["round_no"]
    calls = {call["role"]: call for call in archive["role_calls"]}
    previous = archive["previous_archive_digest"]
    decision = calls.get("A00", {}).get("context", {})
    if "carried_strategy" in archive:
        _require(waiting_for_window(archive) and number > 1, "carried version")
    if parent is not None and waiting_for_window(archive):
        _require(archive.get("carried_strategy") == preceding_strategy(parent), "carried strategy")
    if number == 1:
        _require(
            "parent_ref" not in decision and "parent_feedback" not in decision, "first decision"
        )
        return
    _require(re.fullmatch("[a-f0-9]{64}", previous), "parent reference")
    if "A00" in calls:
        _require(
            decision["parent_ref"] == previous and previous in calls["A00"]["refs"], "A00 parent"
        )
        if archive["decision"] and archive["decision"]["action"] in ("REVISE", "CHANGE_METHOD"):
            _require(previous in archive["decision"]["memory_refs"], "decision memory")
    if "A02" in calls:
        _require(previous in calls["A02"]["refs"], "A02 parent")
    if parent is None:
        return
    if archive.get("worker_bound") is True and "exploration" not in archive:
        _require(
            archive["prior_probe_runs"]
            == parent["prior_probe_runs"] + 2 * int(needs_revision_probe(parent)),
            "prior probes",
        )
    reason = parent["reason"]
    eligible = (
        (parent["terminal_status"] == "BACKTESTED" and reason in ("", "BACKTEST_LOSS"))
        or can_repair_strategy(parent)
        or waiting_for_window(parent)
    )
    _require(eligible, "parent continuation")
    if "A00" in calls:
        _require(
            decision["parent_reason"] == reason
            and decision.get("parent_feedback") == (parent.get("feedback") if reason else None),
            "parent feedback",
        )
        if decision.get("parent_topic") is not None:
            _require(decision["parent_topic"] == parent["decision"]["selected_ref"], "parent topic")
    if reason and not waiting_for_window(parent) and "A02" in calls:
        _require(
            calls["A02"]["context"]["parent_hypothesis"] == parent["hypothesis"],
            "parent hypothesis",
        )
    strategy = archive["strategy"]
    prior = preceding_strategy(parent)
    if strategy:
        _require(
            strategy["parent_version"] == (prior["version"] if prior else None), "parent version"
        )
    context = calls.get("A04", {}).get("context", {})
    if "parent_version" in context:
        _require(
            context["parent_version"] == (prior["version"] if prior else None), "A04 parent version"
        )
    if context.get("parent_spec") is not None:
        _require(
            prior
            and prior["spec"] == context["parent_spec"]
            and parent["hypothesis"] == context["parent_hypothesis"]
            and prior["version"] == context["parent_version"],
            "revision parent",
        )


def check_execution(archive):
    """Cross-check completed host tasks against the archived execution."""
    evaluation = archive["evaluation"]
    strategy = archive["strategy"]
    number = archive["round_no"]
    tag = sha256(archive["mission_id"].encode()).hexdigest()[:10].upper()
    candidate = f"CAND-V33-{tag}-{number}"
    _require(
        archive["candidate_id"] == candidate
        and strategy["strategy_id"] == f"V33-{tag}"
        and evaluation["attempt_id"] == f"SYNTH-V33-{tag}-{number}",
        "execution identity",
    )
    calls = {call["role"]: call for call in archive["role_calls"]}
    _require(calls["A04"]["call_ref"] == strategy["model_call_ref"], "A04 receipt")
    nodes = {n["key"]: n for n in archive["nodes"]}
    _require(nodes["strategy"]["result_digest"] == strategy["spec_digest"], "strategy node")
    fill_count = evaluation["summary"]["fills"]
    backtest = nodes["backtest"]
    _require(
        backtest["refs"] == [candidate]
        and backtest["context"] == {"candidate_id": candidate}
        and backtest["result_digest"] == evaluation["evidence_digest"]
        and backtest["role_output"]
        == {
            "ref": candidate,
            "status": "COMPLETED",
            "candidate_id": candidate,
            "fill_count": fill_count,
            "reason_codes": [],
        },
        "backtest node",
    )
    if "A09" in calls:
        context = calls["A09"]["context"]
        _require(
            calls["A09"]["refs"] == [candidate]
            and context["ledger_digest"] == evaluation["ledger_digest"]
            and context["candidate_id"] == candidate
            and context["fills"] == fill_count,
            "archive role evidence",
        )
    risk = archive["risk"]
    _require((risk is not None) == (nodes["risk"]["state"] == "SUCCEEDED"), "risk status")
    if risk is not None:
        _require(
            risk["ref"] == candidate
            and (
                nodes["risk"]["terminal_reason"]
                or (
                    nodes["risk"]["context"] == {"risk_status": risk["status"]}
                    and nodes["risk"]["refs"] == [candidate]
                )
            )
            and nodes["risk"]["result_digest"] == _digest(risk)
            and nodes["risk"]["role_output"] == risk,
            "risk node",
        )
    if archive["terminal_status"] == "BACKTESTED":
        _require(
            risk
            and risk["status"] == "PASS"
            and archive["disposition"]["disposition"] == "KEEP"
            and archive["disposition"]["ref"] == candidate,
            "completed disposition",
        )
    if archive["reason"] == "A09_REJECTED":
        _require(archive["disposition"]["disposition"] == "REJECT", "rejection")


def check_lineage(archive, parent, *, historical):
    """Verify exactly the stages reached, even when a revision stops before OOS."""
    nodes = {n["key"]: n for n in archive["nodes"]}
    calls = {c["role"]: c for c in archive["role_calls"]}
    hkey = archive["hypothesis_key"]
    protocol = archive["protocol"]
    strategy = archive["strategy"]
    evaluation = archive["evaluation"]
    number = archive["round_no"]
    tag = sha256(archive["mission_id"].encode()).hexdigest()[:10].upper()
    _require(
        (hkey is not None) == (nodes["hypothesis"]["state"] == "SUCCEEDED")
        and (protocol is not None) == (nodes["split"]["state"] == "SUCCEEDED"),
        "lineage state",
    )
    if not historical:
        _check_stage_evidence(archive, nodes, calls)
    elif evaluation is None:
        # Old schemas may omit evidence. They cannot claim data for unrun stages.
        probe = needs_revision_probe(archive)
        for key in ("revision_probe", "train_data", "snapshot_manifests"):
            _require((archive.get(key) is not None) == probe, f"historical {key}")
        _require(
            all(
                archive.get(key) is None
                for key in (
                    "strategy",
                    "candidate_id",
                    "candidate",
                    "risk",
                    "disposition",
                    "parameters",
                    "parameters_digest",
                    "costs",
                    "feedback",
                )
            ),
            "unexecuted stage",
        )
    if nodes["hypothesis"]["state"] == "SUCCEEDED" and nodes["hypothesis"]["terminal_reason"]:
        # The host stopped after checking the proposal against retained evidence.
        # No research record was appended in this round.
        _require(hkey and archive["lineage"] == [] and not protocol, "stopped hypothesis")
        return
    if not hkey:
        _require(
            archive["lineage"] == [] and not archive.get("parent_artifact_digest"),
            "lineage without hypothesis",
        )
        return
    decision = archive["decision"]
    opportunity_id = archive["opportunity"].get("opportunity_id") or archive.get(
        "selected_opportunity_id"
    )
    payloads = {
        "TOPIC_SELECTION": {
            "decision_id": decision["decision_id"],
            "selected_ref": decision["selected_ref"],
            "opportunity_id": opportunity_id,
            "decision": decision,
        },
        "HYPOTHESIS": {
            "hypothesis_id": hkey,
            "hypothesis_key": hkey,
            "hypothesis": archive["hypothesis"],
        },
    }
    if protocol:
        _require(nodes["split"]["result_digest"] == _digest(protocol), "protocol node")
        payloads["PROTOCOL"] = {
            **protocol,
            "hypothesis_id": hkey,
            "trial_cap": 1,
            "cost_ref": archive["costs_ref"],
        }

    proposal = nodes["strategy"]
    parent_digest = archive.get("parent_artifact_digest")
    parent_version = None
    if proposal["state"] == "SUCCEEDED" or needs_revision_probe(archive):
        call = calls["A04"]
        parent_version = (
            strategy["parent_version"] if strategy else call["context"].get("parent_version")
        )
        if parent is not None:
            actual = (preceding_strategy(parent) or {}).get("artifact_digest")
            _require(historical or parent_digest == actual, "parent artifact")
            parent_digest = actual
        if not historical:
            if parent_version is None:
                _require(parent_digest is None, "unexpected parent artifact")
            else:
                _require(
                    type(parent_version) is int
                    and 1 <= parent_version < number
                    and re.fullmatch("[0-9a-f]{64}", parent_digest),
                    "revision parent",
                )
        if strategy:
            _require(strategy["version"] == (parent_version or 0) + 1, "strategy version")
        if not proposal["terminal_reason"]:
            payloads["STRATEGY_PARAMS"] = {
                "strategy_id": f"V33-{tag}",
                "protocol_id": protocol["protocol_id"],
                "parameter_space": archive["hypothesis"]["parameter_space"],
                "hypothesis_ref": hkey,
                "spec": call["decision"],
                "spec_digest": proposal["result_digest"],
                "parent_version": parent_version or 0,
                "parent_artifact_digest": parent_digest or "",
            }
    else:
        _require(parent_digest is None, "unbound parent artifact")
    if evaluation is not None:
        payloads["RESULT"] = {
            "candidate_id": archive["candidate_id"],
            "attempt_id": evaluation["attempt_id"],
            "strategy_id": strategy["strategy_id"],
            "terminal_reason": "BACKTESTED",
            "ledger_ref": evaluation["ledger_digest"],
            "ledger_digest": evaluation["ledger_digest"],
            "evidence_digest": evaluation["evidence_digest"],
            "summary": evaluation["summary"],
            "parent_archive_digest": archive["previous_archive_digest"] or "",
        }
    _require([r["stage"] for r in archive["lineage"]] == list(payloads), "lineage order")
    for record in archive["lineage"]:
        stage = record["stage"]
        # Historical A04 did not carry the parent version on a rejected proposal.
        if (
            historical
            and stage == "STRATEGY_PARAMS"
            and not parent_digest
            and (parent_version or (not strategy and number == 2 and parent is None))
        ):
            continue
        _require(record["payload_digest"] == _digest(payloads[stage]), f"{stage} lineage")
