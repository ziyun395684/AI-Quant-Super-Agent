"""Reconcile SHFE public daily settlement, market, instrument and trading reports."""

import json
import re
from datetime import date, datetime, time
from decimal import Decimal

from poc.data.exchange_history import check_rows, number

SHFE = "https://www.shfe.com.cn"
FILES = ("kx", "js", "ContractBaseInfo", "ContractDailyTradeArgument", "Settlement")


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _index(rows, day):
    results = {}
    for row in rows:
        cid = row["INSTRUMENTID"].upper()
        if not re.fullmatch(r"RB[0-9]{4}", cid):
            continue
        if cid in results or (day and row["TRADINGDAY"] != day):
            raise ValueError("duplicate or stale SHFE rule")
        results[cid] = row
    return results


def _effective(row, js, base, limits, account, day):
    listed = date.fromisoformat(base["OPENDATE"])
    expiry = date.fromisoformat(base["EXPIREDATE"])
    if (
        not listed <= day <= expiry
        or expiry.strftime("%y%m") != row["contract"][-4:]
        or base["COMMODITYID"] != "rb"
        or base["EXCHANGEID"] != "SHFE"
        or js["PRODUCTID"] != "rb_f"
    ):
        raise ValueError("delivery chain mismatch")
    fee = number(account["TRADEFEERATION"])
    flat = number(account["TRADEFEEUNIT"])
    discount = number(account["DISCOUNTRATE"])
    if (
        number(row["settlement"]) != number(account["SETTLEMENTPRICE"])
        or number(js["SETTLEMENTPRICE"]) != number(row["settlement"])
        or fee * 1000 != number(js["TRADEFEERATIO"])
        or flat != number(js["TRADEFEEUNIT"])
        or not 0 < fee < 1
        or flat != 0
        or discount > 1
    ):
        raise ValueError("settlement or fee unit disagreement")
    result = {
        "listed": listed.isoformat(),
        "expiry": expiry.isoformat(),
        "fee": str(fee),
        "flat": str(flat),
        "today_discount": str(discount),
    }
    if limits["PRICE_LIMITS"] != "":
        raise ValueError("special trading restriction needs review")
    for side, direction in (("LONG", "UPPER"), ("SHORT", "LOWER")):
        ratio = number(account[f"SPEC_{side}MARGINRATIO"])
        limit = number(limits[direction + "_VALUE"])
        intraday = number(limits[f"SPEC_{side}MARGINRATIO"])
        if not (
            0 < ratio <= 1
            and 0 < intraday <= 1
            and 0 < limit < 1
            and ratio == number(js[f"SPEC{side}MARGINRATIO"])
        ):
            raise ValueError("margin or trading limit disagreement")
        result["intraday_" + side.lower()] = str(intraday)
        result[side.lower()] = str(ratio)
        result[direction.lower()] = str(limit)
    return result


