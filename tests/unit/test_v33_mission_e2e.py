"""End-to-end checks for the T17 autonomous V2 mission chain.

Fixtures are synthetic; nothing about trades, reports or the second round is
pre-filled here. Every artifact is produced by the host chain from the same
frozen responses, and the replay checks re-read only those frozen responses.
"""

from __future__ import annotations

import itertools
import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.model_gateway.research_roles import FixtureRoleTransport, config_binding
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.research import autonomous_mission
from poc.research.autonomous_mission import (
    AUTHORIZED_FEATURES,
    next_round_policy,
    replay_frozen_round,
    scope_parameters,
    search_scope,
)
from poc.research.mission_service import LabHostScope, MissionService, MissionServiceError
from poc.research.mission_spec import parse_mission_spec
from poc.research.strategy_runtime import ENGINE_REF
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request, load_task_result
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from poc.security.model_secret_store import LocalModelSecretStore

_ROOT = Path(__file__).resolve().parents[2]
_TMP = _ROOT / "artifacts" / "v33" / "W02FIX" / "T17" / "_e2e_tmp"
_SECRET = "sk-fixture-t17-aaaa-1111"
_ROLES = ("A00", "A01", "A02", "A04", "A09")
# Round 1 OOS falls (20 -> 10 -> 5) after a rising train window, so the real
# next-close backtest buys and then closes at a loss.
_LOSS_PRICES = (10, 11, 12, 13, 20, 10, 5, 14, 18, 19, 20, 21, 22, 20, 18, 16) + tuple(
    range(10, 34)
)


def _raw(body: dict) -> str:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _scope() -> LabHostScope:
    calendar = tuple(datetime(2025, 1, 1, 15, tzinfo=SHANGHAI) + timedelta(days=i) for i in range(40))
    return LabHostScope(
        "fixture-stock-v33",
        "fixture-calendar-v33",
        "rolling-split-v2",
        "next-close-fixture-v2",
        "provisional-v33",
        ("000001",),
        calendar,
    )


def _spec(*, rounds=1, calls=12, tokens=9000, cost_minor=0, mode="MOCK", mission_id="v33-t17"):
    raw = {
        "schema": "MissionSpec.v33",
        "mission_id": mission_id,
        "mode": "AUTONOMOUS",
        "market": "STOCK",
        "periods": ["1d"],
        "model_source": mode,
        "data_kind": "SYNTHETIC",
        "pool_ref": "fixture-stock-v33",
        "calendar_ref": "fixture-calendar-v33",
        "clock_policy_ref": "rolling-split-v2",
        "execution_ref": "next-close-fixture-v2",
        "evaluation_ref": "provisional-v33",
        "memory_mode": "VALIDATED_PLUS_OWN_PREVIOUS",
        "limits": {
            "rounds": rounds,
            "candidate_count": 1,
            "strategy_trials_per_round": 1,
            "max_compute_runs": 120,
            "model_calls_per_round": calls,
            "tokens_per_round": tokens,
            "repair_per_artifact": 1,
            "concurrency": 1,
            "wall_seconds": 1800,
            "cost_minor": cost_minor,
        },
        "allow_real_transport": False,
        "allow_blind": False,
        "allow_live_orders": False,
    }
    return parse_mission_spec(json.dumps(raw))


def _snapshot_ref(refs) -> str:
    return next(ref for ref in refs if len(ref) == 64 and all(c in "0123456789abcdef" for c in ref))


def _decision_context(context: dict) -> dict:
    required = list(context.get("required_actions") or [])
    parent = context.get("parent_ref")
    action = "CHANGE_METHOD" if required else "NEW_TOPIC"
    selected = "METHOD-VOLUME-FILTER" if required else "TOPIC-000001"
    alternatives = ["METHOD-VOLUME-FILTER", "TOPIC-000001"] if required else ["TOPIC-000001"]
    rejected = (
        {"TOPIC-000001": {"code": "LOWER_NOVELTY", "detail": "Keep the diagnosed path"}}
        if required
        else {}
    )
    return {
        "decision_id": "DEC-V33-R2" if parent else "DEC-V33-R1",
        "action": action,
        "selected_ref": selected,
        "alternatives": alternatives,
        "rejected_reasons": rejected,
        "memory_refs": [parent] if parent else [],
        "expected_information": 0.5,
        "cost_ceiling": 0.0,
        "change_from_parent": (
            "Rebuild with the single diagnosed method change" if required else None
        ),
    }


def _role_body(variant: str, role: str, refs, context: dict) -> dict:
    """Deterministic fixture answers derived only from the request they receive."""
    if role == "A01":
        ref = _snapshot_ref(refs)
        return {
            "opportunity_id": "OPP-000001",
            "market": "STOCK",
            "pool_ref": context["pool_ref"],
            "candidate_refs": [ref],
            "as_of": context["decision_time"],
            "period": "1d",
            "feature_refs": ["volume_lots"],
            "observed_facts": [
                {"text": "Volume and close trend", "evidence_refs": [ref]},
            ],
            "regime": "SYNTH",
            "quality_flags": [],
        }
    if role == "A00":
        if variant == "no_op" and not context.get("required_actions"):
            parent = context.get("parent_ref")
            return {
                "decision_id": "DEC-V33-R1",
                "action": "NO_OP",
                "selected_ref": None,
                "alternatives": [item["topic_ref"] for item in context["opportunities"]],
                "rejected_reasons": {
                    item["topic_ref"]: {"code": "LOWER_NOVELTY", "detail": "Not novel"}
                    for item in context["opportunities"]
                },
                "memory_refs": [parent] if parent else [],
                "expected_information": 0.0,
                "cost_ceiling": 0.0,
                "change_from_parent": None,
            }
        return _decision_context(context)
    if role == "A02":
        holding = 3 if (
            variant == "scope_holding"
            or context.get("require_material_change")
            or context.get("round_no", 1) > 1
        ) else 2
        if variant == "above_scope":
            holding = search_scope().max_holding_sessions + 1
        return {
            "mechanism": "Volume expansion predicts next-close strength.",
            "alternative": "Volume spikes may be noise.",
            "domain": "STOCK",
            "signal_time": "next-close",
            "direction": "SHORT" if variant == "short_hypothesis" else "LONG",
            "holding": holding,
            "benchmark": "V33-BENCH",
            "prediction": "High volume closes higher next bar.",
            "falsifier": "No entries or negative return.",
            "permitted_features": ["close", "volume_lots"],
            "parameter_space": {"min_volume_lots": 50},
            "negative_control": "Shuffled volume series.",
        }
    if role == "A04":
        threshold = {"always": 1, "zero_fill": 1_000_000}.get(variant, 50)
        entry = ["gt", ["field", "volume_lots"], ["int", threshold]]
        if variant == "invalid_strategy_round1" and not context.get("repair"):
            entry = ["nope", ["field", "volume_lots"], ["int", 50]]
        # The original static answer remains a counterexample in test_v33_topic_revision.
        revise = context.get("action") in ("REVISE", "CHANGE_METHOD")
        exit_after = context["hypothesis"]["holding"] if revise else 1
        exit_rule = [
            "or",
            ["ge", ["held_sessions"], ["int", exit_after]],
            ["lt", ["field", "close"], ["int", 1]],
        ]
        if variant in ("hypothesis_holding", "scope_holding"):
            # Never exits on its own; only the frozen holding limit can.
            exit_rule = ["lt", ["field", "close"], ["int", 1]]
        return {
            "schema": "StrategySpec.v2",
            "market": "STOCK",
            "period": "1d",
            "entry": entry,
            "exit": exit_rule,
            "sizing": {"kind": "target_weight_bps", "value": 5000},
            "execution_ref": "next-close-v2",
            "risk_ref": "host-policy-fixture-v2",
        }
    if role == "A09":
        if variant == "archive_reject":
            return {
                "ref": refs[0],
                "disposition": "REJECT",
                "reason": "Candidate overlaps known evidence",
            }
        return {"ref": refs[0], "disposition": "KEEP", "reason": "Frozen candidate archived"}
    raise AssertionError(f"unexpected role {role}")


