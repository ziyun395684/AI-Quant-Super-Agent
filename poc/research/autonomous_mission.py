"""Autonomous V2 mission: fixed-version, host-validated research rounds.

Each round is a new nine-node DAG recorded through the task request journal and
the synthetic agent dispatcher. A round fixes the hypothesis and search scope
before the strategy spec is written, seals one candidate before OOS exposure and
checks proposed method changes on training data before a fresh round of
data. Unknown faults stop. Frozen role responses can be replayed without any
transport or model call.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import DecimalException
from fractions import Fraction
from functools import partial
from hashlib import sha256
from pathlib import Path
from time import time

from sqlalchemy import inspect as sqlalchemy_inspect
from sqlalchemy import text

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.research_roles_v2 import (
    ResearchRoleV2Rejected,
    RoleBudgetExhausted,
    RoleRequestV2,
    V2RoleReply,
    read_role_calls,
    validate_decision,
)
from poc.research import opportunity_search as discovery
from poc.research import opportunity_usage, strategy_runtime
from poc.research.feature_ops import MARKET_FIELDS
from poc.research.frozen_round_checks import (
    can_repair_strategy,
    check_envelope,
    check_execution,
    check_lineage,
    check_parent,
    check_snapshots,
    check_window,
    legacy_a04_failure,
    lineage_stop_summary,
    needs_revision_probe,
    preceding_strategy,
    rejected_call_reason,
    snapshot_bar,
    waiting_for_window,
)
from poc.research.hypothesis_contract import (
    HypothesisContractRejected,
    LineageConflict,
    LineageRejected,
    LineageStage,
    ResourceLimits,
    assess_policy_risk,
    begin_lineage,
    hypothesis_from_raw,
    hypothesis_key,
    load_lineage,
    nominated_opportunities,
    record_lineage,
    research_decision_from_raw,
    validate_topic_choice,
)
from poc.research.lab_stock_scan import StockOpportunity, scan_lab_stocks
from poc.research.local_strategy_registry import LocalStrategyRegistry, StrategyArtifactV2
from poc.research.mission_spec import MissionLimits
from poc.research.opportunity_probe import training_config, training_trace
from poc.research.strategy_runtime import (
    ENGINE_REF,
    CostModel,
    ReplayConfig,
    SearchScope,
    StrategyRuntimeRejected,
    compile_strategy_artifact,
    evaluate_candidate_oos,
    legacy_replay_result,
    replay_strategy,
    seal_candidate,
)
from poc.research.strategy_spec_v2 import (
    DEFAULT_REGISTRY,
    MAX_DEPTH,
    MAX_HELD_SESSIONS,
    MAX_NODES,
    MAX_WARMUP,
    MAX_WEIGHT_BPS,
    MAX_WINDOW,
    MIN_WEIGHT_BPS,
    InvalidStrategySpec,
    canonical_json,
    compile_strategy_spec,
    self_test_vectors,
    strategy_digest,
)
from poc.research.synthetic_experiment_register import (
    FrozenProtocol,
    SyntheticExperimentRegister,
)
from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_requests import (
    MAX_WORKER_ROUNDS,
    TaskExecutionResult,
    failure_result,
    mission_node_payload,
    record_task_result,
    save_mission_node,
)
from poc.security.control import SafetyControl
from poc.security.sandbox_artifacts import ArtifactRejected

PIPELINE = "AUTONOMOUS_V2"
BENCHMARK_REF = "V33-BENCH-SYNTH"
COSTS_REF = "V33-COSTS-ZERO"
RECOVERABLE_ROUND_REASONS = frozenset({"STRATEGY_REJECTED", "BACKTEST_LOSS"})
_STRATEGY_REJECTION_CODES = frozenset(
    {
        "INVALID_SPEC",
        "EXECUTION_REF_NOT_APPROVED",
        "RISK_REF_NOT_APPROVED",
        "MARKET_NOT_IN_SCOPE",
        "PERIOD_NOT_IN_SCOPE",
        "SIZING_OUT_OF_SCOPE",
        "HOLDING_EXCEEDS_SCOPE",
        "WARMUP_EXCEEDS_SCOPE",
        "OPERATOR_NOT_IN_SCOPE",
        "FEATURE_NOT_PERMITTED",
        "WINDOW_EXCEEDS_SCOPE",
        "DEPTH_EXCEEDS_SCOPE",
        "NODES_EXCEED_SCOPE",
        "SHORT_NOT_ALLOWED",
    }
)
_NODES = (
    ("pool", AgentId.A03, WorkType.DATA_RESEARCH),
    ("opportunity", AgentId.A01, WorkType.OPPORTUNITY_SCAN),
    ("decision", AgentId.A00, WorkType.ORCHESTRATION),
    ("hypothesis", AgentId.A02, WorkType.HYPOTHESIS),
    ("split", AgentId.A03, WorkType.DATA_RESEARCH),
    ("strategy", AgentId.A04, WorkType.STRATEGY_IMPLEMENTATION),
    ("backtest", AgentId.A05, WorkType.BACKTEST),
    ("risk", AgentId.A07, WorkType.RISK_REVIEW),
    ("archive", AgentId.A09, WorkType.ASSET_KNOWLEDGE),
)
_ROUNDS_DDL = """CREATE TABLE IF NOT EXISTS aqs_v33_rounds (
 mission TEXT NOT NULL, round_no INTEGER NOT NULL, status TEXT NOT NULL,
 reason TEXT NOT NULL DEFAULT '', failure_codes TEXT NOT NULL DEFAULT '[]',
 task_id TEXT, archive_digest TEXT, started_at TEXT NOT NULL, finished_at TEXT,
 PRIMARY KEY(mission, round_no))"""
_ARCHIVES_DDL = """CREATE TABLE IF NOT EXISTS aqs_lab_archives (
 mission TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)"""
ARCHIVE_SCHEMA = "AutonomousRoundArchive.v4"


def round_archive_key(mission_id: str, round_no: int) -> str:
    return mission_id if round_no == 1 else f"r{round_no}:{mission_id}"


def _canon(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _hex(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _iso_us(moment: datetime) -> str:
    """Microsecond ISO form used by T15 register/evidence documents."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _execution_id(mission_id: str, round_no: int) -> str:
    """Own the attempt even before A05 assigns a backtest attempt ID."""
    return _hex(_canon([PIPELINE, mission_id, round_no]))


def _verify_lineage_owner(archive, parent):
    """Check scientific evidence separately from the owner of this execution."""
    if archive.get("schema") not in (ARCHIVE_SCHEMA, *discovery.SCHEMAS) and "lineage_binding" not in archive:
        return
    owner = archive["lineage_binding"]
    if archive["hypothesis_key"] is None:
        if owner is not None:
            raise ValueError("unexpected lineage owner")
        return
    execution_id = _execution_id(archive["mission_id"], archive["round_no"])
    context = next(c["context"] for c in archive["role_calls"] if c["role"] == "A02")
    topic = "TOPIC-" + context["symbol"]
    evidence = archive["pool_digests"][topic]
    parent_id = owner["parent_execution_id"]
    if parent_id is not None and (
        not isinstance(parent_id, str) or not re.fullmatch("[0-9a-f]{64}", parent_id)
        or parent_id == execution_id
    ):
        raise ValueError("invalid research parent")
    reason = archive["reason"]
    if reason in ("NO_NEW_EVIDENCE", "LEGACY_EVIDENCE_UNKNOWN"):
        if (reason == "NO_NEW_EVIDENCE") != (parent_id is not None):
            raise ValueError("missing or unexpected duplicate reference")
        change = reason
    else:
        change = "NEW_TRAINING_EVIDENCE" if parent_id else None
    if owner != {
        "execution_id": execution_id, "evidence_digest": evidence,
        "parent_execution_id": parent_id, "change_reason": change,
    }:
        raise ValueError("frozen lineage ownership mismatch")
    if not isinstance(evidence, str) or not re.fullmatch("[0-9a-f]{64}", evidence):
        raise ValueError("invalid evidence reference")
    if parent is not None and parent.get("lineage_binding"):
        prior = parent["lineage_binding"]
        same_key = archive["hypothesis_key"] == parent["hypothesis_key"]
        if same_key and not parent_id:
            raise ValueError("missing research predecessor")
        if prior["execution_id"] == parent_id:
            same_data = prior["evidence_digest"] == evidence
            if not same_key or same_data != (reason == "NO_NEW_EVIDENCE"):
                raise ValueError("inconsistent research predecessor")
    binding_digest = _hex(_canon([archive["hypothesis_key"], owner]))
    for row in archive["lineage"]:
        if row["execution_id"] != execution_id or row["binding_digest"] != binding_digest:
            raise ValueError("foreign research stage")


def _payload(stage: LineageStage, value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"lineage payload for {stage.value} must be a mapping")
    return dict(value)


def round_feedback(
    summary: Mapping[str, object], *, benchmark_ref: str = BENCHMARK_REF
) -> dict[str, object]:
    """Pure host diagnosis of one completed real backtest, from its summary only."""
    if not isinstance(summary, Mapping):
        raise TypeError("backtest summary must be a mapping")
    net_return = Fraction(str(summary.get("net_return", "0")))
    fills = int(summary.get("fills", 0))
    if fills < 0:
        raise ValueError("backtest fill count must not be negative")
    return {
        "reason": "BACKTEST_LOSS" if net_return < 0 else "",
        "net_return": str(net_return),
        "fills": fills,
        "benchmark_ref": benchmark_ref,
    }


def next_round_policy(reason: str) -> dict[str, object]:
    """Pure round-2 policy: a diagnosed strategy rejection or real loss is repairable."""
    repairable = reason in RECOVERABLE_ROUND_REASONS
    return {
        "continue": repairable,
        "required_actions": ("REVISE", "CHANGE_METHOD") if repairable else (),
        "require_material_change": repairable,
    }


# Frozen data contract: the fields this mission's synthetic CSV window exposes.
AUTHORIZED_FEATURES = tuple(sorted(MARKET_FIELDS["STOCK"]))


def search_scope() -> SearchScope:
    return SearchScope(
        allowed_operators=tuple(DEFAULT_REGISTRY.names()),
        max_depth=MAX_DEPTH,
        max_nodes=MAX_NODES,
        max_window=MAX_WINDOW,
        max_warmup=MAX_WARMUP,
        max_holding_sessions=MAX_HELD_SESSIONS,
        markets=("STOCK",),
        periods=("1d",),
        sizing_min_bps=MIN_WEIGHT_BPS,
        sizing_max_bps=MAX_WEIGHT_BPS,
        allowed_features=AUTHORIZED_FEATURES,
    )


def _scope_parameters(scope: SearchScope) -> dict[str, object]:
    return {
        "allowed_operators": list(scope.allowed_operators),
        "max_depth": scope.max_depth,
        "max_nodes": scope.max_nodes,
        "max_window": scope.max_window,
        "max_warmup": scope.max_warmup,
        "max_holding_sessions": scope.max_holding_sessions,
        "markets": list(scope.markets),
        "periods": list(scope.periods),
        "sizing_min_bps": scope.sizing_min_bps,
        "sizing_max_bps": scope.sizing_max_bps,
        "allowed_features": list(scope.allowed_features),
    }


def scope_parameters(scope: SearchScope) -> bytes:
    """Canonical scope bytes whose digest equals ``scope.digest``."""
    return _canon(_scope_parameters(scope)).encode("utf-8")


def _scope_document(scope: SearchScope) -> dict[str, object]:
    document = _scope_parameters(scope)
    document["digest"] = scope.digest
    return document


def _final_parameters(spec: Mapping[str, object], hypothesis: object) -> dict[str, object]:
    """Explicit final parameter dict bound at seal and OOS evaluation."""
    integers: list[int] = []

    def walk(node: object) -> None:
        if isinstance(node, list):
            if len(node) == 2 and node[0] == "int" and type(node[1]) is int:
                integers.append(node[1])
                return
            for item in node:
                walk(item)

    walk(spec["entry"])
    walk(spec["exit"])
    return {
        "spec_integers": integers,
        "target_weight_bps": int(spec["sizing"]["value"]),
        "holding_sessions": int(hypothesis.holding),
        "hypothesis_parameters": dict(hypothesis.parameter_space),
    }


def _training_data(stage):
    candidate = stage["candidate"]
    return {
        "symbol": candidate.symbol,
        "sessions": [_iso(day) for day in stage["train_sessions"]],
        "snapshot_refs": list(candidate.snapshot_refs),
    }


def _mission_config() -> ReplayConfig:
    return training_config()


def revision_probe(parent_spec, parent_hypothesis, spec, hypothesis, bars, scope):
    """Reject inert edits, including signals masked by higher priority exits.

    Compare positions and next-close targets from one fixed training window
    before OOS access. Keep the normalized spec digests and signals for audit.
    """
    config = _mission_config()

    def checked(expression, raw):
        proposal = hypothesis_from_raw(raw, allowed_refs=AUTHORIZED_FEATURES)
        return strategy_runtime._compile_checked_spec(proposal, scope, expression), proposal

    def trace(compiled, proposal):
        result = replay_strategy(
            compiled, bars, config, costs=CostModel(0, 0), hypothesis=proposal, scope=scope,
        )
        return training_trace(result.rows, config)

    prior = checked(parent_spec, parent_hypothesis)
    proposed = checked(spec, hypothesis)
    before = trace(*prior)
    after = trace(*proposed)
    return {
        "parent_spec_digest": strategy_digest(parent_spec),
        "spec_digest": strategy_digest(spec),
        "train_bars_digest": _hex(_canon(bars)),
        "parent": before, "revision": after,
        "changed": any(
            (left["units"], left["effective_target"])
            != (right["units"], right["effective_target"])
            for left, right in zip(before, after, strict=True)
        ),
    }


