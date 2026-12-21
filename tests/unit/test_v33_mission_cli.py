"""T07 public CLI contract, independent of host chat and provider credentials."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "scripts.run_autonomous_research", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_v33_t07_cli_dry_run(monkeypatch):
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    spec = ROOT / "config/examples/v33_lab.json"
    result = cli("plan", "--spec", str(spec), "--dry-run")
    assert result.returncode == 0, result.stderr
    value = json.loads(result.stdout)
    assert {
        "schema",
        "mission_id",
        "run_id",
        "state",
        "reason",
        "model_source",
        "data_kind",
        "round_refs",
        "usage",
        "gate_states",
        "admitted_count",
        "next_wakeup",
        "evidence_index",
    } <= value.keys()
    assert value["model_source"] == "MOCK" and value["data_kind"] == "SYNTHETIC"
    assert value["admitted_count"] == 0


def test_v33_t07_cli_invalid_spec(tmp_path):
    spec = tmp_path / "bad.json"
    spec.write_text('{"schema":"MissionSpec.v33","unknown":true}', encoding="utf-8")
    result = cli("plan", "--spec", str(spec), "--dry-run")
    assert result.returncode == 2
    assert json.loads(result.stdout)["state"] == "REJECTED"


def test_v33_t07_cli_unknown_arguments():
    result = cli(
        "plan", "--spec", str(ROOT / "config/examples/v33_lab.json"), "--symbols", "000001"
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["reason"] == "INVALID_CLI_ARGUMENTS"


def test_v33_t07_cli_requires_explicit_mock(monkeypatch):
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    result = cli("run", "--spec", str(ROOT / "config/examples/v33_lab.json"))
    assert result.returncode == 2
    assert json.loads(result.stdout)["reason"] == "EXPLICIT_MOCK_REQUIRED"
