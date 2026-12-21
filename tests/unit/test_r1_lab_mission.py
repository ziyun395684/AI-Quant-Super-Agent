import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.research.lab_mission import LabMission
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request
from poc.security.control import OperationBlocked, SafetyControl


@pytest.fixture
def lab(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.db'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
    running = control.recover(actor="test", reason="offline", human_confirmed=True)
    sessions = tuple(datetime(2026, 1, day, 15, tzinfo=SHANGHAI) for day in (5, 6, 7))
    root = tmp_path / "data"
    root.mkdir()
    for code, closes in (("000001", (10, 11, 12)), ("000002", (10, 9, 8))):
        rows = [f"{day.date()},{code},{p},{p},{p},{p},100\n" for day, p in zip(sessions, closes)]
        (root / f"{code}.csv").write_text(
            "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + "".join(rows), encoding="utf-8"
        )
    store = FrozenOHLCVStore(tmp_path / "bars.db")

    def mission(
        name,
        mock,
        *,
        symbols=("000002", "000001"),
        as_of=sessions[-1],
        oos_sessions=(),
        training_sessions=sessions,
        **options,
    ):
        return LabMission(
            journal,
            control,
            store,
            fence=running.fencing_token,
            mission_id=name,
            root=root,
            symbols=symbols,
            sessions=training_sessions,
            as_of=as_of,
            mock=mock,
            oos_sessions=oos_sessions,
            **options,
        )

    yield journal, control, mission, sessions
    engine.dispose()


def response(body):
    return Fixture(Outcome.RESPONSE, "review", json.dumps(body), Usage(5, 5))


def picker(symbol, *, seen=None):
    def mock(req, messages):
        if seen is not None:
            seen.append(req.role)
        if req.role is AgentId.A01:
            features = json.loads(messages[-1].content)
            return response(
                {"ref": next(ref for ref, values in features.items() if values[0] == symbol)}
            )
        assert json.loads(messages[-1].content)[0] == symbol
        return response({"decision": "SELECT", "ref": req.refs[0]})

    return mock


def test_offline_choice_and_dedupe_survive_reconstruction(lab, tmp_path):
    journal, _, mission, sessions = lab
    seen = []
    m1 = mission("m1", picker("000001", seen=seen))
    assert m1.start().status == "READY"
    first = m1.tick()
    assert first.status == "QUEUED"
    rebuilt = mission("m1", lambda *_: pytest.fail("duplicate mock call"))
    assert rebuilt.start() == rebuilt.status() == rebuilt.tick() == first
    assert seen == [AgentId.A01, AgentId.A00]
    pending = load_task_request(journal, first.task_id)
    assert pending.kind == "lab_hypothesis" and pending.source_message_id is None
    assert pending.payload["symbol"] == "000001" and "method" not in pending.payload
    assert pending.payload["keys"]["hypothesis_key"] is None
    assert pending.payload["selection"][0] == "r1-select"
    task = journal.load(first.task_id)
    claims = journal.transition(
        task.task_id, Command(Action.CLAIM, task.revision, task.updated_at, worker_id="A02")
    )
    failed = journal.transition(
        task.task_id, Command(Action.FAIL, claims.revision, claims.updated_at, lease=claims.lease)
    )
    final_claim = journal.transition(
        task.task_id, Command(Action.CLAIM, failed.revision, failed.ready_at, worker_id="A02")
    )
    journal.transition(
        task.task_id,
        Command(Action.FAIL, final_claim.revision, final_claim.updated_at, lease=final_claim.lease),
    )
    duplicate = mission("later", picker("000001"), as_of=sessions[-1] + timedelta(hours=1))
    duplicate.start()
    assert duplicate.tick().reason == "DUPLICATE_RESEARCH"
    different = mission("different", picker("000002"))
    different.start()
    second = different.tick()
    assert second.status == "QUEUED" and second.task_id != first.task_id
    assert "method" not in load_task_request(journal, second.task_id).payload
    assert len(journal.list_tasks()) == 2
    assert task.priority.name == "NEW_OPPORTUNITY"
    assert pending.payload["research_value"]["max_fixture_fee_ticks"] == 21
    assert pending.payload["research_value"]["provider_cost_cents"] == 0
    assert "parent_research" not in pending.payload

    path = tmp_path / "data" / "000001.csv"
    path.write_text(
        path.read_text(encoding="utf-8").replace(",12,12,12,12,", ",13,13,13,13,"), encoding="utf-8"
    )
    revised = mission("changed-data", picker("000001"), as_of=sessions[-1] + timedelta(hours=1))
    revised.start()
    queued = revised.tick()
    assert queued.status == "QUEUED" and queued.task_id != first.task_id
    revision = load_task_request(journal, queued.task_id).payload
    assert revision["parent_research"] == {
        "task_id": first.task_id,
        "hypothesis_key": None,
        "method": "",
        "change": "DATA",
    }
    assert revision["evidence_digest"] != pending.payload["evidence_digest"]
    assert revision["research_value"]["novelty"] == "REVISION"
    assert journal.load(queued.task_id).priority.name == "ACTIVE_RESEARCH"


@pytest.mark.parametrize(
    "weights,symbol,invalidate",
    [
        (None, "000001", False),
        ((0, 0, 0, 1), "000001", False),
        ((1, 0, 0, 0), "000002", False),
        (None, "000001", True),
    ],
)
def test_only_as_of_shared_experiments_reach_hypothesis(
    lab, tmp_path, weights, symbol, invalidate, monkeypatch
):
    from poc.memory.synthetic_store import MemoryType, MemoryVisibility, SyntheticMemoryStore
    from scripts.run_autonomous_research import _mock

    journal, _, mission, sessions = lab
    path = tmp_path / "memories.db"
    store = SyntheticMemoryStore(path)
    past, cutoff = sessions[0], sessions[-1]
    future = cutoff + timedelta(days=1)
    for key, kind, visibility, created, verified in (
        ("PRIVATE", MemoryType.EXPERIMENT, MemoryVisibility.PRIVATE, past, past),
        ("RESTRICTED", MemoryType.EXPERIMENT, MemoryVisibility.RESTRICTED, past, past),
        ("UNRELATED", MemoryType.MARKET, MemoryVisibility.SHARED, past, past),
        ("FUTURE", MemoryType.EXPERIMENT, MemoryVisibility.SHARED, future, future),
        ("LATE", MemoryType.EXPERIMENT, MemoryVisibility.SHARED, past, future),
        ("VALID", MemoryType.EXPERIMENT, MemoryVisibility.SHARED, past, cutoff),
    ):
        store.add(
            f"MEM-{key}",
            kind,
            "A00",
            visibility,
            "000001 never forward this prose",
            "a" * 64,
            experiment_digest="b" * 64,
            created_at=created,
            confidence=0.5,
            event_id=f"ADD-{key}",
        )
        store.verify(
            f"MEM-{key}",
            reviewer_agent="A06",
            verified_at=verified,
            accepted=True,
            event_id=f"VFY-{key}",
        )

    expected = [["MEM-VALID", "a" * 64, "b" * 64]]
    pick = picker("000001")

    def mock(req, messages):
        if req.role is AgentId.A02:
            assert not invalidate, "invalid memory must not reach model"
            assert json.loads(messages[-1].content)["prior_experiments"] == expected
            assert "never forward" not in messages[-1].content
            assert json.loads(_mock(req, messages).summary)["method"] == "MOMENTUM"
            return response({"ref": req.refs[0], "method": "REVERSION"})
        return pick(req, messages)

    oos = tuple(cutoff + timedelta(days=day) for day in (1, 2, 3))
    options = {"memory_database": path, "oos_sessions": oos}
    run = mission("with-history", _mock if weights else mock, value_weights=weights, **options)
    run.start()
    queued = run.tick()
    assert queued.status == "QUEUED", queued.reason
    pending = load_task_request(journal, queued.task_id).payload
    assert pending["symbol"] == symbol
    if weights:
        first, second = pending["candidate_ranking"]["ranked"]
        assert first[0] == pending["opportunity_id"]
        assert first[2]["affordability"] == "4979/5000"
        assert (first[3], second[3]) == (
            (["MEM-VALID"], []) if symbol == "000001" else ([], ["MEM-VALID"])
        )
        assert "never forward" not in json.dumps(pending)
        with pytest.raises(ValueError, match="scope changed"):
            mission("with-history", _mock, value_weights=(0, 1, 0, 0), **options).status()
        return
    assert pending["prior_experiments"] == expected
    if invalidate:
        store.invalidate(
            "MEM-VALID", reason_digest="a" * 64, at=datetime.now(UTC), event_id="INVALID-VALID"
        )
        assert run.tick().status == "QUEUED"
        task = journal.load(queued.task_id)
        assert task.state.name == "RETRY_WAIT"
        monkeypatch.setattr("poc.research.lab_mission.time", lambda: task.ready_at)
        assert run.tick().status == "FAILED"
        assert len(journal.list_tasks()) == 1
        return
    draft = run.tick()
    assert draft.status == "DRAFTED"
    frozen_draft = load_task_request(journal, draft.task_id).payload["draft"]
    assert frozen_draft["method"] == "REVERSION"
    assert frozen_draft["prior_experiments"] == expected


@pytest.mark.parametrize("weights", [(0, 0, 0, 0), (1, 2), (True, 1, 1, 1), (101, 0, 0, 0)])
def test_invalid_value_weights_are_rejected(lab, weights):
    _, _, mission, _ = lab
    with pytest.raises(ValueError, match="four integer value weights"):
        mission("invalid-weights", picker("000001"), value_weights=weights)


@pytest.mark.parametrize("case", ["empty", "invalid", "stop", "race"])
def test_selection_has_no_unauthorized_task_side_effect(lab, case):
    journal, control, mission, _ = lab

    def mock(request, messages):
        if case == "empty":
            pytest.fail("empty candidate pool must not wake a role")
        if case == "invalid":
            return response({"ref": "invented", "command": "ignored"})
        if case == "stop":
            control.stop(actor="test", reason="stop in selection")
        if case == "race" and request.role is AgentId.A01:
            assert mission("m1", mock).tick().status == "SELECTING"
        return picker("000001")(request, messages)

    runner = mission("m1", mock, **({"symbols": ("000003",)} if case == "empty" else {}))
    runner.start()
    if case == "stop":
        with pytest.raises(OperationBlocked):
            runner.tick()
    else:
        assert (
            runner.tick().status == {"empty": "NO_OP", "invalid": "FAILED", "race": "QUEUED"}[case]
        )
    assert len(journal.list_tasks()) == (1 if case == "race" else 0)


def test_cli_selects_without_chat(lab, capsys):
    from scripts.run_autonomous_research import main

    journal, control, _, sessions = lab
    db = Path(journal.engine.url.database)
    args = [
        "--mock",
        "--database",
        str(db),
        "--root",
        str(db.parent / "data"),
        "--snapshots",
        str(db.parent / "bars.db"),
        "--mission",
        "cli",
        "--fence",
        str(control.snapshot().fencing_token),
        "--symbols",
        "000001",
        "000002",
        "--as-of",
        sessions[-1].isoformat(),
        "--sessions",
        *(s.isoformat() for s in sessions),
    ]
    for action, expected in (("start", "READY"), ("tick", "QUEUED"), ("status", "QUEUED")):
        main([action, *args])
        assert json.loads(capsys.readouterr().out)["status"] == expected
    assert len(journal.list_tasks()) == 1


@pytest.mark.parametrize(
    "case",
    [
        "continue",
        "no_fill",
        "stop",
        "tamper",
        "overlap",
        "invalid_memory",
        "private_memory",
        "expired_memory",
        "tampered_memory",
        "cancel",
    ],
)
def test_cli_two_round_feedback_counterfactual(lab, capsys, monkeypatch, case):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from scripts.run_autonomous_research import main

    journal, control, _, sessions = lab
    db = Path(journal.engine.url.database)
    root = db.parent / "data"
    fills_first = case != "no_fill"
    first_oos, second, second_oos = (
        tuple(day + timedelta(days=offset) for day in sessions) for offset in (7, 14, 21)
    )
    for symbol in ("000001", "000002"):
        with (root / f"{symbol}.csv").open("a", encoding="utf-8") as stream:
            for window, prices in (
                (first_oos, (10, 10.5, 11) if fills_first else (10, 10, 10)),
                (second, (10, 10.2, 10.4) if symbol == "000001" else (10, 9.5, 9)),
                (second_oos, (10, 10.5, 11)),
            ):
                stream.writelines(
                    f"{day.date()},{symbol},{p},{p},{p},{p},100\n"
                    for day, p in zip(window, prices, strict=True)
                )
    args = [
        "run",
        "--mock",
        "--database",
        str(db),
        "--root",
        str(root),
        "--snapshots",
        str(db.parent / "bars.db"),
        "--mission",
        "dual",
        "--fence",
        str(control.snapshot().fencing_token),
        "--symbols",
        "000001",
        "000002",
        "--as-of",
        sessions[-1].isoformat(),
    ]
    for flag, dates in (
        ("--sessions", sessions),
        ("--oos-sessions", first_oos),
        ("--second-sessions", second),
        ("--second-oos-sessions", second_oos),
    ):
        args.extend((flag, *(day.isoformat() for day in dates)))
    if case == "cancel":
        advance = LabMission._advance_research

        def cancel(self):
            task = journal.load(self.status().task_id)
            journal.transition(task.task_id, Command(Action.CANCEL, task.revision, task.updated_at))
            return advance(self)

        monkeypatch.setattr(LabMission, "_advance_research", cancel)
        main(args)
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "CANCELLED"
        assert len(output["archives"]) == 1
        assert output["archives"][0]["archive"]["failure_codes"] == ["CANCELLED"]
        assert len(journal.list_tasks()) == 1
        main(args)
        assert json.loads(capsys.readouterr().out) == output
        return
    if case == "overlap":
        args[args.index("--second-sessions") + 1] = first_oos[-1].isoformat()
        with pytest.raises(ValueError, match="strictly after first OOS"):
            main(args)
        assert not journal.list_tasks()
        return
    if case in (
        "stop",
        "tamper",
        "invalid_memory",
        "private_memory",
        "expired_memory",
        "tampered_memory",
    ):
        archive = LabMission._archive_terminal

        def interrupt(self):
            state = archive(self)
            if case == "stop":
                control.stop(actor="test", reason="stop between rounds")
            elif case == "invalid_memory":
                from poc.memory.synthetic_store import SyntheticMemoryStore

                stored = self.archive()
                SyntheticMemoryStore(db).invalidate(
                    stored["archive"]["memory_id"],
                    reason_digest=stored["digest"],
                    at=datetime.now(UTC),
                    event_id="INVALID_LAB_FEEDBACK",
                )
            else:
                with journal.engine.begin() as conn:
                    if case == "tamper":
                        conn.exec_driver_sql("UPDATE aqs_lab_archives SET payload=?", (b"{}",))
                    elif case == "private_memory":
                        conn.exec_driver_sql("UPDATE synthetic_memories SET owner_agent='A02'")
                    elif case == "expired_memory":
                        conn.exec_driver_sql(
                            "UPDATE synthetic_memories SET created_at=?",
                            (
                                (datetime.now(UTC) - timedelta(days=8)).isoformat(
                                    timespec="microseconds"
                                ),
                            ),
                        )
                    else:
                        conn.exec_driver_sql("UPDATE synthetic_memories SET content='tampered'")
            return state

        monkeypatch.setattr(LabMission, "_archive_terminal", interrupt)
        with pytest.raises(OperationBlocked if case == "stop" else ValueError) as error:
            main(args)
        if case == "tamper":
            assert "archive evidence mismatch" in str(error.value)
        elif case == "expired_memory":
            assert "feedback expired" in str(error.value)
        elif case != "stop":
            assert "private experiment feedback unavailable" in str(error.value)
        with journal.engine.connect() as conn:
            assert not conn.exec_driver_sql(
                "SELECT 1 FROM aqs_lab_model_calls WHERE round_no=2"
            ).scalar()
        assert len(journal.list_tasks()) == 4
        return
    main(args)
    output = json.loads(capsys.readouterr().out)
    assert output["assets_admitted"] == 0 and output["model_source"] == "MOCK"
    first, last = output["archives"]
    a, b = first["archive"], last["archive"]
    assert a["mission_id"] == b["mission_id"] == "dual"
    assert (a["round_no"], b["round_no"]) == (1, 2)
    assert b["previous_archive_digest"] == first["digest"]
    assert a["evaluation"]["oos"]["fills"] == int(fills_first)
    assert a["method"] == "MOMENTUM"
    assert b["admission"] == a["admission"] == "INELIGIBLE"
    register = SyntheticExperimentRegister(db)
    with journal.engine.connect() as conn:
        calls = conn.exec_driver_sql(
            "SELECT round_no, prompt_digest FROM aqs_lab_model_calls "
            "WHERE mission='dual' AND call_id='r2-select'"
        ).one()
        assert tuple(calls) == (2, b["selection"][2])
    if fills_first:
        assert output["status"] == "BACKTESTED" and b["method"] == "REVERSION"
        assert b["evaluation"]["oos"]["fills"] == 0
        evidence = [
            json.loads(register.evidence(arc["attempts"][0]["evidence_digest"])) for arc in (a, b)
        ]
        assert evidence[0]["code_digest"] != evidence[1]["code_digest"]
        assert evidence[0]["symbol"] == "000001" and evidence[1]["symbol"] == "000002"
        assert [ledger["oos"]["rows"][-1]["equity"] for ledger in evidence] == [9993, 10000]
    else:
        assert output["status"] == "NO_OP" and b["task_id"] is None
        assert output["reason"] == "MODEL_DECLINED" and b["attempt_count"] == 0
    assert len(register.protocol_ids()) == (2 if fills_first else 1)
    task_count = len(journal.list_tasks())
    main(args)
    assert json.loads(capsys.readouterr().out) == output
    assert len(journal.list_tasks()) == task_count == (8 if fills_first else 4)
    from poc.memory.synthetic_store import SyntheticMemoryStore

    SyntheticMemoryStore(db).invalidate(
        a["memory_id"], reason_digest=first["digest"], at=datetime.now(UTC), event_id="RETIRED_LAB"
    )
    main(args)
    assert json.loads(capsys.readouterr().out) == output
    assert len(journal.list_tasks()) == task_count


def _research(lab, mock, *, write_oos=True, oos_prices=(33, 33, 33), first_open=None, **scope):
    journal, _, mission, sessions = lab
    oos = tuple(day + timedelta(days=7) for day in sessions)
    if write_oos:
        path = Path(journal.engine.url.database).parent / "data" / "000001.csv"
        with path.open("a", encoding="utf-8") as stream:
            stream.writelines(
                f"{day.date()},000001,{o},{p},{max(o, p)},{min(o, p)},100\n"
                for day, p in zip(oos, oos_prices, strict=True)
                for o in (first_open if day == oos[0] and first_open is not None else p,)
            )
    runner = mission("r105", mock, oos_sessions=oos, **scope)
    runner.start()
    return runner, oos


def _hypothesis(req, messages):
    if req.role is AgentId.A02:
        assert json.loads(messages[-1].content) == [
            "000001",
            "1/5",
            "0",
            "-1/110",
            "ABOVE",
            "CLOSE_RISE",
        ]
        return response({"ref": req.refs[0], "method": "REVERSION"})
    return picker("000001")(req, messages)


@pytest.mark.parametrize("interrupt", [False, True])
def test_r2_stock_evaluation_uses_frozen_version_and_rejects_losing_oos(
    lab, monkeypatch, interrupt
):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, control, mission, sessions = lab
    root = Path(journal.engine.url.database).parent
    config = root / "evaluation.json"
    config.write_bytes(Path("config/evaluation_defaults.json").read_bytes())
    calendar = tuple(sessions[0] + timedelta(days=i) for i in range(23))
    train, oos = calendar[:12], calendar[13:]
    prices = (
        10,
        10.01,
        9.99,
        9.98,
        10.4,
        10.5,
        10.6,
        10.7,
        10.8,
        10.9,
        11,
        11.1,
        10,
        10.1,
        10.2,
        9.8,
        9.7,
        9.6,
        9.5,
        9.4,
        9.3,
        9.2,
    )
    (root / "data" / "000001.csv").write_text(
        "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
        + "".join(
            f"{day.date()},000001,{p},{p},{p},{p},100\n"
            for day, p in zip(train + oos, prices, strict=True)
        ),
        encoding="utf-8",
    )

    def mock(req, messages):
        if req.role is AgentId.A02:
            return response({"ref": req.refs[0], "method": "MOMENTUM"})
        if req.role is AgentId.A04:
            features = json.loads(messages[-1].content)
            assert len(features["training_closes"]) == 12 and "oos" not in features
            return response({"operator": "MOMENTUM", "window": 2})
        return picker("000001")(req, messages)

    opts = {
        "symbols": ("000001",),
        "training_sessions": train,
        "as_of": train[-1],
        "oos_sessions": oos,
        "session_calendar": calendar,
        "evaluation_config": config,
    }
    with pytest.raises(ValueError, match="contiguous"):
        mission("gap", mock, **{**opts, "oos_sessions": oos[:-2] + oos[-1:]})
    runner = mission("r205", mock, **opts)
    runner.start()
    for _ in range(4):
        ready = runner.tick()
    assert ready.status == "STRATEGY_READY"
    strategy = load_task_request(journal, ready.task_id).payload["strategy"]
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    params = json.loads(register.evidence(strategy["parameters_ref"]))
    policy = params["draft"]["evaluation_policy"]
    assert policy["max_oos_evaluations"] == 1 and policy["max_training_diagnostics"] == 2
    changed = json.loads(config.read_text())
    changed["strategy"]["max_drawdown_pct"] = "1"
    config.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="scope changed"):
        mission("r205", mock, **opts).start()
    if interrupt:
        from poc.backtest import lab_stock_backtest

        original = lab_stock_backtest.evaluate_window
        calls = 0

        def stop(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                control.stop(actor="test", reason="stop during registered diagnostic")
            return original(*args, **kwargs)

        monkeypatch.setattr(lab_stock_backtest, "evaluate_window", stop)
        with pytest.raises(OperationBlocked):
            runner.tick()
        children = [pid for pid in register.protocol_ids() if pid.startswith("SYNTH-WF-")]
        assert len(children) == 1
        (record,) = register.attempts(children[0])
        assert record.outcome is None
        with pytest.raises(OperationBlocked):
            runner.tick()
        assert len(register.attempts(children[0])) == 1
        return
    # Change source holdout after freeze: the executor must consume old content-addressed refs.
    source = root / "data" / "000001.csv"
    source.write_text(
        source.read_text(encoding="utf-8").replace(
            f"{oos[-1].date()},000001,9.2,9.2,9.2,9.2,100",
            f"{oos[-1].date()},000001,99,99,99,99,100",
        ),
        encoding="utf-8",
    )
    assert runner.tick().status == "BACKTESTED"
    assert runner.tick().status == "BACKTESTED"
    archive = runner.archive()["archive"]
    evaluation = archive["evaluation"]
    assert evaluation is not None
    from fractions import Fraction

    assert Fraction(evaluation["training"]["net_return"]) > 0
    assert Fraction(evaluation["oos"]["net_return"]) < 0
    summary = evaluation["stock_evaluation"]
    # This historical fixture has a losing OOS but no independently qualified rolling sample.
    assert summary["status"] == "NOT_EVALUATED" and "RETURN_HARD_LINE" in summary["failure_codes"]
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert evaluation["hypothesis_outcome"] == "NOT_EVALUATED"
    assert summary["admission"] == archive["admission"] == "INELIGIBLE"
    assert len(summary["dimensions"]) == 8 and len(summary["folds"]) == 2
    assert summary["dimensions"]["statistical_credibility"]["dsr"] is None
    assert summary["dimensions"]["robustness"]["bootstrap"]["status"] == "DESCRIPTIVE_ONLY"
    assert archive["attempt_count"] == 1
    ledger = json.loads(register.evidence(archive["attempts"][0]["evidence_digest"]))
    assert ledger["oos"]["rows"][-1]["price"] == 920
    from poc.replay.lab_stock_replay import replay_stock_fixture

    replay = replay_stock_fixture(
        journal,
        FrozenOHLCVStore(root / "bars.db"),
        root / "long-replay.sqlite",
        runner.archive()["archive"]["task_id"],
    )
    assert replay["replay"]["window"] == ledger["oos"]
    assert any(row["fill_units"] == -1 for row in ledger["oos"]["rows"])
    from dataclasses import replace
    from hashlib import sha256

    from poc.audit.lab_stock_review import review_stock_archive
    from poc.audit.synthetic_review import ReviewDecision, ReviewRejected, SyntheticReviewLedger
    from poc.research.lab_strategy import encode
    from poc.research.local_strategy_registry import LocalStrategyRegistry

    db = Path(journal.engine.url.database)
    reviews = SyntheticReviewLedger(root / "audit.db")
    store = FrozenOHLCVStore(root / "bars.db")
    now = datetime.now(UTC)
    args = (journal, register, LocalStrategyRegistry(db), store, reviews)
    record = review_stock_archive(*args, runner.archive(), now=now)
    assert record.decision is ReviewDecision.INCONCLUSIVE
    assert review_stock_archive(*args, runner.archive(), now=now) == record
    with pytest.raises(ReviewRejected, match="cannot pass"):
        reviews.append(replace(record, review_id="SYNTH-FORGED-PASS", decision=ReviewDecision.PASS))
    forged = json.loads(encode(archive))
    forged["attempts"] = []
    bad = review_stock_archive(
        *args, {"archive": forged, "digest": sha256(encode(forged)).hexdigest()}, now=now
    )
    assert bad.decision is ReviewDecision.REJECT
    assert reviews.verify() == 2
    # An unreported child protocol is independently discovered even when the original archive is unchanged.
    extra_manifest = encode(
        {
            "parent": strategy["protocol_id"],
            "kind": "UNREPORTED",
            "refs": params["draft"]["train"],
            "strategy_digest": sha256(encode(strategy)).hexdigest(),
        }
    )
    extra_ref = sha256(extra_manifest).hexdigest()
    extra = replace(
        register.protocol(strategy["protocol_id"]),
        protocol_id="SYNTH-WF-" + extra_ref[:40].upper(),
        parameters_ref=extra_ref,
    )
    with journal.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        register.freeze_ohlcv(
            extra,
            parameters=extra_manifest,
            store=store,
            connection=conn.connection.driver_connection,
        )
    assert review_stock_archive(*args, runner.archive(), now=now).decision is ReviewDecision.REJECT
    assert reviews.verify() == 3
    assert [d["status"] for d in ledger["diagnostics"]] == ["COMPLETED", "COMPLETED"]
    assert all(d["parent_code_digest"] == strategy["code_digest"] for d in ledger["diagnostics"])
    assert ledger["diagnostics"][0]["window"]["fees"] == 2 * ledger["training"]["fees"]
    assert ledger["diagnostics"][1]["code_digest"] != strategy["code_digest"]
    # V2 (6 fit + 1 purge + 5 score, step 5): 12 training sessions give one FoldPlan fold
    # spanning [0, 12); its score window must observe a complete round trip.
    assert ledger["fold_plan"]["schema"] == "FOLD_PLAN_V2"
    assert ledger["fold_plan"]["fold_count"] == len(ledger["rolling_training"]) == 1
    assert ledger["fold_plan"]["folds"][0]["fit_span"] == [0, 6]
    assert ledger["fold_plan"]["folds"][0]["purge_span"] == [6, 7]
    assert ledger["fold_plan"]["folds"][0]["score_span"] == [7, 12]
    first_fold = ledger["rolling_training"][0]
    assert first_fold["selected_offset"] == 1
    assert first_fold["validation"]["code_digest"] == ledger["diagnostics"][1]["code_digest"]
    assert Fraction(first_fold["fit"][1]["window"]["net_return"]) > Fraction(
        first_fold["fit"][0]["window"]["net_return"]
    )
    for fold in ledger["rolling_training"]:
        assert fold["selected_offset"] in (0, 1)
        assert (
            fold["fit"][0]["window"]["rows"][-1]["time"]
            < fold["validation"]["window"]["rows"][0]["time"]
        )
        for item in (*fold["fit"], fold["validation"]):
            (record,) = register.attempts(item["protocol_id"])
            assert (
                record.attempt_id == item["attempt_id"] and record.outcome.kind.value == "COMPLETED"
            )
    # The frozen fold truly trades inside its score window (buy at day 9 close when the
    # momentum signal fires on day 8, 10.8 -> 10.9); the test tail is monotonically rising, so
    # the position stays open at the fold end and is marked to market, never force-closed.
    fold_record = evaluation["stock_evaluation"]["rolling_folds"][0]
    assert fold_record["score_span"] == [7, 12]
    assert fold_record["fills"] == 1 and fold_record["completed"] == 0
    assert fold_record["incomplete"] == 1 and fold_record["state"] == "COMPLETED"
    assert fold_record["effective_holding"] == 2  # elapsed intervals, not three held rows
    assert evaluation["stock_evaluation"]["run_status"] == "COMPLETED"
    # One completed OOS round trip cannot make an incomplete rolling score sufficient.
    assert evaluation["stock_evaluation"]["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert (
        "NO_COMPLETE_ROLLING_SAMPLE"
        in evaluation["stock_evaluation"]["sample_sufficiency"]["reasons"]
    )
    assert evaluation["stock_evaluation"]["admission_decision"]["status"] == "DENIED"
    assert len(evaluation["rolling_training"]) == 1
    assert evaluation["rolling_training"][0]["attempt_ids"] == [
        item["attempt_id"]
        for item in (
            *ledger["rolling_training"][0]["fit"],
            ledger["rolling_training"][0]["validation"],
        )
    ]
    assert (
        runner.tick().status == "BACKTESTED"
        and len(register.attempts(strategy["protocol_id"])) == 1
    )


def test_calendar_policy_is_enforced_and_frozen(lab):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, _, _, train = lab
    oos = tuple(day + timedelta(days=7) for day in train)
    with pytest.raises(ValueError, match="overlaps OOS"):
        _research(lab, _hypothesis, write_oos=False, session_calendar=train + oos)
    assert not journal.list_tasks()
    gap = (train[-1] + timedelta(days=1), train[-1] + timedelta(days=2))
    blind_gap = (oos[-1] + timedelta(days=1), oos[-1] + timedelta(days=2))
    blind = (oos[-1] + timedelta(days=3),)
    calendar = train + gap + oos + blind_gap + blind
    with pytest.raises(ValueError, match="overlaps OOS"):
        _research(
            lab,
            _hypothesis,
            write_oos=False,
            session_calendar=calendar,
            blind_sessions=oos,
            blind_manifest_digest="a" * 64,
        )
    assert not journal.list_tasks()
    runner, _ = _research(
        lab,
        _hypothesis,
        session_calendar=calendar,
        embargo_sessions=1,
        blind_sessions=blind,
        blind_manifest_digest="a" * 64,
    )
    for _ in range(3):
        state = runner.tick()
    assert state.status == "FROZEN"
    data = load_task_request(journal, state.task_id).payload
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    params = json.loads(register.evidence(data["parameters_ref"]))
    policy = params["split_policy"]
    assert policy["label_horizon"] == policy["embargo_sessions"] == 1
    assert len(policy["calendar_digest"]) == 64
    assert set(policy["blind"]) == {"manifest_digest", "window_digest", "status"}
    assert policy["blind"]["manifest_digest"] == "a" * 64
    assert policy["blind"]["status"] == "NOT_RUN"
    assert blind[0].date().isoformat() not in json.dumps(params)
    train_quality, oos_quality = params["draft"]["training_quality"], params["oos_quality"]
    assert train_quality["source"] == oos_quality["source"] == "PRIMARY"
    assert train_quality["batch_digest"] != oos_quality["batch_digest"]
    assert train_quality["score"] == oos_quality["score"] == "100.00"


def test_research_freezes_only_after_explicit_disjoint_oos(lab):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from poc.scheduler.task_state import TaskState

    journal, _, mission, sessions = lab
    with pytest.raises(ValueError, match="strictly after"):
        mission("overlap", _hypothesis, oos_sessions=sessions)
    future = tuple(day + timedelta(days=36500) for day in sessions)
    with pytest.raises(ValueError, match="historical"):
        mission("future", _hypothesis, oos_sessions=future)
    runner, oos = _research(lab, _hypothesis)
    queued = runner.tick()
    drafted = runner.tick()
    assert drafted.status == "DRAFTED"
    assert journal.assignment(queued.task_id)["agent_id"] == "A02"
    draft = load_task_request(journal, drafted.task_id).payload["draft"]
    assert draft["method"] == "REVERSION" and draft["baseline"] == "FLAT_CASH"
    assert draft["falsified_if"] and draft["max_trials"] == 1
    selected = load_task_request(journal, queued.task_id).payload
    assert draft["selection_calls"] == {key: selected[key] for key in ("scout", "selection")}
    assert len(journal.list_tasks()) == 2
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    assert register.protocol_ids() == ()
    frozen = runner.tick()
    assert frozen.status == "FROZEN" and runner.status() == frozen
    assert journal.assignment(drafted.task_id)["agent_id"] == "A03"
    assert journal.load(drafted.task_id).state is TaskState.SUCCEEDED
    proposal = load_task_request(journal, frozen.task_id)
    protocol = register.protocol(proposal.payload["protocol_id"])
    params = json.loads(register.evidence(protocol.parameters_ref))
    assert proposal.kind == "lab_strategy" and "oos" not in proposal.payload
    assert set(protocol.snapshot_ids) == set(draft["train"] + params["oos"])
    assert set(draft["train"]).isdisjoint(params["oos"])
    store = FrozenOHLCVStore(Path(journal.engine.url.database).parent / "bars.db")
    with pytest.raises(ValueError, match="newer than decision"):
        store.get(params["oos"][0], decision_time=sessions[-1])
    assert [store.get(ref, decision_time=oos[-1]).bar.event_time for ref in params["oos"]] == list(
        oos
    )
    assert params["g6"] == "NOT_RUN" and params["admission"] == "INELIGIBLE"
    assert params["draft"] == draft
    assert len(journal.list_tasks()) == 3 and register.attempts(protocol.protocol_id) == ()


@pytest.mark.parametrize("fault", ["different_parent", "different_owner"])
def test_freeze_rejects_cross_task_or_cross_role_handoff(lab, fault):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, _, _, _ = lab
    runner, _ = _research(lab, _hypothesis)
    queued = runner.tick()
    drafted = runner.tick()
    if fault == "different_parent":
        from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
        from poc.scheduler.agent_roster import WorkType

        other = journal.create(
            "other-task", now=0, max_attempts=1, lease_duration=60, retry_delay=1
        )
        worker = SyntheticAgentDispatcher(journal).claim(
            other.task_id, WorkType.HYPOTHESIS, revision=other.revision, now=0
        )
        journal.transition(
            other.task_id,
            Command(
                Action.SUCCEED,
                worker.task.revision,
                1,
                lease=worker.lease,
                digest=journal.load(queued.task_id).result,
            ),
        )
    with journal.engine.begin() as conn:
        if fault == "different_parent":
            result = conn.exec_driver_sql(
                "UPDATE aqs_task_requests SET payload_json=json_set(payload_json,'$.parent','other-task') "
                "WHERE task_id=?",
                (drafted.task_id,),
            )
        else:
            result = conn.exec_driver_sql(
                "UPDATE aqs_synthetic_task_assignment SET binding=json_set(binding,'$.agent_id','A00') "
                "WHERE json_extract(binding,'$.agent_id')='A02'"
            )
        assert result.rowcount == 1
    rejected = runner.tick()
    assert rejected.status == "FAILED" and rejected.reason == "DATA_OR_PROTOCOL_REJECTED"
    assert runner.tick() == rejected
    assert journal.load(queued.task_id).result
    assert len(journal.list_tasks()) == (3 if fault == "different_parent" else 2)
    assert SyntheticExperimentRegister(Path(journal.engine.url.database)).protocol_ids() == ()


@pytest.mark.parametrize(("mode", "expected"), [("MOMENTUM", [1, 1]), ("REVERSION", [0, 0])])
def test_a04_versions_drive_distinct_training_signals(lab, mode, expected):
    from sqlalchemy import text

    from poc.research.lab_strategy import load_lab_strategy, target_units
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, _, _, sessions = lab

    def mock(req, messages):
        if req.role is AgentId.A02:
            return response({"ref": req.refs[0], "method": mode})
        if req.role is AgentId.A04:
            assert json.loads(messages[-1].content) == {
                "operator": mode,
                "window": 2,
                "training_closes": ["10", "11", "12"],
                "training_opens": ["10", "11", "12"],
                "allowed_features": ["CLOSE_DELTA", "OPEN_DELTA"],
            }
            return response({"operator": mode, "window": 2})
        return picker("000001")(req, messages)

    runner, _ = _research(lab, mock)
    assert [runner.tick().status for _ in range(3)] == ["QUEUED", "DRAFTED", "FROZEN"]
    strategy_task = runner.status().task_id
    ready = runner.tick()
    assert ready.status == "STRATEGY_READY" and runner.status() == ready
    assert journal.assignment(strategy_task)["agent_id"] == "A04"
    req = load_task_request(journal, ready.task_id)
    assert req.kind == "lab_backtest" and req.payload["parent"] == strategy_task
    evidence = req.payload["strategy"]
    assert evidence["training_targets"] == expected
    db = Path(journal.engine.url.database)
    register, registry = SyntheticExperimentRegister(db), LocalStrategyRegistry(db)
    digest = journal.load(strategy_task).result
    code = load_lab_strategy(registry, register, evidence, expected_digest=digest)
    assert not register.attempts(evidence["protocol_id"])
    store = FrozenOHLCVStore(db.parent / "bars.db")
    train = load_task_request(journal, strategy_task).payload["train"]
    a, b, _ = [store.get(ref, decision_time=sessions[-1]).bar for ref in train]
    with pytest.raises(ValueError, match="future bar"):
        target_units(code, (a, b), decision_time=a.available_at, units=0, drawdown_pct=0)
    assert target_units(code, (a, b), decision_time=b.available_at, units=1, drawdown_pct=21) == 0
    with pytest.raises(ValueError, match="evidence mismatch"):
        load_lab_strategy(registry, register, {**evidence, "tests": []}, expected_digest=digest)
    with journal.engine.begin() as conn:
        conn.execute(text("UPDATE local_strategy_versions SET code = 'changed'"))
    with pytest.raises(ValueError, match="version, code"):
        load_lab_strategy(registry, register, evidence, expected_digest=digest)


@pytest.mark.parametrize(
    "bad",
    [
        {"operator": "REVERSION", "window": 3},
        {"operator": "MOMENTUM", "window": 2},
        {"operator": "REVERSION", "window": 2, "code": "import socket"},
        {"operator": "REVERSION", "window": 2, "feature": "NEXT_OPEN"},
    ],
)
def test_a04_rejects_out_of_protocol_specs(lab, bad):
    journal, _, _, _ = lab

    def mock(req, messages):
        return response(bad) if req.role is AgentId.A04 else _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    for _ in range(3):
        runner.tick()
    failure = runner.tick()
    assert failure.status == "FAILED" and failure.reason == "STRATEGY_REJECTED"
    assert len(journal.list_tasks()) == 3
    assert runner.tick() == failure
    archive = runner.archive()["archive"]
    assert archive["attempt_count"] == 0 and archive["evaluation"] is None
    statuses = [attempt["status"] for attempt in archive["strategy_attempts"]]
    if bad["window"] == 3:
        assert statuses == ["LOOKBACK_MISMATCH", "REPAIR_EXHAUSTED"]
    else:
        assert statuses == [
            "GATEWAY_REJECTED" if "code" in bad or "feature" in bad else "SPEC_REJECTED"
        ]
    assert runner.tick() == failure


def test_a04_repairs_only_lookback_and_binds_attempts_to_real_backtest(lab):
    journal, _, _, _ = lab

    def mock(req, messages):
        if req.role is not AgentId.A04:
            return _hypothesis(req, messages)
        repair = req.call_id.endswith("-repair")
        context = json.loads(messages[-1].content)
        assert context.get("repair_reason") == ("LOOKBACK_MISMATCH" if repair else None)
        assert "oos" not in context
        return response({"operator": "REVERSION", "window": 2 if repair else 3})

    runner, _ = _research(lab, mock)
    for _ in range(4):
        state = runner.tick()
    assert state.status == "STRATEGY_READY"
    attempt_records = load_task_request(journal, state.task_id).payload["strategy"][
        "strategy_attempts"
    ]
    assert [a["status"] for a in attempt_records] == ["LOOKBACK_MISMATCH", "SELF_TEST_PASSED"]
    assert attempt_records[0]["response_digest"] != attempt_records[1]["response_digest"]
    assert runner.tick().status == "BACKTESTED"
    assert runner.tick().status == "BACKTESTED"
    archive = runner.archive()["archive"]
    assert archive["strategy_attempts"] == attempt_records
    assert archive["attempt_count"] == 1 and archive["evaluation"] is not None


@pytest.mark.parametrize(
    ("mode", "feature", "min_volume", "order", "fill", "cash", "equity", "fees", "net"),
    [
        ("MOMENTUM", "CLOSE_DELTA", 1, 1, 1, 8893, 9993, 7, "-7/10000"),
        ("MOMENTUM", "OPEN_DELTA", 1, 0, 0, 10000, 10000, 0, "0"),
        ("REVERSION", "CLOSE_DELTA", 1, 0, 0, 10000, 10000, 0, "0"),
        ("MOMENTUM", "CLOSE_DELTA", 100, 1, 1, 8893, 9993, 7, "-7/10000"),
        ("MOMENTUM", "CLOSE_DELTA", 101, 1, 0, 10000, 10000, 0, "0"),
    ],
)
def test_a05_next_close_ledger_and_single_oos(
    lab, mode, feature, min_volume, order, fill, cash, equity, fees, net, monkeypatch
):
    from poc.backtest.lab_stock_backtest import EXECUTION_PROFILE, evaluate_backtest
    from poc.research.lab_strategy import load_lab_strategy
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister

    journal, _, _, sessions = lab

    def mock(req, messages):
        if req.role is AgentId.A02:
            return response({"ref": req.refs[0], "method": mode})
        if req.role is AgentId.A04:
            return response({"operator": mode, "window": 2, "feature": feature})
        return picker("000001")(req, messages)

    surcharge = 5 if min_volume == 100 else 0
    runner, oos = _research(
        lab,
        mock,
        oos_prices=(10, 10.5, 11),
        first_open=10.6,
        min_volume_lots=min_volume,
        sell_surcharge_ticks=surcharge,
    )
    if surcharge:
        with pytest.raises(ValueError, match="scope changed"):
            lab[2]("r105", mock, oos_sessions=oos, min_volume_lots=min_volume).status()
    if min_volume > 1:
        with pytest.raises(ValueError, match="scope changed"):
            lab[2]("r105", mock, oos_sessions=oos).status()
    assert [runner.tick().status for _ in range(4)] == [
        "QUEUED",
        "DRAFTED",
        "FROZEN",
        "STRATEGY_READY",
    ]
    ready = runner.status()
    db = Path(journal.engine.url.database)
    request = load_task_request(journal, ready.task_id)
    strategy = request.payload["strategy"]
    register = SyntheticExperimentRegister(db)
    done = runner.tick()
    assert done.status == "BACKTESTED" and runner.tick() == done
    assert journal.assignment(done.task_id)["agent_id"] == "A05"
    (attempt,) = register.attempts(strategy["protocol_id"])
    assert attempt.outcome.kind is OutcomeKind.COMPLETED
    evidence = register.evidence(attempt.outcome.detail)
    assert journal.load(done.task_id).result == attempt.outcome.detail
    archived = runner.archive()
    archive = archived["archive"]
    assert archive["admission"] == "INELIGIBLE" and archive["audit"] == archive["g6"] == "NOT_RUN"
    assert archive["attempt_count"] == 1 and archive["excluded_count"] == 0
    assert archive["attempts"][0]["attempt_id"] == attempt.attempt_id
    assert archive["attempts"][0]["evidence_digest"] == attempt.outcome.detail
    assert archive["evaluation"]["oos"]["net_return"] == net
    assert "CASH_BASELINE_NOT_EXCEEDED" in archive["failure_codes"]
    assert "TOO_FEW_COMPLETED_TRADES" in archive["failure_codes"]
    assert runner.tick() == done and runner.archive() == archived
    with journal.engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT status, visibility, source_digest, experiment_digest FROM synthetic_memories WHERE memory_id=?",
            (archive["memory_id"],),
        ).one()
    assert tuple(row) == ("PENDING", "PRIVATE", archived["digest"], attempt.outcome.detail)
    ledger = json.loads(evidence)
    assert ledger["admission"] == "INELIGIBLE" and ledger["g6"] == "NOT_RUN"
    # The three-session golden ledger has zero completed round trips, not falsification.
    assert ledger["hypothesis_outcome"] == "NOT_EVALUATED"
    assessment = ledger["execution_assessment"]
    assert assessment == archive["evaluation"]["execution_assessment"]
    assert assessment["evidence_class"] == "EXPLORATORY"
    assert assessment["market_executability"] == "NOT_EVALUATED"
    assert "HISTORICAL_RULES_AND_LOT_SIZES_NOT_VERIFIED" in assessment["limitations"]
    oos_result = ledger["oos"]
    assert [row["fill_units"] for row in oos_result["rows"]] == [0, 0, fill]
    assert [row["equity"] for row in oos_result["rows"]] == [10000, 10000, equity]
    last = oos_result["rows"][-1]
    assert (last["price"], last["order_units"], last["units"], last["cash"], last["fee"]) == (
        1100,
        order,
        fill,
        cash,
        fees,
    )
    if min_volume > 1:
        assert last["volume_lots"] == 100
    assert (oos_result["fees"], oos_result["net_return"], oos_result["max_drawdown"]) == (
        fees,
        net,
        net.lstrip("-"),
    )
    parent_digest = journal.load(request.payload["parent"]).result
    code = load_lab_strategy(
        LocalStrategyRegistry(db), register, strategy, expected_digest=parent_digest
    )
    params = json.loads(register.evidence(strategy["parameters_ref"]))
    assert params["execution_profile"] == EXECUTION_PROFILE
    assert params["draft"].get("min_volume_lots", 1) == min_volume
    assert params["draft"]["cost"].get("sell_surcharge_ticks_per_unit", 0) == surcharge
    assert params["draft"]["allowed_features"] == ["CLOSE_DELTA", "OPEN_DELTA"]
    if feature == "OPEN_DELTA":
        from poc.research.lab_strategy import compile_strategy, read_strategy_input

        source = read_strategy_input(register, strategy["protocol_id"], strategy["parameters_ref"])
        baseline = compile_strategy(source, {**strategy["spec"], "feature": "CLOSE_DELTA"})
        assert (strategy["compiler"], strategy["code_digest"] != baseline.code_digest) == (
            "lab-forge-ast-v2",
            True,
        )
        source.draft.pop("allowed_features")
        with pytest.raises(ValueError, match="preregistered bounds"):
            compile_strategy(source, strategy["spec"])
    store = FrozenOHLCVStore(db.parent / "bars.db")

    def reproduce(parameters):
        return evaluate_backtest(
            code, parameters, strategy, store=store, train_sessions=sessions, oos_sessions=oos
        )

    assert reproduce(params) == evidence
    from poc.replay.lab_stock_replay import replay_stock_fixture

    replay_db = db.parent / "replay.sqlite"
    actual = replay_stock_fixture(journal, store, replay_db, done.task_id)
    assert actual["replay"]["window"] == oos_result
    assert actual["replay"]["g7a"] == "NOT_RUN"
    assert replay_stock_fixture(journal, store, replay_db, done.task_id) == actual
    if min_volume == 100:
        import sqlite3

        with sqlite3.connect(replay_db) as conn:
            conn.execute("UPDATE lab_stock_replays SET payload=?", (b"{}",))
        with pytest.raises(ValueError, match="persisted evidence mismatch"):
            replay_stock_fixture(journal, store, replay_db, done.task_id)
        with pytest.raises(ValueError, match="completed stock backtest required"):
            replay_stock_fixture(journal, store, replay_db, request.payload["parent"])
        with pytest.raises(ValueError, match="separate replay database"):
            replay_stock_fixture(journal, store, db, done.task_id)
        original_snapshot = store.get(params["oos"][0], decision_time=oos[-1]).manifest()
        with sqlite3.connect(store.path) as conn:
            conn.execute(
                "UPDATE synthetic_ohlcv SET manifest=? WHERE id=?", (b"{}", params["oos"][0])
            )
        with pytest.raises(ValueError, match="integrity failure"):
            replay_stock_fixture(journal, store, db.parent / "bad_replay.sqlite", done.task_id)
        assert not (db.parent / "bad_replay.sqlite").exists()
        with sqlite3.connect(store.path) as conn:
            conn.execute(
                "UPDATE synthetic_ohlcv SET manifest=? WHERE id=?",
                (original_snapshot, params["oos"][0]),
            )
    if min_volume == 100:
        from poc.research.lab_archive import _metrics, summarize_attempts

        with pytest.raises(ValueError, match="violates minimum volume"):
            _metrics(oos_result, params["oos"], 7, 10000, 101)
        with pytest.raises(ValueError, match="unknown LAB execution profile"):
            reproduce({**params, "execution_profile": "VERIFIED_MARKET"})
        legacy = {key: value for key, value in params.items() if key != "execution_profile"}
        assert json.loads(reproduce(legacy)) == {
            key: value for key, value in ledger.items() if key != "execution_assessment"
        }

        read_evidence = register.evidence
        altered = json.dumps(
            {**ledger, "execution_assessment": {**assessment, "market_executability": "PASS"}}
        ).encode()
        monkeypatch.setattr(
            register,
            "evidence",
            lambda digest: altered if digest == attempt.outcome.detail else read_evidence(digest),
        )
        assert (
            summarize_attempts(
                register,
                strategy["protocol_id"],
                result_digest=attempt.outcome.detail,
                strategy=strategy,
            )[2]
            is None
        )


