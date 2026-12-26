"""Owner-only T40 entry. No data, URL, prompt or credential arguments."""

import json
import re
import sys
from pathlib import Path
from time import perf_counter_ns, process_time_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.research import t18_protocol as p
from poc.research import t40_history as data
from poc.research import t40_mission as study
from scripts import t18_stock as base
from scripts.stock_research_host import COMMON, StockHost, main
from scripts.t40_isolation_research import approved

EVIDENCE = base.ROOT / "artifacts/v33/T40/run-261226-0840"
WORKER = EVIDENCE.parent / "worker-261226-0840"
FILES = (
    *COMMON,
    "scripts/t40_futures.py",
    "poc/research/t40_mission.py",
    "poc/research/t40_history.py",
    "poc/research/t35_mission.py",
    "poc/research/stock_graph.py",
    "poc/research/mission_spec.py",
    "poc/scheduler/graph_journal.py",
    "poc/scheduler/mission_graph.py",
    "poc/data/exchange_history.py",
    "poc/data/exchange_delivery.py",
    "poc/data/shfe_daily.py",
    "poc/data/futures_panel.py",
    "poc/data/tdx_futures_daily.py",
    "poc/data/tdx_futures_coverage.py",
    "poc/backtest/exchange_ledger.py",
    "poc/backtest/lab_futures_backtest.py",
    "scripts/t40_isolation.py",
    "scripts/t40_isolation_worker.py",
    "scripts/t40_isolation_common.py",
    "scripts/t40_isolation_research.py",
    "scripts/t40_isolation.ps1",
    "poc/security/futures_worker.py",
    "artifacts/v33/T40/run-261226-0840/isolation.json",
    data.RECEIPT,
)


def isolation(folder, name):
    p.require(re.fullmatch(r"live[0-9]{2}", name), "isolation run")
    root = folder / name
    path = root / "observed.json"
    log = root / "events.jsonl"
    for f in (path, log):
        p.require(f.absolute() == f.resolve() and f.stat().st_nlink == 1, "worker path")
    observed = path.read_bytes()
    events = log.read_bytes()
    obs = json.loads(observed)
    approved(obs["public"])
    p.require(
        obs["markers_absent"] is True and obs["G6"] == obs["qualification"] == "NOT_RUN",
        "isolation",
    )
    for case, status in (("normal", "COMPLETED"), ("cross", "FAILED"), ("interrupted", "RESERVED")):
        row = obs["audit"][case]
        p.require(
            row["ledger"] == status
            and row["claims"] == row["exposures"] == 1
            and row["repeat_denials"] == 3,
            "worker",
        )
    records = [json.loads(line) for line in events.decode("utf-8-sig").splitlines()]

    def facts(key):
        return [r["result"] for r in records if r["op"] == key]

    ids = facts("started")
    p.require(
        records[-1]["op"] == "done"
        and len(set(ids)) == 5
        and ids == facts("removed")
        and facts("case") == ["research", "normal", "cross", "interrupted", "review"]
        and facts("exit") == ["0 false 0"] * 3 + ["74 false 0", "0 false 0"]
        and facts("loglines") == [0] * 5
        and len(facts("isolation")) == 5,
        "runtime",
    )
    return {"name": name, "events": p.digest(events), "observed": p.digest(observed)}


class FuturesHost(StockHost):
    task = "T40"
    service_id = "t40-futures"
    mission_id = study.ID
    market_name = "futures"
    cap = study.CAP
    calls = 12
    gateway_type = study.FuturesGateway
    fields = ("anonymous candidate IDs", "training bins", "prior feedback category")
    evidence = EVIDENCE
    files = FILES
    data_root = Path("D:/tongdaxin/vipdoc/ds/lday")
    verify_input = study.verify_input

    def history(self, x):
        seal = json.loads((self.evidence / "isolation.json").read_bytes())
        proof = isolation(WORKER, seal["name"])
        p.require(seal == proof, "worker evidence")
        return {
            "mission": study.mission().to_dict(),
            "snapshot": data.SNAPSHOT,
            "t37": data.T37,
            "isolation": proof,
            "windows": data.windows(x),
            "execution": {
                "cash_fen": data.CASH,
                "initial_units": 0,
                "max_lots": 1,
                "shift": "next-close",
                "roll": "near-to-far-decision-three",
                "slippage_ticks": 1,
                "benchmark": "same selection, FOLLOW zero bps and cash",
                "fee": "exchange-only",
                "gap": 2,
                "trial_cap": 1,
                "blind": False,
            },
        }

    def _history(self):
        self.tape = data.freeze(base.ROOT, self.data_root)
        return self.history(self.tape)

    def _experiment(self):
        start, cpu = perf_counter_ns(), process_time_ns()
        result = study.start(self.gateway)
        self.gateway.check()
        self.save("result", result)
        self.gateway.check()
        self.save(
            "timing", {"wall_ns": perf_counter_ns() - start, "cpu_ns": process_time_ns() - cpu}
        )
        self.gateway.check()
        return {"complete": result["complete"], "state": result["cards"][-1]["state"]}


if __name__ == "__main__":
    main(FuturesHost)
