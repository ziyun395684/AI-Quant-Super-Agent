"""Single-stock paired comparison: precommitted chronology and finite model vocabulary."""

import re
from fractions import Fraction
from itertools import pairwise

from poc.backtest.outer_study import OuterStudy, _plan
from poc.research.benchmark_design import BenchmarkPlan, _noise
from poc.research.t18_protocol import MODEL, canon, require

SPACE = (0, 50, 100, 150)
IDS = ("C01", "C02", "C03", "C04")
SEED = 2707
PILOT = 51
LENGTH = 201
PROMPT = (
    "你是量化研究角色 A04。四个匿名规则只按价格向上变动的触发门槛从低到高排列，"
    "持有期限、执行成本和后续验证条件相同。frequency 为各门槛在训练期的触发频率，"
    "direction 为触发后两期延续的方向档，dispersion 为对应收益离散程度档。"
    "按你认为最值得进一步验证的顺序对全部四个候选排序，综合考虑证据稀少、风险与成本。"
    "前两个将参加本机独立验证。只返回严格JSON对象，唯一字段 order 是四个互不重复的候选编号字符串数组。"
    "不输出解释或其他字段。决定放弃时仅返回含 stop 值 NO_OP 和 reason 中文原因的对象。"
)


def study(bars):
    require(len(bars) >= PILOT + LENGTH, "coverage")
    usable = bars[: PILOT + LENGTH]
    require(
        all(
            b.event_time == b.available_at
            and b.instrument == usable[0].instrument
            and re.fullmatch("(?:SYN_)?[0-9]{6}", b.instrument)
            and b.close * 100 == int(b.close * 100)
            and 0 < int(b.close * 100) < 9990
            for b in usable
        )
        and all(a.event_time.date() < b.event_time.date() for a, b in pairwise(usable)),
        "calendar",
    )
    closes = tuple(int(b.close * 100) for b in usable)
    days = tuple(b.event_time for b in usable[PILOT:])
    spec = OuterStudy(
        "T28-PAIRED",
        usable[0].instrument.removeprefix("SYN_"),
        days,
        days,
        days,
        closes[PILOT:],
        SPACE,
        20,
        10,
        12,
        2,
        1,
        10,
        8,
        20,
    )
    windows, manifest = _plan(spec)
    require(len(windows) == 4 and manifest is not None, "outer")
    trains = {("pilot", 0, "C"): closes[:20]}
    for lane in ("main", "no_information", "permutation"):
        values = _noise(len(days), SEED) if lane == "no_information" else spec.prices
        market = dict(zip(days, values, strict=True))
        for i, w in enumerate(windows):
            for arm in ("C", "D"):
                trains[lane, i, arm] = tuple(market[d] for d in w["train"])
    return BenchmarkPlan(spec, SEED), trains


def _row(train, idx):
    # Use only outcomes fully realised before the end of the training slice.
    hits = [
        Fraction(train[j + 3] - train[j + 1], train[j + 1])
        for j in range(1, len(train) - 3)
        if train[j] > train[j - 1]
        and (train[j] - train[j - 1]) * 10000 >= SPACE[idx] * train[j - 1]
    ]
    mean = sum(hits, Fraction()) / max(1, len(hits))
    spread = sum(((x - mean) ** 2 for x in hits), Fraction()) / max(1, len(hits))
    return {
        "id": IDS[idx],
        "frequency": "LOW" if len(hits) < 4 else "MID" if len(hits) < 9 else "HIGH",
        "direction": "UP"
        if mean > Fraction(2, 1000)
        else "DOWN"
        if mean < -Fraction(2, 1000)
        else "FLAT",
        "dispersion": "LOW"
        if spread < Fraction(1, 100) ** 2
        else "HIGH"
        if spread >= Fraction(3, 100) ** 2
        else "MID",
    }


def envelope(train):
    require(
        type(train) is tuple
        and len(train) == 20
        and all(type(v) is int and 0 < v < 10000 for v in train),
        "train",
    )
    summary = {"candidates": [_row(train, i) for i in range(len(SPACE))]}
    raw = canon(
        {
            "model": MODEL,
            "max_tokens": 256,
            "temperature": 0,
            "stream": False,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": canon(summary).decode()},
            ],
        }
    )
    require(len(raw) <= 2048, "size")
    return raw


def ranking(answer):
    require(type(answer) is dict and set(answer) == {"order"}, "rank")
    order = answer["order"]
    require(
        type(order) is list
        and len(order) == 4
        and all(type(k) is str and k in IDS for k in order)
        and len(set(order)) == len(IDS),
        "permutation",
    )
    return [SPACE[IDS.index(k)] for k in order]
