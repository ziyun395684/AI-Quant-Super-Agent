"""Exercise T26 from a separate Python process, then inspect its persisted T07 records."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from fractions import Fraction
from pathlib import Path

import pytest

from poc.scheduler.task_state import TaskState

ROOT = Path(__file__).resolve().parents[2]


def _cli(workspace, case, *extra, profile="LAB_OFFLINE"):
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "scripts/run_autonomous_research.py",
            "--stock-e2e",
            case,
            "--workspace",
            str(workspace),
            *extra,
        ],
        check=False,
        cwd=ROOT,
        env=dict(
            os.environ,
            PYTHONPATH=str(ROOT),
            LAB_OFFLINE="1",
            AQS_PROFILE=profile,
            AQS_V33_LAB_HOST=str(workspace / "unused-external-host.json"),
        ),
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=90,
    )


@pytest.mark.parametrize("case", ["candidate", "fees", "veto"])
def test_v33_t26_cli_offline_evidence(tmp_path, case):
    workspace = tmp_path / case
    proc = _cli(workspace, case)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    result = json.loads(proc.stdout)
    assert result["schema"] == "StockClosure.v1"
    assert result["assets_admitted"] == 0
    rounds = result["rounds"]
    assert len(rounds) == (2 if case == "fees" else 1)
    db = (workspace / "tasks.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True)) as conn:
        rows = conn.execute(
            "SELECT digest,payload FROM aqs_lab_archives ORDER BY mission = ? DESC",
            (result["mission_id"],),
        ).fetchall()
        selections = [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT evidence FROM aqs_lab_selection ORDER BY mission = ? DESC",
                (result["mission_id"],),
            )
        ]
        tasks = conn.execute("SELECT snapshot FROM aqs_synthetic_task_journal").fetchall()
    terminal = {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED}
    assert tasks and all(json.loads(row[0])["state"] in terminal for row in tasks)
    archives = []
    for number, (item, (digest, raw)) in enumerate(zip(rounds, rows, strict=True), start=1):
        assert item["archive_digest"] == digest == hashlib.sha256(raw).hexdigest()
        archive = json.loads(raw)
        assert archive["mission_id"] == result["mission_id"]
        assert archive["round_no"] == item["round_no"] == number
        assert archive["scope"] == "LAB_OFFLINE"
        assert archive["audit"] == archive["replay"] == "NOT_RUN"
        assert item["g6"] == "NOT_RUN" and item["admission"] == "INELIGIBLE"
        archives.append(archive)
    first = rounds[0]
    oos = archives[0]["evaluation"]["oos"]
    assert oos["completed_trades"] == 1 and oos["fees"] == 14
    if case == "fees":
        net = oos["final_equity"] - 10000
        assert net <= 0 < net + oos["fees"]
        assert first["candidate"]["fee_erosion"]
        assert archives[1]["previous_archive_digest"] == first["archive_digest"]
        old, new = selections
        assert new["feedback"]["archive_digest"] == first["archive_digest"]
        assert old["symbol"] != new["symbol"]
        assert archives[0]["experience"]["market_cutoff"] < new["as_of"]
        assert [arc["method"] for arc in archives] == ["MOMENTUM", "REVERSION"]
        assert archives[1]["evaluation"]["oos"]["completed_trades"] > 0
    else:
        assert Fraction(oos["net_return"]) > 0
        if case == "candidate":
            assert first["audit"]["decision"] == "INCONCLUSIVE"
            assert first["replay"]["status"] == "RECONCILED"
        else:
            assert first["audit"]["decision"] == "REJECT"
            assert first["replay"] is None


def test_v33_t26_cli_existing_directory_untouched(tmp_path):
    existing = tmp_path / "tasks.db"
    existing.write_bytes(b"unrelated")
    proc = _cli(tmp_path, "candidate")
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["reason"] == "WORKSPACE_NOT_EMPTY"
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"unrelated"


@pytest.mark.parametrize(
    "extra,profile", [(("--spec", "unused.json"), "LAB_OFFLINE"), ((), "UNSUPPORTED")]
)
def test_v33_t26_cli_no_external_options_or_profile(tmp_path, extra, profile):
    workspace = tmp_path / "unused"
    proc = _cli(workspace, "candidate", *extra, profile=profile)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["state"] == "REJECTED"
    assert not workspace.exists()


def test_v33_t26_fixture_single_use_and_offline_only(tmp_path):
    from scripts.stock_e2e_fixture import prepare_stock_case

    with pytest.raises(ValueError, match="INVALID_STOCK_CASE"):
        prepare_stock_case(tmp_path / "x", "unregistered")
    assert not (tmp_path / "x").exists()
    service, spec, scope = prepare_stock_case(tmp_path, "candidate")
    try:
        assert scope.memory_database == tmp_path / "memory.db"
        assert scope.store.path == tmp_path / "bars.db"
        assert Path(scope.journal.engine.url.database) == tmp_path / "tasks.db"
        assert spec.data_kind == "SYNTHETIC" and spec.model_source == "MOCK"
        assert spec.limits.cost_minor == 0
        assert not (spec.allow_live_orders or spec.allow_real_transport or spec.allow_blind)
        assert service.plan(spec)["state"] == "PLANNED"
        with pytest.raises(ValueError, match="WORKSPACE_NOT_EMPTY"):
            prepare_stock_case(tmp_path, "candidate")
    finally:
        scope.journal.engine.dispose()


def test_v33_t26_first_net_result_changes_second_selection(tmp_path):
    """Same pool, mode, fees and second window. Vary just one pre-freeze synthetic close."""
    from scripts.stock_e2e_fixture import prepare_stock_case

    outcomes = []
    for name, close in (("eroded", "10.50"), ("profitable", "10.70")):
        service, spec, scope = prepare_stock_case(tmp_path / name, "fees")
        try:
            stock = scope.root / "000001.csv"
            rows = stock.read_text(encoding="utf-8").splitlines()
            quote = rows[-1].split(",")
            assert quote[2:6] == ["10.50"] * 4
            quote[2:6] = [close] * 4
            rows[-1] = ",".join(quote)
            stock.write_text("\n".join(rows) + "\n", encoding="utf-8")
            first, second = service.run(spec)["archives"]
            assert second["archive"]["previous_archive_digest"] == first["digest"]
            outcomes.append(
                (
                    spec.digest,
                    rows[:-1],
                    (scope.root / "000002.csv").read_bytes(),
                    first["archive"],
                    second["archive"],
                )
            )
        finally:
            scope.journal.engine.dispose()
    eroded, profitable = outcomes
    assert eroded[:3] == profitable[:3]
    for run, net in ((eroded, -4), (profitable, 16)):
        first = run[3]
        assert first["method"] == "MOMENTUM"
        assert first["evaluation"]["oos"]["fees"] == 14
        assert first["evaluation"]["oos"]["final_equity"] == 10000 + net
    assert eroded[4]["method"] == "REVERSION" and eroded[4]["attempt_count"] == 1
    assert profitable[4]["terminal_status"] == "NO_OP"
    assert profitable[4]["attempt_count"] == 0
    assert profitable[4]["failure_codes"] == ["MODEL_DECLINED"]
