"""T17 F08: replay failed tasks and rejected calls against their frozen evidence."""

from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.model_gateway.research_roles_v2 import (
    ResearchRoleV2Rejected,
    _parse,
    messages_digest,
    messages_for,
)
from poc.research import autonomous_mission as mission
from poc.research.mission_service import MissionService
from poc.scheduler.task_requests import failure_result

from . import test_v33_mission_e2e as e2e

_RECEIPT = (
    "call_ref",
    "model",
    "prompt_digest",
    "response_digest",
    "input_tokens",
    "output_tokens",
)


def _run(tmp_path_factory, name, *, reject=None, runtime=False, **options):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(e2e, "_TMP", tmp_path_factory.mktemp("receipts"))
        env = e2e._env(name, mission_id=f"receipts-{name}", **options)
        service = env["service"]
        if runtime:

            def fail_compile(**kwargs):
                raise mission.StrategyRuntimeRejected("INVALID_SCOPE")

            patch.setattr(mission, "compile_strategy_artifact", fail_compile)
        if reject:
            role, response = reject
            host = env["host"]

            def respond(request, messages):
                if request.role.value != role:
                    return host.v2_mock(request, messages)
                if response is None:
                    return Fixture(Outcome.TIMEOUT)
                reply = host.v2_mock(request, messages)
                if isinstance(response, Usage):
                    return replace(reply, usage=response)
                return replace(reply, summary=response)

            service = MissionService(
                (replace(host, v2_mock=respond),),
                env["authorizer"],
                "local-fixture",
                pipeline="AUTONOMOUS_V2",
            )
        (entry,) = service.run(env["spec"])["archives"]
        archive = entry["archive"]
        assert archive["scope"] == "LAB_OFFLINE" and not env["sent"]
        assert mission.replay_frozen_round(archive)["terminal_status"] == archive["terminal_status"]
        return archive


def _reject(archive):
    archive["replay"]["digest"] = e2e._replay_digest(archive)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(archive)


def _request(archive):
    call = archive["role_calls"][-1]
    request = mission.RoleRequestV2(
        archive["mission_id"],
        archive["round_no"],
        call["task_id"],
        call["call_id"],
        mission.AgentId(call["role"]),
        tuple(call["refs"]),
        call["context"],
    )
    assert request.digest == call["request_digest"]
    return request


@pytest.fixture(scope="module")
def success(tmp_path_factory):
    archive = _run(tmp_path_factory, "valid")
    assert archive["terminal_status"] == "BACKTESTED"
    assert archive["nodes"][6]["result_digest"] == archive["evaluation"]["evidence_digest"]
    return archive


@pytest.fixture(scope="module", params=["STRATEGY_REJECTED", "STRATEGY_RUNTIME_ERROR"])
def failed_backtest(tmp_path_factory, request):
    if request.param == "STRATEGY_REJECTED":
        archive = _run(tmp_path_factory, "over", variant="above_scope")
        code = "HOLDING_EXCEEDS_SCOPE"
    else:
        archive = _run(tmp_path_factory, "runtime", runtime=True)
        code = "INVALID_SCOPE"
    node = archive["nodes"][6]
    assert node["owner"] == "A05" and node["state"] == "FAILED"
    assert archive["reason"] == request.param and archive["failure_codes"] == [code]
    assert node["summary"] == f"{request.param}:{code}"
    assert node["result_digest"] == failure_result(node["summary"]).digest
    return archive


@pytest.mark.parametrize("mutation", ["absent", "foreign", "changed_reason", "success_output"])
def test_v33_t17_failed_backtest_receipt(failed_backtest, success, mutation):
    archive = deepcopy(failed_backtest)
    node = archive["nodes"][6]
    if mutation == "absent":
        del node["result_digest"]
    elif mutation == "foreign":
        node["result_digest"] = success["evaluation"]["evidence_digest"]
    elif mutation == "changed_reason":
        code = (
            "WARMUP_EXCEEDS_SCOPE" if archive["reason"] == "STRATEGY_REJECTED" else "INVALID_CONFIG"
        )
        archive["failure_codes"] = [code]
        node["summary"] = f"{archive['reason']}:{code}"
        assert node["result_digest"] != failure_result(node["summary"]).digest
    else:
        node["role_output"] = success["nodes"][6]["role_output"]
    _reject(archive)


