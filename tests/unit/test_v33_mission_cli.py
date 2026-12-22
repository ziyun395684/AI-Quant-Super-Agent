"""T07 public CLI contract, independent of host chat and provider credentials."""

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "artifacts" / "v33" / "W02FIX" / "T17" / "_cli_tmp"


def _fresh(name: str) -> Path:
    path = ARTIFACTS / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def _v2_spec(path: Path, *, mission_id: str = "v33-cli-v2", rounds: int = 2) -> Path:
    raw = {
        "schema": "MissionSpec.v33",
        "mission_id": mission_id,
        "mode": "AUTONOMOUS",
        "market": "STOCK",
        "periods": ["1d"],
        "model_source": "MOCK",
        "data_kind": "SYNTHETIC",
        "pool_ref": "fixture-stock-v33",
        "calendar_ref": "fixture-calendar-v33",
        "clock_policy_ref": "rolling-split-v2",
        "execution_ref": "next-close-fixture-v2",
        "evaluation_ref": "provisional-v33",
        "memory_mode": "VALIDATED_PLUS_OWN_PREVIOUS",
        "limits": {
            "rounds": rounds,
            "candidate_count": 3,
            "strategy_trials_per_round": 1,
            "max_compute_runs": 120,
            "model_calls_per_round": 12,
            "tokens_per_round": 9000,
            "repair_per_artifact": 1,
            "concurrency": 1,
            "wall_seconds": 1800,
            "cost_minor": 0,
        },
        "allow_real_transport": False,
        "allow_blind": False,
        "allow_live_orders": False,
    }
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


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


def test_v33_t17_cli_v2_workspace_one_click(monkeypatch):
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    base = _fresh("v2_one_click")
    workspace = base / "workspace"
    spec = _v2_spec(base / "spec.json")

    planned = cli(
        "plan", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace), "--dry-run",
    )
    assert planned.returncode == 0, planned.stderr
    plan_value = json.loads(planned.stdout)
    assert plan_value["state"] == "PLANNED"
    assert plan_value["plan"]["pipeline"] == "AUTONOMOUS_V2"
    assert len(plan_value["plan"]["windows"]) == 2
    assert not workspace.exists()

    no_mock = cli(
        "run", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace),
    )
    assert no_mock.returncode == 2
    assert json.loads(no_mock.stdout)["reason"] == "EXPLICIT_MOCK_REQUIRED"
    assert not workspace.exists()

    ran = cli(
        "run", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace), "--mock",
    )
    assert ran.returncode == 0, ran.stderr
    value = json.loads(ran.stdout)
    assert value["schema"] == "MissionResult.v33"
    assert value["state"] == "COMPLETED"
    assert value["model_source"] == "MOCK"
    assert value["data_kind"] == "SYNTHETIC"
    assert value["admitted_count"] == 0
    assert value["gate_states"] == {"G6": "NOT_RUN", "G7": "NOT_RUN"}
    assert len(value["round_refs"]) == 2
    assert value["evidence_index"] == value["round_refs"]
    assert value["usage"]["model_calls"] == 10

    assert (workspace / "tasks.db").is_file()
    assert (workspace / "bars.db").is_file()
    assert (workspace / "memory.db").is_file()
    for symbol in ("000001", "000002", "000003"):
        lines = (workspace / "data" / f"{symbol}.csv").read_text(encoding="utf-8").splitlines()
        assert lines[0] == "日期,股票代码,开盘,收盘,最高,最低,成交量"
        assert len(lines) == 73
    with sqlite3.connect(workspace / "tasks.db") as conn:
        rows = conn.execute("SELECT payload FROM aqs_lab_archives ORDER BY mission").fetchall()
    archives = [json.loads(row[0]) for row in rows]
    assert len(archives) == 2
    assert {archive["pipeline"] for archive in archives} == {"AUTONOMOUS_V2"}
    assert {archive["model_source"] for archive in archives} == {"MOCK"}
    for archive in archives:
        assert archive["terminal_status"] == "BACKTESTED"
        assert archive["role_calls"]
        assert all(call["model_source"] == "MOCK" for call in archive["role_calls"])

    status = cli(
        "status", "--mission", "v33-cli-v2", "--workspace", str(workspace),
        "--pipeline", "AUTONOMOUS_V2",
    )
    assert status.returncode == 0, status.stderr
    status_value = json.loads(status.stdout)
    assert status_value["state"] == "COMPLETED"
    assert status_value["round_refs"] == value["round_refs"]

    before = {
        str(path.relative_to(workspace)): path.read_bytes()
        for path in workspace.rglob("*")
        if path.is_file()
    }
    planned_after = cli(
        "plan", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace), "--dry-run",
    )
    assert planned_after.returncode == 0, planned_after.stderr
    assert json.loads(planned_after.stdout)["state"] == "PLANNED"
    after = {
        str(path.relative_to(workspace)): path.read_bytes()
        for path in workspace.rglob("*")
        if path.is_file()
    }
    assert after == before

    repeated = cli(
        "run", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace), "--mock",
    )
    assert repeated.returncode == 0, repeated.stderr
    repeated_value = json.loads(repeated.stdout)
    assert repeated_value["state"] == "COMPLETED"
    assert repeated_value["round_refs"] == value["round_refs"]
    with sqlite3.connect(workspace / "tasks.db") as conn:
        count = conn.execute("SELECT COUNT(*) FROM aqs_lab_archives").fetchone()[0]
    assert count == 2


def test_v33_t17_cli_workspace_rejects_cross_pipeline_and_keeps_v1_default(monkeypatch):
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    base = _fresh("v2_cross_pipeline")
    workspace = base / "workspace"
    spec = _v2_spec(base / "spec.json", mission_id="v33-cli-cross")
    ran = cli(
        "run", "--spec", str(spec), "--pipeline", "AUTONOMOUS_V2",
        "--workspace", str(workspace), "--mock",
    )
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)["state"] == "COMPLETED"

    legacy = cli(
        "status", "--mission", "v33-cli-cross", "--workspace", str(workspace),
        "--pipeline", "LAB_V1",
    )
    assert legacy.returncode == 2
    assert json.loads(legacy.stdout)["state"] == "REJECTED"
    legacy_run = cli(
        "run", "--spec", str(spec), "--workspace", str(workspace),
        "--pipeline", "LAB_V1", "--mock",
    )
    assert legacy_run.returncode == 2
    assert json.loads(legacy_run.stdout)["state"] == "REJECTED"
    v1_plan = cli(
        "plan", "--spec", str(ROOT / "config/examples/v33_lab.json"),
        "--pipeline", "LAB_V1", "--dry-run",
    )
    assert v1_plan.returncode == 0
    assert "pipeline" not in v1_plan.stdout or "AUTONOMOUS_V2" not in v1_plan.stdout
