"""Independent accounting of the non-blind historical result. Never grants admission."""

from fractions import Fraction

from poc.research import t18_history as h
from poc.research.hypothesis_contract import assess_stock_risk
from poc.research.t18_protocol import digest, require


def reconcile(out):
    require(h._digest({k: v for k, v in out.items() if k != "digest"}) == out["digest"], "outcome")
    rows = out["equity"]
    fills = out["trades"]
    cash = initial = high = h._CONFIG.initial_cash
    shares = cost = closed = index = 0
    dd = Fraction()
    prev = None
    require(len(rows) >= 60, "sample")
    for r in rows:
        day = r["date"]
        price = r["close_fen"]
        require((prev is None or prev < day) and type(price) is int and price > 0, "session")
        if index < len(fills) and fills[index]["date"] == day:
            t = fills[index]
            q = t["shares"]
            side = t["side"]
            require(
                prev is not None
                and t["signal_date"] == prev
                and side in ("BUY", "SELL")
                and type(q) is int
                and q > 0
                and q % 100 == 0
                and t["price_fen"] == price,
                "execution",
            )
            delta = q if side == "BUY" else -q
            fee = q * (
                h._COSTS.buy_fee_ticks_per_unit if delta > 0 else h._COSTS.sell_fee_ticks_per_unit
            )
            shares += delta
            cash -= delta * price + fee
            cost += fee
            closed += int(delta < 0 and shares == 0)
            require(
                (cost >= 0 and cash >= 0 and shares >= 0)
                and (cash, shares, fee) == (t["cash_fen"], t["position"], t["cost_fen"]),
                "fill",
            )
            index += 1
        wealth = cash + shares * price
        require((cash, shares, wealth) == (r["cash_fen"], r["shares"], r["equity_fen"]), "account")
        high = max(high, wealth)
        dd = max(dd, Fraction(high - wealth, high))
        prev = day
    first = rows[0]["close_fen"]
    net = Fraction(wealth - initial, initial)
    require(
        index == len(fills)
        and cost == out["cost_fen"]
        and (round(10000 * net), round(10000 * dd), round(Fraction(price - first, first) * 10000))
        == (out["return_bps"], out["drawdown_bps"], out["benchmark_bps"]),
        "metrics",
    )
    risk = assess_stock_risk(net_return=net, max_drawdown=dd, completed_trades=closed)
    reasons = list(risk.reason_codes)
    if closed == 0:
        reasons.append("NO_COMPLETED_TRADE")
    return {
        "result": out["digest"],
        "closed": closed,
        "initial": initial,
        "final": wealth,
        "net": str(net),
        "drawdown": str(dd),
        "fees": cost,
        "risk": "REJECT" if reasons else "PASS",
        "reasons": reasons,
        "days": len(rows),
        "fills": index,
        "account": digest(rows),
        "orders": digest(fills),
    }


def audit(frozen, out):
    require(
        out["spec_digest"] == frozen["spec_digest"]
        and out["candidate_id"] == frozen["selected"]
        and out["round_no"] == frozen["round"]
        and out["window"] == frozen["window"]
        and out["snapshot"] == frozen["snapshot"]
        and out["equity"][0]["date"] == frozen["window"]["test_start"]
        and out["equity"][-1]["date"] == frozen["window"]["test_end"],
        "version",
    )
    return {
        "authority": False,
        "scope": "NONBLIND_ACCOUNT",
        "protocol": digest(frozen),
        "status": "PASS",
        "evidence": reconcile(out),
    }