@pytest.fixture(scope="module", params=["A02", "A04"])
def rejected(tmp_path_factory, request):
    if request.param == "A02":
        archive = _run(tmp_path_factory, "limit", calls=2)
        assert archive["failure_codes"] == ["BUDGET_EXHAUSTED"]
        assert archive["role_calls"][-1]["raw"] is None
    else:
        archive = _run(tmp_path_factory, "bad", variant="invalid_strategy_round1")
        assert archive["failure_codes"] == ["UNKNOWN_OPERATOR"]
        with pytest.raises(ResearchRoleV2Rejected) as exc:
            _parse(_request(archive), archive["role_calls"][-1]["raw"].encode())
        assert exc.value.code == "UNKNOWN_OPERATOR"
    call = archive["role_calls"][-1]
    assert call["role"] == request.param and call["status"] == "REJECTED"
    assert all(call[key] is None for key in _RECEIPT)
    return archive


@pytest.mark.parametrize("mutation", ["raw", "receipt", "delete_request", "digest", *_RECEIPT])
def test_v33_t17_rejected_call_cannot_claim_success(rejected, success, mutation):
    archive = deepcopy(rejected)
    call = archive["role_calls"][-1]
    donor = next(c for c in success["role_calls"] if c["role"] == call["role"])
    assert donor["status"] == "SETTLED"
    assert _parse(_request(archive), donor["raw"].encode()) == donor["decision"]
    if mutation == "receipt":
        call.update({key: donor[key] for key in ("raw", *_RECEIPT)})
    elif mutation == "delete_request":
        archive["role_calls"].pop()
    elif mutation == "digest":
        (node,) = [n for n in archive["nodes"] if n["state"] == "FAILED"]
        node["result_digest"] = success["evaluation"]["evidence_digest"]
    else:
        assert donor[mutation] is not None
        call[mutation] = donor[mutation]
    _reject(archive)


@pytest.mark.parametrize("role", ["A01", "A00", "A02", "A04", "A09"])
def test_v33_t17_parser_must_reproduce_rejection(tmp_path_factory, role):
    original = _run(tmp_path_factory, f"bad-{role}", reject=(role, "{"))
    call = original["role_calls"][-1]
    assert call["status"] == "REJECTED" and call["raw"] == "{"
    assert call["error_code"] == "INVALID_JSON" and original["failure_codes"] == ["INVALID_JSON"]
    request = _request(original)
    valid = e2e._raw(e2e._role_body("normal", role, request.refs, dict(request.context)))
    assert _parse(request, valid.encode())
    with pytest.raises(ResearchRoleV2Rejected) as exc:
        _parse(request, b'{"key":1,"key":2}')
    assert exc.value.code == "DUPLICATE_FIELD"
    for raw in (valid, '{"key":1,"key":2}', None):
        archive = deepcopy(original)
        archive["role_calls"][-1]["raw"] = raw
        _reject(archive)


@pytest.mark.parametrize("calls,role", [(1, "A00"), (3, "A04"), (4, "A09")])
def test_v33_t17_budget_rejection_has_no_response(tmp_path_factory, calls, role):
    archive = deepcopy(_run(tmp_path_factory, f"limit-{role}", calls=calls))
    call = archive["role_calls"][-1]
    assert call["role"] == role and call["status"] == "REJECTED"
    assert call["error_code"] == "BUDGET_EXHAUSTED" and call["raw"] is None
    call["raw"] = "{"
    _reject(archive)


