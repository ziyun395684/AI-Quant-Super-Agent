"""T19-01B: independently meter controlled dispatches and durable round exposure."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Barrier

import pytest

from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.model_gateway.research_roles_v2 import (
    MockResearchRolesV2,
    ResearchRoleV2Rejected,
    RoleBudgetExhausted,
    RoleRequestV2,
    V2CallLedger,
    messages_digest,
    messages_for,
    read_role_calls,
)
from poc.research.autonomous_mission import replay_frozen_round
from poc.research.mission_service import MissionService
from poc.scheduler.agent_roster import AgentId

from . import test_v33_mission_e2e as e2e
from . import test_v33_opportunities as t19

_INPUT, _OUTPUT = 60_000, 256  # The host's independent TEST_TRANSPORT permit.


def _intents(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql(
            "SELECT intent_key, state, input_limit, output_limit, receipt "
            "FROM aqs_model_call_intent ORDER BY rowid"
        ).all()


def _run(tmp, patch, tokens, *, first=(8, 8), second=(8, 8), gate_tokens=None, calls=12):
    patch.setattr(e2e, "_TMP", tmp)
    env = e2e._env(
        "lab",
        mission_id="limits",
        mode="TEST_TRANSPORT",
        evaluation_config=True,
        monkeypatch=patch,
        tokens=tokens,
        calls=calls,
    )
    host = replace(env["host"], explore=True)
    gate = host.v2_call_gate
    if gate_tokens is not None:
        policy = gate.policy
        patch.setattr(gate, "policy", lambda c, r: replace(policy(c, r), max_tokens=gate_tokens))
    fixture = gate.transport._fixture
    observed = []

    def meter(request, payload):
        data, inputs, outputs = fixture(request, payload)
        messages = json.loads(payload)["messages"]
        size = sum(len(content.encode("utf-8")) for _, content in messages)
        if request.role == "A01":
            inputs, outputs = first
        if request.role == "A00":
            inputs, outputs = second
        observed.append((request, size, inputs, outputs))
        return data, inputs, outputs

    patch.setattr(gate.transport, "_fixture", meter)
    rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
    for i, day in enumerate(host.calendar):
        price = t19.CLOSE[i] if i < 12 else 20 + i
        volume = t19.VOLUME[i] if i < 12 else 50 + i
        rows.append(f"{day.date()},000001,{price},{price},{price},{price},{volume}")
    (host.root / "000001.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    spec = env["spec"]
    result = service.run(spec)
    (entry,) = result["archives"]
    archive = entry["archive"]
    totals = result["usage"]
    stats = archive["exploration"]["stats"]
    intents = _intents(env["engine"])
    sent = len(env["sent"])
    assert len(observed) == len(intents) == sent == totals["model_calls"] == stats["calls"]
    settled = 0
    for (request, _, inputs, outputs), row in zip(observed, intents, strict=True):
        assert row.intent_key == request.intent_key and row.state == "SETTLED"
        assert (row.input_limit, row.output_limit) == (_INPUT, _OUTPUT)
        receipt = json.loads(row.receipt)
        assert (receipt["input_tokens"], receipt["output_tokens"]) == (inputs, outputs)
        assert receipt["actual_minor"] == 0
        settled += inputs + outputs
    assert settled == totals["tokens"] == stats["tokens"]
    assert stats["settled"] == totals["settled"] == sent
    assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    assert service.status(spec.mission_id)["usage"] == totals
    assert service.archive(spec.mission_id) == service.run(spec) == result
    assert len(env["sent"]) == len(observed) == sent
    assert _intents(env["engine"]) == intents
    return archive, observed


@pytest.fixture(scope="module")
def measured_round(tmp_path_factory):
    # Measure the exact two message bodies in a separate SQLite mission. Do not use
    # the implementation's reservation formula to decide what should be affordable.
    with pytest.MonkeyPatch.context() as patch:
        archive, observed = _run(tmp_path_factory.mktemp("measure"), patch, 9000, calls=2)
    assert [r.role for r, *_ in observed] == ["A01", "A00"]
    return archive, tuple(size for _, size, *_ in observed)


@pytest.mark.parametrize("field", ["request_hash", "input_limit", "output_limit", "output_cap"])
def test_v33_t19_replay_checks_original_authorization(measured_round, field):
    archive, _ = measured_round
    changed = deepcopy(archive)
    usage = changed["role_calls"][0]["usage"]
    if field == "request_hash":
        usage[field] = "a" * 64
    else:
        usage[field] += 1
    if field == "output_cap":
        # Keep the reconstructed allowance and totals consistent with the forgery.
        usage["reserved_units"] += 1
        changed["exploration"]["stats"]["reserved_units"] += 1
    t19.reject(changed)


def _local_stop(archive, role):
    assert archive["terminal_status"] == "FAILED" and archive["reason"] == "BUDGET_EXHAUSTED"
    last = archive["role_calls"][-1]
    assert last["role"] == role and last["error_code"] == "BUDGET_EXHAUSTED"
    assert last["usage"]["state"] == "LOCAL_DENIAL"
    assert last["usage"]["reserved_units"] == 0 and last["usage"]["sent"] is False
    assert last["usage"]["receipt"] is None and last["decision"] is None


@pytest.mark.parametrize("inputs", [8, 892, 893], ids=["low", "exact", "over"])
def test_v33_t19_900_cannot_authorize_first_send(tmp_path, monkeypatch, inputs):
    archive, observed = _run(tmp_path, monkeypatch, 900, first=(inputs, 8))
    assert observed == []
    _local_stop(archive, "A01")
    assert archive["exploration"]["stats"]["reservations"] == 0
    changed = deepcopy(archive)
    changed["limits"]["tokens_per_round"] = 9000
    t19.reject(changed)


@pytest.mark.parametrize("case", ["exact", "short", "low", "over"])
def test_v33_t19_settled_and_next_bound(tmp_path, monkeypatch, measured_round, case):
    _, message_bytes = measured_round
    a, b = message_bytes
    first_bound, next_bound = a + _OUTPUT, b + _OUTPUT
    limit = first_bound + (next_bound - 1 if case == "short" else 0)
    # In the low case the first settlement leaves *exactly* the A00 allowance.
    first = (a - b - 8, 8) if case == "low" else (a + int(case == "over"), _OUTPUT)
    second = (b, _OUTPUT) if case == "low" else (8, 8)
    archive, observed = _run(tmp_path, monkeypatch, limit, first=first, second=second)
    assert [r.role for r, *_ in observed] == (["A01", "A00"] if case == "low" else ["A01"])
    calls = archive["role_calls"]
    for i, (request, size, *_) in enumerate(observed):
        assert size == message_bytes[i]
        assert (request.max_input_tokens, request.max_output_tokens) == (size, _OUTPUT)
        assert calls[i]["usage"]["reserved_units"] == size + _OUTPUT
        assert calls[i]["usage"]["intent_key"] == request.intent_key
    stats = archive["exploration"]["stats"]
    assert stats["pending_units"] == 0 and stats["overrun_tokens"] == int(case == "over")
    if case == "over":
        assert stats["tokens"] == limit + 1
        assert archive["terminal_status"] == "FAILED" and archive["reason"] == "ROLE_REJECTED"
        (rejected,) = calls
        assert rejected["error_code"] == "TOKEN_BOUND_EXCEEDED"
        assert rejected["status"] == "REJECTED" and rejected["usage"]["state"] == "SETTLED"
        assert rejected["decision"] is rejected["call_ref"] is None
        assert rejected["usage"]["receipt"]["input_tokens"] == a + 1
        changed = deepcopy(archive)
        changed["role_calls"][0]["usage"]["receipt"]["input_tokens"] = a
        for field in ("input_tokens", "tokens"):
            changed["exploration"]["stats"][field] -= 1
        t19.reject(changed)
    elif case == "low":
        assert stats["reserved_units"] == first_bound + next_bound > limit
        assert stats["accepted_calls"] == 2 and stats["tokens"] == sum(first) + sum(second) == limit
        _local_stop(archive, "A02")
        changed = deepcopy(archive)
        changed["limits"]["tokens_per_round"] -= 1
        t19.reject(changed)
    else:
        _local_stop(archive, "A00")
        assert stats["tokens"] == first_bound
        assert limit - stats["tokens"] == (0 if case == "exact" else next_bound - 1)
        changed = deepcopy(archive)
        changed["limits"]["tokens_per_round"] = first_bound + next_bound
        t19.reject(changed)
    changed = deepcopy(archive)
    changed["role_calls"][0]["usage"]["reserved_units"] -= 1
    changed["exploration"]["stats"]["reserved_units"] -= 1
    t19.reject(changed)


@pytest.mark.parametrize("allowed", [0, 1])
def test_v33_t19_gateway_keeps_original_bound(tmp_path, monkeypatch, allowed):
    cap = (allowed + 1) * (_INPUT + _OUTPUT) - 1
    archive, observed = _run(tmp_path, monkeypatch, 9000, gate_tokens=cap)
    assert len(observed) == allowed
    last = archive["role_calls"][-1]
    assert last["error_code"] == "BUDGET_EXHAUSTED"
    assert last["usage"]["reserved"] is True and last["usage"]["sent"] is False
    assert archive["exploration"]["stats"]["local_denials"] == 0


def test_v33_t19_concurrent_reservations_count_rejected_settlement_and_pending(tmp_path):
    _, spec, host = t19.build(tmp_path, "race")
    limits = replace(spec.limits, tokens_per_round=1700)
    control = host.control
    options = {
        "mission_id": spec.mission_id,
        "limits": limits,
        "fence": control.snapshot().fencing_token,
    }

    def request(name):
        return RoleRequestV2(spec.mission_id, 1, name, name, AgentId.A01, context={})

    adapter = MockResearchRolesV2(
        control,
        **options,
        mock=lambda *_: Fixture(Outcome.RESPONSE, "invalid-role", "{}", Usage(8, 8)),
    )
    with pytest.raises(ResearchRoleV2Rejected):
        adapter.invoke(request("parsed"))
    (row,) = read_role_calls(control, spec.mission_id)
    assert row["status"] == "REJECTED" and row["transport"]["state"] == "SETTLED"

    def reserve(name, units):
        req = request(name)
        V2CallLedger(control, **options).reserve(
            round_no=1,
            call_id=name,
            task_id=name,
            role=req.role,
            model="aqs-mock-v2",
            model_source="MOCK",
            request_digest=req.digest,
            prompt_digest=messages_digest(messages_for(req)),
            reserved_units=units,
        )

    # Only one writer fits. Omitting either the 16 already settled or the
    # outstanding claim lets both through. Retaining the old claim denies both.
    reserve("pending", limits.tokens_per_round - 32)
    barrier = Barrier(2, timeout=10)

    def contend(name):
        barrier.wait()
        try:
            reserve(name, 16)
        except RoleBudgetExhausted:
            return None
        return name

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [name for name in pool.map(contend, ("left", "right")) if name]
    (winner,) = winners
    rows = read_role_calls(control, spec.mission_id)
    assert {r["call_id"] for r in rows if r["status"] == "RESERVED"} == {"pending", winner}
