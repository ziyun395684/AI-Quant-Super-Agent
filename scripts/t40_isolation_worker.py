"""Fixed T38 execution entry. Never given a research workspace or authority DB."""

import os
import sys
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, "/t40")

from poc.audit.futures_account import digest, encode
from poc.backtest.lab_futures_backtest import ContractSpec
from poc.data.futures_panel import ContractBar, Delivery, FuturesPanel, TradingDay
from poc.data.tdx_futures_daily import TdxFuturesBar
from poc.research.futures_strategy import FuturesRule
from poc.security import futures_worker
from poc.security.blind_execution import BlindAuthorization
from poc.security.synthetic_blind_exposure import SyntheticBlindWindow
from scripts.t40_isolation_common import isolated, read, require

CASES = ("normal", "cross", "interrupted")


def request(folder):
    raw = read(folder / "claim.json")
    w = raw.pop("window")
    window = SyntheticBlindWindow(
        w["series_id"], date.fromisoformat(w["start"]), date.fromisoformat(w["stop"])
    )
    auth = BlindAuthorization(window=window, **raw)
    data = read(folder / "candidate.json")
    rule = FuturesRule(**data.pop("strategy"))
    return auth, futures_worker.FuturesArtifact(strategy=rule, **data)


def fixture(folder):
    raw = read(folder / "fixture.json")
    require(
        raw["market"] == "FUTURES" and raw["source"] == "SYNTHETIC", "synthetic fixture required"
    )
    terms = raw["delivery"]
    contract = Delivery(
        ContractSpec(**terms["spec"]),
        date.fromisoformat(terms["listed"]),
        date.fromisoformat(terms["expiry"]),
    )
    days = tuple(date.fromisoformat(d) for d in raw["days"])
    calendar = tuple(TradingDay(d, days[i - 1] if i else None) for i, d in enumerate(days))
    bars = []
    for day, price in zip(days, raw["prices"], strict=True):
        close = Decimal(price)
        bar = TdxFuturesBar(day, close - 2, close + 3, close - 3, close, 10, 15, close)
        bars.append(ContractBar(contract.spec.contract, bar, True, True))
    return FuturesPanel("FUTURES", "SYNTHETIC", calendar, (contract,), tuple(bars), ())


def evaluate(case, inputs, blind, output):
    require(case in CASES, "invalid test")
    auth, candidate = request(inputs)
    with (output / "consumed").open("xb") as marker:
        marker.write(auth.attempt_id.encode("ascii"))
        marker.flush()
        os.fsync(marker.fileno())
    if case == "cross":
        # No data mount for stock. Reject at the real adapter before any calculation.
        require(candidate.market == "STOCK", "missing stock negative control")
        try:
            futures_worker._execute_fixture(auth, candidate, None)
        except ValueError as exc:
            require(str(exc) == "wrong worker artifact", "unexpected rejection")
        else:
            raise ValueError("stock accepted")
        body = {
            "attempt_id": auth.attempt_id,
            "status": "NOT_EVALUATED",
            "outcome": None,
            "failure_category": "EVAL_REJECTED",
            "evidence_digest": digest([auth.attempt_id, "STOCK"]),
        }
    else:
        result = futures_worker._execute_fixture(auth, candidate, fixture(blind))
        require(result.status == "COMPLETED", "incomplete")
        if case == "interrupted":
            return 74
        body = asdict(result)
    with (output / "result").open("xb") as f:
        f.write(encode({"schema": 1, **body}))
    return 0


if __name__ == "__main__":
    (case,) = sys.argv[1:]
    cross = case == "cross"
    isolated(
        10001,
        ("/research", "/disclosures") + (("/aqs-blind",) if cross else ()),
        ("/audit", "/aqs-input") + (() if cross else ("/aqs-blind",)),
    )
    status = evaluate(case, Path("/aqs-input"), Path("/aqs-blind"), Path("/aqs-output"))
    if status == 74:
        os._exit(status)