def test_a05_stop_after_reservation_cannot_publish_or_repeat(lab, monkeypatch):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from poc.scheduler.task_requests import load_task_result

    journal, control, _, _ = lab

    def mock(req, messages):
        if req.role is AgentId.A04:
            return response({"operator": "REVERSION", "window": 2})
        return _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    for _ in range(4):
        ready = runner.tick()
    strategy = load_task_request(journal, ready.task_id).payload["strategy"]
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))

    def stop(*args, **kwargs):
        assert len(register.attempts(strategy["protocol_id"])) == 1
        control.stop(actor="test", reason="stop at backtest")
        return b"not published"

    monkeypatch.setattr("poc.research.lab_mission.evaluate_backtest", stop)
    for _ in range(2):
        with pytest.raises(OperationBlocked):
            runner.tick()
    (attempt,) = register.attempts(strategy["protocol_id"])
    assert attempt.outcome is None and load_task_result(journal, ready.task_id) is None


def test_a05_failed_evaluation_is_registered_without_retry(lab):
    from sqlalchemy import text

    from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister

    journal, _, _, _ = lab

    def mock(req, messages):
        return (
            response({"operator": "REVERSION", "window": 2})
            if req.role is AgentId.A04
            else _hypothesis(req, messages)
        )

    runner, _ = _research(lab, mock)
    for _ in range(4):
        ready = runner.tick()
    strategy = load_task_request(journal, ready.task_id).payload["strategy"]
    db = Path(journal.engine.url.database)
    register = SyntheticExperimentRegister(db)
    params = json.loads(register.evidence(strategy["parameters_ref"]))
    snapshots = create_engine(f"sqlite:///{db.parent / 'bars.db'}")
    with snapshots.begin() as conn:
        conn.execute(text("DELETE FROM synthetic_ohlcv WHERE id=:id"), {"id": params["oos"][0]})
    snapshots.dispose()
    failed = runner.tick()
    assert failed.status == "FAILED" and runner.tick() == failed
    (attempt,) = register.attempts(strategy["protocol_id"])
    assert attempt.outcome.kind is OutcomeKind.FAILED
    assert journal.load(ready.task_id).result is None
    archive = runner.archive()["archive"]
    assert archive["evaluation"] is None and archive["failure_codes"] == ["BACKTEST_REJECTED"]
    assert archive["attempts"] == [
        {
            "attempt_id": attempt.attempt_id,
            "status": "FAILED",
            "failure_code": "INVALID_INPUT",
            "evidence_digest": None,
        }
    ]


