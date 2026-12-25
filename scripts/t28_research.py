"""T28 owner-only paired stock study, no custom data, messages, API credentials or URLs."""

import sys
from pathlib import Path
from time import perf_counter_ns, process_time_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.backtest.outer_window import score_paired_accounts
from poc.data.local_data_sources import _read_standard_en_csv
from poc.model_gateway.t28_gateway import CALLS, PairedGateway
from poc.research import t18_protocol as p
from poc.research import t28_protocol as b
from scripts.stock_research_host import COMMON, StockHost, main
from scripts.t18_stock import DATA, ROOT

DATASET = DATA / "raw_300534.csv"
PIN = "cbe889980ce4e294a48a7eef0a612f93d9075b08e38a892012b760fa3054d3c6"
CAP = 25
ID = "t28-paired-261225-2315"
EVIDENCE = ROOT / "artifacts/v33/T28/run-261225-2315"
FILES = (
    *COMMON,
    "scripts/t28_research.py",
    "poc/research/t28_protocol.py",
    "poc/model_gateway/t28_gateway.py",
    "poc/research/t28_benchmark.py",
    "poc/research/benchmark_design.py",
    "poc/research/benchmark_proposals.py",
    "poc/research/benchmark_reconciliation.py",
    "poc/research/benchmark_statistics.py",
    "poc/research/research_benchmark.py",
    "poc/research/trial_ledger.py",
    "poc/backtest/outer_study.py",
    "poc/backtest/outer_window.py",
    "poc/backtest/lab_stock_evaluation.py",
    "poc/data/research_windows.py",
    "poc/data/local_data_sources.py",
)


def source():
    p.require(
        DATASET.resolve() == DATASET
        and DATASET.stat().st_nlink == 1
        and p.digest(DATASET.read_bytes()) == PIN,
        "source",
    )
    bars = _read_standard_en_csv(DATASET)
    p.require(p.digest(DATASET.read_bytes()) == PIN, "source changed")
    plan, trains = b.study(bars)
    return (
        plan,
        trains,
        {
            "snapshot": PIN,
            "wire": [p.digest(b.envelope(t)) for t in trains.values()],
            "windows": [plan.study.days[0].isoformat(), plan.study.days[-1].isoformat()],
            "pilot": {
                "reserved_sessions": b.PILOT,
                "first": bars[0].event_time.isoformat(),
                "last": bars[b.PILOT - 1].event_time.isoformat(),
                "use": "development only",
            },
            "execution": {
                "seed": b.SEED,
                "main_blocks": 4,
                "train": 20,
                "valid": 10,
                "outer": 12,
                "holding": 2,
                "embargo": 1,
                "trial_limit": 8,
                "compute_limit": 20,
                "cost_bps": 10,
                "thresholds": list(b.SPACE),
                "minimum_effect_bps": 10,
                "precision_target_bps": 10,
                "market": "local historical closes, one-unit synthetic execution, no G6",
                "missing": "stop and preserve all planned denominators, no replacements",
            },
        },
    )


def identity(approval):
    return {"model": p.MODEL, "source": "CONTROLLED_HOST", "prompt": p.digest([b.PROMPT, approval])}


class PairedHost(StockHost):
    task = "T28"
    mission_id = ID
    service_id = "t28-stock"
    cap = CAP
    calls = CALLS
    gateway_type = PairedGateway
    fields = ("anonymous rule id", "training frequency, direction and dispersion bins")
    evidence = EVIDENCE
    files = FILES

    def _history(self):
        self.plan, self.trains, data = source()
        return data

    def _experiment(self):
        from poc.research.t28_benchmark import Paired

        g = self.gateway
        job = Paired(self.folder / "study", self.plan, identity(self.approval), g.choose)
        identifier = job.register()
        self.save("registered", {"id": identifier, "approval": self.approval})
        start, cpu = perf_counter_ns(), process_time_ns()
        pilot = self.trains["pilot", 0, "C"]
        decision = g.choose("pilot", 0, "C", pilot, (), replay=False)
        probe = score_paired_accounts(
            pilot, threshold=decision["ordered"][0], holding=2, cost_bps=10
        )
        elapsed = perf_counter_ns() - start
        self.save(
            "pilot",
            {
                "development": True,
                "elapsed_ns": elapsed,
                "cpu_ns": process_time_ns() - cpu,
                "decision": decision,
                "score": p.digest(probe),
                "projected_ns": elapsed * CALLS,
                "max_fen": self.manifest["max_fen"],
            },
        )
        from scripts.t18_stock import now

        p.require(
            elapsed * 24 < (self.window.deadline - now()).total_seconds() * 1e9, "trial runtime"
        )
        g.check()
        result = job.run()
        g.check()
        p.require(
            len(g.events) == CALLS
            and result["experiment"] == identifier
            and result["usage"]["model_calls"] == CALLS - 1
            and result["usage"]["tokens"]
            == sum(e["input_tokens"] + e["output_tokens"] for e in g.events[1:])
            and result["usage"]["cost_minor"] == sum(e["budget_minor"] for e in g.events[1:]),
            "usage",
        )
        self.save("result", {"id": identifier, "digest": p.digest(result)})
        return {
            "complete": True,
            "state": "EVALUATED",
            "experiment": identifier,
            "digest": p.digest(result),
        }


if __name__ == "__main__":
    main(PairedHost)
