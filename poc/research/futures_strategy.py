"""A04 restricted paired StrategySpec.v2 conditions, evaluated on one delivery at a time."""

import re
from dataclasses import dataclass

from poc.research import strategy_spec_v2 as dsl


@dataclass(frozen=True, slots=True)
class FuturesRule:
    root: str
    long: str
    short: str


def intraday_rule(root: str, *, threshold_bps: int, holding: int) -> FuturesRule:
    """Bounded T21 family. Signal on the close/open spread, execution next close."""
    if type(threshold_bps) is not int or not 0 <= threshold_bps <= 10000:
        raise ValueError("invalid threshold")
    opening, close = ["field", "open"], ["field", "close"]
    ratio = ["div_safe", ["sub", close, opening], opening]

    def condition(sign):
        return [
            "gt" if sign > 0 else "lt",
            ratio,
            ["div_safe", ["int", sign * threshold_bps], ["int", 10000]],
        ]

    def spec(sign):
        return dsl.canonical_json(
            {
                "schema": dsl.SCHEMA,
                "market": "FUTURES",
                "period": "1d",
                "entry": condition(sign),
                "exit": condition(-sign),
                "sizing": {"kind": "target_weight_bps", "value": 10000},
                "execution_ref": "delivery-next-close-v1",
                "risk_ref": "one-lot-margin-v1",
                "max_holding_sessions": holding,
            }
        )

    return FuturesRule(root, spec(1), spec(-1))


def compile_pair(rule: FuturesRule, root: str):
    if type(rule) is not FuturesRule or rule.root != root or not re.fullmatch(r"SYN_[A-Z]+", root):
        raise ValueError("wrong delivery context")
    pair = []
    for text in (rule.long, rule.short):
        if type(text) is not str:
            raise ValueError("immutable strategy JSON required")
        compiled = dsl.compile_strategy_spec(text)
        spec = compiled.spec
        if (
            spec["market"] != "FUTURES"
            or spec["execution_ref"] != "delivery-next-close-v1"
            or spec["risk_ref"] != "one-lot-margin-v1"
            or spec["sizing"]["value"] != 10000
            or "max_holding_sessions" not in spec
        ):
            raise ValueError("unapproved futures strategy context")
        pair.append(compiled)
    return tuple(pair)


def decide(pair, bars, side: int, held: int) -> int:
    """Weight is relative to a host cap of one lot. Never carry warmup across contracts."""
    if len(bars) < max(item.requires_bars for item in pair):
        if side:
            raise ValueError("missing delivery history with an open position")
        return 0
    long, short = (dsl.evaluate_strategy(item, bars, held_sessions=held) for item in pair)
    if not long.available or not short.available or (long.entry_hit and short.entry_hit):
        raise ValueError("unavailable or conflicting futures conditions")
    entry = int(long.entry_hit) - int(short.entry_hit)
    if not side:
        return entry
    exit_hit = long.exit_hit if side > 0 else short.exit_hit
    if exit_hit:
        return entry if entry == -side else 0
    return side