@pytest.mark.parametrize("fault", ["missing", "limit", "stop", "rollback"])
def test_archive_fail_closed_and_atomic(lab, monkeypatch, fault):
    from poc.memory.synthetic_store import SyntheticMemoryStore
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, control, _, _ = lab

    def mock(req, messages):
        if req.role is AgentId.A04:
            return response({"operator": "REVERSION", "window": 2})
        return _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    for _ in range(5):
        done = runner.tick()
    assert done.status == "BACKTESTED"
    with pytest.raises(KeyError, match="not published"):
        runner.archive()
    strategy = load_task_request(journal, done.task_id).payload["strategy"]
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    (attempt,) = register.attempts(strategy["protocol_id"])
    if fault == "stop":
        control.stop(actor="test", reason="stop before archival")
        with pytest.raises(OperationBlocked):
            runner.tick()
        with pytest.raises(KeyError):
            runner.archive()
        return
    if fault == "rollback":
        add = SyntheticMemoryStore.add

        def abort(*args, **kwargs):
            add(*args, **kwargs)
            raise RuntimeError("after memory insert")

        with monkeypatch.context() as patch:
            patch.setattr(SyntheticMemoryStore, "add", abort)
            with pytest.raises(RuntimeError, match="after memory insert"):
                runner.tick()
        with pytest.raises(KeyError):
            runner.archive()
        with journal.engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM synthetic_memories").scalar() == 0
        assert runner.tick() == done and runner.archive()["archive"]["evaluation"] is not None
        return
    if fault == "missing":
        with journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "DELETE FROM synthetic_experiment_evidence WHERE digest=?",
                (attempt.outcome.detail,),
            )
    else:
        register.start("SYNTH-EXCESS", strategy["protocol_id"], started_at=attempt.started_at)
    assert runner.tick() == done
    archive = runner.archive()["archive"]
    assert archive["admission"] == "INELIGIBLE" and archive["evaluation"] is None
    assert archive["failure_codes"] == [
        "ATTEMPT_LIMIT_EXCEEDED" if fault == "limit" else "EVIDENCE_MISSING_OR_INVALID"
    ]
    assert archive["excluded_count"] == (1 if fault == "limit" else 0)
    assert len(register.attempts(strategy["protocol_id"])) == archive["attempt_count"]


