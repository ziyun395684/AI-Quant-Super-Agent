import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from poc.budget.offline_cost_review import MAX_BYTES, MAX_ROWS, ReviewError, review_costs


def rid(number):
    return f"{number:032x}"


def charge(number, cents):
    return {"reservation_id": rid(number), "actual_cents": cents}


def statement(path, entries, source="synthetic"):
    path.write_text(json.dumps({"source": source, "entries": entries}), encoding="utf-8")
    return path


def budget(path, rows=()):
    # Minimal projection fixture: this also detects accidental coupling to account writes.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE aqs_budget_reservations ("
            "reservation_id TEXT, status TEXT, amount_cents INTEGER, settled_cents INTEGER)"
        )
        db.executemany("INSERT INTO aqs_budget_reservations VALUES (?, ?, ?, ?)", rows)
    return path


def cli(db, bill):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "poc.budget.offline_cost_review",
            "--budget-db",
            str(db),
            "--statement",
            str(bill),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def test_cli_classifies_findings_without_mutating_inputs(tmp_path):
    db = budget(
        tmp_path / "budget #1%.sqlite",
        [
            (rid(1), "UNKNOWN", 100, 0),
            (rid(2), "UNKNOWN", 100, 0),
            (rid(3), "RESERVED", 100, 0),
            (rid(4), "SETTLED", 100, 20),
            (rid(5), "SETTLED", 100, 0),
            (rid(7), "RESERVED", 100, 0),
            (rid(8), "UNKNOWN", 100, 0),
        ],
    )
    bill = statement(
        tmp_path / "bill.json",
        [
            charge(8, 101),
            charge(6, 3),
            charge(5, 0),
            charge(4, 30),
            charge(2, 0),
            charge(3, 100),
        ],
    )
    before = db.read_bytes(), bill.read_bytes()
    process = cli(db, bill)
    assert process.returncode == 0, process.stderr
    assert process.stderr == ""
    payload = json.loads(process.stdout)
    assert payload["source"] == "synthetic" and payload["mode"] == "read_only_review"
    results = payload["results"]
    assert [item["reservation_id"] for item in results] == [rid(i) for i in range(1, 9)]
    assert [item["finding"] for item in results] == [
        "NO_STATEMENT_ENTRY",
        "REVIEW_REQUIRED",
        "REVIEW_REQUIRED",
        "SETTLED_AMOUNT_MISMATCH",
        "MATCHED",
        "NO_RESERVATION",
        "NO_STATEMENT_ENTRY",
        "ABOVE_RESERVATION",
    ]
    assert results[0]["statement_cents"] is None
    assert results[1] == {
        "reservation_id": rid(2),
        "status": "UNKNOWN",
        "reservation_cents": 100,
        "settled_cents": None,
        "statement_cents": 0,
        "finding": "REVIEW_REQUIRED",
    }
    assert cli(db, bill).stdout == process.stdout
    assert (db.read_bytes(), bill.read_bytes()) == before
    assert set(tmp_path.iterdir()) == {db, bill}


@pytest.mark.parametrize("amount", [True, -1, 1.0, "1", 1 << 63, None])
def test_statement_cents_require_exact_nonnegative_integers(tmp_path, amount):
    db = budget(tmp_path / "budget.db")
    bill = statement(tmp_path / "bill.json", [charge(1, amount)])
    with pytest.raises(ReviewError, match="invalid integer cents"):
        review_costs(db, bill)


@pytest.mark.parametrize(
    "payload",
    [
        '{"source":"synthetic","source":"synthetic","entries":[]}',
        '{"source":"provider","entries":[]}',
        '{"source":"synthetic","entries":[{"reservation_id":"not-an-id","actual_cents":1}]}',
        json.dumps({"source": "synthetic", "entries": [charge(1, 0), charge(1, 0)]}),
    ],
)
def test_invalid_or_duplicate_statements_do_not_output_partial_report(tmp_path, payload):
    db = budget(tmp_path / "budget.db")
    bill = tmp_path / "bill.json"
    bill.write_text(payload, encoding="utf-8")
    result = cli(db, bill)
    assert result.returncode == 2
    assert result.stdout == "" and "rejected" in result.stderr


def test_statement_byte_and_both_row_caps(tmp_path):
    db = budget(tmp_path / "budget.db")
    bill = tmp_path / "bill.json"
    bill.write_bytes(b" " * (MAX_BYTES + 1))
    with pytest.raises(ReviewError, match="statement exceeds byte limit"):
        review_costs(db, bill)
    statement(bill, [charge(i, 0) for i in range(MAX_ROWS + 1)])
    assert bill.stat().st_size < MAX_BYTES
    with pytest.raises(ReviewError, match="statement exceeds row limit"):
        review_costs(db, bill)
    statement(bill, [])
    full = budget(tmp_path / "full.db", ((rid(i), "UNKNOWN", 1, 0) for i in range(MAX_ROWS + 1)))
    with pytest.raises(ReviewError, match="budget copy exceeds row limit"):
        review_costs(full, bill)


@pytest.mark.parametrize(
    "rows",
    [
        [(rid(1), "PENDING", 10, 0)],
        [(rid(1), "UNKNOWN", 10, 2)],
        [(rid(1), "SETTLED", 10, 11)],
        [(rid(1), "RESERVED", 0, 0)],
        [(rid(1), "UNKNOWN", 10, 0)] * 2,
    ],
)
def test_inconsistent_budget_snapshot_is_rejected(tmp_path, rows):
    db = budget(tmp_path / "budget.db", rows)
    bill = statement(tmp_path / "bill.json", [])
    with pytest.raises(ReviewError, match="inconsistent budget reservation"):
        review_costs(db, bill)


def test_missing_database_is_not_created_and_schema_error_has_no_report(tmp_path):
    db = tmp_path / "budget.db"
    bill = statement(tmp_path / "bill.json", [])
    result = cli(db, bill)
    assert result.returncode == 2 and result.stdout == ""
    assert not db.exists()
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER)")
    result = cli(db, bill)
    assert result.returncode == 2 and result.stdout == ""
    assert "could not read" in result.stderr
