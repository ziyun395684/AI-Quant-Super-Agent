"""Independent review: native enhanced evaluation and fail-closed feedback semantics."""

import json
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.feedback_semantics import legacy_codes, normalize_feedback
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.control import SafetyControl


def test_v33_review_feedback_native_positive_below_target(tmp_path):
    from poc.model_gateway.offline import Fixture, Outcome, Usage
    from poc.research.lab_mission import LabMission
    from poc.scheduler.agent_roster import AgentId

    def mock(request, messages):
        body = {"ref": request.refs[0]}
        if request.role is AgentId.A00:
            body["decision"] = "SELECT"
        elif request.role is AgentId.A02:
            body["method"] = "MOMENTUM"
        elif request.role is AgentId.A04:
            body = {"operator": "MOMENTUM", "window": 2, "feature": "CLOSE_DELTA"}
        return Fixture(Outcome.RESPONSE, "review", json.dumps(body), Usage(0, 0))

    config = json.loads(Path("config/evaluation_defaults.json").read_text(encoding="utf-8"))
    config["strategy"]["min_total_return_pct"] = "1"
    config_path = tmp_path / "evaluation.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    calendar = tuple(
        datetime(2026, 10, 1, 15, tzinfo=SHANGHAI) + timedelta(days=i) for i in range(23)
    )
    train, oos_days = calendar[:12], calendar[13:]
    # Native backtest: buy at 1020, sell at 1040, 14 ticks fees, 6 ticks net.
    training = [900, 910, 920, 930, 940, 950, 960, 1000, 1020, 1010, 1000, 1000]
    prices = [1000, 1000, 1000, 1000, 1000, 1000, 1010, 1020, 1010, 1040]
    root = tmp_path / "data"
    root.mkdir()
    rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
    for day, ticks in zip(train + oos_days, training + prices, strict=True):
        price = f"{ticks / 100:.2f}"
        rows.append(f"{day.date()},000001,{price},{price},{price},{price},100")
    (root / "000001.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.db'}")
    try:
        journal = SyntheticTaskJournal(engine)
        journal.initialize()
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        control.initialize()
        control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
        running = control.recover(actor="test", reason="offline", human_confirmed=True)
        mission = LabMission(
            journal,
            control,
            FrozenOHLCVStore(tmp_path / "bars.db"),
            fence=running.fencing_token,
            mission_id="review-positive-below-target",
            root=root,
            symbols=("000001",),
            sessions=train,
            as_of=train[-1],
            mock=mock,
            oos_sessions=oos_days,
            session_calendar=calendar,
            evaluation_config=config_path,
        )
        mission.start()
        for _ in range(10):
            mission.tick()
            try:
                entry = mission.archive()
            except KeyError:
                continue
            break
        else:
            pytest.fail("native archive did not complete")
    finally:
        engine.dispose()
    archive = entry["archive"]
    evaluation = archive["evaluation"]
    oos = evaluation["oos"]
    assert Fraction(oos["net_return"]) == Fraction(3, 5000)  # 0.06%
    assert (oos["fills"], oos["completed_trades"], oos["fees"], oos["final_equity"]) == (
        2,
        1,
        14,
        10006,
    )
    stock = evaluation["stock_evaluation"]
    assert stock["sample_sufficiency"]["status"] == "SUFFICIENT"
    codes = legacy_codes(evaluation)
    assert codes == archive["failure_codes"] and codes
    sem = normalize_feedback(evaluation, codes, "VALID")
    assert sem["causes"] == ["BELOW_TARGET"]
    assert sem["allowed_actions"] == ["RECORD_ONLY"]
    assert sem["stop_reason"] == "BELOW_TARGET"


@pytest.mark.parametrize(
    "code,cause",
    [
        ("STOP", "SAFETY_OR_AUTH_BLOCK"),
        ("PERMISSION_REVOKED", "SAFETY_OR_AUTH_BLOCK"),
        ("COST_UNKNOWN", "SAFETY_OR_AUTH_BLOCK"),
        ("VETO", "VETO"),
        ("DRAWDOWN_HARD_LINE", "RISK_LIMIT"),
    ],
)
@pytest.mark.parametrize("state", ["VALID", "MISSING", "INVALID"])
def test_v33_review_feedback_hard_priority(code, cause, state):
    evidence = {"oos": {"net_return": "-1/100", "fills": 2, "completed_trades": 1}}
    sem = normalize_feedback(evidence, [code, "CASH_BASELINE_NOT_EXCEEDED"], state)
    assert sem["causes"][0] == cause
    assert sem["stop_reason"] == cause + "_STOP"
    assert "SELECT_NEW_OPPORTUNITY" not in sem["allowed_actions"]
    assert "NO_OP" not in sem["allowed_actions"]


