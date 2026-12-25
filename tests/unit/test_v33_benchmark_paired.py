"""Synthetic, metered callback fixtures. No network, owner, private data or real authorization."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256

import pytest

from poc.backtest.outer_study import OuterStudy
from poc.research import benchmark_statistics
from poc.research import research_benchmark as bench
from poc.research.t28_benchmark import Paired

ORDER = [0, 50, 100, 150]
IDENTITY = {"model": "fixture", "source": "LAB_OFFLINE", "prompt": "frozen-v1"}


def design():
    times = tuple(datetime(2026, 1, 1, 7, tzinfo=UTC) + timedelta(days=i) for i in range(201))
    # Validation favours the zero threshold. Outer moves are too small to cover fees.
    prices = tuple(2000 + (i % 51) * (6 if 23 <= i % 51 < 33 else 1) for i in range(201))
    study = OuterStudy(
        "T28-PAIRED",
        "000001",
        times,
        times,
        times,
        prices,
        tuple(ORDER),
        20,
        10,
        12,
        2,
        1,
        10,
        8,
        20,
    )
    return bench.BenchmarkPlan(study, 2707)


class Meter:
    def __init__(self):
        self.records = {}
        self.replays = []
        self.forbidden = False

    def __call__(self, lane, block, arm, train, history, *, replay):
        assert arm in ("C", "D") and lane in ("main", "no_information", "permutation")
        assert len(train) == 20 and type(train) is tuple and history == ()
        key = (lane, block, arm)
        if replay:
            self.replays.append(key)
            assert self.records[key][0] == train
            return self.records[key][1].copy()
        assert not self.forbidden and key not in self.records
        receipt = {
            "ordered": ORDER.copy(),
            "cost_minor": 2,
            "tokens": 100 + block,
            "event": sha256(repr(key).encode()).hexdigest(),
        }
        self.records[key] = (train, receipt.copy())
        return receipt


def test_t28_isolated_registration_and_no_synthetic_fallback(tmp_path):
    plan = design()
    meter = Meter()
    with pytest.raises(ValueError):
        bench.Benchmark(tmp_path, plan).freeze()
    with pytest.raises(ValueError):
        Paired(tmp_path, bench.synthetic_plan(), IDENTITY, meter).register()
    exp = Paired(tmp_path, plan, IDENTITY, meter)
    assert exp.register() == exp.freeze()
    assert not meter.records and not meter.replays
    for other, ident in [
        (replace(plan, seed=99), IDENTITY),
        (plan, dict(IDENTITY, prompt="changed")),
    ]:
        with pytest.raises(ValueError):
            Paired(tmp_path, other, ident, meter).run()
    assert not meter.records and not list(tmp_path.rglob("*.db"))


def test_t28_full_panel_accounting_replay_and_tamper(tmp_path, monkeypatch):
    meter = Meter()
    exp = Paired(tmp_path, design(), IDENTITY, meter)
    identifier = exp.register()
    summary = exp.run()
    assert summary["experiment"] == identifier
    assert len(meter.records) == 24
    assert summary["usage"]["cost_minor"] == 48
    assert summary["usage"]["tokens"] == 2436
    assert summary["usage"]["model_calls"] == 24
    assert len({r[1]["event"] for r in meter.records.values()}) == 24
    for lane in ("main", "no_information", "permutation", "identical"):
        blocks = summary["blocks" if lane == "main" else lane]
        assert len(blocks) == 4
        for index, block in enumerate(blocks):
            assert {v["barrier"] for v in block["arms"].values()} == {block["barrier"]}
            for arm, row in block["arms"].items():
                use = arm in "CD" and lane != "identical"
                assert row["usage"]["tokens"] == (100 + index if use else 0)
                assert row["usage"]["cost_minor"] == (2 if use else 0)
                if use:
                    assert row["decision"] == meter.records[lane, index, arm][1]
                if arm != "D" or lane == "identical" or not index:
                    assert not row["memory"]["retrieved"]
        if lane == "identical":
            assert all(len({r["version"] for r in b["arms"].values()}) == 1 for b in blocks)
    second = summary["blocks"][1]["arms"]
    assert second["D"]["memory"]["retrieved"]
    assert second["D"]["memory"]["before"] == [0, 50]
    assert second["D"]["memory"]["after"] == [50, 100]
    assert second["C"]["memory"]["after"] == [0, 50]
    stat = summary["statistics"]
    assert stat["conclusion"] == "INCONCLUSIVE"
    for pair in ("C-B", "D-C", "D-B", "C-A", "D-A"):
        entry = stat["pairs"][pair]
        delta = [Fraction(r["delta"]) for r in entry["blocks"]]
        assert Fraction(entry["mean"]) == sum(delta) / 4
        assert len(entry["sensitivity"]["leave_one_out"]) == 4
        assert (
            Fraction(entry["interval"]["lower"])
            <= Fraction(entry["mean"])
            <= Fraction(entry["interval"]["upper"])
        )
    meter.forbidden = True
    meter.replays.clear()
    monkeypatch.setattr(bench, "_execute", lambda *a: pytest.fail("no scoring on read"))
    assert exp.read() == summary and len(meter.replays) == 24
    assert exp.run() == summary
    assert not (tmp_path / "stopped.json").exists()
    changed = meter.records["main", 0, "C"][1]
    changed["tokens"] += 1
    with pytest.raises(ValueError):
        exp.read()
    changed["tokens"] -= 1
    path = tmp_path / "main/0/C/decision.json"
    original = path.read_bytes()
    path.unlink()
    with pytest.raises(ValueError):
        exp.read()
    path.write_bytes(original)
    sel = tmp_path / "main/0/C/selection.json"
    data = json.loads(sel.read_bytes())
    data["proposal"]["cost_minor"] = 0
    sel.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        exp.read()
    assert len(meter.records) == 24


@pytest.mark.parametrize(
    "bad",
    [
        {"ordered": [0, 50, 100]},
        {"ordered": [True, 50, 100, 150]},
        {"ordered": [0, 0, 100, 150]},
        {"ordered": [-1, 50, 100, 150]},
        {"cost_minor": -1},
        {"tokens": 0},
        {"tokens": True},
        {"event": "not-receipt"},
        {"extra": 1},
        None,
        "refusal",
        "missing",
        "duplicate",
    ],
)
def test_t28_bad_decision_consumes_and_stops(tmp_path, bad):
    attempts = []

    def decide(lane, block, arm, train, history, *, replay):
        assert not replay
        attempts.append((lane, block, arm))
        if bad == "refusal":
            raise PermissionError("private-text-not-for-log")
        if bad is None:
            return None
        obj = {"ordered": ORDER, "cost_minor": 1, "tokens": 12, "event": "a" * 64}
        if bad == "missing":
            obj.pop("cost_minor")
        elif bad != "duplicate":
            obj.update(bad)
        return obj

    job = Paired(tmp_path, design(), IDENTITY, decide)
    job.register()
    with pytest.raises((PermissionError, ValueError)):
        job.run()
    assert len(attempts) == (2 if bad == "duplicate" else 1)
    assert not list(tmp_path.rglob("barrier.json"))
    assert (tmp_path / "stopped.json").is_file() and not (tmp_path / "receipt.json").exists()
    failure = tmp_path / "main/0" / attempts[-1][2] / "failure.json"
    assert failure.is_file() and "private-text" not in failure.read_text()
    with pytest.raises(ValueError):
        job.run()
    with pytest.raises(ValueError):
        job.read()
    assert len(attempts) == (2 if bad == "duplicate" else 1)


def test_t28_initial_host_verification_mismatch_is_terminal(tmp_path):
    meter = Meter()

    def verify(*args, replay):
        assert replay
        return {**meter(*args, replay=replay), "tokens": 999}

    job = Paired(tmp_path, design(), IDENTITY, meter, verify=verify)
    job.register()
    with pytest.raises(ValueError, match="host decision differs"):
        job.run()
    assert (tmp_path / "stopped.json").is_file() and not (tmp_path / "receipt.json").exists()
    assert len(meter.records) == 24 and len(meter.replays) == 1
    meter.forbidden = True
    with pytest.raises(ValueError):
        job.run()
    with pytest.raises(ValueError):
        job.read()


def test_t28_exact_paired_resampling_and_incomplete_pairs():
    pair = {"total": 4, "n": 4, "blocks": [{"delta": x} for x in ("1/100", "-1/100", "1/50", "0")]}
    stats = benchmark_statistics._paired_interval(pair, primary=True, precision_bps=10)
    assert stats["interval"]["resamples"] == 16
    assert stats["interval"]["lower"] == "0" and stats["interval"]["upper"] == "1/100"
    assert not stats["interval"]["within_numeric_target"] and not stats["interval"]["calibrated"]
    assert stats["sensitivity"]["without_cold"] == "1/300"
    assert not stats["sensitivity"]["direction_stable"]
    partial = benchmark_statistics._paired_interval(dict(pair, n=3), primary=True, precision_bps=10)
    assert partial["interval"] is None and partial["reason"] == "INCOMPLETE_PAIRS"
