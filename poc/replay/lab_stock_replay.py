"""Host-only, nonblind next-close stock replay with independent cash accounting."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.lab_stock_backtest import ENGINE, validate_min_volume_lots
from poc.backtest.local_daily_close import close_ticks
from poc.backtest.local_daily_constraints import classify_day
from poc.backtest.synthetic_close_accounting import validate_sell_surcharge
from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.lab_strategy import encode, load_lab_strategy, target_units
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request
from poc.scheduler.task_state import TaskState


def replay_stock_fixture(
    journal: SyntheticTaskJournal, store: FrozenOHLCVStore, replay_database: Path, task_id: str
) -> dict:
    """Recompute OOS from immutable inputs, publishing only a fully reconciled report.

    The caller is a trusted local host. No account, broker, or formal G7-A grant.
    """
    db = Path(journal.engine.url.database)
    if db.resolve() == replay_database.resolve():
        raise ValueError("separate replay database required")
    register = SyntheticExperimentRegister(db)
    task = journal.load(task_id)
    request = load_task_request(journal, task_id)
    if task.state is not TaskState.SUCCEEDED or request is None or request.kind != "lab_backtest":
        raise ValueError("completed stock backtest required")
    strategy = request.payload["strategy"]
    parent = journal.load(request.payload["parent"])
    strategy_digest = sha256(encode(strategy)).hexdigest()
    if (
        parent.state is not TaskState.SUCCEEDED
        or parent.result != strategy_digest
        or task_id != "lab-" + sha256(f"lab_backtest:{parent.task_id}".encode()).hexdigest()[:60]
    ):
        raise ValueError("replay lineage mismatch")
    code = load_lab_strategy(
        LocalStrategyRegistry(db), register, strategy, expected_digest=strategy_digest
    )
    protocol = register.protocol(strategy["protocol_id"])
    (attempt,) = register.attempts(protocol.protocol_id)
    if (
        attempt.outcome is None
        or attempt.outcome.kind is not OutcomeKind.COMPLETED
        or attempt.outcome.detail != task.result
    ):
        raise ValueError("replay result is not the registered attempt")
    params = json.loads(register.evidence(protocol.parameters_ref))
    expected = json.loads(register.evidence(task.result))
    draft = params["draft"]
    refs = params["oos"]
    if (
        params["engine"] != ENGINE
        or expected["engine"] != ENGINE
        or expected["scope"] != "LAB_OFFLINE"
        or not 3 <= len(refs) <= 24
        or len(set(refs)) != len(refs)
        or set(refs) & set(draft["train"])
        or not set(refs) <= set(protocol.snapshot_ids)
        or any(
            expected[k] != strategy[k]
            for k in ("protocol_id", "parameters_ref", "strategy_id", "version", "code_digest")
        )
    ):
        raise ValueError("replay protocol mismatch")
    initial = draft["strategy_config"]["initial_cash"]
    fee_rate = draft["cost"]["fee_ticks_per_unit_change"]
    surcharge = draft["cost"].get("sell_surcharge_ticks_per_unit", 0)
    volume = draft.get("min_volume_lots", 1)
    validate_min_volume_lots(volume)
    validate_sell_surcharge(surcharge)
    cutoff = datetime.fromisoformat(params["oos_cutoff"])
    cursor = datetime.fromisoformat(params["train_cutoff"])
    cash = peak = initial
    units = target = fees = 0
    maximum = Fraction(0)
    previous = None
    bought = None
    rows = []
    version = None
    for ref in refs:
        # Resolve the frozen manifest, then enforce availability at this tick rather than the final cutoff.
        snapshot = store.get(ref, decision_time=cutoff)
        bar = snapshot.bar
        if (
            not cursor < bar.event_time <= cutoff
            or bar.available_at != bar.event_time
            or snapshot.ingested_at != bar.event_time
            or bar.instrument != f"SYN_{draft['symbol']}"
            or str(snapshot.tick_size) != "0.01"
            or (version is not None and snapshot.dataset_version != version)
        ):
            raise ValueError("replay tick outside authorized PIT scope")
        version = snapshot.dataset_version
        cursor = bar.event_time
        # The original batch was frozen at window end. Only the explicitly same-close
        # synthetic observation above is eligible for virtual delivery, not its later
        # batch manifest as a decision-time snapshot.
        # ponytail: historical publication revisions require a separate tick-time plan.
        price = close_ticks(bar.close)
        flag = classify_day(
            draft["symbol"],
            close_ticks(previous.close) if previous else None,
            price,
            bar.volume_lots,
        )
        order = target - units
        day = cursor.astimezone(SHANGHAI).date()
        fill = order
        if (
            bar.volume_lots < volume
            or (order > 0 and not flag.buyable)
            or (order < 0 and (not flag.sellable or bought == day))
        ):
            fill = 0
        fee = abs(fill) * fee_rate + max(-fill, 0) * surcharge
        cash -= fill * price + fee
        if cash < 0:
            raise ValueError("replay cash insufficient")
        if fill > 0:
            bought = day
        units += fill
        equity = cash + units * price
        peak = max(peak, equity)
        drawdown = Fraction(peak - equity, peak)
        maximum = max(maximum, drawdown)
        fees += fee
        target = (
            0
            if previous is None
            else target_units(
                code,
                (previous, bar),
                decision_time=cursor,
                units=units,
                drawdown_pct=-(-100 * drawdown.numerator // drawdown.denominator),
                feature=strategy["spec"].get("feature", "CLOSE_DELTA"),
            )
        )
        rows.append(
            dict(
                time=cursor.isoformat(),
                ref=ref,
                price=price,
                units=units,
                fill_units=fill,
                order_units=order,
                next_target=target,
                tradability=flag.value,
                fee=fee,
                cash=cash,
                equity=equity,
                **({"volume_lots": bar.volume_lots} if volume > 1 else {}),
            )
        )
        previous = bar
    window = {
        "sessions": len(rows),
        "initial_cash": initial,
        "rows": rows,
        "fees": fees,
        "net_return": str(Fraction(rows[-1]["equity"] - initial, initial)),
        "max_drawdown": str(maximum),
    }
    if cursor != cutoff or window != expected["oos"]:
        raise ValueError("stock replay accounting mismatch")
    payload = encode(
        {
            "scope": "LAB_OFFLINE",
            "engine": "lab-stock-clock-replay-v1",
            "protocol_id": protocol.protocol_id,
            "task_id": task_id,
            "strategy_digest": strategy_digest,
            "parameters_ref": protocol.parameters_ref,
            "backtest_digest": task.result,
            "window": window,
            "status": "RECONCILED",
            "g7a": "NOT_RUN",
            "admission": "INELIGIBLE",
        }
    )
    digest = sha256(payload).hexdigest()
    # ponytail: commit completed bounded replay atomically; resume restarts pure computation, not incremental account effects.
    with closing(sqlite3.connect(replay_database)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS lab_stock_replays (task_id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)"
        )
        conn.execute(
            "INSERT INTO lab_stock_replays VALUES (?, ?, ?) ON CONFLICT(task_id) DO NOTHING",
            (task_id, digest, payload),
        )
        if conn.execute(
            "SELECT digest,payload FROM lab_stock_replays WHERE task_id=?", (task_id,)
        ).fetchone() != (digest, payload):
            raise ValueError("replay persisted evidence mismatch")
    return {"digest": digest, "replay": json.loads(payload)}
