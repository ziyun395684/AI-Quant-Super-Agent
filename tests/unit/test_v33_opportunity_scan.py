"""T19 controlled daily screening, prior-only aggregation and frozen verification."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research import lab_stock_scan as scanner

_DAYS = tuple(datetime(2026, 1, 5, 7, tzinfo=UTC) + timedelta(days=i) for i in range(14))
_POOL = ("000001", "000002", "000003", "000004", "000005")
_HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"


def _export(root, symbol, prices, *, volumes=None, sessions=None):
    sessions = sessions or _DAYS[: len(prices)]
    volumes = volumes or [50] * len(prices)
    rows = [
        f"{date.date()},{symbol},{p},{p},{p + 1},{p - 1},{lots}\n"
        for date, p, lots in zip(sessions, prices, volumes, strict=True)
    ]
    path = root / f"{symbol}.csv"
    path.write_text(_HEADER + "".join(rows), encoding="utf-8")
    return path


def _scan(root, symbols, *, sessions=_DAYS[:5], top_k=3, **kwargs):
    return scanner.scan_lab_stocks(
        root,
        symbols,
        sessions=sessions,
        as_of=sessions[-1],
        store=FrozenOHLCVStore(root / "snapshots.sqlite"),
        stratified=True,
        top_k=top_k,
        max_sessions=24,
        **kwargs,
    )


def _verify(screening, *, sessions=_DAYS[:5], top_k=3):
    return scanner.verify_screening(
        screening,
        sessions=sessions,
        as_of=sessions[-1],
        top_k=top_k,
    )


def _pool(root):
    _export(root, _POOL[0], [100, 110, 120, 130, 140], volumes=[5, 4, 3, 2, 1])
    for symbol, last in zip(_POOL[1:], [130, 125, 95, 100], strict=True):
        _export(root, symbol, [100, 100, 100, 100, last])


def test_v33_t19_scan_before_truncation_and_coverage(tmp_path):
    _pool(tmp_path)
    legacy = scanner.scan_lab_stocks(
        tmp_path,
        _POOL,
        sessions=_DAYS[:5],
        as_of=_DAYS[4],
        store=FrozenOHLCVStore(tmp_path / "snapshots.sqlite"),
        max_sessions=5,
    )
    assert tuple(c.symbol for c in legacy.candidates) == _POOL[:3]
    result = _scan(tmp_path, tuple(reversed(_POOL)))
    screening = result.screening
    assert screening == _scan(tmp_path, _POOL).screening
    assert screening["pool"] == list(_POOL)
    assert screening["selected"] == [c.symbol for c in result.candidates]
    assert _POOL[3] in screening["selected"]
    assert _POOL[1] not in screening["selected"]
    assert len({screening["symbols"][s]["stratum"] for s in screening["selected"]}) == 3
    assert screening["symbols"][_POOL[1]]["reason"] == "STRATUM_LIMIT"
    assert screening["symbols"][_POOL[3]]["reason"] == "SELECTED"
    cov = screening["coverage"]
    assert (cov["pool_count"], cov["eligible_count"], cov["selected_count"]) == (5, 5, 3)
    assert sum(r["eligible_count"] for r in cov["strata"].values()) == 5
    assert sum(r["selected_count"] for r in cov["strata"].values()) == 3
    assert _verify(json.loads(json.dumps(screening))) == result
    assert _scan(tmp_path, _POOL[:3]).candidates == legacy.candidates


def test_v33_t19_features_reference_daily_facts_and_unknowns(tmp_path):
    _pool(tmp_path)
    result = _scan(tmp_path, _POOL)
    screening = result.screening
    first = screening["symbols"][_POOL[0]]
    assert screening["as_of"] == _DAYS[4].isoformat()
    assert first["snapshot_refs"] == list(result.candidates[0].snapshot_refs)
    assert first["features"] == {
        "trend": "UP",
        "volatility": "HIGH",
        "liquidity": "3",
        "relative_strength": "11/40",
        "divergence": "PRICE_UP_VOLUME_DOWN",
        "market_state": "ADVANCE_UP",
    }
    assert set(first["features"]) <= set(screening["definitions"])
    assert Fraction(first["mean_absolute_move"]) == Fraction(1, 10)
    alone = _scan(tmp_path, (_POOL[4],)).screening["symbols"][_POOL[4]]
    assert alone["features"]["relative_strength"] == "UNKNOWN"
    assert alone["features"]["market_state"] == "UNKNOWN"
    assert alone["features"]["divergence"] == "NO_SIGNAL"
    assert alone["reasons"]["relative_strength"] == "NO_PEERS"
    assert alone["reasons"]["divergence"] == "NO_OPPOSITE_MOVES"


@pytest.mark.parametrize(
    "n, periods, reason",
    [
        (3, 0, "INSUFFICIENT_HISTORY"),
        (4, 0, "INSUFFICIENT_HISTORY"),
        (5, 1, None),
        (6, 1, "UNCLOSED_PERIOD"),
        (10, 2, None),
        (12, 2, "UNCLOSED_PERIOD"),
    ],
)
def test_v33_t19_closed_five_session_periods(tmp_path, n, periods, reason):
    path = _export(tmp_path, _POOL[0], list(range(100, 114)), volumes=list(range(1, 15)))
    sessions = _DAYS[:n]
    result = _scan(tmp_path, (_POOL[0],), sessions=sessions)
    row = result.screening["symbols"][_POOL[0]]
    assert len(row["periods"]) == periods and row["period_reason"] == reason
    for i, bar in enumerate(row["periods"]):
        start = 5 * i
        assert bar["start"] == _DAYS[start].isoformat()
        assert bar["end"] == bar["visible_at"] == _DAYS[start + 4].isoformat()
        assert [int(bar[k]) for k in ("open", "high", "low", "close", "volume_lots")] == [
            100 + start,
            105 + start,
            99 + start,
            104 + start,
            15 + 5 * start,
        ]
        assert bar["snapshot_refs"] == row["snapshot_refs"][start : start + 5]
    # A bad later row must never make a complete earlier observation disappear.
    path.write_text(
        "\n".join(path.read_text(encoding="utf-8").splitlines()[: n + 1])
        + f"\n{_DAYS[n].date()},000001,bad,bad,bad,bad,999\n",
        encoding="utf-8",
    )
    assert _scan(tmp_path, (_POOL[0],), sessions=sessions) == result
    assert _verify(result.screening, sessions=sessions) == result


def test_v33_t19_gaps_do_not_bridge_and_rejections_keep_denominator(tmp_path):
    _export(tmp_path, _POOL[0], [12, 13, 15, 16, 17], sessions=(_DAYS[0], _DAYS[1], *_DAYS[3:6]))
    _export(tmp_path, _POOL[1], [10] * 5, volumes=[5, 4, 0, 2, 1])
    result = _scan(tmp_path, _POOL[:3])
    assert not result.candidates
    assert dict(result.excluded) == {
        "000001": "MISSING_SESSION",
        "000002": "ZERO_VOLUME",
        "000003": "MISSING_FILE",
    }
    assert result.screening["coverage"]["pool_count"] == 3
    assert result.screening["coverage"]["eligible_count"] == 0
    for symbol, reason in result.excluded:
        row = result.screening["symbols"][symbol]
        assert row["reason"] == reason and not row["periods"]
    assert _verify(result.screening) == result


def test_v33_t19_screening_replays_backup_quality(tmp_path):
    backup = tmp_path / "backup"
    backup.mkdir()
    _export(backup, _POOL[0], [10] * 5)
    _export(backup, _POOL[1], [10] * 5)
    _export(tmp_path, _POOL[1], [11] * 5)
    result = _scan(tmp_path, _POOL[:2], backup_root=backup)
    assert result.excluded == ((_POOL[1], "SOURCE_CONFLICT"),)
    assert result.candidates[0].quality["source"] == "BACKUP"
    assert _verify(result.screening) == result


@pytest.mark.parametrize(
    "field",
    [
        "feature",
        "coverage",
        "selection",
        "period",
        "raw",
        "cutoff",
        "reorder",
        "extra",
        "ineligible",
        "selected_count_type",
        "unknown_reason",
    ],
)
def test_v33_t19_recompute_screening_including_unselected_inputs(tmp_path, field):
    _pool(tmp_path)
    source = _scan(tmp_path, (*_POOL, "000006")).screening
    altered = deepcopy(source)
    row = altered["symbols"][_POOL[1]]
    assert row["reason"] == "STRATUM_LIMIT"
    if field == "feature":
        row["features"]["trend"] = "DOWN"
    elif field == "coverage":
        altered["coverage"]["eligible_count"] -= 1
    elif field == "selection":
        altered["selected"][0] = _POOL[1]
    elif field == "period":
        row["periods"][0]["volume_lots"] += 1
    elif field == "cutoff":
        altered["as_of"] = _DAYS[5].isoformat()
    elif field == "raw":
        altered["inputs"][_POOL[1]]["PRIMARY"][0] = altered["inputs"][_POOL[0]]["PRIMARY"][0]
    elif field == "reorder":
        altered["inputs"][_POOL[1]]["PRIMARY"].reverse()
    elif field == "extra":
        row["future_fact"] = "OOS"
    elif field == "ineligible":
        altered["symbols"]["000006"]["reason"] = "SELECTED"
    elif field == "selected_count_type":
        altered["coverage"]["selected_count"] = 3.0
    else:
        altered["symbols"]["000006"]["reason"] = "APPROVED"
        altered["inputs"]["000006"]["PRIMARY"] = "APPROVED"
    with pytest.raises(ValueError):
        _verify(altered)
    with pytest.raises(ValueError):
        _verify(source, top_k=2)
    with pytest.raises(ValueError):
        _verify(source, sessions=_DAYS[1:6])


def test_v33_t19_allowlist_and_ceiling_are_distinct(tmp_path):
    allowlist = tuple(f"{i:06}" for i in range(16))
    for i, symbol in enumerate(allowlist):
        _export(tmp_path, symbol, [100] * 4 + [100 + i])
    result = _scan(tmp_path, allowlist, top_k=1)
    assert len(result.candidates) == 1
    assert result.screening["coverage"]["eligible_count"] == 16
    assert _verify(result.screening, top_k=1) == result
    with pytest.raises(ValueError):
        _scan(tmp_path, allowlist + ("999999",), top_k=1)


def test_v33_t19_revision_observed_after_first_period(tmp_path):
    symbol = _POOL[0]
    path = _export(tmp_path, symbol, [10] * 6)
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[0] += ",dataset_version,known_at"
    for index, day in enumerate(_DAYS[:6], start=1):
        lines[index] += f",1,{day.isoformat()}"
    path.write_text("\n".join(lines), encoding="utf-8")
    prior = _scan(tmp_path, (symbol,))
    update = f"{_DAYS[0].date()},{symbol},10,10,25,7,99,2,{_DAYS[5].isoformat()}"
    path.write_text("\n".join([*lines, update]), encoding="utf-8")
    assert prior == _scan(tmp_path, (symbol,))
    revised = _scan(tmp_path, (symbol,), sessions=_DAYS[:6])
    (period,) = revised.screening["symbols"][symbol]["periods"]
    assert period["high"] == "25" and period["low"] == "7"
    assert period["visible_at"] == _DAYS[5].isoformat()
    assert period["end"] == _DAYS[4].isoformat()
    assert _verify(revised.screening, sessions=_DAYS[:6]) == revised
    altered = deepcopy(prior.screening)
    altered["inputs"][symbol]["PRIMARY"][0] = revised.screening["inputs"][symbol]["PRIMARY"][0]
    with pytest.raises(ValueError):
        _verify(altered)


def test_v33_t19_live_scan_requires_snapshot_writer(tmp_path):
    _pool(tmp_path)
    with pytest.raises(ValueError):
        scanner.scan_lab_stocks(
            tmp_path,
            _POOL,
            sessions=_DAYS[:5],
            as_of=_DAYS[4],
            store=None,
            max_sessions=5,
            stratified=True,
        )


def test_v33_t19_all_symbols_share_the_same_source_scope(tmp_path):
    backup = tmp_path / "backup"
    backup.mkdir()
    _pool(backup)
    _pool(tmp_path)
    result = _scan(tmp_path, _POOL, backup_root=backup)
    assert _verify(result.screening) == result
    # A backup root is configured once per request. Dropping the peer check for
    # one unselected symbol is impossible even if its summary is recomputed.
    altered = deepcopy(result.screening)
    del altered["inputs"][_POOL[1]]["BACKUP"]
    altered["symbols"][_POOL[1]]["quality"]["cross_checked"] = False
    with pytest.raises(ValueError):
        _verify(altered)