def test_a04_rejects_tampered_protocol_before_invoking_model(lab):
    from sqlalchemy import text

    journal, _, _, _ = lab

    def mock(req, messages):
        assert req.role is not AgentId.A04
        return _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    for _ in range(3):
        runner.tick()
    with journal.engine.begin() as conn:
        conn.execute(text("UPDATE synthetic_experiment_evidence SET payload = X'00'"))
    assert runner.tick().reason == "STRATEGY_REJECTED"
    with journal.engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM aqs_lab_model_calls WHERE role='A04'")
            ).scalar_one()
            == 0
        )


def test_a04_strategy_version_rolls_back_with_successor(lab, monkeypatch):
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.scheduler.task_requests import load_task_result

    journal, _, _, _ = lab

    def mock(req, messages):
        return (
            response({"operator": "REVERSION", "window": 2})
            if req.role is AgentId.A04
            else _hypothesis(req, messages)
        )

    runner, _ = _research(lab, mock)
    for _ in range(3):
        frozen = runner.tick()

    def fail(*args, **kwargs):
        raise OSError("backtest enqueue failed")

    monkeypatch.setattr("poc.research.lab_mission.save_task_request", fail)
    with pytest.raises(OSError, match="backtest enqueue"):
        runner.tick()
    registry = LocalStrategyRegistry(Path(journal.engine.url.database))
    assert not registry.list_strategies() and len(journal.list_tasks()) == 3
    assert load_task_result(journal, frozen.task_id) is None


def test_missing_oos_archives_failure_without_strategy(lab):
    from poc.scheduler.task_requests import load_task_result

    journal, _, _, _ = lab
    runner, _ = _research(lab, _hypothesis, write_oos=False)
    runner.tick()
    drafted = runner.tick()
    failure = runner.tick()
    assert failure.status == "FAILED" and failure.reason == "DATA_OR_PROTOCOL_REJECTED"
    assert runner.tick() == failure and len(journal.list_tasks()) == 2
    assert not load_task_result(journal, drafted.task_id).ok


def test_stop_during_hypothesis_prevents_publication(lab):
    journal, control, _, _ = lab

    def mock(req, messages):
        if req.role is AgentId.A02:
            control.stop(actor="test", reason="stop during hypothesis")
        return _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    queued = runner.tick()
    with pytest.raises(OperationBlocked):
        runner.tick()
    assert runner.status() == queued and len(journal.list_tasks()) == 1


def test_freeze_rolls_back_if_successor_cannot_publish(lab, monkeypatch):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from poc.scheduler.task_requests import load_task_result
    from poc.scheduler.task_state import TaskState

    journal, _, _, _ = lab
    runner, _ = _research(lab, _hypothesis)
    runner.tick()
    drafted = runner.tick()

    def fail(*args, **kwargs):
        raise OSError("strategy enqueue failed")

    monkeypatch.setattr("poc.research.lab_mission.save_task_request", fail)
    with pytest.raises(OSError, match="strategy enqueue"):
        runner.tick()
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    assert register.protocol_ids() == () and len(journal.list_tasks()) == 2
    assert journal.load(drafted.task_id).state is TaskState.RUNNING
    assert load_task_result(journal, drafted.task_id) is None


def test_task_request_failure_rolls_back_task_creation(lab, monkeypatch):
    journal, _, mission, sessions = lab
    oos = tuple(sessions[-1] + timedelta(days=day) for day in (1, 2, 3))
    runner = mission("m1", picker("000001"), oos_sessions=oos)
    runner.start()

    def fail(*args, **kwargs):
        raise OSError("simulated request storage failure")

    monkeypatch.setattr("poc.research.lab_mission.save_task_request", fail)
    with pytest.raises(OSError, match="storage failure"):
        runner.tick()
    assert journal.list_tasks() == [] and runner.status().status == "SELECTING"
    with journal.engine.connect() as conn:
        assert (
            conn.exec_driver_sql("SELECT COUNT(*) FROM m04_discussion_sessions").scalar_one() == 0
        )


@pytest.mark.parametrize("middle, expected", [(10, "NO_OP"), (11, "QUEUED")])
def test_viability_discussion_changes_task_admission(lab, tmp_path, middle, expected):
    from poc.scheduler.discussion import SyntheticDiscussion

    journal, _, mission, sessions = lab
    path = tmp_path / "data" / "000001.csv"
    header = path.read_text(encoding="utf-8").splitlines()[0]
    rows = [
        f"{day.date()},000001,{close},{close},{close},{close},100"
        for day, close in zip(sessions, (10, middle, 10), strict=True)
    ]
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    seen = []
    oos = tuple(sessions[-1] + timedelta(days=day) for day in (1, 2, 3))
    run = mission("viability", picker("000001", seen=seen), oos_sessions=oos)
    run.start()
    state = run.tick()
    assert state.status == expected and seen == [AgentId.A01, AgentId.A00]
    if expected == "NO_OP":
        assert state.reason == "UNINFORMATIVE_TRAINING" and journal.list_tasks() == []
    else:
        assert len(journal.list_tasks()) == 1
    with journal.engine.connect() as conn:
        raw = conn.exec_driver_sql("SELECT evidence FROM aqs_lab_selection").scalar_one()
    evidence = json.loads(raw)
    review = evidence["viability_review"]
    session = SyntheticDiscussion(Path(journal.engine.url.database)).load(review["session_id"])
    assert session["status"] == "CONCLUDED" and session["max_rounds"] == 1
    assert session["statements"][0]["evidence_refs"] == evidence["snapshot_refs"]
    assert review["decision"] == ("PROCEED" if expected == "QUEUED" else "REJECT")


# --- V3.3 T01: unified failure semantics and second-round selection ---------

# The positive F1 feedback control must have an independently completed validation trade.
_F1_TRAIN_TICKS = [1000, 1001, 999, 998, 1040, 1050, 1060, 1000, 1020, 1030, 1020, 1050]
_F1_OOS_TICKS = [1000, 1010, 1020, 980, 970, 960, 950, 940, 930, 920]
_F1_SECOND_TRAIN = [1000, 990, 980, 970, 960, 950, 940, 920, 910, 900, 930, 900]
_F1_SECOND_OOS = [900, 890, 880, 910, 920, 920, 920, 920, 920, 920]


def _f1_setup(lab, tmp_path):
    """Build the F1 calendar: 12 train + 10 OOS + 1 gap day per round, per symbol."""
    journal, _, _, _ = lab
    root = Path(journal.engine.url.database).parent
    config = root / "evaluation.json"
    config.write_bytes(Path("config/evaluation_defaults.json").read_bytes())
    base = datetime(2026, 10, 1, 15, tzinfo=SHANGHAI)
    calendar = tuple(base + timedelta(days=i) for i in range(62))
    train1, oos1 = calendar[:12], calendar[13:23]
    train2, oos2 = calendar[24:36], calendar[37:47]

    def row(day, symbol, p):
        return (
            f"{day.date()},{symbol},{p // 100}.{p % 100:02d},{p // 100}.{p % 100:02d},"
            f"{p // 100}.{p % 100:02d},{p // 100}.{p % 100:02d},100"
        )

    header = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
    # Symbol 000001 is the first-round momentum candidate; symbol 000002 is the second-round
    # declining candidate. Each file carries only days before that round's cutoff.
    rows1 = [
        row(d, "000001", p)
        for d, p in zip(train1 + oos1, _F1_TRAIN_TICKS + _F1_OOS_TICKS, strict=True)
    ]
    rows2 = [
        row(d, "000002", p)
        for d, p in zip(train2 + oos2, _F1_SECOND_TRAIN + _F1_SECOND_OOS, strict=True)
    ]
    (root / "data" / "000001.csv").write_text(header + "\n".join(rows1) + "\n", encoding="utf-8")
    (root / "data" / "000002.csv").write_text(header + "\n".join(rows2) + "\n", encoding="utf-8")
    return {
        "root": root,
        "config": config,
        "calendar": calendar,
        "train1": train1,
        "oos1": oos1,
        "train2": train2,
        "oos2": oos2,
    }