@pytest.mark.parametrize("role", ["A02", "A04"])
def test_v33_t17_legal_no_response(tmp_path_factory, role):
    archive = _run(tmp_path_factory, f"timeout-{role}", reject=(role, None))
    call = archive["role_calls"][-1]
    assert call["role"] == role and call["status"] == "REJECTED"
    assert call["raw"] is None and call["error_code"] == "FIXTURE_ERROR"
    assert archive["terminal_status"] == "FAILED"


def test_v33_t17_settled_proposal_rejected_by_host(tmp_path_factory):
    archive = _run(tmp_path_factory, "short", variant="short_hypothesis")
    call = archive["role_calls"][-1]
    assert call["role"] == "A02" and call["status"] == "SETTLED"
    assert _parse(_request(archive), call["raw"].encode())["direction"] == "SHORT"
    assert archive["failure_codes"] == ["HYPOTHESIS_NOT_ALLOWED"]
    assert archive["hypothesis"] is None
    assert "HOST_REJECTED_PROPOSAL_ONLY" in mission.replay_frozen_round(archive)["limitations"]


@pytest.mark.parametrize(
    "options,field,raised,detail",
    [
        ({"calls": 2}, "model_calls_per_round", 12, "model call limit exhausted"),
        ({"tokens": 500}, "tokens_per_round", 9000, "token budget exhausted"),
    ],
)
def test_v33_t17_extra_raise_budget(tmp_path_factory, options, field, raised, detail):
    archive = deepcopy(_run(tmp_path_factory, "budget", **options))
    (node,) = [n for n in archive["nodes"] if n["state"] == "FAILED"]
    assert node["summary"] == f"BUDGET_EXHAUSTED:{detail}"
    if "calls" in options:
        assert node["owner"] == "A02"
    else:
        assert (
            sum(
                c["input_tokens"] + c["output_tokens"]
                for c in archive["role_calls"]
                if c["status"] == "SETTLED"
            )
            < options["tokens"]
        )
    archive["limits"][field] = raised
    _reject(archive)


def test_v33_t17_extra_settled_cannot_report_parser_error(tmp_path_factory, success):
    archive = deepcopy(_run(tmp_path_factory, "operator", variant="invalid_strategy_round1"))
    assert archive["failure_codes"] == ["UNKNOWN_OPERATOR"]
    call = archive["role_calls"][-1]
    assert call["role"] == "A04" and call["status"] == "REJECTED"
    donor = next(c for c in success["role_calls"] if c["role"] == "A04")
    request = _request(archive)
    call.update({key: donor[key] for key in ("raw", "decision", "status", "error_code", *_RECEIPT)})
    call["prompt_digest"] = messages_digest(messages_for(request))
    call["call_ref"] = f"v2-mock:{request.mission_id}:{request.call_id}:{call['response_digest']}"
    assert call["status"] == "SETTLED" and call["error_code"] is None
    assert _parse(request, call["raw"].encode()) == call["decision"]
    _reject(archive)


def test_v33_t17_extra_rejected_cost_within_cap(tmp_path_factory):
    archive = deepcopy(
        _run(tmp_path_factory, "cost", cost_minor=1, variant="invalid_strategy_round1")
    )
    call = archive["role_calls"][-1]
    assert call["status"] == "REJECTED" and call["cost_minor"] == 0
    assert archive["limits"]["cost_minor"] == 1
    call["cost_minor"] = 1
    _reject(archive)


def test_v33_t17_extra_fixture_timeout_with_valid_response(tmp_path_factory):
    archive = deepcopy(_run(tmp_path_factory, "timeout", reject=("A02", None)))
    call = archive["role_calls"][-1]
    assert call["raw"] is None and call["error_code"] == "FIXTURE_ERROR"
    request = _request(archive)
    call["raw"] = e2e._raw(e2e._role_body("normal", "A02", request.refs, dict(request.context)))
    assert _parse(request, call["raw"].encode())
    _reject(archive)


