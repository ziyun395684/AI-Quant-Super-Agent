"""Read-only inspection of an isolated SQLite budget copy and synthetic cost statement."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

MAX_BYTES = 1 << 20
MAX_ROWS = 10_000
MAX_CENTS = (1 << 63) - 1
RESERVATION_ID = re.compile(r"[0-9a-f]{32}")


class ReviewError(ValueError):
    """The review could not be completed without guessing or dropping data."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ReviewError("duplicate JSON key")
        result[key] = value
    return result


def _id(value: object) -> str:
    if not isinstance(value, str) or RESERVATION_ID.fullmatch(value) is None:
        raise ReviewError("invalid reservation ID")
    return value


def _cents(value: object) -> int:
    if type(value) is not int or not 0 <= value <= MAX_CENTS:
        raise ReviewError("invalid integer cents")
    return value


def _statement(path: Path) -> dict[str, int]:
    if not path.is_file():
        raise ReviewError("statement must be a local regular file")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ReviewError("statement exceeds byte limit")
    try:
        payload = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ReviewError("invalid statement JSON") from exc
    if (
        not isinstance(payload, dict)
        or payload.keys() != {"source", "entries"}
        or payload["source"] != "synthetic"
        or not isinstance(payload["entries"], list)
    ):
        raise ReviewError("expected a synthetic statement with entries")
    if len(payload["entries"]) > MAX_ROWS:
        raise ReviewError("statement exceeds row limit")
    charges: dict[str, int] = {}
    for entry in payload["entries"]:
        if not isinstance(entry, dict) or entry.keys() != {"reservation_id", "actual_cents"}:
            raise ReviewError("invalid statement entry")
        rid = _id(entry["reservation_id"])
        if rid in charges:
            raise ReviewError("duplicate statement reservation")
        charges[rid] = _cents(entry["actual_cents"])
    return charges


def _reservations(path: Path) -> dict[str, tuple[str, int, int]]:
    if not path.is_file():
        raise ReviewError("budget copy must be a local regular file")
    # as_uri() escapes special path characters before the read-only URI option is appended.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        rows = db.execute(
            "SELECT reservation_id, status, amount_cents, settled_cents "
            "FROM aqs_budget_reservations LIMIT ?",
            (MAX_ROWS + 1,),
        ).fetchall()
    if len(rows) > MAX_ROWS:
        raise ReviewError("budget copy exceeds row limit")
    reservations: dict[str, tuple[str, int, int]] = {}
    for rid, status, reserved, settled in rows:
        rid, reserved, settled = _id(rid), _cents(reserved), _cents(settled)
        if (
            status not in ("RESERVED", "UNKNOWN", "SETTLED")
            or reserved == 0
            or settled > reserved
            or (status != "SETTLED" and settled != 0)
            or rid in reservations
        ):
            raise ReviewError("inconsistent budget reservation")
        reservations[rid] = (status, reserved, settled)
    return reservations


def review_costs(budget_db: Path, statement: Path) -> dict[str, object]:
    charges = _statement(statement)
    reservations = _reservations(budget_db)
    results: list[dict[str, object]] = []
    for rid in sorted(reservations.keys() | charges.keys()):
        actual = charges.get(rid)
        if rid not in reservations:
            status = reserved = settled = None
            finding = "NO_RESERVATION"
        else:
            status, reserved, settled = reservations[rid]
            if actual is None:
                finding = "NO_STATEMENT_ENTRY"
            elif status == "SETTLED":
                finding = "MATCHED" if actual == settled else "SETTLED_AMOUNT_MISMATCH"
            elif actual > reserved:
                finding = "ABOVE_RESERVATION"
            else:
                finding = "REVIEW_REQUIRED"
        results.append(
            {
                "reservation_id": rid,
                "status": status,
                "reservation_cents": reserved,
                "settled_cents": settled if status == "SETTLED" else None,
                "statement_cents": actual,
                "finding": finding,
            }
        )
    return {"source": "synthetic", "mode": "read_only_review", "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget-db", type=Path, required=True, help="isolated SQLite copy")
    parser.add_argument("--statement", type=Path, required=True, help="synthetic JSON only")
    args = parser.parse_args()
    try:
        report = review_costs(args.budget_db, args.statement)
    except ReviewError as exc:
        print(f"Cost review rejected: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error):
        print("Cost review could not read the input files", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
