"""Host-only historical replay of the frozen futures OOS attempt."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest import lab_futures_backtest, lab_futures_evaluation, lab_stock_evaluation
from poc.backtest.lab_futures_backtest import ContractSpec, Quote, run_event_accounting
from poc.backtest.lab_futures_evaluation import VERSION, _encode, _instant, _metrics, _tape
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_replay_clock import ReplayConflict, ReplayCursor
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister


def replay_futures_fixture(database: Path, replay_database: Path, protocol_id: str) -> dict:
    """Replay only the originally selected OOS strategy; no new research trial or G7-A."""
    if (
        not protocol_id.startswith("SYNTH-FUTURES-")
        or database.resolve() == replay_database.resolve()
    ):
        raise ValueError("futures protocol and separate replay database required")
    register = SyntheticExperimentRegister(database)
    protocol = register.protocol(protocol_id)
    manifest = json.loads(register.evidence(protocol.parameters_ref))
    policy = manifest["policy"]
    code = sha256(
        b"\0".join(
            Path(m.__file__).read_bytes()
            for m in (lab_futures_evaluation, lab_futures_backtest, lab_stock_evaluation)
        )
    ).hexdigest()
    if (
        policy["version"] != VERSION
        or manifest["code"] != protocol.strategy_ref
        or code != protocol.strategy_ref
        or sha256(_encode(policy)).hexdigest() != protocol.evaluation_ref
    ):
        raise ValueError("frozen futures code or policy mismatch")
    attempts = {a.attempt_id: a for a in register.attempts(protocol_id)}

    def attempt_id(label):
        return "SYNTH-FE-" + sha256(_encode([protocol_id, label])).hexdigest()[:32].upper()

    if set(attempts) - {attempt_id(label) for label in policy["plan"]} or any(
        a.outcome is None for a in attempts.values()
    ):
        raise ValueError("unexpected or unfinished futures attempt")

    def completed(label):
        attempt = attempts[attempt_id(label)]
        if attempt.outcome.kind is not OutcomeKind.COMPLETED:
            raise ValueError("completed futures attempt required")
        detail = json.loads(register.evidence(attempt.outcome.detail))
        if (detail["protocol_id"], detail["parameters_ref"], detail["label"]) != (
            protocol_id,
            protocol.parameters_ref,
            label,
        ):
            raise ValueError("futures attempt lineage mismatch")
        return detail, attempt.outcome.detail

    ranked = []
    for threshold in (1, 2):
        label = f"TRAIN-{threshold}"
        if attempts[attempt_id(label)].outcome.kind is OutcomeKind.COMPLETED:
            train, _ = completed(label)
            if train["threshold_ticks"] != threshold:
                raise ValueError("training threshold mismatch")
            ranked.append((Fraction(train["metrics"]["net_return"]), -threshold))
    if not ranked:
        raise ValueError("no selected futures strategy")
    selected = -max(ranked)[1]
    expected, result_digest = completed("OOS")
    if expected["threshold_ticks"] != selected:
        raise ValueError("OOS threshold mismatch")
    calendar = tuple(map(date.fromisoformat, manifest["oos"]))
    if not 6 <= len(calendar) <= 24 or set(manifest["oos"]) & set(manifest["train"]):
        raise ValueError("invalid futures replay window")
    spec = ContractSpec(**manifest["spec"])
    book = {
        date.fromisoformat(q["day"]): Quote(**{**q, "day": date.fromisoformat(q["day"])})
        for q in manifest["quotes"]
    }
    refs = expected["snapshot_ids"]
    if not set(refs) <= set(protocol.snapshot_ids) or len(set(refs)) != len(calendar):
        raise ValueError("replay snapshot scope mismatch")
    snapshots = SyntheticSnapshotStore(database)
    quotes = []
    for day, ref in zip(calendar, refs, strict=True):
        instant = _instant(day)
        snapshot = snapshots.get(ref)
        points = snapshot.read(decision_time=instant)
        quote = book[day]
        if (
            snapshot.as_of != instant
            or any(p.row.key.event_time != instant for p in points)
            or {p.row.key.symbol: p.close_ticks for p in points}
            != {"SYNTH-FC": quote.close, "SYNTH-FS": quote.settlement}
        ):
            raise ValueError("futures replay snapshot mismatch")
        quotes.append(quote)
    tape = _tape(quotes, spec, selected)
    rows = run_event_accounting(
        (spec,), tape, calendar=calendar, initial_cash=manifest["initial_cash"]
    )
    ledger = {
        "format": "LAB_FUTURES_ACCOUNTING_V1",
        "scope": "LAB_OFFLINE",
        "source": "SYNTHETIC",
        "market_executability": "NOT_EVALUATED",
        "initial_cash": manifest["initial_cash"],
        "calendar": calendar,
        "specs": [asdict(spec)],
        "sessions": [asdict(s) for s in tape],
        "settlements": [asdict(r) for r in rows],
    }
    metrics, _ = _metrics(json.loads(_encode(ledger)))
    if _encode(ledger) != _encode(expected["ledger"]) or metrics != expected["metrics"]:
        raise ValueError("futures replay accounting mismatch")
    body = _encode(
        {
            "scope": "LAB_OFFLINE",
            "engine": "lab-futures-replay-v1",
            "protocol_id": protocol_id,
            "parameters_ref": protocol.parameters_ref,
            "code_digest": code,
            "backtest_digest": result_digest,
            "threshold_ticks": selected,
            "snapshot_ids": refs,
            "ledger": ledger,
            "metrics": metrics,
            "status": "RECONCILED",
            "g7a": "NOT_RUN",
            "admission": "INELIGIBLE",
        }
    )
    digest = sha256(body).hexdigest()
    # ponytail: bounded recomputation on restart; no incremental account service or live order route.
    with closing(sqlite3.connect(replay_database)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS lab_futures_replays (protocol_id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)"
        )
        conn.execute(
            "INSERT INTO lab_futures_replays VALUES (?, ?, ?) ON CONFLICT(protocol_id) DO NOTHING",
            (protocol_id, digest, body),
        )
        if conn.execute(
            "SELECT digest,payload FROM lab_futures_replays WHERE protocol_id=?", (protocol_id,)
        ).fetchone() != (digest, body):
            raise ValueError("futures persisted replay evidence mismatch")
    return {"digest": digest, "replay": json.loads(body)}


@dataclass(frozen=True, slots=True)
class DeliveryReplay:
    events: tuple[dict, ...]
    cursor: ReplayCursor
    complete: bool


def delivery_decision(strategy):
    """Interpret frozen DSL locally. No backtest signal, target or fill is an input."""
    from poc.research.futures_strategy import FuturesRule, compile_pair
    from poc.research.strategy_spec_v2 import evaluate_strategy

    rule = FuturesRule(**strategy)
    pair = compile_pair(rule, rule.root)

    def at_close(index, bar, side, age):
        if bar["contract"][:-4] != rule.root:
            raise ReplayConflict("wrong delivery root")
        visible = [{"session": index, "open": bar["open"], "close": bar["close"]}]
        long, short = (evaluate_strategy(s, visible, held_sessions=age) for s in pair)
        if not long.available or not short.available or (long.entry_hit and short.entry_hit):
            raise ReplayConflict("unavailable or ambiguous frozen strategy")
        if side > 0 and not long.exit_hit:
            return 1
        if side < 0 and not short.exit_hit:
            return -1
        if long.entry_hit and side != 1:
            return 1
        if short.entry_hit and side != -1:
            return -1
        return 0

    return at_close


def _ticks(study):
    from datetime import datetime, time

    from poc.audit.futures_account import events, same
    from poc.data.local_daily import SHANGHAI

    for index, (outer, fold) in enumerate(zip(study.outer(), study.folds, strict=True)):
        receipt = outer["evidence"]
        days = fold["outer"]
        stream = events(
            study.tape,
            days,
            receipt["threshold_bps"],
            study.plan.holding,
            study.plan.initial_cash,
            decision=delivery_decision(receipt["strategy"]),
        )
        for offset, (day, event) in enumerate(zip(days, stream, strict=True)):
            # Compare only after executing the tick against the independent account.
            for item in ("signal", "session", "settlement"):
                same(event[item], receipt[item + "s"][offset])
            yield {
                "fold": index,
                "at": datetime.combine(day, time(15), SHANGHAI).isoformat(),
                "version": outer["version"],
                **event,
            }


def replay_deliveries(conn, study, *, limit=None, verify_only=False):
    """Validate the entire committed prefix before atomically adding the next ticks."""
    from datetime import datetime
    from itertools import islice

    from poc.audit.futures_account import digest, encode

    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ReplayConflict("positive tick count required")
    total = sum(len(fold["outer"]) for fold in study.folds)
    saved = conn.execute("SELECT seq,body FROM history.delivery_ticks ORDER BY seq").fetchall()
    boundary = conn.execute("SELECT consumed,last_tick FROM control").fetchone()
    if len(saved) != boundary[0] or len(saved) > total:
        raise ReplayConflict("missing or extra replay ticks")
    target = len(saved) if verify_only else min(total, len(saved) + (limit or total))
    cursor = ReplayCursor(0, None, None)
    output = []
    if not saved and boundary[1] is not None:
        raise ReplayConflict("invalid empty replay")
    for seq, tick in enumerate(islice(_ticks(study), target), 1):
        stamp = datetime.fromisoformat(tick["at"])
        if cursor.virtual_time and stamp <= cursor.virtual_time:
            raise ReplayConflict("delivery clock moved backward")
        fingerprint = digest([study.identity, cursor.snapshot_id, tick])
        cursor = ReplayCursor(seq, stamp, fingerprint)
        output.append(tick)
        entry = (seq, encode(tick))
        if seq <= len(saved):
            if tuple(saved[seq - 1]) != entry or (seq == len(saved) and fingerprint != boundary[1]):
                raise ReplayConflict("altered delivery checkpoint")
        elif conn.execute("INSERT INTO history.delivery_ticks VALUES(?,?)", entry).rowcount != 1:
            raise ReplayConflict("tick not committed")
    if cursor.sequence != target:
        raise ReplayConflict("unfinished frozen plan")
    if target > len(saved) and (
        conn.execute(
            "UPDATE control SET consumed=?,last_tick=?", (target, cursor.snapshot_id)
        ).rowcount
        != 1
    ):
        raise ReplayConflict("cursor not recorded")
    return DeliveryReplay(tuple(output), cursor, target == total)
