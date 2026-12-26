"""Bind a reviewed delivery pair to SHFE close-of-day reports and local TDX bars."""

import html
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from poc.data.exchange_history import FIELDS, Archive, digest, encode, match_tdx, number
from poc.data.futures_panel import TradingDay, session_dates
from poc.data.shfe_daily import SHFE, shfe_day
from poc.data.tdx_futures_coverage import _inventory, _read
from poc.data.tdx_futures_daily import _decode_tdx_futures_day

PAIR = ("RB2701", "RB2705")
EFFECTIVE = date(2026, 1, 1)
RB_SPEC = SHFE + "/regulation/exchangerules/productrules/202512/t20251231_829962.html"
HOURS = SHFE + "/services/calenderandholidays/tradinghours/"
# One prior settlement for the opening reference, then one predeclared non-holiday month.
DAYS = (date(2026, 10, 30),) + tuple(
    date(2026, 11, i) for i in range(1, 31) if date(2026, 11, i).weekday() < 5
)
RESEARCH_DAYS = tuple(
    day for day in (date(2026, 10, 9) + timedelta(days=i) for i in range(55)) if day.weekday() < 5
)


@dataclass(frozen=True, slots=True)
class DeliveryDay:
    day: date
    contract: str
    close: int
    settlement: int
    previous: int
    volume: int
    interest: int
    multiplier: int
    tick: int
    intraday: Decimal
    margin: Decimal
    fee: Decimal
    upper: Decimal
    lower: Decimal


def rule_book(read, *, research=False):
    def page(url):
        return re.sub(r"\s+", "", html.unescape(re.sub(r"<[^<>]*>", "", read(url).decode("utf-8"))))

    rule = page(RB_SPEC)
    hours = page(HOURS)
    if (
        not all(
            s in rule
            for s in (
                "螺纹钢期货合约的交易单位为10吨/手",
                "螺纹钢期货合约的最小变动价位为1元/吨",
                "本细则自2026年1月1日起实施",
                "交易代码为RB",
                "30手的整倍数",
            )
        )
        or "上个工作日的21:00开始" not in hours
        or not re.search("期货：螺纹钢、热轧卷板.{1,320}21:00-23:00", hours)
    ):
        raise ValueError("SHFE rules or session definition changed")
    scope = "SHFE-RB-non-delivery-Nov2026"
    if research:
        notice = page(SHFE + "/publicnotice/notice/202609/t20260921_833503.html")
        if not re.search("2026年10月8日.{1,96}当晚恢复夜盘交易", notice):
            raise ValueError("missing post-holiday resumption")
        scope = "SHFE-RB-20261012-20261202-pre-delivery"
    return {
        "effective": EFFECTIVE.isoformat(),
        "multiplier": 10,
        "tick": 1,
        "night": "21:00-23:00",
        "scope": scope,
        "max_lots": 1,
    }


def join_calendar(reports):
    if len(reports) < 2:
        raise ValueError("missing session history")
    stamps = [datetime.fromisoformat(r["published"]) for r in reports]
    if any(t.utcoffset() != timedelta(hours=8) or not 15 <= t.hour < 21 for t in stamps):
        raise ValueError("publication outside pre-night interval")
    calendar = []
    for i, t in enumerate(stamps[1:], 1):
        prior = stamps[i - 1].date()
        if (
            (t.date() - prior).days != (3 if prior.weekday() == 4 else 1)
            or t.weekday() >= 5
            or reports[i]["sequence"] != reports[i - 1]["sequence"] + 1
        ):
            raise ValueError("gap in reviewed non-holiday trading schedule")
        calendar.append(TradingDay(t.date(), prior))
    session_dates(tuple(calendar))
    return tuple(calendar)


def _local(root: Path):
    inventory = _inventory(root)
    selected = {}
    for cid in PAIR:
        name = "30#" + cid + ".day"
        if name not in inventory or inventory[name][3] > 16 * 1024 * 1024:
            raise ValueError("missing or oversized local delivery")
        path = root / name
        raw = _read(path, inventory[name])
        selected[cid] = _decode_tdx_futures_day(path, raw, "30", cid, "上期所")
    if _inventory(root) != inventory:
        raise ValueError("local source changed")
    return selected