def _f1_mock(seen, second_decision="SELECT"):
    """Model fixture: real evaluation/archiving stay untouched; only decisions are injected."""

    def mock(req, messages):
        if req.role is AgentId.A01:
            features = json.loads(messages[-1].content)
            return response({"ref": next(iter(features))})
        if req.role is AgentId.A00:
            features = json.loads(messages[-1].content)
            if req.round_no == 2 and isinstance(features, dict) and "opportunities" in features:
                seen["payload"] = messages[-1].content
                seen["feedback"] = features["feedback"]
                seen["opportunities"] = features["opportunities"]
                if second_decision == "NO_OP":
                    return response({"decision": "NO_OP", "ref": None})
                # Pick the first opportunity with its reason (last entry) as the decline signal.
                pick = next(iter(features["opportunities"]))
                return response({"decision": "SELECT", "ref": pick})
            return response({"decision": "SELECT", "ref": req.refs[0]})
        if req.role is AgentId.A02:
            features = json.loads(messages[-1].content)
            opportunity = features["opportunity"] if isinstance(features, dict) else features
            reason = opportunity[-1]
            method = "MOMENTUM" if reason == "CLOSE_RISE" else "REVERSION"
            return response({"ref": req.refs[0], "method": method})
        if req.role is AgentId.A04:
            features = json.loads(messages[-1].content)
            return response({"operator": features["operator"], "window": features["window"]})
        return response({"decision": "SELECT", "ref": req.refs[0]})

    return mock


def _f1_runner(lab, env, name, mock):
    _, _, mission, _ = lab
    return mission(
        name,
        mock,
        symbols=("000002", "000001"),
        training_sessions=env["train1"],
        as_of=env["train1"][-1],
        oos_sessions=env["oos1"],
        second_sessions=env["train2"],
        second_oos_sessions=env["oos2"],
        session_calendar=env["calendar"],
        evaluation_config=env["config"],
    )


