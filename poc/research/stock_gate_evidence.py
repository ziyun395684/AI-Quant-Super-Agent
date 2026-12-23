"""Read the sealed candidate across the A05, A06 and A08 stores."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from poc.audit.lab_stock_review import _registered, review_stock_archive
from poc.audit.stock_postings import verify_postings
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.replay.lab_stock_replay import StockReplay
from poc.replay.stock_checkpoint import Checkpoint
from poc.replay.stock_plan import load_plan
from poc.research.lab_strategy import encode
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import SyntheticExperimentRegister


def digest(value):
    return sha256(encode(value)).hexdigest()


def _source(scope):
    return Path(scope.journal.engine.url.database).resolve()


def _replay_db(scope, number):
    name = "stock-replay.db" if number == 1 else f"stock-replay-{number}.db"
    return _source(scope).with_name(name)


def _identity(data):
    return tuple(
        data[k] for k in ("protocol_id", "parameters_ref", "strategy_digest", "backtest_digest")
    )


def candidate_evidence(scope, entry, window):
    from poc.backtest.stock_candidate import assess_candidate

    archive = entry["archive"]
    candidate = assess_candidate(scope.journal, scope.store, entry)
    source = _source(scope)
    plan = load_plan(source, scope.store, source.parent, archive["task_id"])
    if any(
        candidate[k] != plan.header[k]
        for k in (
            "task_id",
            "protocol_id",
            "version",
            "strategy_digest",
            "code_digest",
            "backtest_digest",
            "attempt_id",
            "parameters_ref",
        )
    ):
        raise ValueError("assessment belongs to another stock candidate")
    register = SyntheticExperimentRegister(source)
    protocol = register.protocol(archive["protocol_id"])
    params = json.loads(register.evidence(protocol.parameters_ref))
    for key, manifest in (("train", params["draft"]["train"]), ("oos", params["oos"])):
        dates = [
            scope.store.get(ref, decision_time=protocol.frozen_at).bar.event_time.isoformat()
            for ref in manifest
        ]
        if candidate[key] != manifest or dates != window[key]:
            raise ValueError("assessment outside the authorized window")
    if candidate["cost"] != params["draft"]["cost"]:
        raise ValueError("stock execution cost mismatch")
    return json.loads(encode(candidate))


class _MissionReviews(SyntheticReviewLedger):
    """Serialize the durable A06 append with STOP in the originating host."""

    def __init__(self, db, memory, guard):
        self._guard = guard
        with guard():
            super().__init__(db, research_database=memory)

    def append(self, record, *, report=None):
        with self._guard():
            return super().append(record, report=report)


def _withdrawals(conn, reviews, record):
    """Read back actual dependents, even following a one-sided database restore."""
    tables = {
        r[0] for r in conn.execute("SELECT name FROM research.sqlite_master WHERE type='table'")
    }
    assets = []
    if "synthetic_assets" in tables:
        assets = conn.execute(
            "SELECT asset_id,candidate_digest,review_id,review_digest,state "
            "FROM research.synthetic_assets ORDER BY asset_id"
        ).fetchall()
    roots = {record.submission_digest, record.candidate_id}
    subjects = reviews.related_subjects(conn, roots, assets)
    revoked = {r[0] for r in conn.execute("SELECT subject FROM main.synthetic_review_revocations")}
    covered = {r[0] for r in conn.execute("SELECT subject FROM research.synthetic_veto_subjects")}
    if not subjects <= revoked <= covered:
        raise ValueError("veto propagation incomplete")
    result = {"assets": [], "memories": [], "tasks": []}
    for key, origin, _, _, state in assets:
        if origin in subjects:
            if state != "INVALIDATED":
                raise ValueError("vetoed asset is active")
            result["assets"].append(key)
    linked = set()
    if "synthetic_asset_memory_links" in tables:
        linked = {
            key
            for asset, key in conn.execute(
                "SELECT asset_id,memory_id FROM research.synthetic_asset_memory_links"
            )
            if asset in result["assets"]
        }
    if "synthetic_memories" in tables:
        for key, origin, experiment, status in conn.execute(
            "SELECT memory_id,source_digest,experiment_digest,status "
            "FROM research.synthetic_memories ORDER BY memory_id"
        ):
            if origin in subjects or experiment in subjects or key in linked:
                if status != "INVALID":
                    raise ValueError("vetoed memory is active")
                result["memories"].append(key)
    if "research_queue" in tables:
        for task, status, refs, blocked in conn.execute(
            "SELECT q.task_id,q.status,c.memory_ids,c.blocked_at FROM research.research_queue q "
            "LEFT JOIN research.research_candidates c USING(candidate_id) ORDER BY task_id"
        ):
            if refs is None or status in ("PENDING", "CLAIMED") and blocked:
                raise ValueError("unbound or claimable blocked queue entry")
            if set(json.loads(refs)).intersection(result["memories"]):
                if not blocked or status not in ("BLOCKED", "DONE", "FAILED"):
                    raise ValueError("vetoed dependent remains claimable")
                result["tasks"].append(task)
    return result


def audit_evidence(scope, entry, candidate, *, review_id=None, guard=None):
    source = _source(scope)
    db = source.with_name("stock-audit.db")
    if review_id and (not db.is_file() or not scope.memory_database.is_file()):
        raise ValueError("missing stock audit")
    register = SyntheticExperimentRegister(source)
    if review_id is None:
        reviews = _MissionReviews(db, scope.memory_database, guard)
        record = review_stock_archive(
            scope.journal,
            register,
            LocalStrategyRegistry(source),
            scope.store,
            reviews,
            entry,
            now=datetime.now(UTC),
        )
    else:
        reviews = SyntheticReviewLedger(db)
        record = reviews.get(review_id)
    stored = reviews.get(record.review_id)
    payload = reviews.report(stored.review_id)
    evidence = json.loads(payload)
    if (
        stored != record
        or sha256(payload).hexdigest() != record.evidence_digest
        or record.reviewer_id != "SYNTH-A06"
        or record.candidate_id != candidate["protocol_id"]
        or record.submission_digest != entry["digest"]
        or evidence["reviewer"] != record.reviewer_id
        or evidence["candidate"] != record.candidate_id
        or evidence["submission"] != record.submission_digest
        or evidence["archive"] != entry["digest"]
        or evidence["protocol"] != candidate["protocol_id"]
        or evidence["promotion_allowed"] is not False
        or evidence["g6"] != "NOT_RUN"
    ):
        raise ValueError("unbound audit evidence")
    if record.decision != ReviewDecision.REJECT:
        if (
            record.decision != ReviewDecision.INCONCLUSIVE
            or reviews.has_veto(record)
            or evidence["failure"] is not None
            or evidence["registered"] != _registered(register, candidate["protocol_id"])
            or any(
                evidence[k] != "MATCH"
                for k in ("original_engine", "event_comparison", "independent_accounting")
            )
            or any(
                evidence[k] != candidate[ref]
                for k, ref in (
                    ("task", "task_id"),
                    ("result", "backtest_digest"),
                    ("version", "version"),
                    ("strategy", "strategy_digest"),
                    ("attempt", "attempt_id"),
                )
            )
            or evidence["mission"] != entry["archive"]["mission_id"]
            or evidence["round_no"] != entry["archive"]["round_no"]
        ):
            raise ValueError("stock audit is incomplete or revoked")
    elif not reviews.has_veto(record) or evidence["failure"] != record.reason_code:
        raise ValueError("missing durable veto")
    invalidation = None
    if record.decision == ReviewDecision.REJECT:
        with closing(reviews._connect()) as conn:
            reviews._begin(conn, scope.memory_database.resolve())
            reviews._verify_conn(conn)
            invalidation = _withdrawals(conn, reviews, record)
    return {
        "invalidation": invalidation,
        "decision": record.decision.value,
        "review_id": record.review_id,
        "report_digest": record.evidence_digest,
        "reason": record.reason_code,
        "event_digest": evidence.get("event_digest"),
        "archive_digest": entry["digest"],
        "candidate": digest(candidate),
    }


@contextmanager
def review_lock(scope, audit):
    """Hold both veto authorities through the dependent commit, including in WAL mode."""
    if audit is None:
        yield
        return
    db = _source(scope).with_name("stock-audit.db")
    if not db.is_file() or not scope.memory_database.is_file():
        raise ValueError("missing review authority")
    reviews = SyntheticReviewLedger(db)
    with closing(reviews._connect()) as conn:
        reviews._begin(conn, scope.memory_database.resolve())
        if not conn.execute("SELECT 1 FROM synthetic_review_scope").fetchone():
            raise ValueError("missing review binding")
        reviews._verify_conn(conn)
        record = reviews.get(audit["review_id"])
        if (
            record.evidence_digest != audit["report_digest"]
            or record.submission_digest != audit["archive_digest"]
            or record.decision.value != audit["decision"]
            or reviews.has_veto(record) != (record.decision == ReviewDecision.REJECT)
        ):
            raise ValueError("stock audit revoked or replaced")
        if record.decision == ReviewDecision.REJECT and audit["invalidation"] != _withdrawals(
            conn, reviews, record
        ):
            raise ValueError("veto inventory changed")
        yield


class _ReviewedReplay(StockReplay):
    """Take the veto lock inside each actual step and finish before T25 commits."""

    def __init__(self, args, scope, audit, mission_check):
        if not callable(mission_check):
            raise TypeError("stock replay requires mission authority")
        self._scope = scope
        self._audit = audit
        super().__init__(*args, mission_check=mission_check)

    @contextmanager
    def _active(self, lease):
        with review_lock(self._scope, self._audit), super()._active(lease) as state:
            yield state


def _execute(args, candidate, fence, check, scope, audit, mission_check):
    with closing(_ReviewedReplay(args, scope, audit, mission_check)) as replay:
        if _identity(replay.plan.header) != _identity(candidate):
            raise ValueError("replay identity mismatch")
        check()
        with review_lock(scope, audit):
            lease = replay.claim(fencing_token=fence)
        for day in range(1, len(replay.plan.snapshots) + 1):
            check()
            replay.step(lease, day)
        check()
        result = replay.finish(lease)
        replay.release(lease)
        return result


def replay_evidence(
    scope, number, candidate, audit, *, execute, fence=None, check=None, mission_check=None
):
    db = _replay_db(scope, number)
    args = scope.journal, scope.store, db, candidate["task_id"]
    if audit["decision"] != "INCONCLUSIVE" or audit["candidate"] != digest(candidate):
        raise ValueError("unreviewed replay candidate")
    result = (
        _execute(args, candidate, fence, check, scope, audit, mission_check) if execute else None
    )
    if not db.is_file():
        raise ValueError("missing stock replay")
    with (
        closing(StockReplay(*args)) as replay,
        closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn,
    ):
        conn.execute("BEGIN")
        cp = Checkpoint.read(conn, replay.task, replay.plan.digest)
        if not cp or cp.owner is not None or cp.published != audit["event_digest"]:
            raise ValueError("missing or inconsistent replay publication")
        events, _ = replay._verify(conn, cp)
        row = conn.execute(
            "SELECT payload,digest FROM lab_stock_replays WHERE task_id=?", (replay.task,)
        ).fetchone()
        if not row:
            raise ValueError("missing replay payload")
        body = json.loads(row[0])
        if (
            row[1] != cp.published
            or digest(body) != cp.published
            or body["events"] != events
            or body["status"] != "RECONCILED"
            or body["admission"] != "INELIGIBLE"
            or body["g7a"] != "NOT_RUN"
            or _identity(body) != _identity(candidate)
            or result is not None
            and result != {"replay": body, "digest": cp.published}
        ):
            raise ValueError("replay differs from independently audited trace")
        verify_postings(db, body, replay.plan.snapshots[0].dataset_version)
        return {
            **replay.plan.header,
            "digest": cp.published,
            "candidate": digest(candidate),
            "account_id": body["account_id"],
            "status": body["status"],
            "g7a": body["g7a"],
            "comparison": body["comparison"],
        }