def freeze_rb(archive: Archive, root: Path, *, refresh_rules=False, research=False):
    days = RESEARCH_DAYS if research else DAYS
    rules = Archive(archive.root / "rules", online=archive.online)

    def reviewed(read):
        return rule_book(read, research=research)

    key = rules.update("SHFE", days[0] if research else EFFECTIVE, reviewed, refresh=refresh_rules)
    spec = rules.replay(key, reviewed)
    series = _local(root)
    source = {cid: s.sha256 for cid, s in series.items()}
    local = {cid: {bar.trading_day: bar for bar in s.bars} for cid, s in series.items()}
    snapshots = {}
    reports = []
    for day in days:

        def build(read, current=day):
            return shfe_day(current, read)

        ref = archive.update("SHFE", day, build)
        snapshots[day.isoformat()] = ref
        reports.append(archive.replay(ref, build))
    calendar = join_calendar(reports)
    tape = []
    chain = {}
    order = set()
    prior = {}
    proof = []
    for day, report in zip(days, reports, strict=True):
        by_id = {r["contract"]: r for r in report["rows"]}
        for cid in PAIR:
            if cid not in by_id or day not in local[cid] or cid not in report["rules"]:
                raise ValueError(f"missing SHFE/TDX intersection {day} {cid}")
            row, terms = by_id[cid], report["rules"][cid]
            layout = match_tdx(row, local[cid][day])
            if layout != "INDISTINGUISHABLE":
                order.add(layout)
            if any(number(row[f]) % spec["tick"] for f in (*FIELDS, "previous")):
                raise ValueError("off tick price")
            launch, expiry = terms["listed"], terms["expiry"]
            if (
                chain.setdefault(cid, (launch, expiry)) != (launch, expiry)
                or (date.fromisoformat(expiry) - day).days <= 31
            ):
                raise ValueError("expiry or delivery-month restrictions")
            if terms["long"] != terms["short"] or terms["intraday_long"] != terms["intraday_short"]:
                raise ValueError("asymmetric margin needs separate review")
            if cid in prior:
                last, margin = prior[cid]
                if last != number(row["previous"]) or margin != number(terms["intraday_long"]):
                    raise ValueError("previous settlement or margin transition mismatch")
                top = last * (1 + number(terms["upper"])) // spec["tick"] * spec["tick"]
                bottom = (last * (1 - number(terms["lower"])) / spec["tick"]).to_integral_value(
                    rounding=ROUND_CEILING
                ) * spec["tick"]
                if not (
                    number(row["high"]) < top - spec["tick"]
                    and number(row["low"]) > bottom + spec["tick"]
                ):
                    raise ValueError("daily limit touch cannot prove execution")
                tape.append(
                    DeliveryDay(
                        day,
                        cid,
                        int(number(row["close"])),
                        int(number(row["settlement"])),
                        int(last),
                        row["volume"],
                        row["open_interest"],
                        spec["multiplier"],
                        spec["tick"],
                        *[
                            number(terms[f])
                            for f in ("intraday_long", "long", "fee", "upper", "lower")
                        ],
                    )
                )
            prior[cid] = number(row["settlement"]), number(terms["long"])
            proof.append(
                {
                    "day": day.isoformat(),
                    "contract": cid,
                    "layout": layout,
                    "published": report["published"],
                    "terms": terms,
                    "quote_digest": digest(encode(row)),
                }
            )
    if len(order) != 1:
        raise ValueError("inconsistent TDX integer layout")
    manifest = {
        "venue": "SHFE",
        "scope": spec["scope"],
        "contract_chain": chain,
        "local_sha256": source,
        "rule_snapshot": key,
        "day_snapshots": snapshots,
        "layout": next(iter(order)),
        "verified": proof,
        "calendar": [{"day": t.day.isoformat(), "night": t.night.isoformat()} for t in calendar],
        "tape_sha256": digest(
            encode([{k: str(v) for k, v in asdict(bar).items()} for bar in tape])
        ),
    }
    return tuple(tape), manifest
