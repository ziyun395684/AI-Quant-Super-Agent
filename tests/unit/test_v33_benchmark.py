"""T27 paired synthetic control pipeline. No statistical or market qualification."""

import json
from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

import pytest


def test_v33_t27_entry():
    from poc.research.research_benchmark import Benchmark, synthetic_plan

    assert callable(Benchmark) and callable(synthetic_plan)


@pytest.fixture
def lab(tmp_path):
    from poc.research import research_benchmark as api

    plan = api.synthetic_plan()
    experiment = api.Benchmark(tmp_path, plan)
    identifier = experiment.freeze()
    assert identifier == experiment.freeze()
    return api, plan, experiment


def test_v33_t27_preregister_before_any_attempt(lab, tmp_path):
    api, plan, lab = lab
    assert not list(tmp_path.rglob("*.db"))
    for changed in (
        replace(plan, seed=plan.seed + 1),
        replace(plan, primary="BEST_ROW"),
        replace(plan, study=replace(plan.study, cost_bps=1)),
        replace(plan, study=replace(plan.study, search_bps=(0, 1, 2))),
        replace(plan, study=replace(plan.study, prices=(900,) + plan.study.prices[1:])),
    ):
        with pytest.raises(ValueError):
            api.Benchmark(tmp_path, changed).run()
    assert not list(tmp_path.rglob("*.db"))
    late = (plan.study.visible_at[0] + timedelta(seconds=1),) + plan.study.visible_at[1:]
    with pytest.raises(ValueError):
        api.Benchmark(
            tmp_path / "late", replace(plan, study=replace(plan.study, visible_at=late))
        ).freeze()


def test_v33_t27_seal_order_and_paired_control(lab, monkeypatch, tmp_path):
    api, _plan, lab = lab
    events = []
    original = api._score

    def score(*args, **kwargs):
        lane, block, arm = args[:3]
        root = tmp_path / lane / str(block)
        assert (root / "barrier.json").is_file()
        assert all((root / a / "selection.json").is_file() for a in "ABCD")
        events.append((lane, block, arm))
        return original(*args, **kwargs)

    monkeypatch.setattr(api, "_score", score)
    result = lab.run()
    assert len(events) == 3 * 4 * 4
    assert lab.run() == lab.read() == result
    assert len(events) == 3 * 4 * 4
    assert result["scope"] == "SYNTHETIC_PIPELINE_ONLY"
    summary = result["statistics"]
    assert summary["significance"] is None and summary["conclusion"] == "DESCRIPTIVE_ONLY"
    assert result["controls"] == dict.fromkeys(
        ("identical", "permutation", "no_information", "time_shift"), True
    )
    for block in result["identical"]:
        rows = list(block["arms"].values())
        assert all(r["score"] == rows[0]["score"] for r in rows)
        assert len({r["namespace"] for r in rows}) == 4
        assert len({r["protocol_id"] for r in rows}) == 4
        assert len({r["version"] for r in rows}) == 1
    for pair, report in result["identical_statistics"]["pairs"].items():
        assert Fraction(report["mean"]) == 0 and report["n"] == 3, pair
    for l, r in (("C", "B"), ("D", "C")):
        delta = [
            Fraction(x["arms"][l]["score"]["net_return"])
            - Fraction(x["arms"][r]["score"]["net_return"])
            for x in result["blocks"]
        ]
        assert Fraction(summary["pairs"][l + "-" + r]["mean"]) == sum(delta) / 3
    changed = False
    for i, block in enumerate(result["blocks"]):
        c, d = block["arms"]["C"], block["arms"]["D"]
        assert not c["memory"]["retrieved"]
        if i == 0:
            assert block["phase"] == "COLD" and not d["memory"]["retrieved"]
            assert c["proposals"] == d["proposals"]
        else:
            assert d["memory"]["retrieved"]
            changed |= d["memory"]["changed"]
        for arm, row in block["arms"].items():
            assert row["usage"]["statistical_trials"] == (1 if arm == "A" else 2)
            assert row["usage"]["compute_runs"] == (3 if arm == "A" else 5)
            assert row["usage"]["cost_minor"] == 0
            assert row["usage"]["wall_ns"] > 0
    assert changed
    # One private selection cannot replace another, even on a matched first block.
    src, dst = [tmp_path / "main" / "0" / a / "selection.json" for a in ("D", "C")]
    dst.write_bytes(src.read_bytes())
    with pytest.raises(ValueError):
        lab.read()


