"""T39 projections of committed graph, review and replay records. No dispatch or DDL."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, time

from poc.audit.futures_account import digest, encode
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.data.local_daily import SHANGHAI
from poc.scheduler.graph_journal import GraphJournal


@contextmanager
def _reader(path):
    if not path.is_file():
        raise ValueError("missing delivery evidence")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            yield db
    except sqlite3.Error as exc:
        raise ValueError("unreadable delivery evidence") from exc


class EvidenceGraph(GraphJournal):
    """Use the same T23 validators without initializing or claiming a journal."""

    def __init__(self, path):
        self.path = path
        self._archive_usage = None

    def read(self, mission):
        with _reader(self.path) as db:
            return self._read(db, mission)


def saved_review(path, study, stamp):
    # The graph authenticates the exact attempt set via the A05 ledger digest.
    # Check the original A06 conclusion against that same set, including vetoes.
    summary = {
        "market": "FUTURES",
        "mode": "INDEPENDENT_NONBLIND",
        "protocol": study.pid,
        "identity": study.identity,
        "rules": study.rules,
        "attempts": len(study.rows),
        "outer": [row["evidence"]["event_digest"] for row in study.outer()],
    }
    rejected = {"identity": study.identity, "market": "FUTURES", "decision": "REJECT"}
    with _reader(path) as db:
        SyntheticReviewLedger._verify_conn(db)
        for body, decision, failures in (
            (summary, ReviewDecision.INCONCLUSIVE, ()),
            (rejected, ReviewDecision.REJECT, ("FUTURES_ACCOUNT_MISMATCH",)),
        ):
            evidence = digest(body)
            key = "SYNTH-DELIVERY-" + evidence[:32].upper()
            row = db.execute(
                "SELECT manifest,report FROM synthetic_reviews LEFT JOIN synthetic_review_reports USING(review_id) WHERE review_id=?",
                (key,),
            ).fetchone()
            if row is None:
                continue
            record = SyntheticReviewLedger._decode(row[0])
            if (
                row[1] != encode(body)
                or record.manifest() != row[0]
                or record.decision != decision
                or record.hard_failures != failures
                or record.reason_code != "DELIVERY_NONBLIND"
                or record.reviewer_id != "SYNTH-DELIVERY-REVIEWER"
                or record.candidate_id != study.candidate
                or record.submission_digest != study.identity
                or record.created_at != stamp
                or record.evidence_digest != evidence
            ):
                raise ValueError("audit evidence changed")
            return record, decision == ReviewDecision.REJECT or SyntheticReviewLedger._veto(
                db, record
            ) is not None
    raise KeyError("SYNTH-DELIVERY-" + digest(summary)[:32].upper())


def saved_replay(root, number, study):
    # Validate the immutable event bytes and chained cursor from A05 receipts.
    # Do not execute the replay strategy or generate any fills during a query.
    events = []
    last = None
    with _reader(root / f"futures-cursor-{number}.db") as db:
        history = root / f"futures-history-{number}.db"
        db.execute("ATTACH DATABASE ? AS history", (history.as_uri() + "?mode=ro",))
        stored = db.execute("SELECT seq,body FROM history.delivery_ticks ORDER BY seq").fetchall()
        for index, (outer, fold) in enumerate(zip(study.outer(), study.folds, strict=True)):
            evidence = outer["evidence"]
            for day, session, signal, settlement in zip(
                fold["outer"],
                evidence["sessions"],
                evidence["signals"],
                evidence["settlements"],
                strict=True,
            ):
                event = {
                    "fold": index,
                    "at": datetime.combine(day, time(15), SHANGHAI).isoformat(),
                    "version": outer["version"],
                    "session": session,
                    "signal": signal,
                    "settlement": settlement,
                }
                last = digest([study.identity, last, event])
                events.append(event)
        if not events or stored != [(seq, encode(event)) for seq, event in enumerate(events, 1)]:
            raise ValueError("missing or altered delivery ticks")
        if db.execute("SELECT identity,consumed,last_tick FROM control").fetchall() != [
            (study.identity, len(events), last)
        ]:
            raise ValueError("replay cursor or ownership changed")
    return events, last
