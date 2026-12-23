"""Read the sealed LAB strategy and observations independently of batch trades."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import URL, create_engine

from poc.backtest.lab_stock_backtest import ENGINE, validate_min_volume_lots
from poc.backtest.synthetic_close_accounting import validate_sell_surcharge
from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.stock_events import Rules
from poc.research.lab_strategy import encode, load_lab_strategy
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request
from poc.scheduler.task_state import TaskState


@dataclass(frozen=True)
class StockPlan:
    identity: bytes
    rules: Rules
    snapshots: tuple[FrozenOHLCV, ...]

    @property
    def header(self):
        return json.loads(self.identity)

    @property
    def digest(self):
        return sha256(self.identity).hexdigest()


@contextmanager
def _read_only_task(source, parent):
    # The register and registry constructors bootstrap tables. Only the scratch copy
    # may be opened by them. The SafetyControl authority always stays on the live DB.
    with TemporaryDirectory(dir=parent) as tmp:
        db = Path(tmp) / "frozen.db"
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader,
            closing(sqlite3.connect(db)) as target,
        ):
            reader.backup(target)
        engine = create_engine(URL.create("sqlite", database=str(db)))
        try:
            yield (
                SyntheticTaskJournal(engine),
                SyntheticExperimentRegister(db),
                LocalStrategyRegistry(db),
            )
        finally:
            engine.dispose()


def load_plan(source, store, parent, task_id, *, completed=None):
    with _read_only_task(source, parent) as (journal, register, registry):
        task = journal.load(task_id)
        request = load_task_request(journal, task_id)
        if (
            task.state is not TaskState.SUCCEEDED
            or request is None
            or request.kind != "lab_backtest"
        ):
            raise ValueError("completed stock backtest required")
        strategy = request.payload["strategy"]
        upstream = journal.load(request.payload["parent"])
        strategy_digest = sha256(encode(strategy)).hexdigest()
        if (
            upstream.state is not TaskState.SUCCEEDED
            or upstream.result != strategy_digest
            or task_id
            != "lab-" + sha256(f"lab_backtest:{upstream.task_id}".encode()).hexdigest()[:60]
        ):
            raise ValueError("replay lineage mismatch")
        code = load_lab_strategy(registry, register, strategy, expected_digest=strategy_digest)
        protocol = register.protocol(strategy["protocol_id"])
        (attempt,) = register.attempts(protocol.protocol_id)
        if (
            attempt.attempt_id != "SYNTH-LAB-RUN-" + protocol.parameters_ref[:32].upper()
            or attempt.outcome is None
            or attempt.outcome.kind is not OutcomeKind.COMPLETED
            or attempt.outcome.detail != task.result
        ):
            raise ValueError("replay result is not the registered attempt")
        params = json.loads(register.evidence(protocol.parameters_ref))
        draft = params["draft"]
        refs = params["oos"]
        if (
            params["engine"] != ENGINE
            or params["max_oos_evaluations"] != 1
            or not 3 <= len(refs) <= 24
            or len(set(refs)) != len(refs)
            or set(refs) & set(draft["train"])
            or draft["max_position_units"] != 1
        ):
            raise ValueError("replay protocol mismatch")
        cutoff = datetime.fromisoformat(params["oos_cutoff"])
        last = datetime.fromisoformat(params["train_cutoff"])
        # These are batch manifests sealed at cutoff. The clock admits only the
        # underlying same-close observation, never a backdated batch or a revision.
        snapshots = tuple(store.get(ref, decision_time=cutoff) for ref in refs)
        for snapshot in snapshots:
            bar = snapshot.bar
            if (
                not last < bar.event_time <= cutoff
                or bar.available_at != bar.event_time
                or snapshot.ingested_at != bar.event_time
                or bar.instrument != f"SYN_{draft['symbol']}"
                or str(snapshot.tick_size) != "0.01"
                or snapshot.dataset_version != snapshots[0].dataset_version
            ):
                raise ValueError("replay tick outside authorized PIT scope")
            last = bar.event_time
        if last != cutoff or [item.snapshot_id for item in snapshots] != refs:
            raise ValueError("stock clock plan mismatch")
        identity = encode(
            {
                "scope": "LAB_OFFLINE",
                "engine": "lab-stock-clock-replay-v2",
                "protocol_id": protocol.protocol_id,
                "task_id": task_id,
                "strategy_digest": strategy_digest,
                "parameters_ref": protocol.parameters_ref,
                "backtest_digest": task.result,
                "version": strategy["version"],
                "code_digest": strategy["code_digest"],
                "attempt_id": attempt.attempt_id,
            }
        )
        rules = Rules(
            sha256(identity).hexdigest()[:32],
            draft["symbol"],
            code,
            strategy["spec"].get("feature", "CLOSE_DELTA"),
            draft["strategy_config"]["initial_cash"],
            draft["cost"]["fee_ticks_per_unit_change"],
            draft["cost"].get("sell_surcharge_ticks_per_unit", 0),
            draft.get("min_volume_lots", 1),
        )
        validate_min_volume_lots(rules.volume)
        validate_sell_surcharge(rules.surcharge)
        plan = StockPlan(identity, rules, snapshots)
        if completed is None:
            return plan
        if plan != completed:
            raise ValueError("stock replay version changed")
        expected = json.loads(register.evidence(task.result))
        if (
            expected["engine"] != ENGINE
            or expected["scope"] != "LAB_OFFLINE"
            or any(
                expected[k] != strategy[k]
                for k in ("protocol_id", "parameters_ref", "strategy_id", "version", "code_digest")
            )
        ):
            raise ValueError("replay protocol mismatch")
        return expected["oos"]
