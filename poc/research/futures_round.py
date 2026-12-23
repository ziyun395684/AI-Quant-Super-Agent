"""T39 role handlers for frozen synthetic deliveries and their durable evidence."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, time
from fractions import Fraction

from poc.audit.futures_account import digest, encode, same
from poc.audit.futures_frozen import FrozenDelivery
from poc.audit.lab_futures_review import review_deliveries
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.backtest import futures_experiment as experiment
from poc.data.local_daily import SHANGHAI
from poc.replay.lab_futures_replay import replay_deliveries
from poc.research.futures_evidence import saved_replay, saved_review
from poc.research.futures_strategy import compile_pair, intraday_rule
from poc.research.trial_ledger import _identity


def _receipt(detail, reason=None):
    if reason:
        detail = {**detail, "reason": reason}
    detail = json.loads(encode(detail))
    return {"status": "REJECT" if reason else "PASS", "detail": detail, "ref": digest(detail)}


def _roll_risk(rows, net):
    # Closing and reopening the same contract is a reversal, not a roll.
    rolls = []
    for row in rows:
        legs = row["legs"]
        if len(legs) == 2 and legs[0]["contract"] != legs[1]["contract"]:
            cost = sum(leg["fee"] + leg["slippage"] for leg in legs)
            rolls.append({"day": row["day"], "legs": legs, "cost": cost})
    cost = sum(r["cost"] for r in rolls)
    reason = None
    if net <= 0:
        reason = "ROLL_COST_EROSION" if net + cost > 0 else "NO_NET_EDGE"
    return _receipt(
        {
            "net_cents": net,
            "roll_cents": cost,
            "rolls": rolls,
            "margin_peak": max(r["margin"] for r in rows),
            "minimum_available": min(r["available"] for r in rows),
            "status": "REJECT" if reason else "PASS",
        },
        reason,
    )


def _reconcile(root, number, study, write):
    cursor = root / f"futures-cursor-{number}.db"
    history = root / f"futures-history-{number}.db"
    if cursor.exists() != history.exists() or (not write and not cursor.is_file()):
        raise ValueError("missing delivery replay store")
    fresh = not cursor.exists()
    with closing(sqlite3.connect(cursor)) as db, db:
        db.execute("ATTACH DATABASE ? AS history", (str(history),))
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if fresh:
            db.execute(
                "CREATE TABLE control(identity TEXT PRIMARY KEY,consumed INTEGER,last_tick TEXT)"
            )
            db.execute("INSERT INTO control VALUES(?,0,NULL)", (study.identity,))
            db.execute(
                "CREATE TABLE history.delivery_ticks(seq INTEGER PRIMARY KEY,body BLOB NOT NULL)"
            )
        if db.execute("SELECT identity FROM control").fetchall() != [(study.identity,)]:
            raise ValueError("replay owner changed")
        replay = replay_deliveries(db, study, verify_only=not write)
        if not replay.complete:
            raise ValueError("incomplete delivery replay")
        return replay


class DeliveryRound:
    """Rebuild payloads for reads. Only a leased dispatch may create evidence."""

    def __init__(self, spec, scope, number, previous, memory, *, reading=False):
        self.reading = reading
        self.spec = spec
        self.scope = scope
        self.root = scope.root
        self.ledger = self.root / "futures-trials.db"
        self.number = number
        self.previous = previous
        self.memory = memory
        self.host = scope.futures
        self.panel = self.host.panels[number - 1] if self.host.panels else None
        self.binding = digest([scope.identity, spec.digest, number, previous, memory])
        self.details = {}
        self.incident = None

    def _plan(self):
        return experiment.FuturesPlan(
            5,
            5,
            5,
            2,
            0,
            tuple(self.details["hypothesis"]["search_bps"]),
            2 * self.spec.limits.rounds,
            self.spec.limits.max_compute_runs,
            100000,
        )

    def _build(self, write):
        # The two signed sides are compiled before the protocol is frozen.
        plan = self._plan()
        strategies = []
        for threshold in plan.search_bps:
            pair = intraday_rule(self.host.product, threshold_bps=threshold, holding=plan.holding)
            compile_pair(pair, self.host.product)
            strategies.append(asdict(pair))
        manifest = experiment._protocol(self.panel, experiment._prepare(self.panel), plan)
        key = _identity(self.spec.mission_id, manifest)
        if write:
            same(
                experiment.register_futures(self.ledger, self.spec.mission_id, self.panel, plan),
                key,
            )
        if not self.ledger.is_file():
            raise ValueError("missing frozen ledger")
        with closing(sqlite3.connect(self.ledger.as_uri() + "?mode=ro", uri=True)) as db:
            registered = experiment.FuturesTrialLedger._protocols(db)
            if registered.get(key) != (self.spec.mission_id, manifest):
                raise ValueError("wrong frozen plan")
        return _receipt(
            {
                "protocol_id": key,
                "market": "FUTURES",
                "strategies": strategies,
                "data_digest": manifest["data_digest"],
                "rules": digest(manifest["deliveries"]),
            }
        )

    def _study(self):
        return FrozenDelivery(self.ledger, self.details["build"]["protocol_id"], self.panel)

    def _evaluate(self, write):
        key = self.details["build"]["protocol_id"]
        if write:
            experiment.evaluate_futures(self.ledger, key, self.panel)
        study = self._study()
        if len(study.rows) != 6 or any(a["state"] != "COMPLETED" for a in study.rows):
            raise ValueError("incomplete T36 trials")
        (outer,) = study.outer()
        e = outer["evidence"]
        return _receipt(
            {
                "market": "FUTURES",
                "protocol_id": key,
                "version": outer["version"],
                "ledger": study.identity,
                "attempt_id": outer["attempt_id"],
                "attempts": [
                    [a["attempt_id"], a["stage"], a["version"], a["parent"]] for a in study.rows
                ],
                "statistical_trials": sum(a["statistical_trials"] for a in study.rows),
                "compute_runs": sum(a["compute_runs"] for a in study.rows),
                "net_cents": e["net_cents"],
                "signals": e["signals"],
                "settlements": e["settlements"],
                "metrics": e["metrics"],
            }
        )

    def _review(self, study, write):
        path = self.root / "futures-audit.db"
        if not write and not path.is_file():
            raise ValueError("missing delivery audit")
        stamp = datetime.combine(study.tape.days[-1], time(15), SHANGHAI)
        if self.reading:
            record, failed = saved_review(path, study, stamp)
        else:
            ledger = SyntheticReviewLedger(path)
            record, body = review_deliveries(study, now=stamp)
            if write:
                ledger.append(record, report=body)
            if ledger.get(record.review_id) != record or ledger.report(record.review_id) != body:
                raise ValueError("audit evidence changed")
            failed = record.decision != ReviewDecision.INCONCLUSIVE or ledger.has_veto(record)
        return _receipt(
            {
                "review_id": record.review_id,
                "candidate": study.identity,
                "decision": record.decision.value,
                "evidence": record.evidence_digest,
                "source": "LAB_NONBLIND",
                "authority": False,
                "executor": "A06",
            },
            "AUDIT_VETO" if failed else None,
        )

    def _replay(self, write):
        study = self._study()
        if self._review(study, False)["status"] != "PASS":
            raise ValueError("audit blocks replay")
        if self.reading:
            events, cursor = saved_replay(self.root, self.number, study)
        else:
            replay = _reconcile(self.root, self.number, study, write)
            events, cursor = replay.events, replay.cursor.snapshot_id
        return _receipt(
            {
                "candidate": study.identity,
                "source": "LAB_NONBLIND",
                "authority": False,
                "executor": "A08",
                "evidence": digest(events),
                "events": len(events),
                "cursor": cursor,
                "version": self.details["evaluate"]["version"],
                "status": "RECONCILED",
            }
        )

    def interruption(self, node):
        """Account for committed effects even if T23 never received a response."""
        facts = {"node": node, "attempts": [], "statistical_trials": 0, "compute_runs": 0}
        build = self.details.get("build")
        if node == "build" and self.ledger.is_file():
            plan = experiment._protocol(self.panel, experiment._prepare(self.panel), self._plan())
            key = _identity(self.spec.mission_id, plan)
            with closing(sqlite3.connect(self.ledger.as_uri() + "?mode=ro", uri=True)) as db:
                if key in experiment.FuturesTrialLedger._protocols(db):
                    build = self._build(False)["detail"]
        if not build:
            return facts
        study = FrozenDelivery(self.ledger, build["protocol_id"], self.panel)
        facts.update(
            protocol_id=study.pid,
            ledger=study.identity,
            attempts=[[row["attempt_id"], row["stage"], row["state"]] for row in study.rows],
            statistical_trials=sum(row["statistical_trials"] for row in study.rows),
            compute_runs=sum(row["compute_runs"] for row in study.rows),
        )
        if node == "audit" and (self.root / "futures-audit.db").exists():
            try:
                facts["audit"] = self._review(study, False)["detail"]
            except KeyError as exc:
                # A previous round can own the database. Absence is not a receipt.
                facts["missing_review"] = str(exc.args[0])
        if node == "replay" and (self.root / f"futures-cursor-{self.number}.db").exists():
            facts["replay"] = self._replay(False)["detail"]
        return facts

    def payload(self, name, reason, *, write=False):
        if self.reading and write:
            raise ValueError("cannot dispatch from a delivery report")
        if name == "pool":
            if not self.panel:
                return _receipt(
                    {"market": "FUTURES", "contracts": [], "source": "SYNTHETIC"}, "NO_DATA"
                )
            return _receipt(
                {
                    "market": "FUTURES",
                    "source": "SYNTHETIC",
                    "contracts": [asdict(d) for d in self.panel.deliveries],
                    "data_digest": self.host.approved[self.number - 1],
                }
            )
        if name == "scan":
            # Do not observe validation, outer or the next panel to choose the question.
            symbol = self.panel.deliveries[0].spec.contract
            days = [s.day for s in self.panel.calendar[:5]]
            bars = [
                b.daily
                for b in self.panel.bars
                if b.contract == symbol and b.daily.trading_day in days
            ]
            peak = max(
                int(abs(Fraction(b.close - b.open) / Fraction(b.open)) * 10000) for b in bars
            )
            return _receipt(
                {
                    "candidate": symbol,
                    "through": days[-1],
                    "peak_bps": peak,
                    "product": self.host.product,
                    "memory_ref": self.memory["ref"] if self.memory else None,
                }
            )
        if name == "select":
            scan = self.details["scan"]
            return _receipt(
                {
                    "candidate": scan["candidate"],
                    "peak_bps": scan["peak_bps"],
                    "rule": "STRONG_MOVE" if scan["memory_ref"] else "INTRADAY_DIRECTION",
                }
            )
        if name == "hypothesis":
            selection = self.details["select"]
            strong = selection["rule"] == "STRONG_MOVE"
            peak = min(selection["peak_bps"], 10000)
            floor = max(1, peak // (3 if strong else 20))
            return _receipt(
                {
                    "question": "Can larger intraday moves cover delivery turnover costs?"
                    if strong
                    else "Does daily delivery momentum earn a positive return after costs?",
                    "mechanism": selection["rule"],
                    "falsifier": "OUTER_NET_CENTS_LE_ZERO",
                    "benchmark": "FLAT",
                    "search_bps": [floor, floor + max(1, peak // 10)],
                    "memory_ref": self.details["scan"]["memory_ref"],
                }
            )
        if name == "split":
            market = experiment._prepare(self.panel)
            (fold,) = experiment._split(market.dates, self._plan())
            return _receipt(fold)
        if name == "build":
            return self._build(write)
        if name == "evaluate":
            return self._evaluate(write)
        if name == "risk":
            result = self.details["evaluate"]
            return _roll_risk(result["settlements"], result["net_cents"])
        if name == "audit":
            return self._review(self._study(), write)
        if name == "replay":
            return self._replay(write)
        if name == "archive":
            # Failed routes go directly to A09. Independently validate the
            # recorded loss before allowing it to become research experience.
            if not self.reading and reason in ("ROLL_COST_EROSION", "NO_NET_EDGE"):
                self._study().verify()
            last = self.number == self.spec.limits.rounds
            if reason == "ROLL_COST_EROSION" and not last:
                decision = "CHANGE_HYPOTHESIS"
            elif reason or last:
                decision = "STOP"
            else:
                decision = "CONTINUE"
            return _receipt(
                {
                    "mission": self.spec.mission_id,
                    "interruption": self.incident,
                    "market": "FUTURES",
                    "round_no": self.number,
                    "failure": bool(reason),
                    "reason": reason,
                    "decision": decision,
                    "previous_archive": self.previous,
                    "evidence": {
                        k: digest(v)
                        for k, v in self.details.items()
                        if k not in ("archive", "decide")
                    },
                    "promotion_allowed": False,
                    "g6": "NOT_RUN",
                }
            )
        if name == "decide":
            archive = self.details["archive"]
            return _receipt(
                {"archive": digest(archive), "action": archive["decision"], "admitted_count": 0}
            )
        raise ValueError("unknown delivery stage")
