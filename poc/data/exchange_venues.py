"""Daily futures observations from public exchange reports, never order or model input.

The caller owns transport and caching. A row without a published price range is
excluded and reported, never valued from the settlement or another contract.
These are observed expiry codes, not proof of listing dates or eligibility.
"""

import json
import re
import warnings
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal

from poc.data.exchange_history import check_rows

VENUES = ("CFFEX", "CZCE", "DCE", "GFEX", "INE")
_PRICES = ("open", "high", "low", "close", "settlement")
_INE = {"sc", "nr", "lu", "bc", "ec"}
_NUMBER = re.compile(r"(?:[0-9]{1,15}|[0-9]{1,3}(?:,[0-9]{3}){1,4})(?:\.[0-9]{1,12})?")
_OPTION = re.compile(r"[A-Za-z]{1,4}[0-9]{3,4}-?[CP]-?[0-9]+(?:\.[0-9]+)?")
_ZERO = (0, 0)


class UnquotedContracts(UserWarning):
    """Explicitly excluded contracts at the public report's level of detail."""

    def __init__(self, contracts):
        self.contracts = tuple(contracts)
        super().__init__("No published OHLC, excluded: " + ", ".join(self.contracts))


def _price(value: object) -> str:
    s = str(value).strip()
    if not _NUMBER.fullmatch(s):
        raise ValueError("invalid reported price")
    plain = format(Decimal(s.replace(",", "")), "f")
    return plain.rstrip("0").rstrip(".") if "." in plain else plain


def _lots(value: object) -> int:
    text = str(value).strip()
    if not _NUMBER.fullmatch(text) or "." in text:
        raise ValueError("invalid lot count")
    n = int(text.replace(",", ""))
    if n >= 10**12:
        raise ValueError("lot count out of range")
    return n


def _contract(symbol: str, day: date, digits: int) -> str:
    match = re.fullmatch(r"([a-zA-Z]{1,4})([0-9]{1,2})(0[1-9]|1[0-2])", symbol)
    if not match or len(match[2]) != digits:
        raise ValueError("invalid delivery code")
    # Anchor CZCE's one year digit to the report date, including December rollover.
    # Reject dates requiring a speculative leap to a later decade or century.
    year = day.year + (int(match[2]) - day.year) % (10**digits)
    ahead = (year - day.year) * 12 + int(match[3]) - day.month
    if not 0 <= ahead <= (24 if digits == 1 else 60):
        raise ValueError("ambiguous or expired delivery")
    return f"{match[1].upper()}{year % 100:02d}{match[3]}"


class _Report:
    def __init__(self, day: date):
        self.day = day
        self.rows = []
        self.excluded = []
        self.seen = set()
        self.products = {}
        self.current = None
        self.subtotal = self.total = _ZERO
        self.closed = False

    def add(self, cid, prices, lots):
        product = cid[:-4]
        if (
            self.closed
            or cid in self.seen
            or product in self.products
            or self.current not in (None, product)
        ):
            raise ValueError("duplicate or misplaced contract")
        self.current = product
        self.seen.add(cid)
        volume, interest = lots
        self.subtotal = self.subtotal[0] + volume, self.subtotal[1] + interest
        self.total = self.total[0] + volume, self.total[1] + interest
        if prices is None:
            self.excluded.append(cid + ("(volume>0)" if volume else ""))
            return
        self.rows.append(
            dict(
                contract=cid,
                day=self.day.isoformat(),
                volume=volume,
                open_interest=interest,
                **dict(zip(_PRICES, prices, strict=True)),
            )
        )

    def finish_product(self, lots, product=None):
        if (
            not self.current
            or self.current in self.products
            or lots != self.subtotal
            or (product is not None and product != self.current)
        ):
            raise ValueError("inconsistent product subtotal")
        self.products[self.current] = self.subtotal[0]
        self.current = None
        self.subtotal = _ZERO

    def finish(self, lots):
        if self.closed or self.current or not self.products or self.total != lots:
            raise ValueError("inconsistent exchange total")
        self.closed = True

    def checked(self):
        if not self.closed:
            raise ValueError("incomplete daily report")
        if self.excluded:
            warnings.warn(
                UnquotedContracts(self.excluded),
                stacklevel=3,
            )
        return check_rows(self.rows, self.day)


