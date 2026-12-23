"""Read-only verification of all charged attempts in a synthetic futures study."""

import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from poc.audit.futures_account import DeliveryTape, digest, events, metrics, same
from poc.backtest.futures_experiment import FuturesTrialLedger, _plan_from, _prepare, _protocol
from poc.data.research_windows import partition_sessions
from poc.research.futures_strategy import intraday_rule
from poc.research.strategy_spec_v2 import COMPILER


class FrozenDelivery:
    def __init__(self, database: Path, protocol_id: str, panel):
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            protocols = FuturesTrialLedger._protocols(connection)
            if protocol_id not in protocols:
                raise ValueError("unknown futures registration")
            mission, manifest = protocols[protocol_id]
            attempts = list(FuturesTrialLedger._rows(connection))
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("orphan trial rows")
        # Use the registration codec only to check the frozen input contract. No
        # scoring, strategy evaluation or accounting function from M07 is used.
        self.plan = _plan_from(manifest)
        same(_protocol(panel, _prepare(panel), self.plan), manifest)
        self.tape = DeliveryTape(panel)
        same(digest(asdict(panel)), manifest["data_digest"])
        self.folds = partition_sessions(
            self.tape.days,
            train=self.plan.train,
            validation=self.plan.validation,
            outer=self.plan.outer,
            holding=self.plan.holding,
            embargo=self.plan.embargo,
        )
        same(
            manifest["window_quotes"],
            [
                {role: digest(self.tape.inputs(days)) for role, days in fold.items()}
                for fold in self.folds
            ],
        )
        family = [
            r
            for r in attempts
            if protocols[r["protocol_id"]][1]["family_id"] == manifest["family_id"]
        ]
        if (
            sum(a["statistical_trials"] for a in family) > self.plan.trial_limit
            or sum(a["compute_runs"] for a in family) > self.plan.compute_limit
        ):
            raise ValueError("family charges exceed protocol")
        self.pid = protocol_id
        self.manifest = manifest
        self.rows = [a for a in family if a["protocol_id"] == protocol_id]
        self.identity = digest([mission, protocol_id, manifest, self.rows])
        self.candidate = "SYNTH-FUTURES-" + protocol_id[:32].upper()
        self.rules = digest([manifest["deliveries"], manifest["rolls"], manifest["calendar"]])

    def outer(self):
        return [r for r in self.rows if r["stage"] == "OUTER"]

    def _verify_row(self, row, fold, stage, n, parent):
        manifest = self.manifest
        role = {"FIT": "train", "VALIDATE": "validation", "SEAL": "outer", "OUTER": "outer"}[stage]
        days = self.folds[fold][role]
        interval = [days[0].isoformat(), days[-1].isoformat()]
        rule = asdict(intraday_rule(manifest["root"], threshold_bps=n, holding=self.plan.holding))
        cash = self.plan.initial_cash
        version = digest([rule, COMPILER, manifest["data_digest"], cash])
        same(
            manifest["candidates"][str(n)],
            {"version": version, "compiler": COMPILER, "strategy": rule},
        )
        same(
            [
                row[k]
                for k in (
                    "stage",
                    "version",
                    "state",
                    "parent",
                    "window",
                    "statistical_trials",
                    "compute_runs",
                )
            ],
            [
                stage,
                version,
                "COMPLETED",
                parent,
                interval if stage == "OUTER" else None,
                int(stage == "FIT"),
                int(stage != "SEAL"),
            ],
        )
        expected = {
            "protocol_id": self.pid,
            "attempt_id": row["attempt_id"],
            "market": "FUTURES",
            "data_digest": manifest["data_digest"],
            "fold": fold,
            "stage": stage,
            "window": interval,
            "version": version,
            "threshold_bps": n,
        }
        if stage != "SEAL":
            actual = list(events(self.tape, days, n, self.plan.holding, cash))
            rows = [point["settlement"] for point in actual]
            expected.update(
                format="LAB_DELIVERY_V2",
                scope="LAB_OFFLINE",
                source="SYNTHETIC",
                market_executability="NOT_EVALUATED",
                initial_cash=cash,
                strategy=rule,
                strategy_digest=digest(rule),
                specs=[asdict(s) for s in self.tape.specs.values()],
                signals=[point["signal"] for point in actual],
                sessions=[point["session"] for point in actual],
                settlements=rows,
                event_digest=digest(rows),
                batch_digest=digest(rows),
                metrics=metrics(rows),
                net_cents=rows[-1]["equity"] - cash,
            )
        same(row["evidence"], expected)
        return -expected.get("net_cents", 0), n, row["attempt_id"]

    def verify(self):
        """Rank from independently observed P&L, including the losing arms."""
        width = len(self.plan.search_bps) + 4
        if len(self.rows) != width * len(self.folds):
            raise ValueError("missing or extra attempts")
        for index in range(len(self.folds)):
            part = self.rows[index * width : (index + 1) * width]
            if any(a["fold"] != index or type(a["evidence"]) is not dict for a in part):
                raise ValueError("misordered folds")

            def stage(block, name, parents, fold=index):
                results = []
                pending = dict(parents)
                for row in block:
                    n = row["evidence"].get("threshold_bps")
                    if type(n) is not int or n not in pending:
                        raise ValueError("wrong stage candidate or incomplete attempt")
                    results.append(self._verify_row(row, fold, name, n, pending.pop(n)))
                if pending:
                    raise ValueError("missing candidate")
                return sorted(results)

            trained = stage(part[:-4], "FIT", dict.fromkeys(self.plan.search_bps))
            validated = stage(part[-4:-2], "VALIDATE", {n: key for _, n, key in trained[:2]})
            _, selected, parent = validated[0]
            _, _, seal = self._verify_row(part[-2], index, "SEAL", selected, parent)
            self._verify_row(part[-1], index, "OUTER", selected, seal)
        return {
            "market": "FUTURES",
            "mode": "INDEPENDENT_NONBLIND",
            "protocol": self.pid,
            "identity": self.identity,
            "rules": self.rules,
            "attempts": len(self.rows),
            "outer": [r["evidence"]["event_digest"] for r in self.outer()],
        }
