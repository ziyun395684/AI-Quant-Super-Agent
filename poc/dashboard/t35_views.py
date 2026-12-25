"""Owner-only T35 projections. Only the local host publishes, never an HTTP client."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing

from poc.dashboard.workspace_library import Library

_MISSION = "t35-stock-261225-2331"
_FEEDBACK = ("LOSS", "LAG", "LEAD", "FLAT", "NO_FILL")
_TOTALS = {"calls", "tokens", "estimated_micro_fen"}
_HEAD = {"mission", "approval", "status", "rounds", "paused", "resumed", "qualification"}
_POSITIVE = {"days", "weight_bps"}
_UNSIGNED = {"fills", "drawdown_bps", "cost_fen"}
_SIGNED = {"return_bps", "benchmark_bps"}
_FIELDS = {"round", "selected", "received", "feedback", "risk", "audit", "replay", "protocol"}
# Avoid rounding any integer sent through the browser's JSON parser.
_SAFE = 2**53 - 1


def _require(ok):
    if not ok:
        raise ValueError("invalid T35 personal report")


def _hex(value, size=64):
    return type(value) is str and len(value) == size and re.fullmatch("[a-f0-9]+", value)


def _numbers(obj, keys, minimum):
    return all(type(obj[k]) is int and minimum <= obj[k] <= _SAFE for k in keys)


def _payload(report):
    _require(
        type(report) is dict
        and report.keys() == _HEAD | _TOTALS
        and report["mission"] == _MISSION
        and _hex(report["approval"])
        and report["status"] == "STOPPED"
        and report["paused"] is True
        and report["resumed"] is True
        and report["qualification"] == "NOT_RUN"
        and _numbers(report, _TOTALS, 1)
        and type(report["rounds"]) is list
        and len(report["rounds"]) == 2
    )
    received = "FIRST"
    for number, row in enumerate(report["rounds"], 1):
        _require(
            type(row) is dict
            and row.keys() == _FIELDS | _POSITIVE | _UNSIGNED | _SIGNED
            and type(row["round"]) is int
            and row["round"] == number
            and type(row["selected"]) is str
            and re.fullmatch(r"C(?!00)[0-9]{2}", row["selected"])
            and row["received"] == received
            and row["feedback"] in _FEEDBACK
            and _numbers(row, _POSITIVE, 1)
            and row["weight_bps"] <= 5000
            and _numbers(row, _UNSIGNED, 0)
            and _numbers(row, _SIGNED, -_SAFE)
            and row["risk"] in ("PASS", "REJECT")
            and row["audit"] == "PASS"
            and row["replay"] == "MATCHED"
            and _hex(row["protocol"])
        )
        received = row["feedback"]
    return json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(owner, payload):
    return hashlib.sha256(f"T35.v1\0{owner}\0{payload}".encode()).hexdigest()


def _verified(owner, row):
    subject, mission, approval, payload, digest = row
    _require(
        subject == owner
        and type(payload) is str
        and len(payload) <= 4096
        and _digest(owner, payload) == digest
    )
    report = json.loads(payload)
    _require(
        _payload(report) == payload
        and mission == report["mission"]
        and approval == report["approval"]
    )
    return report


def _matching(db, owner, approval):
    return db.execute(
        """SELECT owner,mission,approval,payload,digest FROM t35_reports
           WHERE owner=? OR approval=?""",
        (owner, approval),
    ).fetchall()


def publish(library: Library, owner: str, report: dict) -> bool:
    """Return True only for a new record. Never update or reassign a prior publication."""
    _require(_hex(owner, 32))
    payload = _payload(report)
    approval = report["approval"]
    with library.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS t35_reports(
            owner TEXT NOT NULL, mission TEXT NOT NULL, approval TEXT NOT NULL UNIQUE,
            payload TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(owner, mission))""")
        rows = _matching(db, owner, approval)
        created = not rows
        if created:
            db.execute(
                "INSERT INTO t35_reports(owner,mission,approval,payload,digest) VALUES(?,?,?,?,?)",
                (owner, _MISSION, approval, payload, _digest(owner, payload)),
            )
            rows = _matching(db, owner, approval)
        _require(len(rows) == 1 and _verified(owner, rows[0]) == report)
        return created


def reports(library: Library, owner: str) -> list[dict]:
    """No migration, model activity, accounting entry or cross-owner lookup on reads."""
    _require(_hex(owner, 32))
    uri = library.database.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='t35_reports'"
        ).fetchone():
            return []
        rows = db.execute(
            "SELECT owner,mission,approval,payload,digest FROM t35_reports WHERE owner=?",
            (owner,),
        )
        return [_verified(owner, row) for row in rows]
