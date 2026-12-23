"""T27 reject inconsistent scoring receipts before selection, publication or memory."""

from dataclasses import replace

import pytest

from poc.research import research_benchmark as api


@pytest.mark.parametrize(
    "stage,fault",
    [
        ("FIT", "net"),
        ("VALIDATE", "net"),
        ("VALIDATE", "baseline"),
        ("OUTER", "net"),
        ("OUTER", "other_signal"),
        ("OUTER", "holding"),
        ("OUTER", "rejected"),
        ("OUTER", "reason"),
        ("OUTER", "cash"),
    ],
)
def test_v33_t27_charge_and_stop_at_bad_result(tmp_path, monkeypatch, stage, fault):
    plan = api.synthetic_plan()
    if fault == "rejected":
        prices = list(plan.study.prices)
        prices[17:24] = [20000, 20008, 20010, 20001, 19970, 19960, 19975]
        plan = replace(plan, study=replace(plan.study, prices=tuple(prices)))
    lab = api.Benchmark(tmp_path, plan)
    lab.freeze()
    original = api._execute
    injected = []
    calls = []

    def wrong(lane, block, arm, phase, prices, threshold, study):
        if injected:
            pytest.fail("integrity failure allowed a subsequent execution")
        if (lane, block, arm) != ("main", 0, "C"):
            return original(lane, block, arm, phase, prices, threshold, study)
        calls.append(phase)
        if phase != stage:
            return original(lane, block, arm, phase, prices, threshold, study)
        injected.append(phase)
        if fault == "other_signal":
            assert threshold == 0
            result = original(lane, block, arm, phase, prices, 50, study)
            assert result["orders"] == 0
            result["threshold_bps"] = threshold
        elif fault == "holding":
            result = original(lane, block, arm, phase, prices, threshold, replace(study, holding=1))
            result["holding"] = study.holding
        else:
            result = original(lane, block, arm, phase, prices, threshold, study)
            if fault == "net":
                result["net_return"] = "1/100"
            elif fault == "baseline":
                result["baselines"]["buy_hold"]["fees"] += 1
            elif fault == "rejected":
                assert result["orders"] > 0 and not result["fills"]
                row = next(r for r in result["rows"] if r["order_units"])
                assert row["reason"] == "INSUFFICIENT_CASH"
                row["reason"] = None
            elif fault == "reason":
                result["rows"][0]["reason"] = "INSUFFICIENT_CASH"
            else:
                result["rows"][0]["cash"] -= 1
        return result

    monkeypatch.setattr(api, "_execute", wrong)
    with pytest.raises(ValueError):
        lab.run()
    assert injected == [stage] and calls.count("OUTER") == int(stage == "OUTER")
    block = tmp_path / "main" / "0"
    root = block / "C"
    ledger = api.TrialLedger(root / "trials.db")
    (pid,) = ledger.protocol_ids()
    book = ledger.export(pid)
    assert book["compute_runs"] == len(calls)
    last = book["attempts"][-1]
    assert last["state"] == "FAILED" and last["stage"] == stage
    assert last["evidence"]["error"] and "result" not in last["evidence"]
    assert not (root / "outcome.json").exists()
    assert (block / "barrier.json").exists() == (stage == "OUTER")
    assert not (tmp_path / "receipt.json").exists()
    assert (tmp_path / "stopped.json").exists()
    with pytest.raises(ValueError):
        lab.run()
    assert ledger.export(pid) == book


@pytest.mark.parametrize("fault", ["version", "fee", "missing", "rate", "hold_signal"])
def test_v33_t27_reread_reconciles_charged_rows_without_rescoring(tmp_path, monkeypatch, fault):
    plan = api.synthetic_plan()
    lab = api.Benchmark(tmp_path, plan)
    lab.freeze()
    experiment, series = lab._design()
    train = series["main"][0]["train"]
    context = api._context(plan, experiment["id"], "main", 0, "C", train, ())
    proposal = api.propose(**context)
    protocol = api._protocol(experiment["manifest"], context, proposal, "main")
    rule = api._Rule(plan.study.holding, plan.study.cost_bps)
    args = (tmp_path / "trial.db", protocol, rule, "main", "C")
    writer = api._Attempts(*args, write=True)
    threshold = 0
    version = api._digest(
        [protocol["engine"], api._digest(train), threshold, rule.holding, rule.cost_bps]
    )
    if fault == "version":
        version = "f" * 64
    attempt = writer.ledger.begin(writer.pid, stage="FIT", version=version, parent=None)
    score = api._execute("main", 0, "C", "FIT", train, threshold, rule)
    if fault == "fee":
        score["fees"] += 1
    elif fault == "missing":
        del score["gross_return"]
    elif fault == "rate":
        score["cost_bps"] = float(rule.cost_bps)
    elif fault == "hold_signal":
        score["baselines"]["buy_hold"]["rows"][0]["reason"] = "NO_SIGNAL"
    evidence = {"threshold": threshold, "prices": api._digest(train), "result": score}
    writer.ledger.finish(attempt, evidence=evidence)
    before = writer.ledger.export(writer.pid)

    def forbidden(*args, **kwargs):
        pytest.fail("reread re-executed the strategy")

    monkeypatch.setattr(api, "_execute", forbidden)
    reader = api._Attempts(*args, write=False)
    with pytest.raises(ValueError):
        reader.run("FIT", version, threshold, None, train)
    assert reader.ledger.export(writer.pid) == before


def test_v33_t27_pair_must_use_charged_outer_before_recording_history(tmp_path, monkeypatch):
    lab = api.Benchmark(tmp_path, api.synthetic_plan())
    lab.freeze()
    original = api._score
    injected = []

    def swap(lane, block, arm, *args):
        if injected:
            pytest.fail("went past an unverified outer result")
        outcome = original(lane, block, arm, *args)
        if (lane, block, arm) == ("main", 0, "D"):
            status, reason, score = outcome
            assert status == "SCORED"
            injected.append(block)
            return status, reason, {**score, "net_return": "1/100"}
        return outcome

    monkeypatch.setattr(api, "_score", swap)
    with pytest.raises(ValueError):
        lab.run()
    assert injected == [0]
    assert not (tmp_path / "main" / "0" / "D" / "outcome.json").exists()
    assert not (tmp_path / "main" / "1").exists()
    assert not (tmp_path / "receipt.json").exists()