def test_v33_t17_failure_class_holding_is_not_runtime_error(tmp_path_factory):
    archive = deepcopy(_run(tmp_path_factory, "holding", variant="above_scope"))
    node = archive["nodes"][6]
    assert node["owner"] == "A05" and node["terminal_reason"] == "STRATEGY_REJECTED"
    assert archive["failure_codes"] == ["HOLDING_EXCEEDS_SCOPE"]
    archive["reason"] = node["terminal_reason"] = "STRATEGY_RUNTIME_ERROR"
    node["summary"] = "STRATEGY_RUNTIME_ERROR:HOLDING_EXCEEDS_SCOPE"
    node["result_digest"] = failure_result(node["summary"]).digest
    cancelled = failure_result("UPSTREAM_NOT_EXECUTED:STRATEGY_RUNTIME_ERROR")
    for downstream in archive["nodes"][7:]:
        assert downstream["state"] == "CANCELLED"
        downstream.update(summary=cancelled.summary, result_digest=cancelled.digest)
    _reject(archive)


@pytest.fixture(scope="module")
def usage_failure(tmp_path_factory):
    archive = _run(tmp_path_factory, "usage", reject=("A02", Usage(8, 513)))
    call = archive["role_calls"][-1]
    assert call["status"] == "REJECTED" and call["error_code"] == "FIXTURE_ERROR"
    assert _parse(_request(archive), call["raw"].encode())
    return archive


def test_v33_t17_failure_class_preserves_rejected_usage(usage_failure):
    call = usage_failure["role_calls"][-1]
    assert call.get("rejected_usage") == asdict(Usage(8, 513))


@pytest.mark.parametrize("mutation", ["remove", "normalize"])
def test_v33_t17_failure_class_usage_required(usage_failure, mutation):
    archive = deepcopy(usage_failure)
    call = archive["role_calls"][-1]
    if mutation == "remove":
        call.pop("rejected_usage", None)
    else:
        call["rejected_usage"] = asdict(Usage(8, 8))
    _reject(archive)


@pytest.mark.parametrize(
    "reason,code",
    [
        ("STRATEGY_REJECTED", "WARMUP_EXCEEDS_SCOPE"),
        ("STRATEGY_RUNTIME_ERROR", "INVALID_JSON"),
        ("ROLE_REJECTED", "UNKNOWN_OPERATOR"),
    ],
)
def test_v33_t17_audit_rehashed_host_failure(tmp_path_factory, reason, code):
    archive = deepcopy(_run(tmp_path_factory, "frozen-holding", variant="above_scope"))
    node = archive["nodes"][6]
    assert node["owner"] == "A05" and archive["failure_codes"] == ["HOLDING_EXCEEDS_SCOPE"]
    assert archive["hypothesis"]["holding"] > mission.search_scope().max_holding_sessions
    archive["reason"] = node["terminal_reason"] = reason
    archive["failure_codes"] = [code]
    node["summary"] = f"{reason}:{code}"
    node["result_digest"] = failure_result(node["summary"]).digest
    cancelled = failure_result(f"UPSTREAM_NOT_EXECUTED:{reason}")
    for downstream in archive["nodes"][7:]:
        assert downstream["state"] == "CANCELLED"
        downstream.update(summary=cancelled.summary, result_digest=cancelled.digest)
    _reject(archive)


def test_v33_t17_audit_mock_receipts_cannot_claim_external_budget(tmp_path_factory):
    archive = deepcopy(_run(tmp_path_factory, "source", calls=2))
    assert archive["failure_codes"] == ["BUDGET_EXHAUSTED"]
    assert archive["model_source"] == "MOCK" and archive["nodes"][3]["owner"] == "A02"
    for settled in archive["role_calls"][:-1]:
        assert settled["status"] == "SETTLED" and settled["call_ref"].startswith("v2-mock:")
    archive["limits"]["model_calls_per_round"] = 10
    archive["nodes"][3]["summary"] = "BUDGET_EXHAUSTED:project budget exhausted"
    archive["model_source"] = "TEST_TRANSPORT"
    for call in archive["role_calls"]:
        call["model_source"] = "TEST_TRANSPORT"
    _reject(archive)