def _verify_revision(archive, train_bars, spec, scope):
    """Compare both strategies on the same verified training data, never OOS."""
    a04 = next(call for call in archive["role_calls"] if call["role"] == "A04")
    context = a04["context"]
    strategy = archive.get("strategy") or {}
    if (context.get("hypothesis") != archive["hypothesis"]
            or context.get("action") != archive["decision"]["action"]
            or context.get("change_from_parent") != archive["decision"]["change_from_parent"]
            or (strategy and context.get("parent_version") != strategy["parent_version"])):
        raise ValueError("frozen A04 proposal mismatch")
    revising = context["action"] in ("REVISE", "CHANGE_METHOD") and context.get("parent_version")
    if not revising:
        if archive.get("revision_probe") is not None:
            raise ValueError("unexpected frozen revision probe")
        return
    expected = revision_probe(
        context["parent_spec"], context["parent_hypothesis"], spec, archive["hypothesis"],
        train_bars, scope,
    )
    if (_canon(expected) != _canon(archive.get("revision_probe"))
            or expected["changed"] != (archive["reason"] != "INEFFECTIVE_REVISION")):
        raise ValueError("frozen revision probe mismatch")


def _parse_time(value: object, label: str) -> datetime:
    if type(value) is not str:
        raise ValueError(f"frozen {label} timestamp missing")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"frozen {label} timestamp invalid") from None
    if moment.tzinfo is None:
        raise ValueError(f"frozen {label} timestamp must be aware")
    return moment.astimezone(UTC)


def _frozen_replay_digest(archive: Mapping[str, object]) -> str:
    """Bind every frozen archive field except the replay envelope itself."""
    return _hex(_canon({k: v for k, v in archive.items() if k != "replay"}))


def _evidence_document(
    candidate: Mapping[str, object],
    *,
    attempt_id: str,
    started_at: str,
    finished_at: str,
    replay_config: Mapping[str, object],
    replay_config_digest: str,
    bars_digest: str,
    ledger_digest: str,
    summary: Mapping[str, object],
) -> dict[str, object]:
    """T15 OOS evidence document recomputed from frozen archive fields."""
    return {
        "candidate_id": candidate["candidate_id"],
        "protocol_id": candidate["protocol_id"],
        "strategy_id": candidate["strategy_id"],
        "artifact_version": candidate["artifact_version"],
        "hypothesis_ref": candidate["hypothesis_ref"],
        "search_scope_digest": candidate["search_scope_digest"],
        "artifact_digest": candidate["artifact_digest"],
        "parameters_digest": candidate["parameters_digest"],
        "costs_ref": candidate["costs_ref"],
        "costs_digest": candidate["costs_digest"],
        "train_data_digest": candidate["train_data_digest"],
        "benchmark_ref": candidate["benchmark_ref"],
        "engine_ref": candidate["engine_ref"],
        "compiler_version": candidate["compiler_version"],
        "tests_digest": candidate["tests_digest"],
        "sealed_at": candidate["sealed_at"],
        "attempt_id": attempt_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "replay_config": dict(replay_config),
        "replay_config_digest": replay_config_digest,
        "bars_digest": bars_digest,
        "ledger_digest": ledger_digest,
        "summary": dict(summary),
    }


def replay_frozen_round(
    archive: Mapping[str, object], *, parent: Mapping[str, object] | None = None
) -> dict[str, object]:
    """Recompute a frozen LAB round without calling any role or live service.

    With a parent, also verify its contents, lineage and unconsumed window.
    A single later round attests only to internal references. Old archives
    cannot prove the original snapshot bytes or any missing feedback.
    """
    try:
        return _replay_frozen_round(archive, parent)
    except (KeyError, IndexError, AttributeError, TypeError, DecimalException, OverflowError) as exc:
        raise ValueError("invalid frozen evidence structure") from exc


def _check_strategy_failure(archive, hypothesis, scope, spec):
    """Check the deterministic compilation step shared by A05 and revision probes."""
    reason = archive["reason"]
    code, = archive["failure_codes"]
    if (reason == "STRATEGY_REJECTED") != (code in _STRATEGY_REJECTION_CODES):
        raise ValueError("frozen strategy failure class mismatch")
    try:
        strategy_runtime._compile_checked_spec(hypothesis, scope, spec)
    except StrategyRuntimeRejected as exc:
        if exc.code != code:
            raise ValueError("frozen strategy failure code mismatch") from None
    else:
        # Runtime failures can occur after successful compilation, e.g. on seal.
        if reason == "STRATEGY_REJECTED":
            raise ValueError("frozen strategy passed scope checks")


