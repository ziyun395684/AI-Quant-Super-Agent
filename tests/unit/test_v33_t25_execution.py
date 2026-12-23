"""T25 F05/F06 — next-close limits and single-unit position evidence."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from decimal import Decimal

import pytest

from poc.replay import lab_stock_replay as replay
from poc.replay import stock_checkpoint, stock_events
from poc.research.lab_strategy import encode

from . import test_m08_synthetic_review_ledger as audit
from . import test_m09_local_daily_replay as daily

lab = audit.lab
frozen_stock = audit.frozen_stock
stock_case = daily.stock_case


def rows(path, sql):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


def state(path):
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


@pytest.mark.parametrize("side,ordinal,ticks", [("BUY", 2, 1020), ("SELL", 4, 970)])
@pytest.mark.parametrize("cross", [True, False], ids=["outside", "at-limit"])
def test_v33_t25_recorded_limit_and_restart(
    frozen_stock, tmp_path, monkeypatch, side, ordinal, ticks, cross
):
    journal, _, _, store, _, archive = frozen_stock
    path = tmp_path / "limit.db"
    args = journal, store, path, archive["archive"]["task_id"]
    original = stock_events.limit_prices
    limit = ticks + ((-1 if side == "BUY" else 1) if cross else 0)

    def narrower(symbol, previous):
        low, high = original(symbol, previous)
        if side == "BUY" and previous == 1010:
            return low, limit
        if side == "SELL" and previous == 980:
            return limit, high
        return low, high

    monkeypatch.setattr(stock_events, "limit_prices", narrower)
    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        for i in range(1, ordinal + 1):
            assert run.step(lease, i)
        run.release(lease)
    assert rows(
        path,
        f"SELECT side,quantity_lots,limit_ticks FROM m02_synthetic_order_intent WHERE ordinal={ordinal}",
    ) == [(side, 1, limit)]
    before = rows(path, "SELECT cash,realized_pnl FROM synthetic_accounts")
    positions = rows(path, "SELECT * FROM synthetic_positions")
    entries = rows(path, "SELECT * FROM synthetic_ledger_entries")
    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        assert run.step(lease, ordinal + 1)
        assert not run.step(lease, ordinal + 1)
        run.release(lease)
    status = rows(
        path, f"SELECT status,reason_code FROM m02_synthetic_order_state WHERE ordinal={ordinal}"
    )
    event = json.loads(
        rows(path, f"SELECT payload FROM lab_stock_events WHERE sequence={ordinal + 1}")[0][0]
    )
    if cross:
        assert status == [("REJECTED", "LIMIT_PRICE")]
        assert event["fill_id"] is None and event["row"]["fee"] == event["row"]["fill_units"] == 0
        assert rows(path, "SELECT * FROM synthetic_ledger_entries") == entries
        assert rows(path, "SELECT * FROM synthetic_positions") == positions
        assert rows(path, "SELECT cash,realized_pnl FROM synthetic_accounts") == before
        assert rows(path, "SELECT count(*) FROM synthetic_fills") == [(len(entries),)]
    else:
        assert status == [("MATCHED", None)] and event["row"]["fee"] == 7
        assert (
            Decimal(
                rows(path, f"SELECT price FROM synthetic_ledger_entries WHERE side='{side}'")[0][0]
            )
            == limit
        )
    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        for i in range(ordinal + 2, 11):
            run.step(lease, i)
        if cross:
            with pytest.raises(ValueError, match="accounting mismatch"):
                run.finish(lease)
            assert rows(path, "SELECT * FROM lab_stock_replays") == []
        else:
            result = run.finish(lease)["replay"]
            assert result["comparison"]["status"] == "EXACT"
            assert result["window"]["fees"] == 14
        run.release(lease)


def test_v33_t25_intent_must_describe_the_previous_target(stock_case):
    args, _ = stock_case
    with closing(replay.StockReplay(*args)) as run:
        plan = run.plan
        lease = run.claim()
        run.step(lease, 1)
        run.step(lease, 2)
        run.release(lease)
    day = json.loads(rows(args[2], "SELECT payload FROM lab_stock_events WHERE sequence=2")[0][0])
    for field, value in (
        ("side", "SELL"),
        ("quantity_lots", 2),
        ("instrument", "SYN_OTHER"),
        ("run_id", "a" * 32),
        ("ordinal", 1),
    ):
        bad = day | {"pending": day["pending"] | {field: value}}
        with pytest.raises(ValueError, match="intent"):
            stock_events.project_day(
                plan.rules,
                3,
                plan.snapshots[1].bar,
                plan.snapshots[2],
                bad,
                replay.target_units,
                final=True,
            )


def drift(monkeypatch, changes, when=3):
    original = replay.project_day

    def broken(*args, **kwargs):
        day, fill = original(*args, **kwargs)
        if day["sequence"] == when:
            day = deepcopy(day)
            day["lots"][0].update(changes)
        return day, fill

    monkeypatch.setattr(replay, "project_day", broken)
    monkeypatch.setattr(stock_checkpoint, "project_day", broken)


@pytest.mark.parametrize(
    "change",
    [{"units": 3}, {"units": True}, {"day": "2026-01-13"}, {"price": 1099}, {"fill_id": "b" * 64}],
)
def test_v33_t25_bad_lot_rolls_back_entire_close(stock_case, monkeypatch, change):
    args, _ = stock_case
    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        for i in (1, 2):
            run.step(lease, i)
        before = state(args[2])
        with monkeypatch.context() as fault:
            drift(fault, change)
            with pytest.raises(ValueError, match="lot"):
                run.step(lease, 3)
        assert state(args[2]) == before
        assert run.step(lease, 3)
        result = run.finish(lease)["replay"]
        assert result["events"][-1]["lots"][0]["units"] == 1
        assert rows(args[2], "SELECT count(*) FROM synthetic_fills") == [(1,)]
        run.release(lease)


def test_v33_t25_corrupt_historical_lot_blocks_publication_and_reclaim(
    frozen_stock, tmp_path, monkeypatch
):
    journal, _, _, store, _, archive = frozen_stock
    db = tmp_path / "lots.db"
    args = journal, store, db, archive["archive"]["task_id"]
    # Day four carries a buy, then day five sells it. The final account is flat.
    change = {"price": 980}
    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        for i in range(1, 11):
            run.step(lease, i)
        assert rows(db, "SELECT quantity FROM synthetic_positions") == [(0,)]
        with closing(sqlite3.connect(db)) as conn, conn:
            cp = stock_checkpoint.Checkpoint.read(conn, args[3], run.plan.digest)
            head = run.plan.digest
            for i, payload, fence in conn.execute(
                "SELECT sequence,payload,fence FROM lab_stock_events ORDER BY sequence"
            ).fetchall():
                day = json.loads(payload)
                if i == 4:
                    day["lots"][0].update(change)
                    conn.execute(
                        "UPDATE lab_stock_events SET payload=? WHERE sequence=4", (encode(day),)
                    )
                head = stock_checkpoint._chain(head, day, fence)
            cp.head = head
            cp.save(conn)
        drift(monkeypatch, change, when=4)
        before = state(db)
        with pytest.raises(ValueError, match="lot"):
            run.finish(lease)
        assert state(db) == before
        run.release(lease)
    before = state(db)
    with closing(replay.StockReplay(*args)) as run, pytest.raises(ValueError, match="lot"):
        run.claim()
    assert state(db) == before and not rows(db, "SELECT * FROM lab_stock_replays")


def test_v33_t25_fill_must_belong_to_recorded_order(stock_case, monkeypatch):
    """A well-shaped run id from another task cannot own this order's first fill."""
    from dataclasses import replace

    args, _ = stock_case
    project = replay.project_day

    def misrouted(*args, **kwargs):
        event, fill = project(*args, **kwargs)
        if fill is not None:
            other_run = "a" * 32 if fill.run_id != "a" * 32 else "b" * 32
            fill = replace(fill, run_id=other_run)
        return event, fill

    with closing(replay.StockReplay(*args)) as run:
        lease = run.claim()
        run.step(lease, 1)
        run.step(lease, 2)
        before = state(args[2])
        with monkeypatch.context() as fault:
            fault.setattr(replay, "project_day", misrouted)
            fault.setattr(stock_checkpoint, "project_day", misrouted)
            with pytest.raises(ValueError, match="intent"):
                run.step(lease, 3)
        assert state(args[2]) == before
        run.release(lease)
    result = replay.replay_stock_fixture(*args)["replay"]
    assert result["status"] == "RECONCILED"
    assert rows(args[2], "SELECT count(*) FROM synthetic_fills") == [(1,)]
    assert rows(
        args[2],
        "SELECT json_extract(payload, '$.run_id'),json_extract(payload, '$.ordinal') "
        "FROM synthetic_fills",
    ) == rows(args[2], "SELECT run_id,ordinal FROM m02_synthetic_order_intent")