def test_v33_t17_audit_invalid_utf8_original_replays(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "_TMP", tmp_path)
    env = e2e._env("bytes", mode="TEST_TRANSPORT", monkeypatch=monkeypatch)
    raw = b'{"n":"\xff"}'
    transport = env["host"].v2_call_gate.transport
    monkeypatch.setattr(transport, "_fixture", lambda request, payload: (raw, 8, 8))
    (entry,) = env["service"].run(env["spec"])["archives"]
    archive = entry["archive"]
    assert archive["scope"] == "LAB_OFFLINE" and archive["model_source"] == "TEST_TRANSPORT"
    assert archive["role_calls"][-1]["status"] == "REJECTED"
    with pytest.raises(ResearchRoleV2Rejected) as exc:
        _parse(_request(archive), raw)
    assert exc.value.code == "INVALID_JSON" and archive["failure_codes"] == ["INVALID_JSON"]
    assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"


def test_v33_t17_audit_non_string_mock_original_replays(tmp_path_factory):
    archive = _run(tmp_path_factory, "non-string", reject=("A01", 15))
    assert archive["model_source"] == "MOCK" and archive["terminal_status"] == "FAILED"
    assert archive["role_calls"][-1]["status"] == "REJECTED"
    assert archive["failure_codes"] == ["FIXTURE_ERROR"]


@pytest.fixture(scope="module")
def transport_quota(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(e2e, "_TMP", tmp_path_factory.mktemp("quota"))
        env = e2e._env("quota", mode="TEST_TRANSPORT", monkeypatch=patch)
        gate = env["host"].v2_call_gate
        policy = gate.policy
        patch.setattr(gate, "policy", lambda conn, req: replace(policy(conn, req), max_calls=2))
        (entry,) = env["service"].run(env["spec"])["archives"]
        archive = entry["archive"]
        assert archive["scope"] == "LAB_OFFLINE" and archive["limits"]["model_calls_per_round"] > 2
        assert archive["nodes"][3]["summary"] == "BUDGET_EXHAUSTED:mission usage cap exceeded"
        assert archive["role_calls"][-1]["raw"] is None
        assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"
        assert len(env["sent"]) == 2
        return archive


@pytest.mark.parametrize("field", ["model", "prompt_digest", "call_ref", "duplicate_field"])
def test_v33_t17_gate_quota_requires_settled_prefix(transport_quota, field):
    archive = deepcopy(transport_quota)
    call = archive["role_calls"][0]
    assert call["status"] == "SETTLED"
    if field == "duplicate_field":
        call["raw"] = '{"market":"STOCK",' + call["raw"][1:]
        call["response_digest"] = mission._hex(call["raw"])
        call["call_ref"] = call["call_ref"][:-64] + call["response_digest"]
    else:
        call[field] = None
    _reject(archive)


@pytest.mark.parametrize(
    "field,value", [("cost_minor", 1), ("output_tokens", 513), ("input_tokens", 8000)]
)
def test_v33_t17_bounds_on_settled_mock_before_rejection(tmp_path_factory, field, value):
    archive = _run(tmp_path_factory, "bounds", cost_minor=1, variant="invalid_strategy_round1")
    assert archive["failure_codes"] == ["UNKNOWN_OPERATOR"]
    assert archive["role_calls"][0]["status"] == "SETTLED"
    archive["role_calls"][0][field] = value
    _reject(archive)


def test_v33_t17_bounds_on_transport_response(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "_TMP", tmp_path)
    env = e2e._env("empty", mode="TEST_TRANSPORT", monkeypatch=monkeypatch)
    transport = env["host"].v2_call_gate.transport
    monkeypatch.setattr(transport, "_fixture", lambda request, payload: (b"", 8, 8))
    (entry,) = env["service"].run(env["spec"])["archives"]
    archive = entry["archive"]
    assert archive["failure_codes"] == ["INVALID_RESPONSE"]
    assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"
    archive["role_calls"][-1]["raw"] = "x" * 513
    _reject(archive)