@pytest.mark.parametrize(
    "code",
    [
        "TRADE_COUNT_HARD_LINE",
        "TOO_FEW_COMPLETED_TRADES",
        "TRAINING_DIAGNOSTIC_FAILED",
        "ROLLING_VALIDATION_FAILED",
        "ATTEMPT_LIMIT_EXCEEDED",
    ],
)
def test_v33_review_feedback_insufficient_sample_no_falsification(code):
    evidence = {"oos": {"net_return": "-1/100", "fills": 2, "completed_trades": 1}}
    sem = normalize_feedback(evidence, [code, "RETURN_HARD_LINE"], "VALID")
    assert "INSUFFICIENT_SAMPLE" in sem["causes"]
    assert "NO_FALSIFICATION_CLAIM" in sem["allowed_actions"]
    assert "SELECT_NEW_OPPORTUNITY" not in sem["allowed_actions"]
    assert sem["stop_reason"] == "INSUFFICIENT_SAMPLE"


def test_v33_review_feedback_missing_or_unknown_cannot_select():
    evidence = {"oos": {"net_return": "-1/100", "fills": 2, "completed_trades": 1}}
    for codes, state in [
        (["RETURN_HARD_LINE"], "MISSING"),
        (["UNRECOGNIZED"], "VALID"),
        (["INVALID_EVIDENCE", "RETURN_HARD_LINE"], "VALID"),
        (["EVIDENCE_MISSING_OR_INVALID"], "VALID"),
    ]:
        sem = normalize_feedback(evidence, codes, state)
        assert "SELECT_NEW_OPPORTUNITY" not in sem["allowed_actions"]
        assert "PAUSE_DEPENDENT_RESEARCH" in sem["allowed_actions"]


def test_v33_review_feedback_safety_with_contradictory_evidence():
    evidence = {"oos": {"net_return": "3/5000", "fills": 2, "completed_trades": 1}}
    sem = normalize_feedback(evidence, ["STOP", "CASH_BASELINE_NOT_EXCEEDED"], "VALID")
    assert sem["causes"][:2] == ["SAFETY_OR_AUTH_BLOCK", "INVALID_EVIDENCE"]
    assert sem["stop_reason"] == "SAFETY_OR_AUTH_BLOCK_STOP"
    assert "SELECT_NEW_OPPORTUNITY" not in sem["allowed_actions"]


def test_v33_review_feedback_positive_without_failure_is_neutral():
    evidence = {"oos": {"net_return": "3/5000", "fills": 2, "completed_trades": 1}}
    sem = normalize_feedback(evidence, [], "VALID")
    assert sem["causes"] == []
    assert sem["allowed_actions"] == ["RECORD_ONLY"]
    assert sem["stop_reason"] == "OBSERVE_ONLY"


def test_v33_review_feedback_native_explicit_insufficiency():
    evidence = {
        "oos": {"net_return": "-1/100", "fills": 2, "completed_trades": 1},
        "stock_evaluation": {"sample_sufficiency": {"status": "INSUFFICIENT"}},
    }
    sem = normalize_feedback(evidence, ["RETURN_HARD_LINE"], "VALID")
    assert "NO_FALSIFICATION_CLAIM" in sem["allowed_actions"]
    assert "SELECT_NEW_OPPORTUNITY" not in sem["allowed_actions"]


def test_v33_review_feedback_shared_hard_predicate():
    from poc.research.feedback_semantics import feedback_blocks_selection

    for cause in (
        "SAFETY_OR_AUTH_BLOCK",
        "VETO",
        "RISK_LIMIT",
        "INVALID_EVIDENCE",
        "UNMAPPED_CAUSE",
        "DATA_INVALID",
        "NO_NEW_EVIDENCE",
    ):
        assert feedback_blocks_selection(
            {"causes": [cause], "allowed_actions": ["SELECT_NEW_OPPORTUNITY"]}
        )
    assert feedback_blocks_selection({"causes": [], "allowed_actions": ["NO_MODEL_RETRY"]})
    assert not feedback_blocks_selection(
        {"causes": ["BELOW_OR_EQUAL_CASH"], "allowed_actions": ["SELECT_NEW_OPPORTUNITY"]}
    )
    assert not feedback_blocks_selection(
        {"causes": ["INSUFFICIENT_SAMPLE"], "allowed_actions": ["NO_FALSIFICATION_CLAIM"]}
    )
