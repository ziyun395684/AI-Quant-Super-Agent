"""T19-01: compare frozen usage to independent dispatch and SQLite receipts."""

import json
from copy import deepcopy
from dataclasses import replace

import pytest
from sqlalchemy import inspect

from poc.model_gateway.offline import Usage
from poc.model_gateway.research_roles_v2 import read_role_calls
from poc.research.autonomous_mission import replay_frozen_round
from poc.research.mission_service import MissionService
from scripts.run_autonomous_research import _v2_mock

from . import test_v33_mission_e2e as e2e
from . import test_v33_opportunities as t19


def _run(tmp_path, monkeypatch, case):
    monkeypatch.setattr(e2e, "_TMP", tmp_path)
    env = e2e._env(
        case,
        mission_id=case,
        variant="invalid_strategy_round1" if case == "parse" else "normal",
        mode="TEST_TRANSPORT",
        evaluation_config=True,
        monkeypatch=monkeypatch,
        calls=2 if case == "local" else 12,
        tokens=1 if case == "tokens" else 9000,
    )
    host = replace(env["host"], explore=True)
    gate = host.v2_call_gate
    if case == "gate":
        original = gate.policy
        monkeypatch.setattr(gate, "policy", lambda c, r: replace(original(c, r), max_calls=2))
    if case == "cancelled":
        original = gate.policy
        decisions = iter((True, False))
        monkeypatch.setattr(
            gate, "policy", lambda c, r: replace(original(c, r), allowed=next(decisions))
        )
    if case == "uncertain":
        fixture = gate.transport._fixture

        def timeout(request, payload):
            fixture(request, payload)
            raise TimeoutError

        monkeypatch.setattr(gate.transport, "_fixture", timeout)
    if case == "wire":
        fixture = gate.transport._fixture

        def bad_bytes(request, payload):
            fixture(request, payload)
            return b'{"value":"\xff"}', 8, 8

        monkeypatch.setattr(gate.transport, "_fixture", bad_bytes)
    if case == "ack":

        def fail_settle(conn, row):
            raise RuntimeError("injected ledger outage after the inbox commit")

        monkeypatch.setattr(gate, "_settle", fail_settle)
    if case == "lost-return":
        invoke = gate.invoke

        def lose_result(request, payload):
            invoke(request, payload)
            raise RuntimeError("lost return after settlement")

        monkeypatch.setattr(gate, "invoke", lose_result)
    rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
    for i, day in enumerate(host.calendar):
        price = t19.CLOSE[i] if i < 12 else 20 + i
        volume = t19.VOLUME[i] if i < 12 else 50 + i
        rows.append(f"{day.date()},000001,{price},{price},{price},{price},{volume}")
    (host.root / "000001.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    result = service.run(env["spec"])
    archive = result["archives"][0]["archive"]
    sent = len(env["sent"])
    assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    again = service.run(env["spec"])
    assert again["archives"] == result["archives"]
    assert len(env["sent"]) == sent
    with env["engine"].connect() as conn:
        # The first local refusal also rolls back creation of the empty table.
        reservations, units = (0, 0)
        if inspect(conn).has_table("aqs_v33_role_calls"):
            reservations, units = conn.exec_driver_sql(
                "SELECT COUNT(*), COALESCE(SUM(reserved_units),0) FROM aqs_v33_role_calls"
            ).one()
        ledger = conn.exec_driver_sql(
            "SELECT intent_key, receipt FROM aqs_model_call_intent WHERE state='SETTLED'"
        )
        receipts = {key: json.loads(receipt) for key, receipt in ledger}
    return archive, result["usage"], sent, reservations, units, receipts


@pytest.mark.parametrize(
    "case,requests,reserved,sends,settled,accepts",
    [
        ("ok", 5, 5, 5, 5, 5),
        ("gate", 3, 3, 2, 2, 2),
        ("parse", 4, 4, 4, 4, 3),
        ("local", 3, 2, 2, 2, 2),
        ("tokens", 1, 0, 0, 0, 0),
        ("cancelled", 1, 1, 0, 0, 0),
        ("uncertain", 1, 1, 1, 0, 0),
        ("wire", 1, 1, 1, 1, 0),
        ("ack", 1, 1, 1, 0, 0),
        ("lost-return", 1, 1, 1, 1, 0),
    ],
)
def test_v33_t19_usage(tmp_path, monkeypatch, case, requests, reserved, sends, settled, accepts):
    a, totals, sent, count, units, receipts = _run(tmp_path, monkeypatch, case)
    calls = a["role_calls"]
    stats = a["exploration"]["stats"]
    assert stats["requests"] == len(calls) == requests
    assert stats["calls"] == sent == sends
    assert (
        stats["tokens"]
        == sum(r["input_tokens"] + r["output_tokens"] for r in receipts.values())
        == settled * 16
    )
    assert stats["reservations"] == count == reserved
    assert stats["reserved_units"] == units == totals["reserved_units"]
    assert stats["settled"] == len(receipts) == settled
    assert stats["accepted_calls"] == accepts
    assert stats["rejected_calls"] == requests - accepts
    assert stats["local_denials"] == requests - reserved
    assert totals["model_calls"] == sent
    assert stats["input_tokens"] == totals["input_tokens"] == settled * 8
    assert stats["output_tokens"] == totals["output_tokens"] == settled * 8
    assert stats["cost_minor"] == totals["cost_minor"] == 0
    for index, call in enumerate(calls):
        usage = call["usage"]
        assert usage["sent"] is (index < sent)
        assert usage["reserved"] is (index < reserved)
        assert usage["receipt"] == receipts.get(usage["intent_key"])
        if index >= accepts:
            assert call["status"] == "REJECTED" and call["error_code"]
            for field in (
                "decision",
                "input_tokens",
                "output_tokens",
                "response_digest",
                "call_ref",
            ):
                assert call[field] is None
    if case == "parse":
        assert a["failure_codes"] == ["UNKNOWN_OPERATOR"]
        assert calls[-1]["usage"]["receipt"]["output_tokens"] == 8
    if case == "wire":
        assert a["failure_codes"] == ["INVALID_JSON"]
        assert bytes.fromhex(calls[0]["raw_hex"]) == b'{"value":"\xff"}'
    if case == "ack":
        assert calls[0]["usage"]["state"] == "ACKNOWLEDGED"
        assert calls[0]["usage"]["receipt"] is None
    for field in ("requests", "calls", "tokens", "reserved_units", "settled", "accepted_calls"):
        changed = deepcopy(a)
        changed["exploration"]["stats"][field] += 1
        t19.reject(changed)
    for field in ("reserved", "sent"):
        wrong = deepcopy(a)
        wrong["role_calls"][-1]["usage"][field] = not calls[-1]["usage"][field]
        t19.reject(wrong)
    if case == "parse":
        for field in ("response_digest", "input_tokens", "actual_minor"):
            changed = deepcopy(a)
            receipt = changed["role_calls"][-1]["usage"]["receipt"]
            receipt[field] = "0" * 64 if field == "response_digest" else 1
            t19.reject(changed)
        wrong = deepcopy(a)
        wrong["role_calls"][-1]["input_tokens"] = 8
        t19.reject(wrong)


@pytest.mark.parametrize("valid", [False, True])
def test_v33_t19_mock_rejection(tmp_path, valid):
    def mock(request, messages):
        reply = _v2_mock(request, messages)
        if request.role.value == "A02":
            if valid:
                return replace(reply, summary="{}", usage=Usage(3, 2))
            return replace(reply, usage=Usage(8, 513))
        return reply

    a = t19.execute(tmp_path, "mock", mock=mock)
    failed = a["role_calls"][-1]
    assert failed["status"] == "REJECTED" and failed["role"] == "A02"
    assert failed["input_tokens"] is failed["call_ref"] is None
    stats = a["exploration"]["stats"]
    assert stats["tokens"] == 32 + (5 if valid else 0)
    assert stats["calls"] == 3
    assert stats["settled"] == (3 if valid else 2)
    assert (failed["usage"]["receipt"] is not None) is valid
    if not valid:
        assert failed["rejected_usage"]["output_tokens"] == 513


def test_v33_t19_legacy_ledger_keeps_unknown_transport(tmp_path):
    service, spec, host = t19.build(tmp_path, "upgrade")
    with host.control.engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE aqs_v33_role_calls (
                mission TEXT, round_no INTEGER, call_id TEXT, task_id TEXT, role TEXT,
                model TEXT, model_source TEXT, request_digest TEXT, prompt_digest TEXT,
                reserved_units INTEGER, status TEXT, response_digest TEXT, input_tokens INTEGER,
                output_tokens INTEGER, cost_minor INTEGER, call_ref TEXT, PRIMARY KEY(mission, call_id)
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO aqs_v33_role_calls (mission, round_no, call_id, status)
            VALUES ('legacy', 1, 'old', 'REJECTED')
        """)
    (old,) = read_role_calls(host.control, "legacy")
    assert old["transport"] is None
    assert "transport" not in {
        col["name"] for col in inspect(host.control.engine).get_columns("aqs_v33_role_calls")
    }
    archive = service.run(spec)["archives"][0]["archive"]
    assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    assert read_role_calls(host.control, "legacy") == [old]
    assert all(
        row["transport"]["state"] == "SETTLED"
        for row in read_role_calls(host.control, spec.mission_id)
    )
