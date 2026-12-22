"""MissionService rejects unauthorized topic substitutions and ineffective revisions."""

from __future__ import annotations

from dataclasses import replace

import pytest

from poc.research.autonomous_mission import replay_frozen_round
from poc.research.mission_service import MissionService

from . import test_v33_mission_e2e as e2e


def _multi(monkeypatch, name, *, selection="000002", reverse=False, mode="MOCK", rounds=1):
    env = e2e._env(name, mode=mode, rounds=rounds, monkeypatch=monkeypatch)
    host = env["host"]
    for symbol, volume in (("000002", 90), ("000003", 80)):
        prices = e2e._LOSS_PRICES if symbol == "000002" else tuple(range(90, 130))
        rows = [
            f"{d.date()},{symbol},{p},{p},{p},{p},{volume}\n"
            for d, p in zip(host.calendar, prices, strict=True)
        ]
        (host.root / f"{symbol}.csv").write_text(
            "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + "".join(rows), encoding="utf-8"
        )
    symbols = ("000001", "000002", "000003")
    host = replace(host, symbols=symbols[::-1] if reverse else symbols)
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    spec = replace(env["spec"], limits=replace(env["spec"].limits, candidate_count=3))
    base = e2e._role_body

    def body(variant, role, refs, context):
        if role == "A01" and "candidates" in context:
            nominations = []
            for item in context["candidates"]:
                nominations.append(
                    {
                        "topic_ref": item["topic_ref"],
                        "evidence_ref": item["snapshot_refs"][-1],
                        "feature": "volume_lots",
                        "fact": "Volume observed",
                    }
                )
            return {"opportunities": nominations}
        if role == "A00" and not context.get("parent_ref"):
            decision = base(variant, role, refs, context)
            topics = [r for r in refs if r.startswith("TOPIC-")]
            chosen = "TOPIC-" + selection if selection else None
            decision.update(
                action="NEW_TOPIC" if chosen else "NO_OP",
                selected_ref=chosen,
                alternatives=topics,
                rejected_reasons={
                    t: {"code": "LOWER_NOVELTY", "detail": "Weaker evidence"}
                    for t in topics
                    if t != chosen
                },
            )
            return decision
        return base(variant, role, refs, context)

    monkeypatch.setattr(e2e, "_role_body", body)
    return env, service.run(spec)


@pytest.mark.parametrize(
    ("symbol", "reverse", "mode"),
    [("000002", False, "MOCK"), ("000003", True, "MOCK"), ("000002", True, "TEST_TRANSPORT")],
)
def test_multi_candidate_mission(monkeypatch, symbol, reverse, mode):
    env, result = _multi(monkeypatch, symbol + mode, selection=symbol, reverse=reverse, mode=mode)
    a = result["archives"][0]["archive"]
    assert result["state"] == "COMPLETED", a
    a01, a00, a02, a04, _ = a["role_calls"]
    assert len(a01["context"]["candidates"]) == len(a00["context"]["opportunities"]) == 3
    assert len(a["decision"]["rejected_reasons"]) == 2
    assert a01["context"]["candidates"][0]["symbol"] == "000001"
    assert a02["context"]["symbol"] == a04["context"]["symbol"] == symbol
    train = a["train_data"]
    assert train["symbol"] == symbol
    assert sorted(train["snapshot_refs"]) == a["protocol"]["snapshot_ids"]
    assert train["snapshot_refs"] == next(
        item["snapshot_refs"] for item in a01["context"]["candidates"] if item["symbol"] == symbol
    )
    assert a["evaluation"]["bars"][0]["volume_lots"] == (90 if symbol == "000002" else 80)
    before = len(env["seen"]), len(env["sent"])
    assert replay_frozen_round(a)["digest"] == a["replay"]["digest"]
    assert before == (len(env["seen"]), len(env["sent"]))


@pytest.mark.parametrize("selection", [None, "999999"])
def test_reject_all_or_unknown(monkeypatch, selection):
    _, result = _multi(monkeypatch, f"reject-{selection}", selection=selection)
    a = result["archives"][0]["archive"]
    assert a["evaluation"] is None
    if selection:
        assert a["terminal_status"] == "FAILED"
    else:
        assert a["terminal_status"] == "NO_OP"
        assert len(a["decision"]["rejected_reasons"]) == 3


def test_effective_revision_same_training_probe(monkeypatch):
    env = e2e._env("revised", rounds=2, prices=e2e._LOSS_PRICES, monkeypatch=monkeypatch)
    result = env["service"].run(env["spec"])
    first, second = (entry["archive"] for entry in result["archives"])
    assert first["feedback"]["reason"] == "BACKTEST_LOSS"
    assert second["terminal_status"] == "BACKTESTED"
    assert first["strategy"]["spec_digest"] != second["strategy"]["spec_digest"]
    assert first["window"]["oos"][-1] < second["window"]["train"][0]
    assert first["window"]["oos"][-1] < second["window"]["oos"][0]
    a04 = next(c for c in second["role_calls"] if c["role"] == "A04")
    assert a04["context"]["hypothesis"] == second["hypothesis"]
    assert a04["context"]["parent_spec"] == first["strategy"]["spec"]
    assert a04["context"]["parent_hypothesis"] == first["hypothesis"]
    assert a04["context"]["parent_version"] == first["strategy"]["version"]
    before = len(env["seen"])
    for archive in first, second:
        assert replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    assert len(env["seen"]) == before and not env["sent"]


