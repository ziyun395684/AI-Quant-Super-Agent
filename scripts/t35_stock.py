"""Single-use non-blind stock mission. No URL, user input, symbol or credential arguments."""

import sys
from pathlib import Path
from time import perf_counter_ns, process_time_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.research import t35_history as data
from poc.research.t35_mission import CAP, ID, EnhancedExperiment, EnhancedGateway, mission
from scripts import t18_stock as base
from scripts.stock_research_host import COMMON, StockHost, main

EVIDENCE = base.ROOT / "artifacts/v33/T35/run-261225-2331"
FILES = (
    *COMMON,
    "scripts/t35_stock.py",
    "poc/research/t35_mission.py",
    "poc/research/t35_history.py",
    "poc/research/t35_audit.py",
    "poc/research/stock_graph.py",
    "poc/research/hypothesis_contract.py",
    "poc/scheduler/graph_journal.py",
    "poc/scheduler/mission_graph.py",
    "poc/research/mission_spec.py",
)


class EnhancedHost(StockHost):
    task = "T35"
    service_id = "t35-stock"
    mission_id = ID
    cap = CAP
    calls = 12
    gateway_type = EnhancedGateway
    market_data = data
    fields = ("anonymous candidate IDs", "training bins", "prior feedback category")
    evidence = EVIDENCE
    files = FILES

    def _history(self):
        return data.freeze(self.data_root)[0]

    def _experiment(self):
        start, cpu = perf_counter_ns(), process_time_ns()
        runner = base.MissionService(
            (),
            self.authorizer,
            self.credential,
            "AUTONOMOUS_V2",
            stock_experiment=EnhancedExperiment(self.gateway),
        )
        result = runner.start(mission(self.manifest["history"]["pool_size"]))
        self.gateway.check()
        self.save("result", result)
        self.gateway.check()
        self.save(
            "timing", {"wall_ns": perf_counter_ns() - start, "cpu_ns": process_time_ns() - cpu}
        )
        self.gateway.check()
        return {"complete": result["complete"], "state": result["cards"][-1]["state"]}


if __name__ == "__main__":
    main(EnhancedHost)
