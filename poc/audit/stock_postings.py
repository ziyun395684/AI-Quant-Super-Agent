"""Check the scratch replay's daily postings against the independently verified trace."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from poc.audit.stock_reconciliation import StockMismatch, _encoded


def _require(condition):
    if not condition:
        raise StockMismatch("STOCK_POSTINGS_MISMATCH")


def _postings(event):
    account = event["account_id"]
    entries = []
    orders = []
    states = []
    cash = event["window"]["initial_cash"]
    prior = None
    for item in event["events"]:
        row = item["row"]
        if prior:
            orders.append(
                (
                    prior["run_id"],
                    prior["ordinal"],
                    prior["instrument"],
                    prior["side"],
                    prior["quantity_lots"],
                    prior["limit_ticks"],
                )
            )
            states.append(
                (
                    prior["run_id"],
                    prior["ordinal"],
                    "MATCHED" if item["fill_id"] else "REJECTED",
                    item["fill_id"],
                    item["rejection"],
                )
            )
        if item["fill_id"]:
            payload = {
                "account_id": account,
                "run_id": prior["run_id"],
                "ordinal": prior["ordinal"],
                "instrument": prior["instrument"],
                "side": prior["side"],
                "quantity": abs(row["fill_units"]),
                "price": str(Decimal(row["price"]).quantize(Decimal("0.00000001"))),
                "fee": str(Decimal(row["fee"]).quantize(Decimal("0.00000001"))),
                "bar_digest": row["ref"],
                "event_time": row["time"],
            }
            entries.append(
                (
                    item["fill_id"],
                    account,
                    prior["instrument"],
                    prior["side"],
                    abs(row["fill_units"]),
                    row["price"],
                    row["fee"],
                    row["cash"] - cash,
                    _encoded(payload),
                )
            )
        cash = row["cash"]
        prior = item["pending"]
    return orders, states, entries


def _verify_clock(db, event, dataset_version):
    account = event["account_id"]
    run = event["run_id"]
    daily = []
    effects = []
    prior = None
    for item in event["events"]:
        row = item["row"]
        at = datetime.fromisoformat(row["time"]).isoformat(timespec="microseconds")
        daily.append([row["ref"], at])
        fill = None
        if item["fill_id"]:
            fill = {key: prior[key] for key in ("run_id", "ordinal", "instrument", "side")}
            fill.update(
                quantity=prior["quantity_lots"],
                price=str(row["price"]),
                fee=str(row["fee"]),
                event_time=row["time"],
                bar_digest=row["ref"],
            )
        digest = sha256(
            _encoded({"account_id": account, "fill_id": item["fill_id"], "fill": fill})
        ).hexdigest()
        effects.append((run, item["sequence"], row["ref"], digest))
        prior = item["pending"]
    plan = _encoded([dataset_version, daily, "STOCK_CLOSE_V1"])
    _require(
        db.execute("SELECT run_id,plan,plan_digest,consumed FROM synthetic_replay_clock").fetchall()
        == [(run, plan, sha256(plan).hexdigest(), len(daily))]
    )
    _require(
        db.execute(
            "SELECT run_id,sequence,snapshot_id,payload_digest FROM synthetic_replay_effects "
            "ORDER BY sequence"
        ).fetchall()
        == effects
    )


def verify_postings(path, event, dataset_version):
    """Each host review creates a new database that contains exactly this run."""
    orders, states, entries = _postings(event)
    task = event["task_id"]
    trace = event["events"]
    account = event["account_id"]
    body = _encoded(event)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        read = db.execute
        _require(
            read("SELECT task_id,digest,payload FROM lab_stock_replays").fetchall()
            == [(task, sha256(body).hexdigest(), body)]
        )
        _require(
            read(
                "SELECT task_id,sequence,payload FROM lab_stock_events ORDER BY sequence"
            ).fetchall()
            == [(task, item["sequence"], _encoded(item)) for item in trace]
        )
        _verify_clock(db, event, dataset_version)
        _require(
            read(
                "SELECT run_id,ordinal,instrument,side,quantity_lots,limit_ticks "
                "FROM m02_synthetic_order_intent ORDER BY ordinal"
            ).fetchall()
            == orders
        )
        _require(
            read(
                "SELECT run_id,ordinal,status,evidence_digest,reason_code "
                "FROM m02_synthetic_order_state ORDER BY ordinal"
            ).fetchall()
            == states
        )
        _require(read("SELECT COUNT(*) FROM synthetic_fills").fetchone() == (len(entries),))
        actual = read(
            "SELECT e.fill_id,e.account_id,e.instrument,e.side,e.quantity,e.price,e.fee,e.cash_delta,f.payload "
            "FROM synthetic_ledger_entries AS e LEFT JOIN synthetic_fills AS f "
            "ON f.fill_id=e.fill_id AND f.account_id=e.account_id ORDER BY e.sequence"
        ).fetchall()
        _require(len(actual) == len(entries))
        for stored, expected in zip(actual, entries, strict=True):
            _require(
                stored[:5] + tuple(map(Decimal, stored[5:8])) + (_encoded(json.loads(stored[8])),)
                == expected
            )
        [(key, initial, cash, realized)] = read(
            "SELECT account_id,initial_cash,cash,realized_pnl FROM synthetic_accounts"
        )
        basis = profit = 0
        effects = []
        for entry, (change,) in zip(
            entries,
            read("SELECT realized_delta FROM synthetic_ledger_entries ORDER BY sequence"),
            strict=True,
        ):
            _, _, _, side, _, _, _, delta, payload = entry
            if side == "BUY":
                basis = -delta
                _require(Decimal(change) == 0)
            else:
                _require(Decimal(change) == delta - basis)
                profit += delta - basis
                basis = 0
            effects.append((event["run_id"], json.loads(payload)["ordinal"], entry[0]))
        _require(
            key == account
            and Decimal(initial) == event["window"]["initial_cash"]
            and Decimal(cash) == trace[-1]["row"]["cash"]
            and Decimal(realized) == profit
        )
        _require(
            read(
                "SELECT run_id,account_id,fill_run_id FROM synthetic_replay_account_binding"
            ).fetchall()
            == [(event["run_id"], account, orders[0][0] if entries else None)]
        )
        _require(
            read(
                "SELECT run_id,ordinal,fill_id FROM synthetic_replay_order_effects ORDER BY ordinal"
            ).fetchall()
            == effects
        )
        positions = read(
            "SELECT account_id,instrument,quantity,average_cost FROM synthetic_positions"
        ).fetchall()
        expected_positions = (
            [(account, entries[-1][2], trace[-1]["row"]["units"], basis)] if entries else []
        )
        _require([(a, s, q, Decimal(cost)) for a, s, q, cost in positions] == expected_positions)