def _check_totals(doc):
    day = date.fromisoformat(doc["report_date"])
    if (
        date(int(doc["o_year"]), int(doc["o_month"]), int(doc["o_day"])) != day
        or doc["o_weekday"] != "一二三四五六日"[day.weekday()]
        or day.weekday() >= 5
    ):
        raise ValueError("SHFE header date conflict")
    declared = []
    grand = []
    volume = interest = 0
    expected = {}
    for record in doc["o_curproduct"]:
        group = record["PRODUCTGROUPID"]
        if not group:
            if record["PRODUCTID"] != "总计" or type(record["VOLUME"]) is not int:
                raise ValueError("SHFE product total missing")
            declared.append(record["VOLUME"])
            continue
        if group in expected or type(record["VOLUME"]) is not int:
            raise ValueError("duplicate product summary")
        expected[group] = record["VOLUME"]
    seen = set()
    counts = {}
    for row in doc["o_curinstrument"]:
        group = row["PRODUCTGROUPID"]
        if not group:
            if (
                row["PRODUCTID"] != "总计"
                or row["DELIVERYMONTH"] != ""
                or row["PRODUCTCLASS"] != "1"
                or any(type(row[k]) is not int for k in ("VOLUME", "OPENINTEREST"))
            ):
                raise ValueError("invalid exchange total")
            grand.append((row["VOLUME"], row["OPENINTEREST"]))
            continue
        if group == "sc_tas" and row["PRODUCTID"] == "sc_tas":
            continue
        month = row["DELIVERYMONTH"]
        if month == "efp" and row["PRODUCTID"] == group + "efp" and row.get("PRODUCTCLASS") == "5":
            continue
        lots = (row["VOLUME"], row["OPENINTEREST"])
        if (
            group not in expected
            or row.get("PRODUCTCLASS") != "1"
            or row["PRODUCTID"] != group + "_f"
            or any(type(x) is not int or x < 0 for x in lots)
            or (group, month) in seen
        ):
            raise ValueError("invalid SHFE group or lots")
        seen.add((group, month))
        if month == "小计":
            if counts.pop(group, None) != lots or expected.pop(group) != lots[0]:
                raise ValueError("inconsistent SHFE subtotal")
            volume += lots[0]
            interest += lots[1]
        elif re.fullmatch("[0-9]{2}(0[1-9]|1[0-2])", str(month)):
            n, m = counts.get(group, (0, 0))
            counts[group] = n + lots[0], m + lots[1]
        else:
            raise ValueError("invalid delivery month")
    if expected or counts:
        raise ValueError("missing SHFE subtotal")
    if declared != [volume] or grand != [(volume, interest)]:
        raise ValueError("SHFE grand totals conflict")


def shfe_day(day: date, read) -> dict:
    """Daily contract observations. Only RB has a historical rules adapter so far."""
    key = day.strftime("%Y%m%d")
    data = {}
    published = []
    for name in FILES:
        folder = "tradedata/future/dailydata" if name in ("kx", "js") else "busiparamdata/future"
        raw = read(f"{SHFE}/data/{folder}/{name}{key}.dat")
        obj = json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique)
        stamp = datetime.strptime(obj["update_date"], "%Y%m%d %H:%M:%S")
        if (
            stamp.date() != day
            or stamp.time() < time(15)
            or obj["report_date"] != key
            or obj.get("o_code", "0000") != "0000"
        ):
            raise ValueError("stale or unfinished SHFE report")
        published.append(stamp)
        data[name] = obj
    _check_totals(data["kx"])
    base, trade, account = (_index(data[name][name], key) for name in FILES[2:])
    schedules = _index(data["js"]["o_cursor"], None)
    rows = []
    rules = {}
    idle = []
    for x in data["kx"]["o_curinstrument"]:
        month = str(x["DELIVERYMONTH"])
        if not re.fullmatch("[0-9]{4}", month) or x["PRODUCTGROUPID"] in (
            "sc",
            "sc_tas",
            "nr",
            "lu",
            "bc",
            "ec",
        ):
            continue
        cid = x["PRODUCTGROUPID"].upper() + month
        if number(x["VOLUME"]) == 0:
            idle.append(cid)
            continue
        row = {
            "day": day.isoformat(),
            "contract": cid,
            "volume": x["VOLUME"],
            "open_interest": x["OPENINTEREST"],
            "previous": str(number(x["PRESETTLEMENTPRICE"])),
        }
        for target, source in (
            ("open", "OPEN"),
            ("high", "HIGHEST"),
            ("low", "LOWEST"),
            ("close", "CLOSE"),
            ("settlement", "SETTLEMENT"),
        ):
            row[target] = str(number(x[source + "PRICE"]))
        rows.append(row)
        if cid.startswith("RB"):
            if x["PRODUCTID"] != "rb_f" or not all(
                cid in table for table in (base, trade, account, schedules)
            ):
                raise ValueError("incomplete contract or dated rule")
            rules[cid] = _effective(row, schedules[cid], base[cid], trade[cid], account[cid], day)
    if not rules or set(idle) & {row["contract"] for row in rows}:
        raise ValueError("missing or ambiguous SHFE deliveries")
    return {
        "rows": check_rows(rows, day),
        "rules": rules,
        "zero_volume": sorted(idle),
        "sequence": int(data["kx"]["o_trade_day"]),
        "published": max(published).isoformat() + "+08:00",
    }