def _env(
    name: str,
    *,
    variant: str = "normal",
    mode: str = "MOCK",
    rounds: int = 1,
    calls: int = 12,
    tokens: int = 9000,
    cost_minor: int = 0,
    volume: int = 100,
    prices: tuple[int, ...] | None = None,
    monkeypatch=None,
    mission_id: str = "v33-t17",
    evaluation_config: bool = False,
) -> dict:
    work = _TMP / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    engine = create_engine(f"sqlite:///{work / 'tasks.db'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    services = ("executor", "scheduler")
    control = SafetyControl(engine, services=services, local_fixture=True)
    control.initialize()
    from poc.budget.ledger import BudgetLedger
    from poc.model_gateway.call_gate import CallGate, CallPolicy, CallRequest, PriceQuote
    from poc.security.approval import BoundApprovalLedger

    approvals = BoundApprovalLedger(
        engine,
        ServerAuthorizer(lambda _: None),
        verify_execution_start=lambda *_: True,
        verify_execution_result=lambda *_: True,
    )
    approvals.initialize()
    budget = BudgetLedger(engine)
    budget.initialize()
    for service_name in services:
        control.acknowledge_stopped(service_id=service_name, fencing_token=0)
    fence = control.recover(actor="fixture", reason="offline", human_confirmed=True).fencing_token
    control.set_operation_mode("AUTONOMOUS", actor="fixture", reason="fixture", human_confirmed=True)

    calendar = tuple(datetime(2025, 1, 1, 15, tzinfo=SHANGHAI) + timedelta(days=i) for i in range(40))
    root = work / "data"
    root.mkdir()
    series = tuple(range(10, 50)) if prices is None else tuple(prices)
    assert len(series) == len(calendar)
    rows = [f"{d.date()},000001,{p},{p},{p},{p},{volume}\n" for d, p in zip(calendar, series)]
    (root / "000001.csv").write_text(
        "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + "".join(rows), encoding="utf-8"
    )
    store = FrozenOHLCVStore(work / "bars.db")
    seen: list[str] = []

    def mock(request, messages):
        raw = _raw(_role_body(variant, request.role.value, request.refs, dict(request.context)))
        seen.append(raw)
        return Fixture(Outcome.RESPONSE, "v33-review", raw, Usage(8, 8))

    extra: dict = {}
    sent: list[str] = []
    if mode == "TEST_TRANSPORT":
        if monkeypatch is not None:
            forbidden = lambda *args, **kwargs: pytest.fail("actual HTTP or secret read attempted")
            monkeypatch.setattr("urllib.request.build_opener", forbidden)
            monkeypatch.setattr("socket.socket.connect", forbidden)
            monkeypatch.setattr(LocalModelSecretStore, "get", forbidden)
        configs = RoleModelConfigService(work / "config.sqlite3", LocalModelSecretStore(work / "secrets"))
        for role in _ROLES:
            configs.update_role(
                role,
                provider="openai_compatible",
                base_url="https://api.example.com/v1",
                model="model-a",
                temperature=0.3,
                max_tokens=256,
                timeout_seconds=5.0,
                enabled=True,
                api_key=_SECRET,
            )
        now = datetime.now(UTC)
        scopes = {
            "project": "project-v33",
            "task": "task-v33",
            "global_monthly": now.strftime("%Y-%m"),
            "global_daily": now.date().isoformat(),
        }
        for tier, key in scopes.items():
            budget.configure(tier, key, 100)

        def transport_fixture(request, payload):
            data = json.loads(payload)
            user = json.loads(data["messages"][1][1])
            raw = _raw(_role_body(variant, data["role"], tuple(user["refs"]), dict(user["context"])))
            sent.append(raw)
            return raw.encode("utf-8"), 8, 8

        transport = FixtureRoleTransport(transport_fixture)
        permits: dict[int, CallRequest] = {}

        def policy(conn, request):
            return CallPolicy(
                permits[request.attempt].authorization_digest,
                PriceQuote("v1", 0, 0, 0),
                True,
                "l1",
                50,
                1_000_000,
            )

        gate = CallGate(control, approvals, budget, policy=policy, transport=transport)
        gate.initialize()

        def permit(request, attempt, digest):
            config = configs.get_role(request.role.value)
            endpoint, version = config_binding(config)
            authorization = CallRequest(
                request.mission_id,
                str(request.round_no),
                request.task_id,
                request.role.value,
                attempt,
                "fixture",
                endpoint,
                config.model,
                "research-role",
                digest,
                tuple(sorted(scopes.items())),
                version,
                "v1",
                fence,
                "l1",
                now + timedelta(minutes=10),
                None,
                60_000,
                config.max_tokens,
            )
            permits[attempt] = authorization
            return authorization

        extra = {
            "v2_role_configs": configs,
            "v2_call_gate": gate,
            "v2_permit": permit,
        }

    scope_extra: dict = {}
    if evaluation_config:
        config_path = work / "evaluation.json"
        shutil.copyfile(_ROOT / "config" / "evaluation_defaults.json", config_path)
        scope_extra["evaluation_config"] = config_path
    host = replace(
        _scope(),
        calendar=calendar,
        root=root,
        journal=journal,
        control=control,
        store=store,
        memory_database=work / "memory.db",
        v2_mock=mock,
        mock=lambda request, messages: pytest.fail("legacy mock must not be called for V2"),
        **scope_extra,
        **extra,
    )
    authorizer = ServerAuthorizer(
        lambda credential: (
            Principal("fixture", Role.HUMAN_ADMIN, "fixture") if credential == "local-fixture" else None
        )
    )
    service = MissionService((host,), authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
    spec = _spec(rounds=rounds, calls=calls, tokens=tokens, cost_minor=cost_minor, mode=mode, mission_id=mission_id)
    return {
        "work": work,
        "engine": engine,
        "host": host,
        "authorizer": authorizer,
        "service": service,
        "spec": spec,
        "seen": seen,
        "sent": sent,
    }


def test_v33_t17_full_chain_readback_and_frozen_replay():
    env = _env("full", variant="normal")
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    assert result["admitted_count"] == 0
    assert len(result["round_refs"]) == 1
    archive = result["archives"][0]["archive"]
    assert archive["scope"] == "LAB_OFFLINE"
    assert archive["pipeline"] == "AUTONOMOUS_V2"
    assert archive["terminal_status"] == "BACKTESTED"
    assert archive["reason"] == ""
    assert [call["role"] for call in archive["role_calls"]] == ["A01", "A00", "A02", "A04", "A09"]
    assert all(call["status"] == "SETTLED" for call in archive["role_calls"])
    assert [node["owner"] for node in archive["nodes"]] == [
        "A03", "A01", "A00", "A02", "A03", "A04", "A05", "A07", "A09"
    ]
    assert [node["state"] for node in archive["nodes"]] == ["SUCCEEDED"] * 9
    assert archive["evaluation"]["summary"]["fills"] > 0
    assert archive["engine_ref"] == ENGINE_REF
    assert archive["protocol"]["parameters_ref"] == archive["search_scope"]["digest"]
    assert archive["gates"] == {"G6": "NOT_RUN", "G7": "NOT_RUN"}
    assert archive["admitted_count"] == 0
    assert archive["audit"] == {
        "independent_audit": "NOT_RUN",
        "blind_test": "NOT_RUN",
        "replay": "NOT_RUN",
        "research_grade": "INELIGIBLE",
    }
    assert [record["stage"] for record in archive["lineage"]] == [
        "TOPIC_SELECTION", "HYPOTHESIS", "PROTOCOL", "STRATEGY_PARAMS", "RESULT"
    ]
    for node in archive["nodes"]:
        request = load_task_request(env["host"].journal, node["task_id"])
        assert request.kind == "v33_mission_node"
        assert request.payload["owner"] == node["owner"]
        assert request.payload["mission_id"] == "v33-t17"
        assert request.payload["round_no"] == 1
        outcome = load_task_result(env["host"].journal, node["task_id"])
        assert outcome.ok is True
        assert env["host"].journal.load(node["task_id"]).state.value == "succeeded"

    seen_before = list(env["seen"])
    replayed = replay_frozen_round(archive)
    assert replayed["digest"] == archive["replay"]["digest"]
    assert replayed["evaluation"]["summary"] == archive["evaluation"]["summary"]
    assert replayed["evaluation"]["ledger_digest"] == archive["evaluation"]["ledger_digest"]
    assert replayed["terminal_status"] == "BACKTESTED"
    assert env["seen"] == seen_before


def test_v33_t17_no_opportunity_is_legal_no_op():
    env = _env("no_opportunity", volume=0)
    result = env["service"].run(env["spec"])
    assert result["state"] == "WAITING"
    assert result["reason"] == "NO_OPPORTUNITY"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "NO_OP"
    assert archive["reason"] == "NO_OPPORTUNITY"
    assert archive["task_id"] is None
    assert archive["role_calls"] == []
    assert env["seen"] == []


def test_v33_t17_a00_no_op_is_not_a_backtest():
    env = _env("a00_no_op", variant="no_op")
    result = env["service"].run(env["spec"])
    assert result["state"] == "WAITING"
    assert result["reason"] == "A00_NO_OP"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "NO_OP"
    assert archive["task_id"] is None
    assert [call["role"] for call in archive["role_calls"]] == ["A01", "A00"]
    assert archive["evaluation"] is None
    assert archive["candidate_id"] is None


def test_v33_t17_invalid_strategy_round2_repairs_same_path():
    env = _env("repair", variant="invalid_strategy_round1", rounds=2)
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    assert len(result["archives"]) == 2
    first = result["archives"][0]["archive"]
    second = result["archives"][1]["archive"]
    assert first["terminal_status"] == "FAILED"
    assert first["reason"] == "STRATEGY_REJECTED"
    assert second["terminal_status"] == "BACKTESTED"
    assert second["previous_archive_digest"] == result["archives"][0]["digest"]
    assert second["decision"]["action"] == "CHANGE_METHOD"
    assert result["archives"][0]["digest"] in second["decision"]["memory_refs"]
    assert second["hypothesis_key"] != first["hypothesis_key"]
    assert second["hypothesis"]["holding"] != first["hypothesis"]["holding"]
    a00 = next(call for call in second["role_calls"] if call["role"] == "A00")
    assert a00["context"]["required_actions"] == ["REVISE", "CHANGE_METHOD"]
    assert a00["context"]["parent_reason"] == "STRATEGY_REJECTED"
    a02 = next(call for call in second["role_calls"] if call["role"] == "A02")
    assert a02["context"]["require_material_change"] is True
    assert a02["context"]["parent_hypothesis"] == first["hypothesis"]
    a04 = next(call for call in second["role_calls"] if call["role"] == "A04")
    assert a04["context"]["repair"] is True
    assert [record["stage"] for record in first["lineage"]] == [
        "TOPIC_SELECTION", "HYPOTHESIS", "PROTOCOL"
    ]
    assert [record["stage"] for record in second["lineage"]] == [
        "TOPIC_SELECTION", "HYPOTHESIS", "PROTOCOL", "STRATEGY_PARAMS", "RESULT"
    ]
    assert replay_frozen_round(second)["digest"] == second["replay"]["digest"]


def test_v33_t17_budget_stop_at_call_limit():
    env = _env("budget", calls=1)
    result = env["service"].run(env["spec"])
    assert result["state"] == "FAILED"
    assert result["reason"] == "BUDGET_EXHAUSTED"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "FAILED"
    assert archive["reason"] == "BUDGET_EXHAUSTED"
    assert [call["role"] for call in archive["role_calls"]] == ["A01", "A00"]
    assert archive["role_calls"][0]["status"] == "SETTLED"
    assert archive["role_calls"][1]["status"] == "REJECTED"
    assert archive["role_calls"][1]["error_code"] == "BUDGET_EXHAUSTED"
    assert result["usage"]["model_calls"] == 1
    assert result["usage"]["cost_minor"] == 0


def test_v33_t17_legal_zero_fills_are_not_an_error():
    env = _env("zero_fill", variant="zero_fill")
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "BACKTESTED"
    assert archive["reason"] == ""
    assert archive["evaluation"]["summary"]["fills"] == 0
    a05 = next(node for node in archive["nodes"] if node["owner"] == "A05")
    assert a05["role_output"]["status"] == "COMPLETED"
    assert a05["role_output"]["fill_count"] == 0
    assert archive["risk"]["status"] == "PASS"


def test_v33_t17_test_transport_uses_same_chain(monkeypatch):
    mock_env = _env("mock_chain", variant="normal")
    transport_env = _env("transport_chain", variant="normal", mode="TEST_TRANSPORT", monkeypatch=monkeypatch)
    mock_result = mock_env["service"].run(mock_env["spec"])
    transport_result = transport_env["service"].run(transport_env["spec"])
    assert mock_result["state"] == transport_result["state"] == "COMPLETED"
    mock_archive = mock_result["archives"][0]["archive"]
    transport_archive = transport_result["archives"][0]["archive"]
    assert transport_archive["model_source"] == "TEST_TRANSPORT"
    assert mock_archive["model_source"] == "MOCK"
    assert [call["role"] for call in transport_archive["role_calls"]] == [
        call["role"] for call in mock_archive["role_calls"]
    ]
    assert all(call["model_source"] == "TEST_TRANSPORT" for call in transport_archive["role_calls"])
    assert all(call["model_source"] == "MOCK" for call in mock_archive["role_calls"])
    for key in ("decision", "hypothesis_key"):
        assert transport_archive[key] == mock_archive[key]
    assert [r["stage"] for r in transport_archive["lineage"]] == [
        r["stage"] for r in mock_archive["lineage"]
    ]
    for left, right in zip(transport_archive["lineage"][:4], mock_archive["lineage"][:4]):
        assert left == right
    assert transport_archive["evaluation"]["summary"] == mock_archive["evaluation"]["summary"]
    assert transport_archive["evaluation"]["ledger_digest"] == mock_archive["evaluation"]["ledger_digest"]
    assert transport_archive["evaluation"]["rows"] == mock_archive["evaluation"]["rows"]
    assert transport_archive["strategy"]["spec"] == mock_archive["strategy"]["spec"]
    assert transport_archive["engine_ref"] == mock_archive["engine_ref"] == ENGINE_REF
    assert len(transport_env["sent"]) == 5
    sent_before = list(transport_env["sent"])
    replayed = replay_frozen_round(transport_archive)
    assert replayed["digest"] == transport_archive["replay"]["digest"]
    assert transport_env["sent"] == sent_before


def test_v33_t17_only_replaced_reason_changes_decision_or_stop():
    continued = next_round_policy("STRATEGY_REJECTED")
    assert continued == {
        "continue": True,
        "required_actions": ("REVISE", "CHANGE_METHOD"),
        "require_material_change": True,
    }
    for reason in (
        "DATA_UNAVAILABLE", "BUDGET_EXHAUSTED", "ROLE_REJECTED", "A09_REJECTED",
        "RISK_REJECTED", "UNKNOWN_FAULT", "STRATEGY_RUNTIME_ERROR",
    ):
        assert next_round_policy(reason) == {
            "continue": False, "required_actions": (), "require_material_change": False
        }

    repaired = _env("reason_repaired", variant="invalid_strategy_round1", rounds=2)
    result = repaired["service"].run(repaired["spec"])
    assert result["state"] == "COMPLETED"
    assert len(result["archives"]) == 2
    round2 = result["archives"][1]["archive"]
    a00 = next(call for call in round2["role_calls"] if call["role"] == "A00")
    assert a00["context"]["required_actions"] == ["REVISE", "CHANGE_METHOD"]
    assert a00["context"]["parent_reason"] == "STRATEGY_REJECTED"
    assert round2["decision"]["action"] == "CHANGE_METHOD"
    assert result["archives"][0]["digest"] in round2["decision"]["memory_refs"]

    rejected = _env("reason_stopped", variant="archive_reject", rounds=2)
    stopped = rejected["service"].run(rejected["spec"])
    assert stopped["state"] == "FAILED"
    assert stopped["reason"] == "A09_REJECTED"
    assert len(stopped["archives"]) == 1
    assert stopped["archives"][0]["archive"]["terminal_status"] == "FAILED"
    assert not any(call["round_no"] == 2 for call in stopped["archives"][0]["archive"]["role_calls"])


def test_v33_t17_real_backtest_loss_triggers_round_two():
    env = _env("loss_round_two", variant="normal", rounds=2, prices=_LOSS_PRICES)
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    assert len(result["archives"]) == 2
    first = result["archives"][0]["archive"]
    assert first["terminal_status"] == "BACKTESTED"
    assert all(node["state"] == "SUCCEEDED" for node in first["nodes"])
    assert first["strategy"] is not None and first["evaluation"] is not None
    assert first["evaluation"]["summary"]["fills"] > 0
    assert Fraction(first["evaluation"]["summary"]["net_return"]) < 0
    assert first["reason"] == "BACKTEST_LOSS"
    assert first["failure_codes"] == ["BACKTEST_LOSS"]
    assert first["feedback"]["reason"] == "BACKTEST_LOSS"
    assert Fraction(first["feedback"]["net_return"]) == Fraction(
        first["evaluation"]["summary"]["net_return"]
    )

    second = result["archives"][1]["archive"]
    assert second["previous_archive_digest"] == result["archives"][0]["digest"]
    a00 = next(call for call in second["role_calls"] if call["role"] == "A00")
    assert a00["context"]["parent_reason"] == "BACKTEST_LOSS"
    assert a00["context"]["required_actions"] == ["REVISE", "CHANGE_METHOD"]
    assert a00["context"]["parent_ref"] == result["archives"][0]["digest"]
    assert a00["context"]["parent_feedback"] == first["feedback"]
    assert second["decision"]["action"] == "CHANGE_METHOD"
    assert result["archives"][0]["digest"] in second["decision"]["memory_refs"]
    assert second["strategy"]["version"] == 2
    assert second["strategy"]["parent_version"] == first["strategy"]["version"] == 1
    assert "loss" in second["strategy"]["message"].lower()
    assert second["evaluation"] is not None
    first_sessions = set(first["window"]["train"]) | set(first["window"]["oos"])
    second_sessions = set(second["window"]["train"]) | set(second["window"]["oos"])
    assert first_sessions.isdisjoint(second_sessions)
    for entry in result["archives"]:
        replay_frozen_round(entry["archive"])


def test_v33_t17_only_replaced_feedback_reason_changes_round_two(monkeypatch):
    baseline_env = _env("counterfactual_baseline", variant="normal", rounds=2, prices=_LOSS_PRICES)
    baseline = baseline_env["service"].run(baseline_env["spec"])
    assert baseline["state"] == "COMPLETED"
    assert len(baseline["archives"]) == 2

    alternate_env = _env("counterfactual_alternate", variant="normal", rounds=2, prices=_LOSS_PRICES)
    original = autonomous_mission.round_feedback

    def replaced_feedback(summary, *, benchmark_ref=autonomous_mission.BENCHMARK_REF):
        feedback = original(summary, benchmark_ref=benchmark_ref)
        return {**feedback, "reason": "BACKTEST_REPORT_INVALID"}

    monkeypatch.setattr(autonomous_mission, "round_feedback", replaced_feedback)
    alternate = alternate_env["service"].run(alternate_env["spec"])

    first_a = baseline["archives"][0]["archive"]
    first_b = alternate["archives"][0]["archive"]
    # Same market data, roles, strategy and budget; only the feedback reason differs.
    assert first_a["evaluation"]["summary"] == first_b["evaluation"]["summary"]
    assert first_a["evaluation"]["bars"] == first_b["evaluation"]["bars"]
    assert first_a["decision"] == first_b["decision"]
    assert first_a["hypothesis"] == first_b["hypothesis"]
    assert first_a["hypothesis_key"] == first_b["hypothesis_key"]
    assert first_a["strategy"]["spec"] == first_b["strategy"]["spec"]
    assert first_a["window"] == first_b["window"]
    assert first_a["feedback"]["reason"] == "BACKTEST_LOSS"
    assert first_b["feedback"]["reason"] == "BACKTEST_REPORT_INVALID"
    for key in ("net_return", "fills", "benchmark_ref"):
        assert first_a["feedback"][key] == first_b["feedback"][key]

    assert alternate["state"] == "FAILED"
    assert alternate["reason"] == "BACKTEST_REPORT_INVALID"
    assert len(alternate["archives"]) == 1
    assert alternate["archives"][0]["archive"]["reason"] == "BACKTEST_REPORT_INVALID"
    assert not any(
        call["round_no"] == 2 for call in alternate["archives"][0]["archive"]["role_calls"]
    )
    baseline_round2 = baseline["archives"][1]["archive"]
    assert baseline_round2["previous_archive_digest"] == baseline["archives"][0]["digest"]
    a00 = next(call for call in baseline_round2["role_calls"] if call["role"] == "A00")
    assert a00["round_no"] == 2
    assert baseline_round2["decision"]["action"] == "CHANGE_METHOD"
    replay_frozen_round(alternate["archives"][0]["archive"])


def test_v33_t17_pipeline_binding_same_pipeline_continues_and_other_rejects():
    env = _env("pipeline_binding", variant="normal", rounds=1, mission_id="v33-pipe")
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    seen_before = list(env["seen"])
    again = env["service"].run(env["spec"])
    assert again["state"] == "COMPLETED"
    assert len(again["archives"]) == 1
    assert again["round_refs"] == result["round_refs"]
    assert env["seen"] == seen_before

    legacy = MissionService((env["host"],), env["authorizer"], "local-fixture")
    for call in (
        lambda: legacy.plan(env["spec"]),
        lambda: legacy.start(env["spec"]),
        lambda: legacy.status("v33-pipe"),
        lambda: legacy.tick("v33-pipe"),
        lambda: legacy.archive("v33-pipe"),
    ):
        with pytest.raises(MissionServiceError, match="pipeline"):
            call()
    assert env["seen"] == seen_before


def test_v33_t17_two_artifacts_produce_different_signals():
    filled_env = _env("artifact_filled", variant="always")
    empty_env = _env("artifact_empty", variant="zero_fill")
    filled = filled_env["service"].run(filled_env["spec"])["archives"][0]["archive"]
    empty = empty_env["service"].run(empty_env["spec"])["archives"][0]["archive"]
    assert filled["strategy"]["spec"]["entry"] != empty["strategy"]["spec"]["entry"]
    assert filled["strategy"]["spec_digest"] != empty["strategy"]["spec_digest"]
    assert filled["evaluation"]["summary"]["fills"] > 0
    assert empty["evaluation"]["summary"]["fills"] == 0
    assert filled["evaluation"]["ledger_digest"] != empty["evaluation"]["ledger_digest"]
    assert "CAND-V33-" in filled["candidate_id"] and "CAND-V33-" in empty["candidate_id"]


def test_v33_t17_search_scope_digest_includes_allowed_features():
    scope = search_scope()
    assert AUTHORIZED_FEATURES
    assert "volume_lots" in scope.allowed_features
    payload = scope_parameters(scope)
    assert sha256(payload).hexdigest() == scope.digest
    assert "allowed_features" in json.loads(payload)


def _canon(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def _replay_digest(archive: dict) -> str:
    return sha256(_canon({k: v for k, v in archive.items() if k != "replay"})).hexdigest()


def _legacy_archive(archive: dict) -> dict:
    """Derive a pre-schema, pre-feedback archive with its old replay digest."""
    import copy

    legacy = copy.deepcopy(archive)
    legacy.pop("schema", None)
    legacy.pop("feedback", None)
    legacy["replay"] = {"digest": _replay_digest(legacy)}
    return legacy


def _legacy_feedback_archive(archive: dict) -> dict:
    """Derive the 59d2ce1 shape: no schema yet, feedback present."""
    import copy

    legacy = copy.deepcopy(archive)
    legacy.pop("schema", None)
    legacy["replay"] = {"digest": _replay_digest(legacy)}
    return legacy


def test_v33_t17_round_two_parent_version_chain():
    env = _env("parent_chain", variant="normal", rounds=2)
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    assert len(result["archives"]) == 2
    first = result["archives"][0]["archive"]
    second = result["archives"][1]["archive"]
    assert first["terminal_status"] == second["terminal_status"] == "BACKTESTED"
    assert second["previous_archive_digest"] == result["archives"][0]["digest"]
    assert first["strategy"]["strategy_id"] == second["strategy"]["strategy_id"]
    assert first["strategy"]["version"] == 1
    assert first["strategy"]["parent_version"] is None
    assert second["strategy"]["version"] == 2
    assert second["strategy"]["parent_version"] == 1
    assert second["strategy"]["artifact_digest"] != first["strategy"]["artifact_digest"]
    assert "Round 2" in second["strategy"]["message"]
    assert first["hypothesis_key"] != second["hypothesis_key"]
    from poc.research.hypothesis_contract import load_lineage

    records = load_lineage(env["work"] / "memory.db", second["hypothesis_key"])
    assert [record.stage for record in records] == [
        "TOPIC_SELECTION", "HYPOTHESIS", "PROTOCOL", "STRATEGY_PARAMS", "RESULT"
    ]
    params_record = records[3]
    assert params_record.payload["strategy_id"] == second["strategy"]["strategy_id"]
    assert params_record.payload["protocol_id"] == second["protocol"]["protocol_id"]
    assert params_record.payload["parent_version"] == 1
    assert params_record.payload["parent_artifact_digest"] == first["strategy"]["artifact_digest"]
    assert params_record.payload["spec"] == second["strategy"]["spec"]
    assert second["candidate"]["candidate_id"] != first["candidate"]["candidate_id"]
    # Round 2 consumes a fresh, unconsumed window.
    first_sessions = set(first["window"]["train"]) | set(first["window"]["oos"])
    second_sessions = set(second["window"]["train"]) | set(second["window"]["oos"])
    assert first_sessions.isdisjoint(second_sessions)
    replayed = replay_frozen_round(second)
    assert replayed["digest"] == second["replay"]["digest"]


def test_v33_t17_archive_evidence_is_recomputable():
    env = _env("evidence", variant="normal")
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    archive = result["archives"][0]["archive"]
    scope_doc = archive["search_scope"]
    assert scope_doc["digest"] == archive["protocol"]["parameters_ref"]
    assert scope_doc["digest"] == sha256(
        _canon({k: v for k, v in scope_doc.items() if k != "digest"})
    ).hexdigest()
    assert "volume_lots" in scope_doc["allowed_features"]
    parameters = archive["parameters"]
    assert parameters["target_weight_bps"] == 5000
    assert parameters["hypothesis_parameters"] == archive["hypothesis"]["parameter_space"]
    assert archive["candidate"]["parameters_digest"] == sha256(_canon(parameters)).hexdigest()
    assert archive["candidate"]["costs_ref"] == archive["costs"]["ref"] == "V33-COSTS-ZERO"
    assert archive["candidate"]["benchmark_ref"] == archive["benchmark_ref"] == "V33-BENCH-SYNTH"
    assert archive["engine_ref"] == ENGINE_REF
    evaluation = archive["evaluation"]
    assert all(len(ref) == 64 for ref in evaluation["oos_refs"])
    assert evaluation["oos_dates"] == archive["window"]["oos"]
    assert len(evaluation["oos_refs"]) == len(evaluation["oos_dates"]) == len(evaluation["bars"])
    for bar, date in zip(evaluation["bars"], evaluation["oos_dates"]):
        assert bar["session_date"] == date
    assert evaluation["bars_digest"] == sha256(_canon(evaluation["bars"])).hexdigest()
    assert evaluation["evidence_digest"] == sha256(
        _canon(evaluation["evidence_document"])
    ).hexdigest()
    doc = evaluation["evidence_document"]
    assert doc["bars_digest"] == evaluation["bars_digest"]
    assert doc["ledger_digest"] == evaluation["ledger_digest"]
    assert doc["replay_config_digest"] == evaluation["replay_config_digest"]
    assert archive["parameters_digest"] == archive["candidate"]["parameters_digest"]
    assert doc["sealed_at"] == archive["candidate"]["sealed_at"]
    assert doc["started_at"] == evaluation["started_at"]
    assert doc["finished_at"] == evaluation["finished_at"]
    assert doc["artifact_digest"] == archive["strategy"]["artifact_digest"]
    assert doc["parameters_digest"] == archive["candidate"]["parameters_digest"]
    times = [
        archive["protocol"]["frozen_at"],
        archive["strategy"]["created_at"],
        archive["candidate"]["sealed_at"],
        evaluation["started_at"],
        evaluation["finished_at"],
    ]
    parsed = [datetime.fromisoformat(value) for value in times]
    assert all(left <= right for left, right in itertools.pairwise(parsed))
    # Frozen evidence is independently readable from the experiment register.
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    register = SyntheticExperimentRegister(env["work"] / "tasks.db")
    stored = register.evidence(evaluation["evidence_digest"])
    assert stored == _canon(evaluation["evidence_document"])
    seen_before = list(env["seen"])
    replayed = replay_frozen_round(archive)
    assert replayed["digest"] == archive["replay"]["digest"]
    assert env["seen"] == seen_before


def test_v33_t17_replay_rejects_tampered_frozen_archive():
    import copy

    env = _env("tamper", variant="normal")
    archive = env["service"].run(env["spec"])["archives"][0]["archive"]
    seen_before = list(env["seen"])
    tampered_cases = []
    case = copy.deepcopy(archive)
    case["evaluation"]["ledger_digest"] = "0" * 64
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["strategy"]["spec_digest"] = "0" * 64
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["evaluation"]["evidence_digest"] = "0" * 64
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["evaluation"]["bars"][0]["session_date"] = "1999-01-01T00:00:00+00:00"
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["previous_archive_digest"] = "0" * 64
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["costs"]["ref"] = "OTHER-COSTS"
    tampered_cases.append(case)
    case = copy.deepcopy(archive)
    case["strategy"]["artifact_digest"] = "0" * 64
    tampered_cases.append(case)
    for case in tampered_cases:
        with pytest.raises(ValueError):
            replay_frozen_round(case)
    assert env["seen"] == seen_before


def test_v33_t17_hypothesis_outside_scope_is_rejected_before_freeze():
    env = _env("short_scope", variant="short_hypothesis")
    result = env["service"].run(env["spec"])
    assert result["state"] == "FAILED"
    assert result["reason"] == "ROLE_REJECTED"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "FAILED"
    assert archive["failure_codes"] == ["HYPOTHESIS_NOT_ALLOWED"]
    assert archive["protocol"] is None
    assert archive["strategy"] is None
    assert archive["candidate"] is None
    nodes = {node["key"]: node for node in archive["nodes"]}
    assert nodes["hypothesis"]["state"] == "FAILED"
    assert nodes["split"]["state"] == "CANCELLED"
    assert nodes["split"]["terminal_reason"] == "UPSTREAM_NOT_EXECUTED"
    assert [call["role"] for call in archive["role_calls"]] == ["A01", "A00", "A02"]


def test_v33_t17_replay_digest_covers_all_archived_fields():
    import copy

    env = _env("digest_cover", variant="normal")
    archive = env["service"].run(env["spec"])["archives"][0]["archive"]
    seen_before = list(env["seen"])

    def mutated(mutate):
        case = copy.deepcopy(archive)
        mutate(case)
        assert case != archive
        return case

    cases = [
        mutated(lambda a: a["window"]["train"].__setitem__(0, "1999-01-01T00:00:00+00:00")),
        mutated(lambda a: a["nodes"][0].__setitem__("summary", "tampered")),
        mutated(lambda a: a["lineage"][0].__setitem__("payload_digest", "0" * 64)),
        mutated(lambda a: a["gates"].__setitem__("G6", "PASS")),
        mutated(lambda a: a["audit"].__setitem__("blind_test", "PASS")),
        mutated(lambda a: a.__setitem__("task_id", "tampered-task")),
        mutated(lambda a: a["limits"].__setitem__("rounds", 2)),
        mutated(lambda a: a.__setitem__("pipeline", "LAB_V1")),
        mutated(lambda a: a.__setitem__("pool_ref", "tampered-pool")),
        mutated(lambda a: a["role_calls"][0].__setitem__("request_digest", "0" * 64)),
        mutated(lambda a: a["role_calls"][0].__setitem__("model_source", "TEST_TRANSPORT")),
        mutated(lambda a: a["role_calls"][0]["refs"].append("tampered-ref")),
    ]
    for case in cases:
        with pytest.raises(ValueError):
            replay_frozen_round(case)
    assert env["seen"] == seen_before
    assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]


def test_v33_t17_replay_honors_frozen_hypothesis_holding():
    env = _env(
        "hypothesis_holding",
        variant="hypothesis_holding",
        evaluation_config=True,
    )
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    archive = result["archives"][0]["archive"]
    assert archive["hypothesis"]["holding"] == 2
    assert "max_holding_sessions" not in archive["strategy"]["spec"]
    assert archive["evaluation"]["replay_config"]["max_holding_sessions"] is None
    rows = archive["evaluation"]["rows"]
    assert not any(row["evaluation"]["exit_hit"] for row in rows)
    assert any(
        row["held_sessions"] == 2 and row["units"] > 0 and row["pending_target_units"] == 0
        for row in rows
    )
    risk_exits = [
        row
        for row in rows
        if row["fill"] and "RISK_EXIT" in row["fill"]["difference_reason"]
    ]
    assert risk_exits
    assert risk_exits[0]["units"] == 0
    seen_before = list(env["seen"])
    replayed = replay_frozen_round(archive)
    assert replayed["digest"] == archive["replay"]["digest"]
    assert replayed["evaluation"]["summary"] == archive["evaluation"]["summary"]
    assert replayed["evaluation"]["ledger_digest"] == archive["evaluation"]["ledger_digest"]
    assert replayed["evaluation"]["evidence_digest"] == archive["evaluation"]["evidence_digest"]
    assert env["seen"] == seen_before


def test_v33_t17_replay_honors_frozen_scope_holding(monkeypatch):
    from poc.research import strategy_runtime

    # Normal validation rejects holding > scope.max_holding_sessions, so this
    # fixture relaxes only that gate to create a real Mission archive whose
    # frozen scope is stricter than the frozen hypothesis/config holding.
    monkeypatch.setattr(autonomous_mission, "MAX_HELD_SESSIONS", 2)
    original = strategy_runtime._compile_checked_spec

    def relaxed(hypothesis, scope, spec):
        if hypothesis.holding > scope.max_holding_sessions:
            hypothesis = replace(hypothesis, holding=scope.max_holding_sessions)
        return original(hypothesis, scope, spec)

    monkeypatch.setattr(strategy_runtime, "_compile_checked_spec", relaxed)
    env = _env("scope_holding", variant="scope_holding", evaluation_config=True)
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    archive = result["archives"][0]["archive"]
    assert archive["search_scope"]["max_holding_sessions"] == 2
    assert archive["hypothesis"]["holding"] == 3
    assert archive["evaluation"]["replay_config"]["max_holding_sessions"] is None
    assert "max_holding_sessions" not in archive["strategy"]["spec"]
    rows = archive["evaluation"]["rows"]
    assert not any(row["evaluation"]["exit_hit"] for row in rows)
    assert any(
        row["held_sessions"] == 2 and row["units"] > 0 and row["pending_target_units"] == 0
        for row in rows
    )
    assert any(
        row["fill"] and "RISK_EXIT" in row["fill"]["difference_reason"] for row in rows
    )
    seen_before = list(env["seen"])
    replayed = replay_frozen_round(archive)
    assert replayed["digest"] == archive["replay"]["digest"]
    assert replayed["evaluation"]["summary"] == archive["evaluation"]["summary"]
    assert replayed["evaluation"]["ledger_digest"] == archive["evaluation"]["ledger_digest"]
    assert replayed["evaluation"]["evidence_digest"] == archive["evaluation"]["evidence_digest"]
    assert env["seen"] == seen_before


def test_v33_t17_archive_schema_and_legacy_replay():
    import copy

    env = _env("schema_replay", variant="normal", rounds=2, prices=_LOSS_PRICES)
    result = env["service"].run(env["spec"])
    assert result["state"] == "COMPLETED"
    assert len(result["archives"]) == 2
    first = result["archives"][0]["archive"]
    second = result["archives"][1]["archive"]
    for archive in (first, second):
        assert archive["schema"] == autonomous_mission.ARCHIVE_SCHEMA
        assert archive["feedback"] is not None
        assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]

    legacy_first = _legacy_archive(first)
    legacy_second = _legacy_archive(second)
    assert "schema" not in legacy_first and "feedback" not in legacy_first
    assert "schema" not in legacy_second and "feedback" not in legacy_second
    assert legacy_second["previous_archive_digest"] == result["archives"][0]["digest"]
    for legacy, source in ((legacy_first, first), (legacy_second, second)):
        replayed = replay_frozen_round(legacy)
        assert replayed["digest"] == legacy["replay"]["digest"]
        assert replayed["evaluation"]["summary"] == source["evaluation"]["summary"]
        assert replayed["evaluation"]["ledger_digest"] == source["evaluation"]["ledger_digest"]
        assert replayed["evaluation"]["evidence_digest"] == source["evaluation"]["evidence_digest"]

    tampered = copy.deepcopy(legacy_first)
    tampered["task_id"] = "tampered-task"
    with pytest.raises(ValueError, match="frozen replay digest mismatch"):
        replay_frozen_round(tampered)

    legacy_feedback_first = _legacy_feedback_archive(first)
    legacy_feedback_second = _legacy_feedback_archive(second)
    for legacy, source in (
        (legacy_feedback_first, first),
        (legacy_feedback_second, second),
    ):
        assert "schema" not in legacy and "feedback" in legacy
        replayed = replay_frozen_round(legacy)
        assert replayed["digest"] == legacy["replay"]["digest"]
        assert replayed["evaluation"]["summary"] == source["evaluation"]["summary"]
        assert replayed["evaluation"]["ledger_digest"] == source["evaluation"]["ledger_digest"]
        assert replayed["evaluation"]["evidence_digest"] == source["evaluation"]["evidence_digest"]

    legacy_wrong_feedback = copy.deepcopy(legacy_feedback_first)
    legacy_wrong_feedback["feedback"] = {**first["feedback"], "fills": 0}
    legacy_wrong_feedback["replay"] = {"digest": _replay_digest(legacy_wrong_feedback)}
    with pytest.raises(ValueError, match="frozen round feedback mismatch"):
        replay_frozen_round(legacy_wrong_feedback)

    legacy_tampered_parent = copy.deepcopy(legacy_second)
    legacy_tampered_parent["previous_archive_digest"] = "0" * 64
    with pytest.raises(ValueError, match="frozen replay digest mismatch"):
        replay_frozen_round(legacy_tampered_parent)

    unknown = copy.deepcopy(first)
    unknown["schema"] = "AutonomousRoundArchive.v999"
    unknown["replay"] = {"digest": _replay_digest(unknown)}
    with pytest.raises(ValueError, match="unsupported frozen archive schema"):
        replay_frozen_round(unknown)

    missing_feedback = copy.deepcopy(first)
    del missing_feedback["feedback"]
    missing_feedback["replay"] = {"digest": _replay_digest(missing_feedback)}
    with pytest.raises(ValueError, match="missing feedback"):
        replay_frozen_round(missing_feedback)

    wrong_feedback = copy.deepcopy(first)
    wrong_feedback["feedback"] = {**first["feedback"], "fills": 0}
    wrong_feedback["replay"] = {"digest": _replay_digest(wrong_feedback)}
    with pytest.raises(ValueError, match="frozen round feedback mismatch"):
        replay_frozen_round(wrong_feedback)


def test_v33_t17_unknown_fault_stops_with_terminal_archive(monkeypatch):
    env = _env("unknown_scan", variant="normal", rounds=2)

    def boom(*args, **kwargs):
        raise RuntimeError("unexpected scanner fault")

    monkeypatch.setattr("poc.research.autonomous_mission.scan_lab_stocks", boom)
    result = env["service"].run(env["spec"])
    assert result["state"] == "FAILED"
    assert result["reason"] == "UNKNOWN_FAULT"
    assert len(result["archives"]) == 1
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "FAILED"
    assert archive["reason"] == "UNKNOWN_FAULT"
    nodes = {node["key"]: node for node in archive["nodes"]}
    assert nodes["pool"]["state"] == "FAILED"
    assert nodes["pool"]["terminal_reason"] == "UNKNOWN_FAULT"
    assert archive["task_id"] == nodes["pool"]["task_id"]
    assert nodes["opportunity"]["state"] == "CANCELLED"
    assert nodes["opportunity"]["terminal_reason"] == "UPSTREAM_NOT_EXECUTED"
    assert all(node["state"] != "RUNNING" for node in archive["nodes"])
    assert archive["role_calls"] == []
    task = env["host"].journal.load(nodes["pool"]["task_id"])
    assert task.state.value == "failed"
    assert env["seen"] == []
    assert replay_frozen_round(archive)["terminal_status"] == "FAILED"


def test_v33_t17_unknown_compile_fault_is_terminal(monkeypatch):
    env = _env("unknown_compile", variant="normal", rounds=2)

    def boom(*args, **kwargs):
        raise RuntimeError("unexpected compiler fault")

    monkeypatch.setattr("poc.research.autonomous_mission.compile_strategy_spec", boom)
    result = env["service"].run(env["spec"])
    assert result["state"] == "FAILED"
    assert result["reason"] == "UNKNOWN_FAULT"
    assert len(result["archives"]) == 1
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "FAILED"
    assert archive["reason"] == "UNKNOWN_FAULT"
    nodes = {node["key"]: node for node in archive["nodes"]}
    assert nodes["strategy"]["state"] == "FAILED"
    assert nodes["strategy"]["terminal_reason"] == "UNKNOWN_FAULT"
    assert archive["task_id"] == nodes["strategy"]["task_id"]
    assert nodes["backtest"]["state"] == "CANCELLED"
    assert nodes["backtest"]["terminal_reason"] == "UPSTREAM_NOT_EXECUTED"
    assert [call["role"] for call in archive["role_calls"]] == ["A01", "A00", "A02", "A04"]
    assert all(call["status"] == "SETTLED" for call in archive["role_calls"])
    task = env["host"].journal.load(nodes["strategy"]["task_id"])
    assert task.state.value == "failed"


def test_v33_t17_data_unavailable_is_failed_with_task(monkeypatch):
    env = _env("data_unavailable", variant="normal")

    def boom(*args, **kwargs):
        raise OSError("pool data missing")

    monkeypatch.setattr("poc.research.autonomous_mission.scan_lab_stocks", boom)
    result = env["service"].run(env["spec"])
    assert result["state"] == "FAILED"
    assert result["reason"] == "DATA_UNAVAILABLE"
    archive = result["archives"][0]["archive"]
    assert archive["terminal_status"] == "FAILED"
    assert archive["reason"] == "DATA_UNAVAILABLE"
    nodes = {node["key"]: node for node in archive["nodes"]}
    assert nodes["pool"]["state"] == "FAILED"
    assert nodes["pool"]["terminal_reason"] == "DATA_UNAVAILABLE"
    assert archive["task_id"] == nodes["pool"]["task_id"]
    assert nodes["opportunity"]["state"] == "CANCELLED"
    assert nodes["opportunity"]["terminal_reason"] == "UPSTREAM_NOT_EXECUTED"
    assert archive["role_calls"] == []
    assert env["host"].journal.load(nodes["pool"]["task_id"]).state.value == "failed"
    assert env["seen"] == []


def test_v33_t17_publish_failure_does_not_leave_round_running(monkeypatch):
    from sqlalchemy import text

    from poc.research.autonomous_mission import AutonomousMission

    env = _env("publish_fail", variant="normal")

    def boom(self, **kwargs):
        raise RuntimeError("publish channel failed")

    monkeypatch.setattr(AutonomousMission, "_publish_round", boom)
    with pytest.raises(RuntimeError):
        env["service"].run(env["spec"])
    with env["engine"].connect() as conn:
        row = conn.execute(
            text("SELECT status, reason FROM aqs_v33_rounds WHERE mission=:m AND round_no=1"),
            {"m": "v33-t17"},
        ).one()
    assert row.status == "FAILED"
    assert row.reason == "ARCHIVE_PUBLISH_FAILED"
    status = env["service"].status("v33-t17")
    assert status["state"] != "RUNNING"
    assert status["state"] == "BLOCKED"
    assert status["reason"] == "TICK_INTERRUPTED"


def test_v33_t17_legacy_pipeline_still_rejects_test_transport():
    authorizer = ServerAuthorizer(
        lambda credential: (
            Principal("fixture", Role.HUMAN_ADMIN, "fixture") if credential == "local-fixture" else None
        )
    )
    legacy = MissionService((_scope(),), authorizer, "local-fixture")
    blocked = legacy.plan(_spec(mode="TEST_TRANSPORT"))
    assert blocked["state"] == "BLOCKED"
    assert blocked["reason"] == "UNSUPPORTED_TRANSPORT_OR_DATA"
    mock_plan = legacy.plan(_spec(mode="MOCK"))
    assert mock_plan["state"] == "PLANNED"

@pytest.mark.parametrize("data_kind", ["SYNTHETIC", "LOCAL_HISTORY"])
def test_v33_t18_real_flag_does_not_grant_lab_access(data_kind):
    from poc.research.t18_mission import mission

    authorizer = ServerAuthorizer(lambda _: Principal("lab", Role.HUMAN_ADMIN, "lab"))
    service = MissionService((_scope(),), authorizer, "lab", pipeline="AUTONOMOUS_V2")
    claimed = replace(
        _spec(rounds=2, mode="EXTERNAL_AUTHORIZED"),
        data_kind=data_kind, allow_real_transport=True,
    )
    assert service.plan(claimed)["reason"] == "UNSUPPORTED_TRANSPORT_OR_DATA"
    with pytest.raises(MissionServiceError):
        service.start(mission(32))


def test_v33_t18_metadata_and_summary_require_distinct_grants():
    from poc.research.t18_protocol import envelope
    from scripts.t18_access import can_inspect

    assert not can_inspect(_ROOT, "a" * 32)
    row = {"id": "C01", "trend": "UP", "volume": "DOWN", "volatility": "MID"}
    for extra in ("date", "symbol", "code", "price", "strategy", "chat", "authorization"):
        with pytest.raises(ValueError):
            envelope("A02", [{**row, extra: "blocked"}], "FIRST")
    with pytest.raises(ValueError):
        envelope("A04", [row], "arbitrary text")