@pytest.mark.parametrize("case", ["excess", "foreign"])
def test_v33_t27_guards_precede_exposure(lab, monkeypatch, tmp_path, case):
    api, _, lab = lab
    original = api.propose

    def alter(**kw):
        result = original(**kw)
        if case == "excess" and kw["arm"] == "B":
            result["thresholds"].append(9999)
        if case == "foreign" and kw["arm"] == "C":
            result["memory"]["retrieved"] = ["f" * 64]
        return result

    monkeypatch.setattr(api, "propose", alter)
    with pytest.raises(ValueError):
        lab.run()
    assert not list(tmp_path.rglob("barrier.json"))
    assert not list(tmp_path.rglob("outcome.json"))
    with pytest.raises(ValueError):
        lab.run()


def test_v33_t27_failed_outer_keeps_missing_denominator(lab, monkeypatch, tmp_path):
    api, _, lab = lab
    execution = api._execute

    def fail(lane, block, arm, stage, *args):
        if (lane, block, arm, stage) == ("main", 1, "B", "OUTER"):
            raise ArithmeticError("synthetic numerical error")
        return execution(lane, block, arm, stage, *args)

    monkeypatch.setattr(api, "_execute", fail)
    result = lab.run()
    row = result["blocks"][1]["arms"]["B"]
    assert row["score"] is None and row["status"] == "FAILED"
    assert row["usage"]["compute_runs"] == 5 and row["usage"]["failures"] == 1
    details = result["statistics"]["pairs"]["C-B"]
    assert details["total"] == 3 and details["n"] == 2
    assert result["statistics"]["conclusion"] == "INDETERMINATE"
    path = tmp_path / "main" / "1" / "B" / "outcome.json"
    item = json.loads(path.read_bytes())
    item["score"] = {"net_return": "0"}
    path.write_text(json.dumps(item))
    with pytest.raises(ValueError):
        lab.read()


def test_v33_t27_freeze_binds_even_a_regenerated_plan_file(lab, tmp_path):
    api, plan, lab = lab
    altered = replace(plan, seed=plan.seed + 1)
    new = api.Benchmark(tmp_path.parent / (tmp_path.name + "-separate"), altered)
    assert new.freeze() != lab.freeze()
    (tmp_path / "plan.json").write_bytes((new.root / "plan.json").read_bytes())
    with pytest.raises(ValueError):
        api.Benchmark(tmp_path, altered).freeze()
    assert not list(tmp_path.glob("*/*.db"))


def test_v33_t27_distinguishes_empty_trade_rejection_and_missing(lab, tmp_path):
    api, plan, _ = lab
    prices = list(plan.study.prices)
    prices[:6] = [1000] * 6
    prices[44:51] = [20000, 20100, 20200, 20300, 20400, 20500, 20600]
    changed = replace(plan, study=replace(plan.study, prices=tuple(prices)))
    other = api.Benchmark(tmp_path / "fresh", changed)
    other.freeze()
    report = other.run()
    first, second, _ = report["blocks"]
    for row in first["arms"].values():
        assert row["status"] == "NO_CANDIDATE" and row["score"] is None
        assert row["usage"]["statistical_trials"] > 0
    assert second["arms"]["A"]["status"] == "REJECTED"
    assert second["arms"]["A"]["score"] is None
    assert report["statistics"]["pairs"]["C-B"]["total"] == 3
    assert report["statistics"]["conclusion"] != "DESCRIPTIVE_ONLY"


def test_v33_t27_repeated_profit_on_shuffled_differences_freezes_comparison(lab, tmp_path):
    api, plan, _ = lab
    prices = list(plan.study.prices)
    for i in range(3):
        start = i * 27 + 17
        prices[start : start + 7] = [2000 + j * 40 for j in range(7)]
    changed = replace(plan, study=replace(plan.study, prices=tuple(prices)))
    other = api.Benchmark(tmp_path / "alarm", changed)
    other.freeze()
    report = other.run()
    assert report["controls"]["permutation"] is False
    assert "permutation" in report["statistics"]["control_failures"]
    assert report["statistics"]["conclusion"] == "FROZEN"
    assert report["statistics"]["significance"] is None


def test_v33_t27_actual_register_blocks_third_random_fit(lab, monkeypatch):
    api, _, lab = lab
    valid = api.TrialLedger.begin
    checked = []

    def budget(self, pid, **args):
        if self.export(pid)["manifest"]["arm"] == "B" and args["stage"] == "VALIDATE":
            attempts = self.export(pid)["attempts"]
            if len(attempts) == 2:
                with pytest.raises(ValueError, match="limit"):
                    valid(self, pid, stage="FIT", version="a" * 64)
                assert self.export(pid)["attempts"] == attempts
                checked.append(pid)
                raise ValueError("test finished before validation")
        return valid(self, pid, **args)

    monkeypatch.setattr(api.TrialLedger, "begin", budget)
    with pytest.raises(ValueError, match="test finished"):
        lab.run()
    assert len(checked) == 1