def _czce(raw: bytes, day: date) -> list[dict]:
    lines = raw.decode("utf-8-sig").strip().splitlines()
    if len(lines) < 3 or lines[0].strip() != f"郑州商品交易所期货每日行情表({day.isoformat()})":
        raise ValueError("invalid CZCE report or date")
    header = [x.strip() for x in lines[1].split("|")]
    required = (
        "合约代码",
        "今开盘",
        "最高价",
        "最低价",
        "今收盘",
        "今结算",
        "成交量(手)",
        "持仓量",
    )
    if len(set(header)) != len(header) or not set(required) <= set(header):
        raise ValueError("unrecognized CZCE columns")
    report = _Report(day)
    for line in lines[2:]:
        fields = dict(zip(header, (v.strip() for v in line.split("|")), strict=True))
        code = fields["合约代码"]
        if _OPTION.fullmatch(code):
            continue
        lots = _lots(fields["成交量(手)"]), _lots(fields["持仓量"])
        if code == "小计":
            report.finish_product(lots)
        elif code == "总计":
            report.finish(lots)
        else:
            cid = _contract(code, day, 1)
            prices = [_price(fields[k]) for k in required[1:6]]
            if prices[-1] == "0":
                raise ValueError("missing CZCE settlement")
            # CZCE can publish four literal zeros even when volume is positive.
            # Do not infer a usable price range or execution from the lot count.
            report.add(cid, None if prices[:4] == ["0"] * 4 else prices, lots)
    return report.checked()


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _ine(raw: bytes, day: date) -> list[dict]:
    data = json.loads(raw.decode("utf-8-sig"), parse_float=str, object_pairs_hook=_unique)
    stamp = datetime.strptime(data["update_date"], "%Y%m%d %H:%M:%S")
    if (
        data["report_date"] != day.strftime("%Y%m%d")
        or data["o_code"] != "0000"
        or stamp.date() != day
        or stamp.time() < time(15)
        or tuple(str(data[k]).zfill(2) for k in ("o_year", "o_month", "o_day"))
        != tuple(day.isoformat().split("-"))
    ):
        raise ValueError("stale or unfinished INE report")
    report = _Report(day)
    for item in data["o_curinstrument"]:
        product = item["PRODUCTGROUPID"].strip()
        kind = item["PRODUCTID"].strip()
        month = item["DELIVERYMONTH"].strip()
        if kind == "sc_tas" and item["PRODUCTCLASS"] == "6":
            continue
        if kind.endswith("_o") and item["PRODUCTCLASS"] == "2":
            continue
        lots = _lots(item["VOLUME"]), _lots(item["OPENINTEREST"])
        if kind == "总计" and not month:
            report.finish(lots)
            continue
        if product not in _INE or kind != product + "_f" or item["PRODUCTCLASS"] != "1":
            raise ValueError("not an INE delivery")
        if month == "小计":
            report.finish_product(lots, product.upper())
            continue
        cid = _contract(product + month, day, 2)
        ohl = [item[k + "PRICE"] for k in ("OPEN", "HIGHEST", "LOWEST")]
        close, settlement = _price(item["CLOSEPRICE"]), _price(item["SETTLEMENTPRICE"])
        if "0" in (close, settlement):
            raise ValueError("missing INE close or settlement")
        if lots[0] == 0 and ohl == [""] * 3:
            report.add(cid, None, lots)
        else:
            report.add(cid, [*map(_price, ohl), close, settlement], lots)
    if "o_curproduct" in data:
        expected = {k.lower() + "_f": (k.lower(), v) for k, v in report.products.items()}
        expected["总计"] = ("", report.total[0])
        for entry in data["o_curproduct"]:
            name = entry["PRODUCTID"].strip()
            values = entry["PRODUCTGROUPID"].strip(), _lots(entry["VOLUME"])
            if values != expected.pop(name, None):
                raise ValueError("conflicting INE product summary")
        if expected:
            raise ValueError("incomplete INE product summary")
    return report.checked()


def fetch_day(venue: str, day: date, read: Callable[[str], bytes]) -> list[dict]:
    """Read a dated HTTPS report through the caller's fixed-origin reader."""
    if type(day) is not date or type(venue) is not str or venue not in VENUES:
        raise ValueError("invalid exchange or day")
    stamp = day.strftime("%Y%m%d")
    if venue == "CZCE":
        url = f"https://www.czce.com.cn/cn/DFSStaticFiles/Future/{day.year}/{stamp}/FutureDataDaily.txt"
        parse = _czce
    elif venue == "INE":
        url = f"https://www.ine.cn/data/tradedata/future/dailydata/kx{stamp}.dat"
        parse = _ine
    else:
        raise ValueError(f"{venue}: no verified public HTTPS GET daily schema")
    raw = read(url)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 8 * 1024 * 1024:
        raise ValueError("missing or oversized daily report")
    try:
        return parse(raw, day)
    except (KeyError, TypeError, AttributeError) as err:
        raise ValueError("incomplete daily report") from err
