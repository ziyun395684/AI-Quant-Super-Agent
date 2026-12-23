"""Synthetic futures DEV host. No external data, execution adapter or admission."""

import json
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

from poc.backtest import lab_futures_backtest as accounting
from poc.backtest.lab_futures_evaluation import _metrics
from poc.backtest.local_rollover import next_roll_session
from poc.data.futures_panel import (
    ContractBar,
    Delivery,
    FuturesPanel,
    daily_features,
    session_dates,
    trading_day,
)
from poc.data.local_daily import SHANGHAI
from poc.data.research_windows import partition_sessions
from poc.research.futures_strategy import FuturesRule, compile_pair, decide, intraday_rule
from poc.research.trial_ledger import TrialLedger


def _encode(value) -> str:
    return json.dumps(value, default=str, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(value) -> str:
    return sha256(_encode(value).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class _Market:
    dates: tuple[date, ...]
    specs: tuple[accounting.ContractSpec, ...]
    active: dict
    books: dict
    features: dict
    rolls: dict
    root: str
    data_digest: str


def _prepare(panel: FuturesPanel) -> _Market:
    if (
        type(panel) is not FuturesPanel
        or panel.market != "FUTURES"
        or panel.source != "SYNTHETIC"
        or any(type(block) is not tuple for block in (panel.bars, panel.deliveries, panel.rolls))
        or len(panel.deliveries) != len(panel.rolls) + 1
    ):
        raise ValueError("frozen synthetic futures deliveries required")
    days = session_dates(panel.calendar)
    if len(days) < 3:
        raise ValueError("insufficient history for a round trip")
    contracts = {}
    root = None
    previous = ""
    for delivery in panel.deliveries:
        if type(delivery) is not Delivery or type(delivery.spec) is not accounting.ContractSpec:
            raise ValueError("explicit delivery specifications required")
        cid = delivery.spec.contract
        root = root or cid[:-4]
        if (
            type(delivery.listed) is not date
            or type(delivery.expiry) is not date
            or delivery.listed > delivery.expiry
            or not 2000 <= delivery.expiry.year <= 2099
            or cid != root + delivery.expiry.strftime("%y%m")
            or cid <= previous
        ):
            raise ValueError("unordered, mismatched or non-deliverable contract")
        contracts[cid] = delivery
        previous = cid

    books = {day: {} for day in days}
    features = {cid: {} for cid in contracts}
    for bar in panel.bars:
        if (
            type(bar) is not ContractBar
            or type(bar.contract) is not str
            or bar.contract not in contracts
            or type(bar.can_buy) is not bool
            or type(bar.can_sell) is not bool
        ):
            raise ValueError("unknown or invalid delivery bar")
        cid = bar.contract
        delivery = contracts[cid]
        values = daily_features(bar.daily, delivery.spec.tick_cents)
        day = bar.daily.trading_day
        if (
            day not in books
            or cid in books[day]
            or not delivery.listed <= day <= delivery.expiry
            or (
                bar.night_at is not None
                and (
                    trading_day(panel.calendar, bar.night_at) != day
                    or 9 <= bar.night_at.astimezone(SHANGHAI).hour <= 15
                )
            )
        ):
            raise ValueError("duplicate or off-calendar delivery quote")
        books[day][cid] = accounting.Quote(
            cid, day, values["close"], values["settle"], bar.daily.volume, bar.can_buy, bar.can_sell
        )
        features[cid][day] = values

    # A common later quote cannot silently postpone a frozen next-session roll.
    sequence = tuple(contracts)
    rolls = {}
    for i, decision in enumerate(panel.rolls):
        if (
            type(decision) is not date
            or decision not in days[:-1]
            or (i and decision <= panel.rolls[i - 1])
        ):
            raise ValueError("invalid roll decision")
        old, new = sequence[i : i + 2]
        execution = next_roll_session(features[old].keys(), features[new].keys(), decision)
        if execution != days[days.index(decision) + 1]:
            raise ValueError("missing roll leg at next close")
        rolls[decision] = new
    active = {}
    cid = sequence[0]
    for day in days:
        if cid not in books[day]:
            raise ValueError("missing active delivery price")
        active[day] = cid
        cid = rolls.get(day, cid)
    return _Market(
        days,
        tuple(d.spec for d in panel.deliveries),
        active,
        books,
        features,
        rolls,
        root,
        _digest(asdict(panel)),
    )


def _run(market: _Market, days: tuple[date, ...], rule: FuturesRule, initial_cash: int) -> dict:
    pair = compile_pair(rule, market.root)
    sessions, signals = [], []
    side = held = 0
    history = {}
    for i, day in enumerate(days):
        cid = market.active[day]
        for name in market.books[day]:
            history.setdefault(name, []).append(market.features[name][day] | {"session": i})
        # Close out at the final close via the penultimate decision. No cross-window carry.
        roll_to = market.rolls.get(day) if i + 1 < len(days) else None
        if i >= len(days) - 2:
            target = 0
            signal = "FLATTEN" if side else "END"
        else:
            target = decide(pair, history[cid], side, held)
            signal = (
                "HOLD"
                if target == side
                else "LONG"
                if target > 0
                else "SHORT"
                if target < 0
                else "EXIT"
            )
        signals.append(
            {
                "day": day,
                "contract": cid,
                "signal": signal,
                "held": held,
                "roll_to": roll_to,
                "target_lots": target,
            }
        )
        position = (roll_to or cid, target) if target else None
        sessions.append(accounting.Session(day, tuple(market.books[day].values()), position))
        held = (held + 1 if target == side else 1) if target else 0
        side = target

    args = {"calendar": days, "initial_cash": initial_cash, "detailed": True}
    event = accounting.run_event_accounting(market.specs, tuple(sessions), **args)
    batch = accounting.run_batch_accounting(market.specs, tuple(sessions), **args)
    if event != batch or len(event) != len(days) or event[-1].position is not None:
        raise ValueError("futures accounting engines disagree or incomplete window")
    rows = [asdict(r) for r in event]
    metrics, _ = _metrics({"settlements": rows})
    evidence = {
        "format": "LAB_DELIVERY_V2",
        "market": "FUTURES",
        "scope": "LAB_OFFLINE",
        "source": "SYNTHETIC",
        "market_executability": "NOT_EVALUATED",
        "initial_cash": initial_cash,
        "data_digest": market.data_digest,
        "strategy": asdict(rule),
        "strategy_digest": _digest(asdict(rule)),
        "signals": signals,
        "specs": [asdict(s) for s in market.specs],
        "sessions": [asdict(s) for s in sessions],
        "settlements": rows,
        "event_digest": _digest(rows),
        "batch_digest": _digest([asdict(r) for r in batch]),
        "metrics": metrics,
        "net_cents": event[-1].equity - initial_cash,
    }
    return json.loads(_encode(evidence))


def run_futures_window(panel: FuturesPanel, rule: FuturesRule, *, initial_cash: int) -> dict:
    """Mechanism check only. Registered research must go through evaluate_futures."""
    market = _prepare(panel)
    return _run(market, market.dates, rule, initial_cash)


@dataclass(frozen=True, slots=True)
class FuturesPlan:
    train: int
    validation: int
    outer: int
    holding: int
    embargo: int
    search_bps: tuple[int, ...]
    trial_limit: int
    compute_limit: int
    initial_cash: int


def _split(days, plan):
    folds = partition_sessions(
        days,
        train=plan.train,
        validation=plan.validation,
        outer=plan.outer,
        holding=plan.holding,
        embargo=plan.embargo,
    )
    if not folds:
        raise ValueError("insufficient futures development calendar")
    return folds


def _protocol(panel, market, plan):
    if (
        type(plan) is not FuturesPlan
        or type(plan.search_bps) is not tuple
        or not 2 <= len(plan.search_bps) <= 32
        or any(type(n) is not int for n in plan.search_bps)
        or len(set(plan.search_bps)) != len(plan.search_bps)
        or any(
            type(n) is not int or n <= 0
            for n in (plan.initial_cash, plan.trial_limit, plan.compute_limit)
        )
    ):
        raise ValueError("invalid frozen futures search")
    folds = _split(market.dates, plan)
    candidates = {}
    for threshold in plan.search_bps:
        rule = intraday_rule(market.root, threshold_bps=threshold, holding=plan.holding)
        pair = compile_pair(rule, market.root)
        candidates[str(threshold)] = {
            "strategy": asdict(rule),
            "compiler": pair[0].compiler,
            "version": _digest(
                [asdict(rule), pair[0].compiler, market.data_digest, plan.initial_cash]
            ),
        }
    calendar = [asdict(d) for d in panel.calendar]
    manifest = {
        "schema": "LAB_FUTURES_OUTER_1",
        "market": "FUTURES",
        "source": "SYNTHETIC",
        "frequency": "1d",
        "purpose": "OUTER",
        "session_basis": "FUTURES/UTC+08:00/DECLARED_NIGHT_V1",
        "engine": "LAB_DELIVERY_V2",
        "family_id": _digest(["FUTURES", "intraday", market.root]),
        "root": market.root,
        "data_digest": market.data_digest,
        "calendar_digest": _digest(calendar),
        "calendar": calendar,
        "deliveries": [asdict(d) for d in panel.deliveries],
        "rolls": panel.rolls,
        "ranges": {"development": [market.dates[0], market.dates[-1]]},
        "folds": [{role: [block[0], block[-1]] for role, block in fold.items()} for fold in folds],
        "candidates": candidates,
        "plan": asdict(plan),
        "search_bps": plan.search_bps,
        "trial_limit": plan.trial_limit,
        "compute_limit": plan.compute_limit,
        "primary": "net_cents_desc_then_threshold_asc",
        "benchmark": "FLAT",
        "risk": "one lot; initial at close and settlement; maintenance before order",
        "stop": "abort on invalid input, failed execution, accounting mismatch or budget",
        "selection": "train top two, validation top one, seal, outer once",
    }
    return json.loads(_encode(manifest))


def _plan_from(manifest):
    try:
        values = manifest["plan"]
        return FuturesPlan(**(values | {"search_bps": tuple(values["search_bps"])}))
    except (TypeError, KeyError) as exc:
        raise ValueError("malformed futures plan") from exc


class FuturesTrialLedger(TrialLedger):
    """Dedicated T21 namespace. Refuse stock protocols even on a shared DB path."""

    _market = "futures"

    @staticmethod
    def _validate_manifest(manifest):
        if (
            not isinstance(manifest, dict)
            or manifest.get("market") != "FUTURES"
            or manifest.get("schema") != "LAB_FUTURES_OUTER_1"
            or manifest.get("source") != "SYNTHETIC"
            or manifest.get("purpose") != "OUTER"
            or not manifest.get("folds")
            or not manifest.get("plan")
            or not manifest.get("calendar")
            or not manifest.get("candidates")
            or not manifest.get("deliveries")
            or not manifest.get("data_digest")
        ):
            raise ValueError("frozen futures protocol required")

    def freeze(self, *, mission, manifest, check_only=False, panel=None):
        # Only the host can derive a registration from the typed panel. Never trust
        # supplied budgets, family identifiers, fold bounds or candidate versions in isolation.
        self._validate_manifest(manifest)
        market = _prepare(panel)
        if _encode(manifest) != _encode(_protocol(panel, market, _plan_from(manifest))):
            raise ValueError("unbound futures registration")
        return super().freeze(mission=mission, manifest=manifest, check_only=check_only)

    def begin(self, protocol_id, *, stage, version, **kwargs):
        candidates = self.export(protocol_id)["manifest"]["candidates"]
        if stage not in ("FIT", "VALIDATE", "SEAL", "OUTER") or not any(
            candidate["version"] == version for candidate in candidates.values()
        ):
            raise ValueError("unregistered futures stage or version")
        return super().begin(protocol_id, stage=stage, version=version, **kwargs)


def register_futures(database: Path, mission: str, panel: FuturesPanel, plan: FuturesPlan) -> str:
    market = _prepare(panel)
    manifest = _protocol(panel, market, plan)
    return FuturesTrialLedger(database).freeze(mission=mission, manifest=manifest, panel=panel)


def evaluate_futures(database: Path, protocol_id: str, panel: FuturesPanel) -> dict:
    """Reserve each attempt before computation. Failed outer exposures remain consumed."""
    ledger = FuturesTrialLedger(database)
    report = ledger.export(protocol_id)
    manifest = report["manifest"]
    market = _prepare(panel)
    plan = _plan_from(manifest)
    if manifest != _protocol(panel, market, plan) or report["attempts"]:
        raise ValueError("protocol mismatch or already attempted")

    def execute(index, stage, threshold, window_days, parent=None):
        candidate = manifest["candidates"][str(threshold)]
        version = candidate["version"]
        window = manifest["folds"][index]["outer"]
        attempt = ledger.begin(
            protocol_id,
            fold=index,
            stage=stage,
            version=version,
            parent=parent,
            window=tuple(window) if stage == "OUTER" else None,
        )
        try:
            if stage == "SEAL":
                evidence = {"market": "FUTURES", "version": version, "window": window}
            else:
                rule = FuturesRule(**candidate["strategy"])
                evidence = _run(market, window_days, rule, plan.initial_cash)
                evidence.update(version=version, threshold_bps=threshold)
        except Exception as exc:
            ledger.finish(
                attempt,
                state="FAILED",
                evidence={
                    "market": "FUTURES",
                    "version": version,
                    "error": type(exc).__name__,
                    "reason": str(exc),
                },
            )
            raise
        ledger.finish(attempt, evidence=evidence)
        return -evidence.get("net_cents", 0), threshold, attempt

    for index, fold in enumerate(_split(market.dates, plan)):
        training = sorted(execute(index, "FIT", n, fold["train"]) for n in plan.search_bps)
        validated = [
            execute(index, "VALIDATE", n, fold["validation"], fit) for _, n, fit in training[:2]
        ]
        _, selected, parent = min(validated)
        _, _, seal = execute(index, "SEAL", selected, (), parent)
        execute(index, "OUTER", selected, fold["outer"], seal)
    return ledger.export(protocol_id)
