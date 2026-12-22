"""End-to-end T19 contract over the real MissionService and frozen round verifier."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from poc.research import autonomous_mission as mission
from poc.research.mission_service import MissionService
from scripts.run_autonomous_research import _v2_mock

from . import test_v33_mission_e2e as e2e

CLOSE = [10, 12, 13, 11, 9, 10, 12, 10, 9, 10, 11, 12]
VOLUME = [100, 90, 80, 120, 100, 110, 120, 95, 90, 80, 70, 75]


def build(
    tmp,
    name,
    *,
    count=1,
    cap=3,
    compute=12,
    close=CLOSE,
    volume=VOLUME,
    mock=_v2_mock,
    shared=None,
    auto=False,
    rounds=1,
    future=20,
    calls=12,
    short=False,
):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(e2e, "_TMP", tmp)
        env = e2e._env(
            name, evaluation_config=not short, mission_id=name, calls=calls, rounds=rounds
        )
    symbols = tuple(f"{i + 1:06}" for i in range(count))
    host = env["host"]
    if rounds == 2:
        start = host.calendar[0]
        host = replace(host, calendar=tuple(start + timedelta(days=i) for i in range(48)))
    for i, symbol in enumerate(symbols):
        rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
        for j, day in enumerate(host.calendar):
            k = j % 24
            p = (close[k] + i if i == 0 or i >= 3 else 10 + (3 - i) * k) if k < 12 else future + k
            if i == 5 and k == 11:
                p = 14
            vol = volume[k] if k < 12 else 50 + k
            rows.append(f"{day.date()},{symbol},{p},{p},{p},{p},{vol}")
        (host.root / f"{symbol}.csv").write_text("\n".join(rows) + "\n", encoding="utf8")
    host = replace(
        host, symbols=symbols, v2_mock=mock, memory_database=shared or host.memory_database
    )
    if not auto:
        host = replace(host, explore=True)
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    spec = replace(
        env["spec"],
        limits=replace(env["spec"].limits, candidate_count=cap, max_compute_runs=compute),
    )
    return service, spec, host


def execute(*args, **kwargs):
    service, spec, _ = build(*args, **kwargs)
    result = service.run(spec)
    (entry,) = result["archives"]
    a = entry["archive"]
    assert mission.replay_frozen_round(a)["digest"] == a["replay"]["digest"]
    assert service.run(spec)["archives"][0]["digest"] == entry["digest"]
    return a


def reject(a):
    a["replay"]["digest"] = mission._frozen_replay_digest(a)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(a)


def test_v33_t19_pool_is_not_nomination_limit(tmp_path):
    svc, spec, _ = build(tmp_path, "expanded", count=6, auto=True)
    plan = svc.plan(spec)
    assert plan["state"] == "PLANNED", plan
    assert plan["plan"]["scan_ceiling"] == 6 and plan["plan"]["candidate_ceiling"] == 3
    a = svc.run(spec)["archives"][0]["archive"]
    screen = a["exploration"]["screening"]
    assert len(screen["pool"]) == 6 and len(screen["selected"]) == 3
    assert [c["symbol"] for c in a["role_calls"][0]["context"]["candidates"]] == screen["selected"]
    assert [c["symbol"] for c in a["role_calls"][1]["context"]["opportunities"]] == screen[
        "selected"
    ]
    assert "000006" in screen["selected"]
    assert a["terminal_status"] == "BACKTESTED"
    assert a["exploration"]["stats"]["pool"] == 6
    assert a["exploration"]["stats"]["not_nominated"] == 3
    assert mission.replay_frozen_round(a)["digest"] == a["replay"]["digest"]
    too_large, limits, _ = build(tmp_path, "outside", count=17, auto=True)
    assert too_large.plan(limits)["state"] == "BLOCKED"


def test_v33_t19_freezes_paired_behavior_before_oos(tmp_path):
    a = execute(tmp_path, "test")
    b = execute(tmp_path, "other", future=1000)
    x = a["exploration"]
    assert x["screening"] == b["exploration"]["screening"]
    assert x["ranking"] == b["exploration"]["ranking"]
    assert a["decision"] == b["decision"]
    probe = x["comparison"]
    assert probe == b["exploration"]["comparison"]
    assert probe["spec"] == a["strategy"]["spec"] and probe["changed"] and probe["novel_logic"]
    assert probe["candidate"] != probe["baseline"]
    assert any(
        l["units"] != r["units"] for l, r in zip(probe["candidate"], probe["baseline"], strict=True)
    )
    assert x["stats"]["new_logic"] == 1 and x["stats"]["compute_runs"] == 3
    assert x["stats"]["calls"] == 5 and x["stats"]["cost_minor"] == 0
    for node in range(6):
        wrong = deepcopy(a)
        wrong["nodes"][node]["summary"] = "MISMATCH"
        reject(wrong)
    for field in x:
        changed = deepcopy(a)
        del changed["exploration"][field]
        reject(changed)
    for field in ("comparison", "ranking", "screening", "stats"):
        changed = deepcopy(a)
        changed["exploration"][field] = {}
        reject(changed)


def test_v33_t19_counterexamples_change_choice(tmp_path):
    a = execute(tmp_path, "fresh")
    b = execute(
        tmp_path, "negative", close=[10, 11, 9, 10, 8, 9, 7, 8, 6, 7, 5, 6], volume=[90, 100] * 6
    )
    assert a["decision"]["action"] == "NEW_TOPIC"
    assert b["decision"]["action"] == "NO_OP"
    assert b["exploration"]["ranking"][0]["counterexamples"]
    assert b["exploration"]["stats"]["stop_reason"] == "FACTOR_FAILED"
    assert b["exploration"]["stats"]["compute_runs"] == 0
    assert [c["role"] for c in b["role_calls"]] == ["A01", "A00"]
    assert not b["evaluation"]


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"compute": 2}, "BUDGET_EXHAUSTED"),
        ({"calls": 2}, "BUDGET_EXHAUSTED"),
        ({"short": True}, "INSUFFICIENT_HISTORY"),
        ({"volume": [100] * 12}, "NO_SIGNAL"),
    ],
)
def test_v33_t19_stop_reasons(tmp_path, options, reason):
    a = execute(tmp_path, "stop", **options)
    stats = a["exploration"]["stats"]
    assert stats["stop_reason"] == reason
    if options.get("calls"):
        assert stats["calls"] == 2 and stats["local_denials"] == 1
        assert stats["requests"] == 3
    assert stats["compute_runs"] == stats["new_logic"] == 0
    assert not a["evaluation"] and not any(c["role"] in ("A04", "A09") for c in a["role_calls"])


def test_v33_t19_shared_subject_and_new_evidence(tmp_path):
    shared = tmp_path / "research.db"
    first = execute(tmp_path, "first", shared=shared)
    repeat = execute(tmp_path, "repeat", shared=shared)
    assert repeat["reason"] == "NO_NEW_EVIDENCE"
    assert not repeat["evaluation"] and repeat["exploration"]["stats"]["compute_runs"] == 0
    changed = execute(tmp_path, "changed", shared=shared, close=[11, *CLOSE[1:]])
    x = changed["exploration"]
    assert x["stats"]["retests"] == 1 and not x["stats"]["new_logic"]
    assert x["prior"]["evidence_digest"] == first["lineage_binding"]["evidence_digest"]
    assert x["prior"]["execution_id"] == first["lineage_binding"]["execution_id"]
    assert x["prior"]["evidence_digest"] != changed["lineage_binding"]["evidence_digest"]
    assert changed["decision"]["action"] == "REPLICATE"


def test_v33_t19_capability_is_inert(tmp_path):
    def unknown(request, messages):
        reply = _v2_mock(request, messages)
        if request.role.value == "A04":
            spec = json.loads(reply.summary)
            spec["entry"] = ["gt", ["median", ["field", "close"], 2], ["field", "close"]]
            return replace(reply, summary=e2e._raw(spec))
        return reply

    a = execute(tmp_path, "missing", mock=unknown, rounds=2)
    assert a["failure_codes"] == ["UNKNOWN_OPERATOR"]
    inquiry = a["exploration"]["capability_request"]
    assert inquiry["operator"] == "median" and inquiry["status"] == "REQUEST_ONLY"
    assert inquiry["positive_test"] and inquiry["negative_test"] and inquiry["failure_condition"]
    assert (
        not a["evaluation"] and not a["strategy"] and not a["exploration"]["stats"]["compute_runs"]
    )


def variant(kind):
    def mock(request, messages):
        reply = _v2_mock(request, messages)
        body = json.loads(reply.summary)
        if request.role.value == "A02":
            body["mechanism"] = "Joint confirmation " + kind
        if request.role.value == "A04":
            if kind == "alias":
                _, price, volume = body["entry"]
                body["entry"] = ["and", volume, ["lt", price[2], price[1]]]
            elif kind == "similar":
                body["entry"][1][0] = "ge"
            elif kind == "forbidden":
                body["entry"][1][1] = ["field", "low"]
            elif kind == "tuning":
                body["sizing"]["value"] = 4900
            elif kind == "insufficient":
                body["entry"][1][2][-1] = 16
        return replace(reply, summary=e2e._raw(body))

    return mock


def test_v33_t19_scientific_identity_and_tuning(tmp_path):
    db = tmp_path / "shared.db"
    a = execute(tmp_path, "original", shared=db)
    b = execute(tmp_path, "alias", shared=db, mock=variant("alias"))
    assert b["reason"] == "DUPLICATE_LOGIC"
    assert not b["evaluation"] and not b["exploration"]["stats"]["compute_runs"]
    proof = b["exploration"]["comparison"]
    assert proof["source"]["execution_id"] == a["lineage_binding"]["execution_id"]
    bad = deepcopy(b)
    del bad["exploration"]["comparison"]["source"]
    reject(bad)
    c = execute(tmp_path, "tuning", shared=db, mock=variant("tuning"))
    assert c["evaluation"] and not c["exploration"]["stats"]["new_logic"]
    assert c["exploration"]["stats"]["paired_runs"] == 2
    d = execute(tmp_path, "similar", shared=db, mock=variant("similar"))
    result = d["exploration"]["comparison"]
    assert d["evaluation"] and not d["exploration"]["stats"]["new_logic"]
    assert result["peer"]["behavior_similarity"] == 1
    assert result["peer"]["execution_id"] == a["lineage_binding"]["execution_id"]
    changed = deepcopy(d)
    peer = changed["exploration"]["comparison"]["peer"]
    source = peer["source"]
    peer["execution_id"] = source["execution_id"] = "f" * 64
    del source["digest"]
    source["digest"] = mission.discovery.digest(source)
    reject(changed)
    assert result["priority_after"] < result["priority_before"]


def test_v33_t19_unavailable_training_arm(tmp_path):
    a = execute(tmp_path, "warm", mock=variant("insufficient"))
    assert a["reason"] == "INSUFFICIENT_HISTORY"
    assert a["exploration"]["stats"]["compute_runs"] == 2
    assert not a["evaluation"]


def test_v33_t19_explicit_abstain(tmp_path):
    def decline(request, messages):
        reply = _v2_mock(request, messages)
        if request.role.value == "A00":
            body = json.loads(reply.summary)
            body["rejected_reasons"][body["selected_ref"]] = {
                "code": "HIGHER_COST",
                "detail": "Defer",
            }
            body.update(action="STOP", selected_ref=None)
            return replace(reply, summary=e2e._raw(body))
        return reply

    a = execute(tmp_path, "abstain", mock=decline, rounds=2)
    assert a["reason"] == "A00_STOP"
    assert a["exploration"]["stats"]["stop_reason"] == "VOLUNTARY_ABSTENTION"
    assert len(a["role_calls"]) == 2 and not a["evaluation"]


@pytest.mark.parametrize("compute", [5, 8])
def test_v33_t19_budget_carries_over_rounds(tmp_path, compute):
    svc, spec, _ = build(tmp_path, "twice", rounds=2, compute=compute, count=6)
    output = svc.run(spec)
    a, b = [x["archive"] for x in output["archives"]]
    assert a["evaluation"] and b["exploration"]["spent_before"] == 3
    if compute == 5:
        assert b["reason"] == "BUDGET_EXHAUSTED"
        assert not b["exploration"]["stats"]["compute_runs"]
    else:
        assert b["evaluation"] and b["exploration"]["stats"]["compute_runs"] == 3
    mission.replay_frozen_round(b, parent=a)


def test_v33_t19_all_declined_and_pool_coverage(tmp_path):
    a = execute(tmp_path, "all-flat", count=6, volume=[100] * 12)
    assert a["reason"] == "A00_NO_OP"
    assert a["exploration"]["stats"]["declined"] == 3
    assert len(a["role_calls"]) == 2
    svc, spec, host = build(tmp_path, "empty", count=1)
    (host.root / "000001.csv").rename(host.root / "excluded.csv")
    a = svc.run(spec)["archives"][0]["archive"]
    assert a["reason"] == "NO_OPPORTUNITY"
    assert a["exploration"]["stats"]["not_nominated"] == 1
    mission.replay_frozen_round(a)
    changed = deepcopy(a)
    changed["schema"] = mission.ARCHIVE_SCHEMA
    del changed["exploration"]
    reject(changed)


def test_v33_t19_training_scope_rejection_can_replay(tmp_path):
    a = execute(tmp_path, "forbidden", mock=variant("forbidden"))
    assert a["reason"] == "STRATEGY_REJECTED"
    assert a["failure_codes"] == ["FEATURE_NOT_PERMITTED"]
    assert a["role_calls"][-1]["status"] == "SETTLED"
    assert a["exploration"]["stats"]["compute_runs"] == 0
    assert a["exploration"]["comparison"] is None


def test_v33_t19_retest_keeps_parameters(tmp_path):
    svc, spec, _ = build(tmp_path, "replicate", rounds=2)
    out = svc.run(spec)
    a, b = [r["archive"] for r in out["archives"]]
    assert b["decision"]["action"] == "REPLICATE"
    assert b["strategy"]["spec"] == a["strategy"]["spec"]
    assert b["exploration"]["stats"]["retests"] == 1
    assert b["exploration"]["stats"]["retest_reason"] == "NEW_TRAINING_EVIDENCE"
    mission.replay_frozen_round(b, parent=a)


def test_v33_t19_abstain_after_loss(tmp_path):
    svc, spec, host = build(tmp_path, "adverse", rounds=2, count=6)
    for path in host.root.glob("*.csv"):
        lines = path.read_text(encoding="utf8").splitlines()
        for start, prices in [
            (13, [20, 21, 24, 22, 18, 15, 12, 11, 10, 9]),
            (24, [10, 11, 9, 10, 8, 9, 7, 8, 6, 7, 5, 6]),
        ]:
            for j, price in enumerate(prices):
                date, symbol, *_, vol = lines[start + j + 1].split(",")
                if start == 24:
                    vol = [90, 100][j % 2]
                lines[start + j + 1] = f"{date},{symbol},{price},{price},{price},{price},{vol}"
        path.write_text("\n".join(lines) + "\n", encoding="utf8")
    a, b = [r["archive"] for r in svc.run(spec)["archives"]]
    assert a["reason"] == "BACKTEST_LOSS" and b["reason"] == "A00_NO_OP"
    assert b["exploration"]["stats"]["stop_reason"] == "FACTOR_FAILED"
    assert not b["evaluation"] and len(b["role_calls"]) == 2
    mission.replay_frozen_round(b, parent=a)


def test_v33_t19_same_structure_on_another_authorized_symbol_is_retest(tmp_path):
    svc, spec, host = build(tmp_path, "rotate", count=3, rounds=2)
    src = (host.root / "000001.csv").read_text(encoding="utf8")
    for symbol in host.symbols[1:]:
        (host.root / (symbol + ".csv")).write_text(src.replace("000001", symbol), encoding="utf8")
    a, b = [r["archive"] for r in svc.run(spec)["archives"]]
    assert a["decision"]["selected_ref"] != b["decision"]["selected_ref"]
    assert a["strategy"]["spec"] == b["strategy"]["spec"]
    x = b["exploration"]
    assert not x["stats"]["new_logic"] and x["stats"]["retests"] == 1
    assert x["comparison"]["peer"] is None
    assert (
        x["comparison"]["structure_source"]["execution_id"] == a["lineage_binding"]["execution_id"]
    )
    assert x["prior"] is None
    mission.replay_frozen_round(b, parent=a)
    for key, value in [
        ("execution_id", "a" * 64),
        ("symbol", "000003"),
        ("result", "PARAMETER_ONLY"),
    ]:
        changed = deepcopy(b)
        comparison = changed["exploration"]["comparison"]
        previous = comparison["structure_source"]
        previous[key] = value
        del previous["digest"]
        previous["digest"] = mission.discovery.digest(previous)
        node = changed["nodes"][5]
        node["summary"] = mission.discovery.strategy_summary(
            "STRATEGY_SPEC_V2:" + node["result_digest"][:12], comparison
        )
        changed["replay"]["digest"] = mission._frozen_replay_digest(changed)
        with pytest.raises(ValueError, match="training receipt"):
            mission.replay_frozen_round(changed, parent=a)
