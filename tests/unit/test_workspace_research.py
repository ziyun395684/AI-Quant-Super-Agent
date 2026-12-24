"""T34 workspace projection from the actual isolated T26 research path."""

import json
from hashlib import sha256

import pytest

from scripts import workspace_research as lab
from scripts.stock_e2e_fixture import read_stock_reference


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")


def test_workspace_keeps_both_versions_and_actual_code(tmp_path):
    result = lab.run_synthetic(tmp_path)
    report = read_stock_reference(tmp_path)
    usage = report["usage"]
    assert result["requests"] == usage["model_calls"] == 8
    assert result["tokens"] == usage["input_tokens"] + usage["output_tokens"] == 0
    assert result["costMinor"] == usage["cost_minor"] == 0
    assert len(result["versions"]) == 2
    assert tmp_path.name not in json.dumps(result)
    first, second = result["versions"]
    assert first["code"] != second["code"]
    assert first["returnPct"] < 0 < second["returnPct"]
    assert "FEE_EROSION" in first["research"]
    assert "RECONCILED" in second["backtest"]
    for item, run in zip(result["versions"], report["rounds"], strict=True):
        candidate = run["candidate"]
        assert sha256(item["code"].encode()).hexdigest() == candidate["code_digest"]
        assert json.loads(item["parameters"]) == json.loads(
            item["code"].splitlines()[0].removeprefix("PARAMETERS = ")
        )
        assert run["method"] in item["factors"]
        assert run["archive_digest"] in item["research"]
        assert run["decision"]["action"] in item["research"]
        assert "INELIGIBLE" in item["research"]
        assert "PENDING" in item["memory"]
        for key, metric, multiplier in [
            ("returnPct", "net_return", 100),
            ("drawdownPct", "max_drawdown", 100),
            ("sharpe", "sharpe", 1),
        ]:
            assert item[key] == pytest.approx(candidate["metrics"][metric]["value"] * multiplier)
    with pytest.raises(ValueError):
        lab.run_synthetic(tmp_path)


@pytest.mark.parametrize(
    ("key", "value"), [("AQS_PROFILE", "CONTROLLED_HOST"), ("LAB_OFFLINE", "0")]
)
def test_workspace_rejects_non_lab_before_creating_files(tmp_path, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        lab.run_synthetic(tmp_path)
    assert not list(tmp_path.iterdir())


def test_workspace_rejects_partial_evidence_before_projection(tmp_path, monkeypatch):
    class Broken:
        def run_stock(self, spec):
            return {"rounds": []}

        def stock_report(self, mid):
            return {"rounds": [{}]}

    prepare = lab.prepare_stock_case

    def changed(*args):
        _, spec, scope = prepare(*args)
        return Broken(), spec, scope

    monkeypatch.setattr(lab, "prepare_stock_case", changed)
    with pytest.raises(ValueError):
        lab.run_synthetic(tmp_path)


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), "1.0"])
def test_workspace_no_invalid_numeric_results(value):
    with pytest.raises(ValueError):
        lab._metric({"status": "EVALUATED", "value": value})
    assert lab._metric({"status": "MISSING", "value": value}) is None
