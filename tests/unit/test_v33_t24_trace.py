"""The nonblind audit must reject a self-consistent summary with impossible events."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from poc.audit import lab_stock_review
from poc.audit.synthetic_review import ReviewDecision
from poc.research.lab_strategy import encode

from . import test_m08_synthetic_review_ledger as audit

lab = audit.lab
frozen_stock = audit.frozen_stock


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "lot",
        "intent",
        "cash",
        "fill",
        "denial",
        "basis",
        "account",
        "ordinal",
        "sequence",
        "peak",
        "terminal",
        "time",
        "stored_event",
        "posted_account",
        "posted_intent",
        "posted_fee",
        "posted_clock",
        "posted_effect",
        "posted_profit",
        "posted_average",
        "posted_link",
        "posted_fill",
    ],
)
def test_v33_t24_independent_trace(frozen_stock, monkeypatch, fault):
    original = lab_stock_review.replay_stock_fixture

    def inject(*args, **kwargs):
        result = original(*args, **kwargs)
        body = result["replay"]
        trace = body["events"]
        order = next(e["pending"] for e in trace if e["pending"])
        purchase = next(e for e in trace if e["row"]["fill_units"] > 0)
        # Preserve the batch rows. Change a second, independently serialized copy.
        if fault == "missing":
            trace.pop()
        elif fault == "lot":
            purchase["lots"][0]["units"] = 3
        elif fault == "time":
            purchase["lots"][0]["day"] = "2026-01-01"
        elif fault == "intent":
            order["limit_ticks"] += 1
        elif fault == "ordinal":
            order["ordinal"] += 1
        elif fault == "cash":
            purchase["row"]["cash"] += 1
        elif fault == "fill":
            purchase["fill_id"] = purchase["lots"][0]["fill_id"] = "a" * 64
        elif fault == "denial":
            purchase["rejection"] = "LIMIT_UP"
        elif fault == "basis":
            del body["comparison"]
        elif fault == "account":
            body["account_id"] = "SYNTH-ACCOUNT-OTHER"
        elif fault == "sequence":
            trace[0]["sequence"] = True
        elif fault == "peak":
            trace[2]["peak"] += 1
        elif fault == "terminal":
            trace[-1]["pending"] = order
        digest = sha256(encode(body)).hexdigest()
        with closing(sqlite3.connect(args[2])) as db, db:
            if fault.startswith(("stored_", "posted_")):
                query = {
                    "stored_event": "DELETE FROM lab_stock_events WHERE sequence=4",
                    "posted_account": "UPDATE synthetic_accounts SET cash='0'",
                    "posted_intent": "UPDATE m02_synthetic_order_intent SET side='SELL' WHERE side='BUY'",
                    "posted_profit": "UPDATE synthetic_accounts SET realized_pnl='99'",
                    "posted_average": "UPDATE synthetic_positions SET average_cost='99'",
                    "posted_link": "UPDATE synthetic_replay_account_binding SET fill_run_id=NULL",
                    "posted_clock": "UPDATE synthetic_replay_clock SET plan_digest='bad'",
                    "posted_effect": "UPDATE synthetic_replay_effects SET payload_digest='bad' WHERE sequence=3",
                    "posted_fee": "UPDATE synthetic_ledger_entries SET fee='0' WHERE side='BUY'",
                    "posted_fill": "UPDATE synthetic_fills SET payload='{}'",
                }[fault]
                assert db.execute(query).rowcount > 0
            else:
                # Even if the faulty producer saves this version, independently
                # reconstructed intent and lot evidence must disagree.
                db.execute(
                    "UPDATE lab_stock_replays SET payload=?,digest=?", (encode(body), digest)
                )
                db.execute("DELETE FROM lab_stock_events WHERE sequence>?", (len(trace),))
                db.executemany(
                    "UPDATE lab_stock_events SET payload=? WHERE sequence=?",
                    [(encode(e), i) for i, e in enumerate(trace, 1)],
                )
        return {"replay": body, "digest": digest}

    monkeypatch.setattr(lab_stock_review, "replay_stock_fixture", inject)
    item = lab_stock_review.review_stock_archive(*frozen_stock, now=datetime.now(UTC))
    report = json.loads(frozen_stock[-2].report(item.review_id))
    assert item.decision is ReviewDecision.REJECT
    assert report["event_comparison"] != "MATCH" and not report["promotion_allowed"]
    assert report["failure"] and report["g6"] == "NOT_RUN"