def _replay_frozen_round(archive, parent):
    if not isinstance(archive, Mapping):
        raise ValueError("frozen round archive must be a mapping")  # noqa: TRY004
    round_no = archive.get("round_no")
    mission_id = archive.get("mission_id")
    ceiling = MAX_WORKER_ROUNDS if archive.get("worker_bound") is True else 2
    if type(mission_id) is not str or type(round_no) is not int or not 1 <= round_no <= ceiling:
        raise ValueError("invalid frozen archive identity")
    previous = archive.get("previous_archive_digest")
    if round_no == 1:
        if previous is not None:
            raise ValueError("round 1 archive cannot carry a parent digest")
    elif type(previous) is not str or len(previous) != 64:
        raise ValueError("subsequent round archive lacks a parent digest")
    digest = _frozen_replay_digest(archive)
    stored = archive.get("replay")
    if not isinstance(stored, Mapping) or stored.get("digest") != digest:
        raise ValueError("frozen replay digest mismatch")
    legacy = "schema" not in archive
    enhanced = archive.get("schema") in discovery.SCHEMAS
    if not enhanced and ("exploration" in archive or any(
        "search" in c["context"] or "explore" in c["context"] for c in archive["role_calls"]
    )):
        raise ValueError("exploration requires a versioned search archive")
    historical = archive.get("schema") not in (ARCHIVE_SCHEMA, *discovery.SCHEMAS, "AutonomousRoundArchive.v3")
    limitations = []
    if archive.get("schema") not in (discovery.SCHEMA, discovery.PREVIOUS_SCHEMA) and any(
        "usage" in call for call in archive["role_calls"]
    ):
        raise ValueError("transport evidence requires a versioned usage archive")
    if discovery.legacy_usage_unknown(archive):
        limitations.append("LEGACY_USAGE_UNKNOWN")
    if archive.get("schema") != ARCHIVE_SCHEMA and not enhanced:
        limitations.append("EXECUTION_OWNERSHIP_NOT_ATTESTED")
    if historical:
        limitations.append("HISTORICAL_SCHEMA")
        if "snapshot_manifests" not in archive:
            limitations.append("SNAPSHOT_CONTENT_NOT_ATTESTED")
        if "feedback" not in archive:
            limitations.append("FEEDBACK_NOT_ATTESTED")
    if parent is not None:
        if round_no <= 1 or parent.get("round_no") != round_no - 1:
            raise ValueError("invalid frozen parent round")
        replay_frozen_round(parent)
    elif round_no > 1:
        limitations.append("PARENT_NOT_SUPPLIED")
    if not legacy:
        if archive.get("schema") not in (ARCHIVE_SCHEMA, *discovery.SCHEMAS, "AutonomousRoundArchive.v3", "AutonomousRoundArchive.v2"):
            raise ValueError(f"unsupported frozen archive schema: {archive.get('schema')!r}")
        if "feedback" not in archive:
            raise ValueError("frozen archive missing feedback")
    check_window(archive, parent)
    validated = check_envelope(archive, _NODES, historical=historical)
    if legacy_a04_failure(archive):
        limitations.append("LEGACY_A04_FAILURE_NOT_REPAIRABLE")
    check_parent(archive, parent)
    verified = [dict(call) for call in archive["role_calls"]]
    for key, role in (
        ("opportunity", "A01"), ("decision", "A00"),
        ("hypothesis", "A02"), ("disposition", "A09"),
    ):
        stored = archive.get(key)
        if stored is None:
            if role in validated:
                # A settled model reply can still be rejected by the host. Never
                # promote the rejected proposal into a frozen hypothesis.
                if role == "A02" and archive["nodes"][3].get("failed_write"):
                    proposal = validated[role]
                    if (proposal["direction"] == "SHORT"
                            or set(proposal["permitted_features"]) - set(AUTHORIZED_FEATURES)):
                        raise ValueError("invalid proposal cannot reach registration")
                    limitations.append("UNREGISTERED_PROPOSAL_ONLY")
                    continue
                if not (
                    role == "A02" and archive["evaluation"] is None
                    and archive["terminal_status"] == "FAILED"
                    and archive["reason"] == "ROLE_REJECTED"
                    and archive["failure_codes"] == ["HYPOTHESIS_NOT_ALLOWED"]
                    and archive["nodes"][3]["state"] == "FAILED"
                    and archive["protocol"] is None and archive["hypothesis_key"] is None
                    and (validated[role]["direction"] == "SHORT"
                         or set(validated[role]["permitted_features"]) - set(AUTHORIZED_FEATURES))
                ):
                    raise ValueError(f"frozen {role} call has no archived output")
                limitations.append("HOST_REJECTED_PROPOSAL_ONLY")
        elif role not in validated or validated[role] != stored:
            raise ValueError(f"frozen {role} output mismatch")
    hkey = archive.get("hypothesis_key")
    hypothesis = None
    if hkey is not None:
        if type(hkey) is not str:
            raise ValueError("invalid frozen hypothesis key")
        try:
            hypothesis = hypothesis_from_raw(
                archive.get("hypothesis"), allowed_refs=AUTHORIZED_FEATURES
            )
        except HypothesisContractRejected as exc:
            raise ValueError(f"frozen hypothesis rejected: {exc.code}") from None
        if hypothesis_key(hypothesis) != hkey:
            raise ValueError("frozen hypothesis key mismatch")
    evaluation = archive.get("evaluation")
    if evaluation is None and archive.get("feedback") is not None:
        raise ValueError("frozen archive without an evaluation cannot carry feedback")
    protocol = archive.get("protocol")
    scope = search_scope()
    if protocol is not None:
        if _canon(archive["search_scope"]) != _canon(_scope_document(scope)):
            raise ValueError("frozen search scope mismatch")
        if protocol.get("frozen_at") != archive["window"]["cutoff"]:
            raise ValueError("frozen protocol cutoff mismatch")
        if protocol.get("parameters_ref") != scope.digest:
            raise ValueError("frozen protocol search scope mismatch")
        if protocol.get("hypothesis_ref") != hkey:
            raise ValueError("frozen protocol hypothesis mismatch")
        expected_protocol_id = (
            "SYNTH-V33-"
            + sha256(f"{mission_id}:{round_no}:{hkey}".encode()).hexdigest()[:32].upper()
        )
        if protocol.get("protocol_id") != expected_protocol_id:
            raise ValueError("frozen protocol id mismatch")
        if protocol.get("evaluation_ref") != _hex(f"v33-oos:{mission_id}:{round_no}:{hkey}"):
            raise ValueError("frozen protocol evaluation ref mismatch")
        if protocol.get("strategy_ref") != _hex(f"v33-strategy:{expected_protocol_id}"):
            raise ValueError("frozen protocol strategy ref mismatch")
    if archive["reason"] in ("STRATEGY_REJECTED", "STRATEGY_RUNTIME_ERROR") and "A04" in validated:
        if hypothesis is None or protocol is None:
            raise ValueError("frozen strategy failure lacks protocol")
        _check_strategy_failure(archive, hypothesis, scope, validated["A04"])
    _verify_lineage_owner(archive, parent)
    if archive["reason"] == "NO_NEW_EVIDENCE":
        prior = (parent or {}).get("lineage_binding")
        if not prior or prior["execution_id"] != archive["lineage_binding"]["parent_execution_id"]:
            limitations.append("DUPLICATE_SOURCE_NOT_SUPPLIED")
    check_lineage(archive, parent, historical=historical)
    if enhanced:
        discovery.verify_exploration(archive, parent, scope)
    recomputed: dict[str, object] | None = None
    if isinstance(evaluation, Mapping):
        strategy = archive.get("strategy")
        candidate = archive.get("candidate")
        costs = archive.get("costs")
        scope_doc = archive.get("search_scope")
        if not all(
            isinstance(item, Mapping)
            for item in (protocol, strategy, candidate, costs, scope_doc)
        ):
            raise ValueError("frozen evaluation lacks frozen bindings")
        if hypothesis is None or hkey is None:
            raise ValueError("frozen evaluation lacks a hypothesis")
        spec = strategy.get("spec")
        if "A04" not in validated or validated["A04"] != spec:
            raise ValueError("frozen strategy spec disagrees with the A04 response")
        try:
            compiled = strategy_runtime._compile_checked_spec(hypothesis, scope, spec)
        except (StrategyRuntimeRejected, InvalidStrategySpec) as exc:
            raise ValueError(f"frozen strategy spec rejected: {exc.code}") from None
        if compiled.spec != spec:
            raise ValueError("frozen strategy spec is not canonical")
        spec_digest = strategy_digest(compiled.spec)
        if spec_digest != strategy.get("spec_digest") or strategy.get("spec_json") != canonical_json(compiled.spec):
            raise ValueError("frozen strategy spec digest mismatch")
        created_at = _parse_time(strategy.get("created_at"), "strategy created_at")
        try:
            artifact = StrategyArtifactV2(
                strategy_id=str(strategy["strategy_id"]),
                version=int(strategy["version"]),
                spec_json=strategy["spec_json"],
                spec_digest=spec_digest,
                compiler_version=str(strategy["compiler"]),
                tests_digest=str(strategy["tests_digest"]),
                model_call_ref=str(strategy["model_call_ref"]),
                message=str(strategy["message"]),
                parent_version=strategy.get("parent_version"),
                created_at=created_at,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("frozen strategy artifact invalid") from exc
        self_test_digest = _hex(_canon(list(self_test_vectors(compiled))))
        if self_test_digest != artifact.tests_digest:
            raise ValueError("frozen artifact self-test digest mismatch")
        if artifact.artifact_digest != strategy.get("artifact_digest"):
            raise ValueError("frozen artifact digest mismatch")
        if artifact.artifact_digest != candidate.get("artifact_digest"):
            raise ValueError("frozen candidate artifact digest mismatch")
        frozen_at = _parse_time(protocol.get("frozen_at"), "protocol frozen_at")
        sealed_at = _parse_time(candidate.get("sealed_at"), "candidate sealed_at")
        started_at = _parse_time(evaluation.get("started_at"), "attempt started_at")
        finished_at = _parse_time(evaluation.get("finished_at"), "attempt finished_at")
        if not (frozen_at <= created_at <= sealed_at <= started_at <= finished_at):
            raise ValueError("frozen binding timestamps are out of order")
        cost_model = CostModel(**dict(costs.get("costs") or {}))
        if cost_model.digest != costs.get("digest"):
            raise ValueError("frozen costs digest mismatch")
        if costs.get("ref") != COSTS_REF or archive.get("costs_ref") != COSTS_REF:
            raise ValueError("frozen costs reference mismatch")
        if candidate.get("costs_ref") != COSTS_REF or candidate.get("costs_digest") != cost_model.digest:
            raise ValueError("frozen candidate costs mismatch")
        if candidate.get("candidate_id") != archive.get("candidate_id") or candidate.get("candidate_id") != evaluation.get("candidate_id"):
            raise ValueError("frozen candidate id mismatch")
        if candidate.get("protocol_id") != protocol.get("protocol_id"):
            raise ValueError("frozen candidate protocol mismatch")
        if candidate.get("strategy_id") != artifact.strategy_id or candidate.get("artifact_version") != artifact.version:
            raise ValueError("frozen candidate strategy binding mismatch")
        if candidate.get("hypothesis_ref") != hkey:
            raise ValueError("frozen candidate hypothesis mismatch")
        if candidate.get("search_scope_digest") != scope.digest:
            raise ValueError("frozen candidate search scope mismatch")
        if candidate.get("compiler_version") != artifact.compiler_version or candidate.get("tests_digest") != artifact.tests_digest:
            raise ValueError("frozen candidate compiler binding mismatch")
        parameters = archive.get("parameters")
        if _canon(parameters) != _canon(_final_parameters(spec, hypothesis)):
            raise ValueError("frozen strategy parameters mismatch")
        parameters_digest = _hex(_canon(parameters))
        if parameters_digest != archive.get("parameters_digest") or parameters_digest != candidate.get("parameters_digest"):
            raise ValueError("frozen parameters digest mismatch")
        train_data = archive.get("train_data")
        if _hex(_canon(train_data)) != candidate.get("train_data_digest"):
            raise ValueError("frozen train data digest mismatch")
        if candidate.get("benchmark_ref") != BENCHMARK_REF or archive.get("benchmark_ref") != BENCHMARK_REF:
            raise ValueError("frozen benchmark mismatch")
        if candidate.get("engine_ref") != ENGINE_REF or archive.get("engine_ref") != ENGINE_REF:
            raise ValueError("frozen engine mismatch")
        config_data = dict(evaluation.get("replay_config") or {})
        overrides = config_data.get("sellable_overrides")
        if overrides is not None:
            config_data["sellable_overrides"] = tuple(overrides)
        config = ReplayConfig(**config_data)
        if _canon(evaluation.get("replay_config")) != _canon(config.document):
            raise ValueError("frozen replay config document mismatch")
        if config.digest != evaluation.get("replay_config_digest"):
            raise ValueError("frozen replay config digest mismatch")
        bars = evaluation.get("bars")
        oos_dates = evaluation.get("oos_dates")
        if not isinstance(bars, list) or not isinstance(oos_dates, list) or len(bars) != len(oos_dates):
            raise ValueError("frozen OOS bars/dates mismatch")
        if [bar.get("session_date") if isinstance(bar, Mapping) else None for bar in bars] != oos_dates:
            raise ValueError("frozen OOS bars are not bound to their session dates")
        bars_digest = _hex(_canon(bars))
        if bars_digest != evaluation.get("bars_digest"):
            raise ValueError("frozen bars digest mismatch")
        train_bars = check_snapshots(archive, historical=historical)
        if train_bars is not None:
            _verify_revision(archive, train_bars, spec, scope)
        check_execution(archive)
        result = replay_strategy(
            compiled,
            bars,
            config,
            costs=cost_model,
            hypothesis=hypothesis,
            scope=scope,
        )
        if historical and "snapshot_manifests" not in archive:
            result = legacy_replay_result(result)
            limitations.append("LEGACY_LEDGER_PROJECTION")
        if _canon(result.rows) != _canon(evaluation.get("rows")):
            raise ValueError("frozen daily ledger mismatch")
        if (
            result.ledger_digest != evaluation.get("ledger_digest")
            or result.summary != evaluation.get("summary")
        ):
            raise ValueError("frozen replay evaluation mismatch")
        if not legacy or "feedback" in archive:
            expected_feedback = round_feedback(
                result.summary,
                benchmark_ref=str(archive.get("benchmark_ref", BENCHMARK_REF)),
            )
            if (historical and archive["terminal_status"] == "FAILED"
                    and archive.get("feedback") is None):
                limitations.append("FEEDBACK_NOT_ATTESTED")
            elif _canon(archive.get("feedback")) != _canon(expected_feedback):
                raise ValueError("frozen round feedback mismatch")
            if archive["terminal_status"] == "BACKTESTED":
                reason = expected_feedback["reason"]
                if archive["reason"] != reason or archive["failure_codes"] != ([reason] if reason else []):
                    raise ValueError("frozen terminal feedback mismatch")
        expected_doc = _evidence_document(
            candidate,
            attempt_id=str(evaluation.get("attempt_id")),
            started_at=str(evaluation.get("started_at")),
            finished_at=str(evaluation.get("finished_at")),
            replay_config=config.document,
            replay_config_digest=config.digest,
            bars_digest=bars_digest,
            ledger_digest=result.ledger_digest,
            summary=result.summary,
        )
        stored_doc = evaluation.get("evidence_document")
        if not isinstance(stored_doc, Mapping) or _canon(stored_doc) != _canon(expected_doc):
            raise ValueError("frozen evidence document mismatch")
        evidence_digest = _hex(_canon(expected_doc))
        if evidence_digest != evaluation.get("evidence_digest"):
            raise ValueError("frozen evidence digest mismatch")
        recomputed = {
            "summary": result.summary,
            "ledger_digest": result.ledger_digest,
            "evidence_digest": evidence_digest,
            "bars_digest": bars_digest,
            "replay_config_digest": config.digest,
            "attempt_id": evaluation.get("attempt_id"),
            "candidate_id": evaluation.get("candidate_id"),
            "started_at": evaluation.get("started_at"),
            "finished_at": evaluation.get("finished_at"),
            "oos_refs": list(evaluation.get("oos_refs") or ()),
            "oos_dates": list(oos_dates),
        }
        if "A04" not in validated:
            raise ValueError("frozen evaluation lacks the A04 strategy response")
    elif evaluation is not None:
        raise ValueError("frozen evaluation must be a mapping")
    elif needs_revision_probe(archive):
        train_bars = check_snapshots(archive, historical=False)
        _verify_revision(archive, train_bars, validated["A04"], scope)
    return {
        "parent_check": "VERIFIED" if parent is not None else "NOT_RUN",
        "limitations": limitations,
        "digest": digest,
        "role_calls": verified,
        "evaluation": recomputed,
        "terminal_status": archive.get("terminal_status"),
        "reason": archive.get("reason"),
    }


class _NodeAbort(Exception):
    """Controlled end of a round; not an infrastructure fault."""

    def __init__(
        self,
        *,
        status: str,
        reason: str,
        codes: tuple[str, ...],
        ok: bool,
        digest: str | None = None,
        summary: str = "",
        role_output: Mapping[str, object] | None = None,
        top_task: str | None = None,
        failed_write: dict | None = None,
    ) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.codes = codes
        self.ok = ok
        self.digest = digest
        self.summary = summary
        self.role_output = dict(role_output) if role_output is not None else None
        self.top_task = top_task
        self.failed_write = failed_write


@contextmanager
def _lineage_write(stage: str, **references):
    """Distinguish a failed append from a rejected proposal or an unrun task."""
    try:
        yield
    except (LineageRejected, sqlite3.Error) as exc:
        if isinstance(exc, LineageConflict) and exc.code in (
            "NO_NEW_EVIDENCE", "LEGACY_EVIDENCE_UNKNOWN",
        ):
            raise
        code = exc.code if isinstance(exc, LineageRejected) else "LINEAGE_STORAGE_ERROR"
        receipt = {"stage": stage, "code": code, **references}
        summary = f"UNKNOWN_FAULT:{code}"
        raise _NodeAbort(
            status="FAILED", reason="UNKNOWN_FAULT", codes=(code,), ok=False,
            summary=summary, digest=failure_result(f"{summary}:{_hex(_canon(receipt))}").digest,
            failed_write=receipt,
        ) from exc


class AutonomousMission:
    """Bounded V2 runner invoked through MissionService only."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        control: SafetyControl,
        store: FrozenOHLCVStore,
        *,
        fence: int,
        mission_id: str,
        root: Path,
        symbols: tuple[str, ...],
        windows: tuple[tuple[tuple[datetime, ...], tuple[datetime, ...]], ...],
        limits: MissionLimits,
        model_source: str,
        call_role: Callable[[RoleRequestV2], V2RoleReply],
        memory_database: Path | None,
        pool_ref: str,
        execution_ref: str,
        evaluation_ref: str,
        explore: bool = False,
        reviewed_memory: Path | None = None,
        worker_bound: bool = False,
    ) -> None:
        if model_source not in ("MOCK", "TEST_TRANSPORT") or not callable(call_role):
            raise ValueError("V2 requires an explicit controlled role adapter")
        self._journal, self._control, self._store = journal, control, store
        self._fence, self._mission_id, self._root = fence, mission_id, root
        self._symbols, self._windows, self._limits = symbols, windows, limits
        self._model_source, self._call_role = model_source, call_role
        self._worker_bound = worker_bound
        self._dispatch_guard: Callable[[], None] | None = (
            self._worker_dispatch if worker_bound else None
        )
        self._memory_database = memory_database
        self._explore = explore
        self._reviewed = reviewed_memory
        self._research_scope = discovery.scope_key(pool_ref, execution_ref, evaluation_ref)
        self._pool_ref, self._execution_ref, self._evaluation_ref = (
            pool_ref, execution_ref, evaluation_ref,
        )
        self._dispatcher = SyntheticAgentDispatcher(journal)
        self._tag = sha256(mission_id.encode()).hexdigest()[:10]
        self._db = Path(journal.engine.url.database or "")
        if self._reviewed is not None and self._reviewed.resolve() in {
            self._db.resolve(), Path(self._memory_database or self._db).resolve(),
            self._store.path.resolve(),
        }:
            raise ValueError("reviewed memory requires its own authority")

    # -- persistence ---------------------------------------------------------
    def _authority(self):
        return self._control.engine.begin()

    def start(self) -> None:
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            conn.exec_driver_sql(_ROUNDS_DDL)
            conn.exec_driver_sql(_ARCHIVES_DDL)
            if conn.execute(
                text("SELECT 1 FROM aqs_v33_rounds WHERE mission=:m"), {"m": self._mission_id}
            ).scalar():
                raise ValueError("autonomous mission already has rounds")

    def _rows(self) -> list[dict[str, object]]:
        with self._journal.engine.connect() as conn:
            if not sqlalchemy_inspect(conn).has_table("aqs_v33_rounds"):
                raise KeyError("autonomous mission not started")
            rows = conn.execute(
                text(
                    "SELECT mission, round_no, status, reason, failure_codes, task_id, "
                    "archive_digest, started_at, finished_at FROM aqs_v33_rounds "
                    "WHERE mission=:m ORDER BY round_no"
                ),
                {"m": self._mission_id},
            ).mappings().all()
        return [dict(row) for row in rows]

    def _archive(self, round_no: int, receipt: str) -> dict[str, object]:
        key = round_archive_key(self._mission_id, round_no)
        with self._journal.engine.connect() as conn:
            row = conn.execute(
                text("SELECT digest, payload FROM aqs_lab_archives WHERE mission=:id"),
                {"id": key},
            ).one_or_none()
        if row is None:
            raise KeyError("round archive not published")
        if sha256(row.payload).hexdigest() != row.digest or row.digest != receipt:
            raise ValueError("round archive evidence mismatch")
        return {"digest": row.digest, "archive": json.loads(row.payload)}

    def _continuation_archive(self, row):
        """A mutable round summary cannot turn an outage into a repair or a loss."""
        number = int(row["round_no"])
        archive = self._archive(number, row["archive_digest"])["archive"]
        if (
            archive["mission_id"] != self._mission_id
            or archive["round_no"] != number
            or archive["terminal_status"] != row["status"]
            or archive["reason"] != row["reason"]
            or _canon(archive["failure_codes"]) != row["failure_codes"]
            or archive["task_id"] != row["task_id"]
        ):
            return None
        if row["status"] == "BACKTESTED" and not archive["evaluation"]:
            return None
        return archive

    def _memory_dependencies(self, archive):
        """A prior decision is not a new authorization to rely on withdrawn facts."""
        if self._reviewed is None:
            return ()
        from poc.memory.local_research_memory import adopted_memories
        from poc.memory.synthetic_store import ReviewedMemory

        keys = adopted_memories(archive)
        try:
            memory = ReviewedMemory(self._reviewed)
            self._check_prior(
                memory, _hex(_canon(archive)), self._windows[archive["round_no"]][0][-1]
            )
            with closing(sqlite3.connect(self._reviewed)) as conn:
                conn.execute("BEGIN")
                for key in keys:
                    memory.require(
                        key, actor="A00", scope=self._research_scope,
                        research_at=datetime.fromisoformat(archive["window"]["cutoff"]),
                        now=datetime.now(UTC), connection=conn,
                    )
                conn.rollback()  # status probes do not record a new adoption
        except (ValueError, sqlite3.Error):
            return None
        return keys

    def status(self):
        from poc.research.lab_mission import MissionState

        rows = self._rows()
        if not rows:
            return MissionState("RUNNING", "", None)
        last = rows[-1]
        status, reason = str(last["status"]), str(last["reason"])
        task_id = last["task_id"]
        if status == "RUNNING":
            return MissionState("BLOCKED", "ROUND_INTERRUPTED", task_id)
        if status == "BACKTESTED" or (status == "FAILED" and reason == "STRATEGY_REJECTED"):
            archive = self._continuation_archive(last)
            if archive is None:
                return MissionState("BLOCKED", "ARCHIVE_EVIDENCE_MISMATCH", task_id)
        if status == "BACKTESTED":
            if reason and reason != "BACKTEST_LOSS":
                return MissionState("FAILED", reason, task_id)
            if int(last["round_no"]) >= self._limits.rounds:
                return MissionState("COMPLETED", "", task_id)
            if self._memory_dependencies(archive) is None:
                return MissionState("BLOCKED", "MEMORY_DEPENDENCY_INVALID", task_id)
            return MissionState("RUNNING", "", task_id)
        if status == "NO_OP":
            return MissionState("WAITING", reason, None)
        if status == "CANCELLED":
            if reason == "A00_PAUSE":
                return MissionState("WAITING", reason, None)
            return MissionState("STOPPED", reason, None)
        if status == "FAILED" and reason == "STRATEGY_REJECTED":
            if legacy_a04_failure(archive):
                return MissionState("FAILED", "ROLE_REJECTED", task_id)
            if not can_repair_strategy(archive):
                return MissionState("FAILED", reason, task_id)
            if int(last["round_no"]) < self._limits.rounds:
                if self._memory_dependencies(archive) is None:
                    return MissionState("BLOCKED", "MEMORY_DEPENDENCY_INVALID", task_id)
                return MissionState("RUNNING", "", task_id)
        return MissionState("FAILED", reason, task_id)

    # -- round orchestration -------------------------------------------------
    def _task_id(self, round_no: int, seq: int, key: str) -> str:
        return f"v33-{self._tag}-r{round_no}-{seq}-{key}"

    def _insert_running(self, round_no: int, now: int) -> None:
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            conn.execute(
                text(
                    "INSERT INTO aqs_v33_rounds(mission,round_no,status,reason,failure_codes,"
                    "started_at) VALUES(:m,:r,'RUNNING','','[]',:t)"
                ),
                {"m": self._mission_id, "r": round_no, "t": _iso(datetime.now(UTC))},
            )

    def tick(self):
        rows = self._rows()
        if rows and rows[-1]["status"] == "RUNNING":
            raise RuntimeError("autonomous round already running")
        if not rows:
            round_no, parent = 1, None
        else:
            last = rows[-1]
            if int(last["round_no"]) >= self._limits.rounds:
                return self.status()
            waiting = self._worker_bound and last["status"] == "NO_OP"
            if not waiting and last["status"] != "BACKTESTED" and not (
                last["status"] == "FAILED" and last["reason"] == "STRATEGY_REJECTED"
            ):
                return self.status()
            archive = self._continuation_archive(last)
            if archive is None:
                return self.status()
            if self._worker_bound:
                previous = None
                for index, row in enumerate(rows, 1):
                    current = self._continuation_archive(row)
                    if not current or not current.get("worker_bound") or row["round_no"] != index:
                        raise ValueError("worker round chain mismatch")
                    replay_frozen_round(current, parent=previous)
                    previous = current
            if waiting:
                if not waiting_for_window(archive):
                    return self.status()
                round_no = int(last["round_no"]) + 1
                parent = {
                    "archive_digest": last["archive_digest"],
                    "reason": last["reason"],
                    "required_actions": (),
                    "require_change_from_parent": False,
                    "parent_strategy": preceding_strategy(archive),
                }
            elif last["status"] == "BACKTESTED":
                summary = archive["evaluation"]["summary"]
                feedback = round_feedback(
                    summary,
                    benchmark_ref=str(archive.get("benchmark_ref", BENCHMARK_REF)),
                )
                reason = str(feedback["reason"])
                policy = next_round_policy(reason)
                if reason != last["reason"] or reason not in ("", "BACKTEST_LOSS"):
                    return self.status()
                round_no = int(last["round_no"]) + 1
                parent = {
                    "archive_digest": last["archive_digest"],
                    "reason": reason,
                    "required_actions": policy["required_actions"] if reason else (),
                    "require_change_from_parent": (
                        policy["require_material_change"] if reason else False
                    ),
                    "require_material_change": (
                        policy["require_material_change"] if reason else False
                    ),
                    "parent_hypothesis": archive.get("hypothesis") if reason else None,
                    "parent_decision": archive.get("decision") if reason else None,
                    "parent_strategy": archive.get("strategy"),
                    "feedback": feedback if reason else None,
                }
            else:
                policy = next_round_policy(str(last["reason"]))
                if not can_repair_strategy(archive):
                    return self.status()
                replay_frozen_round(archive)
                round_no = int(last["round_no"]) + 1
                parent = {
                    "archive_digest": last["archive_digest"],
                    "reason": last["reason"],
                    "required_actions": policy["required_actions"],
                    "require_change_from_parent": policy["require_material_change"],
                    "require_material_change": policy["require_material_change"],
                    "parent_hypothesis": archive.get("hypothesis"),
                    "parent_decision": archive.get("decision"),
                    "parent_strategy": archive.get("strategy"),
                }
        if parent and self._worker_bound and not self._explore:
            parent["probe_runs"] = archive["prior_probe_runs"] + 2 * int(
                needs_revision_probe(archive)
            )
        if parent and self._reviewed is not None:
            inherited = self._memory_dependencies(archive)
            if inherited is None:
                return self.status()
            parent["inherited"] = inherited
        if parent and self._explore:
            previous = archive["exploration"]
            if previous["capability_request"]:
                return self.status()
            parent["spent"] = previous["stats"]["compute_runs"]
        self._run_round(round_no, parent)
        return self.status()

    def _worker_dispatch(self) -> None:
        with self._control.engine.begin() as conn:
            self._control.assert_allowed(conn, self._fence)

    @contextmanager
    def _node_transaction(self):
        if not self._worker_bound:
            yield None
            return
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            yield conn
            self._control.assert_allowed(conn, self._fence)

    def _finish_node(self, dispatch, result):
        task_id = dispatch.task.task_id
        if not self._worker_bound:
            record_task_result(self._journal, task_id, result)
            if result.ok:
                self._dispatcher.succeed(dispatch, result.digest, now=int(time()))
            else:
                self._dispatcher.fail(dispatch, now=int(time()))
            return
        with self._node_transaction() as conn:
            record_task_result(self._journal, task_id, result, connection=conn)
            self._journal.transition(
                task_id,
                Command(
                    Action.SUCCEED if result.ok else Action.FAIL, dispatch.task.revision,
                    int(time()), lease=dispatch.lease, digest=result.digest if result.ok else None,
                ),
                connection=conn,
            )

    def _run_round(
        self, round_no: int, parent: dict[str, object] | None
    ) -> None:
        train, oos = self._windows[round_no - 1]
        if not train or not oos:
            raise ValueError("authorized window missing")
        now = int(time())
        self._insert_running(round_no, now)
        tasks: list[tuple[str, int, str, AgentId, WorkType]] = []
        previous = None
        with self._node_transaction() as conn:
            for seq, (key, owner, work_type) in enumerate(_NODES, 1):
                task_id = self._task_id(round_no, seq, key)
                self._journal.create(
                    task_id, max_attempts=1, lease_duration=600, retry_delay=1, now=now,
                    depends_on=(previous,) if previous else (), connection=conn,
                )
                tasks.append((task_id, seq, key, owner, work_type))
                previous = task_id
        parent_ref = str(parent["archive_digest"]) if parent else None
        prev_id: str | None = None
        prev_digest = parent_ref or _hex(f"v33:{self._mission_id}:r{round_no}:seed")
        nodes: list[dict[str, object]] = []
        calls: list[dict[str, object]] = []
        stage: dict[str, object] = {"adopted": (parent or {}).get("inherited", ())}
        if self._worker_bound and not self._explore:
            stage["prior_probe_runs"] = parent["probe_runs"] if parent else 0
        if self._explore:
            stage["exploration"] = {
                "pool": sorted(self._symbols), "screening": None, "history": {},
                "ranking": [], "prior": None, "comparison": None, "capability_request": None,
                "spent_before": parent["spent"] if parent else 0,
                "training_receipt": None,
            }
        aborted: tuple[str, str, tuple[str, ...], str | None] | None = None
        lineage_db = Path(self._memory_database or self._db)
        for task_id, seq, key, owner, work_type in tasks:
            input_digest = _hex(f"{self._mission_id}:{round_no}:{seq}:{prev_digest}")
            node_record: dict[str, object] = {
                "task_id": task_id, "seq": seq, "key": key, "owner": owner.value,
                "work_type": work_type.value,
            }
            if aborted is not None:
                _status, reason, codes, top_task = aborted
                payload = mission_node_payload(
                    task_id=task_id, mission_id=self._mission_id, round_no=round_no,
                    seq=seq, owner=owner.value, work_type=work_type.value,
                    upstream_task_ids=(prev_id,) if prev_id else (),
                    upstream_artifacts=(
                        ({"task_id": prev_id, "digest": prev_digest},) if prev_id else ()
                    ),
                    lease_fence=self._fence,
                    deadline_at=int(time()) + int(self._limits.wall_seconds),
                    resource_limit=self._resource_limit(),
                    input_digest=input_digest, terminal_reason="UPSTREAM_NOT_EXECUTED",
                )
                result = failure_result(f"UPSTREAM_NOT_EXECUTED:{reason}")
                with self._node_transaction() as conn:
                    save_mission_node(self._journal, task_id, payload=payload, connection=conn)
                    task = self._journal.load(task_id, connection=conn)
                    self._journal.transition(
                        task_id, Command(Action.CANCEL, task.revision, int(time())), connection=conn
                    )
                    record_task_result(self._journal, task_id, result, connection=conn)
                node_record.update(
                    state="CANCELLED", terminal_reason="UPSTREAM_NOT_EXECUTED",
                    result_digest=result.digest, summary=result.summary,
                )
                nodes.append(node_record)
                prev_id, prev_digest = task_id, result.digest
                continue
            payload = mission_node_payload(
                task_id=task_id, mission_id=self._mission_id, round_no=round_no,
                seq=seq, owner=owner.value, work_type=work_type.value,
                upstream_task_ids=(prev_id,) if prev_id else (),
                upstream_artifacts=(
                    ({"task_id": prev_id, "digest": prev_digest},) if prev_id else ()
                ),
                lease_fence=self._fence,
                deadline_at=int(time()) + int(self._limits.wall_seconds),
                resource_limit=self._resource_limit(),
                input_digest=input_digest,
            )
            with self._node_transaction() as conn:
                save_mission_node(self._journal, task_id, payload=payload, connection=conn)
            with self._node_transaction() as conn:
                task = self._journal.load(task_id, connection=conn)
                dispatch = self._dispatcher.claim_mission_node(
                    task_id, revision=task.revision, now=int(time()), connection=conn
                )
            self._check_dispatch()
            node_record["refs"] = None
            try:
                execute = partial(
                    self._execute_node, key, round_no, seq, task_id, train, oos,
                    parent, stage, calls, lineage_db,
                )

                digest, summary, role_output, refs, context = self._memory_guard(
                    task_id, train[-1], () if key == "decision" else stage["adopted"],
                    execute, None if key == "decision" else parent_ref,
                )
                result = TaskExecutionResult(
                    ok=True, digest=digest, summary=summary[:2000],
                    evidence_digest=_hex(f"{digest}:{key}"),
                )
                self._finish_node(dispatch, result)
                node_record.update(
                    state="SUCCEEDED", terminal_reason="", result_digest=digest,
                    summary=summary[:2000], role_output=role_output,
                    refs=list(refs), context=context,
                )
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
                if key == "pool" and not summary.startswith("POOL_AVAILABLE"):
                    aborted = ("NO_OP", "NO_OPPORTUNITY", ("NO_OPPORTUNITY",), None)
                elif key == "decision":
                    action = str(stage.get("decision_action", ""))
                    if action in ("NO_OP", "WAIT_NEW_DATA"):
                        aborted = ("NO_OP", f"A00_{action}", (action,), None)
                    elif action == "PAUSE":
                        aborted = ("CANCELLED", "A00_PAUSE", ("A00_PAUSE",), None)
                    elif action == "STOP":
                        aborted = ("CANCELLED", "A00_STOP", ("A00_STOP",), None)
                elif key == "archive" and str(stage.get("disposition_value", "")) == "REJECT":
                    aborted = ("FAILED", "A09_REJECTED", ("A09_REJECTED",), task_id)
                elif key == "risk" and stage.get("risk_status") == "REJECT":
                    aborted = (
                        "FAILED", "RISK_REJECTED",
                        tuple(stage.get("risk_reasons") or ("RISK_REJECTED",)), task_id,
                    )
            except _NodeAbort as exc:
                digest = exc.digest or failure_result(
                    f"{exc.reason}:{exc.codes[0] if exc.codes else 'REJECTED'}"
                ).digest
                summary = exc.summary or exc.reason
                if exc.ok:
                    result = TaskExecutionResult(
                        ok=True, digest=digest, summary=summary[:2000],
                        evidence_digest=_hex(f"{digest}:{key}"),
                    )
                    self._finish_node(dispatch, result)
                    node_state = "SUCCEEDED"
                else:
                    result = TaskExecutionResult(
                        ok=False, digest=digest, summary=summary[:2000],
                        evidence_digest=_hex(f"{digest}:{key}"),
                    )
                    self._finish_node(dispatch, result)
                    node_state = "FAILED"
                top_task = exc.top_task if exc.top_task is not None else (
                    task_id if node_state == "FAILED" else None
                )
                node_record.update(
                    state=node_state, terminal_reason=exc.reason, result_digest=digest,
                    summary=summary[:2000], role_output=exc.role_output,
                    refs=list(getattr(exc, "refs", ()) or ()),
                    context=getattr(exc, "context", None),
                )
                if exc.failed_write is not None:
                    node_record["failed_write"] = exc.failed_write
                aborted = (exc.status, exc.reason, exc.codes, top_task)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
            except RoleBudgetExhausted as exc:
                digest = failure_result("BUDGET_EXHAUSTED").digest
                self._finish_node(
                    dispatch,
                    TaskExecutionResult(
                        ok=False, digest=digest, summary=f"BUDGET_EXHAUSTED:{exc}",
                        evidence_digest=_hex(f"{digest}:{key}"),
                    ),
                )
                node_record.update(
                    state="FAILED", terminal_reason="BUDGET_EXHAUSTED",
                    result_digest=digest, summary=f"BUDGET_EXHAUSTED:{exc}",
                )
                aborted = ("FAILED", "BUDGET_EXHAUSTED", ("BUDGET_EXHAUSTED",), task_id)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
            except ResearchRoleV2Rejected as exc:
                reason = rejected_call_reason(calls[-1]) if key == "strategy" else "ROLE_REJECTED"
                digest = failure_result(f"{reason}:{exc.code}").digest
                summary = f"{reason}:{exc.code}"
                self._finish_node(
                    dispatch,
                    TaskExecutionResult(
                        ok=False, digest=digest, summary=summary,
                        evidence_digest=_hex(f"{digest}:{key}"),
                    ),
                )
                node_record.update(
                    state="FAILED", terminal_reason=reason, result_digest=digest,
                    summary=summary,
                )
                aborted = ("FAILED", reason, (exc.code,), task_id)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
            except StrategyRuntimeRejected as exc:
                reason = (
                    "STRATEGY_REJECTED"
                    if exc.code in _STRATEGY_REJECTION_CODES
                    else "STRATEGY_RUNTIME_ERROR"
                )
                digest = failure_result(f"{reason}:{exc.code}").digest
                summary = f"{reason}:{exc.code}"
                self._finish_node(
                    dispatch,
                    TaskExecutionResult(
                        ok=False, digest=digest, summary=summary,
                        evidence_digest=_hex(f"{digest}:{key}"),
                    ),
                )
                node_record.update(
                    state="FAILED", terminal_reason=reason, result_digest=digest,
                    summary=summary,
                )
                aborted = ("FAILED", reason, (exc.code,), task_id)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
            except HypothesisContractRejected as exc:
                digest = failure_result(f"UNKNOWN_FAULT:{exc.code}").digest
                summary = f"UNKNOWN_FAULT:{exc.code}"
                self._finish_node(
                    dispatch,
                    TaskExecutionResult(
                        ok=False, digest=digest, summary=summary,
                        evidence_digest=_hex(f"{digest}:{key}"),
                    ),
                )
                node_record.update(
                    state="FAILED", terminal_reason="UNKNOWN_FAULT",
                    result_digest=digest, summary=summary,
                )
                aborted = ("FAILED", "UNKNOWN_FAULT", (exc.code,), task_id)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
            except Exception as exc:  # noqa: BLE001 - unknown faults are terminal
                digest = failure_result(f"UNKNOWN_FAULT:{type(exc).__name__}").digest
                summary = f"UNKNOWN_FAULT:{type(exc).__name__}"
                self._finish_node(
                    dispatch,
                    TaskExecutionResult(
                        ok=False, digest=digest, summary=summary,
                        evidence_digest=_hex(f"{digest}:{key}"),
                    ),
                )
                node_record.update(
                    state="FAILED", terminal_reason="UNKNOWN_FAULT",
                    result_digest=digest, summary=summary,
                )
                aborted = ("FAILED", "UNKNOWN_FAULT", ("UNKNOWN_FAULT",), task_id)
                nodes.append(node_record)
                prev_id, prev_digest = task_id, digest
        if aborted is None:
            feedback = round_feedback(
                stage["outcome"]["summary"], benchmark_ref=BENCHMARK_REF
            )
            reason = str(feedback["reason"])
            terminal_status = "BACKTESTED"
            codes = (reason,) if reason else ()
            top_task = tasks[-1][0]
            stage["round_feedback"] = feedback
        else:
            terminal_status, reason, codes, top_task = aborted
        try:
            archive, archive_digest = self._publish_round(
                round_no=round_no, status=terminal_status, reason=reason, codes=codes,
                top_task=top_task, parent=parent, nodes=nodes, calls=calls, stage=stage,
                train=train, oos=oos, lineage_db=lineage_db,
            )
        except Exception:
            self._mark_publish_failed(round_no, top_task, nodes)
            raise
        if self._reviewed is not None:
            from poc.memory.local_research_memory import record_round_memory
            from poc.memory.synthetic_store import ReviewedMemory

            self._check_dispatch()
            previous = self._archive(round_no - 1, parent["archive_digest"]) if parent else None
            record_round_memory(
                ReviewedMemory(self._reviewed), archive, archive_digest,
                parent=previous["archive"] if previous else None,
            )

    def _mark_publish_failed(
        self, round_no: int, top_task: str | None, nodes: list[dict[str, object]]
    ) -> None:
        task_id = top_task
        if task_id is None and nodes:
            task_id = nodes[-1].get("task_id")
        try:
            with self._control.engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                self._control.assert_allowed(conn, self._fence)
                conn.execute(
                    text(
                        "UPDATE aqs_v33_rounds SET status='FAILED', "
                        "reason='ARCHIVE_PUBLISH_FAILED', failure_codes=:fc, "
                        "task_id=:tid, finished_at=:fin "
                        "WHERE mission=:m AND round_no=:r"
                    ),
                    {
                        "m": self._mission_id, "r": round_no,
                        "fc": _canon(["ARCHIVE_PUBLISH_FAILED"]), "tid": task_id,
                        "fin": _iso(datetime.now(UTC)),
                    },
                )
        except Exception:  # noqa: BLE001, S110 - keep the original publish error
            pass

    def _resource_limit(self) -> dict[str, int]:
        return {
            "model_calls": int(self._limits.model_calls_per_round),
            "tokens": int(self._limits.tokens_per_round),
            "cost_minor": int(self._limits.cost_minor),
            "compute_runs": int(self._limits.max_compute_runs),
        }

    # -- node implementations ------------------------------------------------
    def _check_dispatch(self) -> None:
        if self._dispatch_guard is not None:
            self._dispatch_guard()

    def _model(
        self,
        round_no: int,
        seq: int,
        task_id: str,
        role: AgentId,
        refs: tuple[str, ...],
        context: dict[str, object],
        calls: list[dict[str, object]],
    ) -> V2RoleReply:
        call_id = f"v2-r{round_no}-{seq}-{role.value}"
        request = RoleRequestV2(
            mission_id=self._mission_id, round_no=round_no, task_id=task_id,
            call_id=call_id, role=role, refs=tuple(refs), context=context,
        )
        record: dict[str, object] = {
            "call_id": call_id, "round_no": round_no, "task_id": task_id,
            "role": role.value, "refs": list(refs),
            "context": json.loads(_canon(context)), "request_digest": request.digest,
            "status": "REJECTED", "raw": None, "response_digest": None,
            "prompt_digest": None, "model": None, "model_source": self._model_source,
            "input_tokens": None, "output_tokens": None, "cost_minor": 0,
            "call_ref": None, "decision": None, "error_code": None,
        }
        self._check_dispatch()
        try:
            reply = self._call_role(request)
        except RoleBudgetExhausted as exc:
            record["error_code"] = "BUDGET_EXHAUSTED"
            if self._explore and getattr(exc, "output_cap", None) is not None:
                record["output_cap"] = exc.output_cap
            calls.append(record)
            raise
        except ResearchRoleV2Rejected as exc:
            record["error_code"] = exc.code
            record["raw"] = exc.raw
            if exc.raw_hex is not None:
                record["raw_hex"] = exc.raw_hex
            if exc.rejected_usage is not None:
                record["rejected_usage"] = exc.rejected_usage
            calls.append(record)
            raise
        record.update(
            status="SETTLED", raw=reply.raw, response_digest=reply.response_digest,
            prompt_digest=reply.prompt_digest, model=reply.model,
            model_source=reply.model_source, input_tokens=reply.usage.input_tokens,
            output_tokens=reply.usage.output_tokens, call_ref=reply.artifact_ref,
            decision=reply.decision,
        )
        calls.append(record)
        # Keep settled usage, but never continue under a replacement lease.
        self._check_dispatch()
        return reply

    def _record_lineage(
        self,
        db: Path,
        *,
        execution_id: str,
        hypothesis_id: str,
        decision_id: str,
        opportunity_id: str,
        stage: LineageStage,
        value: object,
    ) -> None:
        stored = _payload(stage, value)
        references = {}
        if stage == LineageStage.RESULT:
            # The register has consumed this attempt even if RESULT cannot be appended.
            references = {k: stored[k] for k in ("attempt_id", "ledger_digest", "evidence_digest")}
        self._check_dispatch()
        with _lineage_write(stage.value, **references):
            record_lineage(
                db,
                execution_id=execution_id,
                hypothesis_id=hypothesis_id,
                decision_id=decision_id,
                opportunity_id=opportunity_id,
                stage=stage,
                payload_digest=_hex(_canon(stored)),
                payload=stored,
            )

    def _execute_node(
        self,
        key: str,
        round_no: int,
        seq: int,
        task_id: str,
        train: tuple[datetime, ...],
        oos: tuple[datetime, ...],
        parent: dict[str, object] | None,
        stage: dict[str, object],
        calls: list[dict[str, object]],
        lineage_db: Path,
    ) -> tuple[str, str, Mapping[str, object] | None, tuple[str, ...], dict[str, object]]:
        if key == "pool":
            return self._node_pool(round_no, task_id, train, oos, stage)
        if key == "opportunity":
            return self._node_opportunity(round_no, seq, task_id, train, stage, calls)
        if key == "decision":
            return self._node_decision(round_no, seq, task_id, train, parent, stage, calls)
        if key == "hypothesis":
            return self._node_hypothesis(
                round_no, seq, task_id, train, parent, stage, calls, lineage_db
            )
        if key == "split":
            return self._node_split(round_no, task_id, train, stage, lineage_db)
        if key == "strategy":
            return self._node_strategy(
                round_no, seq, task_id, parent, stage, calls, lineage_db
            )
        if key == "backtest":
            return self._node_backtest(
                round_no, task_id, oos, stage, lineage_db, parent
            )
        if key == "risk":
            return self._node_risk(task_id, stage)
        if key == "archive":
            return self._node_archive(round_no, seq, task_id, stage, calls)
        raise ValueError(f"unknown V2 node {key}")

    def _window(self, train: tuple[datetime, ...], oos: tuple[datetime, ...]) -> dict[str, str]:
        return {
            "as_of": _iso(train[-1]),
            "train_end": _iso(train[-1]),
            "oos_end": _iso(oos[-1]),
        }

    def _node_pool(self, round_no, task_id, train, oos, stage):
        window = self._window(train, oos)
        ref = f"WINDOW-R{round_no}"
        refs = (ref,)
        context: dict[str, object] = {"window": window}
        try:
            scan = scan_lab_stocks(
                self._root, self._symbols, sessions=train, as_of=train[-1],
                store=self._store, max_sessions=max(3, len(train)),
                stratified=self._explore, top_k=min(3, self._limits.candidate_count),
            )
        except (OSError, ValueError, ArtifactRejected, DecimalException, csv.Error) as exc:
            body = {
                "ref": ref, "status": "REJECT", "quality_flags": [],
                "reason_codes": ["DATA_UNAVAILABLE"], "window": window,
            }
            validate_decision(AgentId.A03, body, refs, context)
            raise _NodeAbort(
                status="FAILED", reason="DATA_UNAVAILABLE",
                codes=("DATA_UNAVAILABLE",), ok=False, summary="DATA_UNAVAILABLE",
                role_output=body, top_task=task_id,
            ) from exc
        if self._explore:
            stage["exploration"].update(
                screening=scan.screening,
                history=discovery.prior_trials(self._memory_database or self._db, self._research_scope, scan),
            )
        if not scan.candidates:
            body = {
                "ref": ref, "status": "REJECT", "quality_flags": [],
                "reason_codes": ["NO_OPPORTUNITY"], "window": window,
            }
            validate_decision(AgentId.A03, body, refs, context)
            raise _NodeAbort(
                status="NO_OP", reason="NO_OPPORTUNITY", codes=("NO_OPPORTUNITY",),
                ok=True, summary="NO_OPPORTUNITY", role_output=body,
                digest=(discovery.pool_digest(self._pool_ref, None, stage["exploration"])
                        if self._explore else None),
            )
        candidates = {f"TOPIC-{item.symbol}": item for item in scan.candidates}
        body = {
            "ref": ref, "status": "AVAILABLE", "quality_flags": [],
            "reason_codes": [], "window": window,
        }
        validate_decision(AgentId.A03, body, refs, context)
        stage.update(
            scan=scan, candidates=candidates, window=window,
            window_context=context, window_ref=ref,
            train_sessions=train, oos_sessions=oos,
        )
        stage["pool_digests"] = {key: item.data_digest for key, item in candidates.items()}
        digest = discovery.pool_digest(
            self._pool_ref, stage["pool_digests"], stage.get("exploration")
        )
        return digest, f"POOL_AVAILABLE:{len(candidates)}", body, refs, context

    def _node_opportunity(self, round_no, seq, task_id, train, stage, calls):
        # Send only the last few approved snapshots; the entire selected
        # training window is frozen into the protocol after A00 chooses.
        candidates = [
            {
                "topic_ref": topic, "symbol": item.symbol,
                "snapshot_refs": list(item.snapshot_refs[-3:]),
                "close_change": str(item.close_change), "volume_change": str(item.volume_change),
            }
            for topic, item in stage["candidates"].items()
        ]
        refs = tuple(ref for item in candidates for ref in item["snapshot_refs"]) + (
            "volume_lots", "close", "open", "high", "low", self._pool_ref,
        )
        context: dict[str, object] = {
            "decision_time": _iso(train[-1]), "market": "STOCK", "period": "1d",
            "pool_ref": self._pool_ref, "candidates": candidates,
        }
        if self._explore:
            context["search"] = discovery.scan_context(stage["scan"].screening)
        reply = self._model(round_no, seq, task_id, AgentId.A01, refs, context, calls)
        body = reply.decision
        nominations = nominated_opportunities(
            body, candidates=candidates, allowed_refs=refs, pool_ref=self._pool_ref,
            decision_time=context["decision_time"],
        )
        stage.update(opportunity=body, nominations=nominations)
        digest = _hex(_canon(body))
        return digest, f"OPPORTUNITIES:{len(nominations)}", body, refs, context

    def _check_prior(self, memory, source, cutoff):
        memory.private_fact(
            "KM" + source[:30].upper(), actor="A09", scope=self._research_scope,
            source=source, research_at=cutoff, now=datetime.now(UTC),
        )

    def _memory_guard(self, task_id, cutoff, memory_ids, action, prior=None):
        if self._reviewed is None or not (memory_ids or prior):
            return action()
        from poc.memory.synthetic_store import ReviewedMemory
        from poc.research.synthetic_invalidation_bridge import ResearchQueue

        memory = ReviewedMemory(self._reviewed)

        def guarded():
            if prior:
                self._check_prior(memory, prior, cutoff)
            return action()

        if not memory_ids:
            with closing(sqlite3.connect(self._reviewed)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                return guarded()
        queue = ResearchQueue(self._reviewed, memory)
        queue.enqueue(
            task_id=task_id, candidate_id="C" + _hex(task_id)[:24], memory_ids=memory_ids,
            scope=self._research_scope, research_at=cutoff, now=datetime.now(UTC),
        )
        queue.claim(task_id, now=datetime.now(UTC))
        return queue.execute(task_id, now=datetime.now(UTC), action=guarded)

    def _node_decision(self, round_no, seq, task_id, train, parent, stage, calls):
        candidates = stage["candidates"]
        nominations = stage["nominations"]
        parent_ref = str(parent["archive_digest"]) if parent else None
        parent_topic = (parent.get("parent_decision") or {}).get("selected_ref") if parent else None
        offers = [
            {
                "topic_ref": topic, "symbol": item.symbol,
                "opportunity_id": nominations[topic].opportunity_id,
                "fact": nominations[topic].observed_facts[0].text,
                "evidence_ref": nominations[topic].observed_facts[0].evidence_refs[0],
                "features": list(nominations[topic].feature_refs),
                "close_change": str(item.close_change), "volume_change": str(item.volume_change),
            }
            for topic, item in candidates.items()
        ]
        refs = (
            *candidates, *(item["opportunity_id"] for item in offers),
            *(item["evidence_ref"] for item in offers),
            *((parent_ref, "METHOD-VOLUME-FILTER") if parent_ref else ()),
        )
        context: dict[str, object] = {
            "opportunities": offers, "parent_topic": parent_topic,
            "decision_time": _iso(train[-1]),
            "resource_limits": {
                "max_cost_ceiling": float(self._limits.cost_minor),
                "max_alternatives": 3,
                "max_memory_refs": 4,
            },
        }
        if self._explore:
            search = stage["exploration"]
            search["ranking"] = discovery.rank_topics(
                nominations, search["screening"],
                {c.symbol: self._bars(c.snapshot_refs, train[-1], train) for c in candidates.values()},
                search["history"],
            )
            context["search"] = discovery.decision_context(search["ranking"])
        if parent and parent_ref:
            context["parent_ref"] = parent_ref
            context["required_actions"] = list(parent["required_actions"] or ())
            context["require_change_from_parent"] = bool(parent["require_change_from_parent"])
            context["parent_reason"] = str(parent["reason"])
            if parent.get("feedback"):
                context["parent_feedback"] = dict(parent["feedback"])
        available = ()
        if self._reviewed is not None:
            from poc.memory.local_research_memory import reviewed_context
            from poc.memory.synthetic_store import ReviewedMemory
            from poc.model_gateway.research_roles_v2 import MAX_CONTEXT_BYTES

            available = reviewed_context(
                ReviewedMemory(self._reviewed), self._research_scope, context,
                train[-1], MAX_CONTEXT_BYTES,
            )
            refs += available
        reply = self._memory_guard(
            task_id, train[-1], tuple(dict.fromkeys((*stage["adopted"], *available))),
            lambda: self._model(round_no, seq, task_id, AgentId.A00, refs, context, calls),
            parent_ref,
        )
        body = reply.decision
        limits = ResourceLimits(
            max_cost_ceiling=float(self._limits.cost_minor),
            max_alternatives=3,
            max_memory_refs=4,
        )
        decision = research_decision_from_raw(body, allowed_refs=refs, resource_limits=limits)
        stage["adopted"] = tuple(dict.fromkeys((
            *stage["adopted"], *(key for key in decision.memory_refs if key in available),
        )))
        stage.update(decision=body, decision_obj=decision, decision_action=decision.action)
        digest = _hex(_canon(body))
        if decision.action in ("NO_OP", "WAIT_NEW_DATA", "PAUSE", "STOP"):
            raise _NodeAbort(
                status="NO_OP" if decision.action in ("NO_OP", "WAIT_NEW_DATA") else "CANCELLED",
                reason=f"A00_{decision.action}",
                codes=(decision.action,), ok=True, digest=digest,
                summary=f"A00_{decision.action}", role_output=body,
            )
        topic = validate_topic_choice(decision, tuple(candidates), parent_topic=parent_topic)
        stage.update(candidate=candidates[topic], opportunity_obj=nominations[topic])
        if self._explore:
            search["prior"] = search["history"].get(candidates[topic].symbol)
        return digest, f"DECISION:{decision.action}:{decision.selected_ref}", body, refs, context

    def _node_hypothesis(
        self, round_no, seq, task_id, train, parent, stage, calls, lineage_db
    ):
        opportunity = stage["opportunity_obj"]
        decision = stage["decision_obj"]
        parent_raw = parent.get("parent_hypothesis") if parent else None
        require_change = bool(parent and parent.get("require_material_change"))
        parent_key = None
        parent_hyp = None
        if isinstance(parent_raw, Mapping):
            try:
                parent_hyp = hypothesis_from_raw(
                    dict(parent_raw), allowed_refs=AUTHORIZED_FEATURES
                )
                parent_key = hypothesis_key(parent_hyp)
            except HypothesisContractRejected:
                parent_hyp = None
        refs: tuple[str, ...] = tuple(AUTHORIZED_FEATURES) + (
            opportunity.opportunity_id,
        )
        if parent_key:
            refs = refs + (parent_key,)
        if parent and parent.get("archive_digest"):
            refs = refs + (str(parent["archive_digest"]),)
        context: dict[str, object] = {
            "decision_time": _iso(train[-1]), "market": "STOCK",
            "round_no": round_no,
            "require_material_change": require_change,
            "symbol": stage["candidate"].symbol,
            "action": decision.action, "change_from_parent": decision.change_from_parent,
            "parent_reason": parent.get("reason") if parent else None,
            "observed_fact": opportunity.observed_facts[0].text,
            "evidence_refs": list(opportunity.observed_facts[0].evidence_refs),
        }
        if self._explore:
            context["search"] = discovery.claim_context(
                stage["exploration"]["ranking"], stage["candidate"].symbol
            )
        if isinstance(parent_raw, Mapping):
            context["parent_hypothesis"] = dict(parent_raw)
        reply = self._model(
            round_no, seq, task_id, AgentId.A02, refs, context, calls
        )
        body = reply.decision
        h = hypothesis_from_raw(
            body, allowed_refs=refs, parent=(parent_hyp if require_change else None)
        )
        if set(h.permitted_features) - set(AUTHORIZED_FEATURES) or h.direction == "SHORT":
            raise ResearchRoleV2Rejected(
                "hypothesis asks for features or direction outside the frozen scope",
                "HYPOTHESIS_NOT_ALLOWED",
            )
        key_value = hypothesis_key(h)
        digest = _hex(_canon(body))
        # Snapshot IDs cover the full chronological training window, not just
        # the evidence excerpts shown to A01. They contain no mission ID.
        evidence = stage["candidate"].data_digest
        execution = _execution_id(self._mission_id, round_no)
        self._check_dispatch()
        try:
            with _lineage_write("HYPOTHESIS"):
                binding = begin_lineage(
                    lineage_db, execution_id=execution, hypothesis_id=key_value,
                    evidence_digest=evidence, require_new=True,
                    topic_payload={
                        "decision_id": decision.decision_id, "selected_ref": decision.selected_ref,
                        "opportunity_id": opportunity.opportunity_id, "decision": stage["decision"],
                    },
                    hypothesis_payload={
                        "hypothesis_id": key_value, "hypothesis_key": key_value,
                        "hypothesis": dict(body),
                    },
                )
        except LineageConflict as exc:
            if exc.code not in ("NO_NEW_EVIDENCE", "LEGACY_EVIDENCE_UNKNOWN"):
                raise
            # A02 proposed a valid hypothesis. The host did not register a trial.
            stage.update(
                hypothesis_raw=dict(body), hypothesis=h, hypothesis_key=key_value,
                lineage_binding={
                    "execution_id": execution, "evidence_digest": evidence,
                    "parent_execution_id": exc.prior_execution_id, "change_reason": exc.code,
                },
            )
            raise _NodeAbort(
                status="NO_OP", reason=exc.code, codes=(exc.code,), ok=True,
                digest=digest, role_output=body,
                summary=lineage_stop_summary(key_value, stage["lineage_binding"]),
            ) from exc
        stage.update(
            hypothesis_raw=dict(body), hypothesis=h, hypothesis_key=key_value,
            lineage_binding=binding, registered_execution=execution,
        )
        return digest, f"HYPOTHESIS:{key_value[:12]}", body, refs, context

    def _node_split(self, round_no, task_id, train, stage, lineage_db):
        key_value = str(stage["hypothesis_key"])
        hkey = key_value
        candidate: StockOpportunity = stage["candidate"]  # type: ignore[assignment]
        scope = search_scope()
        protocol_id = (
            "SYNTH-V33-"
            + sha256(f"{self._mission_id}:{round_no}:{hkey}".encode()).hexdigest()[:32].upper()
        )
        protocol = FrozenProtocol(
            protocol_id=protocol_id,
            frozen_at=train[-1],
            hypothesis_ref=hkey,
            evaluation_ref=_hex(f"v33-oos:{self._mission_id}:{round_no}:{hkey}"),
            strategy_ref=_hex(f"v33-strategy:{protocol_id}"),
            parameters_ref=scope.digest,
            snapshot_ids=tuple(candidate.snapshot_refs),
        )
        self._check_dispatch()
        register = SyntheticExperimentRegister(self._db)
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            register.freeze_ohlcv(
                protocol, parameters=scope_parameters(scope), store=self._store,
                connection=conn.connection.driver_connection,
            )
        registry = LocalStrategyRegistry(self._db)
        window = stage["window"]
        ref = protocol_id
        refs = (ref,)
        context: dict[str, object] = {"window": window}
        body = {
            "ref": ref, "status": "AVAILABLE", "quality_flags": [],
            "reason_codes": [], "window": window,
        }
        validate_decision(AgentId.A03, body, refs, context)
        self._record_lineage(
            lineage_db, execution_id=stage["registered_execution"],
            hypothesis_id=hkey, decision_id=stage["decision_obj"].decision_id,
            opportunity_id=stage["opportunity_obj"].opportunity_id,
            stage=LineageStage.PROTOCOL,
            value={
                "protocol_id": protocol.protocol_id,
                "hypothesis_id": hkey,
                "trial_cap": 1,
                "cost_ref": COSTS_REF,
                "frozen_at": _iso(protocol.frozen_at),
                "hypothesis_ref": protocol.hypothesis_ref,
                "evaluation_ref": protocol.evaluation_ref,
                "strategy_ref": protocol.strategy_ref,
                "parameters_ref": protocol.parameters_ref,
                "snapshot_ids": list(protocol.snapshot_ids),
            },
        )
        stage.update(
            protocol=protocol, register=register, registry=registry, search_scope=scope
        )
        digest = _hex(_canon({
            "protocol_id": protocol.protocol_id, "frozen_at": _iso(protocol.frozen_at),
            "hypothesis_ref": protocol.hypothesis_ref,
            "evaluation_ref": protocol.evaluation_ref,
            "strategy_ref": protocol.strategy_ref,
            "parameters_ref": protocol.parameters_ref,
            "snapshot_ids": list(protocol.snapshot_ids),
        }))
        return digest, f"PROTOCOL_FROZEN:{protocol.protocol_id}", body, refs, context

    def _node_strategy(self, round_no, seq, task_id, parent, stage, calls, lineage_db):
        h = stage["hypothesis"]
        hkey = str(stage["hypothesis_key"])
        tag = sha256(self._mission_id.encode()).hexdigest()[:10].upper()
        strategy_id = f"V33-{tag}"
        parent_strategy = parent.get("parent_strategy") if parent else None
        parent_version = None
        parent_artifact_digest = None
        if isinstance(parent_strategy, Mapping) and parent_strategy.get("strategy_id") == strategy_id:
            parent_version = int(parent_strategy["version"])
            parent_artifact_digest = str(parent_strategy["artifact_digest"])
        if parent_version is not None:
            if parent and parent.get("reason") == "BACKTEST_LOSS":
                message = f"Round {round_no} revision after diagnosed backtest loss"
            elif parent and parent.get("reason") == "STRATEGY_REJECTED":
                message = f"Round {round_no} repair of diagnosed strategy rejection"
            else:
                message = f"Round {round_no} fixed-version rerun on unconsumed window"
        else:
            message = f"Fixed-version V2 round {round_no}"
        refs = (hkey,)
        context: dict[str, object] = {
            "market": "STOCK", "period": "1d", "execution_ref": "next-close-v2",
            "repair": bool(round_no > 1),
            "symbol": stage["candidate"].symbol,
            "hypothesis": stage["hypothesis_raw"],
            "action": stage["decision_action"],
            "change_from_parent": stage["decision_obj"].change_from_parent,
            "parent_reason": parent.get("reason") if parent else None,
            "parent_version": parent_version,
        }
        revising = stage["decision_action"] in ("REVISE", "CHANGE_METHOD")
        if self._explore:
            context["explore"] = True
            search = stage["exploration"]
            needed = 3 + (2 if revising and parent_version is not None else 0)
            if search["spent_before"] + needed > self._limits.max_compute_runs:
                raise RoleBudgetExhausted("insufficient training probe allowance")
        if revising and parent_version is not None:
            context.update(
                parent_spec=parent_strategy["spec"],
                parent_hypothesis=parent["parent_hypothesis"],
            )
            needed = round_no + 2
            if self._worker_bound and not self._explore:
                # Reserve the originally planned OOS runs as well as every comparison pair.
                needed = self._limits.rounds + stage["prior_probe_runs"] + 2
            if self._limits.max_compute_runs < needed:
                raise RoleBudgetExhausted("insufficient training probe allowance")
        try:
            reply = self._model(
                round_no, seq, task_id, AgentId.A04, refs, context, calls
            )
        except ResearchRoleV2Rejected as exc:
            if self._explore and exc.code == "UNKNOWN_OPERATOR":
                search["capability_request"] = discovery.capability(
                    calls[-1], stage["hypothesis_raw"], _iso(stage["train_sessions"][-1])
                )
            raise
        spec = reply.decision
        compiled = compile_strategy_spec(spec)
        digest = strategy_digest(spec)
        if revising and parent_version is not None:
            sessions = stage["train_sessions"]
            bars = self._bars(stage["candidate"].snapshot_refs, sessions[-1], sessions)
            probe = revision_probe(
                context["parent_spec"], context["parent_hypothesis"],
                spec, context["hypothesis"], bars, stage["search_scope"],
            )
            stage["revision_probe"] = probe
            stage["train_data"] = _training_data(stage)
            stage["parent_artifact_digest"] = parent_artifact_digest
            if not probe["changed"]:
                raise _NodeAbort(
                    status="NO_OP", reason="INEFFECTIVE_REVISION",
                    codes=("INEFFECTIVE_REVISION",), ok=True, digest=digest,
                    summary="INEFFECTIVE_REVISION", role_output=spec,
                )
        if self._explore:
            train = stage["train_sessions"]
            candidate = stage["candidate"]
            bars = self._bars(candidate.snapshot_refs, train[-1], train)
            self._check_dispatch()
            try:
                comparison = discovery.run_comparison(
                    lineage_db, scope_id=self._research_scope, pool=self._symbols, candidate=candidate,
                    execution=stage["registered_execution"], spec=spec, hypothesis=context["hypothesis"],
                    bars=bars, scope=stage["search_scope"], progress=search,
                    guard=self._dispatch_guard,
                )
            except sqlite3.Error as exc:
                receipt = search["training_receipt"]
                code = "TRAINING_STORAGE_ERROR" if receipt else "TRAINING_PREPARE_ERROR"
                detail = {"stage": "TRAINING_RECEIPT" if receipt else "TRAINING_PREPARE", "code": code}
                if receipt:
                    detail["receipt_digest"] = receipt["digest"]
                summary = f"UNKNOWN_FAULT:{code}"
                raise _NodeAbort(
                    status="FAILED", reason="UNKNOWN_FAULT", codes=(code,), ok=False,
                    summary=summary, digest=failure_result(f"{summary}:{_hex(_canon(detail))}").digest,
                    failed_write=detail, top_task=task_id,
                ) from exc
            search["comparison"] = comparison
            reason = "DUPLICATE_LOGIC" if comparison.get("duplicate") else comparison["reason"]
            if reason in discovery.STOP:
                stage["parent_artifact_digest"] = parent_artifact_digest
                raise _NodeAbort(
                    status="NO_OP", reason=reason, codes=(reason,), ok=True, digest=digest,
                    summary=discovery.strategy_summary(reason, comparison), role_output=spec,
                )
        self._record_lineage(
            lineage_db, execution_id=stage["registered_execution"],
            hypothesis_id=hkey, decision_id=stage["decision_obj"].decision_id,
            opportunity_id=stage["opportunity_obj"].opportunity_id,
            stage=LineageStage.STRATEGY_PARAMS,
            value={
                "strategy_id": strategy_id,
                "protocol_id": stage["protocol"].protocol_id,
                "parameter_space": h.parameter_space,
                "hypothesis_ref": hkey,
                "spec": spec,
                "spec_digest": digest,
                "parent_version": parent_version if parent_version is not None else 0,
                "parent_artifact_digest": parent_artifact_digest or "",
            },
        )
        stage.update(
            spec=spec, spec_json=canonical_json(spec), spec_digest=digest,
            compiled=compiled, model_call_ref=reply.artifact_ref,
            strategy_id=strategy_id, parent_version=parent_version,
            parent_artifact_digest=parent_artifact_digest, strategy_message=message,
        )
        summary = discovery.strategy_summary(
            f"STRATEGY_SPEC_V2:{digest[:12]}", stage.get("exploration", {}).get("comparison")
        )
        return digest, summary, reply.decision, refs, context

    def _node_backtest(self, round_no, task_id, oos, stage, lineage_db, parent):
        h = stage["hypothesis"]
        hkey = str(stage["hypothesis_key"])
        symbol = stage["candidate"].symbol  # type: ignore[union-attr]
        protocol: FrozenProtocol = stage["protocol"]  # type: ignore[assignment]
        register: SyntheticExperimentRegister = stage["register"]  # type: ignore[assignment]
        registry: LocalStrategyRegistry = stage["registry"]  # type: ignore[assignment]
        scope = stage["search_scope"]
        spec = stage["spec"]
        model_call_ref = str(stage["model_call_ref"])
        tag = sha256(self._mission_id.encode()).hexdigest()[:10].upper()
        candidate_id = f"CAND-V33-{tag}-{round_no}"
        attempt_id = f"SYNTH-V33-{tag}-{round_no}"
        strategy_id = str(stage["strategy_id"])
        parent_version = stage.get("parent_version")
        message = str(stage.get("strategy_message", "Fixed-version V2 round 1"))
        created_at = datetime.now(UTC)
        self._check_dispatch()
        artifact = compile_strategy_artifact(
            guard=self._dispatch_guard,
            register=register, registry=registry, protocol_id=protocol.protocol_id,
            hypothesis=h, scope=scope, spec=spec, strategy_id=strategy_id,
            model_call_ref=model_call_ref, parent_version=parent_version,
            message=message, created_at=created_at,
        )
        parameters = _final_parameters(spec, h)
        costs = CostModel(0, 0)
        train_data = _training_data(stage)
        sealed_at = datetime.now(UTC)
        self._check_dispatch()
        manifest = seal_candidate(
            guard=self._dispatch_guard,
            register=register, registry=registry, candidate_id=candidate_id,
            protocol_id=protocol.protocol_id, artifact=artifact, hypothesis=h,
            scope=scope, parameters=parameters, costs_ref=COSTS_REF,
            costs=costs, train_data=train_data, benchmark_ref=BENCHMARK_REF,
            engine_ref=ENGINE_REF, sealed_at=sealed_at,
        )
        self._check_dispatch()
        try:
            oos_scan = scan_lab_stocks(
                self._root, (symbol,), sessions=oos, as_of=oos[-1],
                store=self._store, max_sessions=max(3, len(oos)),
            )
            if not oos_scan.candidates:
                raise ValueError("OOS data unavailable")
            oos_candidate, = oos_scan.candidates
            if oos_candidate.symbol != symbol:
                raise ValueError("OOS candidate differs from selected topic")
            oos_refs = oos_candidate.snapshot_refs
            bars = self._bars(oos_refs, oos[-1], oos)
        except (OSError, ValueError, ArtifactRejected, DecimalException, csv.Error) as exc:
            raise _NodeAbort(
                status="FAILED", reason="DATA_UNAVAILABLE",
                codes=("DATA_UNAVAILABLE",), ok=False, summary="DATA_UNAVAILABLE",
                top_task=task_id,
            ) from exc
        replay_config = _mission_config()
        started_at = datetime.now(UTC)
        self._check_dispatch()
        outcome = evaluate_candidate_oos(
            guard=self._dispatch_guard,
            register=register, registry=registry, candidate_id=candidate_id,
            hypothesis=h, scope=scope, artifact=artifact, parameters=parameters,
            costs_ref=COSTS_REF, costs=costs, train_data=train_data,
            benchmark_ref=BENCHMARK_REF, engine_ref=ENGINE_REF, bars=bars,
            replay_config=replay_config, attempt_id=attempt_id,
            started_at=started_at,
        )
        self._check_dispatch()
        evidence_document = json.loads(
            register.evidence(str(outcome["evidence_digest"])).decode("utf-8")
        )
        fills = int(outcome["summary"]["fills"])
        refs = (candidate_id,)
        context: dict[str, object] = {"candidate_id": candidate_id}
        body = {
            "ref": candidate_id, "status": "COMPLETED", "candidate_id": candidate_id,
            "fill_count": fills, "reason_codes": [],
        }
        validate_decision(AgentId.A05, body, refs, context)
        self._record_lineage(
            lineage_db, execution_id=stage["registered_execution"],
            hypothesis_id=hkey, decision_id=stage["decision_obj"].decision_id,
            opportunity_id=stage["opportunity_obj"].opportunity_id,
            stage=LineageStage.RESULT,
            value={
                "candidate_id": candidate_id, "attempt_id": attempt_id,
                "strategy_id": strategy_id, "terminal_reason": "BACKTESTED",
                "ledger_ref": outcome["ledger_digest"],
                "ledger_digest": outcome["ledger_digest"],
                "evidence_digest": outcome["evidence_digest"],
                "summary": outcome["summary"],
                "parent_archive_digest": str(parent["archive_digest"]) if parent else "",
            },
        )
        stage.update(
            artifact=artifact, manifest=manifest, candidate_id=candidate_id,
            attempt_id=attempt_id, strategy_id=strategy_id, costs=costs,
            train_data=train_data, outcome=outcome, oos_refs=oos_refs, bars=bars,
            parameters=parameters, parameters_digest=_hex(_canon(parameters)),
            created_at=created_at, sealed_at=sealed_at,
            attempt_started_at=_parse_time(evidence_document["started_at"], "attempt start"),
            attempt_finished_at=_parse_time(evidence_document["finished_at"], "attempt completion"),
            replay_config=replay_config.document,
            replay_config_digest=replay_config.digest,
            bars_digest=_hex(_canon(bars)),
            evidence_document=evidence_document,
        )
        return (
            str(outcome["evidence_digest"]),
            f"BACKTEST_COMPLETED:{candidate_id}:fills={fills}",
            body, refs, context,
        )

    def _bars(
        self,
        refs: tuple[str, ...],
        decision_time: datetime,
        sessions: tuple[datetime, ...],
    ) -> list[dict[str, object]]:
        bars: list[dict[str, object]] = []
        for index, ref in enumerate(refs):
            frozen = self._store.get(ref, decision_time=decision_time)
            bars.append(snapshot_bar(frozen, index, sessions[index]))
        return bars

    def _node_risk(self, task_id, stage):
        opportunity = stage["opportunity_obj"]
        candidate_id = str(stage["candidate_id"])
        risk = assess_policy_risk(
            opportunity, allow_live_orders=False, allow_real_transport=False, restricted=False
        )
        refs = (candidate_id,)
        context: dict[str, object] = {"risk_status": risk.status.value}
        body = {
            "ref": candidate_id, "status": risk.status.value,
            "reason_codes": list(risk.reason_codes),
        }
        validate_decision(AgentId.A07, body, refs, context)
        stage["risk"] = body
        stage["risk_status"] = risk.status.value
        stage["risk_reasons"] = list(risk.reason_codes)
        digest = _hex(_canon(body))
        if risk.status.value != "PASS":
            raise _NodeAbort(
                status="FAILED", reason="RISK_REJECTED",
                codes=tuple(risk.reason_codes) or ("RISK_REJECTED",), ok=True,
                digest=digest, summary="RISK_REJECTED", role_output=body,
                top_task=task_id,
            )
        return digest, "RISK_PASS", body, refs, context

    def _node_archive(self, round_no, seq, task_id, stage, calls):
        candidate_id = str(stage["candidate_id"])
        refs = (candidate_id,)
        outcome = stage["outcome"]
        context: dict[str, object] = {
            "candidate_id": candidate_id,
            "fills": int(outcome["summary"]["fills"]),
            "ledger_digest": outcome["ledger_digest"],
        }
        reply = self._model(
            round_no, seq, task_id, AgentId.A09, refs, context, calls
        )
        body = reply.decision
        stage["disposition"] = body
        stage["disposition_value"] = body["disposition"]
        digest = _hex(_canon(body))
        if body["disposition"] == "REJECT":
            raise _NodeAbort(
                status="FAILED", reason="A09_REJECTED", codes=("A09_REJECTED",),
                ok=True, digest=digest, summary="ARCHIVE_REJECTED",
                role_output=body, top_task=task_id,
            )
        return digest, "ARCHIVED_KEEP", body, refs, context

    # -- archive publication -------------------------------------------------
    def _publish_round(
        self, *, round_no, status, reason, codes, top_task, parent, nodes, calls,
        stage, train, oos, lineage_db,
    ) -> tuple[dict, str]:
        ledger = {row["call_id"]: row for row in read_role_calls(self._control, self._mission_id)}
        for call in calls:
            row = ledger.get(str(call["call_id"]))
            if self._explore:
                call["usage"] = opportunity_usage.freeze_usage(call, row)
            if row is not None:
                call["cost_minor"] = int(row.get("cost_minor") or 0)
                call["call_ref"] = row.get("call_ref")
                call["request_digest"] = row.get("request_digest", call.get("request_digest"))
                if row.get("status") == "SETTLED" and call.get("status") == "SETTLED":
                    call["status"] = "SETTLED"
        protocol = stage.get("protocol")
        scope = stage.get("search_scope")
        artifact = stage.get("artifact")
        outcome = stage.get("outcome")
        manifest = stage.get("manifest")
        evaluation = None
        if isinstance(outcome, Mapping):
            started_at = _iso_us(stage["attempt_started_at"])
            finished_at = _iso_us(stage["attempt_finished_at"])
            oos_dates = [_iso(day) for day in stage["oos_sessions"]]
            oos_refs = list(stage["oos_refs"])
            evaluation = {
                "summary": outcome["summary"],
                "ledger_digest": outcome["ledger_digest"],
                "evidence_digest": outcome["evidence_digest"],
                "evidence_document": stage["evidence_document"],
                "rows": outcome["rows"],
                "bars": stage["bars"],
                "bars_digest": stage["bars_digest"],
                "replay_config": stage["replay_config"],
                "replay_config_digest": stage["replay_config_digest"],
                "candidate_id": stage["candidate_id"],
                "attempt_id": stage["attempt_id"],
                "started_at": started_at,
                "finished_at": finished_at,
                "oos_refs": oos_refs,
                "oos_dates": oos_dates,
            }
        hkey = stage.get("hypothesis_key")
        execution = stage.get("registered_execution")
        binding = stage.get("lineage_binding")
        chain = load_lineage(lineage_db, hkey, execution_id=execution) if execution else ()
        archive: dict[str, object] = {
            "schema": ARCHIVE_SCHEMA,
            "mission_id": self._mission_id,
            "round_no": round_no,
            "scope": "LAB_OFFLINE",
            "pipeline": PIPELINE,
            "model_source": self._model_source,
            "terminal_status": status,
            "reason": reason,
            "failure_codes": list(codes),
            "feedback": stage.get("round_feedback") or (
                round_feedback(outcome["summary"]) if evaluation is not None else None
            ),
            "selected_opportunity_id": (
                stage["opportunity_obj"].opportunity_id if stage.get("opportunity_obj") else None
            ),
            "parent_artifact_digest": stage.get("parent_artifact_digest"),
            "revision_probe": stage.get("revision_probe"),
            "snapshot_manifests": None if not stage.get("train_data") else {
                part: [
                    self._store.get(ref, decision_time=sessions[-1]).manifest().decode("utf-8")
                    for ref in refs
                ]
                for part, sessions, refs in (
                    ("train", train, stage["train_data"]["snapshot_refs"]),
                    ("oos", oos, stage.get("oos_refs", ())),
                )
            },
            "task_id": top_task,
            "previous_archive_digest": parent["archive_digest"] if parent else None,
            "limits": {
                "rounds": self._limits.rounds,
                "candidate_count": self._limits.candidate_count,
                "strategy_trials_per_round": self._limits.strategy_trials_per_round,
                "max_compute_runs": self._limits.max_compute_runs,
                "model_calls_per_round": self._limits.model_calls_per_round,
                "tokens_per_round": self._limits.tokens_per_round,
                "repair_per_artifact": self._limits.repair_per_artifact,
                "concurrency": self._limits.concurrency,
                "wall_seconds": self._limits.wall_seconds,
                "cost_minor": self._limits.cost_minor,
            },
            "window": {
                "train": [_iso(day) for day in train],
                "oos": [_iso(day) for day in oos],
                "cutoff": _iso(train[-1]),
            },
            "pool_ref": self._pool_ref,
            "execution_ref": self._execution_ref,
            "evaluation_scope_ref": self._evaluation_ref,
            "pool_digests": stage.get("pool_digests"),
            "opportunity": stage.get("opportunity"),
            "decision": stage.get("decision"),
            "hypothesis": stage.get("hypothesis_raw"),
            "hypothesis_key": hkey,
            "protocol": None if protocol is None else {
                "protocol_id": protocol.protocol_id,
                "frozen_at": _iso(protocol.frozen_at),
                "hypothesis_ref": protocol.hypothesis_ref,
                "evaluation_ref": protocol.evaluation_ref,
                "strategy_ref": protocol.strategy_ref,
                "parameters_ref": protocol.parameters_ref,
                "snapshot_ids": list(protocol.snapshot_ids),
            },
            "search_scope": None if scope is None else _scope_document(scope),
            "strategy": None if artifact is None else {
                "strategy_id": artifact.strategy_id,
                "version": artifact.version,
                "spec": stage.get("spec"),
                "spec_json": artifact.spec_json,
                "spec_digest": artifact.spec_digest,
                "artifact_digest": artifact.artifact_digest,
                "compiler": artifact.compiler_version,
                "tests_digest": artifact.tests_digest,
                "model_call_ref": artifact.model_call_ref,
                "message": artifact.message,
                "parent_version": artifact.parent_version,
                "created_at": _iso_us(artifact.created_at),
            },
            "candidate_id": stage.get("candidate_id"),
            "candidate": None if manifest is None else {
                "candidate_id": manifest.candidate_id,
                "protocol_id": manifest.protocol_id,
                "strategy_id": manifest.strategy_id,
                "artifact_version": manifest.artifact_version,
                "hypothesis_ref": manifest.hypothesis_ref,
                "search_scope_digest": manifest.search_scope_digest,
                "artifact_digest": manifest.artifact_digest,
                "parameters_digest": manifest.parameters_digest,
                "costs_ref": manifest.costs_ref,
                "costs_digest": manifest.costs_digest,
                "train_data_digest": manifest.train_data_digest,
                "benchmark_ref": manifest.benchmark_ref,
                "engine_ref": manifest.engine_ref,
                "compiler_version": manifest.compiler_version,
                "tests_digest": manifest.tests_digest,
                "sealed_at": _iso_us(manifest.sealed_at),
            },
            "parameters": stage.get("parameters"),
            "parameters_digest": stage.get("parameters_digest"),
            "costs_ref": COSTS_REF,
            "costs": None if stage.get("costs") is None else {
                "ref": COSTS_REF,
                "costs": {
                    "buy_fee_ticks_per_unit": stage["costs"].buy_fee_ticks_per_unit,
                    "sell_fee_ticks_per_unit": stage["costs"].sell_fee_ticks_per_unit,
                },
                "digest": stage["costs"].digest,
            },
            "train_data": stage.get("train_data"),
            "benchmark_ref": BENCHMARK_REF,
            "engine_ref": ENGINE_REF,
            "evaluation": evaluation,
            "risk": stage.get("risk"),
            "disposition": stage.get("disposition"),
            "role_calls": calls,
            "nodes": nodes,
            "lineage_binding": binding,
            "lineage": [
                {"stage": str(record.stage), "payload_digest": record.payload_digest,
                 "execution_id": execution, "binding_digest": _hex(_canon([hkey, binding]))}
                for record in chain
            ],
            "gates": {"G6": "NOT_RUN", "G7": "NOT_RUN"},
            "admitted_count": 0,
            "audit": {
                "independent_audit": "NOT_RUN",
                "blind_test": "NOT_RUN",
                "replay": "NOT_RUN",
                "research_grade": "INELIGIBLE",
            },
        }
        if self._worker_bound:
            archive["worker_bound"] = True
            if not self._explore:
                archive["prior_probe_runs"] = stage["prior_probe_runs"]
            if parent and waiting_for_window(archive):
                archive["carried_strategy"] = parent.get("parent_strategy")
        if self._explore:
            search = stage["exploration"]
            archive.update(schema=discovery.SCHEMA, exploration=search)
            search["stats"] = discovery.stats(archive, search)
        archive = json.loads(_canon(archive))
        digest = _frozen_replay_digest(archive)
        archive["replay"] = {"digest": digest}
        payload = _canon(archive).encode("utf-8")
        archive_digest = sha256(payload).hexdigest()
        key = round_archive_key(self._mission_id, round_no)
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            conn.exec_driver_sql(_ARCHIVES_DDL)
            conn.execute(
                text("INSERT INTO aqs_lab_archives VALUES(:id,:digest,:payload)"),
                {"id": key, "digest": archive_digest, "payload": payload},
            )
            conn.execute(
                text(
                    "UPDATE aqs_v33_rounds SET status=:st, reason=:rs, failure_codes=:fc, "
                    "task_id=:tid, archive_digest=:ad, finished_at=:fin "
                    "WHERE mission=:m AND round_no=:r"
                ),
                {
                    "m": self._mission_id, "r": round_no, "st": status, "rs": reason,
                    "fc": _canon(list(codes)), "tid": top_task, "ad": archive_digest,
                    "fin": _iso(datetime.now(UTC)),
                },
            )
        return archive, archive_digest