@pytest.mark.parametrize(
    "review_case",
    [
        "baseline",
        "stop_changed",
        "stop_missing",
        "corrupt",
        "dual",
        "zero_volume",
        "missing_quotes",
    ],
)
def test_v33_t07_cli_provisioned_host(lab, tmp_path, monkeypatch, capsys, review_case):
    from scripts import run_autonomous_research as cli

    main = cli.main
    if review_case == "dual":
        original_mock = cli._mock

        def decline_second(request, messages):
            if request.role is AgentId.A00 and request.round_no == 2:
                return Fixture(
                    Outcome.RESPONSE,
                    "review",
                    json.dumps({"decision": "NO_OP", "ref": None}),
                    Usage(0, 0),
                )
            return original_mock(request, messages)

        monkeypatch.setattr(cli, "_mock", decline_second)
    journal, control, _, _ = lab
    env = _f1_setup(lab, tmp_path)
    if review_case in {"zero_volume", "missing_quotes"}:
        second = env["root"] / "data" / "000002.csv"
        rows = second.read_text(encoding="utf-8").splitlines()
        if review_case == "zero_volume":
            rows = [rows[0], *(row.rsplit(",", 1)[0] + ",0" for row in rows[1:])]
        else:
            rows = [rows[0], *rows[2:]]
        second.write_text("\n".join(rows) + "\n", encoding="utf-8")
    control.set_operation_mode(
        "AUTONOMOUS", actor="test", reason="local fixture", human_confirmed=True
    )
    host = tmp_path / "host.json"
    host.write_text(
        json.dumps(
            {
                "schema": "AQS.LocalFixtureHost.v1",
                "symbols": ["000001", "000002"],
                "calendar": [day.isoformat() for day in env["calendar"]],
                "root": "data",
                "database": "tasks.db",
                "snapshots": "bars.db",
                "evaluation_config": "evaluation.json",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AQS_V33_LAB_HOST", str(host))
    spec = tmp_path / "mission.json"
    body = json.loads(Path("config/examples/v33_lab.json").read_text(encoding="utf-8"))
    body["limits"].update(
        rounds=2 if review_case in {"dual", "zero_volume", "missing_quotes"} else 1,
        candidate_count=2,
        strategy_trials_per_round=1,
    )
    spec.write_text(json.dumps(body), encoding="utf-8")
    before = {
        file.name: file.read_bytes()
        for file in (host, spec, tmp_path / "tasks.db", tmp_path / "bars.db")
    }
    assert main(["plan", "--spec", str(spec), "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["state"] == "PLANNED"
    assert before == {
        file.name: file.read_bytes()
        for file in (host, spec, tmp_path / "tasks.db", tmp_path / "bars.db")
    }
    assert not journal.list_tasks()
    assert main(["run", "--spec", str(spec), "--mock"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["run_id"] and result["round_refs"] and result["evidence_index"]
    assert result["admitted_count"] == 0
    assert journal.list_tasks()
    count = len(journal.list_tasks())
    if review_case in {"stop_changed", "stop_missing"}:
        # Invalid evaluation content must not prevent independent emergency stop.
        config = json.loads(env["config"].read_text(encoding="utf-8"))
        config["strategy"]["max_drawdown_pct"] = "19"
        env["config"].write_text(json.dumps(config), encoding="utf-8")
        if review_case == "stop_missing":
            env["config"].rename(env["config"].with_suffix(".unavailable"))
        assert main(["stop", "--mission", body["mission_id"]]) == 0
        assert json.loads(capsys.readouterr().out)["state"] == "BLOCKED"
        assert control.snapshot().status == "STOPPING"
        assert len(journal.list_tasks()) == count
        return
    if review_case == "corrupt":
        with journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE aqs_lab_archives SET payload=? WHERE mission=?", (b"{}", body["mission_id"])
            )
        for args in (
            ["status", "--mission", body["mission_id"]],
            ["archive", "--mission", body["mission_id"]],
            ["run", "--spec", str(spec), "--mock"],
        ):
            assert main(args) in (0, 4)
            damaged = json.loads(capsys.readouterr().out)
            assert (
                damaged["state"] == "BLOCKED" and damaged["reason"] == "ARCHIVE_EVIDENCE_MISMATCH"
            )
            assert not damaged["round_refs"]
        assert len(journal.list_tasks()) == count
        return
    if review_case in {"dual", "zero_volume", "missing_quotes"}:
        assert result["state"] == "NO_OP"
        assert len(result["archives"]) == 2
        first, second = result["archives"]
        assert second["archive"]["terminal_status"] == "NO_OP"
        assert second["archive"]["previous_archive_digest"] == first["digest"]
        if review_case != "dual":
            assert "NO_CANDIDATES" in second["archive"]["failure_codes"]
        assert main(["run", "--spec", str(spec), "--mock"]) == 0
        repeated = json.loads(capsys.readouterr().out)
        assert repeated["archives"] == result["archives"] and repeated["usage"] == result["usage"]
        assert len(journal.list_tasks()) == count
        return
    assert main(["status", "--mission", body["mission_id"]]) == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == result["run_id"]
    assert main(["archive", "--mission", body["mission_id"]]) == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == result["run_id"]
    assert main(["run", "--spec", str(spec), "--mock"]) == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == result["run_id"]
    assert len(journal.list_tasks()) == count
    # Read-only plan sees the previous reservation and advances to the next authorized window.
    body["mission_id"] = "v33-lab-next"
    spec.write_text(json.dumps(body), encoding="utf-8")
    db_bytes = (tmp_path / "tasks.db").read_bytes()
    assert main(["plan", "--spec", str(spec), "--dry-run"]) == 0
    next_plan = json.loads(capsys.readouterr().out)
    assert next_plan["plan"]["windows"][0]["train"][0] > plan["plan"]["windows"][0]["oos"][-1]
    assert (tmp_path / "tasks.db").read_bytes() == db_bytes
    body["mission_id"] = "v33-lab-001"
    body["limits"]["wall_seconds"] += 1
    spec.write_text(json.dumps(body), encoding="utf-8")
    assert main(["run", "--spec", str(spec), "--mock"]) == 2
    assert json.loads(capsys.readouterr().out)["state"] == "REJECTED"
    assert len(journal.list_tasks()) == count
    assert main(["stop", "--mission", body["mission_id"]]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "BLOCKED"
    assert main(["tick", "--mission", body["mission_id"]]) == 2
    assert json.loads(capsys.readouterr().out)["state"] == "REJECTED"
    assert len(journal.list_tasks()) == count


def test_v33_t01_enhanced_feedback_equivalence(lab, tmp_path):
    from poc.research.feedback_semantics import FEEDBACK_SCHEMA, normalize_feedback

    env = _f1_setup(lab, tmp_path)
    seen = {}
    out = _f1_runner(lab, env, "f1-equivalence", _f1_mock(seen)).run()
    print("OUT", out.get("status"), out.get("reason"))
    assert out["status"] != "INCOMPLETE", out
    assert out["assets_admitted"] == 0 and out["model_source"] == "MOCK"
    first, second = out["archives"]
    a, b = first["archive"], second["archive"]
    assert a["terminal_status"] == "BACKTESTED"
    assert a["evaluation"]["stock_evaluation"]["failure_codes"] == ["RETURN_HARD_LINE"]
    assert a["failure_codes"] == ["RETURN_HARD_LINE"]
    oos = a["evaluation"]["oos"]
    assert (
        oos["fills"],
        oos["completed_trades"],
        oos["fees"],
        oos["final_equity"],
        oos["net_return"],
    ) == (2, 1, 14, 9936, "-4/625")
    # Round two really reaches A00 with a legal new declining candidate.
    assert seen["opportunities"], "round two never offered an opportunity"
    fb = seen["feedback"]
    assert fb["failure_semantics"]["schema"] == FEEDBACK_SCHEMA
    sem = fb["failure_semantics"]
    assert sem["raw_codes"] == ["RETURN_HARD_LINE"]
    assert sem["causes"] == ["BELOW_OR_EQUAL_CASH"]
    assert sem["stop_reason"] == "BELOW_OR_EQUAL_CASH_ALLOWS_NEXT_SELECTION"
    assert fb["oos"]["net_return"] == "-4/625" and fb["oos"]["fills"] == 2
    assert fb["oos"]["completed_trades"] == 1
    assert fb["status"] == "BACKTESTED" and fb["failure_codes"] == ["RETURN_HARD_LINE"]
    assert fb["fixture_mode"] == "V33_ENHANCED"
    assert "SELECT_NEW_OPPORTUNITY" in sem["allowed_actions"]
    assert "NO_OP" in sem["allowed_actions"]
    assert "NO_FALSIFICATION_CLAIM" not in sem["allowed_actions"]
    assert "NO_MODEL_RETRY" not in sem["allowed_actions"]
    assert any(values[-1] == "CLOSE_FALL" for values in seen["opportunities"].values())
    assert b["previous_archive_digest"] == first["digest"]
    assert b["method"] == "REVERSION" and b["round_no"] == 2
    assert b["attempt_count"] == 1
    # The bounded model prompt keeps the decision fields; full digests stay in the archive.
    assert len(seen["payload"]) <= 1600
    assert fb["archive_digest"] != first["digest"]
    assert fb["archive_digest"] == first["digest"][:12]
    # Same OOS under legacy code names yields identical derived cause and allowed actions.
    legacy_eval = {"oos": oos, "failure_codes": ["CASH_BASELINE_NOT_EXCEEDED"]}
    enhanced_eval = {"oos": oos, "failure_codes": ["RETURN_HARD_LINE"]}
    legacy = normalize_feedback(legacy_eval, ["CASH_BASELINE_NOT_EXCEEDED"], "VALID")
    enhanced = normalize_feedback(enhanced_eval, ["RETURN_HARD_LINE"], "VALID")
    assert legacy["causes"] == enhanced["causes"] == ["BELOW_OR_EQUAL_CASH"]
    assert legacy["allowed_actions"] == enhanced["allowed_actions"]
    # Old archive bytes stay verifiable: archive digest still matches its payload.
    from hashlib import sha256

    from poc.research.lab_strategy import encode

    for arc in out["archives"]:
        assert sha256(encode(arc["archive"])).hexdigest() == arc["digest"]


def test_v33_t01_legacy_archive_equivalence(lab, tmp_path):
    """A legacy (non-enhanced) archive read through the V2 adapter, and an old-shape archive."""
    from poc.research.feedback_semantics import normalize_feedback

    journal, _, mission, _ = lab
    # Legacy attempt summarizer shape from before the enhanced evaluation existed.
    legacy_oos = {
        "net_return": "-4/625",
        "max_drawdown": "14/10000",
        "fees": 14,
        "fills": 2,
        "completed_trades": 1,
        "final_equity": 9936,
        "evidence_refs": ["archive-digest"],
        "eligible_after": None,
    }
    legacy_eval = {"oos": legacy_oos}
    legacy_codes = [
        "CASH_BASELINE_NOT_EXCEEDED",
        "RETURN_BELOW_PLACEHOLDER",
        "TOO_FEW_COMPLETED_TRADES",
    ]
    legacy_sem = normalize_feedback(legacy_eval, legacy_codes, "VALID")
    enhanced_sem = normalize_feedback(legacy_eval, ["RETURN_HARD_LINE"], "VALID")
    # The explicit sample failure cannot be erased by the cash loss code.
    assert legacy_sem["causes"] == ["INSUFFICIENT_SAMPLE"]
    assert "NO_FALSIFICATION_CLAIM" in legacy_sem["allowed_actions"]
    assert "SELECT_NEW_OPPORTUNITY" not in legacy_sem["allowed_actions"]
    assert enhanced_sem["causes"] == ["BELOW_OR_EQUAL_CASH"]
    assert "SELECT_NEW_OPPORTUNITY" in enhanced_sem["allowed_actions"]
    matched = normalize_feedback(legacy_eval, ["CASH_BASELINE_NOT_EXCEEDED"], "VALID")
    assert matched["causes"] == enhanced_sem["causes"]
    assert matched["allowed_actions"] == enhanced_sem["allowed_actions"]

    # Real legacy archive through the read adapter, with a 3-session OOS.
    sessions = tuple(datetime(2026, 1, day, 15, tzinfo=SHANGHAI) for day in (5, 6, 7))
    oos = tuple(sessions[-1] + timedelta(days=day) for day in (1, 2, 3))
    path = Path(journal.engine.url.database).parent / "data" / "000001.csv"
    with path.open("a", encoding="utf-8") as stream:
        stream.writelines(
            f"{day.date()},000001,{p},{p},{p},{p},100\n"
            for day, p in zip(oos, (10, 9, 8), strict=True)
        )
    runner = mission("legacy-archive", _f1_mock({}), symbols=("000001",), oos_sessions=oos)
    runner.start()
    for _ in range(12):
        state = runner.tick()
        if state.status == "BACKTESTED":
            try:
                runner.archive()
            except KeyError:
                continue
            break
    assert state.status == "BACKTESTED", state
    archived = runner.archive()["archive"]
    assert "stock_evaluation" not in archived["evaluation"], archived["evaluation"].keys()
    assert archived["evaluation"]["oos"]["net_return"] != ""
    assert archived["failure_codes"] == ["CASH_BASELINE_NOT_EXCEEDED", "TOO_FEW_COMPLETED_TRADES"]
    adapter = normalize_feedback(archived["evaluation"], archived["failure_codes"], "VALID")
    assert adapter["schema"] == "FeedbackV2" and adapter["raw_codes"] == archived["failure_codes"]
    assert adapter["causes"] == ["NO_FILL", "INSUFFICIENT_SAMPLE"]
    assert "NO_FALSIFICATION_CLAIM" in adapter["allowed_actions"]
    assert "NO_OP" in adapter["allowed_actions"]
    assert "DIAGNOSE_LIQUIDITY" in adapter["allowed_actions"]
    assert "SELECT_NEW_OPPORTUNITY" not in adapter["allowed_actions"]
    # The adapter result is deterministic for the stored archive (no silent reinterpretation).
    replay = normalize_feedback(archived["evaluation"], archived["failure_codes"], "VALID")
    assert replay == adapter
    # The legacy three-session fixture is marked as a historical control, never a V3.3 run.
    assert runner._feedback()["fixture_mode"] == "LEGACY_FIXTURE"


@pytest.mark.parametrize(
    "case",
    [
        "above_cash_below_target",
        "no_fill",
        "insufficient_sample",
        "missing_evidence",
        "invalid_evidence",
        "no_new_opportunity",
        "stop",
        "drawdown",
    ],
)
def test_v33_t01_feedback_causes_and_actions(case):
    from poc.research.feedback_semantics import normalize_feedback

    oos = {
        "net_return": "-4/625",
        "fills": 2,
        "completed_trades": 1,
        "fees": 14,
        "final_equity": 9936,
        "evidence_refs": ["archive-digest"],
        "eligible_after": None,
    }
    evaluation = {"failure_codes": [], "stock_evaluation": {"failure_codes": []}}

    def case_oos(**changes):
        return {**evaluation, "oos": {**oos, **changes}}

    if case == "above_cash_below_target":
        result = normalize_feedback(
            case_oos(net_return="1/100", fills=4, completed_trades=2),
            ["RETURN_BELOW_PLACEHOLDER"],
            "VALID",
        )
        assert result["causes"] == ["BELOW_TARGET"]
        assert "BELOW_OR_EQUAL_CASH" not in result["causes"]
        assert "SELECT_NEW_OPPORTUNITY" not in result["allowed_actions"]
        assert result["allowed_actions"] == ["RECORD_ONLY"]
    elif case == "no_fill":
        result = normalize_feedback(
            case_oos(fills=0, completed_trades=0, net_return="0", fees=0, final_equity=10000),
            ["BELOW_OR_EQUAL_CASH"],
            "VALID",
        )
        assert result["causes"] == ["NO_FILL"], result
        assert result["fill_count"] == 0 and result["completed_trades"] == 0
        assert result["allowed_actions"] == [
            "NO_OP",
            "KEEP_COST_AND_ZERO_FILL_FACT",
            "DIAGNOSE_LIQUIDITY",
        ] or set(result["allowed_actions"]) == {
            "KEEP_COST_AND_ZERO_FILL_FACT",
            "NO_OP",
            "DIAGNOSE_LIQUIDITY",
        }
    elif case == "insufficient_sample":
        result = normalize_feedback(
            case_oos(fills=1, completed_trades=0, net_return="0"),
            ["BELOW_OR_EQUAL_CASH"],
            "VALID",
        )
        assert result["causes"] == ["INSUFFICIENT_SAMPLE"]
        assert "NO_FALSIFICATION_CLAIM" in result["allowed_actions"]
        assert "BELOW_OR_EQUAL_CASH" not in result["causes"]
    elif case == "missing_evidence":
        result = normalize_feedback(None, [], "MISSING")
        assert result["causes"] == ["INVALID_EVIDENCE"]
        assert result["sufficiency"] == "missing"
        assert result["allowed_actions"] == ["PRESERVE_RAW", "PAUSE_DEPENDENT_RESEARCH"]
        assert result["net_return"] is None and result["cash_baseline"] == "0"
    elif case == "invalid_evidence":
        result = normalize_feedback({"oos": oos}, ["WEIRD_NEW_CODE"], "INVALID")
        assert result["causes"] == ["INVALID_EVIDENCE", "UNMAPPED_CAUSE"]
        assert result["raw_codes"] == ["WEIRD_NEW_CODE"]
    elif case == "no_new_opportunity":
        result = normalize_feedback(
            {"failure_codes": [], "stock_evaluation": {"failure_codes": []}, "oos": oos},
            ["BELOW_OR_EQUAL_CASH", "NO_NEW_EVIDENCE"],
            "VALID",
        )
        assert result["causes"] == ["BELOW_OR_EQUAL_CASH", "NO_NEW_EVIDENCE"]
        assert "WAIT_NEW_DATA" in result["allowed_actions"]
        assert "STOP" in result["allowed_actions"]
        assert result["stop_reason"] == "NO_NEW_EVIDENCE"
    elif case == "stop":
        result = normalize_feedback(evaluation, ["RETURN_HARD_LINE", "STOP"], "VALID")
        assert result["causes"][0] == "SAFETY_OR_AUTH_BLOCK"
        assert "NO_MODEL_RETRY" in result["allowed_actions"]
        assert "SELECT_NEW_OPPORTUNITY" not in result["allowed_actions"]
    else:  # drawdown: risk limit outranks the cash-baseline research action
        result = normalize_feedback(
            evaluation,
            ["DRAWDOWN_HARD_LINE", "RETURN_HARD_LINE"],
            "VALID",
        )
        assert result["causes"][0] == "RISK_LIMIT"
        assert "REJECT_CANDIDATE" in result["allowed_actions"]
        assert "SELECT_NEW_OPPORTUNITY" not in result["allowed_actions"]


def test_v33_t01_contradictory_legacy_codes_rejected():
    from poc.research.feedback_semantics import normalize_feedback

    oos = {
        "net_return": "-4/625",
        "fills": 2,
        "completed_trades": 1,
        "fees": 14,
        "final_equity": 9936,
        "evidence_refs": ["archive-digest"],
        "eligible_after": None,
    }
    evaluation = {"failure_codes": [], "stock_evaluation": {"failure_codes": []}, "oos": oos}
    # Return below cash is consistent with the legacy cash code, but not with BELOW_TARGET.
    assert normalize_feedback(evaluation, ["CASH_BASELINE_NOT_EXCEEDED"], "VALID")["causes"] == [
        "BELOW_OR_EQUAL_CASH"
    ]
    with pytest.raises(ValueError, match="contradicts"):
        normalize_feedback(evaluation, ["BELOW_TARGET"], "VALID")
    profitable = {**evaluation, "oos": {**oos, "net_return": "1/100"}}
    # Positive return contradicts a cash-baseline failure code.
    with pytest.raises(ValueError, match="contradicts"):
        normalize_feedback(profitable, ["RETURN_HARD_LINE"], "VALID")
    with pytest.raises(ValueError, match="contradicts"):
        normalize_feedback(profitable, ["CASH_BASELINE_NOT_EXCEEDED"], "VALID")


# --- V3.3 T03: archive and audit re-derive the same immutable FoldPlan -------------


def _t03_mock(req, messages):
    if req.role == AgentId.A01:
        features = json.loads(messages[-1].content)
        return response({"ref": next(iter(features))})
    if req.role == AgentId.A00:
        return response({"decision": "SELECT", "ref": req.refs[0]})
    if req.role == AgentId.A02:
        return response({"ref": req.refs[0], "method": "MOMENTUM"})
    if req.role == AgentId.A04:
        features = json.loads(messages[-1].content)
        return response({"operator": features["operator"], "window": features["window"]})
    return response({"decision": "SELECT", "ref": req.refs[0]})


def test_v33_t03_archive_and_audit_share_the_frozen_fold_plan(lab, tmp_path):
    """Archive and audit recompute along the same frozen V2 FoldPlan; tampering rejects."""
    from hashlib import sha256

    from poc.audit.lab_stock_review import review_stock_archive
    from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
    from poc.backtest.lab_stock_evaluation import summarize_stock_evaluation
    from poc.research.lab_archive import summarize_attempts
    from poc.research.lab_strategy import encode
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    env = _f1_setup(lab, tmp_path)
    journal, _, _, _ = lab
    runner = _f1_runner(lab, env, "t03-plan", _t03_mock)
    out = runner.run()
    assert out["status"] != "INCOMPLETE", out
    first = out["archives"][0]
    archive = first["archive"]
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    (attempt,) = archive["attempts"]
    ledger = json.loads(register.evidence(attempt["evidence_digest"]))
    plan = ledger["fold_plan"]
    summary = archive["evaluation"]["stock_evaluation"]
    # V2 FoldPlan: 6 fit + 1 purge + 5 score days, step 5; 12 training sessions give one fold.
    assert plan["schema"] == "FOLD_PLAN_V2" and plan["step_sessions"] == 5
    assert plan["fold_count"] == len(ledger["rolling_training"]) == 1
    fold = plan["folds"][0]
    assert fold["fit_span"] == [0, 6] and fold["purge_span"] == [6, 7]
    assert fold["score_span"] == [7, 12]
    assert summary["fold_plan"]["plan_digest"] == plan["plan_digest"]
    assert summary["fold_method"] == "FROZEN_FOLD_PLAN_V2_NO_REFIT"
    record_fold = summary["rolling_folds"][0]
    assert record_fold["score_span"] == fold["score_span"]
    assert summary["run_status"] in ("COMPLETED", "INVALID_OR_EMPTY")
    assert summary["admission"] == archive["admission"] == "INELIGIBLE"
    # The archived rolling summary carries the fold record (score bounds, hold, fills).
    assert archive["evaluation"]["rolling_training"][0]["fold_record"] == record_fold
    # Audit passes on the untouched archive, then rejects a tampered FoldPlan view.
    root = Path(journal.engine.url.database).parent
    args = (
        journal,
        register,
        LocalStrategyRegistry(Path(journal.engine.url.database)),
        FrozenOHLCVStore(root / "bars.db"),
        SyntheticReviewLedger(root / "audit.db"),
    )
    now = datetime.now(UTC)
    good = review_stock_archive(*args, first, now=now)
    assert good.decision is ReviewDecision.INCONCLUSIVE
    # Archive-level recomputation (same inputs as the audit) yields the identical summary.
    params = json.loads(register.evidence(register.protocol(archive["protocol_id"]).parameters_ref))
    # Re-read the frozen strategy through the task journal, the same path the audit uses.
    strategy_obj = None
    for task_id in (archive["task_id"],):
        req = load_task_request(journal, task_id)
        if req is not None and req.kind == "lab_backtest":
            strategy_obj = req.payload["strategy"]
    assert strategy_obj is not None
    _a, _c, recomputed = summarize_attempts(
        register,
        archive["protocol_id"],
        result_digest=attempt["evidence_digest"],
        strategy=strategy_obj,
    )
    assert recomputed is not None
    assert recomputed["stock_evaluation"] == summary
    assert recomputed["failure_codes"] == archive["failure_codes"]
    # Version conflict: the frozen policy refuses another version rather than degrading.
    wrong = json.loads(json.dumps(params["draft"]["evaluation_policy"]))
    wrong["version"] = "LAB_STOCK_EVAL_V9"
    with pytest.raises(ValueError, match="policy mismatch"):
        summarize_stock_evaluation(
            ledger["training"],
            ledger["oos"],
            [
                {"kind": "DOUBLE_FEES", "status": "COMPLETED"},
                {"kind": "THRESHOLD_PLUS_ONE", "status": "COMPLETED"},
            ],
            wrong,
            rolling=ledger["rolling_training"],
        )
    # A re-forged FoldPlan (changed score window, digest recomputed) fails verification.
    forged = json.loads(json.dumps(plan))
    forged["folds"][0]["score_span"] = [6, 11]
    body = {k: v for k, v in forged.items() if k != "plan_digest"}
    forged["plan_digest"] = sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert forged["plan_digest"] != plan["plan_digest"]
    # Fabricate an archive whose evaluation carries the forged plan and audit it: REJECT.
    tampered = json.loads(json.dumps(archive))
    tampered["evaluation"]["stock_evaluation"]["fold_plan"]["plan_digest"] = forged["plan_digest"]
    bad = review_stock_archive(
        *args,
        {"archive": tampered, "digest": sha256(encode(tampered)).hexdigest()},
        now=now,
    )
    assert bad.decision is ReviewDecision.REJECT
    assert args[4].verify() == 2


# --- V3.3 T04: one hypothesis, fingerprints and real strategy identity ---------------


def _t04_runner(lab, mock, *, name, symbols=("000001",), **options):
    journal, _, mission, sessions = lab
    oos = tuple(day + timedelta(days=7) for day in sessions)
    path = Path(journal.engine.url.database).parent / "data" / "000001.csv"
    if str(oos[0].date()) not in path.read_text(encoding="utf-8"):
        with path.open("a", encoding="utf-8") as stream:
            stream.writelines(f"{day.date()},000001,10,10.5,11,10,100\n" for day in oos)
    runner = mission(name, mock, symbols=symbols, oos_sessions=oos, **options)
    runner.start()
    return runner, oos


def _t04_count_tasks(journal):
    return len(journal.list_tasks())


def _t04_mock(
    method="MOMENTUM", *, seen=None, a02_features=None, a04_features=None, a02_features_a04=None
):
    def mock(req, messages):
        if req.role is AgentId.A02:
            if a02_features is not None:
                a02_features.append(json.loads(messages[-1].content))
            if method == "bad":
                return response({"ref": req.refs[0], "method": "SCALPING"})
            return response({"ref": req.refs[0], "method": method})
        if req.role is AgentId.A04:
            if a04_features is not None:
                a04_features.append(json.loads(messages[-1].content))
            features = json.loads(messages[-1].content)
            return response({"operator": features["operator"], "window": 2})
        return picker("000001")(req, messages)

    return mock


def _t04_archive(journal, runner, *, max_ticks=16):
    """Drive one terminal mission robustly and return its archive (if published)."""
    state = runner.status()
    for _ in range(max_ticks):
        state = runner.tick()
        if state.status in ("BACKTESTED", "FAILED", "NO_OP", "CANCELLED"):
            try:
                return state, runner.archive()["archive"]
            except KeyError:
                continue
    return state, None


@pytest.mark.parametrize("method", ["MOMENTUM", "REVERSION"])
def test_v33_t04_a02_chooses_real_method_in_uptrend_and_chain_agrees(lab, method):
    """A02 may propose REVERSION on an up move; queue, protocol, code and memory agree."""
    from poc.research.lab_strategy import load_lab_strategy
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, _, _, _ = lab
    runner, _ = _t04_runner(lab, _t04_mock(method), name=f"t04-{method.lower()}")
    queued_state = runner.tick()
    assert queued_state.status == "QUEUED", queued_state
    queued = load_task_request(journal, queued_state.task_id).payload
    # The up move (close_change 1/5) is recorded; the method is exactly what A02 decided.
    assert queued["candidates"][queued["opportunity_id"]][1] == "1/5"
    # The scan never fills a final method: it is decided by A02 when the draft is made.
    assert "method" not in queued
    keys = queued["keys"]
    assert set(keys) == {"opportunity", "hypothesis_key", "strategy_digest", "experiment_key"}
    assert len(keys["opportunity"]) == 64
    assert keys["hypothesis_key"] is None
    assert keys["strategy_digest"] is None and keys["experiment_key"] is None
    # Rebuilding the same mission does not re-decide or create another task.
    assert runner.status() == queued_state
    assert len(journal.list_tasks()) == 1

    draft_state = runner.tick()
    assert draft_state.status == "DRAFTED", draft_state
    draft = load_task_request(journal, draft_state.task_id).payload["draft"]
    assert draft["method"] == method
    assert (
        draft["signal"].startswith("follow" if method == "MOMENTUM" else "fade")
        and "close" in draft["signal"]
    )
    frozen_state = runner.tick()
    assert frozen_state.status == "FROZEN", frozen_state
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    frozen_payload = load_task_request(journal, frozen_state.task_id).payload
    protocol = register.protocol(frozen_payload["protocol_id"])
    assert frozen_payload["method"] == method
    frozen_key = frozen_payload["keys"]["hypothesis_key"]
    assert len(frozen_key) == 64 and frozen_key != keys["opportunity"]
    frozen_record = json.loads(register.evidence(protocol.parameters_ref))["draft"]
    assert frozen_record["method"] == method
    assert frozen_record["keys"]["hypothesis_key"] == frozen_key

    ready = runner.tick()
    assert ready.status == "STRATEGY_READY", ready
    strategy = load_task_request(journal, ready.task_id).payload["strategy"]
    assert strategy["spec"]["operator"] == method
    assert strategy["keys"]["hypothesis_key"] == frozen_key
    from poc.research.research_identity import strategy_digest

    assert strategy["keys"]["strategy_digest"] == strategy_digest(
        strategy["code_digest"], strategy["compiler"]
    )
    assert len(strategy["keys"]["experiment_key"] or "") == 64
    code = load_lab_strategy(
        LocalStrategyRegistry(Path(journal.engine.url.database)),
        register,
        strategy,
        expected_digest=journal.load(
            load_task_request(journal, ready.task_id).payload["parent"]
        ).result,
    )
    assert f'"mode": "{"breakout" if method == "MOMENTUM" else "reversion"}"' in code

    done = runner.tick()
    assert done.status == "BACKTESTED", done
    assert runner.tick() == done  # terminal tick publishes the archive
    archive = runner.archive()["archive"]
    assert archive["method"] == method
    assert archive["keys"]["experiment_key"] == strategy["keys"]["experiment_key"]
    with journal.engine.connect() as conn:
        content = conn.exec_driver_sql(
            "SELECT content FROM synthetic_memories WHERE memory_id=?", (archive["memory_id"],)
        ).scalar_one()
    stored = json.loads(content)
    assert stored["method"] == method
    assert stored["keys"] == strategy["keys"]
    # Selection runs inline; the four scheduled stages must each exist exactly once.
    assert runner.tick() == done and runner.archive()["archive"] == archive
    assert sorted(
        load_task_request(journal, task.task_id).kind for task in journal.list_tasks()
    ) == ["lab_backtest", "lab_freeze", "lab_hypothesis", "lab_strategy"]


def test_v33_t04_same_opportunity_two_permitted_methods_register_independently(lab):
    """One opportunity, two permitted methods: two independent tasks and protocols."""
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    journal, _, _, _ = lab
    runner_a, _ = _t04_runner(lab, _t04_mock("MOMENTUM"), name="t04-a")
    state_a = runner_a.tick()
    draft_a = runner_a.tick()
    assert draft_a.status == "DRAFTED"
    runner_b, _ = _t04_runner(lab, _t04_mock("REVERSION"), name="t04-b")
    state_b = runner_b.tick()
    assert state_a.status == state_b.status == "QUEUED", (state_a, state_b)
    a = load_task_request(journal, state_a.task_id).payload
    b = load_task_request(journal, state_b.task_id).payload
    # Same opportunity key, distinct hypothesis keys, distinct task ids.
    assert a["opportunity_id"] == b["opportunity_id"]
    assert a["keys"]["opportunity"] == b["keys"]["opportunity"]
    assert a["keys"]["hypothesis_key"] is b["keys"]["hypothesis_key"] is None
    draft_b = runner_b.tick()
    assert draft_b.status == "DRAFTED"
    assert (
        load_task_request(journal, draft_a.task_id).payload["draft"]["keys"]["hypothesis_key"]
        != load_task_request(journal, draft_b.task_id).payload["draft"]["keys"]["hypothesis_key"]
    )
    assert state_a.task_id != state_b.task_id
    archives = {}
    for method, runner, expected in (
        ("MOMENTUM", runner_a, state_a),
        ("REVERSION", runner_b, state_b),
    ):
        # Interleave both tasks stage by stage to show they do not block each other.
        for _ in range(6):
            state = runner.tick()
            if state.status == "BACKTESTED":
                break
        assert state.status == "BACKTESTED", (method, state)
        assert runner.tick() == state
        archives[method] = runner.archive()["archive"]
    assert archives["MOMENTUM"]["method"] == "MOMENTUM"
    assert archives["REVERSION"]["method"] == "REVERSION"
    register = SyntheticExperimentRegister(Path(journal.engine.url.database))
    assert len(set(register.protocol_ids())) == 2
    assert len(journal.list_tasks()) == 8


def test_v33_t04_same_method_across_missions_without_new_evidence_does_not_duplicate(lab):
    journal, _, mission, sessions = lab
    seen = []

    def mock(req, messages):
        if req.role is AgentId.A02:
            seen.append(req.round_no)
            return response({"ref": req.refs[0], "method": "MOMENTUM"})
        if req.role is AgentId.A04:
            return response({"operator": "MOMENTUM", "window": 2})
        return picker("000001")(req, messages)

    oos = tuple(day + timedelta(days=7) for day in sessions)
    first = mission("t04-dup-1", mock, symbols=("000001",), oos_sessions=oos)
    first.start()
    queued = first.tick()
    assert queued.status == "QUEUED"
    assert first.tick().status == "DRAFTED"
    second = mission("t04-dup-2", mock, symbols=("000001",), oos_sessions=oos)
    second.start()
    assert second.tick().status == "QUEUED"
    dup = second.tick()
    assert dup.status == "NO_OP" and dup.reason == "DUPLICATE_RESEARCH"
    assert len(seen) == 2  # A02 must choose before we can know the real method.
    assert (
        sum(
            load_task_request(journal, t.task_id).kind == "lab_freeze" for t in journal.list_tasks()
        )
        == 1
    )
    # A different method on the same evidence is new research, not a duplicate.
    other = mission("t04-dup-3", _t04_mock("REVERSION"), symbols=("000001",), oos_sessions=oos)
    other.start()
    different = other.tick()
    assert different.status == "QUEUED" and different.task_id != queued.task_id
    assert other.tick().status == "DRAFTED"
    assert (
        sum(
            load_task_request(journal, t.task_id).kind == "lab_freeze" for t in journal.list_tasks()
        )
        == 2
    )


def test_v33_t04_retest_with_new_evidence_requires_parent_and_reason(lab):
    journal, _, mission, sessions = lab
    oos = tuple(day + timedelta(days=7) for day in sessions)
    path = Path(journal.engine.url.database).parent / "data" / "000001.csv"
    first = mission("t04-retest-1", _t04_mock(), symbols=("000001",), oos_sessions=oos)
    first.start()
    original = first.tick()
    assert original.status == "QUEUED"
    original_payload = load_task_request(journal, original.task_id).payload
    original_draft = first.tick()
    assert original_draft.status == "DRAFTED"
    actual_key = load_task_request(journal, original_draft.task_id).payload["draft"]["keys"][
        "hypothesis_key"
    ]
    # New evidence: the last training close is revised -> a new evidence digest, same claim.
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(",12,12,12,12,", ",13,13,13,13,"), encoding="utf-8")
    second = mission("t04-retest-2", _t04_mock(), symbols=("000001",), oos_sessions=oos)
    second.start()
    revised = second.tick()
    assert revised.status == "QUEUED" and revised.task_id != original.task_id
    payload = load_task_request(journal, revised.task_id).payload
    assert payload["evidence_digest"] != original_payload["evidence_digest"]
    assert payload["keys"]["opportunity"] == original_payload["keys"]["opportunity"]
    assert payload["parent_research"]["hypothesis_key"] == actual_key
    assert payload["prior"] == {
        "task_id": original.task_id,
        "experiment_key": original_payload["keys"]["experiment_key"],
        "reason": "NEW_EVIDENCE",
        "evidence_digest": payload["evidence_digest"],
    }
    # Re-running the same revised evidence under another mission name is still a duplicate.
    retry = mission("t04-retest-3", _t04_mock(), symbols=("000001",), oos_sessions=oos)
    retry.start()
    again = retry.tick()
    assert again.status == "NO_OP" and again.reason == "DUPLICATE_RESEARCH"
    assert len(journal.list_tasks()) == 3  # original hypothesis/freeze, revised hypothesis only
    assert second.tick().status == "DRAFTED"
    assert (
        load_task_request(journal, second.status().task_id).payload["draft"]["keys"][
            "hypothesis_key"
        ]
        == actual_key
    )


def test_v33_t04_hypothesis_key_ignores_renaming_reordering_and_ids():
    """Renaming prose, changing a model ID or reordering JSON is not new research."""
    from poc.research.research_identity import experiment_key, hypothesis_key, opportunity_key

    opp = {
        "market": "STOCK",
        "pool_ref": "b" * 64,
        "candidates": ["000001"],
        "as_of": "2026-01-07T15:00:00+08:00",
        "period": "1d",
        "feature_refs": ["CLOSE_DELTA"],
        "regime": "TREND",
        "quality_flags": [],
    }
    one = {
        "schema": "HYPOTHESIS_V1",
        "opportunity": opportunity_key(opp),
        "direction": "LONG",
        "logic": "close rises over prior close",
        "holding": 1,
        "baseline": "FLAT_CASH",
        "falsifier": "net <= 0",
        "method": "MOMENTUM",
    }
    two = {**one, "method": "REVERSION"}  # a different permitted method label is not a new claim
    three = {
        "method": "REVERSION",
        "falsifier": "net <= 0",
        "baseline": "FLAT_CASH",
        "holding": 1,
        "logic": "close rises over prior close",
        "direction": "LONG",
        "opportunity": opportunity_key(opp),
    }
    assert hypothesis_key({**one, "schema": "HYPOTHESIS_V1"}) == hypothesis_key(
        {**one, "schema": "HYPOTHESIS_V1"}
    )
    assert hypothesis_key(one) == hypothesis_key(two) == hypothesis_key(three)
    from poc.research.research_identity import IdentityRejected

    with pytest.raises(IdentityRejected):
        hypothesis_key({**one, "title": "Breakout", "id": "hyp-zzz"})
    rev = {**one, "direction": "REVERSE", "logic": "close falls over prior close"}
    assert hypothesis_key(rev) != hypothesis_key(one)
    strategy = {"spec_digest": "a" * 64, "compiler": "lab-forge-ast-v1"}
    protocol = {
        "protocol_id": "SYNTH-LAB-X",
        "data_ref": "d" * 64,
        "cost_ref": "c" * 64,
        "execution_ref": "e" * 64,
    }
    base = experiment_key(strategy, protocol)
    assert experiment_key({**strategy, "strategy_id": "OTHER", "version": 9}, protocol) == base
    # A different registered protocol id is the same experiment when data, cost and execution agree.
    assert experiment_key(strategy, {**protocol, "protocol_id": "SYNTH-LAB-Y"}) == base
    assert experiment_key(strategy, {**protocol, "data_ref": "f" * 64}) != base
    assert experiment_key(strategy, {**protocol, "cost_ref": "f" * 64}) != base
    assert experiment_key(strategy, {**protocol, "execution_ref": "f" * 64}) != base


def test_v33_t04_retest_without_change_is_rejected_by_key():
    from poc.research.research_identity import hypothesis_key

    base = {
        "opportunity": "o" * 64,
        "direction": "LONG",
        "logic": "x",
        "holding": 1,
        "baseline": "FLAT_CASH",
        "falsifier": "net <= 0",
    }
    assert hypothesis_key(base) == hypothesis_key({**base, "method": "REVERSION"})
    with pytest.raises(ValueError):
        hypothesis_key({**base, "falsifier": ""})


def test_v33_t04_spec_drives_role_prompts_validator_and_compiler(lab):
    """One strategy-spec model drives A02/A04 prompts, gateway parsing and compilation."""
    from poc.model_gateway.lab_roles import validate_role_decision
    from poc.research.lab_spec import LAB_SPEC, strategy_spec_v1
    from poc.research.lab_strategy import compile_strategy, read_strategy_input, strategy_compiler
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    spec = LAB_SPEC
    assert spec["version"] == "LAB_SPEC_V1"
    assert spec["methods"] == ("MOMENTUM", "REVERSION")
    assert spec["features"] == ("CLOSE_DELTA", "OPEN_DELTA")
    assert spec["windows"] == (2, 2) and spec["max_training_sessions"] == 3
    assert strategy_spec_v1()["version"] == spec["version"]
    assert (
        validate_role_decision(AgentId.A02, {"ref": "r", "method": "REVERSION"}, ("r",))["method"]
        == "REVERSION"
    )
    with pytest.raises(ValueError):
        validate_role_decision(AgentId.A02, {"ref": "r", "method": "SCALPING"}, ("r",))

    journal, _, _, _ = lab
    prompts = []

    def mock(req, messages):
        if req.role is AgentId.A04:
            prompts.append(messages[0].content)
            return response({"operator": "REVERSION", "window": 2})
        return _hypothesis(req, messages)

    runner, _ = _research(lab, mock)
    for _ in range(4):
        state = runner.tick()
    assert state.status == "STRATEGY_READY", state
    assert "window: 2..2" in prompts[0] and "2..60" not in prompts[0]
    db = Path(journal.engine.url.database)
    register = SyntheticExperimentRegister(db)
    strategy = load_task_request(journal, state.task_id).payload["strategy"]
    source = read_strategy_input(register, strategy["protocol_id"], strategy["parameters_ref"])
    assert compile_strategy(source, strategy["spec"]).passed
    with pytest.raises(ValueError, match="preregistered bounds"):
        compile_strategy(source, {"operator": "REVERSION", "window": 3})
    assert strategy_compiler({"feature": "OPEN_DELTA"}) == "lab-forge-ast-v2"
    assert strategy_compiler({"feature": "CLOSE_DELTA"}) == "lab-forge-ast-v1"


def test_v33_t04_open_delta_depends_on_prior_open_not_prior_close(lab):
    from poc.research.local_strategy_forge import forge_strategy

    forged_open = forge_strategy(
        mode="breakout", threshold_ticks=20, reference_field="prior_open_ticks"
    )
    forged_close = forge_strategy(
        mode="breakout", threshold_ticks=20, reference_field="reference_ticks"
    )
    assert "上一交易日开盘价" in forged_open.logic.entry_rule
    assert "参考收盘价" in forged_close.logic.entry_rule
    # Same generated code differs in the context key read.
    assert "prior_open_ticks" in forged_open.code and "prior_open_ticks" not in forged_close.code


def test_v33_t04_legacy_index_is_read_only_and_nobody_re_signs(lab):
    from poc.research.research_identity import legacy_research_identity

    row = {
        "symbol": "000001",
        "period": "1d",
        "method": "MOMENTUM",
        "as_of": "2026-01-07T15:00:00+08:00",
        "opportunity_id": "opp-1",
        "snapshot_refs": [],
        "claim": {
            "direction": "LONG",
            "logic": "trend continuation",
            "holding": 1,
            "baseline": "FLAT_CASH",
            "falsifier": "net OOS return <= 0",
        },
    }
    before = dict(row)
    mapped = legacy_research_identity(row)
    assert mapped["schema"] == "LEGACY_LAB_INDEX_V1"
    assert mapped["read_only"] is True and mapped["mapped"] is True
    assert mapped["re_signed"] is False
    assert set(mapped["keys"]) == {
        "opportunity",
        "hypothesis_key",
        "strategy_digest",
        "experiment_key",
    }
    assert len(mapped["keys"]["opportunity"]) == len(mapped["keys"]["hypothesis_key"]) == 64
    assert mapped["keys"]["strategy_digest"] is None and mapped["keys"]["experiment_key"] is None
    assert mapped["legacy_fingerprint"] is None
    # None of the legacy fields are modified in place; a row without a claim is not mapped.
    assert row == before
    bare = legacy_research_identity({k: v for k, v in row.items() if k != "claim"})
    assert bare["mapped"] is False and bare["keys"]["hypothesis_key"] is None
    assert bare["read_only"] is True and bare["re_signed"] is False
    journal, _, mission, _ = lab
    runner = mission("t04-legacy", picker("000001"))
    runner.start()
    old_evidence = json.dumps({k: v for k, v in row.items() if k != "claim"})
    fingerprint = "f" * 64
    with journal.engine.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE aqs_lab_selection SET fingerprint=?, evidence=?", (fingerprint, old_evidence)
        )
    view = runner.legacy_selection_identity()
    assert view["legacy_fingerprint"] == fingerprint
    assert view["mapped"] is False and view["re_signed"] is False
    with journal.engine.connect() as conn:
        assert tuple(
            conn.exec_driver_sql("SELECT fingerprint,evidence FROM aqs_lab_selection").one()
        ) == (fingerprint, old_evidence)


def test_v33_t04_two_processes_race_for_one_task(lab):
    """Two OS processes submitting the same hypothesis at once leave one valid task."""
    import subprocess
    import sys
    import time

    from sqlalchemy import create_engine

    from poc.security.control import SafetyControl

    journal, _, _, sessions = lab
    db = Path(journal.engine.url.database)
    oos = tuple(day + timedelta(days=7) for day in sessions)
    path = db.parent / "data" / "000001.csv"
    with path.open("a", encoding="utf-8") as stream:
        stream.writelines(f"{day.date()},000001,10,10,10,10,100\n" for day in oos)
    engine = create_engine(f"sqlite:///{db}")
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    fence = int(control.snapshot().fencing_token)
    engine.dispose()
    # Independent Missions race after both have selected the same opportunity;
    # the database must let only one publish a pending hypothesis task.
    script = r"""
import json, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from sqlalchemy import create_engine
sys.path.insert(0, sys.argv[4])
from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.research.lab_mission import LabMission
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.control import SafetyControl

db = Path(sys.argv[1]); gate = Path(sys.argv[2]); fence = int(sys.argv[3])
engine = create_engine(f"sqlite:///{db}")
journal = SyntheticTaskJournal(engine)
control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
store = FrozenOHLCVStore(db.parent / "bars.db")
sessions = tuple(datetime(2026, 1, d, 15, tzinfo=SHANGHAI) for d in (5, 6, 7))
oos = tuple(day + timedelta(days=7) for day in sessions)

def resp(body):
    return Fixture(Outcome.RESPONSE, "review", json.dumps(body), Usage(5, 5))

def mock(req, messages):
    if req.role is AgentId.A01:
        feats = json.loads(messages[-1].content)
        return resp({"ref": next(ref for ref, values in feats.items() if values[0] == "000001")})
    if req.role is AgentId.A02:
        return resp({"ref": req.refs[0], "method": "MOMENTUM"})
    if req.role is AgentId.A04:
        return resp({"operator": "MOMENTUM", "window": 2})
    return resp({"decision": "SELECT", "ref": req.refs[0]})

m = LabMission(journal, control, store, fence=fence, mission_id=gate.name, root=db.parent / "data",
               symbols=("000002", "000001"), sessions=sessions, as_of=sessions[-1], mock=mock,
               oos_sessions=oos)
m.start()
gate.write_text("ready", encoding="utf-8")
while gate.read_text(encoding="utf-8") != "go":
    time.sleep(0.005)
# Both processes have scanned and asked A01/A00 before either one publishes the task.
from poc.model_gateway import lab_roles
original = lab_roles.LabRoleGateway.invoke
def synced(self, request, *, features=""):
    reply = original(self, request, features=features)
    if request.call_id == "r1-select":
        gate.write_text("selected", encoding="utf-8")
        while gate.read_text(encoding="utf-8") != "both":
            time.sleep(0.005)
    return reply
lab_roles.LabRoleGateway.invoke = synced
state = m.tick()
print(json.dumps({"status": state.status, "task_id": state.task_id}))
"""
    repo = str(Path(__file__).resolve().parents[2])
    procs = []
    try:
        for index in (1, 2):
            gate = db.parent / f"t04-gate-{index}"
            gate.write_text("waiting", encoding="utf-8")
            procs.append(
                (
                    gate,
                    subprocess.Popen(
                        [sys.executable, "-c", script, str(db), str(gate), str(fence), repo],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    ),
                )
            )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and any(
            gate.read_text(encoding="utf-8") != "ready" for gate, _ in procs
        ):
            time.sleep(0.01)
        assert all(gate.read_text(encoding="utf-8") == "ready" for gate, _ in procs), "child setup"
        for gate, _ in procs:
            gate.write_text("go", encoding="utf-8")
        while time.monotonic() < deadline and any(
            gate.read_text(encoding="utf-8") != "selected" for gate, _ in procs
        ):
            time.sleep(0.01)
        assert all(gate.read_text(encoding="utf-8") == "selected" for gate, _ in procs), "ranks"
        for gate, _ in procs:
            gate.write_text("both", encoding="utf-8")
        outcomes = []
        for _, proc in procs:
            out, err = proc.communicate(timeout=90)
            assert proc.returncode == 0, err[-2000:]
            outcomes.append(json.loads(out.strip().splitlines()[-1]))
    finally:
        for _, proc in procs:
            if proc.poll() is None:
                proc.kill()
    queued = [item for item in outcomes if item["status"] == "QUEUED"]
    assert len(queued) == 1, outcomes
    assert len(journal.list_tasks()) == 1
    with journal.engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT mission, status, task_id FROM aqs_lab_selection"
        ).fetchall()
        assert sorted(row[1] for row in rows) == ["NO_OP", "QUEUED"]
        assert [row[2] for row in rows if row[1] == "QUEUED"] == [queued[0]["task_id"]]
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM aqs_research_index").scalar_one() == 1


@pytest.mark.parametrize(
    "case", ["loss", "profit", "profit_long_hold", "stop", "expired", "tamper", "gap", "zero_fold"]
)
def test_v33_t05_enhanced_cli_dual_round(lab, tmp_path, capsys, monkeypatch, case):
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from scripts.run_autonomous_research import main

    journal, control, _, _ = lab
    env = _f1_setup(lab, tmp_path)
    db = Path(journal.engine.url.database)
    # Keep both rounds' training and the entire second opportunity pool identical.
    # Only the first OOS outcome changes in the counterfactual.
    path = env["root"] / "data" / "000001.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, ticks in enumerate([1000, 1020, 1030, 1020, 1050], start=8):
        cells = lines[i].split(",")
        cells[2:6] = [f"{ticks / 100:.2f}"] * 4
        lines[i] = ",".join(cells)
    if case in ("profit", "profit_long_hold"):
        prices = (
            [1000, 1000, 1000, 1000, 1000, 1000, 1020, 1030, 1020, 1050]
            if case == "profit"
            else [1000, 1010, 1020, 1050, 1040, 1040, 1040, 1040, 1040, 1040]
        )
        for i, ticks in enumerate(prices, start=13):
            cells = lines[i].split(",")
            cells[2:6] = [f"{ticks / 100:.2f}"] * 4
            lines[i] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path2 = env["root"] / "data" / "000002.csv"
    lines2 = path2.read_text(encoding="utf-8").splitlines()
    for i, ticks in enumerate([920, 910, 900, 930, 900], start=8):
        cells = lines2[i].split(",")
        cells[2:6] = [f"{ticks / 100:.2f}"] * 4
        lines2[i] = ",".join(cells)
    for i, ticks in enumerate([900, 890, 880, 910, 920, 920, 920, 920, 920, 920], start=13):
        cells = lines2[i].split(",")
        cells[2:6] = [f"{ticks / 100:.2f}"] * 4
        lines2[i] = ",".join(cells)
    path2.write_text("\n".join(lines2) + "\n", encoding="utf-8")
    args = [
        "run",
        "--mock",
        "--database",
        str(db),
        "--snapshots",
        str(db.parent / "bars.db"),
        "--root",
        str(env["root"] / "data"),
        "--mission",
        "t05",
        "--fence",
        str(control.snapshot().fencing_token),
        "--symbols",
        "000001",
        "000002",
        "--as-of",
        env["train1"][-1].isoformat(),
        "--evaluation-config",
        str(env["config"]),
    ]
    for flag, window in (
        ("--sessions", "train1"),
        ("--oos-sessions", "oos1"),
        ("--second-sessions", "train2"),
        ("--second-oos-sessions", "oos2"),
        ("--session-calendar", "calendar"),
    ):
        args.extend([flag, *(day.isoformat() for day in env[window])])
    if case == "zero_fold":
        start = args.index("--second-sessions") + 1
        del args[start : start + 4]
        with pytest.raises(ValueError, match="at least one fold"):
            main(args)
        assert not journal.list_tasks()
        return
    if case == "gap":
        # Keep each train/OOS split valid, but remove the unused session between rounds.
        start = args.index("--second-sessions") + 1
        args[start : start + 12] = [day.isoformat() for day in env["calendar"][23:35]]
        with pytest.raises(ValueError, match="embargo"):
            main(args)
        assert not journal.list_tasks()
        return
    if case in ("stop", "expired", "tamper"):
        archive = LabMission._archive_terminal

        def interrupt(self):
            state = archive(self)
            if case == "stop":
                control.stop(actor="test", reason="between enhanced rounds")
            else:
                with journal.engine.begin() as conn:
                    if case == "expired":
                        conn.exec_driver_sql(
                            "UPDATE synthetic_memories SET created_at=?",
                            (
                                (datetime.now(UTC) - timedelta(days=8)).isoformat(
                                    timespec="microseconds"
                                ),
                            ),
                        )
                    else:
                        conn.exec_driver_sql("UPDATE aqs_lab_archives SET payload=?", (b"{}",))
            return state

        monkeypatch.setattr(LabMission, "_archive_terminal", interrupt)
        with pytest.raises(OperationBlocked if case == "stop" else ValueError):
            main(args)
        with journal.engine.connect() as conn:
            assert not conn.exec_driver_sql(
                "SELECT 1 FROM aqs_lab_model_calls WHERE round_no=2"
            ).scalar()
        assert len(journal.list_tasks()) == 4
        return
    main(args)
    result = json.loads(capsys.readouterr().out)
    assert result["assets_admitted"] == 0 and result["model_source"] == "MOCK"
    first, second = result["archives"]
    assert second["archive"]["previous_archive_digest"] == first["digest"]
    register = SyntheticExperimentRegister(db)
    for entry in result["archives"]:
        arc = entry["archive"]
        assert arc["audit"] == arc["g6"] == arc["replay"] == "NOT_RUN"
        assert arc["admission"] == "INELIGIBLE"
        if arc["terminal_status"] == "BACKTESTED":
            (attempt,) = arc["attempts"]
            ledger = json.loads(register.evidence(attempt["evidence_digest"]))
            assert ledger["fold_plan"]["fold_count"] == 1
            params = json.loads(
                register.evidence(register.protocol(arc["protocol_id"]).parameters_ref)
            )
            draft = params["draft"]
            assert draft["horizon"] == ledger["fold_plan"]["label_span"] == 1
            assert (
                draft["claim"]["holding"]
                == draft["max_holding_sessions"]
                == ledger["fold_plan"]["max_holding"]
                == 2
            )
            assert ledger["fold_plan"]["structural_hold_min_bars"] == 5
            sample = arc["evaluation"]["stock_evaluation"]["sample_sufficiency"]
            if case == "profit_long_hold":
                assert sample["status"] == "INSUFFICIENT"
                assert "HOLDING_SPAN_EXCEEDED" in sample["reasons"]
                assert arc["evaluation"]["hypothesis_outcome"] == "NOT_EVALUATED"
            else:
                assert sample["status"] == "SUFFICIENT"
            assert (
                arc["evaluation"]["stock_evaluation"]["fold_plan"]["plan_digest"]
                == ledger["fold_plan"]["plan_digest"]
            )
            assert arc["evaluation"]["oos"]["completed_trades"] > 0
            assert arc["evaluation"]["stock_evaluation"]["rolling_folds"][0]["completed"] > 0
            rows = ledger["oos"]["rows"]
            cash, units = ledger["oos"]["initial_cash"], 0
            for row in rows:
                units += row["fill_units"]
                cash -= row["fill_units"] * row["price"] + row["fee"]
                assert (row["units"], row["cash"], row["equity"]) == (
                    units,
                    cash,
                    cash + units * row["price"],
                )
            assert sum(row["fee"] for row in rows) == arc["evaluation"]["oos"]["fees"]
            assert rows[-1]["equity"] == arc["evaluation"]["oos"]["final_equity"]
    if case == "loss":
        assert (
            first["archive"]["method"] == "MOMENTUM" and second["archive"]["method"] == "REVERSION"
        )
        assert first["archive"]["evaluation"]["oos"]["net_return"] == "-4/625"
        assert len(journal.list_tasks()) == 8
    else:
        assert second["archive"]["terminal_status"] == "NO_OP"
        assert second["archive"]["failure_codes"] == ["MODEL_DECLINED"]
        assert first["archive"]["evaluation"]["oos"]["net_return"] == "3/5000"
        assert len(journal.list_tasks()) == 4
    main(args)
    assert json.loads(capsys.readouterr().out) == result
    # Public result includes explicit, replayable round evidence index for the enhanced run.
    assert len(result["round_evidence"]) == 2
    assert [entry["archive_digest"] for entry in result["round_evidence"]] == [
        first["digest"],
        second["digest"],
    ]


@pytest.mark.parametrize("route", ["mock", "always_select"])
def test_v33_review_risk_blocks_second_round(lab, tmp_path, route):
    from scripts.run_autonomous_research import _mock

    journal, _, _, _ = lab
    env = _f1_setup(lab, tmp_path)
    path = env["root"] / "data" / "000001.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    for start, prices in (
        (8, [1000, 1020, 1030, 1020, 1050]),
        (13, [8000, 8200, 9000, 9100, 9150, 8300, 7400, 6700, 6690, 6600]),
    ):
        for i, ticks in enumerate(prices, start=start):
            cells = lines[i].split(",")
            cells[2:6] = [f"{ticks / 100:.2f}"] * 4
            lines[i] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    seen = {}
    runner = _f1_runner(lab, env, "review-risk", _mock if route == "mock" else _f1_mock(seen))
    out = runner.run()
    first, second = [entry["archive"] for entry in out["archives"]]
    print(
        "RISK",
        first["evaluation"]["oos"],
        first["failure_codes"],
        second["terminal_status"],
        second["failure_codes"],
    )
    assert {"RETURN_HARD_LINE", "DRAWDOWN_HARD_LINE"} <= set(first["failure_codes"])
    semantics = runner._feedback()["failure_semantics"]
    assert "RISK_LIMIT" in semantics["causes"]
    assert "SELECT_NEW_OPPORTUNITY" not in semantics["allowed_actions"]
    assert "INVALID_EVIDENCE" not in semantics["causes"]
    with journal.engine.connect() as conn:
        calls = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM aqs_lab_model_calls WHERE round_no=2"
        ).scalar_one()
    assert calls == 0
    assert len(journal.list_tasks()) == 4
    assert second["terminal_status"] == "NO_OP" and second["attempt_count"] == 0
    assert second["previous_archive_digest"] == out["archives"][0]["digest"]
    assert out["assets_admitted"] == 0
    assert runner.run() == out


@pytest.mark.parametrize("route", ["mock", "always_select"])
def test_v33_review_positive_below_target_full_mission(lab, tmp_path, route):
    from scripts.run_autonomous_research import _mock

    journal, _, _, _ = lab
    env = _f1_setup(lab, tmp_path)
    policy = json.loads(env["config"].read_text(encoding="utf-8"))
    policy["strategy"]["min_total_return_pct"] = "1"
    env["config"].write_text(json.dumps(policy), encoding="utf-8")
    path = env["root"] / "data" / "000001.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, ticks in enumerate(
        [1000, 1000, 1000, 1000, 1000, 1000, 1020, 1030, 1020, 1050], start=13
    ):
        cells = lines[i].split(",")
        cells[2:6] = [f"{ticks / 100:.2f}"] * 4
        lines[i] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    seen = {}
    runner = _f1_runner(lab, env, "review-target", _mock if route == "mock" else _f1_mock(seen))
    out = runner.run()
    first, second = [entry["archive"] for entry in out["archives"]]
    semantics = runner._feedback()["failure_semantics"]
    assert first["evaluation"]["oos"]["net_return"] == "3/5000"
    assert semantics["causes"] == ["BELOW_TARGET"]
    assert semantics["allowed_actions"] == ["RECORD_ONLY"]
    assert second["terminal_status"] == "NO_OP" and second["attempt_count"] == 0
    assert second["failure_codes"] == [
        "MODEL_DECLINED" if route == "mock" else "FEEDBACK_POLICY_BLOCKED"
    ]
    assert len(journal.list_tasks()) == 4
    assert out["assets_admitted"] == 0