def test_ineffective_revision_stops_before_oos(monkeypatch):
    original = e2e._role_body

    def same(variant, role, refs, context):
        if role == "A04":
            return original("normal", role, refs, {})
        return original(variant, role, refs, context)

    monkeypatch.setattr(e2e, "_role_body", same)
    env = e2e._env("same", rounds=2, prices=e2e._LOSS_PRICES)
    result = env["service"].run(env["spec"])
    first, second = (entry["archive"] for entry in result["archives"])
    assert first["feedback"]["reason"] == "BACKTEST_LOSS"
    assert first["hypothesis"]["holding"] != second["hypothesis"]["holding"]
    assert second["reason"] == "INEFFECTIVE_REVISION"
    assert second["evaluation"] is None
    assert second["candidate"] is None
    assert [c["role"] for c in second["role_calls"]] == ["A01", "A00", "A02", "A04"]


def test_oos_does_not_influence_revision():
    changed = list(e2e._LOSS_PRICES)
    changed[12:15] = [22, 24, 26]
    records = []
    for suffix, prices in (("fall", e2e._LOSS_PRICES), ("rise", changed)):
        env = e2e._env("heldout-" + suffix, rounds=2, prices=prices)
        archives = env["service"].run(env["spec"])["archives"]
        records.append(archives[1]["archive"])
    a, b = records
    assert a["hypothesis"] == b["hypothesis"]
    assert a["strategy"]["spec_digest"] == b["strategy"]["spec_digest"]
    assert a["evaluation"]["bars"] != b["evaluation"]["bars"]
    assert a["evaluation"]["summary"] != b["evaluation"]["summary"]


def test_no_compute_budget_for_probe():
    env = e2e._env("compute-ceiling", rounds=2, prices=e2e._LOSS_PRICES)
    spec = replace(env["spec"], limits=replace(env["spec"].limits, max_compute_runs=2))
    result = env["service"].run(spec)
    second = result["archives"][1]["archive"]
    assert second["reason"] == "BUDGET_EXHAUSTED"
    assert second["evaluation"] is None and second["candidate"] is None


def test_cli_revises_on_actual_loss_once(tmp_path, monkeypatch):
    import json
    import sqlite3

    from scripts.run_autonomous_research import _V2_CALENDAR

    from .test_v33_mission_cli import _v2_spec, cli

    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    spec = _v2_spec(tmp_path / "mission.json")
    workspace = tmp_path / "cli"
    data = workspace / "data"
    data.mkdir(parents=True)
    symbol = "000003"
    prices = [12 + i for i in range(len(_V2_CALENDAR))]
    prices[13:23] = list(range(25, 15, -1))
    rows = [
        f"{d.date()},{symbol},{p},{p},{p},{p},100\n"
        for d, p in zip(_V2_CALENDAR, prices, strict=True)
    ]
    (data / f"{symbol}.csv").write_text(
        "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + "".join(rows), encoding="utf-8"
    )
    ran = cli(
        "run",
        "--spec",
        str(spec),
        "--pipeline",
        "AUTONOMOUS_V2",
        "--workspace",
        str(workspace),
        "--mock",
    )
    assert ran.returncode == 0, ran.stderr
    with sqlite3.connect(workspace / "tasks.db") as conn:
        archives = [
            json.loads(row[0]) for row in conn.execute("SELECT payload FROM aqs_lab_archives")
        ]
    first, second = sorted(archives, key=lambda a: a["round_no"])
    assert first["reason"] == "BACKTEST_LOSS"
    assert len(first["decision"]["rejected_reasons"]) == 2
    assert first["train_data"]["symbol"] == second["train_data"]["symbol"] == symbol
    assert second["decision"]["action"] == "CHANGE_METHOD"
    assert first["strategy"]["spec_digest"] != second["strategy"]["spec_digest"]
    assert second["terminal_status"] == "BACKTESTED"
    assert second["window"]["train"][0] > first["window"]["oos"][-1]
    for a in archives:
        assert replay_frozen_round(a)["digest"] == a["replay"]["digest"]


def test_review_lot_masked_revision_stops_before_oos(monkeypatch):
    original = e2e._role_body

    def masked(variant, role, refs, context):
        if role == "A04":
            proposal = original("normal", role, refs, {})
            if context["action"] == "CHANGE_METHOD":
                proposal["sizing"]["value"] += 1
            return proposal
        return original(variant, role, refs, context)

    monkeypatch.setattr(e2e, "_role_body", masked)
    prices = list(e2e._LOSS_PRICES)
    prices[8:11] = [10, 10, 10]
    env = e2e._env("masked", rounds=2, prices=prices)
    result = env["service"].run(env["spec"])
    first, second = (entry["archive"] for entry in result["archives"])
    assert first["feedback"]["reason"] == "BACKTEST_LOSS"
    probe = second["revision_probe"]
    assert probe["parent_spec_digest"] != probe["spec_digest"]
    assert probe["parent"][0]["target"] != probe["revision"][0]["target"]
    assert not probe["changed"]
    assert second["reason"] == "INEFFECTIVE_REVISION"
    assert second["evaluation"] is None and second["snapshot_manifests"]["oos"] == []
    assert replay_frozen_round(second, parent=first)["parent_check"] == "VERIFIED"
