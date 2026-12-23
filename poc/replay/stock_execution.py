"""Reconcile LAB stock lots to recorded orders and posted trades under the replay lock."""

from decimal import Decimal
from hashlib import sha256

from poc.data.local_daily import SHANGHAI
from poc.replay.simulated_order_journal import SyntheticOrderIntent
from poc.research.lab_strategy import encode


def require_intent(intent, run, ordinal, instrument, delta):
    if (
        intent.run_id != run
        or intent.ordinal != ordinal
        or intent.instrument != instrument
        or delta not in (-1, 1)
        or intent.side != ("BUY" if delta > 0 else "SELL")
        or intent.quantity_lots != abs(delta)
    ):
        raise ValueError("stock intent inconsistent with previous target")


def _orders(conn, run):
    return {
        ordinal: SyntheticOrderIntent(run, ordinal, symbol, side, size, limit)
        for ordinal, symbol, side, size, limit in conn.execute(
            "SELECT ordinal,instrument,side,quantity_lots,limit_ticks "
            "FROM m02_synthetic_order_intent WHERE run_id=?",
            (run,),
        )
    }


def _trades(conn, account):
    # A fill run can be internally consistent yet belong to another order book.
    # Use the actual receipt for identity and the posting for financial effects.
    rows = conn.execute(
        "SELECT e.fill_id,json_extract(f.payload,'$.run_id'),"
        "json_extract(f.payload,'$.ordinal'),json_extract(f.payload,'$.event_time'),"
        "json_extract(f.payload,'$.bar_digest'),e.instrument,e.side,e.quantity,e.price,e.fee,e.cash_delta "
        "FROM synthetic_ledger_entries e JOIN synthetic_fills f USING(account_id,fill_id) "
        "WHERE e.account_id=?",
        (account,),
    )
    return {
        fill: (*identity, Decimal(price), Decimal(fee), Decimal(change))
        for fill, *identity, price, fee, change in rows
    }


def verify_execution(conn, account, plan, events):
    """Rebuild the one-unit book without accepting project_day's lots as a starting point.

    verify_stock has already checked the ledger entries against the persisted fills,
    clock and order effects. Check each prefix, including lots closed before restart.
    """
    rules = plan.rules
    orders = _orders(conn, rules.order_run)
    trades = _trades(conn, account)
    cash = rules.initial
    lots = []
    cost = realized = target = 0
    traded = bool(trades)
    intent = None
    for seq, event in enumerate(events, 1):
        snapshot = plan.snapshots[seq - 1]
        bar = snapshot.bar
        day = bar.event_time.astimezone(SHANGHAI).date().isoformat()
        row = event["row"]
        price = row["price"]
        if type(price) is not int or price * snapshot.tick_size != bar.close:
            raise ValueError("stock price differs from visible close")
        order = target - len(lots)
        if bool(order) != bool(intent) or row["order_units"] != order:
            raise ValueError("missing or spurious recorded stock intent")
        fill = event["fill_id"]
        delta = fee = 0
        if fill is not None:
            if intent is None or event["rejection"] is not None:
                raise ValueError("stock fill without active intent")
            if (order > 0 and price > intent.limit_ticks) or (
                order < 0 and price < intent.limit_ticks
            ):
                raise ValueError("stock fill outside recorded intent limit")
            delta = order
            fee = rules.fee + (rules.surcharge if order < 0 else 0)
            change = -delta * price - fee
            pending = events[seq - 2]["pending"]
            expected_id = sha256(encode([pending, snapshot.snapshot_id, price, fee])).hexdigest()
            if fill != expected_id or trades.pop(fill, None) != (
                intent.run_id,
                intent.ordinal,
                bar.event_time.isoformat(),
                snapshot.snapshot_id,
                bar.instrument,
                intent.side,
                intent.quantity_lots,
                price,
                fee,
                change,
            ):
                raise ValueError("stock lot or fill differs from recorded intent")
            cash += change
            if order > 0:
                lots = [
                    {"day": day, "price": price, "units": intent.quantity_lots, "fill_id": fill}
                ]
                cost = price + fee
            else:
                if not lots or lots[0]["day"] >= day:
                    raise ValueError("stock lot not available to sell")
                lots = []
                realized += change - cost
                cost = 0
        elif bool(intent) != bool(event["rejection"]):
            raise ValueError("stock rejection inconsistent with recorded intent")
        if encode(event["lots"]) != encode(lots) or encode(
            [row["units"], row["fill_units"], row["fee"], row["cash"], row["equity"]]
        ) != encode([len(lots), delta, fee, cash, cash + len(lots) * price]):
            raise ValueError("stock lot or balance differs from booked position")
        target = row["next_target"]
        if type(target) is not int or target not in (0, 1):
            raise ValueError("invalid stock target")
        intent = orders.pop(seq, None)
        pending = event["pending"]
        if pending is not None:
            next_intent = SyntheticOrderIntent(**pending)
            require_intent(next_intent, rules.order_run, seq, bar.instrument, target - len(lots))
            if intent != next_intent or seq == len(plan.snapshots):
                raise ValueError("stock intent differs from recorded order")
        elif intent or (target != len(lots) and seq < len(plan.snapshots)):
            raise ValueError("missing stock intent for next close")

    balance = conn.execute(
        "SELECT cash,realized_pnl FROM synthetic_accounts WHERE account_id=?", (account,)
    ).fetchone()
    positions = [
        (symbol, quantity, Decimal(average))
        for symbol, quantity, average in conn.execute(
            "SELECT instrument,quantity,average_cost FROM synthetic_positions WHERE account_id=?",
            (account,),
        )
    ]
    expected = [(f"SYN_{rules.symbol}", len(lots), cost)] if traded else []
    if (
        orders
        or trades
        or positions != expected
        or tuple(map(Decimal, balance)) != (cash, realized)
    ):
        raise ValueError("stock lot history differs from actual account")
